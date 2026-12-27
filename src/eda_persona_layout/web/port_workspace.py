"""Local-only source cards for B3. Image bytes and vision responses stay server-owned."""

import base64
from collections import OrderedDict
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path
from threading import Lock
from uuid import uuid4

from ..boardfit.b3_examples import B3_TEXT, DEMO, demo_pattern, demo_record, make_original
from ..boardfit.port_drawing import CALLOUTS, HEIGHT, WIDTH, drawing_pdf
from ..boardfit.port_records import LandPattern, PortRecord, Reading, Source, apply_vision
from ..boardfit.source_page import MAX_FILE_BYTES, PDF_MAX_EDGE, SourcePage, render_pdf
from ..boardfit.store import StalePlan, evidence_bytes, local_path, verify_review
from ..core.revision_meta import sha256
from ..llm.port_vision import read_image


def _image(mime, raw):
    # Only the generated mechanical sheets have a viewBox but no intrinsic pixel size.
    return {
        "mime": mime,
        "content": base64.b64encode(raw).decode("ascii"),
        "ratio": WIDTH / HEIGHT if mime == "image/svg+xml" else None,
    }


def _blank(page=None):
    source = (
        Source(
            name=page.name,
            page=page.page,
            kind="drawing",
            sha256=page.file_hash,
            image_sha256=page.image_hash,
        )
        if page
        else Source(name="", page=1)
    )
    return PortRecord(
        model="",
        drawing_model="",
        unit="",
        source=source,
        pattern=LandPattern(
            name="",
            evidence="",
            mount="",
            datum="",
            face="",
            pads=[],
            shields=None,
            locators=None,
            slots=None,
        ),
        fields={k: Reading() for k in CALLOUTS},
    )


def _synthetic(source):
    for drawing in DEMO.values():
        if (
            sha256(drawing.svg().encode()) == source.image_sha256
            and sha256(drawing_pdf(drawing)) == source.sha256
            and source.page == 1
        ):
            return drawing
    raise ValueError("尺寸 JSON 所引合成图已改变，请重新载入对应图纸")


@lru_cache(maxsize=2)
def _example_rasters(jpeg):
    """Only generate hashes of the known local examples. Never OCR or score here."""
    pdf = drawing_pdf(*DEMO.values())
    return frozenset(sha256(render_pdf(pdf, p, jpeg=jpeg)) for p in range(1, len(DEMO) + 1))


def _table_layout(page):
    if not page:
        return False
    if page.name.lower().endswith(".pdf"):
        return page.file_hash == sha256(drawing_pdf(*DEMO.values())) or any(
            page.file_hash == sha256(drawing_pdf(drawing)) for drawing in DEMO.values()
        )
    if page.width != PDF_MAX_EDGE or abs(page.height - PDF_MAX_EDGE * HEIGHT / WIDTH) > 1:
        return False
    try:
        return page.image_hash in _example_rasters(page.mime == "image/jpeg")
    except ValueError:
        # Rendering the optional layout references is not required to use an image.
        return False


def _validate_source(name):
    if not isinstance(name, str) or not 0 < len(name) <= 180 or any(c in name for c in "/\\:\x00"):
        raise ValueError("请选择本地文件名")


@dataclass(frozen=True)
class Material:
    record: PortRecord
    page: SourcePage | None = None
    transcription: dict | None = None
    original: bytes = b""
    json_path: str = ""
    json_name: str = ""
    example: str = ""

    def card(self, token):
        record = self.record.model_copy(deep=True)
        record.confirmed = record.pattern.confirmed = False
        for key in CALLOUTS:
            reading = record.fields.setdefault(key, Reading(unit=record.unit))
            reading.confirmed = False
        image = None
        if self.page:
            image = _image(self.page.mime, self.page.image)
        elif record.source.kind == "synthetic":
            image = _image("image/svg+xml", _synthetic(record.source).svg().encode())
        return {
            "token": token,
            "record": record.model_dump(mode="json"),
            "image": image,
            "table_layout": _table_layout(self.page),
            "example": self.example,
            "imported": self.json_name,
            "json_sha256": sha256(self.original) if self.original else "",
            "vision": self.transcription,
        }

    def check(self, raw):
        record = PortRecord.model_validate(raw)
        if self.record.source.kind == "manual" and not self.original:
            if record.source.kind != "manual" or record.source.sha256 or record.source.image_sha256:
                raise StalePlan("手工尺寸不能替代所引图纸，请重新选择来源")
        elif self.record.source != record.source:
            raise StalePlan("所引型号来源或页码已改变，请重新核对")
        if self.original and self.json_path:
            evidence_bytes(Path(self.json_path), sha256(self.original))
        for key, row in record.fields.items():
            prior = self.record.fields.get(key, Reading())
            if row.method != prior.method or (row.method != "manual" and row.raw != prior.raw):
                raise StalePlan("请在校正栏修正，保留图纸或导入文件中的原始读数")
        return record


