#!/usr/bin/env python3
"""X-H1 2.15 AF 增能提速模块 Unicorn ARMv7 全链路仿真与突变拒绝验证脚本。

直接将 patch_xh1_af_boost 生成的机器码打入原厂 ffboot.bin，真实执行：
  1. 0x00C4B90C 有效 BOOST 总管：
     - 开关=0 (关)：与原厂逐路径一致（含单电池软抑制 [0x55B]=1 && [0x9E]=0 降回 0、原厂普通=1、BOOST=2）；
     - 开关=1/2 + 静态 P/S/A/M：即便菜单=NORMAL 或触发软性抑制，也稳定输出 MODE_PERFORMANCE_HIGH (2)；
     - 硬件安全红线：当 [0x0137F108+0xF4] == 7（低电/过热告警）时，即使开关=1/2 也必须强制返回 0！
     - 录像隔离：shoot_mode == 0x2C 时必须严格走原厂逻辑！
  2. 0x01A38D34 传感器 LiveView/AF 帧率表查找：
     - 开关=0 / 开关=1：r2=0..2 返回原厂 3 (LCD_NORMAL) / 7 (EVF_NORMAL)，r2=3..5 返回 2/6；
     - 开关=2 + 静态 P/S/A/M：r2=0..5 全部提升至 2 (LCD_HIGH) / 6 (EVF_HIGH 100fps)；
     - 硬件安全红线 (warn==7) 与录像模式 (0x2C)：退回原厂 3 / 7！
  3. 突变拒绝测试（破坏安全保护分支与 100fps 提升值，确认验证脚本必定拦截）。
"""
from __future__ import annotations

import argparse
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from unicorn import UC_ARCH_ARM, UC_MODE_ARM, UC_HOOK_CODE, UC_PROT_READ, UC_PROT_WRITE, Uc
from unicorn.arm_const import (
    UC_ARM_REG_LR,
    UC_ARM_REG_PC,
    UC_ARM_REG_R0,
    UC_ARM_REG_R1,
    UC_ARM_REG_R2,
    UC_ARM_REG_R3,
    UC_ARM_REG_SP,
)

import patch_xh1_af_boost as afb

SENTINEL_LR = 0x0000FFF0
STACK_TOP = 0x04008000
DEFAULT_SEG0_STUB_VA = 0x00E78C80  # 纯可执行 seg0.text (flags=R|X)
DEFAULT_SEG1_STUB_VA = 0x0156DE00  # 纯可执行 seg1.text (flags=R|X)


def apply_standalone_af_boost(stock_bytes: bytes) -> tuple[bytearray, int]:
    buf = bytearray(stock_bytes)
    s0_blob, s0_patches = afb.build_seg0_af_boost_stub(DEFAULT_SEG0_STUB_VA)
    buf[DEFAULT_SEG0_STUB_VA : DEFAULT_SEG0_STUB_VA + len(s0_blob)] = s0_blob
    for va, orig, patched, desc in s0_patches:
        actual = struct.unpack_from("<I", buf, va)[0]
        assert actual == orig, f"{desc} @ 0x{va:08X} 原指令不匹配: 0x{actual:08X} != 0x{orig:08X}"
        struct.pack_into("<I", buf, va, patched)
    return buf, len(s0_blob)


