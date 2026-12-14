#!/usr/bin/env python3
"""X-H1 2.15 XPan 65:24 宽画幅全链路 Unicorn ARMv7 仿真与突变拒绝验证脚本。

直接将 patch_xh1_xpan 生成的机器码打入原厂 ffboot.bin，在 Unicorn ARMv7-A 中真实执行：
  1. 0x00D504D8 动态裁剪引擎（L/M/S 静态大图 16px MCU 对齐 + Liveview 小图 4px 对齐 + 3:2/1:1/17:9 隔离）
  2. 0x00D52CD0 纵横比表（65:24 vs 原厂 16:9 / 3:2 / 1:1 / 17:9）
  3. 0x00D50890 静态高度表（L/M/S 2208/1568/1104 vs 原厂 3376/2384/1688）
  4. 0x00D4F3F8 51项分辨率表（L/M/S 16:9 静态映射 vs 3:2/1:1/录像隔离）
  5. 0x02792070 seg2 实时遮幅绘制桩（EVF 1280×854 与 LCD 720×480 纯黑遮幅 + 1px 细白框线，
     以及 ui_state!=0 / 录像模式 / 开关=0,2 零额外入队，原厂全局模板 0x02B21B14 零污染）
  6. 突变拒绝测试（故意破坏高度输出与遮幅颜色，验证断言必定拦截失败）。
"""
from __future__ import annotations

import argparse
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from unicorn import UC_ARCH_ARM, UC_MODE_ARM, UC_HOOK_CODE, UC_PROT_READ, UC_PROT_WRITE, UC_PROT_EXEC, Uc
from unicorn.arm_const import (
    UC_ARM_REG_LR,
    UC_ARM_REG_PC,
    UC_ARM_REG_R0,
    UC_ARM_REG_R1,
    UC_ARM_REG_R2,
    UC_ARM_REG_R3,
    UC_ARM_REG_R4,
    UC_ARM_REG_R5,
    UC_ARM_REG_R6,
    UC_ARM_REG_R7,
    UC_ARM_REG_R8,
    UC_ARM_REG_R9,
    UC_ARM_REG_R10,
    UC_ARM_REG_SP,
)

import patch_xh1_xpan as xpan

SENTINEL_LR = 0x0000FFF0
STACK_TOP = 0x04008000
SCRATCH_VA = 0x04010000
DEFAULT_SEG0_STUB_VA = 0x00E78C80  # 纯可执行 seg0.text (flags=R|X)
DEFAULT_SEG2_STUB_VA = 0x01B21BA0  # 纯可执行 seg1.text 尾洞 (flags=R|X)


def apply_standalone_xpan(stock_bytes: bytes) -> tuple[bytearray, int, int]:
    """在原厂基线上独立应用 XPan 补丁用于单元测试。"""
    buf = bytearray(stock_bytes)
    seg0_blob, seg0_patches, _ = xpan.build_seg0_xpan_stubs(DEFAULT_SEG0_STUB_VA)
    seg2_blob, seg2_patches = xpan.build_seg2_xpan_overlay_stub(DEFAULT_SEG2_STUB_VA)
    buf[DEFAULT_SEG0_STUB_VA : DEFAULT_SEG0_STUB_VA + len(seg0_blob)] = seg0_blob
    buf[DEFAULT_SEG2_STUB_VA : DEFAULT_SEG2_STUB_VA + len(seg2_blob)] = seg2_blob
    for va, orig, patched, desc in seg0_patches + seg2_patches:
        actual = struct.unpack_from("<I", buf, va)[0]
        assert actual == orig, f"{desc} @ 0x{va:08X} 原指令不匹配: 0x{actual:08X} != 0x{orig:08X}"
        struct.pack_into("<I", buf, va, patched)
    return buf, len(seg0_blob), len(seg2_blob)


