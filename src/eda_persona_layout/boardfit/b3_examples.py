"""Training data for B3. All part numbers are fictional, all dimensions are synthetic."""

from uuid import uuid4

from ..agents.orchestrator import route_offline_design
from ..core.revision_meta import sha256
from ..eda.eprj3 import Eprj3IO
from ..eda.port_exchange import read_identity
from ..placement.enclosure_handoff import build_enclosure_spec
from ..placement.extractor import ConstraintExtractor
from .panel import template
from .port_drawing import CALLOUTS, Drawing, drawing_pdf
from .port_records import LandPattern, PatternPad, PortRecord, Reading, Source
from .store import output_path, project_hash
from .verification import read_verified, save

B3_TEXT = (
    "旧板的 J1 停产了，请按这份规格书评估替换型号。保留外壳、开孔、安装孔、按键和灯窗，"
    "只允许调整 J1 和必要的相关走线。先给我看尺寸依据和改动范围，确认后再生成副本。"
)

# This schedule is a separate input. Never generate a replacement pattern by
# reading the candidate PCB or by copying the selected part's footprint.
LANDS = (
    ("A5", "CC1", -2.9875, 2.466667),
    ("B5", "CC2", -2.9875, 0),
    ("A9", "VBUS", -2.9875, -2.466667),
    ("B9", "VBUS", 2.9875, -2.466667),
    ("A12", "GND", 2.9875, 0),
    ("B12", "GND", 2.9875, 2.466667),
)


def demo_pattern():
    return LandPattern(
        name="BF-6P",
        evidence="BF-6P / 合成焊盘表 rev 1，单位 mm",
        mount="top-smt",
        datum="land-center",
        face="-X",
        shields=[],
        locators=[],
        slots=[],
        pads=[
            PatternPad(
                number=no,
                function=role,
                x=x,
                y=y,
                width=2.225,
                height=1.603333,
                shape="RECT",
                layer=1,
                drill_mm=None,
            )
            for no, role, x, y in LANDS
        ],
    )


def _drawing(model, lateral, height, body=3.20, *, width=6.60):
    return Drawing(
        model,
        {
            "mouth_width": width,
            "mouth_height": 2.60,
            "offset": lateral,
            "center_z": height,
            "reach": 4.45,
            "projection": 0.0,
            "body_x": 8.90,
            "body_y": 7.40,
            "body_z": body,
        },
    )


DEMO = {
    "original": _drawing("BF-610", 0.0, 1.60),
    "direct": _drawing("BF-611", 0.0, 1.60),
    "shift": _drawing("BF-612", 0.35, 1.60),
    "tall": _drawing("BF-613", 0.35, 2.40, 4.00),
    "missing": _drawing("BF-614", 0.15, None),
    "negative": _drawing("BF-615", -0.25, 1.60),
    "reroute": _drawing("BF-616", 0.75, 1.60, width=5.80),
}


def demo_record(key):
    if key not in DEMO:
        raise ValueError("请选择已有的合成机械图")
    drawing = DEMO[key]
    regions = drawing.regions()
    source = Source(
        name=drawing.model + " · 合成机械图",
        page=1,
        kind="synthetic",
        sha256=sha256(drawing_pdf(drawing)),
        image_sha256=sha256(drawing.svg().encode()),
    )
    fields = {}
    for name, callout in CALLOUTS.items():
        value = drawing.numbers[name]
        text = (
            None
            if value is None
            else format(value, "+.2f" if name in ("offset", "projection") else ".2f")
        )
        fields[name] = Reading(
            raw=text,
            unit="mm",
            tolerance=f"{drawing.tolerance:.2f}",
            region=regions[name],
            annotation=callout.code + " / " + callout.label,
            method="fixture",
        )
    return PortRecord(
        model=drawing.model,
        drawing_model=drawing.model,
        unit="mm",
        source=source,
        pattern=demo_pattern(),
        fields=fields,
    )


def make_original(parent):
    """Make a new named single-light source; neither read nor touch a previous run."""
    folder = output_path(parent) / uuid4().hex
    folder.mkdir(parents=True, exist_ok=False)
    design = template("single")
    design.get_component("J1").value = DEMO["original"].model
    spec = build_enclosure_spec(design, ConstraintExtractor.extract(design))
    if route_offline_design(design).unrouted_pairs:
        raise ValueError("初始单灯模板未布通")
    project = Eprj3IO.write(design, folder, create_only=True)
    shell = folder / "original-shell.json"
    save(shell, spec.model_dump())
    return project, shell


