"""Revision-bound I/O shared by the workbench and CLI. Never edits EDA source files."""

import json
from pathlib import Path
from tempfile import NamedTemporaryFile

from ..core.revision_inputs import read_revision_files
from ..core.revision_meta import META_FILE, RevisionCheck, RevisionError, digest
from ..extensions.plugins import get_plugin_price_tables
from ..mechanical.assembly import check_assembly
from ..sourcing.cost import CostInputs, calculate_cost, part_number, population
from ..web.review import ReviewSession
from ..web.workspace import write_json
from .validate import (
    EXPORTS,
    REQUIRED,
    SCOPES,
    local,
    manifest_bytes,
    project_hash,
    require_scope,
    validate_delivery,
    verify_manifest_integrity,
)

MANIFEST = "delivery_manifest.json"
ASSEMBLY = "assembly_report.json"
COST = "cost.json"


def _json(value):
    return json.dumps(value, default=str, ensure_ascii=False, indent=2, allow_nan=False).encode()


def _save(path, blob):
    local(path)
    with NamedTemporaryFile(dir=path.parent, delete=False) as out:
        temp = Path(out.name)
        out.write(blob)
    try:
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def _export_dir(folder):
    """Select one whole export, including its failures. Never fill gaps from earlier attempts."""
    root = local(folder / "mfg")
    candidates = []
    if root.is_dir():
        for child in root.iterdir():
            if local(child).is_dir() and local(child / "export.json").is_file():
                candidates.append(child)
    for base in (folder, root):
        if local(base / "export.json").is_file():
            candidates.append(base)
    return max(candidates, key=lambda p: (p / "export.json").stat().st_mtime_ns, default=root)


def _load_export(folder):
    base = _export_dir(folder)
    data, paths = {}, {}
    for name in (*EXPORTS, "export.json", "enclosure_spec.json", "enclosure_shell.scad"):
        source = local((folder if name.startswith("enclosure_") else base) / name)
        paths[name] = source.relative_to(folder).as_posix()
        if source.is_file():
            data[name] = source.read_bytes()
    try:
        export = json.loads(data.get("export.json", b"{}"))
        if (
            not isinstance(export, dict)
            or not isinstance(export.get("files", []), list)
            or not all(
                isinstance(export.get(k, {}), dict) for k in ("sha256", "source_revs", "errors")
            )
        ):
            raise ValueError
    except ValueError:
        export = {"errors": {"export.json": "导出记录损坏，请重新导出"}}
    return data, paths, export


def _report(inputs, data, export, dnp_refs, readback):
    # Keep height, fitting and plug definitions from the snapshot, but measure
    # board corners and component poses from the independently saved PCB.
    design = inputs.design
    if readback:
        saved = {p.designator: p for p in readback.components}
        design = design.model_copy(deep=True)
        design.board = readback.board
        for part in design.components:
            if pose := saved.get(part.designator):
                part.pcb_pos, part.pcb_rotation, part.layer = (
                    pose.pcb_pos,
                    pose.pcb_rotation,
                    pose.layer,
                )
    report = {
        "rev": inputs.rev,
        "input_hash": inputs.input_hash,
        **check_assembly(
            design,
            inputs.enclosure,
            include_enclosure=inputs.include_enclosure,
            export=export,
            step=data.get("board.step"),
            dnp_refs=dnp_refs,
        ),
    }
    if "registration" in report:
        report["registration"]["source"] = (
            "export"
            if "registration_points_mm" in export
            else "pcb_readback"
            if readback
            else "snapshot"
        )
    return report


def _update_meta(files, folder, report, manifest=None):
    meta = files.meta
    if not meta:
        return
    meta.checks["assembly"] = RevisionCheck(
        status={"passed": "passed", "failed": "conflict", "not_applicable": "not_applicable"}.get(
            report["status"], "missing_input"
        ),
        reason=report["reason"],
    )
    if manifest:
        meta.checks["delivery"] = RevisionCheck(
            status="passed" if manifest["released"] else "conflict",
            reason=f"{manifest['scope']} · {manifest['status']}，详见交付清单",
        )
    elif "delivery" in meta.checks:
        meta.checks["delivery"] = RevisionCheck(
            status="stale", reason="装配报告已更新，请重新核查交付"
        )
    write_json(local(folder / META_FILE), meta.model_dump())


