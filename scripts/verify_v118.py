"""X-H1 Ultimate v1.1.8 全链离线 ARM / Unicorn 综合验收脚本。

覆盖：
1. Stage-A / B1 / B2 / B3 + APP_READY 真实 ARM 回放（含 0xFF / 0xA5 脏 RAM 预填与段权限保护）
2. F-Log 父菜单键 0x5A（四表全空、0xF2 已迁移）与视频菜单 0x142 校验
3. set_item 返回值（成功=1，未变/失败/越界=0）与脏 PERSIST 自愈（读路径仍 fail-closed 返回 0）
4. 全 8 项效果/曲线菜单（含 LEAK 关<->弱<->强、STAMP 两档->关、FLOG 切回原厂）双向切换与父行回读
5. 统一 15 项图像尺寸菜单（I.Q. + Q 菜单）与 L/M/S × (3:2, 16:9, 1:1, 4:3, 65:24) 裁切/宽高/OSD 遮幅全矩阵
6. 录像模式 mode=0x2C 透传、seg2 未载入安全降级、0x00D52CD0 (AF 坐标系) 100% 原厂未改断言
7. 5 效果在 4:3 与 65:24 分辨率下的实际 ARM 渲染联动校验（含拆分 TONES / TONES2 表）
"""
from __future__ import annotations

import os
import struct
import sys
import unittest
from pathlib import Path

from unicorn import UC_ARCH_ARM, UC_HOOK_CODE, UC_MODE_ARM, UC_PROT_EXEC, UC_PROT_READ, UC_PROT_WRITE, Uc
from unicorn.arm_const import (
    UC_ARM_REG_C1_C0_2, UC_ARM_REG_CPSR, UC_ARM_REG_FP, UC_ARM_REG_FPEXC, UC_ARM_REG_LR,
    UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3,
    UC_ARM_REG_R4, UC_ARM_REG_R5, UC_ARM_REG_SP,
)

ROOT = Path(__file__).resolve().parents[1]
LAB = Path(os.environ.get("XH1_LAB", ROOT.parent / "xh1_imaging_lab"))
sys.path[:0] = [str(ROOT), str(ROOT / "scripts"), str(LAB / "src"),
                str(LAB / "handoff/2026-12-20-favorites-dispatch")]
import build_fastboot as fb
import build_photo_effects as fx
from verify_photo_effects import DESC, FRAME, NOW, STACK, STOP, call, machine, mount, native_map, record, render
from verify_refresh import IQ, NativeProbe, probe, rows, state
from verify_wb_menu import REGS, RETURN, STACK as WB_STACK


def menu_event(p, mode, a=0x1d, b=0x25):
    p.uc.mem_write(0x137e6a4, struct.pack("<5I", 0x2d, mode, 0x42, a, b))
    p.setter_calls = []
    p.mock_calls = []
    p.uc.reg_write(UC_ARM_REG_CPSR, 0x13)
    for index, reg in enumerate(REGS):
        p.uc.reg_write(reg, 0x11110000 + index * 0x101)
    p.uc.reg_write(UC_ARM_REG_SP, WB_STACK)
    p.uc.reg_write(UC_ARM_REG_LR, RETURN)
    p.uc.emu_start(0x159ca6c, RETURN, count=2000000)
    assert p.uc.reg_read(UC_ARM_REG_PC) == RETURN
    r = p.uc.reg_read(UC_ARM_REG_R0)
    assert r == 0x56, hex(r)


