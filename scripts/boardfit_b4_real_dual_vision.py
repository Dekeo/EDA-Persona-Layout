"""Blind two-model benchmark on archived B4 real manufacturer PDF pages.

Compares local offline qwen3-vl:4b (archived in outputs/boardfit-b4/local-vision/)
against an explicitly authorized cloud vision provider on the EXACT same raster
SHA-256 and generic PROMPT. Writes outputs to a separate folder without modifying
local-vision/ or historical archives.
"""

import argparse
import json
from pathlib import Path

from eda_persona_layout.boardfit.port_records import (
    LandPattern,
    PortRecord,
    Source,
    apply_vision,
    inspect_record,
    millimetres,
)
from eda_persona_layout.boardfit.verification import save
from eda_persona_layout.core.revision_meta import sha256
from eda_persona_layout.llm.port_vision import PROMPT, compare_transcriptions, transcribe_provider
from eda_persona_layout.llm.store import ProviderStoreManager

VIEWS_PROMPT = (
    "Read the connector mechanical engineering drawing (orthographic views and dimension callouts). "
    "Return only one JSON object with these exact 12 keys: model, unit, tolerance, W, H, D, Z, L, P, X, Y, T. "
    "model = printed part model; unit = primary unit (mm, mil, or in); tolerance = general symmetric tolerance if printed; "
    "W = receptacle mouth opening width; H = receptacle mouth opening height; "
    "D = lateral offset of mouth center relative to land pattern center (empty if not explicitly dimensioned); "
    "Z = mouth centerline height above PCB mounting surface; "
    "L = land pattern datum origin to mating face; "
    "P = mating face projection beyond PCB edge; "
    "X = overall body length/depth along mating axis; "
    "Y = overall body width across front; "
    "T = overall body height above PCB. "
    "Copy printed nominal numbers in the primary unit only (omit +/- tolerance suffixes on dimension values). "
    "All values must be strings. Use an empty string for any dimension not explicitly shown; never guess or calculate."
)


