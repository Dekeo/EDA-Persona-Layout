"""Install the bundled Agent Skill into a host's skills directory."""

import os
from importlib.metadata import distribution
from pathlib import Path

from .eda.eprj3 import publish_files

NAME = "eda-persona-layout"
HOSTS = {
    "codex": ".codex/skills",
    "claude": ".claude/skills",
    "antigravity": ".gemini/config/skills",
}


def _source() -> Path:
    if override := os.getenv("EDA_PERSONA_SKILL_DIR"):
        return Path(override)
    checkout = Path(__file__).resolve().parents[2] / "skills" / NAME
    if (checkout / "SKILL.md").is_file():
        return checkout
    package = distribution(NAME)
    for file in package.files or ():
        if file.as_posix().endswith(f"share/{NAME}/skills/{NAME}/SKILL.md"):
            return Path(package.locate_file(file)).parent
    raise ValueError("Skill resources missing. Reinstall eda-persona-layout.")


def install_skill(target: str, dest: Path | None, force: bool) -> Path:
    if target not in {*HOSTS, "custom"}:
        raise ValueError("Choose codex, claude, antigravity or custom")
    if target == "custom" and dest is None:
        raise ValueError("--target custom requires --dest <skills-directory>")
    destination = (dest if dest is not None else Path.home() / HOSTS[target]).expanduser() / NAME
    if destination.exists() and not force:
        raise ValueError("Skill already exists. Use --force to update it.")
    source = _source()
    if not (source / "SKILL.md").is_file():
        raise ValueError("SKILL.md missing from skill source")
    files = {p.relative_to(source): p.read_bytes() for p in source.rglob("*") if p.is_file()}
    publish_files(destination, files)
    return destination
