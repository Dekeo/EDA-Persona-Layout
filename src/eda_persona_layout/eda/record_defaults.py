"""Required body fields for records authored by the v4 folder-project writer."""

from typing import Any

_STROKE = {
    "strokeColor": None,
    "strokeWidth": None,
    "strokeStyle": None,
    "fillColor": None,
    "fillStyle": None,
}
_TEXT = {
    "rotation": 0,
    "color": None,
    "fillColor": None,
    "fontFamily": None,
    "fontSize": None,
    "underline": None,
    "italic": None,
    "fontWeight": None,
    "align": "LEFT_BOTTOM",
    "zIndex": 0,
}
_SCH = {
    "COMPONENT": {"zIndex": 0},
    "LINE": _STROKE,
    "ATTR": {**_TEXT, "keyVisible": False, "x": None, "y": None},
    "RECT": {**_STROKE, "locked": False, "zIndex": 0, "rotation": 0, "radiusX": 0, "radiusY": 0},
    "TEXT": {**_TEXT, "strikeout": False},
}
_PCB = {
    "META": {"parent": ""},
    "CANVAS": {
        "snapXSize": 5,
        "snapYSize": 5,
        "gridType": "OUTLETS",
        "multiGridType": "NONE",
        "highlightValue": 0.5,
        "layerBrightness": "NORMAL",
    },
    "COMPONENT": {"groupId": 0, "locked": False, "zIndex": -1, "footprintPrimitives": True},
    "POLY": {"groupId": 0, "locked": False, "zIndex": -1, "netName": ""},
    "NET": {
        "equalLengthGroupName": None,
        "differentialName": None,
        "specialColor": None,
        "isPositiveNet": False,
    },
    "PAD_NET": {"padLen": 0},
    "ATTR": {
        "locked": False,
        "zIndex": 0,
        "layerId": 3,
        "x": None,
        "y": None,
        "keyVisible": False,
        "valueVisible": True,
        "fontFamily": "default",
        "fontSize": 45,
        "strokeWidth": 6,
        "bold": False,
        "italic": False,
        "origin": "LEFT_BOTTOM",
        "angle": 0,
        "reverse": False,
        "expansion": 0,
        "mirror": False,
    },
}


_SCH_COORDINATES = {
    "ATTR",
    "TEXT",
    "PIN",
    "COMPONENT",
    "CANVAS",
    "LINE",
    "ARC",
    "OBJ",
    "TABLE",
    "CIRCLE",
    "ELLIPSE",
    "RECT",
    "MASK_REGION",
    "POLY",
    "BEZIER",
    "BUSENTRY",
    "BUS",
}


def mark_schematic_coordinates(doc_type: str, kind: str, body: dict[str, Any]) -> None:
    if (
        doc_type in {"SCH", "SCH_PAGE", "SIM_SCH", "SIMULATION", "SYMBOL"}
        and kind in _SCH_COORDINATES
    ):
        body.setdefault("yAxisDirection", "up")


def complete_record(doc_type: str, kind: str, body: dict[str, Any]) -> None:
    mark_schematic_coordinates(doc_type, kind, body)
    if kind == "META":
        body.setdefault("source", "")
        body.setdefault("zIndex", 1)
    table = _PCB if doc_type in ("PCB", "FOOTPRINT") else _SCH
    for key, default in table.get(kind, {}).items():
        body.setdefault(key, default)
