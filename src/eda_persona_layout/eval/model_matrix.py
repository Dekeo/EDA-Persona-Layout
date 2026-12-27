"""Run a frozen selection of acceptance cases for each configured provider."""

import hashlib
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from pydantic import ConfigDict, Field, ValidationError

from .. import __version__
from ..core.models import Model
from ..eda.eprj3 import publish_files
from ..llm.provider import ProviderConfig, UnifiedLLMClient
from .cases import CaseRunResult, discover_cases, run_case, select_cases


class MatrixProvider(ProviderConfig):
    model_config = ConfigDict(extra="forbid")
    vendor: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_-]*$")
    model: str = Field(min_length=1)


class MatrixConfig(Model):
    model_config = ConfigDict(extra="forbid")
    models: list[MatrixProvider] = Field(min_length=1)
    case_ids: list[str] | None = None


class ModelRun(Model):
    app_version: str = __version__
    vendor: str
    model: str
    api_style: str
    profile_name: str | None = None
    passed_all: bool
    passed_cases: int
    total_cases: int
    total_latency_ms: float
    total_prompt_tokens: int
    total_completion_tokens: int
    model_requests: int
    reported_models: list[str]
    repro_command: str
    cases: list[CaseRunResult]
    generation_tasks: int = 0
    model_successes: int = 0


class MatrixReport(Model):
    run_id: str
    app_version: str = __version__
    case_ids: list[str]
    total_vendors: int
    passed_vendors: int
    models: list[ModelRun]


def _ps_quote(arg):
    return "'" + str(arg).replace("'", "''") + "'"


def _vendor_file(vendor):
    name = vendor.lower()
    if (
        re.fullmatch(r"[a-z0-9][a-z0-9_-]*", name)
        and name != "summary"
        and not Path(name).is_reserved()
        and len(name) < 128
    ):
        return name
    return "~" + hashlib.sha256(name.encode()).hexdigest()[:20]


def _command(config, cases_dir, out, provider, cases, verify, active):
    if config is not None:
        source = ["--config", _ps_quote(config)]
    elif active:
        source = ["--provider", "active"]
    else:
        source = ["--from-saved"]
    args = [
        "eda-persona eval-models",
        *source,
        "--cases-dir",
        _ps_quote(cases_dir),
        "--out",
        _ps_quote(out),
        "--only-vendor",
        _ps_quote(provider.vendor),
        "--only-model",
        _ps_quote(provider.model),
    ]
    if not config and not active and provider.name:
        args.extend(["--only-profile", _ps_quote(provider.name)])
    for case in cases:
        args.extend(["--case", _ps_quote(case.case_id)])
    if not verify:
        args.append("--skip-official-validate")
    return " ".join(args)


def _markdown(report, run_dir):
    lines = [
        "# 模型兼容性实测矩阵",
        "",
        f"作品版本 `{report.app_version}` · 运行 `{report.run_id}`",
        "",
        f"配置覆盖 {report.total_vendors} 个厂商标识。实际调用模型并通过全部所选案例的厂商共 {report.passed_vendors} 家，按厂商去重。mock 单列为离线基线。",
        "",
        "耗时包含求解、文件读写与已启用的官方校验。token 为服务端返回的用量，含架构校正轮次。",
        "",
        "| 厂商 | 配置模型 | 服务端模型版本 | 协议 | 通过 | 耗时 ms | 输入 / 输出 token | 模型请求 |",
        "| --- | --- | --- | --- | ---: | ---: | ---: | ---: |",
    ]
    for m in report.models:
        observed = ", ".join(m.reported_models) or "未提供"
        lines.append(
            f"| {m.vendor} | {m.model} | {observed} | {m.api_style} | {m.passed_cases}/{m.total_cases} | {m.total_latency_ms:.0f} | {m.total_prompt_tokens} / {m.total_completion_tokens} | {m.model_requests} |"
        )
    for m in report.models:
        lines.extend(
            [
                "",
                f"## {m.profile_name or m.vendor} · {m.model}",
                "",
                f"逐案记录与产物路径见 `{(run_dir / (_vendor_file(m.vendor) + '.json')).as_posix()}`。",
                "",
                f"流程通过 {m.passed_cases}/{m.total_cases}。真实生成通过 {m.model_successes}/{m.generation_tasks}。无生成任务时不计模型成绩。",
                "",
                "| 案例 | 结果 | 退出码 | 官方格式校验 | 模型请求 | 来源 | 模型生成通过 |",
                "| --- | --- | ---: | --- | ---: | --- | --- |",
            ]
        )
        for r in m.cases:
            validation = {True: "通过", False: "失败", None: "未执行"}[r.official_validate_ok]
            lines.append(
                f"| `{r.case_id}` | {'通过' if r.passed else '失败'} | {r.exit_code} | {validation} | "
                f"{r.metrics['model_requests']} | {r.metrics.get('generation_source', '待核')} | "
                f"{'是' if r.metrics.get('model_success') else '未计入'} |"
            )
        lines.extend(["", "复现命令（PowerShell）", "", "```powershell", m.repro_command, "```"])
    return "\n".join(lines) + "\n"


