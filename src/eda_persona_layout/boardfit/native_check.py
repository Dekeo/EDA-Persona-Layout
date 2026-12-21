"""Opt-in native checks. Inspect a copy and publish a receipt only for the same review."""

import json
import os
import re
from collections import Counter, defaultdict
from datetime import datetime
from math import dist, isfinite
from pathlib import Path
from shutil import copyfile
from tempfile import NamedTemporaryFile
from uuid import uuid4

from ..core.revision_meta import digest, sha256
from ..core.units import pcb_mil_to_mm
from ..eda.board_shape import mechanical_pads
from ..eda.eprj3 import Eprj3IO
from ..eda.offline_session import NativeCheckError, inspection_session, offline_desktop
from .store import (
    StalePlan,
    evidence_bytes,
    file_hash,
    local_path,
    output_path,
    project_files,
    verify_project,
    verify_readback,
)
from .verification import read_verified

SCRIPT = Path(__file__).parents[1] / "eda" / "native" / "boardfit_check.js"


def _require(value, message="客户端未返回完整的原生核查证据。"):
    if not value:
        raise NativeCheckError(message)


def _number(value):
    _require(type(value) in (int, float) and isfinite(value))
    return value


def _count(value):
    _require(type(value) is int and value >= 0)
    return value


def _ratlines(sample):
    _require(sample["status"] == "active", "飞线计算未启用，不能确认未布通数量。")
    count = _count(sample["count"])
    nets = sample["nets"]
    _require(
        isinstance(nets, list) and len(nets) <= count and sample["more"] is (len(nets) < count)
    )
    return count


def _netlist(rows):
    _require(isinstance(rows, list) and rows, "缺少客户端网表。")
    pins = Counter()
    for row in rows:
        _require(
            isinstance(row, list) and len(row) == 2 and all(isinstance(x, str) and x for x in row)
        )
        pins[tuple(row)] += 1
    return pins


def _channel_checks(channels, poses):
    def mapping(rows):
        _require(isinstance(rows, list))
        result = {}
        for row in rows:
            _require(isinstance(row, list) and len(row) == 2)
            ref, value = row
            _require(
                ref in poses and ref not in result and isinstance(value, str),
                "原生网表的位号或通道标识异常。",
            )
            result[ref] = value
        _require(result.keys() == poses.keys(), "原生网表未列出全部器件的通道信息。")
        return result

    sheet = mapping(channels["sheet"])
    board = mapping(channels["board"])
    return {
        "channels_compared": sum(bool(sheet[k] and board[k]) for k in poses),
        "unverified_channels": sorted(k for k in poses if not sheet[k] or not board[k]),
        "channel_differences": [
            {"ref": k, "sheet": sheet[k], "board": board[k]}
            for k in sorted(poses)
            if sheet[k] != board[k]
        ],
    }


def _board_checks(data, design):
    nodes = Counter((f"{ref}-{pin}", net.net_name) for net in design.nets for ref, pin in net.nodes)
    _require(nodes and len(nodes) == len({node for node, _ in nodes}), "无法唯一识别网表引脚。")
    board = design._eprj3_source.main("PCB")
    # Standalone NPTH pads carry no component or schematic instance.
    holes = {ref for ref, _ in mechanical_pads(board)}
    poses = {c.designator: c for c in design.components if c.designator not in holes}
    seen = set()
    mismatched = []
    pads = Counter()
    for row in data["parts"]:
        ref = row["ref"]
        _require(ref not in seen and ref in poses, "客户端器件与候选位号不符。")
        seen.add(ref)
        c = poses[ref]
        x, y = (pcb_mil_to_mm(_number(row[axis])) for axis in ("x", "y"))
        if (
            dist((x, y), (c.pcb_pos.x, c.pcb_pos.y)) > 1e-5
            or abs((_number(row["angle"]) - c.pcb_rotation + 180) % 360 - 180) > 1e-5
            or _number(row["layer"]) != (1 if c.layer == "top" else 2)
        ):
            mismatched.append(ref)
        for number, net in row["pads"]:
            if net:
                pads[(f"{ref}-{number}", net)] += 1
    _require(seen == set(poses), "客户端器件清单不完整。")
    lengths = defaultdict(float, {n.net_name: 0.0 for n in design.nets})
    for track in Eprj3IO.read_copper(design)["tracks"]:
        lengths[track["net"]] += dist(track["start"], track["end"])
    actual = {}
    for net, mil in data["lengths"]:
        _require(net not in actual and _number(mil) >= 0)
        actual[net] = pcb_mil_to_mm(mil)
    _require(lengths.keys() == actual.keys(), "客户端读取的网络与候选不一致。")
    bad = sorted(net for net in lengths if abs(actual[net] - lengths[net]) > 1e-5)
    return {
        "parts": len(seen),
        "standalone_drills": sorted(holes),
        **_channel_checks(data["channels"], poses),
        "pose_differences": sorted(mismatched),
        "endpoints": sum(nodes.values()),
        "nets": len(actual),
        "sheet_match": _netlist(data["sheet"]) == nodes,
        "board_match": _netlist(data["board"]) == nodes,
        "pads_match": pads == nodes,
        "length_mm": round(sum(actual.values()), 6),
        "length_differences": bad,
    }


