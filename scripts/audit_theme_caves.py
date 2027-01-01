"""审计 Classic Shoulder Display 开放主题可安全使用的洞区与空间预算。"""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import build_fastboot as fb_lz
import patch_xh1_open_theme as open_theme
import patch_xh1_top_lcd_classic as classic
import patch_xh1_ultimate as ultimate

from tools.open_theme_format import CANVAS_BYTES, load_theme

STAGE_B_LZ_VA = fb_lz.STAGE_B_LZ_VA
STAGE_B_LZ_END = 0x00E78FE0


def _cave_tail(buf: bytes, lo: int, hi: int) -> int:
    """洞区内最后一个非零字节 + 1（即该基线的实际分配尾址）。"""
    return max((i for i in range(lo, hi) if buf[i] != 0), default=lo - 1) + 1


def _builtin_film_count(buf: bytes) -> int:
    """与 verify_open_theme.derive_layout 相同的描述符连续段扫描（基线无主题，恰 1 段）。"""
    desc_lo, desc_hi = classic.SEG0_TAIL_START, classic.SEG0_TAIL_END
    hits = [
        va for va in range(desc_lo, desc_hi - 8, 8)
        if struct.unpack_from("<BBHI", buf, va) == (128, 128, 0, classic.S2_DECOMP_BUF_VA)
    ]
    runs: list[list[int]] = []
    for va in hits:
        if runs and va == runs[-1][-1] + 8:
            runs[-1].append(va)
        else:
            runs.append([va])
    if len(runs) != 1:
        raise ValueError(f"基线应恰含 1 段内置 128×128 描述符，实际 {len(runs)} 段")
    return len(runs[0])


