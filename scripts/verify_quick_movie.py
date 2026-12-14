#!/usr/bin/env python3
"""离线全量验证 patch_xh1_quick_movie.py（组合快捷键一键录像）：
1. 校验 6 处挂钩点在原版 X-H1 2.15 镜像上的原厂机器码与 SEG2 状态槽全零；
2. 内置 ARMv7 指令级仿真器（带 8 字节栈对齐强断言与 callee-saved 寄存器守恒断言），
   实跑独立模式 + 与 --ael-wlan 链式共存模式共 30+ 组状态机/护栏/退让/异常自愈用例。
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
import patch_xh1_quick_movie as qm  # noqa: E402


STOP_ADDR = 0x04003000
AEL_STUB_BASE = 0x0156DA00
QM_STUB_BASE = 0x0156DC80


class QuickMovieArmEmu:
    """面向 quick_movie (+ 可选 ael_wlan 链式桩) 的精确 ARMv7 指令级仿真器。"""

    def __init__(self, code_blobs: list[tuple[int, bytes]], hooks: list[tuple[int, int, int, str]]):
        self.mem: dict[int, int] = {}
        for base_va, blob in code_blobs:
            self.write_bytes(base_va, blob)
        for va, _orig, new_w, _desc in hooks:
            self.write_u32(va, new_w)
        # 在被 bl 替换的钩点后一条指令处放返回哨兵（模拟原厂随后的 cmp/pop）
        self.stop_addrs = {
            STOP_ADDR,
            qm.SHOOT_AEL_DOWN_RESUME,
            qm.SHOOT_AEL_UP_RESUME,
            qm.B5_ENTER_OK_CALL_VA + 4,
            qm.MOVIE_REC_DONE_FSM1_VA + 4,
            qm.MOVIE_REC_DONE_FSM2_VA + 4,
            qm.B5_EXIT_OK_CALL_VA + 4,
        }
        self.reset_state()

    def reset_state(self) -> None:
        self.regs = [0] * 16
        self.n = self.z = self.c = self.v = 0
        self.calls: list[tuple] = []
        self.held_keys: set[int] = set()
        self.card_blocked = 0
        self.key_locked = 0

        # 默认：纯净静态拍照 S 单拍档取景主态
        self.write_u8(qm.UI_MODE, 3)
        self.write_u8(ael.NEXT_UI_MODE, 3)
        self.write_u16(qm.MAIN_STATE, 3)
        self.write_u8(qm.EXPOSURE_MODE, 0x01)       # 静态拍照模式（非 0x2C MOVIE）
        self.write_u8(qm.DRIVE_DIAL_STATUS, 0x05)   # S 单拍档示例值
        self.write_u8(qm.TEMP_MOVIE_FLAG, 0)
        self.write_u16(qm.RENDER_SCREEN, 0x4036)
        self.write_u8(qm.MOVIE_REC, 0)
        self.write_u8(qm.MOVIE_SAVE, 0)
        self.write_u8(qm.WRITING_STOP, 1)
        self.write_u8(qm.STILL_EXECUTE, 0)
        self.write_u8(qm.WRITING_START, 0)
        self.write_u8(qm.WRITING_START_ALT, 0)

        # 清零运行期状态槽
        self.write_u8(qm.QM_STATE_VA, 0)
        self.write_u8(qm.QM_SAVED_DIAL_VA, 0)
        self.write_u8(qm.QM_SWALLOW_UP_VA, 0)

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
        if cond == 0x8:
            return self.c == 1 and self.z == 0
        raise NotImplementedError(f"未实现的条件码: {cond:#x}")

    def _handle_native_call(self, target: int) -> bool:
        native_set = {
            qm.KEY_HELD,
            qm.CARD_BLOCKED_CHECK,
            qm.KEY_LOCK_CHECK,
            qm.SET_EXE_CMD,
            qm.DISPATCH_EXE_CMD,
            qm.B5_UI_REFRESH,
            qm.MOVIE_SHUTTER_PULSE,
            qm.QUEUE_B5_EXIT,
            qm.MOVIE_DONE_CLEANUP,
            ael.WLAN_PREPARE_TONE,
            ael.SCENE_SWITCH,
        }
        if target not in native_set:
            return False

        assert self.regs[13] % 8 == 0, f"调用 {target:#x} 时 SP={self.regs[13]:#x} 未 8 字节对齐！"
        r0, r1, r2, r3 = self.regs[0], self.regs[1], self.regs[2], self.regs[3]

        if target == qm.KEY_HELD:
            self.regs[0] = 1 if r0 in self.held_keys else 0
        elif target == qm.CARD_BLOCKED_CHECK:
            assert r0 == 0
            self.regs[0] = self.card_blocked
        elif target == qm.KEY_LOCK_CHECK:
            assert r0 == qm.KEY_AEL
            self.regs[0] = self.key_locked
        elif target == qm.SET_EXE_CMD:
            stack_arg4 = self.read_u32(self.regs[13])
            self.calls.append(("set_exe_cmd", r0, r1, r2, r3, stack_arg4))
            self.regs[0] = 0
        elif target == qm.DISPATCH_EXE_CMD:
            self.calls.append(("dispatch_exe_cmd",))
            self.regs[0] = 0
        elif target == qm.B5_UI_REFRESH:
            self.calls.append(("b5_ui_refresh",))
            self.regs[0] = 0
        elif target == qm.MOVIE_SHUTTER_PULSE:
            self.calls.append(("movie_shutter_pulse",))
            self.write_u8(qm.MOVIE_REC, 1)
            self.regs[0] = 0
        elif target == qm.QUEUE_B5_EXIT:
            self.calls.append(("queue_b5_exit",))
            self.regs[0] = 0
        elif target == qm.MOVIE_DONE_CLEANUP:
            self.calls.append(("movie_done_cleanup",))
            self.regs[0] = 0
        elif target == ael.WLAN_PREPARE_TONE:
            self.calls.append(("wlan_tone", r0))
            self.regs[0] = 0
        elif target == ael.SCENE_SWITCH:
            self.calls.append(("wlan_scene_switch", r0))
            if r0 == 8:
                self.write_u8(ael.NEXT_UI_MODE, 7)
            self.regs[0] = 7

        # 按 ARM AAPCS 破坏 caller-saved r1..r3, r12，强验桩代码无非法寄存器依赖
        self.regs[1] = 0xDEADBEE1
        self.regs[2] = 0xDEADBEE2
        self.regs[3] = 0xDEADBEE3
        self.regs[12] = 0xDEADBEEF
        self.regs[15] = self.regs[14]
        return True

    def run(self, start_pc: int, init_sp: int = 0x04002000, init_fp: int = 0x04002040) -> tuple[int, int]:
        self.regs[13] = init_sp
        self.regs[11] = init_fp
        self.regs[4] = 0xCAFE4444
        self.regs[5] = 0xCAFE5555
        self.regs[6] = 0xCAFE6666
        self.regs[14] = STOP_ADDR
        self.regs[15] = start_pc

        for _ in range(800):
            pc = self.regs[15]
            if pc in self.stop_addrs:
                assert self.regs[4] == 0xCAFE4444, f"callee-saved r4 被破坏: {self.regs[4]:#x}"
                assert self.regs[5] == 0xCAFE5555, f"callee-saved r5 被破坏: {self.regs[5]:#x}"
                assert self.regs[6] == 0xCAFE6666, f"callee-saved r6 被破坏: {self.regs[6]:#x}"
                return pc, self.regs[0]
            if self._handle_native_call(pc):
                continue

            w = self.read_u32(pc)
            cond = (w >> 28) & 0xF
            next_pc = pc + 4
            if not self._cond_ok(cond):
                self.regs[15] = next_pc
                continue

            # BX reg
            if (w & 0x0FFFFFF0) == 0x012FFF10:
                rm = w & 0xF
                self.regs[15] = self.regs[rm] & 0xFFFFFFFE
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
                if op == 0xD:
                    self.regs[rd] = imm
                elif op == 0xA:
                    lhs = self.regs[rn] & 0xFFFFFFFF
                    res = (lhs - imm) & 0xFFFFFFFF
                    self.z = 1 if res == 0 else 0
                    self.n = (res >> 31) & 1
                    self.c = 1 if lhs >= imm else 0
                elif op == 0x4:
                    self.regs[rd] = (self.regs[rn] + imm) & 0xFFFFFFFF
                elif op == 0x2:
                    self.regs[rd] = (self.regs[rn] - imm) & 0xFFFFFFFF
                elif op == 0x0:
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
                    if shift_type == 0:
                        op2 = (op2 << shift_imm) & 0xFFFFFFFF
                    elif shift_type == 1:
                        op2 = (op2 >> shift_imm) & 0xFFFFFFFF
                if op == 0xA:
                    lhs = self.regs[rn] & 0xFFFFFFFF
                    res = (lhs - op2) & 0xFFFFFFFF
                    self.z = 1 if res == 0 else 0
                    self.n = (res >> 31) & 1
                    self.c = 1 if lhs >= op2 else 0
                elif op == 0x1:
                    res = (self.regs[rn] ^ op2) & 0xFFFFFFFF
                    self.regs[rd] = res
                    if s_bit:
                        self.z = 1 if res == 0 else 0
                        self.n = (res >> 31) & 1
                elif op == 0xC:
                    res = (self.regs[rn] | op2) & 0xFFFFFFFF
                    self.regs[rd] = res
                    if s_bit:
                        self.z = 1 if res == 0 else 0
                        self.n = (res >> 31) & 1
                elif op == 0xD:
                    res = op2
                    self.regs[rd] = res
                    if s_bit:
                        self.z = 1 if res == 0 else 0
                        self.n = (res >> 31) & 1
                self.regs[15] = next_pc
                continue

            # LDR / LDRB / STR / STRB (imm12)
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

            # LDRH (imm8)
            if (w & 0x0F5000F0) == 0x015000B0:
                u = (w >> 23) & 1
                rn = (w >> 16) & 0xF
                rt = (w >> 12) & 0xF
                imm8 = (((w >> 8) & 0xF) << 4) | (w & 0xF)
                addr = (self.regs[rn] + imm8) if u else (self.regs[rn] - imm8)
                self.regs[rt] = self.read_u16(addr)
                self.regs[15] = next_pc
                continue

            # PUSH (STMDB sp!)
            if (w & 0x0FFF0000) == 0x092D0000:
                mask = w & 0xFFFF
                regs_to_push = [i for i in range(16) if (mask >> i) & 1]
                self.regs[13] -= 4 * len(regs_to_push)
                for idx, r in enumerate(regs_to_push):
                    self.write_u32(self.regs[13] + idx * 4, self.regs[r])
                self.regs[15] = next_pc
                continue

            # POP (LDMIA sp!)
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

        raise RuntimeError("仿真超过最大步数")


def verify_stock_image(stock_image: Path) -> None:
    raw = stock_image.read_bytes()
    checks = (
        (qm.SHOOT_AEL_DOWN_VA, qm.SHOOT_AEL_DOWN_ORIG, "SHOOT_AEL_DOWN"),
        (qm.SHOOT_AEL_UP_VA, qm.SHOOT_AEL_UP_ORIG, "SHOOT_AEL_UP"),
        (qm.B5_ENTER_OK_CALL_VA, qm.B5_ENTER_OK_CALL_ORIG, "B5_ENTER_OK_CALL"),
        (qm.B5_ENTER_FAIL_RET_VA, qm.B5_ENTER_FAIL_RET_ORIG, "B5_ENTER_FAIL_RET"),
        (qm.MOVIE_REC_DONE_FSM1_VA, qm.MOVIE_REC_DONE_FSM1_ORIG, "MOVIE_REC_DONE_FSM1"),
        (qm.MOVIE_REC_DONE_FSM2_VA, qm.MOVIE_REC_DONE_FSM2_ORIG, "MOVIE_REC_DONE_FSM2"),
        (qm.B5_EXIT_OK_CALL_VA, qm.B5_EXIT_OK_CALL_ORIG, "B5_EXIT_OK_CALL"),
    )
    for va, exp_word, desc in checks:
        got = struct.unpack_from("<I", raw, va)[0]
        assert got == exp_word, f"{desc} @ {va:#x}: 期望 {exp_word:#010x}, 实际 {got:#010x}"
    assert not any(raw[qm.QM_STATE_VA : qm.QM_STATE_VA + 16]), "SEG2_TAIL 运行期状态槽非全零！"


def run_standalone_tests(disasm: bool = False) -> int:
    blob, patches, _labels = qm.build_quick_movie_stubs(QM_STUB_BASE, mod_key="top-lcd")
    print(f"[INFO] 独立模式一键录像补丁桩体积: {len(blob)} 字节 ({len(blob)//4} 条指令)")
    assert len(blob) <= 1024, f"桩体过大: {len(blob)} B"

    if disasm:
        for off in range(0, len(blob), 4):
            va = QM_STUB_BASE + off
            w = struct.unpack_from("<I", blob, off)[0]
            print(f"  {va:#010x}: {w:08x}  {fw_tools.dis(w, va)}")

    emu = QuickMovieArmEmu([(QM_STUB_BASE, blob)], patches)
    passed = 0

    # 用例 1：完整闭环（组合键按下 -> 发 cmd 0xB5(0x84) -> 吞 AE-L UP -> B5 成功自动脉冲开录 -> 写卡结束自动排队 B5(0x83) -> B5 退出归零）
    emu.reset_state()
    emu.held_keys.add(qm.KEY_TOP_LCD)
    end_pc, r0 = emu.run(qm.SHOOT_AEL_DOWN_VA)
    assert end_pc == STOP_ADDR and r0 == 1
    assert emu.calls == [("set_exe_cmd", 0xB5, 0x84, 0, 0, 0), ("dispatch_exe_cmd",)]
    assert emu.read_u8(qm.QM_STATE_VA) == qm.QM_ENTERING
    assert emu.read_u8(qm.QM_SAVED_DIAL_VA) == 0x05
    assert emu.read_u8(qm.QM_SWALLOW_UP_VA) == 1
    assert emu.regs[13] == 0x04002000 and emu.regs[11] == 0x04002040
    passed += 1

    # 紧随其后的 AE-L UP 被干净吞掉并清零 QM_SWALLOW_UP
    emu.calls.clear()
    end_pc, r0 = emu.run(qm.SHOOT_AEL_UP_VA)
    assert end_pc == STOP_ADDR and r0 == 0 and emu.calls == []
    assert emu.read_u8(qm.QM_SWALLOW_UP_VA) == 0
    passed += 1

    # 防重入：QM_ENTERING(1) 期间再次按组合键，不重复发 cmd 0xB5，且继续吞掉事件
    emu.calls.clear()
    end_pc, r0 = emu.run(qm.SHOOT_AEL_DOWN_VA)
    assert end_pc == STOP_ADDR and r0 == 1 and emu.calls == []
    assert emu.read_u8(qm.QM_STATE_VA) == qm.QM_ENTERING
    passed += 1

    # B5(0x84) 执行成功（原厂已置 TEMP_MOVIE_FLAG=1, EXPOSURE_MODE=0x2C）-> 触发 0x016C2A74 回调
    emu.write_u8(qm.TEMP_MOVIE_FLAG, 1)
    emu.write_u8(qm.EXPOSURE_MODE, qm.MODE_MOVIE)
    emu.calls.clear()
    end_pc, _ = emu.run(qm.B5_ENTER_OK_CALL_VA)
    assert end_pc == qm.B5_ENTER_OK_CALL_VA + 4
    assert emu.calls == [("b5_ui_refresh",), ("movie_shutter_pulse",)]
    assert emu.read_u8(qm.QM_STATE_VA) == qm.QM_RECORDING
    assert emu.read_u8(qm.MOVIE_REC) == 1
    assert emu.regs[13] == 0x04002000
    passed += 1

    # 录像手动停 / 卡满停 / 限时停 -> 状态机回到空闲 1 后调用 0x016A0F50 (FSM1) -> 返回 1 触发原厂 QUEUE_B5_EXIT
    emu.write_u8(qm.MOVIE_REC, 0)
    emu.calls.clear()
    end_pc, r0 = emu.run(qm.MOVIE_REC_DONE_FSM1_VA)
    assert end_pc == qm.MOVIE_REC_DONE_FSM1_VA + 4 and r0 == 1
    assert emu.read_u8(qm.QM_STATE_VA) == qm.QM_EXITING
    passed += 1

    # 同理验证 FSM2 (0x016A1044) 路径返回 1 并置 QM_EXITING
    emu.write_u8(qm.QM_STATE_VA, qm.QM_RECORDING)
    end_pc, r0 = emu.run(qm.MOVIE_REC_DONE_FSM2_VA)
    assert end_pc == qm.MOVIE_REC_DONE_FSM2_VA + 4 and r0 == 1
    assert emu.read_u8(qm.QM_STATE_VA) == qm.QM_EXITING
    passed += 1

    # B5(0x83) 退回静态拍照完成 -> 进入 0x016BA4A8 -> 清零 QM_STATE=0
    emu.write_u8(qm.TEMP_MOVIE_FLAG, 0)
    emu.write_u8(qm.EXPOSURE_MODE, 0x01)
    emu.calls.clear()
    end_pc, _ = emu.run(qm.B5_EXIT_OK_CALL_VA)
    assert end_pc == qm.B5_EXIT_OK_CALL_VA + 4
    assert emu.calls == [("b5_ui_refresh",)]
    assert emu.read_u8(qm.QM_STATE_VA) == qm.QM_IDLE
    assert emu.read_u8(qm.QM_SWALLOW_UP_VA) == 0
    passed += 1

    # 用例 2：未按修饰键单按 AE-L DOWN / UP -> 100% 原样透传原厂 0x01611F14 / 0x016133D0
    emu.reset_state()
    end_pc, _ = emu.run(qm.SHOOT_AEL_DOWN_VA)
    assert end_pc == qm.SHOOT_AEL_DOWN_RESUME and emu.calls == []
    assert emu.regs[13] == 0x04002000 - 8 and emu.regs[11] == emu.regs[13] + 4
    end_pc, _ = emu.run(qm.SHOOT_AEL_UP_VA)
    assert end_pc == qm.SHOOT_AEL_UP_RESUME and emu.calls == []
    assert emu.regs[13] == 0x04002000 - 8 and emu.regs[11] == emu.regs[13] + 4
    passed += 2

    # 用例 3：B5(0x84) 切入失败回调 (0x015C3F4C) -> 归零 QM_STATE 并正确返回原厂 0x35
    emu.reset_state()
    emu.write_u8(qm.QM_STATE_VA, qm.QM_ENTERING)
    # 模拟 0x015C3F28 入口已 push {fp, lr} 的栈帧
    sp_in = 0x04002000 - 8
    emu.write_u32(sp_in, 0x04002040)      # saved fp
    emu.write_u32(sp_in + 4, STOP_ADDR)   # saved lr
    end_pc, r0 = emu.run(qm.B5_ENTER_FAIL_RET_VA, init_sp=sp_in, init_fp=sp_in + 4)
    assert end_pc == STOP_ADDR and r0 == 0x35
    assert emu.read_u8(qm.QM_STATE_VA) == qm.QM_IDLE
    assert emu.regs[13] == 0x04002000 and emu.regs[11] == 0x04002040
    passed += 1

    # 用例 4：录像中途用户主动拧动驱动拨盘 -> FSM1/FSM2 收尾自动退让清零，返回 0 绝不触发 B5(0x83)！
    for fsm_va in (qm.MOVIE_REC_DONE_FSM1_VA, qm.MOVIE_REC_DONE_FSM2_VA):
        emu.reset_state()
        emu.write_u8(qm.QM_STATE_VA, qm.QM_RECORDING)
        emu.write_u8(qm.QM_SAVED_DIAL_VA, 0x05)
        emu.write_u8(qm.TEMP_MOVIE_FLAG, 1)
        emu.write_u8(qm.DRIVE_DIAL_STATUS, 0x02)  # 模拟中途拧动拨盘
        end_pc, r0 = emu.run(fsm_va)
        assert end_pc == fsm_va + 4 and r0 == 0
        assert emu.read_u8(qm.QM_STATE_VA) == qm.QM_IDLE
        passed += 1

    # 用例 5：原生 MOVIE 档正常录像结束 -> 返回 0 零干扰
    emu.reset_state()
    emu.write_u8(qm.EXPOSURE_MODE, qm.MODE_MOVIE)
    emu.write_u8(qm.TEMP_MOVIE_FLAG, 0)
    emu.write_u8(qm.QM_STATE_VA, qm.QM_IDLE)
    end_pc, r0 = emu.run(qm.MOVIE_REC_DONE_FSM1_VA)
    assert end_pc == qm.MOVIE_REC_DONE_FSM1_VA + 4 and r0 == 0
    passed += 1

    # 用例 5b：手动退出机制（临时电影待机态下，再次按住修饰键 + AE-L 立即发送 cmd 0xB5(0x83) 退回静态拍照！）
    for init_state in (qm.QM_IDLE, qm.QM_RECORDING):
        emu.reset_state()
        emu.held_keys.add(qm.KEY_TOP_LCD)
        emu.write_u8(qm.EXPOSURE_MODE, qm.MODE_MOVIE)
        emu.write_u8(qm.TEMP_MOVIE_FLAG, 1)
        emu.write_u8(qm.QM_STATE_VA, init_state)
        end_pc, r0 = emu.run(qm.SHOOT_AEL_DOWN_VA)
        assert end_pc == STOP_ADDR and r0 == 1
        assert emu.calls == [("set_exe_cmd", 0xB5, 0x83, 0, 0, 0), ("dispatch_exe_cmd",)]
        assert emu.read_u8(qm.QM_STATE_VA) == qm.QM_EXITING
        assert emu.read_u8(qm.QM_SWALLOW_UP_VA) == 1
        passed += 1

    # 用例 5c：临时电影态正在录像/写卡/锁键时按组合键 -> 安全拒绝，绝不中断录像或落盘
    for name, setup in [
        ("临时电影录像中禁止手动退出", lambda e: e.write_u8(qm.MOVIE_REC, 1)),
        ("临时电影写卡中禁止手动退出", lambda e: e.write_u8(qm.MOVIE_SAVE, 1)),
        ("临时电影锁键禁止手动退出", lambda e: setattr(e, "key_locked", 1)),
    ]:
        emu.reset_state()
        emu.held_keys.add(qm.KEY_TOP_LCD)
        emu.write_u8(qm.EXPOSURE_MODE, qm.MODE_MOVIE)
        emu.write_u8(qm.TEMP_MOVIE_FLAG, 1)
        emu.write_u8(qm.QM_STATE_VA, qm.QM_RECORDING)
        setup(emu)
        end_pc, r0 = emu.run(qm.SHOOT_AEL_DOWN_VA)
        assert end_pc == STOP_ADDR and r0 == 1, name
        assert emu.calls == [], f"[{name}] 误发命令: {emu.calls}"
        assert emu.read_u8(qm.QM_STATE_VA) == qm.QM_RECORDING
        passed += 1

    # 用例 6：B5_ENTER_OK 到达但 TEMP_MOVIE_FLAG==0（异常兜底）-> 不误发快门脉冲、自动归零
    emu.reset_state()
    emu.write_u8(qm.QM_STATE_VA, qm.QM_ENTERING)
    emu.write_u8(qm.TEMP_MOVIE_FLAG, 0)
    end_pc, _ = emu.run(qm.B5_ENTER_OK_CALL_VA)
    assert end_pc == qm.B5_ENTER_OK_CALL_VA + 4
    assert emu.calls == [("b5_ui_refresh",)]
    assert emu.read_u8(qm.QM_STATE_VA) == qm.QM_IDLE
    passed += 1

    # 用例 7：全量 13 项前置安全护栏（按住 TOP_LCD + AE-L，全部安全拦截不发 0xB5 且吞掉事件不穿透）
    guard_cases = [
        ("已在原生 MOVIE 档", lambda e: e.write_u8(qm.EXPOSURE_MODE, qm.MODE_MOVIE)),
        ("非法 TEMP_MOVIE_FLAG=2", lambda e: e.write_u8(qm.TEMP_MOVIE_FLAG, 2)),
        ("录像进行中", lambda e: e.write_u8(qm.MOVIE_REC, 1)),
        ("视频保存中", lambda e: e.write_u8(qm.MOVIE_SAVE, 1)),
        ("熄屏待机 0x41AA", lambda e: e.write_u16(qm.RENDER_SCREEN, qm.DISPLAY_OFF)),
        ("半按快门 S1", lambda e: e.held_keys.add(0x07)),
        ("全按快门 S2", lambda e: e.held_keys.add(0x08)),
        ("USB 连接中", lambda e: e.held_keys.add(0x0C)),
        ("HDMI 连接中", lambda e: e.held_keys.add(0x12)),
        ("静态连拍执行中", lambda e: (e.write_u8(qm.WRITING_STOP, 0), e.write_u8(qm.STILL_EXECUTE, 1))),
        ("静态写卡中", lambda e: (e.write_u8(qm.WRITING_STOP, 0), e.write_u8(qm.WRITING_START, 1))),
        ("无卡或卡锁定", lambda e: setattr(e, "card_blocked", 1)),
        ("按键已锁定", lambda e: setattr(e, "key_locked", 1)),
        ("非拍摄 UI_MODE=4", lambda e: e.write_u8(qm.UI_MODE, 4)),
        ("非拍摄 MAIN_STATE=6", lambda e: e.write_u16(qm.MAIN_STATE, 6)),
    ]
    for name, setup in guard_cases:
        emu.reset_state()
        emu.held_keys.add(qm.KEY_TOP_LCD)
        setup(emu)
        end_pc, r0 = emu.run(qm.SHOOT_AEL_DOWN_VA)
        assert end_pc == STOP_ADDR and r0 == 1, f"[{name}] 未安全吞掉组合键: end={end_pc:#x}, r0={r0}"
        assert emu.calls == [], f"[{name}] 误发了命令: {emu.calls}"
        assert emu.read_u8(qm.QM_STATE_VA) == qm.QM_IDLE, f"[{name}] 意外修改了 QM_STATE"
        passed += 1

    # 用例 8：异常残留自愈（上次退出回调丢失导致 QM_STATE=3/QM_SWALLOW_UP=1，回拍照后自动自愈）
    emu.reset_state()
    emu.write_u8(qm.QM_STATE_VA, qm.QM_EXITING)
    emu.write_u8(qm.QM_SWALLOW_UP_VA, 1)
    # 8a: 单按 AE-L DOWN 清零残留 QM_SWALLOW_UP 并透传原厂
    end_pc, _ = emu.run(qm.SHOOT_AEL_DOWN_VA)
    assert end_pc == qm.SHOOT_AEL_DOWN_RESUME and emu.read_u8(qm.QM_SWALLOW_UP_VA) == 0
    # 8b: 组合键在 QM_STATE==3 且实际不在临时电影态时可自愈重新触发
    emu.held_keys.add(qm.KEY_TOP_LCD)
    end_pc, r0 = emu.run(qm.SHOOT_AEL_DOWN_VA)
    assert end_pc == STOP_ADDR and r0 == 1
    assert emu.calls == [("set_exe_cmd", 0xB5, 0x84, 0, 0, 0), ("dispatch_exe_cmd",)]
    assert emu.read_u8(qm.QM_STATE_VA) == qm.QM_ENTERING
    passed += 2

    # 用例 9：备选修饰键预设 cmd1-push / cmd2-push 正常触发
    for preset_name, expected_code in (("cmd1-push", qm.KEY_CMDL_PUSH), ("cmd2-push", qm.KEY_CMD2_PUSH)):
        b2, p2, _ = qm.build_quick_movie_stubs(QM_STUB_BASE, mod_key=preset_name)
        e2 = QuickMovieArmEmu([(QM_STUB_BASE, b2)], p2)
        e2.held_keys.add(expected_code)
        end_pc, r0 = e2.run(qm.SHOOT_AEL_DOWN_VA)
        assert end_pc == STOP_ADDR and r0 == 1
        assert e2.calls == [("set_exe_cmd", 0xB5, 0x84, 0, 0, 0), ("dispatch_exe_cmd",)]
        passed += 1

    return passed


def run_chained_with_ael_wlan_tests() -> int:
    ael_blob, ael_patches = ael.build_ael_wlan_stubs(AEL_STUB_BASE)
    ael_down_word = next(new for va, _old, new, _d in ael_patches if va == qm.SHOOT_AEL_DOWN_VA)
    ael_up_word = next(new for va, _old, new, _d in ael_patches if va == qm.SHOOT_AEL_UP_VA)
    ael_down_entry = qm.decode_branch_target(qm.SHOOT_AEL_DOWN_VA, ael_down_word)
    ael_up_entry = qm.decode_branch_target(qm.SHOOT_AEL_UP_VA, ael_up_word)

    qm_blob, qm_patches, _ = qm.build_quick_movie_stubs(
        QM_STUB_BASE,
        mod_key="top-lcd",
        chained_down_entry=ael_down_entry,
        chained_down_expected=ael_down_word,
        chained_up_entry=ael_up_entry,
        chained_up_expected=ael_up_word,
    )
    print(f"[INFO] 链式共存模式一键录像补丁桩体积: {len(qm_blob)} 字节 ({len(qm_blob)//4} 条指令)")

    # 先应用 ael_patches 再应用 qm_patches（校验 expected 链式吻合）
    merged_hooks = list(ael_patches) + list(qm_patches)
    emu = QuickMovieArmEmu([(AEL_STUB_BASE, ael_blob), (QM_STUB_BASE, qm_blob)], merged_hooks)
    passed = 0

    # 共存 1：未按 TOP_LCD，单按 AE-L -> 透明透传给 ael_wlan 一键直开无线！
    emu.reset_state()
    end_pc, r0 = emu.run(qm.SHOOT_AEL_DOWN_VA)
    assert end_pc == STOP_ADDR and r0 == 1
    assert emu.calls == [("wlan_tone", 9), ("wlan_scene_switch", 8)]
    assert emu.read_u8(ael.NEXT_UI_MODE) == 7
    assert emu.read_u8(qm.QM_STATE_VA) == qm.QM_IDLE
    assert emu.regs[13] == 0x04002000 and emu.regs[11] == 0x04002040
    # 随后的 AE-L UP 透明透传给 ael_shoot_up 干净吞掉
    emu.calls.clear()
    end_pc, r0 = emu.run(qm.SHOOT_AEL_UP_VA)
    assert end_pc == STOP_ADDR and r0 == 0 and emu.calls == []
    passed += 2

    # 共存 2：按住 TOP_LCD + 点按 AE-L -> 仅触发一键录像，绝不触发无线！
    emu.reset_state()
    emu.held_keys.add(qm.KEY_TOP_LCD)
    end_pc, r0 = emu.run(qm.SHOOT_AEL_DOWN_VA)
    assert end_pc == STOP_ADDR and r0 == 1
    assert emu.calls == [("set_exe_cmd", 0xB5, 0x84, 0, 0, 0), ("dispatch_exe_cmd",)]
    assert emu.read_u8(ael.NEXT_UI_MODE) == 3  # 未切无线
    assert emu.read_u8(qm.QM_STATE_VA) == qm.QM_ENTERING
    passed += 1

    # 共存 3：按住 TOP_LCD + 点按 AE-L，但处于护栏拦截态（如半按快门/无卡）-> 绝不穿透误开无线！
    emu.reset_state()
    emu.held_keys.add(qm.KEY_TOP_LCD)
    emu.held_keys.add(0x07)  # 半按快门 S1
    end_pc, r0 = emu.run(qm.SHOOT_AEL_DOWN_VA)
    assert end_pc == STOP_ADDR and r0 == 1
    assert emu.calls == []  # 既不发 B5 也不开 Wi-Fi
    assert emu.read_u8(ael.NEXT_UI_MODE) == 3
    passed += 1

    # 共存 4：未按 TOP_LCD 单按 AE-L，且无线被禁用 -> 透传给 ael_wlan 后再回退原厂 0x01611F14！
    emu.reset_state()
    emu.card_blocked = 1
    end_pc, _ = emu.run(qm.SHOOT_AEL_DOWN_VA)
    assert end_pc == qm.SHOOT_AEL_DOWN_RESUME and emu.calls == []
    assert emu.regs[13] == 0x04002000 - 8 and emu.regs[11] == emu.regs[13] + 4
    passed += 1

    return passed


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stock-boot", type=Path, default=None, help="原版 X-H1 2.15 ffboot.bin，强校验 7 处原厂挂钩点")
    parser.add_argument("--disasm", action="store_true", help="打印独立模式生成的全部 ARMv7 汇编指令")
    args = parser.parse_args()

    if args.stock_boot is not None:
        verify_stock_image(args.stock_boot)
        print(f"[OK] 原版镜像 7 处挂钩点机器码 + SEG2 状态槽全零强校验通过: {args.stock_boot}")

    c1 = run_standalone_tests(disasm=args.disasm)
    c2 = run_chained_with_ael_wlan_tests()
    print(f"[PASS] 全部 {c1 + c2} 项一键录像 ARMv7 指令级仿真断言通过！（独立模式 {c1} 项 + --ael-wlan 共存 {c2} 项）")


if __name__ == "__main__":
    main()
