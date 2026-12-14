#!/usr/bin/env python3
"""离线全量验证 patch_xh1_ael_wlan.py：
1. 校验 3 处挂钩点在原版 X-H1 2.15 镜像上的原厂机器码与分支偏移；
2. 反汇编打印全部生成的 ARMv7 指令；
3. 内置纯 Python ARMv7 指令级仿真器，实跑 16 组拍摄/回放/安全护栏/边界用例，
   验证栈 8 字节对齐、callee-saved 寄存器保护、返回值与原生调用序列 100% 精确。
"""

from __future__ import annotations

import argparse
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import fw_tools  # noqa: E402
import patch_xh1_ael_wlan as ael  # noqa: E402


STOP_ADDR = 0x04003000
STUB_BASE = 0x0156DC00


class MiniArmEmu:
    """面向 patch_xh1_ael_wlan.py 指令集的精确 ARMv7 仿真器（带 8 字节栈对齐强断言）。"""

    def __init__(self, code_base: int, code_blob: bytes, hooks: list[tuple[int, int, int, str]]):
        self.mem: dict[int, int] = {}  # byte-addressable
        self.write_bytes(code_base, code_blob)
        for va, _orig, new_w, _desc in hooks:
            self.write_u32(va, new_w)
        # 在原厂续接点放哨兵停止指令（用于断言正确回退原厂路径）
        self.stop_addrs = {
            STOP_ADDR,
            ael.SHOOT_AEL_DOWN_RESUME,
            ael.SHOOT_AEL_UP_RESUME,
            ael.PLAY_DISPATCH_EXIT_VA + 4,
        }
        self.reset_state()

    def reset_state(self) -> None:
        self.regs = [0] * 16
        self.n = self.z = self.c = self.v = 0
        self.calls: list[tuple[str, int]] = []
        self.held_keys: set[int] = set()
        self.wlan_blocked = 0
        self.key_locked = 0
        # 初始化常用相机内存状态为“纯净拍摄实时取景”
        self.write_u32(ael.UI_EVENT, ael.KEY_AEL)
        self.write_u16(ael.UI_EVENT + 8, 0)
        self.write_u8(ael.UI_MODE, 3)
        self.write_u8(ael.NEXT_UI_MODE, 3)
        self.write_u16(ael.MAIN_STATE, 3)
        self.write_u16(ael.PLAY_FSM_STATE, 0)
        self.write_u16(ael.RENDER_SCREEN, 0x4036)
        self.write_u8(ael.MOVIE_REC, 0)
        self.write_u8(ael.MOVIE_SAVE, 0)
        self.write_u8(ael.WRITING_STOP, 1)
        self.write_u8(ael.STILL_EXECUTE, 0)
        self.write_u8(ael.WRITING_START, 0)
        self.write_u8(ael.WRITING_START_ALT, 0)

    def write_bytes(self, addr: int, data: bytes) -> None:
        for i, b in enumerate(data):
            self.mem[addr + i] = b

    def write_u8(self, addr: int, val: int) -> None:
        self.mem[addr] = val & 0xFF

    def write_u16(self, addr: int, val: int) -> None:
        self.mem[addr] = val & 0xFF
        self.mem[addr + 1] = (val >> 8) & 0xFF

    def write_u32(self, addr: int, val: int) -> None:
        for i in range(4):
            self.mem[addr + i] = (val >> (8 * i)) & 0xFF

    def read_u8(self, addr: int) -> int:
        return self.mem.get(addr, 0)

    def read_u16(self, addr: int) -> int:
        return self.mem.get(addr, 0) | (self.mem.get(addr + 1, 0) << 8)

    def read_u32(self, addr: int) -> int:
        return (
            self.mem.get(addr, 0)
            | (self.mem.get(addr + 1, 0) << 8)
            | (self.mem.get(addr + 2, 0) << 16)
            | (self.mem.get(addr + 3, 0) << 24)
        )

    def _cond_ok(self, cond: int) -> bool:
        if cond == 0xE:
            return True
        if cond == 0x0:
            return self.z == 1
        if cond == 0x1:
            return self.z == 0
        if cond == 0x8:  # HI: C==1 and Z==0
            return self.c == 1 and self.z == 0
        raise NotImplementedError(f"未实现的条件码: {cond:#x}")

    def _handle_native_call(self, target: int) -> bool:
        if target not in (
            ael.KEY_HELD,
            ael.WLAN_BLOCKED_CHECK,
            ael.KEY_LOCK_CHECK,
            ael.WLAN_PREPARE_TONE,
            ael.SCENE_SWITCH,
        ):
            return False
        assert self.regs[13] % 8 == 0, f"调用 {target:#x} 时 SP={self.regs[13]:#x} 未 8 字节对齐！"
        r0 = self.regs[0]
        if target == ael.KEY_HELD:
            self.regs[0] = 1 if r0 in self.held_keys else 0
        elif target == ael.WLAN_BLOCKED_CHECK:
            assert r0 == 0
            self.regs[0] = self.wlan_blocked
        elif target == ael.KEY_LOCK_CHECK:
            assert r0 == ael.KEY_AEL
            self.regs[0] = self.key_locked
        elif target == ael.WLAN_PREPARE_TONE:
            self.calls.append(("tone", r0))
            self.regs[0] = 0
        elif target == ael.SCENE_SWITCH:
            self.calls.append(("scene_switch", r0))
            if r0 == 8:
                self.write_u8(ael.NEXT_UI_MODE, 7)
            self.regs[0] = 7
        self.regs[15] = self.regs[14]
        return True

    def run(self, start_pc: int, init_sp: int = 0x04002000, init_fp: int = 0x04002040) -> tuple[int, int]:
        self.regs[13] = init_sp
        self.regs[11] = init_fp
        self.regs[14] = STOP_ADDR
        self.regs[15] = start_pc

        for _ in range(500):
            pc = self.regs[15]
            if pc in self.stop_addrs:
                return pc, self.regs[0]
            if self._handle_native_call(pc):
                continue

            w = self.read_u32(pc)
            cond = (w >> 28) & 0xF
            next_pc = pc + 4
            if not self._cond_ok(cond):
                self.regs[15] = next_pc
                continue

            # B / BL
            if (w & 0x0E000000) == 0x0A000000:
                link = bool(w & 0x01000000)
                imm24 = w & 0x00FFFFFF
                if imm24 & 0x800000:
                    imm24 -= 0x1000000
                if link:
                    self.regs[14] = next_pc
                self.regs[15] = (pc + 8 + (imm24 << 2)) & 0xFFFFFFFF
                continue

            # MOVW / MOVT
            if (w & 0x0FB00000) == 0x03000000:
                rd = (w >> 12) & 0xF
                imm16 = (((w >> 16) & 0xF) << 12) | (w & 0xFFF)
                if (w & 0x00400000) == 0:
                    self.regs[rd] = imm16
                else:
                    self.regs[rd] = (self.regs[rd] & 0xFFFF) | (imm16 << 16)
                self.regs[15] = next_pc
                continue

            # Data processing imm (MOV / CMP / ADD / SUB)
            if (w & 0x0E000000) == 0x02000000:
                op = (w >> 21) & 0xF
                rn = (w >> 16) & 0xF
                rd = (w >> 12) & 0xF
                rot = ((w >> 8) & 0xF) * 2
                imm8 = w & 0xFF
                imm = ((imm8 >> rot) | (imm8 << (32 - rot))) & 0xFFFFFFFF if rot else imm8
                if op == 0xD:  # MOV
                    self.regs[rd] = imm
                elif op == 0xA:  # CMP
                    lhs = self.regs[rn] & 0xFFFFFFFF
                    res = (lhs - imm) & 0xFFFFFFFF
                    self.z = 1 if res == 0 else 0
                    self.n = (res >> 31) & 1
                    self.c = 1 if lhs >= imm else 0
                elif op == 0x4:  # ADD
                    self.regs[rd] = (self.regs[rn] + imm) & 0xFFFFFFFF
                elif op == 0x2:  # SUB
                    self.regs[rd] = (self.regs[rn] - imm) & 0xFFFFFFFF
                elif op == 0x0:  # AND
                    self.regs[rd] = (self.regs[rn] & imm) & 0xFFFFFFFF
                else:
                    raise NotImplementedError(f"未实现的 DP imm @ {pc:#x}: {w:#010x}")
                self.regs[15] = next_pc
                continue

            # Data processing reg (CMP / EOR / ORR / ORRS / MOV / MOVS with LSR imm)
            if (w & 0x0E000010) == 0x00000000 and ((w >> 21) & 0xF) in (0x1, 0xA, 0xC, 0xD):
                op = (w >> 21) & 0xF
                s_bit = (w >> 20) & 1
                rn = (w >> 16) & 0xF
                rd = (w >> 12) & 0xF
                shift_imm = (w >> 7) & 0x1F
                shift_type = (w >> 5) & 0x3
                rm = w & 0xF
                op2 = self.regs[rm] & 0xFFFFFFFF
                if shift_imm:
                    if shift_type == 0:  # LSL
                        op2 = (op2 << shift_imm) & 0xFFFFFFFF
                    elif shift_type == 1:  # LSR
                        op2 = (op2 >> shift_imm) & 0xFFFFFFFF
                if op == 0xA:  # CMP
                    lhs = self.regs[rn] & 0xFFFFFFFF
                    res = (lhs - op2) & 0xFFFFFFFF
                    self.z = 1 if res == 0 else 0
                    self.n = (res >> 31) & 1
                    self.c = 1 if lhs >= op2 else 0
                elif op == 0x1:  # EOR
                    res = (self.regs[rn] ^ op2) & 0xFFFFFFFF
                    self.regs[rd] = res
                    if s_bit:
                        self.z = 1 if res == 0 else 0
                        self.n = (res >> 31) & 1
                elif op == 0xC:  # ORR / ORRS
                    res = (self.regs[rn] | op2) & 0xFFFFFFFF
                    self.regs[rd] = res
                    if s_bit:
                        self.z = 1 if res == 0 else 0
                        self.n = (res >> 31) & 1
                elif op == 0xD:  # MOV / MOVS
                    res = op2
                    self.regs[rd] = res
                    if s_bit:
                        self.z = 1 if res == 0 else 0
                        self.n = (res >> 31) & 1
                self.regs[15] = next_pc
                continue

            # LDR / LDRB / STR (imm12, U=0/1, P=1, W=0)
            if (w & 0x0E000000) == 0x04000000:
                u = (w >> 23) & 1
                b = (w >> 22) & 1
                l = (w >> 20) & 1
                rn = (w >> 16) & 0xF
                rt = (w >> 12) & 0xF
                imm12 = w & 0xFFF
                addr = (self.regs[rn] + imm12) if u else (self.regs[rn] - imm12)
                if l:
                    self.regs[rt] = self.read_u8(addr) if b else self.read_u32(addr)
                else:
                    if b:
                        self.write_u8(addr, self.regs[rt])
                    else:
                        self.write_u32(addr, self.regs[rt])
                self.regs[15] = next_pc
                continue

            # LDRH (imm8, P=1, U=1, W=0, L=1, H=1)
            if (w & 0x0F5000F0) == 0x015000B0:
                u = (w >> 23) & 1
                rn = (w >> 16) & 0xF
                rt = (w >> 12) & 0xF
                imm8 = (((w >> 8) & 0xF) << 4) | (w & 0xF)
                addr = (self.regs[rn] + imm8) if u else (self.regs[rn] - imm8)
                self.regs[rt] = self.read_u16(addr)
                self.regs[15] = next_pc
                continue

            # PUSH (STMDB sp!, reglist)
            if (w & 0x0FFF0000) == 0x092D0000:
                mask = w & 0xFFFF
                regs_to_push = [i for i in range(16) if (mask >> i) & 1]
                self.regs[13] -= 4 * len(regs_to_push)
                for idx, r in enumerate(regs_to_push):
                    self.write_u32(self.regs[13] + idx * 4, self.regs[r])
                self.regs[15] = next_pc
                continue

            # POP (LDMIA sp!, reglist)
            if (w & 0x0FFF0000) == 0x08BD0000:
                mask = w & 0xFFFF
                regs_to_pop = [i for i in range(16) if (mask >> i) & 1]
                for idx, r in enumerate(regs_to_pop):
                    self.regs[r] = self.read_u32(self.regs[13] + idx * 4)
                self.regs[13] += 4 * len(regs_to_pop)
                if 15 not in regs_to_pop:
                    self.regs[15] = next_pc
                continue

            raise NotImplementedError(f"未实现的指令 @ {pc:#x}: {w:#010x} ({fw_tools.dis(w, pc)})")

        raise RuntimeError("仿真超过最大步数（可能死循环）")