def _inputs(folder, rev):
    files = read_revision_files(folder, rev or 1, direct=True)
    if rev is not None and rev != files.rev:
        raise RevisionError("revision_mismatch", "版本记录与请求不符")
    inputs = files.load(for_manufacturing=True)
    if not inputs.design:
        raise RevisionError("missing_design", "本版没有可核查的设计")
    return files, inputs


def run_assembly(rev_dir: Path, out: Path | None = None):
    folder = rev_dir.resolve()
    files, inputs = _inputs(folder, None)
    data, _, export = _load_export(folder)
    report = _report(inputs, data, export, (), files.pcb_readback())
    target = out.resolve() if out else folder
    target.mkdir(parents=True, exist_ok=True)
    _save(target / ASSEMBLY, _json(report))
    if target == folder:
        _update_meta(files, folder, report)
    return report


def _acceptance(folder, files):
    root = folder if files.rev == 1 else folder.parent
    review = ReviewSession(root)
    record = review.approved(files.rev)
    accepted = review.index.accepted_revision
    matches = bool(
        files.meta
        and files.meta.ok
        and files.meta.run_id == root.name
        and review.folder(files.rev) == folder
        and record
        and record.target_hash == files.input_hash
    )
    return accepted, matches


def _netlist_matches(design, readback):
    def nodes(d):
        return {(net.net_name, ref, str(pin)) for net in d.nets for ref, pin in net.nodes}

    def refs(d):
        return {p.designator for p in d.components if p.role != "mounting_hole"}

    return (
        readback is not None
        and refs(design) == refs(readback)
        and nodes(design) == nodes(readback)
        and not readback.validate_integrity()
    )


def _view(inputs, accepted, scope, report=None, cost=None, manifest=None):
    candidate = inputs.rev != accepted
    design = inputs.design
    flags = population(design)
    return {
        "rev": inputs.rev,
        "accepted_revision": accepted,
        "candidate": candidate,
        "notice": "候选未接受，不可正式交付" if candidate else f"正式基准 v{accepted}",
        "scope": scope,
        "scope_status": manifest["scope_status"] if manifest else {s: "not_run" for s in SCOPES},
        "assembly_report": report,
        "cost": cost,
        "delivery_manifest": manifest,
        "include_enclosure": inputs.include_enclosure,
        "components": [
            {
                "ref": p.designator,
                "lcsc_part": part_number(design, p),
                "status": flags[p.designator],
            }
            for p in design.components
        ],
    }


def run_delivery(rev_dir: Path, *, scope, rev=None, out: Path | None = None, **kwargs):
    require_scope(scope)
    if "price_table_id" in kwargs:
        table_id = kwargs.pop("price_table_id")
        tables = get_plugin_price_tables(table_id=table_id)
        if not isinstance(table_id, str) or table_id not in tables or "price_table" in kwargs:
            raise RevisionError("invalid_price", "请重新选择一张已启用的插件报价表")
        kwargs["price_table"] = tables[table_id]
    else:
        table_id = None
    options = CostInputs.model_validate(kwargs)
    folder = local(rev_dir.absolute())
    files, inputs = _inputs(folder, rev)
    accepted, matches = _acceptance(folder, files)
    warnings = list(inputs.integrity_warnings)
    if accepted == files.rev and not matches:
        warnings.append("已接受版的来源或内容已更改")
    data, paths, export = _load_export(folder)
    cost = calculate_cost(inputs.design, **options.model_dump())
    if table_id is not None:
        cost["price_table_id"] = table_id
    cost.update(rev=files.rev, input_hash=files.input_hash, inputs=options.model_dump(mode="json"))
    data[COST] = _json(cost)
    evidence = inputs.delivery.copy()
    offsets = {}
    readback = None
    source_hash = None
    if files.project:
        source_hash = project_hash(files.project)
        try:
            readback = files.pcb_readback()
            index = files.project / (files.project.name + ".eprj3")
            offsets = (
                json.loads(index.read_bytes()).get("metadata", {}).get("nativeCenterOffsetsMil", {})
            )
        except (ValueError, KeyError, TypeError, OSError):
            warnings.append("无法读取当版 PCB")
    report = _report(inputs, data, export, options.dnp_refs, readback)
    data[ASSEMBLY] = _json(report)
    evidence["netlist_equivalent"] = bool(
        files.meta
        and files.meta.checks.get("schematic")
        and files.meta.checks["schematic"].status == "passed"
        and _netlist_matches(inputs.design, readback)
    )
    if files.meta and (
        not files.meta.ok
        or any(
            files.meta.checks.get(k) and files.meta.checks[k].status in ("conflict", "failed")
            for k in ("placement", "routing")
        )
    ):
        evidence["electrical_blockers"] = True
    target = out.resolve() if out else folder
    manifest = validate_delivery(
        scope=scope,
        rev=files.rev,
        accepted_revision=accepted,
        design=inputs.design,
        readback=readback,
        evidence=evidence,
        data=data,
        export=export,
        source_hash=source_hash,
        assembly_report=report,
        dnp_refs=options.dnp_refs,
        offsets=offsets,
        paths=paths if target == folder else None,
        integrity_warnings=warnings,
    )
    manifest.update(input_hash=files.input_hash)
    manifest["manifest_sha256"] = digest(manifest)
    target.mkdir(parents=True, exist_ok=True)
    if target != folder and any((target / name).exists() for name in (*REQUIRED, MANIFEST)):
        raise RevisionError("output_exists", "交付目标中已有同名文件，请另选目录")
    for name, blob in data.items():
        if target != folder or name in (ASSEMBLY, COST):
            _save(target / name, blob)
    _save(target / MANIFEST, manifest_bytes(manifest))
    if target == folder:
        _update_meta(files, folder, report, manifest)
    return _view(inputs, accepted, scope, report, json.loads(data[COST]), manifest)


