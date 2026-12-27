"""Rehearse BoardFit B5 from a clean checkout. Everything stays on this machine.

Run with the project's interpreter, from the root, as
    python -B -m scripts.boardfit_b5_local core
A local receipt directory is optional. Never invoke the B4 script's main().
"""

import argparse
import ipaddress
import json
import os
import sys
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from eda_persona_layout.boardfit.cases import run_cases
from eda_persona_layout.boardfit.store import file_hash, local_path, output_path
from eda_persona_layout.boardfit.verification import format_edition, save
from eda_persona_layout.llm.local_gguf import offline_model

if __package__:
    from . import boardfit_b5_report as reports
else:
    import boardfit_b5_report as reports

ROOT = Path(__file__).resolve().parents[1]
B5 = ROOT / "outputs" / "boardfit-b5"
SCHEMA = "BoardFit-B5/rehearsal-1"
GUARDED = ("boardfit", "boardfit-b3", "boardfit-b4")


def loopback(address):
    if address in ("localhost", b"localhost"):
        return True
    try:
        return ipaddress.ip_address(address).is_loopback
    except ValueError:
        return False


def network_guard(event, args):
    """Additional guard for this Python process. Subprograms have separate controls."""
    if event in ("socket.connect", "socket.bind", "socket.sendto"):
        target = args[-1]
        if isinstance(target, tuple) and not loopback(target[0]):
            raise PermissionError("B5 只允许回环通信")
    if (
        event in ("socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyaddr")
        and args[0]
        and not loopback(args[0])
    ):
        raise PermissionError("B5 不允许外部名称解析")


def output_folder(folder, *, workbench=False, inputs=()):
    if not folder:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid4().hex[:8]
        folder = B5 / "workbench" if workbench else B5 / "runs" / stamp
    out = output_path(folder)
    if (
        any(out.is_relative_to(ROOT / "outputs" / item) for item in GUARDED)
        or any(out.is_relative_to(local_path(p)) for p in inputs if p)
        or (out.exists() and not workbench)
        or (
            out.exists()
            and workbench
            and out != B5 / "workbench"
            and any(out.iterdir())
            and not (out / ".b5-workbench").is_file()
        )
    ):
        raise ValueError(
            "请选择历史资料和已有成果之外的新目录。重复打开工作台可沿用本命令创建的目录"
        )
    return out


def served(folder, survey, model):
    from eda_persona_layout.web.server import create_server

    root = output_folder(folder, workbench=True, inputs=(survey,))
    root.mkdir(parents=True, exist_ok=True)
    marker = root / ".b5-workbench"
    if not marker.exists():
        with marker.open("x", encoding="ascii") as f:
            f.write(SCHEMA)
    with (
        offline_model(model) as offline,
        create_server(
            "127.0.0.1",
            0,
            output_root=root,
            boardfit_model=offline,
            boardfit_survey=survey,
            b5_only=True,
            offline_models=True,
        ) as service,
    ):
        print(f"工作台目录 {root}")
        print(f"请打开 http://127.0.0.1:{service.server_port}/?case=B5", flush=True)
        print("仅本机回环。按 Ctrl+C 关闭本次工作台。", flush=True)
        try:
            service.serve_forever()
        except KeyboardInterrupt:
            pass


def parameters(root, settings):
    if (
        not isinstance(settings, dict)
        or set(settings) != {"full", "archive", "model", "optics", "validate", "browser"}
        or any(type(v) is not bool for v in settings.values())
    ):
        raise ValueError("复验需要本脚本保存的本机参数")
    if (settings["optics"] and not (settings["archive"] and settings["model"])) or (
        settings["archive"] and not settings["full"]
    ):
        raise ValueError("归档只用于 full。读图须同时指定 full、--archive 和 --model qwen3-vl:4b")
    full = settings["full"]
    return {
        "survey": root / "survey" if settings["archive"] else None,
        "cases": root / "cases" if full else None,
        "sweep": full,
        "locks": full,
        "readings": root / "readings" if full and settings["model"] else None,
        "optics": root / "optics" if settings["optics"] else None,
    }


def check(root, archive=None):
    """No model, client, browser or re-renderer is needed to verify a saved page."""
    home = local_path(root)
    saved = reports.read(home / "run.json")
    if saved.get("schema") != SCHEMA:
        raise ValueError("请指定本脚本创建的演示目录")
    options = parameters(home, saved["settings"])
    if archive is not None:
        if not options["survey"]:
            raise ValueError("当次未使用本机归档")
        if __package__:
            from . import boardfit_b5_screen as screening
        else:
            import boardfit_b5_screen as screening
        screening.verify_result(options["survey"], screening.screen(local_path(archive)))
    with format_edition(None):
        actual = reports.verify(home / "fixture", home, **options)
    if actual["manifest_sha256"] != saved["manifest_sha256"]:
        raise ValueError("页面或证据清单与生成时不一致")
    return actual