def _summarize(data, design):
    _require(data["offline"] is True and isinstance(data["version"], str) and data["version"])
    erc, drc = data["erc"], data["drc"]
    _require(type(erc["passed"]) is bool and isinstance(erc["details"], list))
    _require(type(data["passed"]) is bool and isinstance(drc["violations"], list))
    _require(
        drc["state"] in ("passed", "failed") and _count(drc["failedItems"]) == 0,
        "原生 DRC 存在检查失败或未完成的规则。",
    )
    _require(_count(drc["totalCount"]) == len(drc["violations"]))
    _require(isinstance(drc["groups"], list) and drc["groups"])
    groups = [g["name"] for g in drc["groups"] if _count(g["count"])]
    erc_ok = erc["passed"] and not erc["details"]
    drc_ok = data["passed"] and drc["state"] == "passed" and not drc["totalCount"] and not groups
    flights = [_ratlines(data[k]) for k in ("before", "after")]
    board = _board_checks(data, design)
    overlaps = data["overlaps"]
    _require(
        isinstance(overlaps["overlaps"], list) and isinstance(overlaps["uncheckedComponents"], list)
    )
    checked = _count(overlaps["checkedCount"])
    agree = (
        board["sheet_match"]
        and board["board_match"]
        and board["pads_match"]
        and not board["channel_differences"]
        and not board["pose_differences"]
        and not board["length_differences"]
    )
    return {
        "version": data["version"],
        "passed": erc_ok and drc_ok and flights == [0, 0] and agree,
        "erc": {"passed": erc_ok, "issues": len(erc["details"])},
        "drc": {
            "passed": drc_ok,
            "issues": drc["totalCount"],
            "rules": len(drc["groups"]),
            "groups": groups,
        },
        "ratlines": flights,
        "open_nets": sorted(set(data["before"]["nets"] + data["after"]["nets"])),
        "readback": board,
        "consistent": agree,
        "sheet_layout": {
            "checked": checked,
            "overlaps": len(overlaps["overlaps"]),
            "unchecked": len(overlaps["uncheckedComponents"]),
        },
    }


def summarize(data, design):
    try:
        return _summarize(data, design)
    except NativeCheckError:
        raise
    except (ValueError, TypeError, KeyError, IndexError, OverflowError, AttributeError) as exc:
        raise NativeCheckError("原生核查证据缺失或格式不完整。") from exc


def _candidate_summary(data, design, candidate):
    summary = summarize(data, design)
    if exchange := candidate.get("exchange"):
        ref, model = exchange["ref"], exchange["model"]
        expected = {"ref": ref, "value": model, "manufacturer_part": model}
        same = (
            data.get("connector") == [expected, expected]
            and design.get_component(ref).value == model
        )
        summary.update(
            model_match=same, connector=data.get("connector"), passed=summary["passed"] and same
        )
    return summary


def _select(store, rid, generation, choice):
    run = store.resume(rid)
    if (
        run["stale"]
        or generation != run["generation"]
        or run["status"] not in ("pending", "accepted")
    ):
        raise StalePlan("此评审或基准已改变，不能核查旧方案。")
    if (
        choice not in run["candidates"]
        or run["status"] == "accepted"
        and choice != run.get("choice")
    ):
        raise ValueError("请选择当前待评审或已接受的方案。")
    return run


def _documents(index):
    profile = index["profile"]
    if len(profile["sheets"]) != 1 or len(profile["pcbs"]) != 1:
        raise NativeCheckError("原生核查只适用于单原理图页、单 PCB 的工程。")
    return {"sheet": next(iter(profile["sheets"])), "pcb": next(iter(profile["pcbs"]))}


def _stage(source, expected, destination):
    manifest = verify_project(source, expected)
    for name in manifest:
        path = local_path(source / name)
        path.relative_to(source)
        out = destination / name
        out.parent.mkdir(exist_ok=True, parents=True)
        copyfile(path, out)
    return verify_project(destination, expected)


def _binding(run, choice):
    return {
        "review": run["id"],
        "generation": run["generation"],
        "choice": choice,
        "hash": run["candidates"][choice]["hash"],
        "baseline_hash": run["baseline"]["hash"],
        "shell_hash": run["plan"]["shell_hash"],
    }


def _receipt(store, run, choice):
    name = digest(_binding(run, choice)) + ".json"
    return local_path(store.path.parent / "native-checks" / name, must_exist=False)


def _start(path, directory):
    # Only the start can replace this pointer. A late worker can complete its
    # own directory, never overwrite a newer attempt or its failure.
    with NamedTemporaryFile("w", dir=directory, encoding="utf8", delete=False) as pending:
        json.dump({"directory": directory.name}, pending)
        pending.flush()
        os.fsync(pending.fileno())
    os.replace(pending.name, path)


