"""Deterministic, synthetic mechanical drawings. No fonts or customer files required.

Coordinates exposed to the inspector are normalized rectangles, top-left origin.
The drawings are deliberately not to scale. Only printed measurements are evidence.
"""

from dataclasses import dataclass
from html import escape
from typing import NamedTuple


class Callout(NamedTuple):
    code: str
    title: str
    label: str


CALLOUTS = {
    "mouth_width": Callout("W", "插口宽度", "Mouth width"),
    "mouth_height": Callout("H", "插口高度", "Mouth height"),
    "offset": Callout("D", "沿边偏移（局部 +Y）", "Center shift Y"),
    "center_z": Callout("Z", "中心距安装面", "Center above PCB"),
    "reach": Callout("L", "原点到插接面（沿 −X）", "Origin to face"),
    "projection": Callout("P", "相对板边伸出量", "Beyond board"),
    "body_x": Callout("X", "本体外形 X", "Body length X"),
    "body_y": Callout("Y", "本体外形 Y", "Body width Y"),
    "body_z": Callout("T", "本体高度", "Body height"),
}
WIDTH, HEIGHT = 1000, 740
DARK, TEAL, PALE, SLATE = "#142d43", "#006c69", "#ecf5f6", "#436079"


@dataclass(frozen=True)
class Drawing:
    model: str
    numbers: dict
    tolerance: float = 0.03
    mounting_note: str = "NO SHIELD PINS    /    NO LOCATING HOLES    /    NO SLOT"
    pattern_name: str = "BF-6P"
    contact_note: str = "USB-C   /   POWER   6P"

    def labels(self):
        for n, (name, callout) in enumerate(CALLOUTS.items()):
            col, row = divmod(n, 3)
            x, y = 32 + col * 319, 409 + row * 57
            yield name, callout, x, y

    def regions(self):
        def region(x, y, w, h):
            return [round(v, 6) for v in (x / WIDTH, y / HEIGHT, w / WIDTH, h / HEIGHT)]

        return {
            **{key: region(x, y, 300, 53) for key, _, x, y in self.labels()},
            "model": region(22, 12, 300, 54),
            "tolerance": region(578, 13, 394, 53),
            "mount": region(23, 588, 956, 115),
        }

    def scene(self):
        yield "rect", (0, 0, WIDTH, 78), DARK
        yield "text", (32, 51, self.model, 31, True), "#ffffff"
        yield "text", (304, 48, self.contact_note, 19, True), "#ffffff"
        yield (
            "text",
            (607, 48, f"UNIT  mm      TOL.  +/- {self.tolerance:.2f} mm", 22, True),
            "#ffffff",
        )
        yield "text", (32, 115, "01     FRONT   /   +Y TO RIGHT", 17, True), TEAL
        yield "text", (547, 115, "02     SIDE   /   -X TO LEFT", 17, True), TEAL
        yield "line", (505, 104, 505, 388, 1), "#c7d8de"

        def line(x, y, x2, y2, width=1.5, color=SLATE):
            return "line", (x, y, x2, y2, width), color

        def box(x, y, w, h, color):
            yield "rect", (x, y, w, h), color
            for a, b, c, d in (
                (x, y, x + w, y),
                (x + w, y, x + w, y + h),
                (x + w, y + h, x, y + h),
                (x, y + h, x, y),
            ):
                yield line(a, b, c, d, 2, DARK)

        def dim(x1, y1, x2, y2, letter, dx=0, dy=-8):
            yield line(x1, y1, x2, y2, 1.7, TEAL)
            for sign, x, y in ((1, x1, y1), (-1, x2, y2)):
                for side in (1, -1):
                    vx, vy = (7 * sign, 3 * side) if y1 == y2 else (3 * side, 7 * sign)
                    yield line(x, y, x + vx, y + vy, 1.5, TEAL)
            yield "text", ((x1 + x2) / 2 + dx - 6, (y1 + y2) / 2 + dy, letter, 20, True), TEAL

        yield from box(59, 202, 359, 131, PALE)
        yield from box(111, 219, 285, 96, "#ffffff")
        yield from box(138, 261, 231, 12, DARK)
        yield from box(38, 333, 404, 14, "#c4e1dc")
        yield from box(574, 202, 296, 131, PALE)
        yield from box(574, 219, 135, 96, "#ffffff")
        yield from box(591, 333, 364, 14, "#c4e1dc")
        yield line(574, 267, 924, 267, 1, TEAL)
        yield line(111, 216, 111, 155, 1)
        yield line(396, 216, 396, 155, 1)
        yield from dim(111, 165, 396, 165, "W")
        yield line(396, 219, 462, 219, 1)
        yield line(396, 315, 462, 315, 1)
        yield from dim(451, 219, 451, 315, "H", 17, 6)
        yield line(222, 189, 222, 368, 1)
        yield line(254, 189, 254, 368, 1, TEAL)
        yield from dim(222, 365, 254, 365, "D", 0, 23)
        yield line(574, 143, 574, 363, 1)
        yield line(722, 177, 722, 352, 1)
        yield line(870, 143, 870, 199, 1)
        yield from dim(574, 153, 870, 153, "X")
        yield from dim(574, 189, 722, 189, "L")
        yield from dim(925, 267, 925, 333, "Z", 17, 7)
        yield from dim(890, 202, 890, 333, "T", 14, -12)
        yield line(591, 329, 591, 369, 1)
        yield from dim(574, 365, 591, 365, "P", -15, 7)
        yield "text", (650, 376, "PCB   /   MOUNTING PLANE", 15, True), SLATE
        yield "text", (37, 376, "PCB", 15, True), SLATE
        for key, field, x, y in self.labels():
            yield "rect", (x, y, 300, 50), PALE
            yield "text", (x + 10, y + 33, field.code, 22, True), TEAL
            yield "text", (x + 43, y + 32, field.label, 16, False), DARK
            value = self.numbers.get(key)
            val = (
                "N/A"
                if value is None
                else format(value, "+.2f" if key in ("offset", "projection") else ".2f")
            )
            yield "text", (x + 216, y + 34, val, 24, True), DARK
        yield "line", (32, 599, 969, 599, 1), "#c7d8de"
        yield (
            "text",
            (
                32,
                626,
                "TOP SMT     /     DATUM  O = LAND PATTERN CENTER     /     FACE  -X",
                18,
                True,
            ),
            DARK,
        )
        yield (
            "text",
            (
                32,
                654,
                f"PATTERN  {self.pattern_name}    |    A5 CC1     B5 CC2     A9 B9 VBUS     A12 B12 GND",
                17,
                False,
            ),
            SLATE,
        )
        yield (
            "text",
            (32, 679, self.mounting_note, 16, True),
            SLATE,
        )
        yield "rect", (0, 700, WIDTH, 40), DARK
        yield (
            "text",
            (
                32,
                726,
                "BOARDFIT     /     SYNTHETIC DEMO DATA     /     NOT FOR PRODUCTION",
                15,
                True,
            ),
            "#ffffff",
        )
        yield "text", (826, 726, "NOT TO SCALE", 15, True), "#ffffff"

    def svg(self):
        rows = [
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH} {HEIGHT}">',
            '<rect width="100%" height="100%" fill="white"/>',
        ]
        for kind, args, color in self.scene():
            if kind == "line":
                x, y, a, b, w = args
                rows.append(
                    f'<line x1="{x}" y1="{y}" x2="{a}" y2="{b}" stroke="{color}" stroke-width="{w}"/>'
                )
            elif kind == "rect":
                x, y, w, h = args
                rows.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="{color}"/>')
            else:
                x, y, t, size, bold = args
                weight = "bold" if bold else "normal"
                rows.append(
                    f'<text x="{x}" y="{y}" font-family="Arial,sans-serif" font-size="{size}" font-weight="{weight}" fill="{color}">{escape(t)}</text>'
                )
        return "".join([*rows, "</svg>"])

    def content(self):
        ops = []
        for kind, args, color in self.scene():
            rgb = " ".join(f"{n / 255:.4f}" for n in bytes.fromhex(color[1:]))
            if kind == "rect":
                x, y, w, h = args
                ops.append(f"{rgb} rg {x} {HEIGHT - y - h} {w} {h} re f")
            elif kind == "line":
                x, y, a, b, w = args
                ops.append(f"{rgb} RG {w} w {x} {HEIGHT - y} m {a} {HEIGHT - b} l S")
            else:
                x, y, t, size, bold = args
                literal = t.encode("ascii").hex()
                ops.append(
                    f"{rgb} rg BT /F{int(bold)} {size} Tf {x} {HEIGHT - y} Td <{literal}> Tj ET"
                )
        return "\n".join(ops).encode("ascii")


def drawing_pdf(*pages):
    """Small PDF with standard fonts for the dependency-free training fixtures."""
    if not pages:
        raise ValueError("至少需要一张机械图")
    kids = " ".join(f"{5 + 2 * i} 0 R" for i in range(len(pages)))
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>".encode(),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>",
    ]
    for page in pages:
        content = page.content()
        objects.extend(
            [
                (
                    f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {WIDTH} {HEIGHT}] "
                    f"/Resources << /Font << /F0 3 0 R /F1 4 0 R >> >> /Contents {len(objects) + 2} 0 R >>"
                ).encode(),
                f"<< /Length {len(content)} >>\nstream\n".encode() + content + b"\nendstream",
            ]
        )
    pdf = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objects, 1):
        offsets.append(len(pdf))
        pdf.extend(f"{i} 0 obj\n".encode() + body + b"\nendobj\n")
    start = len(pdf)
    pdf.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    for offset in offsets:
        pdf.extend(f"{offset:010d} 00000 n \n".encode())
    pdf.extend(
        f"trailer\n<< /Root 1 0 R /Size {len(objects) + 1} >>\nstartxref\n{start}\n%%EOF\n".encode()
    )
    return bytes(pdf)
