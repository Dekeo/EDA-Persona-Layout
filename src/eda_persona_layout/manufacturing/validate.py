"""Independent gates for fabrication, population and closed mechanical delivery."""

import json
from pathlib import Path

from ..core.revision_meta import RevisionError, digest, sha256
from ..mechanical.assembly import step_coverage
from ..sourcing.cost import population
from .gerber import inspect_gerber
from .placement import compare_placement

SCOPES = ("pcb_only", "pcba", "full_assembly")
EXPORTS = ("gerber.zip", "bom.csv", "pnp.csv", "board.step")
REQUIRED = {
    "export.json": 0,
    "gerber.zip": 0,
    "bom.csv": 1,
    "pnp.csv": 1,
    "board.step": 2,
    "enclosure_spec.json": 2,
    "enclosure_shell.scad": 2,
    "assembly_report.json": 2,
    "cost.json": 3,
}


def local(path: Path):
    if path.resolve() != path:
        raise RevisionError("unsafe_path", "交付文件不能指向其他目录")
    return path


def project_hash(project: Path):
    return digest(
        {
            p.relative_to(project).as_posix(): sha256(local(p).read_bytes())
            for p in sorted(project.rglob("*"))
            if p.is_file()
            and p.suffix.lower() in (".esch2", ".epcb2", ".ecfg", ".eprj3", ".epan2", ".evar")
        }
    )


def require_scope(scope):
    if scope not in SCOPES:
        raise RevisionError("invalid_scope", "请选择 PCB 制板、加做贴片或带壳整机")
    return SCOPES.index(scope)


def _status(issues):
    if not issues:
        return "passed"
    if all(i["code"] == "needs_manual_review" for i in issues):
        return "needs_manual_review"
    return "blocked"


def _evidence(evidence):
    return {
        "format": type(evidence.get("format_errors")) is int and evidence["format_errors"] == 0,
        "netlist": evidence.get("netlist_equivalent") is True,
        "electrical": evidence.get("erc") == [] and not evidence.get("electrical_blockers"),
        "routing": evidence.get("unrouted_pairs") == []
        and evidence.get("pcb_drc") == []
        and evidence.get("ratline_count") == 0,
    }