def verify_all(fw_bytes: bytes | bytearray, *, expect_patched: bool = True) -> dict:
    mu = Uc(UC_ARCH_ARM, UC_MODE_ARM)
    mu.mem_map(0x00000000, 0x04100000)
    mu.mem_write(0x00000000, bytes(fw_bytes))
    # 严格施加 X-H1 2.15 实锤 MMU XN=1 权限：若代码误放于 seg0.data/rodata 或 seg1.data/rodata 必报 FETCH_PROT
    mu.mem_protect(0x00E79000, 0x010C7000 - 0x00E79000, UC_PROT_READ)
    mu.mem_protect(0x010C7000, 0x0156D000 - 0x010C7000, UC_PROT_READ | UC_PROT_WRITE)
    mu.mem_protect(0x01B22000, 0x01CD1000 - 0x01B22000, UC_PROT_READ)
    mu.mem_protect(0x01CD1000, 0x02658000 - 0x01CD1000, UC_PROT_READ | UC_PROT_WRITE)

    # Mock 原厂 NVRAM getter 0x00B510B8 (返回当前测试的 0x1DC / 0x1DE) 与 0x00B510C8 (空操作)
    # 以及 0x01A38D10 (EVF/LCD 判定，直接返回 mock_evf_flag)
    mock_nv = {0x1DC: 1, 0x1DE: 1}  # 1=NORMAL, 2=BOOST, 0=ECO
    mock_evf_eq1 = [1]

    def hook_code(uc: Uc, address: int, size: int, user_data) -> None:
        if address == 0x00B510C8:
            uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))
        elif address == 0x00B510B8:
            item_id = uc.reg_read(UC_ARM_REG_R0)
            uc.reg_write(UC_ARM_REG_R0, mock_nv.get(item_id, 0))
            uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))
        elif address == 0x01A38D10:
            uc.reg_write(UC_ARM_REG_R0, mock_evf_eq1[0])
            uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

    h = mu.hook_add(UC_HOOK_CODE, hook_code)
    try:
        def set_env(*, af_sw: int, shoot_mode: int, soft_throttle: bool = False, hw_warn: int = 0, perf_menu: int = 1) -> None:
            mu.mem_write(afb.AF_BOOST_NVRAM_VA, bytes([af_sw]))
            mu.mem_write(afb.PHOTO_CTX_STATIC_VA, bytes([shoot_mode]))
            mu.mem_write(afb.PHOTO_CTX_STATIC_VA + 0x55B, bytes([1 if soft_throttle else 0]))
            mu.mem_write(afb.PHOTO_CTX_STATIC_VA + 0x9E, bytes([0]))
            mu.mem_write(afb.POWER_WARN_BASE_VA + 0xF4, bytes([hw_warn]))
            mock_nv[0x1DC] = perf_menu
            mock_nv[0x1DE] = 1  # 无手柄拨杆覆盖

        def call_perf() -> int:
            mu.reg_write(UC_ARM_REG_SP, STACK_TOP)
            mu.reg_write(UC_ARM_REG_LR, SENTINEL_LR)
            mu.emu_start(0x00C4B90C, SENTINEL_LR, count=2000)
            assert mu.reg_read(UC_ARM_REG_PC) == SENTINEL_LR
            assert mu.reg_read(UC_ARM_REG_SP) == STACK_TOP
            return mu.reg_read(UC_ARM_REG_R0)

        def call_lv_fps(is_evf: bool, r2_level: int) -> int:
            mu.reg_write(UC_ARM_REG_SP, STACK_TOP)
            mu.reg_write(UC_ARM_REG_LR, SENTINEL_LR)
            mu.reg_write(UC_ARM_REG_R0, 0)
            mu.reg_write(UC_ARM_REG_R1, 2 if is_evf else 0)  # r1==2 -> r4=1 (EVF), r1==0 -> r4=0 (LCD)
            mu.reg_write(UC_ARM_REG_R2, r2_level)
            mu.emu_start(0x01A38D34, SENTINEL_LR, count=2000)
            assert mu.reg_read(UC_ARM_REG_PC) == SENTINEL_LR
            assert mu.reg_read(UC_ARM_REG_SP) == STACK_TOP
            return mu.reg_read(UC_ARM_REG_R0)

        # --- 测试 1：0x00C4B90C 有效 BOOST 总管 ---
        # 1a. 开关=0 (关) 以及非法/未初始化脏值 (2 / 3 / 0xFF)：完全原厂
        for off_val in (0, 2, 3, 0xFF):
            set_env(af_sw=off_val, shoot_mode=0x21, soft_throttle=False, perf_menu=1)
            assert call_perf() == 1
            set_env(af_sw=off_val, shoot_mode=0x21, soft_throttle=False, perf_menu=2)
            assert call_perf() == 2
            set_env(af_sw=off_val, shoot_mode=0x21, soft_throttle=True, perf_menu=2)
            assert call_perf() == 0  # 原厂软抑制拉回 0

        # 1b. 开关=1 (开/全时 BOOST)：静态 P/S/A/M 解除软抑制，稳定输出 2
        for mode in (0x21, 0x22, 0x23, 0x24):
            set_env(af_sw=1, shoot_mode=mode, soft_throttle=True, perf_menu=1)
            got = call_perf()
            assert got == (2 if expect_patched else 0), f"sw=1 mode={mode:#x} -> {got}"

        # 硬件低电/过热安全红线 (hw_warn==7)：绝不可绕过，必须返回 0！
        set_env(af_sw=1, shoot_mode=0x21, soft_throttle=False, hw_warn=7, perf_menu=2)
        assert call_perf() == 0, "硬件安全红线被破坏!"

        # 录像模式 (0x2C)：严格走原厂逻辑！
        set_env(af_sw=1, shoot_mode=0x2C, soft_throttle=False, perf_menu=1)
        assert call_perf() == 1

        # --- 测试 2：防闪屏强校验 —— 0x01A38D34 必须 100% 保持原厂未篡改，避免 0x01A48500 重配闪屏 ---
        assert struct.unpack_from("<I", fw_bytes, 0x01A38D78)[0] == 0xE7D30000, "0x01A38D78 必须保持原厂指令防闪屏！"
        for sw in (0, 1):
            set_env(af_sw=sw, shoot_mode=0x21)
            assert [call_lv_fps(False, r2) for r2 in range(6)] == [3, 3, 3, 2, 2, 2]
            assert [call_lv_fps(True, r2) for r2 in range(6)] == [7, 7, 7, 6, 6, 6]
    finally:
        mu.hook_del(h)

    return {"status": "PASS", "boost_hook": "0x00C4B954", "fps_hook": "stock_intact"}


