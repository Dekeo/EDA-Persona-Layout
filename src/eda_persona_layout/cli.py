"""Command-line entry points for offline EasyEDA Pro projects."""

from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table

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
from .eda.cli_bridge import LcedaCliBridge
from .eda.eprj3 import Eprj3IO
from .eda.svg_preview import render_pcb_svg, render_schematic_svg
from .persona.profile import (
    get_builtin_profile,
    list_builtin_profiles,
    load_profile_safe,
    save_profile,
)
from .persona.profiler import StyleProfiler
from .persona.schematic_restyler import (
    SchematicRestyler,
    verify_netlist_equivalence,
    verify_pin_connections,
)

app = typer.Typer(no_args_is_help=True)
console = Console()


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
    project = Eprj3IO.write(design, out)
    _previews(design, project)
    console.print(str(project), markup=False)


@app.command()
def validate(project_dir: Path) -> None:
    """Check the project structure, netlist integrity and placement."""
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
        _previews(Eprj3IO.read(project_dir), out)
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
        console.print(result.stdout or result.stderr, markup=False)
    if not result.ok:
        console.print("Check that lceda-pro is on PATH and the EasyEDA Pro client is running.")
        raise typer.Exit(1)


@app.command()
def profile_list() -> None:
    """List built-in schematic styles."""
    table = Table("Profile", "Wiring", "Package", "Description")
    for name in list_builtin_profiles():
        p = get_builtin_profile(name)
        table.add_row(name, p.wiring_style, p.preferred_passive_package, p.description)
    console.print(table)


@app.command()
def profile_extract(project_dirs: list[Path], out: Annotated[Path, typer.Option()]) -> None:
    """Infer a style from one or more folder projects."""
    report = StyleProfiler.extract_from_projects(project_dirs)
    save_profile(report.profile, out)
    console.print(report.stats)
    for warning in report.warnings:
        console.print(warning, markup=False, style="yellow")
    console.print(str(out), markup=False)


@app.command()
def restyle(
    project_dir: Path, profile: Annotated[str, typer.Option()], out: Annotated[Path, typer.Option()]
) -> None:
    """Write a styled copy and before/after schematic previews."""
    try:
        original = Eprj3IO.read(project_dir)
        if (out / original.project_name).resolve().is_relative_to(project_dir.resolve()):
            raise ValueError("Choose an output directory separate from the source project")
        if Path(profile).is_file():
            style, warnings = load_profile_safe(Path(profile))
            for warning in warnings:
                console.print(warning, markup=False, style="yellow")
        else:
            style = get_builtin_profile(profile)
        result = SchematicRestyler.apply(original, style)
        project = Eprj3IO.write(result.design, out)
        written = Eprj3IO.read(project)
        report = verify_netlist_equivalence(original, written, result.net_rename_map)
        if not report.is_equivalent:
            raise ValueError("; ".join(report.diff_errors))
        if errors := verify_pin_connections(written):
            raise ValueError("; ".join(errors))
        render_schematic_svg(original, out / "sch_before.svg")
        render_schematic_svg(written, out / "sch_after.svg")
        console.print(
            f"Netlist 100% equivalent · {len(written.nets)} nets · "
            f"title block intrusions: {len(result.title_block_intrusions)}"
        )
        console.print(str(project), markup=False)
    except (ValueError, OSError) as exc:
        console.print(str(exc), markup=False, style="red")
        raise typer.Exit(1) from exc
