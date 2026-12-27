from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..core.models import CircuitDesign
from ..core.units import api_angle_to_file_angle, mm_to_pcb_mil

_EDITIONS = ("lceda-pro", "easyeda-pro")
_OFFLINE_QUERIES = {
    ("--help",),
    ("format", "validate"),
    ("doc", "api"),
    ("doc", "format"),
    ("mode", "query"),
    ("session", "list"),
}


def _windows_registry_executables(exe_names: tuple[str, ...]) -> list[Path]:
    """Query Windows Uninstall registry keys for installed JLCEDA / EasyEDA Pro clients."""
    if os.name != "nt":
        return []
    try:
        import winreg
    except ImportError:
        return []
    found: list[Path] = []
    subkeys = (
        r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall",
        r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall",
    )
    for root_key in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        for subkey in subkeys:
            try:
                key = winreg.OpenKey(root_key, subkey)
            except OSError:
                continue
            with key:
                count = winreg.QueryInfoKey(key)[0]
                for idx in range(count):
                    try:
                        name = winreg.EnumKey(key, idx)
                        with winreg.OpenKey(key, name) as item:
                            loc, _ = winreg.QueryValueEx(item, "InstallLocation")
                    except OSError:
                        continue
                    if not isinstance(loc, str) or not loc.strip():
                        continue
                    base = Path(loc.strip().strip('"'))
                    for exe in exe_names:
                        candidate = base / exe
                        if candidate.is_file() and candidate not in found:
                            found.append(candidate)
    return found


def discover_lceda_executable(edition: str = "auto") -> str | None:
    """Find the mainland (lceda-pro) or international (easyeda-pro) client.

    Both editions share the same CLI, API and .eprj3 format.
    """
    if edition not in {"auto", "mainland", "international"}:
        raise ValueError(f"Unsupported edition: {edition}")
    env_vars = (
        ("LCEDA_PRO_PATH",)
        if edition == "mainland"
        else ("EASYEDA_PRO_PATH",)
        if edition == "international"
        else ("LCEDA_PRO_PATH", "EASYEDA_PRO_PATH")
    )
    for var in env_vars:
        override = os.environ.get(var)
        if override and Path(override).is_file():
            return str(Path(override).resolve())
    names = (
        ("lceda-pro",)
        if edition == "mainland"
        else ("easyeda-pro",)
        if edition == "international"
        else _EDITIONS
    )
    for name in names:
        if found := shutil.which(name):
            return found
    if os.name != "nt":
        candidates = []
        if edition in {"auto", "international"}:
            candidates.extend(
                (
                    Path("/Applications/EasyEDA-Pro.app/Contents/MacOS/easyeda-pro"),
                    Path("/opt/easyeda-pro/easyeda-pro"),
                )
            )
        if edition in {"auto", "mainland"}:
            candidates.extend(
                (
                    Path("/Applications/LCEDA-Pro.app/Contents/MacOS/lceda-pro"),
                    Path("/opt/lceda-pro/lceda-pro"),
                )
            )
        for path in candidates:
            if path.is_file():
                return str(path)
        return None
    exe_names = tuple(f"{n}.exe" for n in names)
    if reg_hits := _windows_registry_executables(exe_names):
        return str(reg_hits[0])
    folders: list[tuple[str, str]] = []
    if edition in {"auto", "mainland"}:
        folders.extend(
            (
                ("lceda-pro", "lceda-pro.exe"),
                ("lichuang/lceda-pro", "lceda-pro.exe"),
                ("Program Files/LCEDA-Pro", "lceda-pro.exe"),
            )
        )
    if edition in {"auto", "international"}:
        folders.extend(
            (
                ("easyeda-pro", "easyeda-pro.exe"),
                ("Program Files/EasyEDA-Pro", "easyeda-pro.exe"),
            )
        )
    for drive in ("C:/", "D:/", "E:/"):
        for folder, exe in folders:
            path = Path(drive, folder, exe)
            if path.is_file():
                return str(path)
    return None


def discover_lceda_editions() -> dict[str, str | None]:
    """Probe both mainland and international installations independently."""
    return {
        "mainland": discover_lceda_executable("mainland"),
        "international": discover_lceda_executable("international"),
    }


def international_fallback(executable: str) -> str | None:
    """Only auto-selected mainland commands may fall back, before opening a session."""
    if Path(executable).stem.lower() != "lceda-pro":
        return None
    override = os.environ.get("LCEDA_PRO_PATH")
    if override and Path(override).is_file():
        return None
    other = discover_lceda_executable("international")
    return other if other and Path(other).resolve() != Path(executable).resolve() else None


def require_closed_in_editors(project_dir: Path, preferred: str | None = None) -> None:
    """Check every detected edition before publishing over an existing project."""
    clients = [preferred, *discover_lceda_editions().values()]
    for executable in dict.fromkeys(clients):
        if executable:
            LcedaCliBridge(executable, dry_run=False).require_closed_project(project_dir)