def make_emulator(fw_bytes: bytes | bytearray) -> Uc:
    mu = Uc(UC_ARCH_ARM, UC_MODE_ARM)
    # 映射 64 MB 固件与 RAM 空间 + 1 MB 栈与临时缓冲，并严格施加 X-H1 2.15 实锤 MMU XN=1 权限！
    mu.mem_map(0x00000000, 0x04100000)
    mu.mem_write(0x00000000, bytes(fw_bytes))
    # 0x00D4101C / 0x0157A020 实锤：数据/只读段硬件禁止取指 (XN=1)，任何代码落入必触发 UC_ERR_FETCH_PROT
    mu.mem_protect(0x00E79000, 0x010C7000 - 0x00E79000, UC_PROT_READ)                 # seg0.rodata (R)
    mu.mem_protect(0x010C7000, 0x0156D000 - 0x010C7000, UC_PROT_READ | UC_PROT_WRITE) # seg0.data+bss (RW, XN=1)
    mu.mem_protect(0x01B22000, 0x01CD1000 - 0x01B22000, UC_PROT_READ)                 # seg1.rodata (R)
    mu.mem_protect(0x01CD1000, 0x02658000 - 0x01CD1000, UC_PROT_READ | UC_PROT_WRITE) # seg1.data+bss (RW, XN=1)
    mu.mem_protect(0x030DB000, 0x030DC000 - 0x030DB000, UC_PROT_READ | UC_PROT_WRITE) # seg2.tail (RW, XN=1)
    return mu


def run_func(
    mu: Uc,
    entry_va: int,
    *,
    r0: int = 0,
    r1: int = 0,
    r2: int = 0,
    r3: int = 0,
    extra_regs: dict[int, int] | None = None,
    max_insns: int = 5000,
) -> int:
    mu.reg_write(UC_ARM_REG_SP, STACK_TOP)
    mu.reg_write(UC_ARM_REG_LR, SENTINEL_LR)
    mu.reg_write(UC_ARM_REG_R0, r0)
    mu.reg_write(UC_ARM_REG_R1, r1)
    mu.reg_write(UC_ARM_REG_R2, r2)
    mu.reg_write(UC_ARM_REG_R3, r3)
    if extra_regs:
        for reg, val in extra_regs.items():
            mu.reg_write(reg, val)
    mu.emu_start(entry_va, SENTINEL_LR, count=max_insns)
    assert mu.reg_read(UC_ARM_REG_PC) == SENTINEL_LR, (
        f"函数 0x{entry_va:08X} 未正常返回 LR，停在 0x{mu.reg_read(UC_ARM_REG_PC):08X}"
    )
    assert mu.reg_read(UC_ARM_REG_SP) == STACK_TOP, (
        f"函数 0x{entry_va:08X} 栈未平衡: SP=0x{mu.reg_read(UC_ARM_REG_SP):08X}"
    )
    return mu.reg_read(UC_ARM_REG_R0)


def set_state(mu: Uc, *, xpan_mode: int, shoot_mode: int, ui_state: int = 0) -> None:
    mu.mem_write(xpan.XPAN_NVRAM_VA, bytes([xpan_mode]))
    mu.mem_write(xpan.PHOTO_CTX_STATIC_VA, bytes([shoot_mode]))
    mu.mem_write(xpan.PHOTO_CTX_PTR_VA, struct.pack("<I", xpan.PHOTO_CTX_STATIC_VA))
    mu.mem_write(xpan.UI_STATE_BASE_VA + 0x62, bytes([ui_state]))