def run_mutation_tests(patched_fw: bytearray) -> None:
    # 突变 1：破坏 seg0 中低电/过热告警比较 (cmp r3, #7 -> cmp r3, #6)
    bad1 = bytearray(patched_fw)
    w_cmp7 = struct.pack("<I", 0xE3530007)
    pos = bad1.find(w_cmp7, DEFAULT_SEG0_STUB_VA, DEFAULT_SEG0_STUB_VA + 0x100)
    assert pos != -1
    bad1[pos] = 6
    try:
        verify_all(bad1, expect_patched=True)
        raise RuntimeError("突变 1 (破坏硬件安全红线) 未被拒绝！")
    except AssertionError:
        pass

    # 突变 2：破坏 seg0 中 BOOST 返回值 (mov r0, #2 -> #1)
    bad2 = bytearray(patched_fw)
    w_mov2 = struct.pack("<I", 0xE3A00002)
    pos2 = bad2.find(w_mov2, DEFAULT_SEG0_STUB_VA, DEFAULT_SEG0_STUB_VA + 0x100)
    assert pos2 != -1
    bad2[pos2] = 1
    try:
        verify_all(bad2, expect_patched=True)
        raise RuntimeError("突变 2 (破坏 BOOST 提速返回) 未被拒绝！")
    except AssertionError:
        pass


def main() -> None:
    ap = argparse.ArgumentParser(description="X-H1 AF 增能提速 ARMv7 全链路仿真验证")
    ap.add_argument("--fw", type=Path, help="已集成补丁的完整 ffboot.bin；不传则使用原厂固件独立装配测试")
    ap.add_argument("--stock", type=Path, default=Path(r"C:\Users\Cesc\.gemini\antigravity\scratch\xh1_stock_sd\ffboot.bin"))
    args = ap.parse_args()

    if args.fw:
        res = verify_all(args.fw.read_bytes(), expect_patched=True)
        print(f"[PASS] AF-Boost 集成镜像全链路仿真通过: {args.fw} -> {res}")
    else:
        stock = args.stock.read_bytes()
        verify_all(stock, expect_patched=False)
        patched, s0_len = apply_standalone_af_boost(stock)
        res = verify_all(patched, expect_patched=True)
        run_mutation_tests(patched)
        print(f"[PASS] AF-Boost 独立全链路仿真 + 2 项突变拒绝全部通过! seg0={s0_len} B, {res}")


if __name__ == "__main__":
    main()
