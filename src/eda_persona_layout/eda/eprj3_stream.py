"""Codec for EasyEDA Pro's header || body | stream."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any
from uuid import uuid4

from .record_defaults import complete_record

Body = dict[str, Any]


class Eprj3FormatError(ValueError):
    """A malformed stream, document or project index."""


def _invalid_number(token: str) -> None:
    raise Eprj3FormatError(f"invalid JSON number {token}")


def _unique_object(fields):
    # Collapsing duplicates on read could erase supplier or geometry data on
    # the next write. This is distinct from repeated record IDs in a stream.
    result = dict(fields)
    if len(result) != len(fields):
        seen = set()
        for name, _ in fields:
            if name in seen:
                raise Eprj3FormatError(f"JSON 属性重复 · {name}")
            seen.add(name)
    return result


_DECODER = json.JSONDecoder(parse_constant=_invalid_number, object_pairs_hook=_unique_object)
_EXACT = json.JSONDecoder(
    parse_float=Decimal, parse_constant=_invalid_number, object_pairs_hook=_unique_object
)


def parse_index(raw: bytes) -> Body:
    result = _DECODER.decode(raw.decode("utf-8-sig"))
    if not isinstance(result, dict):
        raise Eprj3FormatError("Expected a single project index object")
    return result


@dataclass
class StreamRecord:
    header: dict[str, Any]
    body: dict[str, Any] | None
    is_tombstone: bool = False


@dataclass
class DocumentBlock:
    doc_type: str
    uuid: str
    records: list[StreamRecord]
    _original: str = field(default="", init=False, compare=False, repr=False)
    _canonical: str = field(default="", init=False, compare=False, repr=False)

    def active(self, kind: str) -> Iterator[tuple[str, dict[str, Any]]]:
        for rec in self.records:
            if rec.header["type"] == kind and rec.body is not None and not rec.is_tombstone:
                yield str(rec.header.get("id", "")), rec.body


def parse_stream_line(
    line: str, line_number: int = 1, *, exact_numbers: bool = False
) -> StreamRecord | None:
    text = line.removeprefix("\ufeff").strip()
    if not text:
        return None
    try:
        header, end = _DECODER.raw_decode(text)
        if not isinstance(header, dict) or not isinstance(header.get("type"), str):
            raise Eprj3FormatError("expected a header object with a type")
        tail = text[end:].lstrip()
        if not tail.startswith("||"):
            raise ValueError("expected || after header")
        payload = tail[2:].strip()
        if payload in ("", "|"):
            return StreamRecord(header, None, True)
        decoder = _EXACT if exact_numbers else _DECODER
        body = decoder.decode(payload.removesuffix("|"))
        if not isinstance(body, dict):
            raise Eprj3FormatError("expected a body object")
        return StreamRecord(header, body)
    except ValueError as exc:
        raise Eprj3FormatError(f"line {line_number}: {exc}") from exc


def compact(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def serialize_stream_record(record: StreamRecord) -> str:
    if record.body is None and not record.is_tombstone:
        raise Eprj3FormatError("missing body on a live record")
    body = "" if record.is_tombstone else compact(record.body)
    return f"{compact(record.header)}||{body}|"


def _canonical(block: DocumentBlock) -> str:
    return "".join(serialize_stream_record(rec) + "\n" for rec in block.records)


def parse_document_blocks(text: str) -> list[DocumentBlock]:
    blocks: list[DocumentBlock] = []
    raw: list[str] = []
    # Split only at LF: U+2028 and U+0085 are legal characters inside JSON strings.
    lines = text.split("\n")
    for index, line in enumerate(lines, 1):
        rec = parse_stream_line(line, index)
        if rec is not None and rec.header["type"] == "DOCHEAD" and not rec.is_tombstone:
            body = rec.body or {}
            if not all(isinstance(body.get(k), str) and body[k] for k in ("docType", "uuid")):
                raise Eprj3FormatError(f"line {index}: DOCHEAD missing docType or uuid")
            if blocks:
                blocks[-1]._original = "".join(raw)
                raw = []
            blocks.append(DocumentBlock(body["docType"], body["uuid"], []))
        raw.append(line + ("\n" if index < len(lines) else ""))
        if rec is not None:
            if not blocks:
                raise Eprj3FormatError(f"line {index}: expected DOCHEAD before records")
            blocks[-1].records.append(rec)
    if not blocks:
        raise Eprj3FormatError("line 1: missing DOCHEAD")
    blocks[-1]._original = "".join(raw)
    for block in blocks:
        block._canonical = _canonical(block)
    return blocks


def serialize_document_blocks(blocks: list[DocumentBlock]) -> str:
    parts: list[str] = []
    for block in blocks:
        encoded = _canonical(block)
        part = block._original if encoded == block._canonical else encoded
        if parts and not parts[-1].endswith("\n"):
            parts.append("\n")
        parts.append(part)
    return "".join(parts)


def _new_id() -> str:
    return uuid4().hex[:16]


def _document(kind: str) -> DocumentBlock:
    uid = _new_id()
    return DocumentBlock(
        kind,
        uid,
        [
            StreamRecord(
                {"type": "DOCHEAD", "ticket": 1},
                {
                    "docType": kind,
                    "uuid": uid,
                    "client": "eda-persona-layout",
                    "editVersion": "4.1.93",
                },
            )
        ],
    )


class _Editor:
    def __init__(self, block: DocumentBlock) -> None:
        self.block = block
        self.ticket = max(int(r.header.get("ticket", 0)) for r in block.records)

    def add(self, kind: str, body: Body, uid: str | None = None) -> str:
        complete_record(self.block.doc_type, kind, body)
        self.ticket += 1
        uid = uid or _new_id()
        header = {"type": kind, "ticket": self.ticket, "id": uid}
        self.block.records.append(StreamRecord(header, body))
        return uid

    def remove(self, predicate: Callable[[str, str, Body], bool]) -> None:
        self.block.records[:] = [
            r
            for r in self.block.records
            if r.body is None
            or not predicate(r.header["type"], str(r.header.get("id", "")), r.body)
        ]