def previous_native(store, run, choice):
    if run["status"] not in ("pending", "accepted"):
        return None
    try:
        path = _receipt(store, run, choice)
        prior = False
        if (
            not path.exists()
            and run["status"] == "accepted"
            and run.get("choice") == choice
            and run["current_hash"] == run["candidates"][choice]["hash"]
        ):
            # Accepting this exact candidate increments the generation. Label
            # its completed pre-acceptance check as history, never certify a new run.
            path = _receipt(store, {**run, "generation": run["generation"] - 1}, choice)
            prior = True
        if not path.exists():
            return None
        current = _select(store, run["id"], run["generation"], choice)
        _require(_binding(run, choice) == _binding(current, choice))
        pointer = json.loads(path.read_bytes())
        _require(re.fullmatch("[0-9a-f]{32}", pointer["directory"]))
        directory = path.parent / pointer["directory"]
        seal = local_path(directory / "complete.sha256", must_exist=False)
        if not seal.exists():
            return {"warning": "前次原生核查未完成，请核对客户端状态后重新检查。"}
        checksum = seal.read_text("ascii")
        report = directory / "native.json"
        data = json.loads(evidence_bytes(report, checksum))
        result = data["result"]
        expected = _binding(current, choice)
        if prior:
            expected["generation"] -= 1
        _require(all(result[key] == value for key, value in expected.items()))
        _require(digest(data["before"]) == result["hash"] and data["script"] == file_hash(SCRIPT))
        project = local_path(current["candidates"][choice]["project"])
        _require(project_files(directory / "copy" / project.name) == data["after"])
        design = Eprj3IO.read(project)
        verify_readback(design, data["before"])
        observed = _candidate_summary(data["measurements"], design, run["candidates"][choice])
        _require(all(result[k] == v for k, v in observed.items()))
        _require(json.loads(path.read_bytes()) == pointer)
        if prior:
            return {
                "previous": True,
                "finished": result["finished"],
                "file": str(report),
                "sha256": checksum,
            }
        return {**result, "file": str(report), "sha256": checksum}
    except (ValueError, OSError, KeyError, TypeError, AttributeError):
        return {"warning": "原生检查记录与当前候选或脚本不符，无法确认，请重新核查。"}


def verify_native(store, rid, generation, choice):
    """Run without any SQL write lock. A concurrent edit invalidates the result."""
    if type(generation) is not int or generation < 0 or not isinstance(choice, str):
        raise ValueError("原生核查需要当前版本号和方案。")
    run = _select(store, rid, generation, choice)
    candidate = run["candidates"][choice]
    source = local_path(candidate["project"])
    directory = output_path(store.path.parent / "native-checks" / uuid4().hex)
    directory.mkdir(parents=True)
    receipt = _receipt(store, run, choice)
    _start(receipt, directory)
    client, version = offline_desktop()
    project = directory / "copy" / source.name
    files = _stage(source, candidate["hash"], project)
    # The native checker can miss a wire that joins two differently named groups.
    # Require the independent sheet and copper checks again on the actual copy.
    design, _ = read_verified(project)
    verify_readback(design, files)
    index = project / (source.name + ".eprj3")
    original = json.loads(index.read_bytes())
    args = _documents(original)
    if exchange := candidate.get("exchange"):
        args["connector"] = exchange["ref"]
    started = datetime.now().astimezone()
    script = SCRIPT.read_bytes()
    with inspection_session(client, index) as editor:
        try:
            response = editor.invoke(script.decode("utf8"), args, timeout=120)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            raise NativeCheckError(
                "未取得完整检查结果。请核对完全离线模式、客户端版本和文档状态。"
            ) from exc
    # An open/close in desktop 4.1.128 can reserialize the JSON index.
    # Require the same JSON and byte-exact streams, libraries and attachments.
    after = project_files(project)
    _require(
        {**after, index.name: files[index.name]} == files
        and json.loads(index.read_bytes()) == original,
        "检查副本打开后内容发生变化，结果不代表原候选。",
    )
    result = _candidate_summary(response, design, candidate)
    if _select(store, rid, generation, choice) != run:
        raise StalePlan("检查期间候选或评审发生变化。")
    summary = {
        **result,
        **_binding(run, choice),
        "bridge": version,
        "started": started.isoformat(timespec="seconds"),
        "finished": datetime.now().astimezone().isoformat(timespec="seconds"),
    }
    report = directory / "native.json"
    record = {
        "result": summary,
        "before": files,
        "after": after,
        "measurements": response,
        "script": sha256(script),
    }
    with report.open("x", encoding="utf8") as f:
        json.dump(record, f, indent=2, ensure_ascii=False, allow_nan=False)
    checksum = file_hash(report)
    if file_hash(SCRIPT) != sha256(script):
        raise StalePlan("核查程序已更新。")
    with (directory / "complete.sha256").open("x", encoding="ascii") as done:
        done.write(checksum)
    if json.loads(receipt.read_bytes()).get("directory") != directory.name:
        raise StalePlan("其他窗口已开始新检查。")
    return {**summary, "file": str(report), "sha256": checksum}