def _load_json(name, raw, path):
    record = PortRecord.decode(raw)
    if record.source.kind == "synthetic":
        _synthetic(record.source)
    for reading in record.fields.values():
        if reading.method != "mock":
            reading.method = "json"
    return Material(record, original=raw, json_path=path, json_name=name)


class PortWorkspace:
    """A single live source per draft and side. No client-selected output names or model URLs."""

    def __init__(self, panel, previews):
        self.panel = panel
        self.studio = panel.studio
        self._previews = previews
        self._cards = OrderedDict()
        self._lock = Lock()

    def _open(self, body):
        project, shell = body.get("project"), body.get("shell")
        if not project and not shell:
            project, shell = make_original(self.studio.root / "sources")
        if not project or not shell:
            raise ValueError("换型需要已关闭的本地工程和对应原壳 JSON")
        result = self.panel._open({"mode": "reuse", "project": project, "shell": shell})
        return {
            **result,
            "project": str(project),
            "shell": str(shell),
            "b3": {
                "instruction": B3_TEXT,
                "examples": {k: d.model for k, d in DEMO.items()},
                "fields": {k: v._asdict() for k, v in CALLOUTS.items()},
                "regions": DEMO["original"].regions(),
                "pattern": demo_pattern().model_dump(mode="json"),
            },
        }

    def _card(self, draft_id, side, token):
        current = self._cards.get((draft_id, side))
        if not current or current[0] != token:
            raise StalePlan("图纸已更换或已过期，请重新载入相应型号")
        return current[1]

    def _bind(self, draft_id, side, material):
        token = uuid4().hex
        card = material.card(token)
        key = (draft_id, side)
        self._cards[key] = (token, material)
        self._cards.move_to_end(key)

        def size(m):
            return len(m.original) + (len(m.page.image) if m.page else 0)

        while len(self._cards) > 64 or sum(size(m) for _, m in self._cards.values()) > 64 * 1024**2:
            self._cards.popitem(last=False)
        return card

    def _file(self, body, draft_id, side):
        path = local_path(body["path"]) if body.get("path") else None
        name = path.name if path else body.get("name")
        _validate_source(name)
        is_record = name.lower().endswith(".json")
        page = body.get("page", 1)
        if path:
            if is_record:
                if not path.is_file() or path.stat().st_size > 512 * 1024:
                    raise ValueError("请选择 512 KiB 以内的本地尺寸 JSON")
                return _load_json(name, path.read_bytes(), str(path))
            selected = SourcePage.read(path, page)
        else:
            data = body.get("content")
            if not isinstance(data, str) or len(data) > 4 * ((MAX_FILE_BYTES + 2) // 3):
                raise ValueError("请选择 16 MiB 以内的本地文件")
            try:
                raw = base64.b64decode(data, validate=True)
            except ValueError as exc:
                raise ValueError("文件内容不完整，请重新选择") from exc
            if is_record:
                return _load_json(name, raw, "")
            selected = SourcePage.decode(name, raw, page)
        if token := body.get("link"):
            original = self._card(draft_id, side, token)
            if not original.original or original.record.source.kind != "drawing":
                raise ValueError("只能为引有图纸的 JSON 追加所引原页")
            selected.check(original.record.source)
            return replace(original, page=selected)
        return Material(_blank(selected), page=selected)

    @staticmethod
    def _vision(material):
        if material.page:
            page = material.page
            blank = _blank(page)
        elif material.record.source.kind == "synthetic":
            drawing = _synthetic(material.record.source)
            page = SourcePage.decode(drawing.model + "-demo.pdf", drawing_pdf(drawing))
            blank = _blank(page)
            # These rectangles are part of the generated sheet layout, never model output.
            for key, row in blank.fields.items():
                row.region = drawing.regions()[key]
                row.annotation = CALLOUTS[key].code + " / 合成图标注格"
        else:
            raise ValueError("请先载入 PNG、JPG 或 PDF 的对应页")
        result = read_image(page.image)
        return Material(apply_vision(blank, result), page=page, transcription=result)

    def _plan(self, draft, body):
        snapshots, bindings, transcriptions, records = {}, {}, {}, {}
        for key in ("old", "new"):
            row = body.get(key)
            if not isinstance(row, dict):
                raise TypeError("请分别选择原件与替换件的资料")
            material = self._card(body["draft"], key, row.get("token"))
            records[key] = material.check(row.get("record"))
            records[key + "_page"] = material.page
            if material.original:
                snapshots[key] = material.original
            if material.json_path:
                bindings[key] = (material.json_path, sha256(material.original))
            if material.transcription:
                transcriptions[key] = material.transcription
        return self.studio.plan_replacement(
            draft,
            body.get("text"),
            ref=body.get("ref"),
            approve_scope=body.get("approve_scope", False),
            original_assignment=body.get("original_assignment"),
            locked=body.get("locked", []),
            protected=body.get("protected_nets", []),
            tolerance=body.get("tolerance", 0.1),
            json_files=bindings,
            json_snapshots=snapshots,
            transcriptions=transcriptions,
            **records,
        )

    def _frozen(self, rid):
        if not isinstance(rid, str) or not rid:
            raise ValueError("请选择已保存的换型评审")
        run = self.studio.store.get(rid)
        verify_review(run)
        info = run["plan"].get("replacement")
        if not info:
            raise ValueError("该评审没有换型图纸")
        root = Path(run["baseline"]["project"]).parent.parent
        result = {}
        for key in ("old", "new"):
            row = result[key] = {"record": info[key]["record"], "image": None, "vision": None}
            for ext, mime in (
                ("png", "image/png"),
                ("jpg", "image/jpeg"),
                ("svg", "image/svg+xml"),
            ):
                name = key + "-drawing." + ext
                if name in info["attachments"]:
                    row["image"] = _image(mime, evidence_bytes(root / name, run["evidence"][name]))
            name = key + "-vision.json"
            if name in info["attachments"]:
                import json

                row["vision"] = json.loads(evidence_bytes(root / name, run["evidence"][name]))
        return result

    def handle(self, action, body):
        if action == "b3-open":
            return self._open(body)
        if action == "b3-frozen":
            return self._frozen(body.get("id"))
        draft_id = body.get("draft")
        if not isinstance(draft_id, str):
            raise TypeError("请提供当前换型草稿。")
        with self.panel.lock:
            draft = self.panel.drafts.get(draft_id)
        if not draft:
            raise ValueError("草稿已过期，请重新载入")
        side = body.get("side")
        with self._lock:
            if action == "b3-discard":
                rid = body.get("id")
                if not isinstance(rid, str) or not rid:
                    raise ValueError("请选择需要撤销的换型计划")
                self.studio.discard_replacements(draft, plan_id=rid)
                return {"discarded": True}
            if action == "b3-plan":
                # Reject a cancelled request before it can invalidate another
                # tab's active plan. /discard does not take the materials lock.
                request = self._previews.reserve(draft_id, body)
                self.studio.discard_replacements(draft)
                result = self._plan(draft, body)
                self._previews.bind(request, result.get("id"))
                return result
            self.studio.discard_replacements(draft)
            if side not in ("old", "new"):
                raise ValueError("请选择原件或替换件")
            if action == "b3-load":
                key = body.get("example")
                rec = _blank() if key == "manual" else demo_record(key)
                return self._bind(draft_id, side, Material(rec, example=key))
            if action == "b3-file":
                return self._bind(draft_id, side, self._file(body, draft_id, side))
            if action != "b3-vision":
                raise ValueError("未知的换型操作")
            material = self._card(draft_id, side, body.get("token"))
        # Do not hold the workspace or project lock during local inference.
        result = self._vision(material)
        with self._lock:
            self._card(draft_id, side, body.get("token"))
            self.studio.discard_replacements(draft)
            return self._bind(draft_id, side, result)