def verify_all(fw_bytes: bytes | bytearray, *, expect_patched: bool = True) -> dict:
    mu = make_emulator(fw_bytes)

    # 1. 验证 0x00D504D8 动态裁剪引擎
    def call_crop(w: int, h: int, aspect: int) -> tuple[int, ...]:
        out_va = SCRATCH_VA
        mu.mem_write(out_va, b"\x00" * 24)
        run_func(mu, 0x00D504D8, r0=w, r1=h, r2=aspect, r3=out_va)
        return struct.unpack("<6I", mu.mem_read(out_va, 24))

    # 开关=0 (关)：16:9 走原厂 (6000×3372, top=314, bot=314)
    set_state(mu, xpan_mode=0, shoot_mode=0x21)
    assert call_crop(6000, 4000, 2) == (6000, 3372, 314, 314, 0, 0)
    assert call_crop(6000, 4000, 1) == (6000, 4000, 0, 0, 0, 0)
    assert call_crop(6000, 4000, 3) == (4000, 4000, 0, 0, 1000, 1000)

    # 开关=1 (仅遮幅)：16:9 仍走原厂（拍照成片不裁剪）
    set_state(mu, xpan_mode=1, shoot_mode=0x21)
    assert call_crop(6000, 4000, 2) == (6000, 3372, 314, 314, 0, 0)

    # 开关=2 (真直出 65:24) + 静态 P/S/A/M：
    for mode in (0x21, 0x22, 0x23, 0x24):
        set_state(mu, xpan_mode=2, shoot_mode=mode)
        if expect_patched:
            assert call_crop(6000, 4000, 2) == (6000, 2208, 896, 896, 0, 0)
            assert call_crop(4240, 2832, 2) == (4240, 1568, 632, 632, 0, 0)
            assert call_crop(3008, 2000, 2) == (3008, 1104, 448, 448, 0, 0)
            # Liveview 小图预览流按 4px 对齐
            assert call_crop(1024, 684, 2) == (1024, 376, 154, 154, 0, 0)
        # 3:2 / 1:1 / 17:9 必须 100% 保持原厂
        assert call_crop(6000, 4000, 1) == (6000, 4000, 0, 0, 0, 0)
        assert call_crop(6000, 4000, 3) == (4000, 4000, 0, 0, 1000, 1000)
        assert call_crop(4096, 2160, 4) == (4080, 2160, 0, 0, 8, 8)

    # 录像模式 (0x2C) 即使开关=2 也必须 100% 走原厂 16:9！
    set_state(mu, xpan_mode=2, shoot_mode=0x2C)
    assert call_crop(6000, 4000, 2) == (6000, 3372, 314, 314, 0, 0)

    # 2. 验证 0x00D52CD0 纵横比表
    def call_aspect(asp: int) -> tuple[int, int]:
        out_va = SCRATCH_VA + 0x40
        mu.mem_write(out_va, b"\x00" * 4)
        run_func(mu, 0x00D52CD0, r0=out_va, r1=asp)
        return struct.unpack("<2H", mu.mem_read(out_va, 4))

    set_state(mu, xpan_mode=0, shoot_mode=0x21)
    assert call_aspect(2) == (9, 16)
    set_state(mu, xpan_mode=2, shoot_mode=0x21)
    assert call_aspect(2) == ((24, 65) if expect_patched else (9, 16))
    assert call_aspect(1) == (2, 3)
    assert call_aspect(3) == (1, 1)
    assert call_aspect(4) == (9, 17)
    set_state(mu, xpan_mode=2, shoot_mode=0x2C)
    assert call_aspect(2) == (9, 16)

    # 3. 验证 0x00D50890 静态高度表
    set_state(mu, xpan_mode=0, shoot_mode=0x21)
    assert [run_func(mu, 0x00D50890, r0=s, r1=2) for s in (0, 1, 2)] == [3376, 2384, 1688]
    set_state(mu, xpan_mode=2, shoot_mode=0x21)
    expected_h = [2208, 1568, 1104] if expect_patched else [3376, 2384, 1688]
    assert [run_func(mu, 0x00D50890, r0=s, r1=2) for s in (0, 1, 2)] == expected_h
    assert [run_func(mu, 0x00D50890, r0=s, r1=1) for s in (0, 1, 2)] == [4000, 2832, 2000]
    set_state(mu, xpan_mode=2, shoot_mode=0x2C)
    assert [run_func(mu, 0x00D50890, r0=s, r1=2) for s in (0, 1, 2)] == [3376, 2384, 1688]

    # 4. 验证 0x00D4F3F8 51项分辨率表 (直接测试 L/M/S 16:9 条目，模拟 0x00D4F1C4 返回对应索引)
    # 扫描 0x010AF474 找出 L/M/S 16:9 及 L 3:2 精确表索引
    idx_map: dict[tuple[int, int], int] = {}
    for idx in range(51):
        w_v, h_v = struct.unpack_from("<2H", fw_bytes, 0x010AF474 + idx * 8 + 4)
        if (w_v, h_v) not in idx_map:
            idx_map[(w_v, h_v)] = idx

    def call_res_tbl(table_idx: int) -> tuple[int, int]:
        in_va = SCRATCH_VA + 0x100
        out_va = SCRATCH_VA + 0x140
        mu.mem_write(in_va, bytes([0x21]) + b"\x00" * 0x1F)
        mu.mem_write(out_va, b"\x00" * 16)
        # 拦截 0x00D4F424 (bl 0x00D4F1C4) 直接返回 table_idx，测试 0x00D4F428..0x00D4F450 真实代码
        mu.reg_write(UC_ARM_REG_SP, STACK_TOP - 24)
        mu.reg_write(UC_ARM_REG_LR, SENTINEL_LR)
        mu.reg_write(UC_ARM_REG_R0, table_idx)
        mu.reg_write(UC_ARM_REG_R4, out_va)
        mu.reg_write(UC_ARM_REG_R5, in_va)
        mu.emu_start(0x00D4F428, 0x00D4F450, count=200)
        assert mu.reg_read(UC_ARM_REG_PC) == 0x00D4F450
        return struct.unpack("<2H", mu.mem_read(out_va + 2, 4))

    set_state(mu, xpan_mode=2, shoot_mode=0x21)
    for w_v, h_169, h_xp in xpan.XPAN_STILL_SIZES:
        got_w, got_h = call_res_tbl(idx_map[(w_v, h_169)])
        assert got_w == w_v
        assert got_h == (h_xp if expect_patched else h_169), f"({w_v},{h_169}) -> ({got_w},{got_h})"
    assert call_res_tbl(idx_map[(6000, 4000)]) == (6000, 4000)
    set_state(mu, xpan_mode=2, shoot_mode=0x2C)
    assert call_res_tbl(idx_map[(6000, 3376)]) == (6000, 3376)

    # 5. 验证 0x02792070 seg2 实时遮幅绘制桩（EVF 1280×854 与 LCD 720×480）
    orig_tpl_snapshot = bytes(mu.mem_read(xpan.NATIVE_RECT_TPL_VA, 0x54))
    enqueued: list[dict] = []
    lv_rect = [0, 53, 1280, 854]  # X0, Y0, W, H

    def hook_seg2_calls(uc: Uc, address: int, size: int, user_data) -> None:
        if address == xpan.NATIVE_ENQUEUE_VA:
            ptr = uc.reg_read(UC_ARM_REG_R0)
            raw = bytes(uc.mem_read(ptr, 0x54))
            enqueued.append({
                "ptr": ptr,
                "color": struct.unpack_from("<I", raw, 0x04)[0],
                "type": struct.unpack_from("<I", raw, 0x0C)[0],
                "x": struct.unpack_from("<H", raw, 0x10)[0],
                "y": struct.unpack_from("<H", raw, 0x12)[0],
                "bx": struct.unpack_from("<H", raw, 0x14)[0],
                "by": struct.unpack_from("<H", raw, 0x16)[0],
                "w": struct.unpack_from("<H", raw, 0x18)[0],
                "h": struct.unpack_from("<H", raw, 0x1A)[0],
            })
            uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))
        elif address == xpan.NATIVE_LV_X0_VA:
            uc.reg_write(UC_ARM_REG_R0, lv_rect[0])
            uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))
        elif address == xpan.NATIVE_LV_Y0_VA:
            uc.reg_write(UC_ARM_REG_R0, lv_rect[1])
            uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))
        elif address == xpan.NATIVE_LV_W_VA:
            uc.reg_write(UC_ARM_REG_R0, lv_rect[2])
            uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))
        elif address == xpan.NATIVE_LV_H_VA:
            uc.reg_write(UC_ARM_REG_R0, lv_rect[3])
            uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

    h_cb = mu.hook_add(UC_HOOK_CODE, hook_seg2_calls)
    try:
        def invoke_overlay_hook(xpan_mode: int, shoot_mode: int, ui_state: int, rect: list[int]) -> list[dict]:
            lv_rect[:] = rect
            enqueued.clear()
            set_state(mu, xpan_mode=xpan_mode, shoot_mode=shoot_mode, ui_state=ui_state)
            dummy_orig_item = SCRATCH_VA + 0x200
            mu.mem_write(dummy_orig_item, b"\x00" * 0x54)
            # 从 0x02792070 执行一条 BL 指令直到 0x02792074，验证 r4..r10 及 SP 全部守恒
            saved_in = {
                UC_ARM_REG_R4: 0x11111111,
                UC_ARM_REG_R5: 0x00000012,  # base_y
                UC_ARM_REG_R6: 0x00000008,  # base_x
                UC_ARM_REG_R7: 0x44444444,
                UC_ARM_REG_R8: 0x55555555,
                UC_ARM_REG_R9: 0x66666666,
                UC_ARM_REG_R10: 0x77777777,
            }
            mu.reg_write(UC_ARM_REG_SP, STACK_TOP)
            mu.reg_write(UC_ARM_REG_R0, dummy_orig_item)
            for reg, val in saved_in.items():
                mu.reg_write(reg, val)
            mu.emu_start(xpan.HOOK_OVERLAY_BL_VA, xpan.HOOK_OVERLAY_BL_VA + 4, count=8000)
            assert mu.reg_read(UC_ARM_REG_PC) == xpan.HOOK_OVERLAY_BL_VA + 4
            assert mu.reg_read(UC_ARM_REG_SP) == STACK_TOP
            for reg, val in saved_in.items():
                assert mu.reg_read(reg) == val, f"被调用者保存寄存器被破坏: reg={reg}"
            return list(enqueued)

        # 5a. EVF 1280×854 (3:2) + 仅遮幅 (1)：xpan_h = ((1280*24)//65)&~1 = 472, bar_h = (854-472)//2 = 191
        items = invoke_overlay_hook(1, 0x21, 0, [0, 53, 1280, 854])
        if expect_patched:
            assert len(items) == 5, f"期望 1原厂+4遮幅=5 项，实得 {len(items)}"
            assert items[0]["ptr"] == SCRATCH_VA + 0x200
            # 上黑边
            assert (items[1]["color"], items[1]["type"], items[1]["x"], items[1]["y"], items[1]["w"], items[1]["h"]) == (
                0xFF000000, 7, 0, 53, 1280, 191
            )
            assert (items[1]["bx"], items[1]["by"]) == (0x08, 0x12)
            # 下黑边
            assert (items[2]["color"], items[2]["x"], items[2]["y"], items[2]["w"], items[2]["h"]) == (
                0xFF000000, 0, 53 + 854 - 191, 1280, 191
            )
            # 上/下 1px 细白框线
            assert (items[3]["color"], items[3]["y"], items[3]["h"]) == (0xC0FFFFFF, 53 + 191, 1)
            assert (items[4]["color"], items[4]["y"], items[4]["h"]) == (0xC0FFFFFF, 53 + 854 - 191 - 1, 1)
        else:
            assert len(items) == 1

        # 5b. LCD 720×480 (3:2) + 仅遮幅 (1)：xpan_h = ((720*24)//65)&~1 = 264, bar_h = (480-264)//2 = 108
        items_lcd = invoke_overlay_hook(1, 0x23, 0, [0, 0, 720, 480])
        if expect_patched:
            assert len(items_lcd) == 5
            assert (items_lcd[1]["y"], items_lcd[1]["h"]) == (0, 108)
            assert (items_lcd[2]["y"], items_lcd[2]["h"]) == (372, 108)
            assert (items_lcd[3]["y"], items_lcd[3]["h"]) == (108, 1)
            assert (items_lcd[4]["y"], items_lcd[4]["h"]) == (371, 1)

        # 5c. 严格隔离场景：开关=0 / 开关=2 / 菜单 ui_state=1 / 录像 0x2C -> 仅原厂 1 项，0 额外遮幅！
        for case in [(0, 0x21, 0), (2, 0x21, 0), (1, 0x21, 1), (1, 0x2C, 0)]:
            res = invoke_overlay_hook(case[0], case[1], case[2], [0, 0, 720, 480])
            assert len(res) == 1, f"隔离场景 {case} 意外入队 {len(res)} 项"

        # 原厂全局模板 0x02B21B14 必须逐字节未污染
        assert bytes(mu.mem_read(xpan.NATIVE_RECT_TPL_VA, 0x54)) == orig_tpl_snapshot
    finally:
        mu.hook_del(h_cb)

    return {"status": "PASS", "evf_bar_h": 191, "lcd_bar_h": 108}