class TestV118(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stock = (ROOT.parent / "analysis/stock_sd/ffboot.bin").read_bytes()
        cls.base_mini, _ = fx.read_base(Path(os.environ["XH1_BASE"]))
        cls.pure = fb.unpack_pure_flash_215(ROOT.parent / "analysis/FWUP0015.DAT")
        fast_path = Path(os.environ["XH1_FAST"])
        cls.mini = fast_path.read_bytes()
        assert len(cls.mini) == fx.BUNDLE_END_118 and cls.mini.endswith(fx.BUNDLE_TAG_118)
        cls.boot = fx.expand(cls.stock, cls.mini)
        mu = machine(cls.boot)
        assert mu.mem_read(fx.SLOTS, 12) == fx.INITIAL_SLOTS
        assert call(mu, fx.APP_READY, stop=fx.APP_READY + 4) == 0x100
        cls.live = bytes(mu.mem_read(0, len(cls.boot)))
        cls.ready = cls.live
        mu2 = machine(cls.live)
        native_map(mu2)
        cls.mapped = bytes(mu2.mem_read(0, len(cls.live)))

    def test_01_fastboot_dirty_ram_stages_and_permissions(self):
        aspect_region = self.boot[fx.ASPECT_CODE:fx.ASPECT_LIMIT]
        aspect_last = max((i + 1 for i, b in enumerate(aspect_region) if b), default=0)
        aspect_len = (aspect_last + 3) & ~3
        self.assertGreater(aspect_len, 0)
        for fill in (0xff, 0xa5):
            with self.subTest(fill=hex(fill)):
                uc = machine(self.pure)
                uc.mem_write(0, self.mini)
                uc.mem_unmap(fx.BUNDLE_CODE_118, fx.BUNDLE_END_118 - fx.BUNDLE_CODE_118)
                lcd, lcd_end = fb.lcd_exposure_span(self.boot)
                dirty_ranges = [
                    (lcd, lcd_end - lcd),
                    (fx.BUSY, 8),
                    (fx.GET_BODY, 416),
                    (fx.SLOTS, 12),
                    (fx.CONV3, 0x90),
                    (fx.CONV5, 0x60),
                    (fx.CONV15, 0x100),
                    (fx.SIZE_VALS, fx.CAP15 + 192 - fx.SIZE_VALS),
                    (fx.BEAUTY_NODE_VA, 504),
                    (fx.VAL, 1488),
                    (fx.ASPECT_ICON_TABLE_VA, 72),
                    (fx.STATUS, 8),
                    (fx.LIGHT, 1024),
                    (fx.TONES_118, 4096),
                    (fx.TONES2_118, 2048),
                    (fx.ASPECT_CODE, aspect_len),
                ]
                aspect_icon_spans = []
                for k in range(6):
                    icon_va = fb.rd32(self.boot, fx.ASPECT_ICON_TABLE_VA + k * 12 + 8)
                    self.assertTrue((0x61ad88 <= icon_va < 0x61b148) or (0x780c00 <= icon_va < 0x78f4b0), hex(icon_va))
                    from patch_xh1_film_suite import encode_gvff, parse_gvff
                    raw_span = self.boot[icon_va : icon_va + 2048]
                    hdr_sz, n_paths, n_paints = struct.unpack_from("<3I", raw_span, 0x10)
                    pos = hdr_sz + n_paints * 36
                    for _ in range(n_paths):
                        n_cmds, coord_b = struct.unpack_from("<2I", raw_span, pos + 44)
                        pos += 52 + ((n_cmds + 4) & ~3) + coord_b
                    parse_gvff(raw_span[:pos])
                    aspect_icon_spans.append((icon_va, pos))
                dirty_ranges.extend(aspect_icon_spans)
                for addr, length in dirty_ranges:
                    uc.mem_write(addr, bytes([fill]) * length)
                calls = []
                def cache_stub(mu, pc, sz, _):
                    calls.append(pc)
                    mu.reg_write(UC_ARM_REG_PC, mu.reg_read(UC_ARM_REG_LR))
                for addr in (fb.LOADER_CACHE_FN, fb.SEG0_CACHE_FN):
                    uc.hook_add(UC_HOOK_CODE, cache_stub, begin=addr, end=addr)
                # Stage A
                call(uc, fb.LOADER_STAGE_A_AT, 0, stop=fb.LOADER_STAGE_A_AT + 4, count=500000)
                self.assertEqual(uc.mem_read(fx.CONV3, 0x90), self.boot[fx.CONV3:fx.CONV3 + 0x90])
                self.assertEqual(uc.mem_read(fx.CONV5, 0x60), self.boot[fx.CONV5:fx.CONV5 + 0x60])
                self.assertEqual(uc.mem_read(fx.CONV15, 0x100), self.boot[fx.CONV15:fx.CONV15 + 0x100])
                self.assertEqual(uc.mem_read(fx.SLOTS, 12), fx.INITIAL_SLOTS)
                self.assertEqual(bytes(uc.mem_read(lcd, lcd_end - lcd)), self.boot[lcd:lcd_end])
                # 段权限保护 + Stage B1 / B2 / B3
                uc.mem_protect(0xb51000, 0xe79000 - 0xb51000, UC_PROT_READ | UC_PROT_EXEC)
                uc.mem_protect(0xe79000, 0x10c7000 - 0xe79000, UC_PROT_READ)
                uc.mem_protect(0x156d000, 0x796000, UC_PROT_READ | UC_PROT_WRITE)
                for hook in (fb.SEG0_HOOK_B1_VA, fb.SEG0_HOOK_B2_VA, fb.SEG0_HOOK_B3_VA):
                    if hook == fb.SEG0_HOOK_B2_VA:
                        uc.mem_protect(0x156d000, 0x1b22000 - 0x156d000, UC_PROT_READ | UC_PROT_EXEC)
                        uc.mem_protect(0x1b22000, 0x1cd1000 - 0x1b22000, UC_PROT_READ)
                    call(uc, hook, 0, stop=hook + 4, count=5000000)
                self.assertEqual(calls, [fb.LOADER_CACHE_FN] + [fb.SEG0_CACHE_FN] * 3)
                # APP_READY 前后 SLOTS 与 BUSY 校验
                self.assertEqual(uc.mem_read(fx.SLOTS, 12), fx.INITIAL_SLOTS)
                self.assertEqual(call(uc, fx.APP_READY, stop=fx.APP_READY + 4), 0x100)
                self.assertEqual(uc.mem_read(fx.BUSY, 8), bytes(8))
                self.assertEqual(uc.mem_read(fx.SLOTS, 12), self.live[fx.SLOTS:fx.SLOTS + 12])
                self.assertEqual(uc.mem_read(fx.SIZE_VALS, fx.CAP15 + 192 - fx.SIZE_VALS),
                                 self.boot[fx.SIZE_VALS:fx.CAP15 + 192])
                self.assertEqual(uc.mem_read(fx.LIGHT, 1024), self.boot[fx.LIGHT:fx.LIGHT + 1024])
                self.assertEqual(uc.mem_read(fx.TONES_118, 4096), self.boot[fx.TONES_118:fx.TONES_118 + 4096])
                self.assertEqual(uc.mem_read(fx.TONES2_118, 2048), self.boot[fx.TONES2_118:fx.TONES2_118 + 2048])
                self.assertEqual(uc.mem_read(fx.ASPECT_CODE, aspect_len),
                                 self.boot[fx.ASPECT_CODE:fx.ASPECT_CODE + aspect_len])
                self.assertEqual(uc.mem_read(fx.BEAUTY_NODE_VA, 504),
                                 self.boot[fx.BEAUTY_NODE_VA:fx.BEAUTY_NODE_VA + 504])
                self.assertEqual(uc.mem_read(fx.VAL, 1488),
                                 self.boot[fx.VAL:fx.VAL + 1488])
                self.assertEqual(uc.mem_read(fx.ASPECT_ICON_TABLE_VA, 72),
                                 self.boot[fx.ASPECT_ICON_TABLE_VA:fx.ASPECT_ICON_TABLE_VA + 72])
                for icon_va, icon_len in aspect_icon_spans:
                    self.assertEqual(uc.mem_read(icon_va, icon_len),
                                     self.boot[icon_va:icon_va + icon_len])
                self.assertEqual(uc.mem_read(fx.STATUS, 8), fx.words(fx.READY, fx.CORE_READY))
        # Stage A 不得保留旧冗余 (0x10ecf48, 0x3a)
        ptrs = sorted(struct.unpack_from("<4I", self.mini, fb.TBL_PTRS_VA))
        self.assertNotIn(struct.pack("<2I", 0x10ecf48, 0x3a), self.mini[ptrs[0]:ptrs[1]])

    def test_02_menu_conflict_audit_and_af_safety(self):
        # AF 坐标系 0x00D52CD0 必须与原厂 100% 逐字节一致
        self.assertEqual(self.boot[0xd52cd0:0xd52d28], self.stock[0xd52cd0:0xd52d28])
        # IQ 菜单 F-Log 已迁移到 0x5A，不再使用非空闲的 0xF2
        iq_rows = rows(self.live, IQ)
        self.assertEqual(iq_rows[7][0], fx.FLOG_KEY)
        self.assertNotIn(0xf2, [k for k, _ in iq_rows])
        # 全部新增父菜单键 (0x5A, 0x5C..0x63) 与视频菜单 0x142 四表全空
        parent_conv = fb.rd32(self.stock, fx.ultimate.SEG0_CONV_INDEX_VA + 8 * 4)
        for sub in (fx.FLOG_KEY, 0x5c, 0x5d, 0x5e, 0x5f, 0x60, 0x61, 0x62, fx.BEAUTY_KEY, 0x142):
            self.assertEqual(fb.rd32(self.stock, 0x173b8fc + sub * 4), 0x173c8b4, hex(sub))
            self.assertEqual(fb.rd32(self.stock, 0x173ddac + sub * 4), 0x1748448, hex(sub))
            self.assertEqual(fb.rd32(self.stock, 0xc3ec94 + sub * 4), 0xc3f2a4, hex(sub))
            self.assertEqual(struct.unpack_from("<4I", self.stock, parent_conv + sub * 16), (0x7ffffffe,) * 4, hex(sub))
        # 验证 MSG_EXT 全部 117 条 (81 原厂 + 27 效果 + 6 画幅 + 3 美颜)
        uc = machine(self.live)
        for i in range(81 + len(fx.BUNDLED_LABELS) + len(fx.ASPECT_LABELS) + len(fx.BEAUTY_LABELS)):
            va = call(uc, 0x029ffe98, 0xf75 + i, 0)
            self.assertTrue(0x781400 <= va < fx.TONES_118, hex(va))

    def test_03_set_item_return_code_and_dirty_persist_recovery(self):
        p = NativeProbe(self.live)
        # 脏 PERSIST：读路径 fail-closed 返回 0，不触发效果；写路径自愈并成功返回 1
        for bad in (b"\x78\x56\x34\x12", b"\xaa\xaa\xaa\xaa", b"\x00\x00\x00\x00", b"\xff\xff\xff\xff"):
            p.uc.mem_write(fx.PERSIST, bad)
            for item in (fx.MIST, fx.STAMP, fx.HALO, fx.GRAIN, fx.LEAK, fx.STYLE, fx.RATE):
                self.assertEqual(p.get(item), 0)
            self.assertEqual(p.set(fx.LEAK, 2), 1)
            self.assertEqual(p.get(fx.LEAK), 2)
            # 重复写入相同值应返回 0 且不写日志
            n = len(p.writes)
            self.assertEqual(p.set(fx.LEAK, 2), 0)
            self.assertEqual(len(p.writes), n)
            # 越界值 / 非主 bank 应返回 0
            self.assertEqual(p.set(fx.LEAK, 3), 0)
            self.assertEqual(p.set(fx.LEAK, 1, bank=1), 0)
            # 切换回关 (0) 返回 1 且回读为 0
            self.assertEqual(p.set(fx.LEAK, 0), 1)
            self.assertEqual(p.get(fx.LEAK), 0)
        # 独立 BEAUTY_PERSIST (0x01388184) 脏字 fail-closed 与写自愈
        for bad in (b"\x78\x56\x34\x12", b"\xaa\xaa\xaa\xaa", b"\x00\x00\x00\x00", b"\xff\xff\xff\xff",
                    struct.pack("<HH", 3, 3 ^ fx.BEAUTY_TAG)):
            p.uc.mem_write(fx.BEAUTY_PERSIST, bad)
            self.assertEqual(p.get(fx.BEAUTY), 0)
            self.assertEqual(p.set(fx.BEAUTY, 2), 1)
            self.assertEqual(p.get(fx.BEAUTY), 2)
            self.assertEqual(p.set(fx.BEAUTY, 2), 0)
            self.assertEqual(p.set(fx.BEAUTY, 3), 0)
            self.assertEqual(p.set(fx.BEAUTY, 1, bank=1), 0)
            self.assertEqual(p.set(fx.BEAUTY, 1), 1)
            self.assertEqual(p.get(fx.BEAUTY), 1)
            self.assertEqual(p.set(fx.BEAUTY, 0), 1)
            self.assertEqual(p.get(fx.BEAUTY), 0)

    def test_04_all_effect_and_flog_menu_transitions(self):
        items = [
            (7, 0x2cd, 3),
            (8, fx.MIST, 4),
            (9, fx.HALO, 4),
            (10, fx.STAMP, 3),
            (11, fx.GRAIN, 5),
            (12, fx.LEAK, 3),
            (13, fx.STYLE, 5),
            (14, fx.RATE, 3),
            (15, fx.BEAUTY, 3),
        ]
        for index, item, count in items:
            with self.subTest(item=hex(item)):
                p = probe(self.live, index)
                p.uc.mem_write(0x1381610, fx.words(0xffff8004))
                if item == 0x2cd:
                    p.uc.mem_write(0x13872cc + 0xe94, b"FLG1" + fx.words(2))
                elif item == fx.BEAUTY:
                    p.uc.mem_write(fx.BEAUTY_PERSIST, struct.pack("<HH", 2, 2 ^ fx.BEAUTY_TAG))
                else:
                    p.uc.mem_write(fx.PERSIST, record(1, 2, 1, 2, 2, 3, 2))
                # 全有向切换：STAMP 显式覆盖两档->关，LEAK/FLOG/BEAUTY 覆盖关<->标准/强
                if item == fx.STAMP:
                    order = [0, 1, 0, 2, 0]
                elif item == fx.LEAK:
                    order = [2, 0, 1, 2, 1, 0]
                elif item in (0x2cd, fx.BEAUTY):
                    order = [2, 0, 1, 2, 0]
                else:
                    order = [0, 1, count - 1, 0]
                for target in order:
                    menu_event(p, 0x16)
                    cur = state(p)[2]
                    while cur != target:
                        step = 4 if (target - cur) % count <= count // 2 else 5
                        menu_event(p, step, 1, 0)
                        cur = state(p)[2]
                    self.assertEqual(p.get(item), target)
                    menu_event(p, 0x17)
                    self.assertEqual((state(p)[0], state(p)[2]), (IQ, index))
                    out = p.uc.reg_read(UC_ARM_REG_SP) - 0xc000
                    self.assertEqual(p.call(0x157a1f4, 0x42, index, out), 1)
                    self.assertEqual(p.uc.mem_read(out + 8, 4), fx.words(target))
                    self.assertEqual(p.call(0x173a758, 0x16, 0x16, 0x42, item), target)

    def test_05_unified_15_aspect_menu_and_geometry(self):
        # I.Q. 与 Q 菜单同时指向新 15 项 vals/disp；原厂 9 项与 stock 一致，新增 6 项均配 150×42 原生 GVFF 图标与文字
        from patch_xh1_film_suite import parse_gvff
        for node in (fx.IQ_SIZE_NODE, fx.Q_SIZE_NODE):
            self.assertEqual(fb.rd32(self.live, node + 20), fx.SIZE_VALS)
            self.assertEqual(fb.rd32(self.live, node + 24), fx.SIZE_DISP)
        lbl_uc = machine(self.live)
        for sz in range(3):
            for slot in range(5):
                idx = sz * 5 + slot
                entry = self.live[fx.SIZE_DISP + idx * 48 : fx.SIZE_DISP + (idx + 1) * 48]
                if slot < 3:
                    orig = sz * 3 + slot
                    self.assertEqual(entry, self.stock[fx.OLD_SIZE_DISP + orig * 48 : fx.OLD_SIZE_DISP + (orig + 1) * 48])
                else:
                    k = sz * 2 + (slot - 3)
                    ico_id = fb.rd32(entry, 4)
                    mid = fb.rd32(entry, 8)
                    self.assertEqual(ico_id, fx.ASPECT_ICON_FIRST + k)
                    self.assertEqual(call(lbl_uc, 0x02a00010, ico_id, 0), 150)
                    # 验证 ICO_EXT 描述符与 GVFF 完整性
                    ext_off = fx.ASPECT_ICON_TABLE_VA + k * 12
                    w, h, mode, icon_va = struct.unpack_from("<HHII", self.live, ext_off)
                    self.assertEqual((w, h, mode), (150, 42, 1))
                    self.assertEqual(self.live[icon_va:icon_va+4], b"GVFF")
                    hdr_sz, n_paths, n_paints = struct.unpack_from("<3I", self.live, icon_va + 0x10)
                    pos = icon_va + hdr_sz + n_paints * 36
                    for _ in range(n_paths):
                        n_cmds, coord_b = struct.unpack_from("<2I", self.live, pos + 44)
                        pos += 52 + ((n_cmds + 4) & ~3) + coord_b
                    g = parse_gvff(self.live[icon_va:pos])
                    self.assertEqual(len(g["paths"]), 2)
                    va = call(lbl_uc, 0x029ffe98, mid, 0)
                    self.assertTrue(0x781400 <= va < 0x783200, (idx, hex(mid), hex(va)))
                    self.assertNotEqual(self.live[va], 0, (idx, hex(mid)))
        p = NativeProbe(self.live)
        p.uc.reg_write(UC_ARM_REG_C1_C0_2, p.uc.reg_read(UC_ARM_REG_C1_C0_2) | 0x00f00000)
        p.uc.reg_write(UC_ARM_REG_FPEXC, 0x40000000)
        def stub_notify(mu, addr, sz, _):
            mu.reg_write(UC_ARM_REG_R0, 0)
            mu.reg_write(UC_ARM_REG_PC, mu.reg_read(UC_ARM_REG_LR))
        for fn in (0xc48d88, 0xc48eb4, 0xc47794, 0xc370e4):
            p.uc.hook_add(UC_HOOK_CODE, stub_notify, begin=fn, end=fn)
        # 校验权限表 0..14 与 status_240 全 15 项可见性（核心真机回归：L/M/S 全部返回 0，无隐藏/无越界）
        for v in range(15):
            for mode in (0x21, 0x22, 0x23, 0x24):
                self.assertEqual(p.call(0xc13a84, mode, 0x240, v), 1, (mode, v))
        self.assertEqual(p.call(0xc13a84, 0x2c, 0x240, 0), 1)
        p.uc.mem_write(0x1300ba8, bytes([0x21]))
        for v in range(15):
            self.assertEqual(p.call(0x173b870, 0x240, v), 0, f"photo item {v} not visible")
        self.assertEqual(p.call(0x173b870, 0x240, 0x10), 0, "IQ 0x51 sentinel 0x10 not visible")
        # 录像模式 (0x2C) 下新增 6 项 (4:3 与 65:24) 自动隐藏 (返回 3)
        p.uc.mem_write(0x1300ba8, bytes([0x2c]))
        for v in (3, 4, 8, 9, 13, 14):
            self.assertEqual(p.call(0x173b870, 0x240, v), 3, f"movie item {v} not hidden")
        p.uc.mem_write(0x1300ba8, bytes([0x21]))

        # 逐项测试 L/M/S × (3:2, 16:9, 1:1, 4:3, 65:24)
        expected_dims = [
            (6000, 4000, 0), (6000, 3376, 0), (4000, 4000, 0), (5328, 4000, 3), (6000, 2208, 2),
            (4240, 2832, 0), (4240, 2384, 0), (2832, 2832, 0), (3776, 2832, 3), (4240, 1568, 2),
            (3008, 2000, 0), (3008, 1688, 0), (2000, 2000, 0), (2672, 2000, 3), (3008, 1104, 2),
        ]
        uc = p.uc
        uc.mem_write(0x1300ba8, bytes([0x21]))
        rect = WB_STACK - 0x4000
        stock_probe = NativeProbe(self.stock)
        stock_probe.uc.mem_write(0x1300ba8, bytes([0x21]))
        for val, (ew, eh, expan) in enumerate(expected_dims):
            sz, slot = divmod(val, 5)
            # 通过 D1 (0x172c4dc) 写入 0x240 = val
            p.call(0x172c4dc, 0x240, val)
            self.assertEqual(uc.mem_read(0x12f3f73, 1)[0], expan, val)
            self.assertEqual(uc.mem_read(0x1300ba8 + 0x61, 1)[0], sz, val)
            expected_aspect = slot + 1 if slot < 3 else 1
            self.assertEqual(uc.mem_read(0x1300ba8 + 0x66, 1)[0], expected_aspect, val)
            # 通过 D2 回读
            self.assertEqual(p.call(0x173a758, 0x16, 0x16, 0x42, 0x240), val, val)
            # 校验宽高表与动态裁剪
            self.assertEqual(p.call(0xd50778, sz, expected_aspect), ew, val)
            self.assertEqual(p.call(0xd50890, sz, expected_aspect), eh, val)
            src_w, src_h = ((6000, 4000), (4240, 2832), (3008, 2000))[sz]
            p.call(0xd504d8, src_w, src_h, expected_aspect, rect)
            out_w, out_h, top, bot, left, right = struct.unpack("<6I", uc.mem_read(rect, 24))
            if slot < 3:
                # 原厂 9 项必须与 stock 逐字段一致（原厂本身 16:9 等表值与裁剪值存在 4~8px 舍入差）
                stock_probe.call(0xd504d8, src_w, src_h, expected_aspect, rect)
                stock_rect = struct.unpack("<6I", stock_probe.uc.mem_read(rect, 24))
                self.assertEqual((out_w, out_h, top, bot, left, right), stock_rect, val)
            else:
                self.assertEqual((out_w, out_h), (ew, eh), (val, out_w, out_h))
                self.assertEqual(top, bot, val)
                self.assertEqual(left, right, val)
                self.assertEqual(top % 2, 0, val)
            self.assertEqual((top + bot + out_h, left + right + out_w), (src_h, src_w))
            self.assertEqual(left % 2, 0)  # 保证 YCbCr 4:2:2 偶像素对齐

        # 录像模式 mode=0x2C 100% 透传原厂 (16:9 / 17:9)
        uc.mem_write(0x12f3f73, bytes([2]))  # 即便残留 65:24
        uc.mem_write(0x1300ba8, bytes([0x2c]))
        self.assertEqual(p.call(0xd50778, 0, 1), 6000)
        self.assertEqual(p.call(0xd50890, 0, 1), 4000)
        self.assertEqual(p.call(0xd50890, 0, 2), 3376)
        self.assertEqual(p.call(0xd50778, 6, 4), 4096)
        self.assertEqual(p.call(0xd50890, 6, 4), 2160)

        # 屏幕设置 XPan「仅遮幅 (保3:2)」(+0xF23==1) 在选原厂 3:2/16:9/1:1 时必须保留
        uc.mem_write(0x1300ba8, bytes([0x21]))
        uc.mem_write(0x12f3f73, bytes([1]))
        p.call(0x172c4dc, 0x240, 0)
        self.assertEqual(uc.mem_read(0x12f3f73, 1)[0], 1)
        p.call(0x172c4dc, 0x240, 3)  # 切 4:3 直出 -> 3
        self.assertEqual(uc.mem_read(0x12f3f73, 1)[0], 3)
        p.call(0x172c4dc, 0x240, 0)  # 再切回 3:2 -> 0
        self.assertEqual(uc.mem_read(0x12f3f73, 1)[0], 0)

        # seg2 未加载时 (魔数破坏) seg0 必须安全透传原厂 3:2
        uc.mem_write(0x1300ba8, bytes([0x21]))
        uc.mem_write(0x12f3f73, bytes([3]))
        orig_magic = bytes(uc.mem_read(fx.ASPECT_CODE, 4))
        uc.mem_write(fx.ASPECT_CODE, b"\x00\x00\x00\x00")
        self.assertEqual(p.call(0xd50778, 0, 1), 6000)
        self.assertEqual(p.call(0xd50890, 0, 1), 4000)
        p.call(0xd504d8, 6000, 4000, 1, rect)
        self.assertEqual(struct.unpack("<2I", uc.mem_read(rect, 8)), (6000, 4000))
        uc.mem_write(fx.ASPECT_CODE, orig_magic)

    def test_06_osd_letterbox_and_pillarbox(self):
        for xpan, expect_mode in ((0, "none"), (1, "6524"), (2, "6524"), (3, "43")):
            with self.subTest(xpan=xpan):
                uc = machine(self.live)
                uc.mem_write(0x12f3f73, bytes([xpan]))
                uc.mem_write(0x02598054 + 0x62, bytes([0]))
                ctx = 0x3fe2000
                uc.mem_write(ctx, bytes([0x21]))
                uc.mem_write(0x12f170c, fx.words(ctx))
                draws = []
                def stub_osd(mu, pc, sz, _):
                    if pc == 0x2698330: mu.reg_write(UC_ARM_REG_R0, 0)
                    elif pc == 0x26983a4: mu.reg_write(UC_ARM_REG_R0, 0)
                    elif pc == 0x26984a0: mu.reg_write(UC_ARM_REG_R0, 640)
                    elif pc == 0x2698534: mu.reg_write(UC_ARM_REG_R0, 426)
                    elif pc == 0x265affc:
                        sp = mu.reg_read(UC_ARM_REG_SP)
                        buf = mu.mem_read(mu.reg_read(UC_ARM_REG_R0), 0x20)
                        if mu.reg_read(UC_ARM_REG_R0) == sp:
                            col = struct.unpack_from("<I", buf, 4)[0]
                            x, y, _, _, w, h = struct.unpack_from("<6H", buf, 0x10)
                            draws.append((col, x, y, w, h))
                    mu.reg_write(UC_ARM_REG_PC, mu.reg_read(UC_ARM_REG_LR))
                for fn in (0x2698330, 0x26983a4, 0x26984a0, 0x2698534, 0x265affc):
                    uc.hook_add(UC_HOOK_CODE, stub_osd, begin=fn, end=fn)
                call(uc, 0x1b21ba0, count=50000)
                if expect_mode == "none":
                    self.assertEqual(draws, [])
                elif expect_mode == "6524":
                    # 上下黑边: x=0, w=640, h>0
                    self.assertEqual(len(draws), 4)
                    self.assertEqual(draws[0][1], 0)
                    self.assertEqual(draws[0][3], 640)
                    self.assertGreater(draws[0][4], 80)
                else:
                    # 4:3 左右黑边: y=0, h=426, w = (640 - 568)/2 = 36
                    self.assertEqual(len(draws), 4)
                    self.assertEqual(draws[0], (0xff000000, 0, 0, 36, 426))
                    self.assertEqual(draws[1], (0xff000000, 604, 0, 36, 426))
                    self.assertEqual(draws[2], (0xc0ffffff, 36, 0, 1, 426))
                    self.assertEqual(draws[3], (0xc0ffffff, 603, 0, 1, 426))

    def test_07_five_effects_on_43_and_6524_frames(self):
        import numpy as np
        for w, h in ((2672, 2000), (3008, 1104)):
            with self.subTest(size=(w, h)):
                buf = np.full((h, w // 2, 4), (48, 52, 128, 128), np.uint8)
                buf[h // 2 - 20 : h // 2 + 20, w // 4 - 20 : w // 4 + 20] = (255, 255, 128, 128)
                src = buf.tobytes()
                # 逐档测试 halo=3 (TONES2_118) 与全部五效果组合
                auto_out, _ = render(self.mapped, src, w, h, halo=3)
                self.assertNotEqual(auto_out, src)
                combo_out, calls = render(self.mapped, src, w, h,
                                          level=2, halo=3, stamp=2, grain=2, leak=2, style=2, rate=0, sequence=3)
                self.assertNotEqual(combo_out, src)
                self.assertTrue(calls)

    def test_08_portrait_beauty_render_and_edge_preservation(self):
        import numpy as np

        def run_beauty(img: bytes, w: int, h: int, beauty_lvl: int, legacy_flags: int = 0) -> bytes:
            uc = machine(self.mapped)
            uc.mem_map(FRAME, ((len(img) + 0xfff) & ~0xfff), UC_PROT_READ | UC_PROT_WRITE)
            uc.mem_write(FRAME, img)
            uc.mem_write(DESC, fx.words(w, 0, 0, w, h, FRAME))
            uc.mem_write(fx.BUSY, bytes(8))
            uc.mem_write(0x1381610, fx.words(0xffff8004))
            # 写入独立 BEAUTY_PERSIST 与可选 legacy PERSIST
            uc.mem_write(fx.BEAUTY_PERSIST, struct.pack("<HH", beauty_lvl, beauty_lvl ^ fx.BEAUTY_TAG))
            if legacy_flags:
                tag = 0x5847 if (legacy_flags & 0xfccc) else 0x5846
                uc.mem_write(fx.PERSIST, struct.pack("<HH", legacy_flags, legacy_flags ^ tag))
            else:
                uc.mem_write(fx.PERSIST, bytes(4))
            # 模拟 cache maintenance & clock stub，执行 jpeg_gate_v118 入口并在 0x179a134 处停止
            def noop(mu, pc, sz, _):
                mu.reg_write(UC_ARM_REG_PC, mu.reg_read(UC_ARM_REG_LR))
            for fn in (0x00d3a8b4, 0x00d3a858, 0x00caa1b4):
                uc.hook_add(UC_HOOK_CODE, noop, begin=fn, end=fn)
            uc.reg_write(UC_ARM_REG_R0, DESC)
            uc.reg_write(UC_ARM_REG_SP, STACK)
            uc.reg_write(UC_ARM_REG_LR, STOP)
            uc.emu_start(fx.JPEG, fx.JPEG + 4, count=120000000)
            self.assertEqual(uc.reg_read(UC_ARM_REG_PC), fx.JPEG + 4)
            self.assertEqual(uc.mem_read(fx.BUSY, 4), bytes(4))
            return bytes(uc.mem_read(FRAME, len(img)))

        w, h = 2000, 1000
        # 1. 非肤色场景（蓝天 + 灰底 + 白字）必须 100% 比特无损
        bg = np.full((h, w // 2, 4), (110, 112, 168, 98), np.uint8)
        bg[300:700, 200:800] = (128, 128, 128, 128)
        bg[450:490, 400:600] = (250, 250, 128, 128)
        bg_raw = bg.tobytes()
        for lvl in (1, 2):
            self.assertEqual(run_beauty(bg_raw, w, h, lvl), bg_raw, f"non-skin changed at lvl={lvl}")

        # 2. 肤色场景（约 14% 肤色区，贴近真实人像占比）：背景字节无损 + 低对比度噪点斑点平滑 + 高对比度暗边保持 + 档位 2 柔光高光提亮
        skin = np.full((h, w // 2, 4), (128, 128, 128, 128), np.uint8)
        skin[360:640, 260:760] = (140, 140, 108, 150)
        # 添加 ±8 低对比度噪点斑点（模拟毛孔/肤色不均）
        rng = np.random.default_rng(42)
        noise = rng.integers(-8, 9, size=(200, 200), dtype=np.int16)
        skin[400:600, 300:500, 0] = np.clip(140 + noise, 0, 255).astype(np.uint8)
        skin[400:600, 300:500, 1] = np.clip(140 - noise, 0, 255).astype(np.uint8)
        # 添加高对比度暗色睫毛线（Y=40）
        skin[400:600, 560:570, :2] = 40
        # 添加高光肤色区（Y=196）用于测试档位 2 柔光漫射
        skin[400:600, 620:720, :2] = 196
        skin_raw = skin.tobytes()

        out1 = np.frombuffer(run_beauty(skin_raw, w, h, 1), np.uint8).reshape(h, w // 2, 4)
        out2 = np.frombuffer(run_beauty(skin_raw, w, h, 2), np.uint8).reshape(h, w // 2, 4)
        # 非肤色背景必须逐字节无损
        np.testing.assert_array_equal(out1[0:300], skin[0:300])
        np.testing.assert_array_equal(out2[0:300], skin[0:300])
        src_std = float(np.std(skin[420:580, 320:480, 0].astype(np.float32)))
        std1 = float(np.std(out1[420:580, 320:480, 0].astype(np.float32)))
        std2 = float(np.std(out2[420:580, 320:480, 0].astype(np.float32)))
        self.assertLess(std1, src_std * 0.75, (src_std, std1))
        self.assertLess(std2, std1, (std1, std2))
        # 高对比度暗边（睫毛线）必须保留明显跳变（不糊成灰）
        edge_drop_1 = float(np.mean(out1[450:550, 540:555, 0]) - np.mean(out1[450:550, 562:568, 0]))
        edge_drop_2 = float(np.mean(out2[450:550, 540:555, 0]) - np.mean(out2[450:550, 562:568, 0]))
        self.assertGreater(edge_drop_1, 80.0, edge_drop_1)
        self.assertGreater(edge_drop_2, 80.0, edge_drop_2)
        # 档位 2 高光肤色区亮度高于档位 1（柔光漫射）
        hi1 = float(np.mean(out1[450:550, 640:700, 0]))
        hi2 = float(np.mean(out2[450:550, 640:700, 0]))
        self.assertGreater(hi2, hi1, (hi1, hi2))
        # 去黄微抬 Cb (108 -> 109 / 110)
        self.assertGreaterEqual(int(np.median(out1[450:550, 350:450, 2])), 109)
        self.assertGreaterEqual(int(np.median(out2[450:550, 350:450, 2])), int(np.median(out1[450:550, 350:450, 2])))

        # 3. 与黑柔+颗粒叠加联动（通过 jpeg_gate_v118 合并 flags）
        combo_out = run_beauty(skin_raw, w, h, 2, legacy_flags=(1 | (1 << 13)))
        self.assertNotEqual(combo_out, out2.tobytes())

        # 4. seg2 魔数破坏时美颜读写安全降级返回 0
        p = NativeProbe(self.live)
        orig_magic = bytes(p.uc.mem_read(fx.ASPECT_CODE, 4))
        p.uc.mem_write(fx.BEAUTY_PERSIST, struct.pack("<HH", 2, 2 ^ fx.BEAUTY_TAG))
        p.uc.mem_write(fx.ASPECT_CODE, b"\x00\x00\x00\x00")
        self.assertEqual(p.get(fx.BEAUTY), 0)
        self.assertEqual(p.set(fx.BEAUTY, 1), 0)
        p.uc.mem_write(fx.ASPECT_CODE, orig_magic)

    def test_09_full_sd_image_parity_and_no_fastboot_hooks(self):
        import numpy as np

        full_env = os.environ.get("XH1_FULL")
        expected = fx.strip_fastboot_hooks(self.boot, self.stock)
        full = Path(full_env).read_bytes() if full_env else expected
        self.assertEqual(len(full), 51232768)
        self.assertEqual(full, expected)

        # 仅允许与展开版 self.boot 在 4 处快启剥离区存在差异（3 条 Stage-B 钩子 12 B + 解压器 272 B 内非零字节清零）
        self.assertEqual(full[fb.SEG0_HOOK_B1_VA:fb.SEG0_HOOK_B1_VA+4], self.stock[fb.SEG0_HOOK_B1_VA:fb.SEG0_HOOK_B1_VA+4])
        self.assertEqual(full[fb.SEG0_HOOK_B2_VA:fb.SEG0_HOOK_B2_VA+4], self.stock[fb.SEG0_HOOK_B2_VA:fb.SEG0_HOOK_B2_VA+4])
        self.assertEqual(full[fb.SEG0_HOOK_B3_VA:fb.SEG0_HOOK_B3_VA+4], self.stock[fb.SEG0_HOOK_B3_VA:fb.SEG0_HOOK_B3_VA+4])
        self.assertEqual(full[fb.STAGE_B_LZ_VA:fx.SLOT_LITERAL], bytes(272))
        masked_full = bytearray(full)
        masked_boot = bytearray(self.boot)
        for lo, hi in (
            (fb.SEG0_HOOK_B1_VA, fb.SEG0_HOOK_B1_VA + 4),
            (fb.SEG0_HOOK_B2_VA, fb.SEG0_HOOK_B2_VA + 4),
            (fb.SEG0_HOOK_B3_VA, fb.SEG0_HOOK_B3_VA + 4),
            (fb.STAGE_B_LZ_VA, fx.SLOT_LITERAL),
        ):
            masked_full[lo:hi] = masked_boot[lo:hi] = bytes(hi - lo)
        self.assertEqual(masked_full, masked_boot)

        # seg0 / seg1 / seg2 中所有改动过的 ARM 分支零指向快启保留区或已剥离解压器
        for lo, hi in ((0x00b50000, 0x010f0000), (0x0156d000, 0x01d03000), (0x02658000, 0x030dc000)):
            for va in range(lo, hi, 4):
                if full[va:va+4] != self.stock[va:va+4]:
                    w = fb.rd32(full, va)
                    if (w & 0x0e000000) == 0x0a000000:
                        imm = w & 0xffffff
                        if imm & 0x800000:
                            imm -= 0x1000000
                        tgt = va + 8 + imm * 4
                        self.assertFalse(0x00024000 <= tgt < 0x00034000, (hex(va), hex(tgt)))
                        self.assertFalse(fb.STAGE_B_LZ_VA <= tgt < fx.SLOT_LITERAL, (hex(va), hex(tgt)))

        # 关键原厂引导区、EXCLUDED_RANGES 与 AF 坐标系 100% 保持原厂
        self.assertEqual(full[:fx.BUNDLE_CODE_118], self.stock[:fx.BUNDLE_CODE_118])
        for s, e in fb.EXCLUDED_RANGES:
            self.assertEqual(full[s:e], self.stock[s:e], (hex(s), hex(e)))
        self.assertEqual(full[0xd52cd0:0xd52d28], self.stock[0xd52cd0:0xd52d28])

        # 全新 Unicorn 直接加载完整版 full，执行 native_map + APP_READY 并验证核心路径
        mu = machine(full)
        native_map(mu)
        self.assertEqual(mu.mem_read(fx.BUNDLE_END_118 - len(fx.BUNDLE_TAG_118), len(fx.BUNDLE_TAG_118)), fx.BUNDLE_TAG_118)
        self.assertEqual(mu.mem_read(fx.SLOTS, 12), fx.INITIAL_SLOTS)
        self.assertEqual(call(mu, fx.APP_READY, stop=fx.APP_READY + 4), 0x100)
        self.assertEqual(mu.mem_read(fx.BUSY, 8), bytes(8))
        self.assertEqual(mu.mem_read(fx.SLOTS, 4), fx.words(fx.GET_BODY + 1))
        self.assertNotEqual(mu.mem_read(fx.SLOTS + 4, 4), fx.INITIAL_SLOTS[4:8])
        live_full = bytes(mu.mem_read(0, len(full)))

        # 验证美颜读写 (0x494) 与统一 15 项画幅 D1/D2 (0x240)
        p = NativeProbe(live_full)
        p.uc.reg_write(UC_ARM_REG_C1_C0_2, p.uc.reg_read(UC_ARM_REG_C1_C0_2) | 0x00f00000)
        p.uc.reg_write(UC_ARM_REG_FPEXC, 0x40000000)
        def stub_notify(m, addr, sz, _):
            m.reg_write(UC_ARM_REG_R0, 0)
            m.reg_write(UC_ARM_REG_PC, m.reg_read(UC_ARM_REG_LR))
        for fn in (0xc48d88, 0xc48eb4, 0xc47794, 0xc370e4):
            p.uc.hook_add(UC_HOOK_CODE, stub_notify, begin=fn, end=fn)
        p.uc.mem_write(fx.BEAUTY_PERSIST, bytes(4))
        self.assertEqual(p.set(fx.BEAUTY, 2), 1)
        self.assertEqual(p.get(fx.BEAUTY), 2)
        p.uc.mem_write(0x1300ba8, bytes([0x21]))
        for v in (0, 3, 4, 8, 9, 13, 14):
            p.call(0x172c4dc, 0x240, v)
            self.assertEqual(p.call(0x173a758, 0x16, 0x16, 0x42, 0x240), v, v)

        # 验证 jpeg_gate_v118 渲染路径（非肤色无损 + 肤色档位 2 生效）
        def run_gate(img: bytes, w: int, h: int, lvl: int) -> bytes:
            uc = machine(live_full)
            uc.mem_map(FRAME, ((len(img) + 0xfff) & ~0xfff), UC_PROT_READ | UC_PROT_WRITE)
            uc.mem_write(FRAME, img)
            uc.mem_write(DESC, fx.words(w, 0, 0, w, h, FRAME))
            uc.mem_write(fx.BUSY, bytes(8))
            uc.mem_write(0x1381610, fx.words(0xffff8004))
            uc.mem_write(fx.BEAUTY_PERSIST, struct.pack("<HH", lvl, lvl ^ fx.BEAUTY_TAG))
            uc.mem_write(fx.PERSIST, bytes(4))
            def noop(m, pc, sz, _):
                m.reg_write(UC_ARM_REG_PC, m.reg_read(UC_ARM_REG_LR))
            for fn in (0x00d3a8b4, 0x00d3a858, 0x00caa1b4):
                uc.hook_add(UC_HOOK_CODE, noop, begin=fn, end=fn)
            uc.reg_write(UC_ARM_REG_R0, DESC)
            uc.reg_write(UC_ARM_REG_SP, STACK)
            uc.reg_write(UC_ARM_REG_LR, STOP)
            uc.emu_start(fx.JPEG, fx.JPEG + 4, count=120000000)
            self.assertEqual(uc.reg_read(UC_ARM_REG_PC), fx.JPEG + 4)
            return bytes(uc.mem_read(FRAME, len(img)))

        w, h = 2000, 1000
        bg = np.full((h, w // 2, 4), (110, 112, 168, 98), np.uint8).tobytes()
        self.assertEqual(run_gate(bg, w, h, 2), bg)
        skin = np.full((h, w // 2, 4), (128, 128, 128, 128), np.uint8)
        skin[380:620, 350:650] = (140, 140, 108, 150)
        rng = np.random.default_rng(7)
        noise = rng.integers(-8, 9, size=(200, 200), dtype=np.int16)
        skin[400:600, 400:600, 0] = np.clip(140 + noise, 0, 255).astype(np.uint8)
        skin[400:600, 400:600, 1] = np.clip(140 - noise, 0, 255).astype(np.uint8)
        skin_raw = skin.tobytes()
        out = np.frombuffer(run_gate(skin_raw, w, h, 2), np.uint8).reshape(h, w // 2, 4)
        np.testing.assert_array_equal(out[0:300], skin[0:300])
        self.assertNotEqual(out.tobytes(), skin_raw)


if __name__ == "__main__":
    unittest.main(verbosity=2)