def generate(args):
    archive = local_path(args.archive) if args.archive else None
    folder = output_folder(args.out, inputs=(archive,))
    settings = {
        "full": args.mode == "full",
        "archive": archive is not None,
        "model": args.model != "mock",
        "optics": args.optics,
        "validate": args.validate,
        "browser": args.browser,
    }
    options = parameters(folder, settings)
    if __package__:
        from . import boardfit_b4_real_ports as archived
    else:
        import boardfit_b4_real_ports as archived

    if args.validate:
        archived.international()
    folder.mkdir(parents=True, exist_ok=False)
    print("本机复现目录", folder, flush=True)
    library = None
    if archive:
        if __package__:
            from . import boardfit_b5_screen as screening
        else:
            import boardfit_b5_screen as screening
        library = local_path(archive / "library")
        screening.write_result(options["survey"], screening.screen(archive))
        counts = screening.verify_result(options["survey"], screening.screen(archive))
        save(folder / "source-check.json", counts)
        print(
            "只读筛查", counts["codes"], "个料号，真实可写", counts["real_write_count"], flush=True
        )

    fixture = folder / "fixture"
    projects = [fixture]
    with format_edition("international" if args.validate else None):
        with offline_model(args.model) as offline:
            run_cases(fixture, "B5", model=offline)
        print("十焊盘合成试改、拒绝和回滚已运行", flush=True)
        if settings["full"]:
            if __package__:
                from . import boardfit_b5_benchmark as benchmark
                from . import boardfit_b5_controls as controls
            else:
                import boardfit_b5_benchmark as benchmark
                import boardfit_b5_controls as controls
            cases = options["cases"]
            run_cases(cases, "all")
            run_cases(folder / "b3", "B3")
            archived.replay(folder / "b4", library=library, native=False, validate=False)
            projects.extend((cases, folder / "b3", folder / "b4"))
            print("A、B、B2、C、B3 与 B4 隔离回放完成", flush=True)
            benchmark.write(folder / "comparison", benchmark.compare(cases=cases, b5=fixture))
            controls.replay(
                folder / "controls", survey=options["survey"], library=library, wording=True
            )
            print("同板对照、只读拦截与故障注入完成", flush=True)

    if args.validate:
        for tree in projects:
            proof = archived.validate_tree(tree, folder / "format" / tree.name)
            if not proof["stable"] or not proof["passed"]:
                raise ValueError(f"官方格式校验未通过，请检查 format/{tree.name}")
            print(tree.name, "官方格式校验", len(proof["files"]), "份", flush=True)
    if options["readings"]:
        if __package__:
            from . import boardfit_b5_briefs as briefs
        else:
            import boardfit_b5_briefs as briefs
        briefs.exercise(options["readings"], args.model, "fixture")
    if options["optics"]:
        if __package__:
            from . import boardfit_b5_optics as optics
        else:
            import boardfit_b5_optics as optics
        optics.run(archive / "sources", options["optics"])
        optics.run(archive / "sources", options["optics"], verify=True)
    print("正在从原板核对网络、约束与保存副本", flush=True)
    with format_edition(None):
        entry = reports.build(fixture, folder, **options)
    print("双击验收", entry, flush=True)
    save(
        folder / "run.json",
        {
            "schema": SCHEMA,
            "settings": settings,
            "manifest_sha256": file_hash(folder / reports.ASSET_DIR / "文件清单.json"),
            "scope": "页面及内置证据可用 verify 独立重算。浏览器、格式和故障注入另看对应目录。原生重开与试装未验证。",
        },
    )
    if args.browser:
        if __package__:
            from . import boardfit_b5_browser as browser
        else:
            import boardfit_b5_browser as browser
        browser.exercise(
            folder / "browser", options["survey"], entry, model=args.model, matrix=True
        )
        print("浏览器测量见 browser/browser-check.json", flush=True)
    return entry


def parse(argv=None):
    cli = argparse.ArgumentParser(
        description="BoardFit B5 本机离线演示。默认不依赖 EDA 客户端、历史资料或模型。"
    )
    commands = cli.add_subparsers(dest="mode", required=True)
    for key, title in (
        ("core", "合成试改和静态页"),
        ("full", "同板对照、故障注入与逐点试算"),
        ("workbench", "本机回环工作台"),
        ("verify", "只读复验已有演示目录"),
    ):
        sub = commands.add_parser(key, help=title)
        sub.add_argument(
            "--out", type=Path, required=key == "verify", help="生成时用新目录，复验时指定已有目录"
        )
        if key != "verify":
            sub.add_argument(
                "--model", choices=("mock", "qwen3-vl:4b"), default="mock", help="可选已安装的 GGUF"
            )
        if key in ("full", "verify"):
            sub.add_argument("--archive", type=Path, help="另用本机的 B4 归档进行筛查")
        if key == "workbench":
            sub.add_argument("--survey", type=Path, help="指定已核对的筛查目录")
        if key in ("core", "full"):
            sub.add_argument("--validate", action="store_true", help="国际版逐文件做本机格式检查")
            sub.add_argument(
                "--browser", action="store_true", help="本机已有 Node、Playwright 和浏览器才启用"
            )
            sub.set_defaults(optics=False, archive=None)
        if key == "full":
            sub.add_argument(
                "--optics", action="store_true", help="用本机模型和归档中的两份图纸做读数对照"
            )
    return cli.parse_args(argv)


def main():
    args = parse()
    if os.getenv("EDA_PERSONA_OFFLINE_ONLY") != "1":
        raise SystemExit("请先设置 EDA_PERSONA_OFFLINE_ONLY=1")
    sys.addaudithook(network_guard)
    try:
        if args.mode == "workbench":
            served(args.out, args.survey, args.model)
        elif args.mode == "verify":
            print(json.dumps(check(args.out, args.archive), ensure_ascii=False, indent=2))
        else:
            generate(args)
    except (OSError, ValueError, KeyError, RuntimeError) as exc:
        raise SystemExit(str(exc)) from exc


if __name__ == "__main__":
    main()
