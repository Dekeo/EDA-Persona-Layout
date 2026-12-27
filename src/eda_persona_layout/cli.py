"""Command-line entry points for offline EasyEDA Pro projects."""

import json
import os
import re
import subprocess
import sys
import webbrowser
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from .agents.orchestrator import HardwareWorkflowOrchestrator, route_offline_design
from .agents.schemas import DesignBrief
from .core.models import (
    BoardOutline,
    CircuitDesign,
    ComponentSpec,
    NetConnection,
    NetLabel,
    PinDef,
    Point2D,
    PowerRailSpec,
    Role,
    WireSegment,
)
from .core.revision_diff import compare_revisions, load_revision_inputs
from .critic.critic import CriticReport, DesignCritic
from .eda.cli_bridge import LcedaCliBridge, client_edition, discover_lceda_executable
from .eda.eprj3 import Eprj3IO
from .eda.svg_preview import (
    render_comparison_svg,
    render_enclosure_overlay_svg,
    render_pcb_svg,
    render_schematic_svg,
)
from .eval.cases import run_all_cases
from .eval.model_matrix import ModelMatrixEvaluator
from .eval.sync_acceptance import sync_model_matrix_to_acceptance
from .extensions import plugins, skills
from .firmware.workflow import firmware_check
from .llm.provider import BUILTIN_PROVIDERS, ProviderConfig, UnifiedLLMClient, resolve_provider
from .llm.store import ProviderStoreManager
from .placement.constraints import EnclosureProfile
from .placement.enclosure_handoff import (
    build_enclosure_spec,
    export_openscad_shell,
    write_enclosure_spec,
)
from .placement.extractor import ConstraintExtractor
from .placement.metrics import compare_layouts, evaluate_layout
from .placement.solver import PhysicsEnclosurePlacer, generate_baseline_layout
from .simulation.optimizer import SimulationRequest
from .simulation.workflow import run_simulation
from .skill_install import install_skill

app = typer.Typer(no_args_is_help=True, pretty_exceptions_show_locals=False)
console = Console()
plugin_app = typer.Typer(no_args_is_help=True, help="Manage local declarative plugins.")
skill_app = typer.Typer(no_args_is_help=True, help="Manage workbench Agent Skills.")
app.add_typer(plugin_app, name="plugins")
app.add_typer(skill_app, name="skills")