def client_edition(executable: str | None) -> str:
    """Return 'international' for easyeda-pro, otherwise 'mainland'."""
    return (
        "international" if executable and "easyeda" in Path(executable).name.lower() else "mainland"
    )


@dataclass
class CliExecResult:
    ok: bool
    command: list[str]
    returncode: int
    stdout: str
    stderr: str
    dry_run: bool
    parsed_json: dict[str, Any] | None = None

    @property
    def format_report(self) -> dict[str, Any]:
        """Read a format-validation payload without assuming a successful CLI response."""
        value = (self.parsed_json or {}).get("value")
        return value if isinstance(value, dict) else {}

    @property
    def format_summary(self) -> dict[str, Any]:
        summary = self.format_report.get("summary")
        return summary if isinstance(summary, dict) else {}

    @property
    def format_problems(self) -> list[dict[str, Any]]:
        problems = self.format_report.get("problems")
        if not isinstance(problems, list):
            return []
        return [problem for problem in problems if isinstance(problem, dict)]


class ClientUnavailable(ValueError):
    """A client could not start or communicate, independent of circuit validation."""


class LcedaCliBridge:
    def __init__(
        self, executable: str | None = None, dry_run: bool = True, session_id: str | None = None
    ) -> None:
        self.auto_select = not executable and not dry_run and not session_id
        self.executable = executable or (not dry_run and discover_lceda_executable()) or "lceda-pro"
        self.edition = client_edition(self.executable)
        self.dry_run = dry_run
        self.session_id = session_id
        self.command_log: list[list[str]] = []

    @staticmethod
    def _value(result: CliExecResult):
        envelope = getattr(result, "parsed_json", None)
        if envelope is None:
            raise ClientUnavailable(
                getattr(result, "stderr", "") or "CLI returned no JSON envelope"
            )
        if not result.ok or envelope.get("ok") is not True or "value" not in envelope:
            reason = envelope.get("error") or result.stderr or "Invalid CLI response"
            raise ValueError(f"{result.command[1]}: {reason}")
        return envelope["value"]

    @contextmanager
    def headless(self, index: Path):
        try:
            opened = self._value(
                self.run_command(self.build_open_project_cmd(index, headless=True))
            )
        except ValueError as exc:
            raise ClientUnavailable(str(exc)) from exc
        session = opened["sessionId"]
        try:
            yield LcedaCliBridge(self.executable, dry_run=False, session_id=session)
        finally:
            closed = self.run_command(
                [self.executable, "session", "close", "--session", session, "--destroy", "true"]
            )
            if not closed.ok:
                self._value(closed)

    def run_mode(self, *, timeout: int = 30) -> str:
        value = self._value(self.run_command([self.executable, "mode", "query"], timeout=timeout))
        if not isinstance(value, dict) or value.get("mode") not in (
            "OFFLINE",
            "HALF_OFFLINE",
            "ONLINE",
        ):
            raise ValueError("客户端返回了未知运行模式")
        return value["mode"]

    def switch_run_mode(self, target: str) -> str:
        if target not in ("half_offline", "offline"):
            raise ValueError("仅支持切换至 half_offline 或 offline")
        value = self._value(
            self.run_command([self.executable, "mode", "switch", "--target", target], timeout=10)
        )
        if not isinstance(value, dict) or value.get("mode") != target.upper():
            raise ValueError(f"客户端没有切换到 {target}")
        return value["mode"]

    def invoke(self, code: str, args: dict | None = None, timeout: int = 90):
        # Put the payload in the source too, so large designs use the stdin transport.
        if args is not None:
            code = (
                "const input = "
                + json.dumps(args, ensure_ascii=True, allow_nan=False)
                + ";\n"
                + code
            )
        cmd = self.build_invoke_cmd(code)
        cmd.extend(["--timeout", str(timeout * 1000)])
        return self._value(self.run_command(cmd, timeout=timeout + 5))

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
        first = self.validate_file_official(sources[0])
        # Never turn a genuine validation error into a pass by trying another schema.
        if (
            self.auto_select
            and first.returncode
            and first.parsed_json is None
            and (other := international_fallback(self.executable))
        ):
            return LcedaCliBridge(other, dry_run=False).validate_project_official(project_dir)
        return [(sources[0], first), *((p, self.validate_file_official(p)) for p in sources[1:])]

    def build_session_list_cmd(self) -> list[str]:
        return [self.executable, "session", "list"]

    def project_session(self, index: Path, requested: str | None) -> str:
        result = self.run_command(self.build_session_list_cmd())
        sessions = (result.parsed_json or {}).get("value")
        if not result.ok or not isinstance(sessions, list):
            raise ValueError("Could not read EDA sessions")
        matches = [
            str(s["sessionId"])
            for s in sessions
            if s.get("path")
            and s.get("status") != "closed"
            and Path(s["path"]).resolve() == index.resolve()
            and (requested is None or str(s["sessionId"]) == requested)
        ]
        if len(matches) != 1:
            raise ValueError("Open this project in EDA and select its session with --session")
        return matches[0]

    def require_closed_project(self, project_dir: Path) -> None:
        """Check session paths before replacing a previously exported project."""
        result = self.run_command(self.build_session_list_cmd())
        sessions = (result.parsed_json or {}).get("value")
        if not result.ok or not isinstance(sessions, list):
            raise ValueError("Cannot verify EDA sessions for the existing destination")
        root = project_dir.resolve()
        for session in sessions:
            if session.get("status") == "closed":
                continue
            path = session.get("path")
            if path and Path(path).resolve().is_relative_to(root):
                raise ValueError(f"Destination project is open in the EDA client: {root}")

    def validate_file_official(self, target_path: Path) -> CliExecResult:
        result = self.run_command(self.build_format_validate_cmd(target_path))
        if result.ok and not result.dry_run:
            errors = result.format_summary.get("error")
            result.ok = (
                result.format_report.get("ok") is not False and type(errors) is int and errors == 0
            )
        return result

    def build_invoke_cmd(
        self,
        js_code: str,
        args: dict[str, Any] | None = None,
        ext_uuid: str = "eda",
        *,
        session_id: str | None = None,
    ) -> list[str]:
        cmd = [self.executable, "invoke"]
        if session_id or self.session_id:
            cmd.extend(["--session", session_id or self.session_id])
        cmd.extend(["--ext-uuid", ext_uuid])
        if args is not None:
            cmd.extend(["--args", json.dumps(args, ensure_ascii=False)])
        return [*cmd, "--code", js_code]

    def apply_pcb_placement_live(
        self, design: CircuitDesign, session_id: str | None = None
    ) -> tuple[CliExecResult, CliExecResult]:
        if not design.components:
            raise ValueError("Cannot place an empty design")
        source = getattr(design, "_eprj3_source", None)
        guard = ""
        if source:
            pcb = json.dumps(source.main("PCB").uuid)
            guard = f"""
const target = {pcb};
let tab;
for (let attempt = 0; attempt < 40 && !tab; attempt++) {{
    tab = await eda.dmt_EditorControl.openDocument(target);
    if (!tab) await new Promise(resolve => setTimeout(resolve, 500));
}}
if (!tab || !await eda.dmt_EditorControl.activateDocument(tab) ||
    !await eda.dmt_EditorControl.waitForDocumentReady(tab) ||
    (await eda.dmt_SelectControl.getCurrentDocumentInfo())?.uuid !== target)
    throw new Error('Could not open target PCB tab');
"""

        def invoke(js):
            return self.run_command(
                self.build_invoke_cmd(guard + js, session_id=session_id), timeout=70
            )

        placement = invoke(self.generate_pcb_place_js(design))
        health = invoke(self.generate_health_probe_js())
        if not self.dry_run:
            placed = (placement.parsed_json or {}).get("value")
            placement.ok = (
                placement.ok
                and isinstance(placed, dict)
                and placed.get("placed") == len(design.components)
            )
            counts = (health.parsed_json or {}).get("value")
            metrics = ("componentCount", "netCount", "ratlineCount", "drcLeafCount")
            health.ok = (
                health.ok
                and isinstance(counts, dict)
                and counts.get("ok") is True
                and all(type(counts.get(k)) is int for k in metrics)
                and counts["componentCount"] > 0
                and counts["netCount"] > 0
                and counts["ratlineCount"] == counts["drcLeafCount"] == 0
            )
        return placement, health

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
        editor = cmd[0] == self.executable or Path(cmd[0]).stem.casefold() in _EDITIONS
        if (
            editor
            and os.getenv("EDA_PERSONA_OFFLINE_ONLY") == "1"
            and tuple(cmd[1:3]) not in _OFFLINE_QUERIES
        ):
            return CliExecResult(
                False, cmd, 126, "", "离线运行仅支持只读查询与文件格式校验。", False
            )
        try:
            stdin = None
            if "--code" in cmd and len(subprocess.list2cmdline(cmd)) > 24000:
                offset = cmd.index("--code")
                stdin = cmd[offset + 1]
                cmd[offset : offset + 2] = ["--code-file", "-"]
            result = subprocess.run(
                cmd,
                # Windows can report a null executable in the Popen audit
                # event unless it is supplied independently of the argv.
                executable=cmd[0] if editor else None,
                input=stdin,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            # Windows may supply text after draining the pipe. Other platforms
            # can include an incomplete UTF-8 sequence in a byte buffer.
            partial = exc.stdout or ""
            output = partial if isinstance(partial, str) else partial.decode("utf-8", "replace")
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
