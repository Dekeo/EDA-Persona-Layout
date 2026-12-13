"""Read-only Gerber inspection. Unknown artwork must go to review, never be guessed."""

import io
import math
import re
from pathlib import PurePosixPath
from zipfile import BadZipFile, ZipFile
from zlib import error as ZlibError

LAYERS = {
    "top_copper": r"\.gtl$|(?:^|[_-])top(?:layer|[_-]?copper)\.",
    "bottom_copper": r"\.gbl$|(?:^|[_-])bottom(?:layer|[_-]?copper)\.",
    "outline": r"\.(?:gko|gm1)$|outline|edge[._-]?cuts",
    "top_mask": r"\.gts$|top[_-]?(?:solder[_-]?)?mask",
    "bottom_mask": r"\.gbs$|bottom[_-]?(?:solder[_-]?)?mask",
    "drill": r"\.(drl|xln|exc|excellon)$|excellon",
}


def _outline(text):
    """Absolute RS-274X lines and multi-quadrant arcs, including omitted zeroes and modal XY."""
    fmt = re.search(r"%FS([LT])AX(\d)(\d)Y\2\3\*%", text)
    unit = re.search(r"%MO(MM|IN)\*%", text)
    if not fmt or not unit or re.search(r"G(?:74|91)\*|%(?:SR|MI|SF|IR)", text):
        raise ValueError("unsupported outline")
    scale = 25.4 if unit[1] == "IN" else 1

    def coordinate(raw):
        if "." in raw:
            return float(raw) * scale
        if fmt[1] == "T":
            sign = "-" if raw.startswith("-") else ""
            raw = sign + raw.lstrip("+-").ljust(int(fmt[2]) + int(fmt[3]), "0")
        return int(raw) * scale / 10 ** int(fmt[3])

    points = []
    last = mode = op = None
    start = None
    for instruction in text.upper().replace("%", "").split("*"):
        cmd = instruction.strip()
        if not cmd or cmd.startswith(("G04", "G4 ", "ADD", "FS", "MO", "TF", "TA", "TD")):
            continue
        if m := re.match(r"G0?([123])(?=[XYIJ]|$)", cmd):
            mode = int(m[1])
        if m := re.search(r"D0?([123])$", cmd):
            op = int(m[1])
        coords = {k: coordinate(v) for k, v in re.findall(r"([XYIJ])([+-]?\d+(?:\.\d+)?)", cmd)}
        if not coords:
            continue
        end = (
            coords.get("X", last[0] if last else None),
            coords.get("Y", last[1] if last else None),
        )
        if None in end or op not in (1, 2):
            raise ValueError("ambiguous outline")
        if op == 2:
            if start and math.dist(start, last) > 0.005:
                raise ValueError("open contour")
            start = end
        elif last:
            points.extend((last, end))
            if mode in (2, 3):
                if not coords.keys() & {"I", "J"}:
                    raise ValueError("missing arc centre")
                cx, cy = last[0] + coords.get("I", 0), last[1] + coords.get("J", 0)
                radius = math.dist(last, (cx, cy))
                if abs(radius - math.dist(end, (cx, cy))) > 0.005:
                    raise ValueError("invalid arc")
                sign = 1 if mode == 3 else -1
                a = math.atan2(last[1] - cy, last[0] - cx)
                b = math.atan2(end[1] - cy, end[0] - cx)
                sweep = ((b - a) * sign) % math.tau or math.tau
                for angle in (0, math.pi / 2, math.pi, 3 * math.pi / 2):
                    if ((angle - a) * sign) % math.tau <= sweep:
                        points.append(
                            (cx + radius * math.cos(angle), cy + radius * math.sin(angle))
                        )
        else:
            raise ValueError("missing start")
        last = end
    if not start or not points or math.dist(start, last) > 0.005 or "M02*" not in text:
        raise ValueError("incomplete outline")
    return [max(axis) - min(axis) for axis in zip(*points)]


def inspect_gerber(blob: bytes, expected_mm) -> dict:
    result = {"layers": {}, "expected_mm": list(expected_mm), "tolerance_mm": 0.05, "issues": []}
    layers = result["layers"]
    outlines = []
    try:
        with ZipFile(io.BytesIO(blob)) as archive:
            entries = archive.infolist()
            if len(entries) > 1024 or sum(e.file_size for e in entries) > 256 * 1024 * 1024:
                return {**result, "issues": ["needs_manual_review"]}
            for entry in entries:
                if entry.is_dir():
                    continue
                data = archive.read(entry)  # Includes CRC, also for unrecognised layers.
                name = PurePosixPath(entry.filename).name.lower()
                if not data.strip():
                    result["issues"].append("empty_layer:" + name)
                    continue
                for kind, pattern in LAYERS.items():
                    if re.search(pattern, name) or (
                        kind == "drill" and data.lstrip().startswith(b"M48")
                    ):
                        layers.setdefault(kind, []).append(entry.filename)
                        if kind == "outline":
                            outlines.append(data)
                        elif kind == "drill":
                            if b"M48" not in data or b"M30" not in data:
                                result["issues"].append("needs_manual_review")
                        elif b"M02*" not in data:
                            result["issues"].append("needs_manual_review")
                        break
    except (BadZipFile, ValueError, RuntimeError, OSError, EOFError, ZlibError):
        return {**result, "issues": ["corrupt_zip"]}
    result["issues"].extend("missing_" + key for key in LAYERS if key not in layers)
    if outlines:
        try:
            if len(outlines) != 1:
                raise ValueError
            size = _outline(outlines[0].decode("ascii", "replace"))
            result["outline_mm"] = size
            if not all(math.isfinite(v) and v > 0 for v in size):
                del result["outline_mm"]
                raise ValueError
            if any(abs(a - b) > result["tolerance_mm"] for a, b in zip(size, expected_mm)):
                result["issues"].append("outline_size_mismatch")
        except (ValueError, OverflowError):
            result["issues"].append("needs_manual_review")
    return result