def _extension_command(operation, *args):
    try:
        result = operation(*args)
    except (OSError, ValueError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    typer.echo(json.dumps(result, ensure_ascii=False, indent=2))


@plugin_app.command("list")
def plugins_list():
    _extension_command(plugins.list_plugins)


@plugin_app.command("install")
def plugins_install(path: Path, overwrite: bool = False):
    _extension_command(plugins.install_plugin, path, overwrite)


@plugin_app.command("enable")
def plugins_enable(plugin_id: str):
    _extension_command(plugins.set_plugin_enabled, plugin_id, True)


@plugin_app.command("disable")
def plugins_disable(plugin_id: str):
    _extension_command(plugins.set_plugin_enabled, plugin_id, False)


@plugin_app.command("remove")
def plugins_remove(plugin_id: str):
    _extension_command(plugins.remove_plugin, plugin_id)


@skill_app.command("list")
def skills_list():
    _extension_command(skills.list_skills)


@skill_app.command("import")
def skills_import(path: Path, overwrite: bool = False):
    _extension_command(skills.import_skill_from_dir, path, overwrite)


@skill_app.command("enable")
def skills_enable(skill_id: str):
    _extension_command(skills.set_skill_enabled, skill_id, True)


@skill_app.command("disable")
def skills_disable(skill_id: str):
    _extension_command(skills.set_skill_enabled, skill_id, False)


@skill_app.command("remove")
def skills_remove(skill_id: str):
    _extension_command(skills.remove_skill, skill_id)


@app.command("simulate-rc")
def simulate_rc(
    rev_dir: Path,
    refs: Annotated[str, typer.Option("--refs")],
    input_net: Annotated[str, typer.Option("--input")],
    output_net: Annotated[str, typer.Option("--output")],
    ground: str = "GND",
    target_hz: float | None = None,
    candidates: str = "",
    capacitor_candidates: str = "",
    lock: str = "",
    load_confirmed: bool = False,
    load_ohm: float | None = None,
    out: Path | None = None,
):
    """Measure a selected RC branch with local ngspice. Values are comma-separated."""

    def split(values):
        return [item.strip() for item in values.split(",") if item.strip()]

    try:
        request = SimulationRequest(
            refs=split(refs),
            input_net=input_net,
            output_net=output_net,
            ground_net=ground,
            target_hz=target_hz,
            candidates=split(candidates),
            capacitor_candidates=split(capacitor_candidates),
            locked_refs=split(lock),
            load_confirmed=load_confirmed,
            load_ohm=load_ohm,
        )
        result = run_simulation(rev_dir, request, out=out)
    except (ValueError, OSError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    result["job_dir"] = str(((out or rev_dir / "simulation") / result["job_id"]).resolve())
    typer.echo(json.dumps(result, ensure_ascii=False, indent=2))
    if result["status"] != "ok":
        raise typer.Exit(1)


@app.command("firmware-check")
def firmware_check_command(
    run_or_rev_dir: Path,
    build: Annotated[bool, typer.Option("--build")] = False,
    out: Annotated[Path | None, typer.Option("--out")] = None,
):
    """Check and generate firmware for this revision. Optionally compile with Arm GCC."""
    try:
        result = firmware_check(run_or_rev_dir.resolve(), generate=True, build=build, out=out)
    except (ValueError, OSError, KeyError, TypeError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    typer.echo(json.dumps(result, ensure_ascii=False, indent=2))
    if not result["pinmap"]["can_generate"] or (
        build and result["build"]["compile_status"] != "passed"
    ):
        raise typer.Exit(1)


@app.command("diff-revisions")
def diff_revisions(
    base_dir: Path,
    target_dir: Path,
    out: Annotated[Path | None, typer.Option("--out")] = None,
) -> None:
    """Compare two revision directories without editing either. Print JSON or write --out."""

    def inputs(folder, other, default):
        # A legacy session root is v1 even when it is the second CLI argument.
        match = re.match(r"rev_?([1-9][0-9]*)(?:_|$)", folder.name)
        rev = int(match[1]) if match else (1 if other.parent == folder else default)
        return load_revision_inputs(folder, rev, direct=True)

    try:
        base, target = base_dir.resolve(), target_dir.resolve()
        report = compare_revisions(inputs(base, target, 1), inputs(target, base, 2))
        if out is None:
            typer.echo(report.model_dump_json(indent=2))
            return
        if any(out.resolve().is_relative_to(p) for p in (base, target)) or (
            out.exists() and out.stat().st_nlink > 1
        ):
            raise ValueError("--out must be separate from both revision directories")
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(report.model_dump_json(indent=2) + "\n", encoding="utf-8")
    except (OSError, RuntimeError, ValueError) as exc:
        raise typer.BadParameter(str(exc)) from exc


@app.command("check-assembly")
def check_assembly_command(rev_dir: Path, out: Path | None = None):
    """Reconstruct a closed assembly and write assembly_report.json."""
    from .manufacturing.workflow import run_assembly

    try:
        report = run_assembly(rev_dir, out)
    except (ValueError, OSError, KeyError, TypeError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    typer.echo(json.dumps(report, ensure_ascii=False))
    if report["status"] not in ("passed", "not_applicable"):
        raise typer.Exit(1)


@app.command("verify-delivery")
def verify_delivery_command(
    rev_dir: Path,
    scope: Annotated[str, typer.Option("--scope", help="pcb_only | pcba | full_assembly")],
    price_table: Path | None = None,
    plugin_price_table: str | None = None,
    boards: Annotated[int, typer.Option("--boards", min=1)] = 10,
    out: Path | None = None,
):
    """Check one accepted revision and write cost, assembly and delivery JSON."""
    from decimal import Decimal

    from .manufacturing.workflow import run_delivery

    try:
        params = {}
        if plugin_price_table is not None:
            if price_table:
                raise ValueError("请单独指定一张已启用的插件报价表")
            params["price_table_id"] = plugin_price_table
        if price_table:
            data = json.loads(price_table.read_bytes(), parse_float=Decimal)
            params = {"price_table": data} if isinstance(data, list) else data
            if not isinstance(params, dict) or params.keys() & {"scope", "rev", "out", "rev_dir"}:
                raise ValueError("无效的价格表参数")
        params["board_count"] = boards
        result = run_delivery(rev_dir.resolve(), scope=scope, out=out, **params)
    except (ValueError, OSError, KeyError, TypeError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    typer.echo(json.dumps(result["delivery_manifest"], ensure_ascii=False))
    if not result["delivery_manifest"]["released"]:
        raise typer.Exit(1)


@app.command("export-mfg")
def export_mfg_command(project: Path):
    """Export native BOM, Gerber, pick-and-place and STEP beside a delivered project."""
    from .eda.native_builder import export_mfg

    index = project / f"{project.name}.eprj3" if project.is_dir() else project
    try:
        import json

        folder = export_mfg(index)
        console.print(str(folder))
        if json.loads((folder / "export.json").read_bytes())["step_scope"] == "board_only":
            console.print("客户端未返回装配体模型，board.step 仅含板体。")
    except (OSError, ValueError) as exc:
        console.print(str(exc), markup=False)
        raise typer.Exit(1) from exc


_LocalModel = Annotated[
    str | None,
    typer.Option("--local-model", help="仅本机 qwen3-vl:4b 或 GGUF 文件，须指定 --generation"),
]
_Generation = Annotated[
    str | None,
    typer.Option(
        "--generation",
        help="modules 由模型选模块，terminals 固定器件、模型逐脚选网，direct 由模型生成元件与引脚",
    ),
]
_LocalTimeout = Annotated[
    float | None, typer.Option("--local-timeout", help="本机单次推理秒数，默认组合 480、直接 900")
]
_ReviewTerminals = Annotated[
    bool,
    typer.Option(
        "--review-terminals", help="逐脚模式下，允许模型对功能检查失败的端子组额外复查一次"
    ),
]


def _local_progress(phase, entry):
    if phase == "start":
        console.print(f"本机 {entry['mode']} · 第 {entry['request']} 次请求")
    elif phase == "end":
        status = entry.get("error") or "收到 JSON，待电气和回读复验"
        console.print(f"{entry['seconds']:.2f} s · {status}", markup=False)


@contextmanager
def _generation_session(
    provider,
    model,
    base_url,
    local_model,
    generation,
    timeout,
    out,
    *,
    critic=None,
    review_terminals=False,
):
    if review_terminals and (local_model is None or generation != "terminals"):
        raise ValueError("仅本机逐脚选网模式 --generation terminals 支持端子复查")
    if local_model is None:
        if generation is not None or timeout is not None:
            raise ValueError("请同时指定 --local-model 和 --generation")
        yield UnifiedLLMClient(resolve_provider(provider, model, base_url)), out
        return
    if provider != "mock" or any(p is not None for p in (model, base_url, critic)):
        raise ValueError("本机生成不允许额外指定服务、地址、模型或评审模型")
    if generation not in {"direct", "modules", "terminals"}:
        raise ValueError("--local-model 需要 --generation modules、terminals 或 direct")
    from .boardfit.store import output_path
    from .llm.circuit_gguf import circuit_model

    target = output_path(out)
    if target.exists():
        raise ValueError("为保留已有结果，本机生成请指定尚不存在的新输出目录")
    if timeout is None:
        timeout = 900 if generation == "direct" else 480
    with circuit_model(
        local_model,
        generation,
        timeout=timeout,
        on_record=_local_progress,
        **({"terminal_review": True} if review_terminals else {}),
    ) as client:
        console.print("本机权重 SHA-256 " + client.settings["weight_sha256"], soft_wrap=True)
        yield client, target


@app.command("run-cases")
def run_cases_command(
    cases_dir: Path = Path("cases"),
    out: Path = Path("outputs/cases"),
    case_ids: Annotated[list[str] | None, typer.Option("--case")] = None,
    provider: str = "mock",
    model: str | None = None,
    base_url: str | None = None,
    skip_official_validate: bool = False,
    local_model: _LocalModel = None,
    generation: _Generation = None,
    local_timeout: _LocalTimeout = None,
    review_terminals: _ReviewTerminals = False,
):
    """Run the selected standard acceptance cases and write suite_report.json."""
    try:
        if local_model is not None:
            from .boardfit.store import local_path
            from .eval.cases import resolve_cases_dir

            cases_dir = local_path(resolve_cases_dir(cases_dir))
        with _generation_session(
            provider,
            model,
            base_url,
            local_model,
            generation,
            local_timeout,
            out,
            review_terminals=review_terminals,
        ) as (client, target):
            report = run_all_cases(
                cases_dir,
                target,
                client,
                case_ids=case_ids,
                verify_official_format=not skip_official_validate,
            )
    except (ValueError, OSError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    table = Table("Case", "Kind", "Result", "Exit", "Official", "ms")
    for r in report.results:
        table.add_row(
            r.case_id,
            r.kind,
            "PASS" if r.passed else "FAIL",
            str(r.exit_code),
            {True: "PASS", False: "FAIL", None: "SKIP"}[r.official_validate_ok],
            f"{r.duration_ms:.0f}",
        )
    console.print(table)
    for r in report.results:
        for error in r.errors:
            console.print(f"{r.case_id} · {error}", markup=False)
    passed = report.passed_normal + report.passed_edge
    console.print(
        f"{passed}/{len(report.results)} passed · {out / 'suite_report.json'}", markup=False
    )
    if local_model is not None:
        console.print(
            f"流程通过 {passed}/{len(report.results)} · 生成任务 {report.generation_tasks} · "
            f"本机模型实际采用且通过 {report.model_successes} · 请求 {client.request_count}"
        )
    if passed != len(report.results):
        raise typer.Exit(1)


@app.command("eval-models")
def eval_models_command(
    config: Annotated[Path | None, typer.Option()] = None,
    from_saved: bool = False,
    provider: str | None = None,
    only_profile: str | None = None,
    out: Path = Path("benchmarks/runs"),
    cases_dir: Path = Path("cases"),
    only_vendor: str | None = None,
    only_model: str | None = None,
    case_ids: Annotated[list[str] | None, typer.Option("--case")] = None,
    markdown_out: Path = Path("benchmarks/BOARDFIT_MODEL_COMPATIBILITY.md"),
    skip_official_validate: bool = False,
):
    """Benchmark configured models on the same cases and generate a Chinese report."""
    try:
        if sum((config is not None, from_saved, provider is not None)) != 1:
            raise ValueError("Select --config, --from-saved or --provider active")
        if provider and provider != "active":
            raise ValueError("Use --provider active for the active profile")
        entries = ProviderStoreManager().export_eval_entries() if from_saved else None
        if provider:
            entries = resolve_provider(provider).evaluation_models()
        report = ModelMatrixEvaluator().run(
            config,
            out,
            cases_dir=cases_dir,
            entries=entries,
            active=provider == "active",
            only_profile=only_profile,
            only_vendor=only_vendor,
            only_model=only_model,
            case_ids=case_ids,
            markdown_out=markdown_out,
            verify_official_format=not skip_official_validate,
        )
    except (ValueError, OSError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    for m in report.models:
        console.print(f"{m.vendor} · {m.model} · {m.passed_cases}/{m.total_cases}", markup=False)
    console.print(str(out / report.run_id / "summary.json"), markup=False)
    console.print(str(markdown_out), markup=False)
    if not all(m.passed_all for m in report.models):
        raise typer.Exit(1)


@app.command("format-check")
def format_check(
    project_dir: Path,
    edition: Annotated[str, typer.Option(help="auto, mainland, international or both")] = "auto",
):
    """Run the official validator on every schematic, configuration and PCB stream."""
    root = (
        project_dir.parent
        if project_dir.is_file() and project_dir.suffix.lower() == ".eprj3"
        else project_dir
    )
    try:
        results = []
        for name in ("mainland", "international") if edition == "both" else (edition,):
            executable = None
            if name != "auto":
                executable = discover_lceda_executable(name)
                if not executable:
                    raise ValueError(f"未检测到指定版本的 EDA 客户端 ({name})")
            results.extend(
                LcedaCliBridge(executable, dry_run=False).validate_project_official(root)
            )
    except (ValueError, OSError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    table = Table("Edition", "File", "Result", "error", "warning", "info")
    for path, r in results:
        summary = r.format_summary
        table.add_row(
            client_edition(r.command[0]),
            str(path.relative_to(root)),
            "PASS" if r.ok else "FAIL",
            *(str(summary.get(k, "—")) for k in ("error", "warning", "info")),
        )
        if not r.ok:
            console.print(r.stderr or r.stdout, markup=False)
    console.print(table)
    if not all(r.ok for _, r in results):
        raise typer.Exit(1)


@app.command("open-in-eda")
def open_in_eda(project_dir: Path, headless: bool = False, live: bool = False):
    """Preview the open command, or launch the local editor with --live."""
    paths = list(project_dir.glob("*.eprj3")) if project_dir.is_dir() else [project_dir]
    if len(paths) != 1 or not paths[0].is_file() or paths[0].suffix.lower() != ".eprj3":
        raise typer.BadParameter("Specify a project index or a directory with one .eprj3 file")
    bridge = LcedaCliBridge(dry_run=not live)
    cmd = bridge.build_open_project_cmd(paths[0], headless)
    console.print(subprocess.list2cmdline(cmd), markup=False, soft_wrap=True)
    result = bridge.run_command(cmd)
    if live:
        console.print(result.stdout or result.stderr, markup=False, soft_wrap=True)
    if not result.ok:
        raise typer.Exit(1)


def _enclosure(path):
    return EnclosureProfile.model_validate_json(path.read_bytes()) if path else None


@app.command("install-skill")
def install_skill_command(target: str = "codex", dest: Path | None = None, force: bool = False):
    """Install eda-persona-layout under the selected host's skills directory."""
    try:
        console.print(str(install_skill(target, dest, force)), markup=False)
    except (OSError, ValueError) as exc:
        raise typer.BadParameter(str(exc)) from None


@app.command("sync-acceptance")
def sync_acceptance(summary_json: Path, acceptance: Path = Path("ACCEPTANCE.md")):
    """Update the acceptance matrix from a completed evaluation."""
    try:
        count = sync_model_matrix_to_acceptance(summary_json, acceptance)
    except (OSError, ValueError) as exc:
        raise typer.BadParameter(str(exc)) from None
    console.print(f"实测通过的独立厂商数：{count}")


@app.command("live-apply")
def live_apply(project_dir: Path, session: str | None = None, live: bool = False):
    """Preview the placement transaction and health probe, or run them in EDA."""
    bridge = LcedaCliBridge(dry_run=not live)
    try:
        design = Eprj3IO.read(project_dir)
        if live:
            root = design._eprj3_source.root
            index = root / f"{root.name}.eprj3"
            session = bridge.project_session(index, session)
        results = bridge.apply_pcb_placement_live(design, session)
    except (OSError, ValueError) as exc:
        console.print(str(exc), markup=False)
        raise typer.Exit(3) from None
    table = Table("Operation", "Status", "Result")
    for (name, summary), result in zip(
        (
            (
                "Placement",
                f"{len(design.components)} components · beginCommandGroup / commitCommandGroup / rollbackCommandGroup",
            ),
            ("Health probe", "componentCount / netCount / ratlineCount / drcLeafCount"),
        ),
        results,
    ):
        if result.dry_run:
            prefix = result.command[: result.command.index("--code")]
            console.print(subprocess.list2cmdline([*prefix, "--code", f"<{name}>"]), markup=False)
        detail = (
            summary
            if result.dry_run
            else str((result.parsed_json or {}).get("value") or result.stderr or result.stdout)
        )
        table.add_row(
            name, "dry-run" if result.dry_run else "PASS" if result.ok else "FAIL", Text(detail)
        )
    console.print(table)
    if not all(r.ok for r in results):
        raise typer.Exit(1)


@app.command("provider-models")
def provider_models(
    name: str, save: bool = False, keyword: Annotated[str, typer.Option("--filter")] = ""
):
    """Discover model IDs and optionally save the filtered selection."""
    manager = ProviderStoreManager()
    try:
        profile = manager.load().profiles.get(name)
        if profile is None:
            raise ValueError("Unknown provider profile")
        models = [
            m for m in UnifiedLLMClient(profile).list_models() if keyword.casefold() in m.casefold()
        ]
        if save:
            manager.save_models(profile, models)
    except (OSError, ValueError) as exc:
        raise typer.BadParameter(str(exc)) from None
    for model in models:
        console.print(model, markup=False, highlight=False)


@app.command()
def providers() -> None:
    """List built-in providers and credential availability."""
    table = Table("Vendor", "Model", "API style", "Base URL", "Environment", "Set")
    for column in table.columns:
        column.overflow = "fold"
    for cfg in BUILTIN_PROVIDERS.values():
        configured = bool(cfg.api_key_env and os.getenv(cfg.api_key_env))
        table.add_row(
            cfg.vendor,
            cfg.model,
            cfg.api_style,
            cfg.base_url or "local",
            cfg.api_key_env or "—",
            ("yes" if configured else "no") if cfg.api_key_env else "local",
        )
    console.print(table)

    manager = ProviderStoreManager()
    store = manager.load()
    if store.profiles:
        saved = Table("Profile", "Vendor", "Model", "Credential", "Eval", "Active")
        for name, cfg in store.profiles.items():
            info = manager.describe(cfg)
            saved.add_row(
                Text(info["name"]),
                Text(info["vendor"]),
                Text(info["model"]),
                Text(info["api_key_masked"] or "—"),
                "yes" if cfg.enabled_for_eval else "—",
                "●" if store.active_profile == name else "—",
            )
        console.print(saved)


@app.command("provider-add")
def provider_add(
    name: Annotated[str, typer.Option()],
    vendor: Annotated[str, typer.Option()],
    model: Annotated[str, typer.Option()],
    url: Annotated[str, typer.Option()],
    full_url: bool = False,
    api_style: str | None = None,
    api_key: str | None = None,
    api_key_env: str | None = None,
    auth_header: str | None = None,
    auth_prefix: str | None = None,
    note: str = "",
    homepage: str = "",
    activate: bool = False,
    enabled_for_eval: bool = True,
):
    """Save a provider profile in the local user directory."""
    preset = BUILTIN_PROVIDERS.get(vendor.lower())
    style = api_style or (preset.api_style if preset else "openai_compatible")
    if not api_key and not api_key_env and style not in {"ollama", "mock"} and sys.stdin.isatty():
        api_key = typer.prompt("API Key", hide_input=True, default="", show_default=False)
    try:
        profile = ProviderConfig(
            name=name,
            vendor=vendor,
            model=model,
            base_url=url,
            full_url=full_url,
            api_style=style,
            api_key=api_key,
            api_key_env=api_key_env,
            auth_header=auth_header,
            auth_prefix=auth_prefix,
            note=note,
            homepage=homepage,
            enabled_for_eval=enabled_for_eval,
        )
        ProviderStoreManager().add_or_update(profile, set_active=activate)
    except (ValueError, OSError) as exc:
        raise typer.BadParameter(str(exc)) from None
    console.print("已保存供应商")


@app.command("provider-use")
def provider_use(name: str):
    """Activate a saved provider profile."""
    try:
        ProviderStoreManager().set_active(name)
    except (ValueError, OSError) as exc:
        raise typer.BadParameter(str(exc)) from None
    console.print("已切换供应商")


@app.command("provider-test")
def provider_test(name: str):
    """Measure the latency of one short request."""
    profile = ProviderStoreManager().load().profiles.get(name)
    if profile is None:
        raise typer.BadParameter("Unknown provider profile")
    result = UnifiedLLMClient(profile).ping()
    console.print(
        Panel(
            Text(
                f"{result.vendor} · {result.model}\n{result.message} · {result.latency_ms:.1f} ms"
            ),
            title="连接测试",
            border_style="green" if result.ok else "red",
        )
    )
    if not result.ok:
        raise typer.Exit(1)


@app.command("provider-remove")
def provider_remove(name: str):
    """Remove a saved profile."""
    if not ProviderStoreManager().remove(name):
        raise typer.BadParameter("Unknown provider profile")
    console.print("已删除供应商")


@app.command()
def desktop(
    output_root: Path = Path("outputs/ui"),
    cases_dir: Path = Path("cases"),
    width: Annotated[int, typer.Option(min=1)] = 1360,
    height: Annotated[int, typer.Option(min=1)] = 860,
):
    """Open BoardFit AI in a native desktop window."""
    from .desktop import launch_desktop_app

    try:
        launch_desktop_app(output_root=output_root, cases_dir=cases_dir, width=width, height=height)
    except (RuntimeError, ValueError, OSError) as exc:
        raise typer.BadParameter(str(exc)) from None


@app.command()
def boardfit(
    case: Annotated[
        str, typer.Option("--case", help="A / B / B2 / B3 / B5 / C / all（原四例）")
    ] = "all",
    out: Path | None = None,
    local_model: Annotated[str, typer.Option(help="mock、qwen3-vl:4b 或本机 GGUF 路径")] = "mock",
):
    """BoardFit AI 本地复现，在独立示例副本上运行。"""
    from .boardfit.cases import run_cases
    from .llm.local_gguf import offline_model

    def log(result):
        run = result["run"]
        console.print(f"案例 {result['case']} · {run['plan']['model']} · {run['seconds']} s")
        for name, row in run["candidates"].items():
            console.print(
                f"  {name}  移动 {len(row['moved'])} 件  变化 {len(row['changed_nets'])} 网  "
                f"其他 {len(row['other_nets'])} 网  {row['track_length_mm']:.3f} mm  "
                f"过孔 {row['via_count']}  未布通 {row['checks']['unrouted_pairs']}"
            )
        console.print(str(Path(run["baseline"]["spec"]).parents[1] / "case.json"), soft_wrap=True)
        if result["case"] == "B5":
            evidence = result["evidence"]
            console.print("十焊盘合成试验 · 真实换型未达成 · 仅在新建副本模拟确认与回滚")
            console.print("本机需求解释", evidence["advice"]["status"])
            for group in evidence["groups"].values():
                proof = group["readback"]
                heights = proof["installation"]["after"]["fixed_heights"]
                ref, closest = min(heights.items(), key=lambda item: item[1]["remaining_mm"])
                console.print(
                    f"  {group['model']}  {group['outcome']}  位移 {proof['displacement_mm']:.3f} mm  "
                    f"保留 {len(proof['preserved_nets'])}/{proof['net_count']} 网  "
                    f"接口最坏余量 {proof['worst_remaining_mm']:.3f} mm  "
                    f"固定件最小净空 {ref} {closest['remaining_mm']:.3f} mm（标称件高）"
                )
            console.print(
                "独立编辑副本", evidence["groups"]["shift"]["editable"]["project"], soft_wrap=True
            )
        if result["case"] == "B3":
            console.print("本地合成夹具 · 仅在生成的示例上模拟确认，原工程已复核")
            for group, item in result["evidence"]["groups"].items():
                console.print(f"  {group}  {item['model']}  {item['outcome']}")
            console.print("偏移补偿可编辑工程", soft_wrap=True)
            console.print(
                result["evidence"]["groups"]["shift"]["editable"]["project"], soft_wrap=True
            )

    try:
        if case.upper() == "B3" and local_model != "mock":
            raise ValueError("B3 命令使用结构化测试夹具。实际图片推理请在工作台点选本机读图")
        with offline_model(local_model) as model:
            default = {"B3": "boardfit-b3", "B5": "boardfit-b5"}.get(case.upper(), "boardfit")
            run_cases(out or Path("outputs") / default / "examples", case, model=model, on_case=log)
    except (ValueError, OSError) as exc:
        raise typer.BadParameter(str(exc)) from None


@app.command("boardfit-inspect")
def boardfit_inspect(
    file: Annotated[Path | None, typer.Option("--file", help="本机 B5 量测表 JSON")] = None,
    project: Annotated[Path | None, typer.Option(help="可选，已关闭的独立 .eprj3 工程副本")] = None,
    shell: Annotated[
        Path | None, typer.Option(help="配合 --project 读取独立副本的原壳 JSON")
    ] = None,
    template: Annotated[
        bool, typer.Option("--template", help="制表，可选原板副本、原壳和库回执预填")
    ] = False,
    ref: Annotated[str | None, typer.Option("--ref", help="制表指定接口位号，默认 J1")] = None,
    survey: Annotated[Path | None, typer.Option("--survey", help="复核本机筛查回执的目录")] = None,
    original: Annotated[str | None, typer.Option("--original", help="原件本机目录料号")] = None,
    candidate: Annotated[str | None, typer.Option("--candidate", help="候选本机目录料号")] = None,
    max_shift_mm: Annotated[
        str | None,
        typer.Option("--max-shift-mm", help="沿板边位移上限，非负十进制毫米数。0 表示原位"),
    ] = None,
    probe_mm: Annotated[
        str | None,
        typer.Option("--probe-mm", help="只读核对有符号沿边位移，单位 mm，正值指板坐标增大"),
    ] = None,
    before_file: Annotated[
        Path | None, typer.Option("--before-file", help="前一份本机量测表，用于逐项对照")
    ] = None,
    before_max_shift_mm: Annotated[
        str | None, typer.Option("--before-max-shift-mm", help="前次位移上限，省略时与当前相同")
    ] = None,
    before_unlimited: Annotated[
        bool, typer.Option("--before-unlimited", help="前次未设置位移上限")
    ] = False,
    example: Annotated[
        str | None,
        typer.Option(
            "--example",
            help="合成对照 shift / direct / negative / gap / drawing / tall / stack / shoulder / unknown / mismatch",
        ),
    ] = None,
    checklist: Annotated[
        bool, typer.Option("--checklist", help="只导出缺项、冲突和应核对的依据")
    ] = False,
):
    """只读比对原件、候选、原板及壳体量测表。不创建写入计划或评审目录。"""
    from .boardfit.b5_copy_sheet import fill_from_copy
    from .boardfit.b5_intake import (
        InspectionSheet,
        blank_sheet,
        inspect_sheet,
        intro_sheet,
        load_sheet,
    )
    from .boardfit.b5_library_sheet import seed_sheet
    from .boardfit.b5_survey_view import load_catalogue

    try:
        if checklist and template:
            raise ValueError("--checklist 只用于核对，不能与 --template 一起制表")
        if example is not None and any(
            x is not None
            for x in (file, project, shell, survey, original, candidate, ref, before_file)
        ):
            raise ValueError("--example 使用独立合成表，不能混入外部文件、回执、料号或位号")
        if shell and not project:
            raise ValueError("--shell 需要同时指定 --project 独立工程副本")
        options = {}
        if before_max_shift_mm is not None or before_unlimited:
            if not before_file or (before_unlimited and before_max_shift_mm is not None):
                raise ValueError("--before-file 的前次上限只能指定一种")
            options["before_max_shift_mm"] = before_max_shift_mm
        if template and not file:
            if max_shift_mm is not None or before_file:
                raise ValueError("位移上限与前后对照只用于核对，不能与 --template 一起制表")
            if probe_mm is not None:
                raise ValueError("选点位移只用于核对，不能与 --template 一起制表")
            if example is not None:
                value = intro_sheet(example)
            elif survey and original and candidate:
                value = seed_sheet(load_catalogue(survey), original, candidate)
            elif not any((survey, original, candidate)):
                value = blank_sheet()
            else:
                raise ValueError("库回执预填需同时指定 --survey、--original 和 --candidate")
            if ref is not None:
                value = InspectionSheet.model_validate({**value, "ref": ref}).model_dump()
            if project:
                value = fill_from_copy(value, project, shell)
        elif (
            (file or example is not None)
            and not (template or original or candidate)
            and ref is None
        ):
            raw = (
                json.dumps(
                    intro_sheet(example), ensure_ascii=False, allow_nan=False, indent=2
                ).encode()
                if example is not None
                else load_sheet(file)
            )
            value = inspect_sheet(
                raw,
                project=project,
                shell=shell,
                survey=load_catalogue(survey) if survey else None,
                max_shift_mm=max_shift_mm,
                probe_mm=probe_mm,
                before_raw=load_sheet(before_file) if before_file else None,
                **options,
            )
            if checklist:
                value = value["checklist"]
        else:
            raise ValueError(
                "用 --file 核对量测表、--example 试算合成样例，或 --template 制表（可选 --ref 位号）。"
                "可附 --project 工程副本与 --shell 原壳、--survey 目录。"
                "库回执制表另附 --original 和 --candidate。"
            )
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        raise typer.BadParameter(str(exc)) from None
    typer.echo(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False))


@app.command("boardfit-check-generation")
def boardfit_check_generation(
    folder: Path,
    wish_text: Annotated[str, typer.Option("--wish-text", help="生成时的完整需求，保留空格和标点")],
    require_local: Annotated[
        bool, typer.Option("--require-local", help="还须有本机自启进程记录和逐字节可复核的回复")
    ] = False,
    compare_with: Annotated[
        Path | None,
        typer.Option("--compare-with", help="第二份新板输出目录，按前一份到这一份计算变化"),
    ] = None,
    other_wish_text: Annotated[
        str | None, typer.Option("--other-wish-text", help="第二份的完整需求，省略时沿用第一份原文")
    ] = None,
    brief: Annotated[
        bool, typer.Option("--brief", help="显示便于现场阅读的中文摘要，默认输出 JSON")
    ] = False,
):
    """只读核对 555 需求、图纸、BOM 和焊盘，可比较两次结果。无须加载权重。"""
    from .boardfit.generation_check import check_generation

    if compare_with is not None:
        from .boardfit.generation_delta import compare_generations

        result = compare_generations(
            folder,
            wish_text,
            compare_with,
            wish_text if other_wish_text is None else other_wish_text,
            require_local=require_local,
        )
    else:
        if other_wish_text is not None:
            raise typer.BadParameter("--other-wish-text 需要同时给出 --compare-with")
        result = check_generation(folder, wish_text, require_local=require_local)
    if brief:
        from .boardfit.generation_brief import generation_brief

        typer.echo(generation_brief(result))
    else:
        typer.echo(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    if not result["passed"]:
        raise typer.Exit(1)


@app.command("boardfit-recheck")
def boardfit_recheck(
    review: Path,
    project: Annotated[
        Path | None, typer.Option(help="另存的工程目录或 .eprj3，仅改变工程复算对象")
    ] = None,
    strict: Annotated[
        bool, typer.Option("--strict", help="同时核验原评审目录内所有登记的评审文件")
    ] = False,
):
    """只读复算 B3 或 B5 工程。--strict 另核验完整评审，任一失败均返回非零。"""
    from .boardfit.port_audit import recheck

    result = recheck(review, project, strict=strict)
    typer.echo(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    if not result["passed"]:
        raise typer.Exit(1)


@app.command()
def ui(
    host: str = "127.0.0.1",
    port: Annotated[int, typer.Option(min=0, max=65535)] = 8765,
    no_browser: Annotated[bool, typer.Option("--no-browser")] = False,
    case: Annotated[
        str, typer.Option("--case", help="工作台启动案例 A、B、B2、B3、B5、C 或 555 需求核对")
    ] = "",
    output_root: Path = Path("outputs/ui"),
    local_model: Annotated[str, typer.Option(help="mock、qwen3-vl:4b 或本机 GGUF 路径")] = "mock",
    b5_survey: Annotated[
        Path | None, typer.Option("--b5-survey", help="可选的本机 B5 筛查目录")
    ] = None,
    review_generation: Annotated[
        Path | None,
        typer.Option("--review-generation", help="仅在 --case 555 中只读核对指定的本机生成目录"),
    ] = None,
    review_wish: Annotated[
        str | None,
        typer.Option("--wish-text", help="只读核对缺少原话的旧档时，提供生成时的完整原话"),
    ] = None,
):
    """Start BoardFit AI on the local loopback interface."""
    from .llm.local_gguf import offline_model
    from .web.server import create_server

    if case and case.upper() not in {"A", "B", "B2", "B3", "B5", "C", "555"}:
        raise typer.BadParameter("工作台启动案例仅支持 A、B、B2、B3、B5、C 或 555")
    if review_wish is not None and review_generation is None:
        raise typer.BadParameter("--wish-text 仅用于 --review-generation 指定的只读目录。")
    if review_generation is not None and (
        case != "555" or local_model != "mock" or b5_survey is not None
    ):
        raise typer.BadParameter("只读核对请使用 --case 555，不要指定其他模型或换型目录。")
    try:
        with (
            offline_model(local_model) as model,
            create_server(
                host,
                port,
                output_root=output_root,
                boardfit_model=model,
                boardfit_survey=b5_survey,
                review_generation=review_generation,
                review_wish=review_wish,
                b5_only=case.upper() == "B5",
                offline_models=case.upper() in {"B5", "555"}
                or os.getenv("EDA_PERSONA_OFFLINE_ONLY") == "1",
            ) as server,
        ):
            url = f"http://{host}:{server.server_port}/"
            if case:
                url += "?case=" + case.upper()
            console.print(url, markup=False)
            if not no_browser:
                webbrowser.open(url)
            server.serve_forever()
    except KeyboardInterrupt:
        pass
    except (ValueError, OSError) as exc:
        raise typer.BadParameter(str(exc)) from None


@app.command()
def audit(
    project_dir: Path,
    enclosure: Annotated[Path | None, typer.Option()] = None,
    json_out: Annotated[Path | None, typer.Option("--json-out")] = None,
) -> None:
    """Audit a project without modifying its placement or connectivity."""
    try:
        design = Eprj3IO.read(project_dir)
        report = DesignCritic.audit(
            design, ConstraintExtractor.extract(design, _enclosure(enclosure))
        )
    except (ValueError, OSError) as exc:
        report = CriticReport.failure(3, str(exc))
    table = Table("Designator", "Severity", "Code", "Nets", "Finding")
    for ref, issues in report.findings_by_designator.items():
        for i, issue in enumerate(issues):
            table.add_row(
                ref if i == 0 else "",
                issue["severity"],
                issue["code"],
                ", ".join(issue.get("net_names", [])),
                issue["message"],
            )
    console.print(table)
    console.print("  ".join(f"{k}={v}" for k, v in report.summary_by_severity.items()))
    if json_out:
        try:
            json_out.parent.mkdir(parents=True, exist_ok=True)
            json_out.write_text(report.model_dump_json(indent=2), encoding="utf-8")
        except OSError as exc:
            console.print(str(exc), markup=False)
            raise typer.Exit(3) from exc
    raise typer.Exit(report.exit_code)


@app.command()
def wish(
    wish_text: str,
    out: Annotated[Path, typer.Option()],
    provider: Annotated[str, typer.Option()] = "mock",
    model: Annotated[str | None, typer.Option()] = None,
    base_url: Annotated[str | None, typer.Option("--base-url")] = None,
    critic_provider: Annotated[str | None, typer.Option("--critic-provider")] = None,
    enclosure: Annotated[Path | None, typer.Option()] = None,
    bare_board: Annotated[
        bool, typer.Option("--bare-board", help="Omit enclosure and mounting holes")
    ] = False,
    allow_dual_side: Annotated[bool, typer.Option("--allow-dual-side")] = False,
    local_model: _LocalModel = None,
    generation: _Generation = None,
    local_timeout: _LocalTimeout = None,
    review_terminals: _ReviewTerminals = False,
) -> None:
    """Generate a reviewed project and enclosure handoff from a design brief."""
    try:
        if bare_board and enclosure:
            raise typer.BadParameter("--bare-board and --enclosure cannot be combined")
        if local_model is not None and enclosure:
            from .boardfit.store import local_path

            enclosure = local_path(enclosure)
        brief = DesignBrief(
            wish_text=wish_text,
            include_enclosure=not bare_board,
            enclosure=_enclosure(enclosure),
            allow_dual_side_fallback=allow_dual_side,
        )
        if local_model is not None:
            from .agents.functional_plan import module_messages
            from .agents.generation_scope import require_generation_request

            if generation == "modules":
                module_messages(brief)
            elif generation == "terminals":
                from .agents.terminal_plan import terminal_messages

                terminal_messages(brief)
            else:
                require_generation_request(brief)
        with _generation_session(
            provider,
            model,
            base_url,
            local_model,
            generation,
            local_timeout,
            out,
            critic=critic_provider,
            review_terminals=review_terminals,
        ) as (primary, target):
            reviewer = (
                UnifiedLLMClient(resolve_provider(critic_provider)) if critic_provider else None
            )
            result = HardwareWorkflowOrchestrator(primary, reviewer).run_wish(brief, target)
    except (ValueError, OSError) as exc:
        code = getattr(exc, "code", None)
        console.print(f"{code}  {exc}" if code else str(exc), markup=False)
        raise typer.Exit(3) from exc
    table = Table("Step", "Agent", "Status", "Summary")
    for step in result.traces:
        table.add_row(str(step.step_index), step.agent, step.status, step.summary)
    console.print(table)
    delivery = result.delivery
    if result.ok:
        console.print(
            f"工程模式 {delivery['mode']} · 走线 {delivery['track_segments']} 段 · "
            f"过孔 {delivery['via_count']} 个 · 未布通 {len(delivery['unrouted_pairs'])} 对"
        )
    reason = delivery.get("fallback_reason")
    if reason and not any(reason in warning for warning in result.warnings):
        console.print(reason, markup=False)
    for warning in result.warnings:
        console.print(warning, markup=False, style="yellow")
    if not result.ok:
        for group in result.critic_report.findings_by_designator.values():
            for issue in group:
                console.print(issue["message"], markup=False)
    for label, path in result.artifacts.items():
        console.print(f"{label}  {path}", markup=False, soft_wrap=True)
    if result.ok and delivery.get("evidence_files"):
        console.print("需求、原理图、PCB 和 BOM 复验通过。实物封装和装配仍需核实。")
        for name in delivery["evidence_files"]:
            if Path(name).stem not in result.artifacts:
                console.print(f"{name}  {target / name}", markup=False, soft_wrap=True)
    raise typer.Exit(result.exit_code)


@app.command()
def place(
    project_dir: Path,
    out: Annotated[Path, typer.Option()],
    enclosure: Annotated[Path | None, typer.Option()] = None,
    compare_baseline: Annotated[bool, typer.Option("--compare-baseline")] = False,
    export_enclosure: Annotated[bool, typer.Option("--export-enclosure")] = False,
    allow_dual_side: Annotated[bool, typer.Option("--allow-dual-side")] = False,
) -> None:
    """Place a copy of the project under physical and enclosure constraints."""
    try:
        design = Eprj3IO.read(project_dir)
        for warning in design._eprj3_source.warnings:
            console.print(warning, markup=False, style="yellow")
        source = design._eprj3_source.root
        destination = (out / design.project_name).resolve()
        if destination.is_relative_to(source) or source.is_relative_to(destination):
            raise ValueError("Choose an output directory separate from the source project")
        Eprj3IO.verify_offline_routing(design)
        result = PhysicsEnclosurePlacer.solve(
            design, enclosure=_enclosure(enclosure), allow_dual_side_fallback=allow_dual_side
        )
        if not result.feasible:
            for reason in result.infeasibility_reasons:
                console.print(reason, markup=False)
            w, h = result.recommended_min_board_mm
            console.print(f"Recommended board size: {w:g} x {h:g} mm")
            if result.dual_side_suggested:
                console.print("Low-profile passives can be tried with --allow-dual-side")
            raise typer.Exit(1)
        placed = result.design
        placed.metadata["enclosure_profile"] = result.constraints.enclosure.model_dump()
        if Eprj3IO.has_offline_routing(placed):
            routed = route_offline_design(placed)
            console.print(f"已重算离线布线，未布通 {len(routed.unrouted_pairs)} 对")
        elif Eprj3IO.has_pcb_routing(design):
            console.print(
                "仅重排器件，原有布线未跟随移动，请在编辑器中重新布线并运行 DRC。", style="yellow"
            )
        spec = build_enclosure_spec(placed, result.constraints) if export_enclosure else None
        project = Eprj3IO.write(placed, out)
        render_pcb_svg(placed, out / "pcb_preview.svg")
        console.print(
            f"Placement score {result.metrics.overall_score:.2f}/100 · {project}", markup=False
        )
        if compare_baseline:
            baseline = generate_baseline_layout(design)
            comparison = compare_layouts(
                evaluate_layout(baseline, result.constraints), result.metrics
            )
            table = Table("Metric", "Baseline", "Optimized", "Change")
            for label, field, delta in (
                (
                    "Ratline length (mm)",
                    "total_ratline_length_mm",
                    f"{comparison.ratline_reduction_pct:.1f}% reduction",
                ),
                (
                    "Crossings",
                    "estimated_ratline_crossings",
                    f"{comparison.crossing_reduction_pct:.1f}% reduction",
                ),
                (
                    "I/O compliance",
                    "edge_interface_compliance_rate",
                    f"{100 * comparison.edge_interface_compliance_delta:+.1f} pp",
                ),
                (
                    "Decoupling compliance",
                    "decoupling_compliance_rate",
                    f"{100 * comparison.decoupling_compliance_delta:+.1f} pp",
                ),
                (
                    "Cluster compliance",
                    "cluster_compliance_rate",
                    f"{100 * comparison.cluster_compliance_delta:+.1f} pp",
                ),
                ("Score", "overall_score", f"{comparison.score_improvement:+.2f}"),
            ):
                table.add_row(
                    label,
                    f"{getattr(comparison.baseline, field):.2f}",
                    f"{getattr(comparison.optimized, field):.2f}",
                    delta,
                )
            console.print(table)
            render_comparison_svg(baseline, placed, out / "pcb_comparison.svg")
        if spec:
            write_enclosure_spec(spec, out / "enclosure_spec.json")
            export_openscad_shell(spec, out / "enclosure_shell.scad")
            render_enclosure_overlay_svg(
                placed, result.constraints, spec, out / "enclosure_preview.svg"
            )
    except (ValueError, OSError) as exc:
        console.print(str(exc), markup=False, style="red")
        raise typer.Exit(1) from exc


@app.command()
def layout_eval(
    project_dir: Path, enclosure: Annotated[Path | None, typer.Option()] = None
) -> None:
    """Score the current placement and list its physical violations."""
    try:
        design = Eprj3IO.read(project_dir)
        for warning in design._eprj3_source.warnings:
            console.print(warning, markup=False, style="yellow")
        rules = ConstraintExtractor.extract(design, _enclosure(enclosure))
        report = evaluate_layout(design, rules)
        console.print(
            f"Placement score {report.overall_score:.2f}/100 · "
            f"{report.total_ratline_length_mm:.2f} mm centroid-star ratlines · "
            f"{report.estimated_ratline_crossings} crossings"
        )
        table = Table(
            "Severity",
            "Code",
            "Parts",
            "Finding",
            "Measured / limit (mm)",
            title=f"{len(report.violations)} violations",
        )
        for v in report.violations:
            values = (
                f"{v.measured_value:.2f} / {v.limit_value:g}"
                if v.measured_value is not None
                else ""
            )
            table.add_row(v.severity, v.code, ", ".join(v.designators), v.message, values)
        console.print(table)
        if not report.feasible:
            raise typer.Exit(1)
    except (ValueError, OSError) as exc:
        console.print(str(exc), markup=False, style="red")
        raise typer.Exit(1) from exc


def demo_design() -> CircuitDesign:
    def part(
        ref: str,
        name: str,
        role: Role,
        package: str,
        module: str,
        pcb: tuple[float, float],
        sch: tuple[float, float],
        size: tuple[float, float],
        pins: list[tuple[str, str, str]],
        value: str = "",
    ) -> ComponentSpec:
        return ComponentSpec(
            designator=ref,
            name=name,
            role=role,
            package=package,
            module=module,
            pcb_pos=Point2D(x=pcb[0], y=pcb[1]),
            sch_pos=Point2D(x=sch[0], y=sch[1]),
            width_mm=size[0],
            height_mm=size[1],
            value=value,
            pins=[PinDef(number=n, name=p, net=net) for n, p, net in pins],
        )

    parts = [
        part(
            "J1",
            "USB Type-C power",
            "connector",
            "USB-C",
            "Input",
            (5, 17),
            (34, 116),
            (9, 7),
            [("A4", "VBUS", "VBUS"), ("A1", "GND", "GND")],
        ),
        part(
            "U1",
            "3.3 V LDO",
            "power",
            "SOT-223",
            "Regulator",
            (18, 17),
            (98, 116),
            (6.5, 7),
            [("1", "GND", "GND"), ("2", "OUT", "3V3"), ("3", "IN", "VBUS")],
        ),
        part(
            "C1",
            "Output decoupling",
            "decoupling",
            "0805",
            "Regulator",
            (24, 21),
            (134, 79),
            (2, 1.25),
            [("1", "+", "3V3"), ("2", "-", "GND")],
            "10 uF",
        ),
        part(
            "R1",
            "Current limiting resistor",
            "passive",
            "0603",
            "Indicator",
            (31, 17),
            (175, 116),
            (1.6, 0.8),
            [("1", "A", "3V3"), ("2", "B", "LED_A")],
            "1 k",
        ),
        part(
            "D1",
            "Status LED",
            "led",
            "0805",
            "Indicator",
            (40, 17),
            (236, 116),
            (2, 1.25),
            [("1", "A", "LED_A"), ("2", "K", "GND")],
            "Green",
        ),
        part(
            "H1",
            "Mounting hole",
            "mounting_hole",
            "M3",
            "Mechanical",
            (40, 5),
            (236, 155),
            (4, 4),
            [],
        ),
    ]
    parts[2].rated_voltage = 10
    parts[3].is_series_passive = True
    parts[4].polarity = "pin1_anode"
    nets: dict[str, list[tuple[str, str]]] = {}
    for c in parts:
        for pin in c.pins:
            if pin.net:
                nets.setdefault(pin.net, []).append((c.designator, pin.number))

    def wire(net: str, x1: float, y1: float, x2: float, y2: float) -> WireSegment:
        return WireSegment(net_name=net, start=Point2D(x=x1, y=y1), end=Point2D(x=x2, y=y2))

    wires = [
        wire("VBUS", 43, 116, 89, 116),
        wire("3V3", 107, 116, 134, 116),
        wire("3V3", 134, 116, 166, 116),
        wire("3V3", 134, 116, 134, 83.5),
        wire("LED_A", 184, 116, 227, 116),
        wire("GND", 134, 74.5, 134, 60),
        wire("GND", 34, 111.5, 34, 60),
        wire("GND", 98, 111.5, 98, 60),
        wire("GND", 236, 111.5, 236, 60),
        wire("GND", 34, 60, 98, 60),
        wire("GND", 98, 60, 134, 60),
        wire("GND", 134, 60, 236, 60),
    ]
    labels = [
        NetLabel(net_name=net, pos=Point2D(x=x, y=y))
        for net, x, y in (
            ("VBUS", 54, 116),
            ("3V3", 142, 116),
            ("LED_A", 192, 116),
            ("GND", 146, 60),
        )
    ]
    return CircuitDesign(
        project_name="TypeC-Status",
        board=BoardOutline(width_mm=46, height_mm=30),
        components=parts,
        nets=[NetConnection(net_name=n, nodes=v) for n, v in nets.items()],
        wires=wires,
        net_labels=labels,
        power_rails=[
            PowerRailSpec(net_name="VBUS", nominal_v=5, source_designator="J1"),
            PowerRailSpec(net_name="3V3", nominal_v=3.3, source_designator="U1"),
            PowerRailSpec(net_name="GND", nominal_v=0, is_ground=True),
        ],
    )


def _previews(design: CircuitDesign, folder: Path) -> None:
    render_pcb_svg(design, folder / "pcb_preview.svg")
    render_schematic_svg(design, folder / "sch_preview.svg")


@app.command()
def demo_eprj3(
    out: Annotated[Path, typer.Option(help="Output parent directory")] = Path("outputs"),
) -> None:
    """Generate the six-component Type-C status indicator example."""
    design = demo_design()
    try:
        project = Eprj3IO.write(design, out)
        _previews(design, project)
    except (OSError, ValueError) as exc:
        console.print(str(exc), markup=False, style="red")
        raise typer.Exit(1) from exc
    console.print(str(project), markup=False)


@app.command()
def validate(project_dir: Path) -> None:
    """Check project structure, netlist, generated offline routing and placement."""
    report = Eprj3IO.validate(project_dir)
    table = Table("Check", "Result", "Details", title=project_dir.name)
    blocked = any(e.startswith("Structure:") for e in report.errors)
    for category in ("Structure", "Integrity", "DFM"):
        details = [e.partition(": ")[2] for e in report.errors if e.startswith(category + ":")]
        status = "FAIL" if details else "PASS"
        if blocked and category != "Structure":
            status = "SKIPPED"
        table.add_row(category, status, "\n".join(details))
    for warning in report.warnings:
        table.add_row("Import", "WARN", warning)
    for key, value in report.stats.items():
        table.add_row(key, str(value), "")
    console.print(table)
    if not report.is_valid:
        raise typer.Exit(1)


@app.command()
def preview(project_dir: Path, out: Annotated[Path, typer.Option()] = Path("outputs")) -> None:
    """Render PCB and schematic SVG previews."""
    try:
        design = Eprj3IO.read(project_dir)
        Eprj3IO.verify_offline_routing(design)
        _previews(design, out)
    except (OSError, ValueError) as exc:
        console.print(str(exc), markup=False, style="red")
        raise typer.Exit(1) from exc
    console.print(str(out), markup=False)


@app.command()
def doctor(live: Annotated[bool, typer.Option("--live")] = False) -> None:
    """Probe the CLI installation. Use --live to execute lceda-pro."""
    bridge = LcedaCliBridge(dry_run=not live)
    if live:
        version = bridge.run_command([bridge.executable, "--help"])
        header = next(iter(version.stdout.strip().splitlines()), "version unavailable")
        console.print(f"{bridge.executable}  {header}", markup=False)
    result = bridge.run_command(bridge.build_doctor_cmd())
    if result.dry_run:
        console.print("Dry run: lceda-pro doctor (use --live to check the installation)")
    else:
        console.print(result.stdout or result.stderr, markup=False, soft_wrap=True)
    if not result.ok:
        console.print("Check that lceda-pro is on PATH and the EasyEDA Pro client is running.")
        raise typer.Exit(1)