def validate_delivery(
    *,
    scope,
    rev,
    accepted_revision,
    design,
    readback,
    evidence,
    data,
    export,
    source_hash,
    assembly_report,
    dnp_refs=(),
    offsets=None,
    paths=None,
    integrity_warnings=(),
):
    """Validate the bytes that will be hashed. Higher scopes inherit all lower blockers."""
    level = require_scope(scope)
    issues = []

    def flag(code, minimum, filename=None, **details):
        issues.append({"code": code, "scope": SCOPES[minimum], "filename": filename, **details})

    if rev != accepted_revision:
        flag("candidate_not_accepted", 0)
    for warning in integrity_warnings:
        flag("version_mismatch", 0, detail=warning)
    checks = _evidence(evidence)
    for key, passed in checks.items():
        if not passed:
            flag(key + "_unverified", 0)
    if "export.json" in data and (
        not source_hash
        or export.get("project_hash") != source_hash
        or export.get("source_rev") != rev
    ):
        flag("version_mismatch", 0, "export.json")
    errors = export.get("errors", {})
    hashes = export.get("sha256", {})
    for name, minimum in REQUIRED.items():
        if minimum == 3:
            continue
        if name in errors:
            flag("export_failed", minimum, name, detail=str(errors[name]))
        elif not data.get(name):
            flag("missing_file", minimum, name)
        if (
            name in EXPORTS
            and name in data
            and (
                name not in export.get("files", [])
                or hashes.get(name) != sha256(data[name])
                or export.get("source_revs", {}).get(name, rev) != rev
            )
        ):
            flag("version_mismatch", minimum, name)
    gerber = {}
    if "gerber.zip" in data:
        board = (readback or design).board
        gerber = inspect_gerber(data["gerber.zip"], (board.width_mm, board.height_mm))
        for issue in gerber["issues"]:
            flag(issue, 0, "gerber.zip")
    placement = {}
    if readback is None:
        flag("missing_readback", 0)
    else:
        placement = compare_placement(
            design, readback, data, export, dnp_refs=dnp_refs, offsets=offsets
        )
        for item in placement["issues"]:
            flag(**item, minimum=1)
    refs = {
        ref for ref, mode in population(design, dnp_refs).items() if mode in ("manual", "fitted")
    }
    coverage = step_coverage(refs, export, data.get("board.step"))
    if not coverage["complete"] or export.get("assembly_step_error"):
        flag(
            "incomplete_step",
            2,
            "board.step",
            missing_models=coverage["missing_models"],
            detail=export.get("assembly_step_error") or coverage["step_scope"],
        )
    if (
        assembly_report.get("status") != "passed"
        or assembly_report.get("registration", {}).get("status") != "passed"
        or not assembly_report.get("transform", {}).get("assembly_direction")
        or not assembly_report.get("plug_clearance_verified")
        or not assembly_report.get("coverage", {}).get("complete")
        or assembly_report.get("issues")
    ):
        flag("assembly_unverified", 2, "assembly_report.json")
    records = []
    for name, minimum in REQUIRED.items():
        related = [i for i in issues if i["filename"] == name]
        state = _status(related)
        if any(i["code"] == "version_mismatch" for i in related):
            state = "version_mismatch"
        elif name not in data:
            state = "export_failed" if name in errors else "missing"
        records.append(
            {
                "filename": name,
                "path": (paths or {}).get(name, name),
                "source_rev": export.get("source_revs", {}).get(name, export.get("source_rev"))
                if name in EXPORTS
                else rev,
                "sha256": sha256(data[name]) if name in data else None,
                "required_for_scope": minimum <= level,
                "status": state,
            }
        )
    statuses = {
        s: _status([i for i in issues if SCOPES.index(i["scope"]) <= index])
        for index, s in enumerate(SCOPES)
    }
    return {
        "rev": rev,
        "accepted_revision": accepted_revision,
        "scope": scope,
        "status": statuses[scope],
        "scope_status": statuses,
        "released": statuses[scope] == "passed",
        "issues": issues,
        "files": records,
        "checks": checks,
        "gerber": gerber,
        "placement": placement,
        "export_errors": errors,
        "coverage": coverage,
    }


def manifest_bytes(manifest):
    """A single encoding lets integrity checks detect formatting-only edits, too."""
    return json.dumps(manifest, ensure_ascii=False, indent=2, allow_nan=False).encode()


def verify_manifest_integrity(manifest_path: Path) -> dict:
    """Rehash every delivered file without following links or accepting escaping paths."""
    path = Path(manifest_path).absolute()
    changed = []
    try:
        raw = local(path).read_bytes()
        manifest = json.loads(raw)
        if (
            not isinstance(manifest, dict)
            or raw != manifest_bytes(manifest)
            or manifest.pop("manifest_sha256", None) != digest(manifest)
        ):
            changed.append(path.name)
        else:
            names = set()
            for row in manifest["files"]:
                name = row["filename"]
                relative = Path(row["path"])
                if (
                    name not in REQUIRED
                    or name in names
                    or relative.anchor
                    or ".." in relative.parts
                    or relative.name != name
                    or (name not in (*EXPORTS, "export.json") and relative != Path(name))
                    or (
                        len(relative.parts) > 1
                        and (relative.parts[0] != "mfg" or len(relative.parts) > 3)
                    )
                ):
                    raise ValueError("invalid manifest record")
                names.add(name)
                try:
                    file = local(path.parent / relative)
                    if row["sha256"] is None:
                        if file.exists():
                            changed.append(name)
                    elif sha256(file.read_bytes()) != row["sha256"]:
                        changed.append(name)
                except (ValueError, OSError, RuntimeError):
                    changed.append(name)
            if names != REQUIRED.keys():
                changed.append(path.name)
    except (OSError, TypeError, ValueError, KeyError, RuntimeError):
        changed.append(path.name)
    return {"ok": not changed, "tampered_files": changed}