def audit(stock: bytes, baseline: bytes, package: Path, max_resources: int) -> dict:
    stock_sha = hashlib.sha256(stock).hexdigest()
    if stock_sha != classic.STOCK_SHA256:
        raise ValueError(f"原厂 ffboot.bin SHA-256 不匹配: {stock_sha}")
    theme = load_theme(package)
    streams = [fb_lz.lz_compress(bmp) for bmp in theme.bitmaps]
    for stream, bitmap in zip(streams, theme.bitmaps):
        if fb_lz.lz_decompress(stream, 0)[0] != bitmap:
            raise ValueError("主题资源 LZ77 回环失败")
    # 基线尾址全部从 --baseline 镜像（同配置、无主题构建）实际推导，
    # 不再 hardcode 22 档官方值——自订组合（如 rp_hn 24 款）同样适用。
    film_count = _builtin_film_count(baseline)
    s3_entry2_end = _cave_tail(baseline, ultimate.ENTRY2_CAVE_START, ultimate.ENTRY2_CAVE_END)
    s3_seg0_code_end = _cave_tail(baseline, ultimate.SEG0_CODE_CAVE_START, STAGE_B_LZ_VA)
    s3_seg1_head = _cave_tail(baseline, ultimate.SEG1_HEAD_CAVE_START, ultimate.SEG1_HEAD_CAVE_END)
    s3_seg1_ro = _cave_tail(baseline, ultimate.SEG1_RO_CAVE_START, ultimate.SEG1_RO_CAVE_END)
    bytes_per_glyph = 8
    # Entry2 增量必须按 max_resources 个资源投影：指针 4 B × N + LZ77 流 × N。
    # 只累加实际包的流长度会严重低估 22 资源情形（demo 只有 1 条流）。
    demo_stream_bytes = sum(len(s) for s in streams)
    worst_stream_bytes = max((len(s) for s in streams), default=0)
    if worst_stream_bytes < 1:
        raise ValueError("主题包没有任何资源，无法投影")
    delta_entry2_actual = 4 * len(streams) + demo_stream_bytes
    delta_entry2_typical = 4 * max_resources + worst_stream_bytes * max_resources
    delta_entry2_worst = 4 * max_resources + CANVAS_BYTES * max_resources
    delta_seg0 = bytes_per_glyph * max_resources + 28
    delta_seg1_head = 160 + 4 + 160
    delta_seg1_ro = 28
    entry2_end = s3_entry2_end + delta_entry2_typical
    entry2_end_worst = s3_entry2_end + delta_entry2_worst
    seg0_end = s3_seg0_code_end + delta_seg0
    seg1_head_end = s3_seg1_head + 3200 + delta_seg1_head
    seg1_ro_end = s3_seg1_ro + 3000 + delta_seg1_ro
    # 最坏情形（全部资源完全不可压缩，LZ77 流 = 2048 B）下能装下多少个资源
    worst_fit = (ultimate.ENTRY2_CAVE_END - s3_entry2_end) // (4 + CANVAS_BYTES)
    checks = {
        "stock_sha256": stock_sha,
        "baseline_sha256": hashlib.sha256(baseline).hexdigest(),
        "package_sha256": hashlib.sha256(package.read_bytes()).hexdigest(),
        "resource_count": len(theme.bitmaps),
        "max_resources": max_resources,
        "theme_lz_streams_bytes": demo_stream_bytes,
        "theme_raw_bitmaps_bytes": sum(len(b) for b in theme.bitmaps),
        "entry2": {
            "s3_end": hex(s3_entry2_end),
            "projected_end": hex(entry2_end),
            "projected_end_actual_package": hex(s3_entry2_end + delta_entry2_actual),
            "projected_end_worst_case": hex(entry2_end_worst),
            "limit": hex(ultimate.ENTRY2_CAVE_END),
            "headroom": ultimate.ENTRY2_CAVE_END - entry2_end,
            "headroom_actual_package": ultimate.ENTRY2_CAVE_END - (s3_entry2_end + delta_entry2_actual),
            "headroom_worst_case": ultimate.ENTRY2_CAVE_END - entry2_end_worst,
            "projection_basis": (
                f"max_resources={max_resources} 指针 4 B/资源 + LZ77 流；"
                f"typical 用本包最长流 {worst_stream_bytes} B 外推，worst_case 用 2048 B（不可压缩）"
            ),
            "worst_case_max_resources": worst_fit,
        },
        "seg0_code": {
            "s3_end": hex(s3_seg0_code_end),
            "projected_end": hex(seg0_end),
            "stage_b_lz_start": hex(STAGE_B_LZ_VA),
            "headroom": STAGE_B_LZ_VA - seg0_end,
            "stage_b_end": hex(STAGE_B_LZ_END),
        },
        "seg1_head": {
            "s3_end": hex(s3_seg1_head + 3200),
            "projected_end": hex(seg1_head_end),
            "limit": hex(ultimate.SEG1_HEAD_CAVE_END),
            "headroom": ultimate.SEG1_HEAD_CAVE_END - seg1_head_end,
        },
        "seg1_ro": {
            "s3_end": hex(s3_seg1_ro + 3000),
            "projected_end": hex(seg1_ro_end),
            "limit": hex(ultimate.SEG1_RO_CAVE_END),
            "headroom": ultimate.SEG1_RO_CAVE_END - seg1_ro_end,
        },
        "custom_glyph_range": {
            "first": hex(open_theme.first_theme_glyph(film_count)),
            "last": hex(open_theme.first_theme_glyph(film_count) + max_resources - 1),
            "film_count": film_count,
        },
    }
    ok = all(
        v["headroom"] >= 0
        for k, v in checks.items()
        if isinstance(v, dict) and "headroom" in v
    )
    # pass 只代表「按本包压缩率外推 22 资源」可行；最坏情形单列，不计入 pass。
    checks["entry2_worst_case_fits"] = worst_fit > 0
    checks["pass"] = ok
    return checks


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--stock", type=Path, required=True)
    ap.add_argument("--baseline", type=Path, required=True)
    ap.add_argument("--package", type=Path, required=True)
    ap.add_argument("--max-resources", type=int, default=22)
    ap.add_argument("--output", type=Path, required=True)
    args = ap.parse_args()
    result = audit(args.stock.read_bytes(), args.baseline.read_bytes(), args.package, args.max_resources)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