def _confirmed_fixture(key):
    """Only the generated test fixture simulates a user's review."""
    record = demo_record(key)
    record.confirmed = record.pattern.confirmed = True
    for row in record.fields.values():
        row.confirmed = True
    return record


def exercise(studio):
    """Local CLI rehearsal. Never accepts a supplied project, drawing or dimension list."""
    from .workflow import Studio

    root = studio.root
    source, shell = make_original(root / "source")
    original_hash = project_hash(source)
    example = root / "inputs"
    example.mkdir()
    for key, drawing in DEMO.items():
        (example / (key + ".svg")).write_text(drawing.svg(), encoding="utf8")
        save(example / (key + ".json"), demo_record(key).model_dump())
    (example / "connectors.pdf").write_bytes(drawing_pdf(*DEMO.values()))
    save(example / "pattern.json", demo_pattern().model_dump())
    groups = {}
    evidence = {
        "fixture": True,
        "method": "合成夹具模拟确认，旧板模板 Mock，指令由本机规则解析",
        "original_hash": original_hash,
        "source": str(source),
        "shell": str(shell),
        "groups": groups,
    }
    for group, expect in (
        ("direct", "direct"),
        ("negative", "compensated"),
        ("tall", "blocked"),
        ("missing", "review"),
        ("protected", "blocked"),
        ("reroute", "compensated"),
        ("shift", "compensated"),
    ):
        key = "reroute" if group == "protected" else group
        draft = studio.open_project(source, shell)
        plan = studio.plan_replacement(
            draft,
            B3_TEXT,
            ref="J1",
            old=_confirmed_fixture("original"),
            new=_confirmed_fixture(key),
            approve_scope=True,
            protected=["VBUS"] if group == "protected" else [],
        )
        info = plan["replacement"]
        row = {
            "model": info["new"]["record"]["model"],
            "outcome": info["outcome"],
            "expected": expect,
            "states": info["states"],
            "issues": info["issues"],
            "id": plan["id"],
        }
        groups[group] = row
        if row["outcome"] != expect or bool(plan["id"]) != (expect in ("direct", "compensated")):
            raise ValueError(f"{group} 换型评估与输入不符 " + str(row["issues"]))
        if not plan["id"]:
            save(root / (group + "-intercepted.json"), plan)
            if project_hash(source) != original_hash:
                raise ValueError("拦截时原板发生改变")
            continue
        rid = plan["id"]
        run = studio.confirm(rid, approval_digest=plan["approval_digest"])
        candidate = run["candidates"]["local"]
        if (
            candidate["other_nets"]
            or candidate["checks"]["unrouted_pairs"]
            or not candidate["exchange"]["passed"]
        ):
            raise ValueError("换型存在越界改线、未布通或回读证据不足")
        if group == "direct" and (candidate["moved"] or candidate["changed_nets"]):
            raise ValueError("直接替换不应改动位姿或铜线")
        if group == "reroute" and not candidate["changed_nets"]:
            raise ValueError("局部改线对照未触发")
        row["candidate"] = candidate
        studio = Studio(root)
        if studio.store.resume(rid)["status"] != "pending":
            raise ValueError("重新载入后评审不是待确认状态")
        if group == "negative":
            choice = studio.review(rid, "reject")
        else:
            accepted = studio.review(rid, "accept", "local")
            row["accepted_hash"] = accepted["current_hash"]
            copy = studio.store.editable_copy(rid, accepted["generation"], "local")
            row["editable"] = copy
            actual, _ = read_verified(copy["project"])
            if (
                read_identity(actual, "J1")["SCH_PAGE"]["manufacturer_part"] != row["model"]
                or project_hash(copy["project"]) != candidate["hash"]
            ):
                raise ValueError("编辑副本与评审记录不匹配")
            studio = Studio(root)
            choice = studio.review(rid, "rollback")
        row.update(status=choice["status"], restored_hash=choice["current_hash"])
        if (
            choice["current_hash"] != original_hash
            or project_hash(source) != original_hash
            or project_hash(choice["current_project"]) != original_hash
        ):
            raise ValueError("恢复的工程与原板不一致")
        save(
            root / rid / "case.json",
            {"case": "B3", "outcome": "passed", "run": choice, "evidence": {"group": group, **row}},
        )
    save(root / "scenario.json", evidence)
    return {"case": "B3", "outcome": "passed", "run": choice, "evidence": evidence}
