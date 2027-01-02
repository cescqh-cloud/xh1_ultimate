"""离线验证 X-H1 2.15 Classic Shoulder Display Stage S1/S2 补丁。

本脚本在 Unicorn ARMv7 仿真器中真实执行原厂与补丁后的机器码：
1. 完整调度分派器 0x02713424 -> 钩子（含 S2 动态副屏开关 0x026B2AE0 与 ARMv7 LZ77 运行时解压）
   -> 0x0265AFFC 入队 -> 0x0268F350 双缓冲差分提交 -> 0x017B131C -> 0x00CE2758 / 0x00CE2678；
2. 完整 1bpp 合成器 0x00CE37F8..0x00CE3D54（含前后越界哨兵）与 SPI DMA 打包器 0x00CE2F1C..0x00CE3108；
3. S2 专属验证：全 22 款（及 20 档边界）128×128 16,384 像素零偏差、RA (MODE 22) 与 ACROS+R (MODE 15) 严格区分、
   副屏「胶片模拟 (0x14)」四槽动态开关、同胶片二次刷新缓存零解压 + 队列零冗余刷新、切换胶片唯一 glyph_id 触发刷新；
4. 早期仅映射 seg0 下的全量 479 个原厂字模像素零差分与三查找点全寄存器/CPSR 保护；
5. 非静态拍照（录像/回放/菜单/非 P/S/A/M/空指针）及未知 MODE 零干扰回退；
6. 资源区间安全审计（原厂表未改、Entry2 尾址零越线、Stage-B LZ77 空洞 0x00E78EC0 零碰撞、S2 运行时缓冲初始全零）；
7. 内置多类损坏突变自检（验证验证器本身无漏检）。

注：所有结果均为离线 ARM 仿真证据，不代替真机物理刷新/背光/实拍测试。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
import sys
from pathlib import Path

from PIL import Image, ImageDraw
from unicorn import UC_ARCH_ARM, UC_HOOK_CODE, UC_MODE_ARM, Uc
from unicorn.arm_const import (
    UC_ARM_REG_C1_C0_2, UC_ARM_REG_CPSR, UC_ARM_REG_FPEXC,
    UC_ARM_REG_LR, UC_ARM_REG_PC,
    UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3,
    UC_ARM_REG_R4, UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_R7,
    UC_ARM_REG_R8, UC_ARM_REG_R9, UC_ARM_REG_R10, UC_ARM_REG_R11,
    UC_ARM_REG_R12, UC_ARM_REG_SP,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import patch_xh1_film_suite as film_base  # noqa: E402
import patch_xh1_top_lcd_classic as classic  # noqa: E402
import tools.classic_lcd_assets as assets  # noqa: E402

REGS = (
    UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3,
    UC_ARM_REG_R4, UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_R7,
    UC_ARM_REG_R8, UC_ARM_REG_R9, UC_ARM_REG_R10, UC_ARM_REG_R11,
    UC_ARM_REG_R12,
)

RAM = 0x04000000
STACK = 0x0400C000
RET = 0x04000100
PHOTO_PTR_VA = 0x012F170C
PHOTO_CTX_VA = 0x01300BA8
UI_STATE_BASE = 0x02598054
QUEUE_BASE = 0x0251E4B4
TABLE_VA = 0x0102D724
DOT_CTX_VA = 0x011437DC
DOT_FB_VA = 0x01143844
SPI_BUF_VA = 0x0114C048
RENDER_START = 0x00CE37F8
RENDER_END = 0x00CE3D54
SPI_PACK_START = 0x00CE2F1C
SPI_PACK_END = 0x00CE3108

DISPATCH_ENTRY = 0x02713424
NATIVE_PHOTO_DRAW = 0x029CD994
NATIVE_ALT_DRAW = 0x028E4FC0
SETTING_GETTER = 0x0268CBE8
SLOT_GETTER = classic.NATIVE_SLOT_GETTER_VA
EXP_FORMATTER = classic.NATIVE_EXP_FORMAT_VA
EXP_FMT_BUF_VA = 0x0250CAF8
QUEUE_COMMIT = 0x0268F350
QUEUE_RESET = 0x0268F10C
SEG0_NVRAM_READ_TBL = 0x00C0682C
SEG0_NVRAM_WRITE_TBL = 0x00BCB324
SEG0_NVRAM_W_TAIL = 0x00C06790
NVRAM_MAIN_BASE = 0x012F3050
NVRAM_SHADOW_BASE = 0x0113A0A0
NVRAM_BANK_STRIDE = 0x1704
SCREEN_SETUP_NODE_VA = 0x00F49010
CONV_INDEX_VA = film_base.SEG0_CONV_INDEX_VA


def unpack_fb_to_logical(fb: bytes) -> list[list[int]]:
    """按原厂 0x00CE37F8 的 180° 物理映射还原逻辑 128×128 像素网格。"""
    grid = [[0] * 128 for _ in range(128)]
    for y in range(128):
        fb_y = 127 - y
        for x in range(128):
            fb_x = 127 - x
            b = fb[fb_y * 16 + (fb_x >> 3)]
            grid[y][x] = (b >> (7 - (fb_x & 7))) & 1
    return grid


def unpack_spi_to_fb(spi_buf: bytes) -> bytes:
    """从 0x0114C048 SPI DMA 命令帧解回 128×16 字节帧缓冲。"""
    rows: dict[int, bytes] = {}
    word_idx = 0
    for _batch in range(2):
        word_idx += 4
        for _ in range(64):
            cmd = struct.unpack_from("<I", spi_buf, word_idx * 4)[0]
            line_no = int(f"{cmd & 0xFF:08b}"[::-1], 2)
            row = bytearray()
            for k in range(8):
                pw = struct.unpack_from("<I", spi_buf, (word_idx + 1 + k) * 4)[0]
                row.append((pw >> 8) & 0xFF)
                row.append(pw & 0xFF)
            rows[line_no] = bytes(row)
            word_idx += 9
        word_idx += 4
    if sorted(rows.keys()) != list(range(1, 129)):
        raise AssertionError(f"SPI 行号集合异常: {len(rows)}")
    return b"".join(rows[i] for i in range(1, 129))


class ClassicLcdMachine:
    """支持全映射模式（完整链路）与早期 seg0-only 模式的 Unicorn 仿真器。"""

    def __init__(self, image: bytes, *, early_seg0_only: bool = False) -> None:
        self.uc = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        end = 0x01500000 if early_seg0_only else (len(image) + 0xFFF) & ~0xFFF
        self.uc.mem_map(0x1000, end - 0x1000)
        self.uc.mem_write(0x1000, image[0x1000:end])
        self.uc.mem_map(RAM, 0x20000)
        self.uc.reg_write(UC_ARM_REG_C1_C0_2, 0xF00000)
        self.uc.reg_write(UC_ARM_REG_FPEXC, 0x40000000)
        self.runtime_initial = image[classic.S2_LAST_TAG_VA : classic.S2_DECOMP_BUF_VA + 0x800]

        self.early = early_seg0_only
        self.stop_at = RET
        self.setting_1da_value = 0
        self.bottom_slots: dict[int, int] = {5: 0x01, 6: 0x02, 7: 0x14, 8: 0x04}
        self.exp_values: dict[int, str] = {2: "250", 3: "2.8", 4: "400"}
        self.exp_queries: list[int] = []
        self.slot_queries: list[int] = []
        self.fallback_events: list[tuple[str, int, int, int]] = []
        self.mailbox_msgs: list[dict] = []

        stop_addrs = [RET, RENDER_END, SPI_PACK_END, SEG0_NVRAM_W_TAIL, *(site + 4 for site, _ in classic.LOOKUPS)]
        for addr in stop_addrs:
            self.uc.hook_add(UC_HOOK_CODE, self._on_stop, begin=addr, end=addr)

        os_hooks = [0x00D3B3CC, 0x00D3B5B0, 0x00D3ADC8, 0x00D3AC58, 0x00D373D4, 0x00D37F58, 0x00D5804C]
        if not early_seg0_only:
            os_hooks.extend([SETTING_GETTER, SLOT_GETTER, EXP_FORMATTER, NATIVE_PHOTO_DRAW, NATIVE_ALT_DRAW])
        for addr in os_hooks:
            self.uc.hook_add(UC_HOOK_CODE, self._on_hook, begin=addr, end=addr)

    def _on_stop(self, uc, addr: int, _sz: int, _data: object) -> None:
        if addr == self.stop_at:
            uc.emu_stop()

    def _on_hook(self, uc, addr: int, _sz: int, _data: object) -> None:
        r0 = uc.reg_read(UC_ARM_REG_R0)
        r1 = uc.reg_read(UC_ARM_REG_R1)
        r2 = uc.reg_read(UC_ARM_REG_R2)
        if addr == 0x00D3B3CC:  # memcpy
            uc.mem_write(r0, bytes(uc.mem_read(r1, r2)))
        elif addr == 0x00D3B5B0:  # memset
            uc.mem_write(r0, bytes([r1 & 0xFF]) * r2)
        elif addr == 0x00D3ADC8:  # strcmp
            i = 0
            while True:
                a = uc.mem_read(r0 + i, 1)[0]
                b = uc.mem_read(r1 + i, 1)[0]
                if a != b or a == 0:
                    uc.reg_write(UC_ARM_REG_R0, a - b)
                    break
                i += 1
        elif addr == 0x00D3AC58:  # strcpy
            i = 0
            while True:
                b = uc.mem_read(r1 + i, 1)[0]
                uc.mem_write(r0 + i, bytes([b]))
                if b == 0:
                    break
                i += 1
        elif addr == 0x00D373D4:  # get_task_id
            uc.reg_write(UC_ARM_REG_R0, 1)
        elif addr == 0x00D5804C:
            uc.reg_write(UC_ARM_REG_R0, 0)
        elif addr == 0x00D37F58:  # mailbox_send(mbox=r0, msg=r1)
            hdr = bytes(uc.mem_read(r1, 12))
            msg_id = struct.unpack_from("<H", hdr, 0)[0]
            plen, pptr = struct.unpack_from("<2I", hdr, 4)
            payload = bytes(uc.mem_read(pptr, plen)) if (pptr and plen) else b""
            self.mailbox_msgs.append({"mbox": r0, "msg_id": msg_id, "payload": payload})
            uc.reg_write(UC_ARM_REG_R0, 0)
        elif addr == SETTING_GETTER:
            assert r0 == 0x1DA
            uc.reg_write(UC_ARM_REG_R0, self.setting_1da_value & 0xFFFFFFFF)
            uc.reg_write(UC_ARM_REG_R1, (self.setting_1da_value >> 32) & 0xFFFFFFFF)
        elif addr == SLOT_GETTER:
            assert r0 in (5, 6, 7, 8), f"非法副屏槽位号: {r0}"
            self.slot_queries.append(r0)
            val = self.bottom_slots.get(r0, 0)
            uc.reg_write(UC_ARM_REG_R0, val & 0xFFFFFFFF)
            uc.reg_write(UC_ARM_REG_R1, (val >> 32) & 0xFFFFFFFF)
        elif addr == EXP_FORMATTER:
            assert r0 in (2, 3, 4), f"非法曝光格式化参数类型: {r0}"
            self.exp_queries.append(r0)
            raw_s = self.exp_values.get(r0, "").encode("ascii")[:31]
            uc.mem_write(EXP_FMT_BUF_VA, raw_s + b"\x00" * (32 - len(raw_s)))
            uc.reg_write(UC_ARM_REG_R0, EXP_FMT_BUF_VA)
        elif addr == NATIVE_PHOTO_DRAW:
            self.fallback_events.append(("photo", r0, r1, r2))
        elif addr == NATIVE_ALT_DRAW:
            self.fallback_events.append(("alt", r0, r1, r2))
        uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

    def call(self, addr: int) -> None:
        self.uc.reg_write(UC_ARM_REG_CPSR, 0x13)
        for i, reg in enumerate(REGS):
            self.uc.reg_write(reg, 0x22220000 + i * 0x111)
        self.uc.reg_write(UC_ARM_REG_SP, STACK)
        self.uc.reg_write(UC_ARM_REG_LR, RET)
        self.stop_at = RET
        self.uc.emu_start(addr, RET, count=5_000_000)
        if self.uc.reg_read(UC_ARM_REG_PC) != RET:
            raise RuntimeError(f"指令执行未到达返回点: pc={self.uc.reg_read(UC_ARM_REG_PC):#x}")
        if self.uc.reg_read(UC_ARM_REG_SP) != STACK:
            raise RuntimeError("SP 未平衡")
        for i, reg in enumerate(REGS[4:12], 4):
            if self.uc.reg_read(reg) != 0x22220000 + i * 0x111:
                raise RuntimeError(f"callee-saved 寄存器 r{i} 被破坏")

    def dispatch_frame(
        self,
        *,
        mode: int,
        context: int = 0x21,
        ui_state: int = 0,
        setting_1da: int = 0,
        null_ctx: bool = False,
        commit: bool = False,
        bottom_slots: dict[int, int] | None = None,
        nvram_switch: int = 0,
        exp_values: tuple[str, str, str] | None = None,
        preserve_state: bool = False,
    ) -> dict:
        """执行完整一帧肩屏分派（[queue_reset ->] 0x02713424 [-> queue_commit]）。"""
        uc = self.uc
        self.setting_1da_value = setting_1da
        if bottom_slots is not None:
            self.bottom_slots = dict(bottom_slots)
        if exp_values is not None:
            self.exp_values = {2: exp_values[0], 3: exp_values[1], 4: exp_values[2]}
        self.slot_queries.clear()
        self.exp_queries.clear()
        self.fallback_events.clear()
        self.mailbox_msgs.clear()

        if not preserve_state:
            uc.mem_write(QUEUE_BASE, bytes(0x1704))
            # S2/S3 初始为零；S1 在同一区域存放静态诊断位图，必须按镜像恢复。
            uc.mem_write(classic.S2_LAST_TAG_VA, self.runtime_initial)

        uc.mem_write(classic.CLASSIC_LCD_NVRAM_VA, bytes([nvram_switch & 0xFF]))
        uc.mem_write(UI_STATE_BASE + 0x62, bytes([ui_state]))
        if null_ctx:
            uc.mem_write(PHOTO_PTR_VA, struct.pack("<I", 0))
        else:
            uc.mem_write(PHOTO_PTR_VA, struct.pack("<I", PHOTO_CTX_VA))
            uc.mem_write(PHOTO_CTX_VA, bytes([context]))
            uc.mem_write(PHOTO_CTX_VA + 0x6F, bytes([mode]))

        # 原厂重置仅清当前队列及刷新标志，保留 prev[32] 供连续帧差分。
        self.call(QUEUE_RESET)

        self.call(DISPATCH_ENTRY)
        enq_cnt = uc.mem_read(QUEUE_BASE + 1, 1)[0]
        item0 = bytes(uc.mem_read(QUEUE_BASE + 0xB84, 16))
        glyph0, x0, y0 = struct.unpack_from("<I2H", item0, 0)
        if commit:
            self.call(QUEUE_COMMIT)
        return {
            "fallbacks": list(self.fallback_events),
            "enq_cnt": enq_cnt,
            "item0": (glyph0, x0, y0),
            "msgs": list(self.mailbox_msgs),
            "slot_queries": list(self.slot_queries),
            "exp_queries": list(self.exp_queries),
            "last_tag": struct.unpack("<I", uc.mem_read(classic.S2_LAST_TAG_VA, 4))[0],
        }

    def render_mailbox_frame(
        self,
        msgs: list[dict],
        *,
        bg_inv: int = 0,
        bl_inv: int = 0,
    ) -> tuple[bytes, bytes, list[int]]:
        """按真实 DotLCD 消费者任务顺序消费一整帧邮箱消息（清屏 -> 顺序合成全部条目 -> SPI 打包）。"""
        uc = self.uc
        uc.mem_write(DOT_CTX_VA, bytes(0x8868))
        uc.mem_write(DOT_FB_VA, bytes(0x800))
        uc.mem_write(DOT_CTX_VA + 0x66, bytes([bg_inv]))
        uc.mem_write(DOT_CTX_VA + 0x67, bytes([bl_inv]))
        uc.mem_write(DOT_CTX_VA - 4, b"\x5A\xA5\x5A\xA5")
        uc.mem_write(DOT_CTX_VA + 0x8868, b"\xC3" * 16)

        max_heights: list[int] = []
        for m in msgs:
            if m["msg_id"] != 0x18CE or len(m["payload"]) < 8:
                continue
            p = m["payload"]
            cmd = p[4]
            if cmd == 3:
                uc.mem_write(DOT_FB_VA, bytes(0x800))
            elif cmd == 2:
                cnt = p[0x46]
                if cnt == 0:
                    continue
                x, y = p[6], p[7]
                glyphs = struct.unpack_from(f"<{cnt}H", p, 0x0A)
                uc.mem_write(DOT_CTX_VA + 0x16, bytes([x, y]))
                uc.mem_write(DOT_CTX_VA + 0x1A, struct.pack(f"<{cnt}H", *glyphs))
                uc.mem_write(DOT_CTX_VA + 0x56, bytes([cnt]))
                uc.mem_write(STACK - 0x30, struct.pack("<I", TABLE_VA))
                uc.mem_write(STACK - 0x80, struct.pack("<I", DOT_CTX_VA))
                uc.reg_write(UC_ARM_REG_CPSR, 0x13)
                uc.reg_write(UC_ARM_REG_SP, STACK - 0x90)
                uc.reg_write(UC_ARM_REG_R11, STACK)
                uc.reg_write(UC_ARM_REG_R9, DOT_CTX_VA)
                self.stop_at = RENDER_END
                uc.emu_start(RENDER_START, RENDER_END, count=5_000_000)
                if uc.reg_read(UC_ARM_REG_PC) != RENDER_END:
                    raise RuntimeError("多槽合成器未到达结束地址")
                if uc.reg_read(UC_ARM_REG_R4) != 0:
                    raise AssertionError(f"多槽合成返回错误码 r4={uc.reg_read(UC_ARM_REG_R4):#x}")
                max_heights.append(struct.unpack("<I", uc.mem_read(STACK - 0x44, 4))[0])

        if bytes(uc.mem_read(DOT_CTX_VA - 4, 4)) != b"\x5A\xA5\x5A\xA5":
            raise AssertionError("DOT_CTX 前哨兵被越界改写！")
        if bytes(uc.mem_read(DOT_CTX_VA + 0x8868, 16)) != b"\xC3" * 16:
            raise AssertionError("DOT_CTX 尾哨兵被越界改写！")
        fb = bytes(uc.mem_read(DOT_FB_VA, 0x800))

        uc.mem_write(SPI_BUF_VA, bytes(0x1240))
        uc.reg_write(UC_ARM_REG_CPSR, 0x13)
        uc.reg_write(UC_ARM_REG_R0, 0)
        uc.reg_write(UC_ARM_REG_SP, STACK)
        uc.reg_write(UC_ARM_REG_LR, RET)
        self.stop_at = SPI_PACK_END
        uc.emu_start(SPI_PACK_START, SPI_PACK_END, count=5_000_000)
        if uc.reg_read(UC_ARM_REG_PC) != SPI_PACK_END:
            raise RuntimeError("SPI 打包器未到达结束地址")
        spi_fb = unpack_spi_to_fb(bytes(uc.mem_read(SPI_BUF_VA, 0x1240)))
        return fb, spi_fb, max_heights

    def call_nvram_read_stub(self, stub_va: int, *, bank: int, is_default: int) -> int:
        uc = self.uc
        uc.reg_write(UC_ARM_REG_CPSR, 0x13)
        uc.reg_write(UC_ARM_REG_R1, bank)
        uc.reg_write(UC_ARM_REG_R2, is_default)
        # 桩尾部执行 pop {r3, r4, fp, pc}
        uc.mem_write(STACK - 16, struct.pack("<4I", 0, 0, STACK, RET))
        uc.reg_write(UC_ARM_REG_SP, STACK - 16)
        self.stop_at = RET
        uc.emu_start(stub_va, RET, count=100_000)
        if uc.reg_read(UC_ARM_REG_PC) != RET or uc.reg_read(UC_ARM_REG_SP) != STACK:
            raise RuntimeError("NVRAM Read 桩未正常返回")
        return uc.reg_read(UC_ARM_REG_R0)

    def call_nvram_write_stub(self, stub_va: int, *, val: int, bank: int, is_reset: int) -> None:
        uc = self.uc
        uc.reg_write(UC_ARM_REG_CPSR, 0x13)
        uc.reg_write(UC_ARM_REG_R4, val)
        uc.reg_write(UC_ARM_REG_R5, bank)
        uc.reg_write(UC_ARM_REG_R7, is_reset)
        uc.reg_write(UC_ARM_REG_SP, STACK)
        self.stop_at = SEG0_NVRAM_W_TAIL
        uc.emu_start(stub_va, SEG0_NVRAM_W_TAIL, count=100_000)
        if uc.reg_read(UC_ARM_REG_PC) != SEG0_NVRAM_W_TAIL:
            raise RuntimeError("NVRAM Write 桩未到达 SEG0_NVRAM_W_TAIL")

    def render_glyphs(
        self,
        glyphs: tuple[int, ...],
        x: int,
        y: int,
        *,
        fill: int = 0x00,
        bg_inv: int = 0,
        bl_inv: int = 0,
    ) -> tuple[int, bytes, int, bytes]:
        """执行原厂 0x00CE37F8 合成器与 0x00CE2F1C SPI 打包器，带越界哨兵。"""
        uc = self.uc
        uc.mem_write(DOT_CTX_VA, bytes(0x8868))
        uc.mem_write(DOT_FB_VA, bytes([fill]) * 0x800)
        uc.mem_write(DOT_CTX_VA + 0x66, bytes([bg_inv]))
        uc.mem_write(DOT_CTX_VA + 0x67, bytes([bl_inv]))
        # 哨兵保护（置于 DOT_CTX 前后，避免覆盖 +0x66/+0x67 的 bg_inv/bl_inv 字段）
        uc.mem_write(DOT_CTX_VA - 4, b"\x5A\xA5\x5A\xA5")
        uc.mem_write(DOT_CTX_VA + 0x8868, b"\xC3" * 16)

        uc.mem_write(DOT_CTX_VA + 0x16, bytes([x & 0xFF, y & 0xFF]))
        uc.mem_write(DOT_CTX_VA + 0x1A, struct.pack(f"<{len(glyphs)}H", *glyphs))
        uc.mem_write(DOT_CTX_VA + 0x56, bytes([len(glyphs)]))
        uc.mem_write(STACK - 0x30, struct.pack("<I", TABLE_VA))
        uc.mem_write(STACK - 0x80, struct.pack("<I", DOT_CTX_VA))
        uc.reg_write(UC_ARM_REG_CPSR, 0x13)
        uc.reg_write(UC_ARM_REG_SP, STACK - 0x90)
        uc.reg_write(UC_ARM_REG_R11, STACK)
        uc.reg_write(UC_ARM_REG_R9, DOT_CTX_VA)
        self.stop_at = RENDER_END
        uc.emu_start(RENDER_START, RENDER_END, count=5_000_000)
        if uc.reg_read(UC_ARM_REG_PC) != RENDER_END:
            raise RuntimeError("合成器未到达结束地址")
        if bytes(uc.mem_read(DOT_CTX_VA - 4, 4)) != b"\x5A\xA5\x5A\xA5":
            raise AssertionError("DOT_CTX 前哨兵被越界改写！")
        if bytes(uc.mem_read(DOT_CTX_VA + 0x8868, 16)) != b"\xC3" * 16:
            raise AssertionError("DOT_CTX 尾哨兵被越界改写！")
        ret_r4 = uc.reg_read(UC_ARM_REG_R4)
        max_h = struct.unpack("<I", uc.mem_read(STACK - 0x44, 4))[0]
        fb = bytes(uc.mem_read(DOT_FB_VA, 0x800))

        # 运行 SPI 帧打包器 0x00CE2F1C..0x00CE3108
        uc.mem_write(SPI_BUF_VA, bytes(0x1240))
        uc.reg_write(UC_ARM_REG_CPSR, 0x13)
        uc.reg_write(UC_ARM_REG_R0, 0)
        uc.reg_write(UC_ARM_REG_SP, STACK)
        uc.reg_write(UC_ARM_REG_LR, RET)
        self.stop_at = SPI_PACK_END
        uc.emu_start(SPI_PACK_START, SPI_PACK_END, count=5_000_000)
        if uc.reg_read(UC_ARM_REG_PC) != SPI_PACK_END:
            raise RuntimeError("SPI 打包器未到达结束地址")
        spi_fb = unpack_spi_to_fb(bytes(uc.mem_read(SPI_BUF_VA, 0x1240)))
        return ret_r4, fb, max_h, spi_fb


def save_preview_sheet(grids: list[tuple[str, list[list[int]]]], out_path: Path, *, cols: int = 4) -> None:
    """导出真实仿真帧缓冲像素放大对比预览图。"""
    scale = 2 if len(grids) > 6 else 3
    tile = 128 * scale
    pad = 16 if len(grids) > 6 else 20
    header = 26 if len(grids) > 6 else 32
    rows = (len(grids) + cols - 1) // cols
    w = cols * tile + (cols + 1) * pad
    h = rows * (tile + header + pad) + pad
    canvas = Image.new("RGB", (w, h), (28, 30, 34))
    draw = ImageDraw.Draw(canvas)
    for idx, (title, grid) in enumerate(grids):
        r, c = divmod(idx, cols)
        ox = pad + c * (tile + pad)
        oy = pad + r * (tile + header + pad) + header
        draw.text((ox, oy - header + 6), title, fill=(235, 238, 242))
        sub = Image.new("RGB", (128, 128), (225, 229, 222))
        px = sub.load()
        for y in range(128):
            for x in range(128):
                if grid[y][x]:
                    px[x, y] = (18, 22, 26)
        sub = sub.resize((tile, tile), Image.NEAREST)
        canvas.paste(sub, (ox, oy))
        draw.rectangle([ox - 1, oy - 1, ox + tile, oy + tile], outline=(100, 110, 120))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_path)


def _decode_bl_target(buf: bytes | bytearray, call_va: int) -> int:
    w = struct.unpack_from("<I", buf, call_va)[0]
    imm = w & 0xFFFFFF
    if imm & 0x800000:
        imm -= 0x1000000
    return (call_va + 8 + (imm << 2)) & 0xFFFFFFFF


def _find_movw_movt(buf: bytes | bytearray, start_va: int, end_va: int, reg: int, lo_min: int, hi_max: int) -> list[int]:
    """在一段 ARM 机器码内查找 `movw r<reg>, #lo; movt r<reg>, #hi` 加载的 32-bit 立即数。"""
    found: list[int] = []
    for va in range(start_va, end_va - 4, 4):
        w0, w1 = struct.unpack_from("<2I", buf, va)
        if (w0 & 0x0FF0F000) == (0x03000000 | (reg << 12)) and (w1 & 0x0FF0F000) == (0x03400000 | (reg << 12)):
            lo = ((w0 >> 4) & 0xF000) | (w0 & 0xFFF)
            hi = ((w1 >> 4) & 0xF000) | (w1 & 0xFFF)
            val = (hi << 16) | lo
            if lo_min <= val < hi_max:
                found.append(val)
    return found


def verify(
    stock: bytes,
    baseline: bytes,
    image: bytes,
    *,
    mode: str = "vintage",
    film_count: int = 22,
    extra_keys: tuple[str, ...] | None = None,
    preview_out: Path | None = None,
    run_mutations: bool = True,
) -> dict:
    if mode not in classic.CLASSIC_MODES:
        raise ValueError(f"不支持的模式: {mode}")
    failures: list[str] = []
    counts: dict[str, int] = {}

    def check(group: str, ok: bool, detail: object = "") -> None:
        counts[group] = counts.get(group, 0) + 1
        if not ok:
            failures.append(f"{group}: {detail}")

    # 1. 静态边界与安全红线审计
    check("stock_glyph_table_intact",
          baseline[TABLE_VA : TABLE_VA + 0x1DF * 8] == image[TABLE_VA : TABLE_VA + 0x1DF * 8],
          "原厂 0x0102D724 字模表被修改")
    e2_base_end = max((i for i in range(0x00781000, 0x00790000) if baseline[i] != 0), default=0x00780FFF) + 1
    e2_img_end = max((i for i in range(0x00781000, 0x00790000) if image[i] != 0), default=0x00780FFF) + 1
    e2_limit = max(0x0078A3E7, e2_base_end) if mode == "diag" else 0x0078FFC0
    check("entry2_safe_line", e2_img_end <= e2_limit,
          f"Entry2 尾址越界: img={e2_img_end:#x}, limit={e2_limit:#x}")
    check("fastboot_stage_b_lz_clean", not any(image[0x00E78EC0:0x00E78FE0]),
          "SEG0_CODE_CAVE 侵入了快启 Stage-B LZ77 空洞 0x00E78EC0")
    if mode != "diag":
        check("s2_runtime_buf_zero_in_image",
              not any(image[classic.S2_LAST_TAG_VA : classic.S2_DECOMP_BUF_VA + 0x800]),
              "S2 运行时解压缓冲与 last_tag 在静态镜像中必须为全零")

    # 2. 全映射端到端调度 + 队列 + 合成 + SPI 打包验证
    m_img = ClassicLcdMachine(image, early_seg0_only=False)
    preview_grids: list[tuple[str, list[list[int]]]] = []

    if mode == "diag":
        expected_by_mode = {spec[1]: spec for spec in classic.DIAG_SPECS}
        for ctx in range(0x21, 0x25):
            for mid in range(256):
                res = m_img.dispatch_frame(
                    mode=mid, context=ctx, ui_state=0, setting_1da=0,
                    commit=(ctx == 0x21 and mid in expected_by_mode),
                )
                if mid in expected_by_mode:
                    label, _mid, gid, w, h, x, y, _reg = expected_by_mode[mid]
                    check("s1_diag_dispatch",
                          res["fallbacks"] == [] and res["enq_cnt"] == 1 and res["item0"] == (gid, x, y),
                          (ctx, mid, label, res))
                    if ctx == 0x21:
                        msgs = res["msgs"]
                        cmds = [m["payload"][4] for m in msgs if m["msg_id"] == 0x18CE]
                        draw0 = msgs[1]["payload"] if len(msgs) > 1 else b""
                        check("s1_queue_commit_msgs",
                              len(msgs) == 34 and cmds[0] == 3 and cmds[-1] == 4
                              and draw0[4] == 2 and (draw0[6], draw0[7]) == (x, y)
                              and draw0[0x46] == 1 and struct.unpack_from("<H", draw0, 0x0A)[0] == gid,
                              (label, len(msgs), cmds[:3], cmds[-1:]))
                        r4, fb, max_h, spi_norm = m_img.render_glyphs((gid,), x, y, bg_inv=0, bl_inv=0)
                        _, _, _, spi_bg = m_img.render_glyphs((gid,), x, y, bg_inv=1, bl_inv=0)
                        _, _, _, spi_bl = m_img.render_glyphs((gid,), x, y, bg_inv=0, bl_inv=1)
                        grid = unpack_fb_to_logical(fb)
                        exp_bmp = classic.diag_bitmap(w, h)
                        stride = (w + 7) // 8
                        mismatches = 0
                        for py in range(128):
                            for px in range(128):
                                if x <= px < x + w and y <= py < y + h:
                                    sx, sy = px - x, py - y
                                    exp = (exp_bmp[sy * stride + (sx >> 3)] >> (7 - (sx & 7))) & 1
                                else:
                                    exp = 0
                                if grid[py][px] != exp:
                                    mismatches += 1
                        check("s1_pixel_exact", r4 == 0 and max_h == h and mismatches == 0,
                              (label, r4, max_h, mismatches))
                        check("s1_spi_pack_and_invert",
                              spi_norm == fb
                              and spi_bg == bytes(b ^ 0xFF for b in fb)
                              and spi_bl == bytes(b ^ 0xFF for b in fb),
                              (label, "SPI 打包或反色不匹配"))
                        preview_grids.append((f"{label} @ ({x},{y}) [MODE {mid}]", grid))
                else:
                    check("non_diag_fallback",
                          res["fallbacks"] == [("photo", 0, 0, 0)] and res["enq_cnt"] == 0,
                          (ctx, mid, res))
    else:
        specs = classic.active_vintage_specs(film_count, extra_keys=extra_keys)
        expected_by_mode = {spec[1]: (slot_idx, spec) for slot_idx, spec in enumerate(specs)}
        fb_by_mode: dict[int, bytes] = {}
        default_exp = ("250", "2.8", "400")

        for ctx in range(0x21, 0x25):
            for mid in range(256):
                do_commit = ctx == 0x21 and mid in expected_by_mode
                res = m_img.dispatch_frame(
                    mode=mid, context=ctx, ui_state=0, setting_1da=0,
                    commit=do_commit, nvram_switch=0, exp_values=default_exp,
                )
                if mid in expected_by_mode:
                    slot_idx, spec = expected_by_mode[mid]
                    gid = classic.FIRST_CLASSIC_GLYPH + slot_idx
                    key = spec[2]
                    check("s3_vintage_dispatch",
                          res["fallbacks"] == [] and res["enq_cnt"] == 4
                          and res["item0"] == (gid, 0, 0) and res["exp_queries"] == [2, 3, 4]
                          and res["last_tag"] == 0,
                          (ctx, mid, key, res))
                    if ctx == 0x21:
                        msgs = res["msgs"]
                        cmds = [m["payload"][4] for m in msgs if m["msg_id"] == 0x18CE]
                        draw0 = msgs[1]["payload"] if len(msgs) > 1 else b""
                        check("s3_queue_commit_msgs",
                              len(msgs) == 34 and cmds[0] == 3 and cmds[-1] == 4
                              and draw0[4] == 2 and (draw0[6], draw0[7]) == (0, 0)
                              and draw0[0x46] == 1 and struct.unpack_from("<H", draw0, 0x0A)[0] == gid,
                              (key, len(msgs), cmds[:3], cmds[-1:]))
                        exp_base_bmp = assets.render_vintage_film_bitmap(mid, film_count=film_count, extra_keys=extra_keys)
                        exp_full_bmp = assets.overlay_exposure_on_bitmap(exp_base_bmp, *default_exp)
                        # 完整消费 4 条邮箱绘制指令（Slot 0 底图 + Slot 1 快门 + Slot 2 光圈 + Slot 3 ISO）
                        fb, spi_norm, heights = m_img.render_mailbox_frame(msgs, bg_inv=0, bl_inv=0)
                        decomp_mem = bytes(m_img.uc.mem_read(classic.S2_DECOMP_BUF_VA, 0x800))
                        check("s3_arm_lz77_exact", decomp_mem == exp_base_bmp, (key, mid))
                        _, spi_bg, _ = m_img.render_mailbox_frame(msgs, bg_inv=1, bl_inv=0)
                        _, spi_bl, _ = m_img.render_mailbox_frame(msgs, bg_inv=0, bl_inv=1)
                        grid = unpack_fb_to_logical(fb)
                        mismatches = 0
                        for py in range(128):
                            for px in range(128):
                                exp = (exp_full_bmp[py * 16 + (px >> 3)] >> (7 - (px & 7))) & 1
                                if grid[py][px] != exp:
                                    mismatches += 1
                        check("s3_pixel_exact", heights == [128, 11, 11, 11] and mismatches == 0,
                              (key, mid, heights, mismatches))
                        check("s3_spi_pack_and_invert",
                              spi_norm == fb
                              and spi_bg == bytes(b ^ 0xFF for b in fb)
                              and spi_bl == bytes(b ^ 0xFF for b in fb),
                              (key, mid))
                        fb_by_mode[mid] = fb
                        preview_grids.append((f"{key} (M{mid} #{gid:X})", grid))
                else:
                    check("s3_unknown_mode_fallback",
                          res["fallbacks"] == [("photo", 0, 0, 0)] and res["enq_cnt"] == 0,
                          (ctx, mid, res))

        # 2A-bis. 实时曝光三要素边界值全覆盖（高速/极高速/慢门/分秒长曝 G+Z/B 门/手动镜/Auto ISO/空串回退）
        exp_cases = [
            (specs[-1][1], "4000",  "1.4", "160"),
            (19,                             "32000", "2.0", "12800"),
            (14,                             '30"',   "11",  "51200"),
            (18,                             '2GZZ"', "---", "AUTO"),
            (22,                             "BULB",  "8.0", "6400"),
            (21,                             '1.3"',  "16",  "----"),
            (0,                              "----",  "---", "----"),
            (3,                              "",      "",    ""),
        ]
        for mid, raw_ss, raw_ap, raw_iso in exp_cases:
            r_exp = m_img.dispatch_frame(
                mode=mid, context=0x21, commit=True, nvram_switch=0, exp_values=(raw_ss, raw_ap, raw_iso),
            )
            fb_e, spi_e, h_e = m_img.render_mailbox_frame(r_exp["msgs"])
            grid_e = unpack_fb_to_logical(fb_e)
            ref_bmp = assets.overlay_exposure_on_bitmap(
                assets.render_vintage_film_bitmap(mid, film_count=film_count, extra_keys=extra_keys), raw_ss, raw_ap, raw_iso,
            )
            mm = sum(
                1 for py in range(128) for px in range(128)
                if grid_e[py][px] != ((ref_bmp[py * 16 + (px >> 3)] >> (7 - (px & 7))) & 1)
            )
            check("s3_exposure_edge_cases",
                  r_exp["enq_cnt"] == 4 and h_e == [128, 11, 11, 11] and mm == 0 and spi_e == fb_e,
                  (mid, raw_ss, raw_ap, raw_iso, h_e, mm))

        # 2B. 严格确认 RA (MODE 22) 与 ACROS+R/Ye/G (15/16/17) 像素互异，且全 N 款互异
        check("s2_all_films_distinct",
              len(set(fb_by_mode.values())) == len(specs),
              f"去重后仅 {len(set(fb_by_mode.values()))}/{len(specs)} 张唯一图")
        for ac_mid in (15, 16, 17):
            check("s2_ra_distinct_from_acros_filter",
                  fb_by_mode.get(22) != fb_by_mode.get(ac_mid),
                  (22, ac_mid))
        if film_count == 20:
            for extra_mid in (23, 24):
                r_ex = m_img.dispatch_frame(mode=extra_mid, context=0x21, nvram_switch=0)
                check("s2_20film_boundary_fallback",
                      r_ex["fallbacks"] == [("photo", 0, 0, 0)] and r_ex["enq_cnt"] == 0,
                      (extra_mid, r_ex))

        # 2C. 独立菜单开关验证（vintage 按 Main NVRAM +0xF22 切换；vintage-always 始终显示）
        for sw_val in (1, 2, 0xFF):
            for _slot_idx, spec in expected_by_mode.values():
                mid = spec[1]
                r_tog = m_img.dispatch_frame(mode=mid, context=0x21, nvram_switch=sw_val)
                if mode == "vintage":
                    check("s3_menu_switch_off_fallback",
                          r_tog["fallbacks"] == [("photo", 0, 0, 0)] and r_tog["enq_cnt"] == 0,
                          (mid, sw_val, r_tog))
                else:
                    check("s3_always_ignores_switch",
                          r_tog["fallbacks"] == [] and r_tog["enq_cnt"] == 4,
                          (mid, sw_val, r_tog))

        if mode == "vintage":
            # 校验菜单结构、ConvTable、ROM 复位默认值及 Unicorn 实跑 NVRAM Read/Write 桩
            sw_iid = classic.CLASSIC_LCD_ITEM_ID
            sw_off = classic.CLASSIC_LCD_MAIN_OFF
            check("s3_rom_default_zero", image[0x010C7000 + sw_off] == 0, "ROM 默认模板 +0xF22 非零")
            conv_ptr = struct.unpack_from("<I", image, CONV_INDEX_VA + sw_iid * 4)[0]
            check("s3_conv_table_registered", conv_ptr == 0x00F29578, hex(conv_ptr))
            r_stub = struct.unpack_from("<I", image, SEG0_NVRAM_READ_TBL + (sw_iid - 1) * 4)[0]
            w_stub = struct.unpack_from("<I", image, SEG0_NVRAM_WRITE_TBL + (sw_iid - 1) * 4)[0]
            check("s3_nvram_stubs_in_seg0",
                  0x00E78940 <= r_stub < 0x00E78EC0 and 0x00E78940 <= w_stub < 0x00E78EC0,
                  (hex(r_stub), hex(w_stub)))
            # 检查「屏幕设置」父菜单追加 key=0x114 于 key=0x110 之后
            scr_val_va, scr_disp_va = struct.unpack_from("<2I", image, SCREEN_SETUP_NODE_VA + 0x14)
            keys_found = []
            pos_v = scr_val_va
            while len(keys_found) < 40:
                k, sub = struct.unpack_from("<2I", image, pos_v)
                if k == 0x7FFFFFFE:
                    break
                keys_found.append((k, sub))
                pos_v += 8
            check("s3_screen_setup_menu_inserted",
                  len(keys_found) >= 2 and keys_found[-2][0] == 0x110 and keys_found[-1][0] == 0x114,
                  keys_found[-3:])
            sw_node_va = keys_found[-1][1]
            sw_nw = struct.unpack_from("<8I", image, sw_node_va)
            check("s3_menu_node_valid",
                  sw_nw[1] == sw_iid and sw_nw[4] == SCREEN_SETUP_NODE_VA and sw_nw[7] == 0x388,
                  [hex(x) for x in sw_nw])

            # Unicorn 实跑 NVRAM Read / Write 桩（默认读 / 写 1 切关+shadow 备份 / 越界钳位 / 复位归零 / bank=1 隔离）
            m_nv = ClassicLcdMachine(image, early_seg0_only=True)
            m_nv.uc.mem_write(NVRAM_MAIN_BASE + sw_off, b"\x00")
            m_nv.uc.mem_write(NVRAM_MAIN_BASE + NVRAM_BANK_STRIDE + sw_off, b"\x00")
            m_nv.uc.mem_write(NVRAM_SHADOW_BASE + sw_off, b"\xAA")
            check("s3_nvram_read_default", m_nv.call_nvram_read_stub(r_stub, bank=0, is_default=1) == 0)
            check("s3_nvram_read_init", m_nv.call_nvram_read_stub(r_stub, bank=0, is_default=0) == 0)
            m_nv.call_nvram_write_stub(w_stub, val=1, bank=0, is_reset=0)
            check("s3_nvram_write_off_and_shadow",
                  m_nv.call_nvram_read_stub(r_stub, bank=0, is_default=0) == 1
                  and m_nv.uc.mem_read(NVRAM_SHADOW_BASE + sw_off, 1)[0] == 0
                  and m_nv.call_nvram_read_stub(r_stub, bank=1, is_default=0) == 0)
            # 越界值 2 钳位归 0，并把旧值 1 备份到 shadow
            m_nv.call_nvram_write_stub(w_stub, val=2, bank=0, is_reset=0)
            check("s3_nvram_clamp_and_shadow",
                  m_nv.call_nvram_read_stub(r_stub, bank=0, is_default=0) == 0
                  and m_nv.uc.mem_read(NVRAM_SHADOW_BASE + sw_off, 1)[0] == 1)
            # 先写 1 再复位 (is_reset=1) 归默认 0
            m_nv.call_nvram_write_stub(w_stub, val=1, bank=0, is_reset=0)
            m_nv.call_nvram_write_stub(w_stub, val=1, bank=0, is_reset=1)
            check("s3_nvram_reset_to_default", m_nv.call_nvram_read_stub(r_stub, bank=0, is_default=0) == 0)
            # bank=1 独立写入不污染 bank=0
            m_nv.call_nvram_write_stub(w_stub, val=1, bank=1, is_reset=0)
            check("s3_nvram_bank1_isolated",
                  m_nv.call_nvram_read_stub(r_stub, bank=1, is_default=0) == 1
                  and m_nv.call_nvram_read_stub(r_stub, bank=0, is_default=0) == 0)

        # 邮箱仅复制 glyph_id：下一帧可先入队，上一帧稍后才在 DotLCD 任务中读取位图。
        delayed = ClassicLcdMachine(image, early_seg0_only=False)
        pending = []
        for mid, ev in ((19, ("250", "2.8", "400")), (14, ("1000", "1.4", "160"))):
            frame = delayed.dispatch_frame(
                mode=mid, commit=True, nvram_switch=0, exp_values=ev, preserve_state=bool(pending),
            )
            pending.append((mid, ev, frame["msgs"]))
        for mid, ev, msgs_p in pending:
            fb_p, _spi_p, _h_p = delayed.render_mailbox_frame(msgs_p)
            grid = unpack_fb_to_logical(fb_p)
            expected = assets.overlay_exposure_on_bitmap(
                assets.render_vintage_film_bitmap(mid, film_count=film_count, extra_keys=extra_keys), *ev,
            )
            check("s3_delayed_consumer_pixels", all(
                grid[y][x] == ((expected[y * 16 + (x >> 3)] >> (7 - (x & 7))) & 1)
                for y in range(128) for x in range(128)
            ), (mid, ev))
        before_next = bytes(delayed.uc.mem_read(classic.S2_DECOMP_BUF_VA, 0x800))
        delayed.dispatch_frame(mode=22, commit=True, nvram_switch=0, exp_values=("60", "5.6", "800"), preserve_state=True)
        check("s3_producer_preserves_active_bitmap",
              bytes(delayed.uc.mem_read(classic.S2_DECOMP_BUF_VA, 0x800)) == before_next,
              "生产者入队时覆盖了消费者缓存")

        # 2D. 连续多帧差分状态机验证：
        #     同胶片同参数零刷新 -> 仅改快门触发刷新 -> 仅改光圈触发刷新 -> 仅改 ISO 触发刷新 -> 切胶片重解压 -> 关开关回退原厂
        nc_slot = expected_by_mode[19][0]
        ac_slot = expected_by_mode[14][0]
        f1 = m_img.dispatch_frame(mode=19, context=0x21, commit=True, nvram_switch=0,
                                  exp_values=("250", "2.8", "400"), preserve_state=False)
        m_img.render_mailbox_frame(f1["msgs"])
        check("s3_cache_frame1_render",
              len(f1["msgs"]) == 34
              and struct.unpack("<I", m_img.uc.mem_read(classic.S2_LAST_TAG_VA, 4))[0] == nc_slot + 1, f1)
        # 同胶片同参数第二帧：跳过解压且 0 条邮箱消息（零闪烁）
        m_img.uc.mem_write(classic.S2_DECOMP_BUF_VA, b"\xDE\xAD\xBE\xEF")
        f2 = m_img.dispatch_frame(mode=19, context=0x21, commit=True, nvram_switch=0,
                                  exp_values=("250", "2.8", "400"), preserve_state=True)
        magic_still_there = bytes(m_img.uc.mem_read(classic.S2_DECOMP_BUF_VA, 4)) == b"\xDE\xAD\xBE\xEF"
        check("s3_cache_frame2_skip_decomp_and_commit",
              magic_still_there and len(f2["msgs"]) == 0 and f2["last_tag"] == nc_slot + 1,
              (magic_still_there, len(f2["msgs"]), f2["last_tag"]))
        # 分别仅改快门 / 光圈 / ISO，均必须由原厂 0x0268F1BC 差分检测到并触发 34 条刷新！
        for tag_name, new_exp in (
            ("shutter_change", ("500", "2.8", "400")),
            ("aperture_change", ("500", "1.4", "400")),
            ("iso_change", ("500", "1.4", "1600")),
        ):
            f_ch = m_img.dispatch_frame(mode=19, context=0x21, commit=True, nvram_switch=0,
                                        exp_values=new_exp, preserve_state=True)
            check(f"s3_diff_{tag_name}", len(f_ch["msgs"]) == 34, (tag_name, len(f_ch["msgs"])))
        # 切换至 ACROS (MODE 14)：必须重新解压且触发 34 条邮箱重绘
        f3 = m_img.dispatch_frame(mode=14, context=0x21, commit=True, nvram_switch=0,
                                  exp_values=("500", "1.4", "1600"), preserve_state=True)
        m_img.render_mailbox_frame(f3["msgs"])
        ac_ok = bytes(m_img.uc.mem_read(classic.S2_DECOMP_BUF_VA, 0x800)) == assets.render_vintage_film_bitmap(14, film_count=film_count, extra_keys=extra_keys)
        check("s3_cache_frame3_switch_film",
              ac_ok and len(f3["msgs"]) == 34
              and struct.unpack("<I", m_img.uc.mem_read(classic.S2_LAST_TAG_VA, 4))[0] == ac_slot + 1
              and f3["item0"] == (classic.FIRST_CLASSIC_GLYPH + ac_slot, 0, 0),
              (ac_ok, len(f3["msgs"]), f3["last_tag"], f3["item0"]))
        if mode == "vintage":
            f4 = m_img.dispatch_frame(mode=14, context=0x21, commit=False, nvram_switch=1, preserve_state=True)
            check("s3_cache_frame4_toggle_back_native",
                  f4["fallbacks"] == [("photo", 0, 0, 0)] and f4["enq_cnt"] == 0, f4)

    # 3. 录像 / 回放 / 菜单 / 非 P/S/A/M / 空上下文 安全回退验证
    for mid in (0, 14, 15, 19, 20, 21, 22, 23, 24, 255):
        r_vid = m_img.dispatch_frame(mode=mid, context=0x21, ui_state=0, setting_1da=0x20)
        check("video_untouched", r_vid["fallbacks"] == [("alt", 0, 0, 0)] and r_vid["enq_cnt"] == 0, (mid, r_vid))
        for st in (1, 2, 5, 6):
            r_ui = m_img.dispatch_frame(mode=mid, context=0x21, ui_state=st, setting_1da=0)
            check("ui_state_untouched", r_ui["enq_cnt"] == 0 and all(ev[1:] == (0, 0, 0) for ev in r_ui["fallbacks"]),
                  (mid, st, r_ui))
        for bad_ctx in (0x00, 0x20, 0x25, 0x2C, 0xFF):
            r_ctx = m_img.dispatch_frame(mode=mid, context=bad_ctx, ui_state=0, setting_1da=0)
            check("non_psam_untouched", r_ctx["fallbacks"] == [("photo", 0, 0, 0)] and r_ctx["enq_cnt"] == 0,
                  (mid, bad_ctx, r_ctx))
        r_null = m_img.dispatch_frame(mode=mid, context=0x21, ui_state=0, setting_1da=0, null_ctx=True)
        check("null_ctx_safe", r_null["fallbacks"] == [("photo", 0, 0, 0)] and r_null["enq_cnt"] == 0, (mid, r_null))

    # 4. 早期仅映射 seg0 测试：原厂 479 个字模像素零差分 + 三个查找点全寄存器/CPSR 保护
    early_base = ClassicLcdMachine(baseline, early_seg0_only=True)
    early_img = ClassicLcdMachine(image, early_seg0_only=True)
    for glyph in range(0x1DF):
        for tokens, pt, fill in (((glyph,), (30, 102), 0xFF), ((0x1001, glyph), (0, 0), 0x00)):
            b_res = early_base.render_glyphs(tokens, pt[0], pt[1], fill=fill)
            i_res = early_img.render_glyphs(tokens, pt[0], pt[1], fill=fill)
            check("early_seg0_stock_pixels", b_res == i_res, (hex(glyph), tokens, pt))

    exp_first = classic.first_exposure_glyph(film_count)
    last_gid = (
        classic.DIAG_SPECS[-1][2]
        if mode == "diag"
        else (exp_first + len(assets.EXPOSURE_FONT_SPECS) - 1)
    )
    probe_glyphs = (0, 0x9F, 0x1DD, 0x1DE, 0x1DF, 0x1E5, exp_first, last_gid, last_gid + 1, 0x1001, 0xFFFF)
    for site, src_reg in classic.LOOKUPS:
        for glyph in probe_glyphs:
            for cpsr in (0xA8000013, 0xF8000013):
                machine = m_img if mode != "diag" and classic.FIRST_CLASSIC_GLYPH <= glyph <= last_gid else early_img
                uc = machine.uc
                for i, reg in enumerate(REGS):
                    uc.reg_write(reg, 0x33330000 + i * 0x101)
                uc.reg_write(UC_ARM_REG_R11, STACK)
                uc.reg_write(REGS[src_reg], glyph)
                uc.reg_write(UC_ARM_REG_SP, STACK - 0x90)
                uc.reg_write(UC_ARM_REG_LR, 0x12345678)
                uc.reg_write(UC_ARM_REG_CPSR, cpsr)
                uc.mem_write(STACK - 0x30, struct.pack("<I", TABLE_VA))
                preserved = [(reg, uc.reg_read(reg)) for reg in (*REGS, UC_ARM_REG_SP, UC_ARM_REG_LR) if reg != UC_ARM_REG_R4]
                machine.stop_at = site + 4
                uc.emu_start(site, site + 4, count=5_000_000)
                ok_regs = (uc.reg_read(UC_ARM_REG_PC) == site + 4
                           and all(uc.reg_read(reg) == val for reg, val in preserved)
                           and uc.reg_read(UC_ARM_REG_CPSR) == cpsr)
                check("lookup_reg_cpsr_preserve", ok_regs, (hex(site), hex(glyph), hex(cpsr)))

    if preview_out and preview_grids and not failures:
        save_preview_sheet(preview_grids, preview_out, cols=4 if mode == "diag" else 6)

    # 5. 突变自检（确保验证器能捕获每一类关键损坏）
    mutation_results: dict[str, bool] = {}
    if run_mutations and not failures:
        def expect_fail(name: str, mut_buf: bytearray) -> None:
            r = verify(
                stock, baseline, bytes(mut_buf),
                mode=mode, film_count=film_count, extra_keys=extra_keys, preview_out=None, run_mutations=False,
            )
            rejected = not r["checks_passed"]
            mutation_results[name] = rejected
            check("mutation_rejected", rejected, f"突变 {name} 未被拒绝！")

        desc_base = classic.SEG0_TAIL_START
        off_128 = None
        for idx in range(32):
            w, h, _r, p = struct.unpack_from("<BBHI", image, desc_base + idx * 8)
            if (w, h) == (128, 128):
                off_128 = (desc_base + idx * 8, p)
                break
        assert off_128 is not None
        hook_va = _decode_bl_target(image, classic.DISPATCH_CALL_VA)

        if mode == "diag":
            m1 = bytearray(image)
            m1[off_128[1] : off_128[1] + 2048] = bytes(2048)
            expect_fail("zero_128x128_bitmap", m1)
        else:
            # 突变 1: 篡改 Entry2 中第一张胶片的 LZ77 压缩流字节
            bitmap_lookup_va = _decode_bl_target(image, 0x00CE38E0)
            prepare_calls = [
                va for va in range(bitmap_lookup_va, bitmap_lookup_va + 80, 4)
                if (struct.unpack_from("<I", image, va)[0] & 0x0F000000) == 0x0B000000
            ]
            assert len(prepare_calls) == 1, "未定位唯一的消费者解压调用"
            prepare_va = _decode_bl_target(image, prepare_calls[0])
            ptr_tbl_cands = _find_movw_movt(image, prepare_va, prepare_va + 224, 6, 0x00782800, 0x0078FFC0)
            assert ptr_tbl_cands, "未在消费者解压桩中定位到 Entry2 压缩表指针"
            ptr_tbl_va = ptr_tbl_cands[0]
            first_lz_va = struct.unpack_from("<I", image, ptr_tbl_va)[0]
            m1 = bytearray(image)
            m1[first_lz_va + 2] ^= 0x55
            expect_fail("corrupt_lz_stream", m1)

            # 突变 6: 篡改 mode_to_slot[22] 使 RA 误落到 ACROS+R (MODE 15) 的槽位
            mode_map_cands = _find_movw_movt(image, hook_va, hook_va + 160, 3, 0x01BAA800, 0x01BAB5C0)
            assert mode_map_cands, "未在 S2 调度桩中定位到 mode_to_slot 表"
            mode_map_va = mode_map_cands[0]
            m6 = bytearray(image)
            m6[mode_map_va + 22] = m6[mode_map_va + 15]
            expect_fail("alias_ra_to_acros_r", m6)

        # 突变 2: 回滚高度上界 0x00CE3834 为 0x1DD
        m2 = bytearray(image)
        struct.pack_into("<I", m2, 0x00CE3834, 0xE300C1DD)
        expect_fail("rollback_height_bound", m2)

        # 突变 3: 篡改 128x128 描述符宽度为 127
        m3 = bytearray(image)
        m3[off_128[0]] = 127
        expect_fail("corrupt_128_width", m3)

        # 突变 4: 篡改调度钩子在非命中路径破坏 r2
        m4 = bytearray(image)
        struct.pack_into("<I", m4, hook_va, 0xE3A0207F)  # mov r2, #0x7f
        expect_fail("clobber_r2_on_fallback", m4)

        # 突变 5: 破坏 Stage-B LZ77 空洞 0x00E78EC0
        m5 = bytearray(image)
        m5[0x00E78EC0] = 0xFF
        expect_fail("dirty_fastboot_stage_b_cave", m5)

    return {
        "checks_passed": not failures,
        "mode": mode,
        "film_count": film_count if mode != "diag" else 4,
        "image_sha256": hashlib.sha256(image).hexdigest(),
        "baseline_sha256": hashlib.sha256(baseline).hexdigest(),
        "entry2_end_va": hex(e2_img_end),
        "counts": counts,
        "mutations_rejected": mutation_results,
        "failures": failures,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stock", type=Path, required=True)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--image", type=Path, required=True)
    parser.add_argument("--mode", choices=classic.CLASSIC_MODES, default="vintage")
    parser.add_argument("--film-count", type=int, choices=assets.VINTAGE_FILM_COUNTS, default=22)
    parser.add_argument("--extra-keys", default=None, help="自订胶片组合键，逗号分隔（如 FC,P4,LC,HN,PF）")
    parser.add_argument("--preview", type=Path, default=None)
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--no-mutations", action="store_true")
    args = parser.parse_args()

    result = verify(
        args.stock.read_bytes(),
        args.baseline.read_bytes(),
        args.image.read_bytes(),
        mode=args.mode,
        film_count=args.film_count,
        extra_keys=tuple(args.extra_keys.split(",")) if args.extra_keys else None,
        preview_out=args.preview,
        run_mutations=not args.no_mutations,
    )
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    summary = {k: v for k, v in result.items() if k != "failures"}
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    for f in result["failures"][:12]:
        print("FAIL:", f)
    if result["failures"]:
        raise SystemExit(f"FAIL: {len(result['failures'])} checks failed")


if __name__ == "__main__":
    main()
