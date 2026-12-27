"""Identity of logical terminals, independent of native package pad geometry."""

from collections.abc import Iterable
from unicodedata import category


def pin_number(value: object) -> str | None:
    """Model JSON may use integers or strings. Never synthesize an identifier."""
    if type(value) is int:
        return str(value)
    if not isinstance(value, str):
        return None
    number = value.strip()
    if not number or any(c.isspace() or category(c) in {"Cc", "Cf", "Cs"} for c in number):
        return None
    return number


def pin_errors(ref: str, numbers: Iterable, *, raw=False) -> list[str]:
    errors = []
    seen = {}
    for i, value in enumerate(numbers):
        key = pin_number(value)
        where = f"{ref}.pins[{i}].number"
        if key is None or (not raw and key != value):
            errors.append(f"{where}: missing or invalid logical pin number {value!r}")
        elif key in seen:
            errors.append(f"{where}: duplicate pin {key!r} (also pins[{seen[key]}])")
        else:
            seen[key] = i
    return errors


def check_model_pins(parts):
    """Check the untrusted array before aliases, defaults or mechanical policies."""
    for i, part in enumerate(parts):
        if not isinstance(part, dict):
            continue  # A typed ComponentSpec is checked again at the domain boundary.
        ref = part.get("designator") or f"components[{i}]"
        mechanical = str(part.get("role", "")).strip().lower() in {"mounting_hole", "hole"}
        pins = part.get("pins", [])
        if not isinstance(pins, list) or (not pins and not mechanical):
            raise ValueError(f"{ref}.pins: missing logical pin table")
        numbers = (
            p.get("number") if isinstance(p, dict) else getattr(p, "number", None) for p in pins
        )
        if errors := pin_errors(ref, numbers, raw=True):
            raise ValueError(" / ".join(errors))