class ModelMatrixEvaluator:
    def __init__(self, client_factory=UnifiedLLMClient):
        self.client_factory = client_factory

    def run(
        self,
        config: Path | None = None,
        out: Path = Path("benchmarks/runs"),
        *,
        entries: list[ProviderConfig] | None = None,
        active: bool = False,
        only_profile: str | None = None,
        cases_dir: Path = Path("cases"),
        only_vendor: str | None = None,
        only_model: str | None = None,
        case_ids: list[str] | None = None,
        markdown_out: Path = Path("benchmarks/BOARDFIT_MODEL_COMPATIBILITY.md"),
        verify_official_format: bool = True,
    ) -> MatrixReport:
        if (config is None) == (entries is None):
            raise ValueError("Select exactly one provider source")
        if config is not None:
            try:
                settings = MatrixConfig.model_validate_json(config.read_bytes())
            except ValidationError as exc:
                raise ValueError(str(exc.errors(include_input=False, include_url=False))) from None
            entries = [
                entry
                for profile in settings.models
                for entry in (profile.evaluation_models() if profile.models else [profile])
            ]
            case_ids = case_ids or settings.case_ids
        providers = [
            p
            for p in entries
            if (not only_vendor or p.vendor.lower() == only_vendor.lower())
            and (not only_model or p.model == only_model)
            and (not only_profile or p.name == only_profile)
        ]
        if not providers:
            raise ValueError("No models match the selection")
        cases = select_cases(discover_cases(cases_dir), case_ids)
        secrets = {s for p in entries for s in p.secrets()}

        def redact(s):
            for secret in sorted(secrets, key=len, reverse=True):
                s = s.replace(secret, "[REDACTED]")
            return s

        # Redact string values before JSON escaping (keys can contain quotes or backslashes).
        def sanitized(value):
            if isinstance(value, str):
                return redact(value)
            if isinstance(value, dict):
                return {redact(k): sanitized(v) for k, v in value.items()}
            if isinstance(value, list):
                return [sanitized(v) for v in value]
            return value

        run_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ-") + uuid4().hex[:8]
        root = out / run_id
        root.mkdir(parents=True, exist_ok=False)
        runs = []
        for index, provider in enumerate(providers, 1):
            vendor = _vendor_file(redact(provider.vendor))
            client = self.client_factory(provider)
            results = [
                run_case(
                    c,
                    root / vendor / str(index),
                    client,
                    verify_official_format=verify_official_format,
                )
                for c in cases
            ]
            passed = sum(r.passed for r in results)
            run = ModelRun(
                vendor=provider.vendor,
                profile_name=provider.name,
                model=provider.model,
                api_style=provider.api_style,
                passed_all=passed == len(cases),
                passed_cases=passed,
                total_cases=len(cases),
                total_latency_ms=round(sum(r.duration_ms for r in results), 2),
                model_requests=client.request_count,
                generation_tasks=sum(r.metrics.get("generation_task", False) for r in results),
                model_successes=sum(r.metrics.get("model_success", False) for r in results),
                total_prompt_tokens=client.total_prompt_tokens,
                total_completion_tokens=client.total_completion_tokens,
                reported_models=sorted(client.reported_models),
                repro_command=_command(
                    config,
                    cases_dir,
                    out,
                    provider,
                    cases,
                    verify_official_format,
                    active,
                ),
                cases=results,
            )

            runs.append(ModelRun.model_validate(sanitized(run.model_dump(mode="json"))))
            group = [
                r.model_dump(mode="json")
                for r in runs
                if r.vendor.lower() == runs[-1].vendor.lower()
            ]
            publish_files(
                root,
                {
                    Path(redact(vendor) + ".json"): json.dumps(
                        group, ensure_ascii=False, indent=2
                    ).encode()
                },
            )
        report = MatrixReport(
            run_id=run_id,
            case_ids=[c.case_id for c in cases],
            total_vendors=len({r.vendor.lower() for r in runs}),
            passed_vendors=len(
                {
                    r.vendor.lower()
                    for r in runs
                    if r.passed_all
                    and r.model_successes
                    and r.model_successes == r.generation_tasks
                }
            ),
            models=runs,
        )
        publish_files(root, {Path("summary.json"): report.model_dump_json(indent=2).encode()})
        publish_files(
            markdown_out.parent, {Path(markdown_out.name): redact(_markdown(report, root)).encode()}
        )
        return report
