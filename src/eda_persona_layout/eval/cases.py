"""Discover, execute and verify the shared acceptance cases."""

from pathlib import Path
from tempfile import mkdtemp
from time import perf_counter
from typing import Any, Literal

from pydantic import Field

from ..agents.orchestrator import HardwareWorkflowOrchestrator
from ..core.models import Model
from ..eda.cli_bridge import LcedaCliBridge, discover_lceda_executable
from ..eda.eprj3 import publish_files
from ..llm.provider import UnifiedLLMClient
from ..resources import bundled_directory
from .scenarios import SCENARIOS

Kind = Literal["normal", "edge"]


class CaseDefinition(Model):
    case_id: str = Field(pattern=r"^[a-zA-Z0-9_-]+$")
    kind: Kind
    title: str
    description: str
    mode: str
    input: dict[str, Any]
    expected: dict[str, Any] = Field(min_length=1)
    directory: Path = Field(default=Path("."), exclude=True)

    def asset(self, key):
        path = (self.directory / self.input[key]).resolve()
        if not path.is_relative_to(self.directory.resolve()):
            raise ValueError(f"Asset outside case directory: {key}")
        return path


class CaseRunResult(Model):
    case_id: str
    kind: Kind
    title: str
    passed: bool = False
    exit_code: int = 0
    duration_ms: float = 0
    metrics: dict[str, Any] = Field(default_factory=dict)
    artifacts: dict[str, str] = Field(default_factory=dict)
    official_validate_ok: bool | None = None
    errors: list[str] = Field(default_factory=list)


class SuiteRunReport(Model):
    results: list[CaseRunResult]
    passed_normal: int
    passed_edge: int
    duration_ms: float
    generation_tasks: int = 0
    model_successes: int = 0


def _attribute(case, result, client, calls):
    """A completed workflow is not sufficient evidence for model credit."""
    data = result.metrics.get("generation") or {}
    asked = case.mode == "wish"
    requests = client.request_count - calls
    proposals = data.get("proposals", [])
    fallback = any(p.get("fallback") for p in proposals)
    method = data.get("method", "incomplete" if asked else "rules")
    adopted = data.get("adopted", False) and bool(proposals)
    source = "fallback" if fallback else method
    local = result.metrics.get("local_generation") or {}
    if hasattr(client, "settings") and hasattr(client, "records"):
        local = {"settings": client.settings, "calls": client.records[calls:]}
        result.metrics["local_generation"] = local
    last = proposals[-1] if proposals else {}
    digest = last.get("response_sha256")
    matched = bool(
        digest and last.get("request") and calls < last["request"] <= client.request_count
    )
    if local:
        matched = (
            matched
            and local["settings"].get("process_owned")
            and any(
                row["valid_json"]
                and row["response_sha256"] == digest
                and row["request"] == last["request"]
                and not row["truncated"]
                for row in local["calls"]
            )
        )
    sources = [digest] if digest else []
    if review := last.get("terminal_review"):
        records = local.get("calls", [])
        sources = [r.get("response_sha256") for r in records]
        matched = bool(
            matched
            and len(records) == 2
            and requests == 2
            and review["status"] == "verified"
            and review["initial_selection_sha256"] == records[0].get("json_sha256")
            and review["patch_sha256"] == records[1].get("json_sha256")
            and review["effective_sha256"] == last["assembly"]["selection_sha256"]
            and all(
                r.get("received")
                and r.get("valid_json")
                and not r.get("truncated")
                and r.get("response_json")
                and r.get("response_sha256")
                for r in records
            )
        )
    result.metrics.update(
        model_requests=requests,
        generation_task=asked,
        generation_source=source,
        model_replies=sum(c["received"] for c in local["calls"]) if local else None,
        adopted_response=digest if adopted else None,
        adopted_responses=sources if adopted else [],
        model_success=bool(
            asked
            and result.passed
            and requests
            and client.config.api_style != "mock"
            and adopted
            and source in {"direct", "modules", "terminals"}
            and matched
            and result.artifacts.get("eprj3")
        ),
    )


def resolve_cases_dir(cases_dir: Path) -> Path:
    """Fall back to the bundled suite only when the default directory is absent."""
    if cases_dir == Path("cases") and not cases_dir.exists():
        return bundled_directory("cases") or cases_dir
    return cases_dir