def run_mutation_tests(patched_fw: bytearray) -> None:
    """突变拒绝自检：破坏关键常量后验证器必须准确报错。"""
    # 突变 1：破坏 0x00D50890 桩中 2208 常量（改为 2209）
    bad1 = bytearray(patched_fw)
    w_2208 = struct.pack("<I", 0x030008A0)  # movweq r0, #2208 -> 0x030008A0
    pos = bad1.find(w_2208, DEFAULT_SEG0_STUB_VA, DEFAULT_SEG0_STUB_VA + 0x200)
    assert pos != -1, "未找到 2208 指令编码，检查突变测试前提"
    bad1[pos] ^= 1
    try:
        verify_all(bad1, expect_patched=True)
        raise RuntimeError("突变 1 未被拒绝！")
    except AssertionError:
        pass

    # 突变 2：破坏 seg2 遮幅纯黑常量（0xFF000000 movt #0xFF00 -> #0xFE00）
    bad2 = bytearray(patched_fw)
    w_ff00 = struct.pack("<I", 0xE34F3F00)  # movt r3, #0xFF00
    pos2 = bad2.find(w_ff00, DEFAULT_SEG2_STUB_VA, DEFAULT_SEG2_STUB_VA + 0x200)
    assert pos2 != -1, "未找到 0xFF000000 颜色常量，检查突变测试前提"
    bad2[pos2] ^= 1
    try:
        verify_all(bad2, expect_patched=True)
        raise RuntimeError("突变 2 未被拒绝！")
    except AssertionError:
        pass


def main() -> None:
    ap = argparse.ArgumentParser(description="X-H1 XPan 65:24 宽画幅 ARMv7 全链路仿真验证")
    ap.add_argument("--fw", type=Path, help="已集成补丁的完整 ffboot.bin；不传则使用原厂固件独立装配测试")
    ap.add_argument("--stock", type=Path, default=Path(r"C:\Users\Cesc\.gemini\antigravity\scratch\xh1_stock_sd\ffboot.bin"))
    args = ap.parse_args()

    if args.fw:
        fw_bytes = args.fw.read_bytes()
        res = verify_all(fw_bytes, expect_patched=True)
        print(f"[PASS] XPan 集成镜像全链路仿真通过: {args.fw} -> {res}")
    else:
        stock = args.stock.read_bytes()
        verify_all(stock, expect_patched=False)
        patched, s0_len, s2_len = apply_standalone_xpan(stock)
        res = verify_all(patched, expect_patched=True)
        run_mutation_tests(patched)
        print(f"[PASS] XPan 独立全链路仿真 + 2 项突变拒绝全部通过! seg0={s0_len} B, seg2={s2_len} B, {res}")


if __name__ == "__main__":
    main()
