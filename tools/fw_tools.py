"""Lightweight ARMv7 disassembler helper for Fujifilm X-H1 firmware verification."""

from __future__ import annotations

import struct

COND = ["eq", "ne", "cs", "cc", "mi", "pl", "vs", "vc", "hi", "ls", "ge", "lt", "gt", "le", "", "nv"]
REGS = ["r0", "r1", "r2", "r3", "r4", "r5", "r6", "r7", "r8", "r9", "r10", "fp", "ip", "sp", "lr", "pc"]
DP_OPS = ["and", "eor", "sub", "rsb", "add", "adc", "sbc", "rsc", "tst", "teq", "cmp", "cmn", "orr", "mov", "bic", "mvn"]
SHIFTS = ["lsl", "lsr", "asr", "ror"]


def ror32(v: int, r: int) -> int:
    r &= 31
    return ((v >> r) | ((v << (32 - r)) & 0xFFFFFFFF)) & 0xFFFFFFFF


def dis(w: int, pc: int) -> str:
    cond = COND[(w >> 28) & 0xF]
    if w == 0xE1A00000:
        return "nop"
    if (w & 0x0FFFFFF0) == 0x012FFF10:
        return f"bx{cond} {REGS[w & 0xF]}"
    if (w & 0x0FFFFFF0) == 0x012FFF30:
        return f"blx{cond} {REGS[w & 0xF]}"
    if (w & 0x0E000000) == 0x0A000000:
        link = (w >> 24) & 1
        imm = w & 0xFFFFFF
        if imm & 0x800000:
            imm -= 0x1000000
        target = (pc + 8 + (imm << 2)) & 0xFFFFFFFF
        return f"b{'l' if link else ''}{cond} {target:#x}"
    # ARM long multiply and divide precede generic data/load decoding.
    if (w & 0x0FF0F0F0) in (0x0710F010, 0x0730F010):
        op = "udiv" if w & 0x00200000 else "sdiv"
        return f"{op}{cond} {REGS[(w>>16)&15]}, {REGS[w&15]}, {REGS[(w>>8)&15]}"
    if (w & 0x0F8000F0) == 0x00800090:
        op = ("umull","umlal","smull","smlal")[(w>>21)&3]
        flag = "s" if (w>>20)&1 else ""
        return f"{op}{flag}{cond} {REGS[(w>>12)&15]}, {REGS[(w>>16)&15]}, {REGS[w&15]}, {REGS[(w>>8)&15]}"
    # MUL / MLA
    if (w & 0x0FC000F0) == 0x00000090:
        acc = (w >> 21) & 1
        s_bit = "s" if ((w >> 20) & 1) else ""
        rd = (w >> 16) & 0xF
        rn = (w >> 12) & 0xF
        rs = (w >> 8) & 0xF
        rm = w & 0xF
        if acc:
            return f"mla{s_bit}{cond} {REGS[rd]}, {REGS[rm]}, {REGS[rs]}, {REGS[rn]}"
        return f"mul{s_bit}{cond} {REGS[rd]}, {REGS[rm]}, {REGS[rs]}"
    # MOVW / MOVT
    if (w & 0x0FB00000) == 0x03000000:
        rd = (w >> 12) & 0xF
        imm16 = ((w >> 4) & 0xF000) | (w & 0xFFF)
        op = "movt" if ((w >> 22) & 1) else "movw"
        return f"{op}{cond} {REGS[rd]}, #{imm16:#x}"
    # UBFX
    if (w & 0x0FE00070) == 0x07E00050:
        rd = (w >> 12) & 0xF
        rn = w & 0xF
        lsb = (w >> 7) & 0x1F
        width = ((w >> 16) & 0x1F) + 1
        return f"ubfx{cond} {REGS[rd]}, {REGS[rn]}, #{lsb}, #{width}"
    # UXTB / UXTH / SXTB / SXTH
    if (w & 0x0FBF00F0) in (0x06AF0070, 0x06BF0070, 0x06EF0070, 0x06FF0070):
        opbits = (w >> 20) & 7
        rd = (w >> 12) & 0xF
        rm = w & 0xF
        names = {2: "sxtb", 3: "sxth", 6: "uxtb", 7: "uxth"}
        if opbits in names:
            return f"{names[opbits]}{cond} {REGS[rd]}, {REGS[rm]}"
    # Halfword / signed byte LDR/STR
    if (w & 0x0E000090) == 0x00000090 and ((w >> 5) & 3) != 0:
        P = (w >> 24) & 1
        U = (w >> 23) & 1
        I = (w >> 22) & 1
        W = (w >> 21) & 1
        L = (w >> 20) & 1
        rn = (w >> 16) & 0xF
        rd = (w >> 12) & 0xF
        sh = (w >> 5) & 3
        mnem = ({1: "ldrh", 2: "ldrsb", 3: "ldrsh"} if L else {1: "strh", 2: "ldrd", 3: "strd"})[sh]
        sign = "" if U else "-"
        if I:
            off = ((w >> 4) & 0xF0) | (w & 0xF)
            ea = f"[{REGS[rn]}, #{sign}{off:#x}]{'!' if W else ''}" if P else f"[{REGS[rn]}], #{sign}{off:#x}"
        else:
            rm = w & 0xF
            ea = f"[{REGS[rn]}, {sign}{REGS[rm]}]{'!' if W else ''}" if P else f"[{REGS[rn]}], {sign}{REGS[rm]}"
        return f"{mnem}{cond} {REGS[rd]}, {ea}"
    # LDM / STM
    if (w & 0x0E000000) == 0x08000000:
        P = (w >> 24) & 1
        U = (w >> 23) & 1
        W = (w >> 21) & 1
        L = (w >> 20) & 1
        rn = (w >> 16) & 0xF
        rlist = ",".join(REGS[i] for i in range(16) if (w >> i) & 1)
        if rn == 13 and W and L and not P and U:
            return f"pop{cond} {{{rlist}}}"
        if rn == 13 and W and not L and P and not U:
            return f"push{cond} {{{rlist}}}"
        am = ["da", "ia", "db", "ib"][(P << 1) | U]
        return f"{'ldm' if L else 'stm'}{am}{cond} {REGS[rn]}{'!' if W else ''}, {{{rlist}}}"
    # LDR / STR
    if (w & 0x0C000000) == 0x04000000:
        I = (w >> 25) & 1
        P = (w >> 24) & 1
        U = (w >> 23) & 1
        B = (w >> 22) & 1
        W = (w >> 21) & 1
        L = (w >> 20) & 1
        rn = (w >> 16) & 0xF
        rd = (w >> 12) & 0xF
        op = ("ldr" if L else "str") + ("b" if B else "") + cond
        sign = "" if U else "-"
        if not I:
            off = w & 0xFFF
            if rn == 15 and P and not W:
                tgt = pc + 8 + (off if U else -off)
                return f"{op} {REGS[rd]}, [pc, #{sign}{off:#x}] ; ={tgt:#x}"
            ea = f"[{REGS[rn]}, #{sign}{off:#x}]{'!' if W else ''}" if P else f"[{REGS[rn]}], #{sign}{off:#x}"
        else:
            rm = w & 0xF
            sh_imm = (w >> 7) & 0x1F
            sh_type = (w >> 5) & 3
            sh = f", {SHIFTS[sh_type]} #{sh_imm}" if (sh_imm or sh_type) else ""
            ea = f"[{REGS[rn]}, {sign}{REGS[rm]}{sh}]{'!' if W else ''}" if P else f"[{REGS[rn]}], {sign}{REGS[rm]}{sh}"
        return f"{op} {REGS[rd]}, {ea}"
    # Data processing
    if (w & 0x0C000000) == 0x00000000:
        I = (w >> 25) & 1
        op_i = (w >> 21) & 0xF
        S = (w >> 20) & 1
        rn = (w >> 16) & 0xF
        rd = (w >> 12) & 0xF
        op = DP_OPS[op_i]
        if I:
            rot = ((w >> 8) & 0xF) * 2
            imm = ror32(w & 0xFF, rot)
            op2 = f"#{imm:#x}"
        else:
            rm = w & 0xF
            if (w & 0x10) == 0:
                sh_imm = (w >> 7) & 0x1F
                sh_type = (w >> 5) & 3
                sh = f", {SHIFTS[sh_type]} #{sh_imm}" if (sh_imm or sh_type) else ""
                op2 = f"{REGS[rm]}{sh}"
            else:
                rs = (w >> 8) & 0xF
                sh_type = (w >> 5) & 3
                op2 = f"{REGS[rm]}, {SHIFTS[sh_type]} {REGS[rs]}"
        if op in ("cmp", "cmn", "tst", "teq"):
            return f"{op}{cond} {REGS[rn]}, {op2}"
        s_str = "s" if S else ""
        if op in ("mov", "mvn"):
            return f"{op}{s_str}{cond} {REGS[rd]}, {op2}"
        return f"{op}{s_str}{cond} {REGS[rd]}, {REGS[rn]}, {op2}"
    return f".word {w:#010x}"


def dump_disasm(buf: bytes, base: int, va: int, count: int = 32) -> str:
    lines = []
    for i in range(count):
        cur = va + i * 4
        off = cur - base
        if off < 0 or off + 4 > len(buf):
            break
        w = struct.unpack_from("<I", buf, off)[0]
        lines.append(f"  {cur:#010x}: {w:08x}  {dis(w, cur)}")
    return "\n".join(lines)
