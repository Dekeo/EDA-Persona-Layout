from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..core.models import CircuitDesign
from ..core.units import api_angle_to_file_angle, mm_to_pcb_mil


def discover_lceda_executable() -> str | None:
    override = os.environ.get("LCEDA_PRO_PATH")
    if override and Path(override).is_file():
        return str(Path(override).resolve())
    found = shutil.which("lceda-pro")
    if found or os.name != "nt":
        return found
    for drive in ("C:/", "D:/", "E:/"):
        for folder in ("lceda-pro", "lichuang/lceda-pro", "Program Files/LCEDA-Pro"):
            path = Path(drive, folder, "lceda-pro.exe")
            if path.is_file():
                return str(path)
    return None


@dataclass
class CliExecResult:
    ok: bool
    command: list[str]
    returncode: int
    stdout: str
    stderr: str
    dry_run: bool
    parsed_json: dict[str, Any] | None = None


class LcedaCliBridge:
    def __init__(
        self, executable: str | None = None, dry_run: bool = True, session_id: str | None = None
    ) -> None:
        self.executable = executable or (not dry_run and discover_lceda_executable()) or "lceda-pro"
        self.dry_run = dry_run
        self.session_id = session_id
        self.command_log: list[list[str]] = []

    def build_doctor_cmd(self) -> list[str]:
        return [self.executable, "doctor"]

    def build_format_validate_cmd(self, target_path: Path) -> list[str]:
        return [self.executable, "format", "validate", str(target_path)]

    def build_open_project_cmd(self, project_path: Path, headless: bool = False) -> list[str]:
        cmd = [self.executable, "open", "--path", str(project_path.resolve())]
        return [*cmd, "--headless", "true"] if headless else cmd

    def validate_project_official(self, project_dir: Path) -> list[tuple[Path, CliExecResult]]:
        sources = sorted(
            p
            for p in project_dir.rglob("*")
            if p.is_file() and p.suffix.lower() in {".esch2", ".ecfg", ".epcb2"}
        )
        if not sources:
            raise ValueError(f"No EDA source streams in {project_dir}")
        return [(p, self.validate_file_official(p)) for p in sources]

    def build_session_list_cmd(self) -> list[str]:
        return [self.executable, "session", "list"]

    def require_closed_project(self, project_dir: Path) -> None:
        """Check session paths before replacing a previously exported project."""
        result = self.run_command(self.build_session_list_cmd())
        sessions = (result.parsed_json or {}).get("value")
        if not result.ok or not isinstance(sessions, list):
            raise ValueError("Cannot verify EDA sessions for the existing destination")
        root = project_dir.resolve()
        for session in sessions:
            path = session.get("path")
            if path and Path(path).resolve().is_relative_to(root):
                raise ValueError(f"Destination project is open in the EDA client: {root}")

    def validate_file_official(self, target_path: Path) -> CliExecResult:
        result = self.run_command(self.build_format_validate_cmd(target_path))
        if result.ok and not result.dry_run:
            value = (result.parsed_json or {}).get("value", {})
            result.ok = value.get("ok") is not False and value.get("summary", {}).get("error") == 0
        return result

    def build_invoke_cmd(
        self, js_code: str, args: dict[str, Any] | None = None, ext_uuid: str = "eda"
    ) -> list[str]:
        cmd = [self.executable, "invoke"]
        if self.session_id:
            cmd.extend(["--session", self.session_id])
        cmd.extend(["--ext-uuid", ext_uuid])
        if args is not None:
            cmd.extend(["--args", json.dumps(args, ensure_ascii=False)])
        return [*cmd, "--code", js_code]

    @staticmethod
    def generate_pcb_place_js(design: CircuitDesign) -> str:
        placements = [
            {
                "ref": c.designator,
                "x": mm_to_pcb_mil(c.pcb_pos.x),
                "y": mm_to_pcb_mil(c.pcb_pos.y),
                "layer": 1 if c.layer == "top" else 2,
                "rotation": api_angle_to_file_angle(c.pcb_rotation),
            }
            for c in design.components
        ]
        return (
            "const placements = "
            + json.dumps(placements, allow_nan=False)
            + ";\n"
            + """
const byRef = new Map();
for (const c of await eda.pcb_PrimitiveComponent.getAll()) {
    const ref = c.getState_Designator();
    if (byRef.has(ref)) throw new Error('Duplicate PCB designator: ' + ref);
    byRef.set(ref, c.getState_PrimitiveId());
}
const {groupId} = await eda.pcb_Document.beginCommandGroup('Place components');
try {
    for (const {ref, ...properties} of placements) {
        if (!byRef.has(ref)) throw new Error('Missing PCB component: ' + ref);
        const result = await eda.pcb_PrimitiveComponent.modify(byRef.get(ref), properties);
        if (!result) throw new Error('Placement failed for ' + ref);
    }
    if (!await eda.pcb_Document.commitCommandGroup(groupId)) {
        throw new Error('Could not commit placement');
    }
} catch (error) {
    await eda.pcb_Document.rollbackCommandGroup(groupId);
    throw error;
}
return {placed: placements.length};
""".strip()
        )

    @staticmethod
    def generate_health_probe_js() -> str:
        return """
const componentCount = (await eda.pcb_PrimitiveComponent.getAll()).length;
const netCount = (await eda.pcb_Net.getAllNetsName()).filter(Boolean).length;
let ratlineCount = 0;
let page = await eda.pcb_Document.getRatlines();
const cursors = new Set();
while (true) {
    if (Number.isInteger(page.total)) { ratlineCount = page.total; break; }
    ratlineCount += page.items.length;
    if (!page.hasMore) break;
    if (!page.nextCursor || cursors.has(page.nextCursor)) throw new Error('Invalid page cursor');
    cursors.add(page.nextCursor);
    page = await eda.pcb_Document.getRatlines({cursor: page.nextCursor});
}
function countLeaves(node) {
    if (Array.isArray(node)) return node.reduce((sum, item) => sum + countLeaves(item), 0);
    if (!node || typeof node !== 'object') throw new Error('Unexpected DRC result');
    if (Array.isArray(node.list)) return countLeaves(node.list);
    if (Array.isArray(node.children)) return countLeaves(node.children);
    return 1;
}
const violations = await eda.pcb_Drc.check(true, false, true);
if (!Array.isArray(violations)) throw new Error('Expected verbose DRC results');
const drcLeafCount = countLeaves(violations);
const ok = componentCount > 0 && netCount > 0 && drcLeafCount === 0 && ratlineCount === 0;
return {componentCount, netCount, ratlineCount, drcLeafCount, ok};
""".strip()

    @staticmethod
    def generate_netlist_export_js() -> str:
        return "return await eda.sch_Netlist.getNetlist('JLCEDA');"

    def run_command(self, cmd: list[str], timeout: int = 30) -> CliExecResult:
        cmd = list(cmd)
        self.command_log.append(cmd.copy())
        if self.dry_run:
            logging.getLogger(__name__).info("Dry run: %r", cmd)
            data = {"ok": True, "dry_run": True}
            return CliExecResult(True, cmd, 0, json.dumps(data), "", True, data)
        try:
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            output = (exc.stdout or b"").decode("utf-8", errors="replace")
            return CliExecResult(False, cmd, 124, output, f"Timed out after {timeout}s", False)
        except OSError as exc:
            return CliExecResult(False, cmd, 127, "", str(exc), False)
        parsed = None
        for candidate in [result.stdout, *reversed(result.stdout.splitlines())]:
            try:
                value = json.loads(candidate.lstrip("\ufeff"))
            except ValueError:
                continue
            if isinstance(value, dict):
                parsed = value
                break
        ok = result.returncode == 0 and (parsed is None or parsed.get("ok") is not False)
        return CliExecResult(
            ok, cmd, result.returncode, result.stdout, result.stderr, False, parsed
        )