def run_benchmark(
    b4_root: Path,
    out_dir: Path,
    *,
    provider_name: str,
    model_override: str | None = None,
    allow_cloud: bool = False,
    use_views_prompt: bool = False,
    reasoning_effort: str = "auto",
) -> dict:
    if not allow_cloud:
        raise ValueError("调用云端视觉模型必须显式传 --allow-cloud")
    lv_dir = b4_root / "local-vision"
    lv = json.loads((lv_dir / "summary.json").read_text("utf-8"))
    by_hash = {sha256(p.read_bytes()): p for p in lv_dir.glob("*.png")}

    out_dir.mkdir(parents=True, exist_ok=True)
    store = ProviderStoreManager().load()
    cfg = store.profiles.get(provider_name)
    if cfg is None:
        raise ValueError(f"未找到供应商配置：{provider_name}")
    updates = {"reasoning_effort": reasoning_effort}
    if model_override:
        updates["model"] = model_override
    cfg = cfg.model_copy(update=updates)
    active_prompt = VIEWS_PROMPT if use_views_prompt else PROMPT

    results = []
    m2_models_exact = 0
    m2_mouth_pairs = 0
    m2_mouth_exact = 0
    m2_all_ref_fields = 0
    m2_all_ref_hits = 0
    m1_all_ref_hits = 0

    for entry in lv["results"]:
        src_name = entry["source"]
        img_hash = entry["image_sha256"]
        img_path = by_hash.get(img_hash)
        if img_path is None:
            raise FileNotFoundError(f"Missing raster PNG for {src_name} ({img_hash[:16]})")
        raw_bytes = img_path.read_bytes()
        local_raw = json.loads((b4_root / "local-vision" / f"{src_name}.json").read_text("utf-8"))
        if local_raw["image_sha256"] != img_hash:
            raise ValueError(f"Image SHA-256 mismatch on {src_name}")

        cached_path = out_dir / f"{src_name}.json"
        if cached_path.is_file():
            candidate = json.loads(cached_path.read_text("utf-8"))
            if (
                candidate.get("image_sha256") == img_hash
                and candidate.get("prompt") == active_prompt
                and candidate.get("model") == cfg.redact(cfg.model)
            ):
                cloud_raw = candidate
            else:
                cloud_raw = transcribe_provider(
                    cfg, raw_bytes, allow_cloud=True, prompt=active_prompt, timeout_sec=120.0
                )
                save(cached_path, cloud_raw)
        else:
            cloud_raw = transcribe_provider(
                cfg, raw_bytes, allow_cloud=True, prompt=active_prompt, timeout_sec=120.0
            )
            save(cached_path, cloud_raw)
        diff = (
            compare_transcriptions(local_raw, cloud_raw)
            if active_prompt == local_raw.get("prompt")
            else {"disagreements": []}
        )

        ref_model = entry.get("reference_model")
        m2_model = cloud_raw["values"]["model"]
        model_exact = bool(ref_model and m2_model == ref_model)
        if ref_model and model_exact:
            m2_models_exact += 1

        ref_diffs = entry.get("differences") or {}
        m2_diffs = {}
        m2_hits = 0
        m1_hits = 0
        for code, ref_info in ref_diffs.items():
            ref_mm = ref_info.get("reference_mm")
            if ref_mm is None:
                continue
            m2_all_ref_fields += 1
            m1_mm = ref_info.get("reading_mm")
            if m1_mm is not None and abs(m1_mm - ref_mm) <= 0.015:
                m1_hits += 1
                m1_all_ref_hits += 1
            raw_val = cloud_raw["values"].get(code, "")
            try:
                m2_mm = (
                    millimetres(raw_val, cloud_raw["values"].get("unit", ""), tolerance=False)
                    if raw_val
                    else None
                )
            except ValueError:
                m2_mm = None
            delta = round(m2_mm - ref_mm, 4) if m2_mm is not None else None
            if delta is not None and abs(delta) <= 0.015:
                m2_hits += 1
                m2_all_ref_hits += 1
            m2_diffs[code] = {
                "field": ref_info["field"],
                "reference_mm": ref_mm,
                "local_mm": m1_mm,
                "cloud_raw": raw_val,
                "cloud_mm": m2_mm,
                "cloud_delta_mm": delta,
            }

        w_ref = m2_diffs.get("W")
        h_ref = m2_diffs.get("H")
        mouth_exact = None
        if w_ref and h_ref:
            m2_mouth_pairs += 1
            mouth_exact = (
                w_ref["cloud_delta_mm"] is not None
                and abs(w_ref["cloud_delta_mm"]) <= 0.015
                and h_ref["cloud_delta_mm"] is not None
                and abs(h_ref["cloud_delta_mm"]) <= 0.015
            )
            if mouth_exact:
                m2_mouth_exact += 1

        blank = PortRecord(
            model=ref_model or src_name,
            drawing_model="",
            unit="",
            source=Source(
                name=f"{src_name}.pdf",
                page=entry["page"],
                sha256=entry["file_sha256"],
                image_sha256=img_hash,
                kind="drawing",
            ),
            pattern=LandPattern(
                name="",
                evidence="",
                mount="",
                datum="",
                face="",
                pads=[],
                shields=None,
                locators=None,
                slots=None,
                confirmed=False,
            ),
            fields={},
            confirmed=False,
        )
        insp = inspect_record(apply_vision(blank, cloud_raw))
        geom_alerts = [
            it["message"]
            for it in insp["issues"]
            if any(t in it["message"] for t in ("Z + H/2", "低于安装面", "双单位", "W、D、Y"))
        ]
        sec = cloud_raw["seconds"]
        row = {
            "source": src_name,
            "code": entry.get("code"),
            "page": entry["page"],
            "image_png": img_path.name,
            "image_sha256": img_hash,
            "reference_model": ref_model,
            "local_model": local_raw["values"]["model"],
            "cloud_model": m2_model,
            "cloud_model_exact": model_exact,
            "local_seconds": local_raw.get("total_seconds"),
            "cloud_seconds": sec,
            "cloud_usage": cloud_raw["usage"],
            "cloud_values": cloud_raw["values"],
            "local_ref_hits": m1_hits,
            "cloud_ref_hits": m2_hits,
            "ref_field_count": len(m2_diffs),
            "mouth_pair_exact": mouth_exact,
            "field_comparison": m2_diffs,
            "cloud_geometry_alerts": geom_alerts,
            "cross_model_disagreement_count": len(diff["disagreements"]),
            "cross_model_disagreements": diff["disagreements"],
        }
        results.append(row)
        print(
            f"{src_name:8s} | ref={ref_model!s:20s} | M2={m2_model:20s} "
            f"| hits M1={m1_hits}/{len(m2_diffs)} M2={m2_hits}/{len(m2_diffs)} "
            f"| mouth_ok={mouth_exact} | sec={sec} | alerts={len(geom_alerts)}",
            flush=True,
        )

    summary = {
        "scope": (
            "基于 B4 已归档的 10 页真实厂商 PDF 渲染图（严格相同 image_sha256 与通用 Prompt），"
            "对比本机离线 qwen3-vl:4b 与用户授权云端视觉模型的校正前原始读数。"
            "全部保持未确认，不用于自动换型。"
        ),
        "local_model": "qwen3-vl:4b",
        "cloud_model": f"{cfg.redact(cfg.vendor)}/{cfg.redact(cfg.model)}",
        "totals": {
            "pages": len(results),
            "compared_models": lv["summary"]["compared"],
            "local_models_exact": lv["summary"]["models_exact"],
            "cloud_models_exact": m2_models_exact,
            "mouth_pairs": m2_mouth_pairs,
            "local_mouth_pairs_exact": lv["summary"]["mouth_pairs_exact"],
            "cloud_mouth_pairs_exact": m2_mouth_exact,
            "total_reference_dimensions": m2_all_ref_fields,
            "local_reference_hits": m1_all_ref_hits,
            "cloud_reference_hits": m2_all_ref_hits,
            "confirmed": 0,
        },
        "results": results,
    }
    save(out_dir / "summary.json", summary)
    print("DONE_TOTALS:", json.dumps(summary["totals"], ensure_ascii=False))
    return summary


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--b4-root", type=Path, default=Path("outputs/boardfit-b4"))
    ap.add_argument("--out", type=Path, default=Path("outputs/boardfit-b4/dual-real-vision"))
    ap.add_argument("--provider", default="gpt")
    ap.add_argument("--model", default=None)
    ap.add_argument("--allow-cloud", action="store_true")
    ap.add_argument("--views-prompt", action="store_true")
    ap.add_argument("--effort", default="auto")
    args = ap.parse_args()
    run_benchmark(
        args.b4_root,
        args.out,
        provider_name=args.provider,
        model_override=args.model,
        allow_cloud=args.allow_cloud,
        use_views_prompt=args.views_prompt,
        reasoning_effort=args.effort,
    )