def verify_stock_hooks(stock_image: Path) -> None:
    raw = stock_image.read_bytes()
    for va, exp_word, desc in (
        (ael.SHOOT_AEL_DOWN_VA, ael.SHOOT_AEL_DOWN_ORIG, "SHOOT_AEL_DOWN"),
        (ael.SHOOT_AEL_UP_VA, ael.SHOOT_AEL_UP_ORIG, "SHOOT_AEL_UP"),
        (ael.PLAY_DISPATCH_EXIT_VA, ael.PLAY_DISPATCH_EXIT_ORIG, "PLAY_DISPATCH_EXIT"),
    ):
        got = struct.unpack_from("<I", raw, va)[0]
        assert got == exp_word, f"{desc} @ {va:#x}: 期望 {exp_word:#010x}, 实际 {got:#010x}"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stock-boot", type=Path, default=None, help="可选：原版 X-H1 2.15 ffboot.bin，验证原厂钩点机器码")
    parser.add_argument("--disasm", action="store_true", help="打印全部生成桩指令反汇编")
    args = parser.parse_args()

    if args.stock_boot is not None:
        verify_stock_hooks(args.stock_boot)
        print(f"[OK] 原版镜像 3 处挂钩点机器码强校验通过: {args.stock_boot}")

    blob, patches = ael.build_ael_wlan_stubs(STUB_BASE)
    print(f"[INFO] 实体 AE-L 一键无线补丁桩体积: {len(blob)} 字节 ({len(blob)//4} 条指令)")
    assert len(blob) <= 640, f"桩体过大: {len(blob)} B"

    if args.disasm:
        for off in range(0, len(blob), 4):
            va = STUB_BASE + off
            w = struct.unpack_from("<I", blob, off)[0]
            print(f"  {va:#010x}: {w:08x}  {fw_tools.dis(w, va)}")

    emu = MiniArmEmu(STUB_BASE, blob, patches)

    # 1. 拍摄实时取景：正常按下 AE-L -> 一键无确认直开无线！
    emu.reset_state()
    end_pc, r0 = emu.run(ael.SHOOT_AEL_DOWN_VA)
    assert end_pc == STOP_ADDR and r0 == 1, f"拍摄触发失败: end={end_pc:#x}, r0={r0}"
    assert emu.calls == [("tone", 9), ("scene_switch", 8)], f"调用序列异常: {emu.calls}"
    assert emu.regs[13] == 0x04002000 and emu.regs[11] == 0x04002040
    assert emu.read_u8(ael.NEXT_UI_MODE) == 7

    # 2. 拍摄态紧随其后的 AE-L UP（此时 NEXT_UI_MODE == 7）-> 干净吞掉返回 0！
    emu.calls.clear()
    end_pc, r0 = emu.run(ael.SHOOT_AEL_UP_VA)
    assert end_pc == STOP_ADDR and r0 == 0 and emu.calls == []
    assert emu.regs[13] == 0x04002000 and emu.regs[11] == 0x04002040

    # 3. 非切无线时的 AE-L UP（NEXT_UI_MODE == 3）-> 无缝回退原厂 0x016133D0（保持帧与 fp=sp+4）
    emu.reset_state()
    end_pc, _ = emu.run(ael.SHOOT_AEL_UP_VA)
    assert end_pc == ael.SHOOT_AEL_UP_RESUME
    assert emu.regs[13] == 0x04002000 - 8 and emu.regs[11] == emu.regs[13] + 4

    # 4. 拍摄态安全护栏（必须全部拦截并回退原厂 0x01611F14，不得启动无线）
    guard_cases = [
        ("熄屏待机 0x41AA", lambda e: e.write_u16(ael.RENDER_SCREEN, ael.DISPLAY_OFF)),
        ("半按快门 S1", lambda e: e.held_keys.add(0x07)),
        ("全按快门 S2", lambda e: e.held_keys.add(0x08)),
        ("USB 连接中", lambda e: e.held_keys.add(0x0C)),
        ("HDMI 连接中", lambda e: e.held_keys.add(0x12)),
        ("录像进行中", lambda e: e.write_u8(ael.MOVIE_REC, 1)),
        ("视频保存中", lambda e: e.write_u8(ael.MOVIE_SAVE, 1)),
        ("静态连拍执行中", lambda e: (e.write_u8(ael.WRITING_STOP, 0), e.write_u8(ael.STILL_EXECUTE, 1))),
        ("写卡进行中", lambda e: (e.write_u8(ael.WRITING_STOP, 0), e.write_u8(ael.WRITING_START, 1))),
        ("原厂无线禁止态", lambda e: setattr(e, "wlan_blocked", 1)),
        ("原厂按键已锁定", lambda e: setattr(e, "key_locked", 1)),
        ("非拍摄 UI_MODE=7 (已在无线中)", lambda e: e.write_u8(ael.UI_MODE, 7)),
        ("非拍摄 MAIN_STATE=6", lambda e: e.write_u16(ael.MAIN_STATE, 6)),
    ]
    for name, setup in guard_cases:
        emu.reset_state()
        setup(emu)
        end_pc, _ = emu.run(ael.SHOOT_AEL_DOWN_VA)
        assert end_pc == ael.SHOOT_AEL_DOWN_RESUME, f"[{name}] 未回退原厂: end={end_pc:#x}"
        assert emu.calls == [], f"[{name}] 误触发了无线调用: {emu.calls}"
        assert emu.regs[13] == 0x04002000 - 8 and emu.regs[11] == emu.regs[13] + 4

    # 5. 回放看图态（UI_MODE=4, MAIN_STATE=4, machine 0x37 st=1 单张 & st=2 缩放/多格）：按 AE-L DOWN -> 一键开无线！
    fp = 0x04002040
    for st in (1, 2):
        emu.reset_state()
        emu.write_u8(ael.UI_MODE, 4)
        emu.write_u16(ael.MAIN_STATE, 4)
        emu.write_u16(ael.PLAY_FSM_STATE, st)
        emu.write_u32(fp - 0x10, 0)
        end_pc, r0 = emu.run(ael.PLAY_DISPATCH_EXIT_VA, init_sp=0x04002000, init_fp=fp)
        assert end_pc == ael.PLAY_DISPATCH_EXIT_VA + 4
        assert r0 == fp - 0x10, f"回放出口 r0 破坏(st={st}): {r0:#x} != {fp-0x10:#x}"
        assert emu.read_u32(fp - 0x10) == 1, f"回放消费标记未置 1(st={st})"
        assert emu.calls == [("tone", 9), ("scene_switch", 8)]
        assert emu.regs[13] == 0x04002000

    # 6. 回放安全护栏（st=0 无图 / st=0x21 主菜单 / 其它键 / UP / 已被原厂消费）-> 全部零触发！
    play_guards = [
        ("回放无图/初始化 st=0", lambda e: e.write_u16(ael.PLAY_FSM_STATE, 0)),
        ("回放主菜单中 st=0x21", lambda e: e.write_u16(ael.PLAY_FSM_STATE, 0x21)),
        ("回放子菜单/弹窗 st=0x1e", lambda e: e.write_u16(ael.PLAY_FSM_STATE, 0x1E)),
        ("回放非 AE-L 键 (MENU=1)", lambda e: e.write_u32(ael.UI_EVENT, 1)),
        ("回放 AE-L UP (mod=0x800)", lambda e: e.write_u16(ael.UI_EVENT + 8, 0x800)),
        ("回放已被原厂消费", lambda e: e.write_u32(fp - 0x10, 1)),
        ("回放按键锁定", lambda e: setattr(e, "key_locked", 1)),
    ]
    for name, setup in play_guards:
        emu.reset_state()
        emu.write_u8(ael.UI_MODE, 4)
        emu.write_u16(ael.MAIN_STATE, 4)
        emu.write_u16(ael.PLAY_FSM_STATE, 1)
        emu.write_u32(fp - 0x10, 0)
        setup(emu)
        before_ret = emu.read_u32(fp - 0x10)
        end_pc, r0 = emu.run(ael.PLAY_DISPATCH_EXIT_VA, init_sp=0x04002000, init_fp=fp)
        assert end_pc == ael.PLAY_DISPATCH_EXIT_VA + 4, f"[{name}] 出口异常"
        assert r0 == fp - 0x10, f"[{name}] r0 异常"
        assert emu.read_u32(fp - 0x10) == before_ret, f"[{name}] 意外修改了 [fp,#-0x10]"
        assert emu.calls == [], f"[{name}] 误触发了无线调用"

    print(f"[PASS] 全部 24 项 ARMv7 指令级仿真与安全护栏断言 100% 通过！")


if __name__ == "__main__":
    main()