def delivery_view(folder: Path, rev, scope=None):
    """Read-only GET. Reverify the package even after a restart or an acceptance change."""
    files, inputs = _inputs(folder, rev)
    accepted, matches = _acceptance(folder, files)
    if scope is not None:
        require_scope(scope)
    path = local(folder / MANIFEST)
    if not path.is_file():
        return _view(inputs, accepted, scope or "pcb_only")
    integrity = verify_manifest_integrity(path)
    changed = integrity["tampered_files"]
    if MANIFEST in changed:
        result = _view(inputs, accepted, scope or "pcb_only")
        result.update(integrity=integrity, scope_status={s: "blocked" for s in SCOPES})
        return result
    manifest = json.loads(path.read_bytes())
    old = (
        manifest["input_hash"] != files.input_hash
        or manifest["rev"] != rev
        or manifest["accepted_revision"] != accepted
        or (accepted == rev and not matches)
    )
    previous = next(r["path"] for r in manifest["files"] if r["filename"] == "export.json")
    old = old or previous != (_export_dir(folder) / "export.json").relative_to(folder).as_posix()
    if old:
        manifest["issues"].append(
            {"code": "version_mismatch", "filename": "export.json", "scope": "pcb_only"}
        )
        manifest["scope_status"] = {s: "blocked" for s in SCOPES}
    for row in manifest["files"]:
        name = row["filename"]
        if name in changed:
            row["status"] = "tampered"
            level = min(REQUIRED[name], 2)
            manifest["issues"].append(
                {"code": "tampered", "filename": name, "scope": SCOPES[level]}
            )
            for s in SCOPES[level:]:
                manifest["scope_status"][s] = "blocked"
    manifest["status"] = manifest["scope_status"][manifest["scope"]]
    manifest["released"] = manifest["status"] == "passed"

    def verified(name):
        return None if name in changed or old else json.loads(local(folder / name).read_bytes())

    return {
        **_view(
            inputs,
            accepted,
            scope or manifest["scope"],
            verified(ASSEMBLY),
            verified(COST),
            manifest,
        ),
        "integrity": integrity,
        "stale": old,
    }


def download_bytes(result, name):
    """Return exactly the verified report from this request, never a second path lookup."""
    if (
        name not in (COST, MANIFEST)
        or not result.get("integrity", {}).get("ok")
        or result.get("stale")
    ):
        raise RevisionError("unverified_file", "请先重新校验本版交付文件")
    return (
        manifest_bytes(result["delivery_manifest"]) if name == MANIFEST else _json(result["cost"])
    )