def discover_cases(cases_dir: Path) -> list[CaseDefinition]:
    cases_dir = resolve_cases_dir(cases_dir)
    cases = []
    for path in sorted(cases_dir.glob("*/case.json")):
        case = CaseDefinition.model_validate_json(path.read_bytes())
        case.directory = path.parent.resolve()
        cases.append(case)
    if not cases:
        raise ValueError(f"No case.json found under {cases_dir}")
    if len({c.case_id.casefold() for c in cases}) != len(cases):
        raise ValueError("Duplicate case IDs")
    return cases


def select_cases(cases, case_ids=None):
    if not case_ids:
        return cases
    missing = set(case_ids) - {c.case_id for c in cases}
    if missing:
        raise ValueError(f"Unknown cases: {', '.join(sorted(missing))}")
    return [c for c in cases if c.case_id in case_ids]


def _matches(actual, expected):
    if isinstance(expected, dict):
        if not expected or expected.keys() - {"min", "max"} or not isinstance(actual, (float, int)):
            return False
        return expected.get("min", float("-inf")) <= actual <= expected.get("max", float("inf"))
    return actual == expected


def run_case(
    case_def: CaseDefinition,
    output_root: Path,
    client: UnifiedLLMClient,
    critic_client: UnifiedLLMClient | None = None,
    verify_official_format: bool = True,
) -> CaseRunResult:
    start = perf_counter()
    result = CaseRunResult(**case_def.model_dump(include={"case_id", "kind", "title"}))
    calls = client.request_count
    try:
        root = output_root.resolve() / case_def.case_id
        try:
            root.mkdir(parents=True)
        except FileExistsError:
            # Preserve prior evidence and avoid editing a project opened in the GUI.
            root = Path(mkdtemp(prefix=case_def.case_id + "-", dir=output_root.resolve()))
        scenario = SCENARIOS.get(case_def.mode)
        if not scenario:
            raise ValueError(f"Unknown case mode: {case_def.mode}")
        scenario(case_def, root, HardwareWorkflowOrchestrator(client, critic_client), result)
        for key, expected in case_def.expected.items():
            actual = result.exit_code if key == "exit_code" else result.metrics.get(key)
            if not _matches(actual, expected):
                result.errors.append(f"{key}: expected {expected}, observed {actual}")
        for name, path in result.artifacts.items():
            if not Path(path).is_file() or Path(path).stat().st_size == 0:
                result.errors.append(f"Missing artifact: {name}")
        if verify_official_format and (exe := discover_lceda_executable()):
            result.official_validate_ok = False
            reports = {}
            valid = True
            for path, validation in LcedaCliBridge(exe, dry_run=False).validate_project_official(
                root
            ):
                rel = path.relative_to(root).as_posix()
                reports[rel] = validation.format_summary
                if not validation.ok:
                    valid = False
                    result.errors.append(
                        f"format validate {rel}: {validation.stderr or validation.stdout}"
                    )
            result.metrics["official_files"] = reports
            result.official_validate_ok = valid if reports else None
    except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError) as exc:
        result.errors.append(str(exc))
    result.passed = not result.errors
    if result.errors and result.exit_code == 0:
        result.exit_code = 1
    _attribute(case_def, result, client, calls)
    result.duration_ms = round((perf_counter() - start) * 1000, 2)
    return result


def run_all_cases(
    cases_dir: Path,
    output_root: Path,
    client: UnifiedLLMClient,
    critic_client: UnifiedLLMClient | None = None,
    verify_official_format: bool = True,
    case_ids: list[str] | None = None,
) -> SuiteRunReport:
    start = perf_counter()
    cases = select_cases(discover_cases(cases_dir), case_ids)
    results = [
        run_case(case, output_root, client, critic_client, verify_official_format) for case in cases
    ]
    report = SuiteRunReport(
        results=results,
        passed_normal=sum(r.passed and r.kind == "normal" for r in results),
        passed_edge=sum(r.passed and r.kind == "edge" for r in results),
        generation_tasks=sum(r.metrics["generation_task"] for r in results),
        model_successes=sum(r.metrics["model_success"] for r in results),
        duration_ms=round((perf_counter() - start) * 1000, 2),
    )
    output_root.mkdir(parents=True, exist_ok=True)
    publish_files(
        output_root, {Path("suite_report.json"): report.model_dump_json(indent=2).encode()}
    )
    return report
