"""Small local-only fixture for independently checking saved pad mappings."""

from ..core.models import BoardOutline, CircuitDesign, ComponentSpec, NetConnection, PinDef, Point2D
from ..eda.teaching_footprints import MOUNT, SPLIT
from ..persona.profile import get_builtin_profile
from ..persona.schematic_restyler import SchematicRestyler


def teaching_board(*, angle=90, layer="top"):
    """Build an explicitly fictional, routed fixture with two split contacts."""
    from ..agents.orchestrator import route_offline_design

    parts = []
    for ref, spec, x, turn, side in (
        ("X1", SPLIT, 9, angle, layer),
        ("X2", SPLIT, 27, 270, "top"),
        ("H1", MOUNT, 18, 0, "top"),
    ):
        parts.append(
            ComponentSpec(
                designator=ref,
                name=spec.name,
                package=spec.package,
                role=spec.role,
                pcb_pos=Point2D(x=x, y=10),
                pcb_rotation=turn,
                layer=side,
                sch_pos=Point2D(x=5 * x, y=80),
                width_mm=spec.width,
                footprint_depth_mm=spec.depth,
                height_mm=spec.installed_height,
                keepout_radius_mm=spec.keepout_radius,
                pins=[
                    PinDef(number=number, name=name, net=net)
                    for number, name, net in spec.terminals
                ],
            )
        )
    board = CircuitDesign(
        project_name="BoardFit-教学焊盘对照",
        board=BoardOutline(width_mm=36, height_mm=20),
        components=parts,
        nets=[
            NetConnection(net_name=net, nodes=[("X1", number), ("X2", number)])
            for number, _, net in SPLIT.terminals
        ],
    )
    styled = SchematicRestyler.apply(board, get_builtin_profile("modular_netlabel"))
    if styled.title_block_intrusions or not styled.equivalence.is_equivalent:
        raise ValueError("教学板原理图标题栏或端子关系异常")
    board = styled.design
    if failed := route_offline_design(board).unrouted_pairs:
        raise ValueError(f"教学板存在未布通连接 {failed}")
    return board
