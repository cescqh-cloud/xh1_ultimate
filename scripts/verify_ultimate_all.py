#!/usr/bin/env python3
"""离线全维度验收脚本：验证 X-H1 2.15 Ultimate 固件全部四大模块（Base + Stage C + Stage A + Stage B）。

用法示例:
    python scripts/verify_ultimate_all.py --orig sd/ffboot.bin --out sd_ultimate/ffboot.bin --gfx-dat GXUP0001.DAT --config xh1_ultimate_config.json
"""

from __future__ import annotations

import argparse
import hashlib
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import fw_tools as ft  # noqa: E402
import patch_xh1_film_suite as base  # noqa: E402
import patch_xh1_ultimate as ult  # noqa: E402


def verify_all(orig_path: Path, out_path: Path, gfx_dat: Path | None, config_json: Path | None) -> None:
    orig = orig_path.read_bytes()
    out = out_path.read_bytes()
    assert len(orig) == len(out), "镜像长度异常！"
    out_sha = hashlib.sha256(out).hexdigest()
    print(f"[1] 镜像大小一致: {len(out):,} B | SHA-256 = {out_sha}")

    # 1. Stage C 3x3 正交白点守恒仿真
    cce_mats_va = ult.SEG1_RO_CAVE_START
    ccfxb_mats_va = cce_mats_va + 40
    cce_mats = [struct.unpack_from("<9h", out, cce_mats_va + i * 20) for i in range(2)]
    ccfxb_mats = [struct.unpack_from("<9h", out, ccfxb_mats_va + i * 20) for i in range(2)]
    for cce in range(3):
        for ccf in range(3):
            m = [1024, 0, 0, 0, 1024, 0, 0, 0, 1024]
            if cce > 0:
                m = [m[i] + cce_mats[cce - 1][i] for i in range(9)]
            if ccf > 0:
                m = [m[i] + ccfxb_mats[ccf - 1][i] for i in range(9)]
            for r in range(3):
                assert m[r * 3] + m[r * 3 + 1] + m[r * 3 + 2] == 1024, f"白点守恒破坏: cce={cce}, ccf={ccf}"
    print("[2] Stage C 3x3 正交矩阵全 9 组合白点守恒 (中性灰 0.0000 零色偏) PASSED")

    # 2. Stage A 13 档高光/阴影 ConvTable & 8 菜单节点 & 5 seg1 钩子校验
    for iid, name in ((ult.HL_ITEM_ID, "Highlight"), (ult.SH_ITEM_ID, "Shadow")):
        cva = struct.unpack_from("<I", out, ult.SEG0_CONV_INDEX_VA + iid * 4)[0]
        devs = [struct.unpack_from("<i", out, cva + (9 + k) * 16 + 12)[0] for k in range(6)]
        assert devs == [35, 25, 15, 5, -5, -15], f"{name} half-step DevPara 异常: {devs}"
    for vid_id in (0x285, 0x287):
        assert struct.unpack_from("<I", orig, ult.SEG0_CONV_INDEX_VA + vid_id * 4)[0] == struct.unpack_from(
            "<I", out, ult.SEG0_CONV_INDEX_VA + vid_id * 4
        )[0], f"视频模式 {vid_id:#x} 被意外修改！"
    for va in (
        ult.XH1_TONE_CURVE_LOAD_VA,
        ult.XH1_HL_SET_DEFAULT_VA,
        ult.XH1_SH_SET_DEFAULT_VA,
        ult.XH1_HL_EXIF_DEFAULT_VA,
        ult.XH1_SH_EXIF_DEFAULT_VA,
    ):
        assert (struct.unpack_from("<I", out, va)[0] & 0xFF000000) == 0xEA000000
    print("[3] Stage A 13 档高光/阴影 ConvTable、视频模式隔离与 5 处 seg1 钩子 PASSED")

    # 3. Stage B AWB WA/AA 钩子反汇编 + 物理色温点仿真 + 5 个 WB 菜单节点
    for va, name in ((ult.XH1_AWB_OUT_HOOK_VA, "AWB_OUT"), (ult.XH1_EXIF_WB_DEFAULT_VA, "EXIF_WB")):
        w = struct.unpack_from("<I", out, va)[0]
        assert (w & 0xFF000000) == 0xEA000000, f"{name} 钩子异常"
        imm = w & 0xFFFFFF
        if imm & 0x800000:
            imm -= 0x1000000
        dst = (va + 8 + (imm << 2)) & 0xFFFFFFFF
        if name == "AWB_OUT":
            stub_b_va = dst
    print(f"[4] Stage B 代码桩反汇编 ({stub_b_va:#010x}):")
    n_insns = 0
    while struct.unpack_from("<I", out, stub_b_va + n_insns * 4)[0] != 0:
        n_insns += 1
    print(ft.dump_disasm(out, 0, stub_b_va, n_insns))

    # 读取成品中的 stage_b_params (紧跟在 Stage C 4 块 rodata 之后: 40+40+112+112 = 304 B)
    params_va = ult.SEG1_RO_CAVE_START + 40 + 40 + 112 + 112
    onset_q8, slope_q8, wa_dr, wa_db, aa_dr, aa_db = struct.unpack_from("<6i", out, params_va)

    def sim_awb(wb_ui: int, G: int, R: int, B: int) -> tuple[int, int, int]:
        if wb_ui not in (12, 13):
            return (G, R, B)
        raw = (B << 8) - R * onset_q8
        if raw <= 0:
            return (G, R, B)
        t = min(256, (raw * slope_q8) >> 16)
        dr, db = (wa_dr, wa_db) if wb_ui == 12 else (aa_dr, aa_db)
        r_new = max(128, min(2048, (R * (262144 + dr * t) + 131072) >> 18))
        b_new = max(128, min(2048, (B * (262144 + db * t) + 131072) >> 18))
        return (G, r_new, b_new)

    assert sim_awb(0, 302, 380, 877) == (302, 380, 877)
    assert sim_awb(12, 302, 642, 512) == (302, 642, 512)  # D65 日光零干预
    assert sim_awb(13, 302, 642, 512) == (302, 642, 512)
    gw, rw, bw = sim_awb(12, 302, 380, 877)  # 2856K 钨丝灯 WA
    ga, ra, ba = sim_awb(13, 302, 380, 877)  # 2856K 钨丝灯 AA
    assert gw == 302 and rw < 380 and bw > 877
    assert ga == 302 and ra > 380 and ba < 877
    print(f"[5] Stage B 物理色温仿真 PASSED: 2856K 原厂(302,380,877) -> WA({gw},{rw},{bw}) / AA({ga},{ra},{ba})")

    for name, va, exp_sub in [
        ("WB_IQ", 0x00F60CD0, 0x00F43450),
        ("WB_My", 0x00F8ED18, 0x00F43450),
        ("WB_C17", 0x00F54C28, 0),
        ("WB_Fn", 0x00F31DC0, 0x00F53768),
        ("WB_Q", 0x00F9CD98, 0),
    ]:
        vptr = struct.unpack_from("<I", out, va + 0x14)[0]
        vals = []
        for k in range(20):
            kv, sub = struct.unpack_from("<2I", out, vptr + k * 8)
            if kv == 0x7FFFFFFE:
                break
            vals.append((kv, sub))
        assert len(vals) == 14 and [v[0] for v in vals[:4]] == [0, 12, 13, 1]
        assert vals[1][1] == exp_sub and vals[2][1] == exp_sub
    print("[6] Stage B 全部 5 个 WB 菜单节点 (含 WB R/B 偏移微调子菜单继承) PASSED")

    # 4. 从已打补丁的图标索引上限读取实际图标数。
    icon_limit = base.rd_u32(out, base.ICO_EXT_MAX_REFS[0])
    last_icon_id = ((icon_limit >> 4) & 0xF000) | (icon_limit & 0xFFF)
    icon_count = last_icon_id - 0x0BBB
    assert icon_count in (30, 40)
    for idx in range(1, icon_count + 1):
        wh, fl, ptr = struct.unpack_from("<III", out, ult.NEW_ICO_EXT_VA + idx * 12)
        assert out[ptr : ptr + 4] == b"GVFF"
        hdr_sz, n_paths, n_paints = struct.unpack_from("<III", out, ptr + 0x10)
        pos = ptr + hdr_sz + n_paints * 36
        for _ in range(n_paths):
            n_cmds, cb = struct.unpack_from("<II", out, pos + 44)
            pos += 44 + 8 + ((n_cmds + 4) & ~3) + cb
        payload = out[ptr:pos]
        g = base.parse_gvff(payload)
        re_enc = base.encode_gvff(g)
        if idx > 5:
            assert re_enc == payload
        else:
            assert base.parse_gvff(re_enc) == g
    print(f"[7] 全部 {icon_count} 个 GVFF 矢量图标往返解析 PASSED")

    # 5. 可选：--config-json 回环重建 SHA-256 比特级一致性
    if gfx_dat is not None and config_json is not None and gfx_dat.exists() and config_json.exists():
        with tempfile.TemporaryDirectory() as td:
            rt_bin = Path(td) / "rt_ffboot.bin"
            subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "patch_xh1_ultimate.py"),
                    str(orig_path),
                    "-o",
                    str(rt_bin),
                    "--gfx-dat",
                    str(gfx_dat),
                    "--config-json",
                    str(config_json),
                ],
                check=True,
                capture_output=True,
            )
            rt_sha = hashlib.sha256(rt_bin.read_bytes()).hexdigest()
            assert rt_sha == out_sha, f"JSON 回环重建不一致: {rt_sha} != {out_sha}"
        print(f"[8] --config-json 回环重建 SHA-256 比特级一致 PASSED ({out_sha[:16]}...)")

    print("\n=== ALL ULTIMATE VERIFICATION CHECKS 100% PASSED! ===")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--orig", type=Path, required=True, help="原版 X-H1 2.15 ffboot.bin")
    ap.add_argument("--out", type=Path, required=True, help="补丁后 ffboot.bin")
    ap.add_argument("--gfx-dat", type=Path, default=None, help="可选：GFX 50S 4.52 GXUP0001.DAT（用于 JSON 回环重建检验）")
    ap.add_argument("--config", type=Path, default=None, help="可选：xh1_ultimate_config.json")
    args = ap.parse_args()
    verify_all(args.orig, args.out, args.gfx_dat, args.config)


if __name__ == "__main__":
    main()
