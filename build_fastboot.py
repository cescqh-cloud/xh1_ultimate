#!/usr/bin/env python3
"""构建 X-H1 2.15 Ultimate 路线 1 秒开机快启包（内置 Flash 只读冷启动 + 4 级同步内存热补丁）。

原理概述：
- 仅需将 ~184 KiB 的迷你 `ffboot.bin` 与 2 KiB `ffsys.bin` 放在 SD 卡根目录；
- 机身 ROM 毫秒级读完 184 KiB 后，Boot-0 复用 FujiMod 绿灯电源保持跳板并交回官方内置 SPI-NOR Flash
  只读冷启动路径（0 字节写入机身 Flash，不刷机、拔卡即回原厂）；
- 四级同步热补丁执行器在各段加载完成且尚未移交业务前精确写入 5 段内存差分并执行全系统 Cache 同步：
  - Stage-A  (@ `0x00024200`, 挂 `0x0000069C`) -> `seg0` + Stage-B 执行器
  - Stage-B1 (挂 `0x00D24C04`) -> `seg1`
  - Stage-B2 (挂 `0x00D4018C`) -> `GVFF` + `Entry2`（默认采用极简 LZ77 压缩流，总镜像 ~184 KiB）
  - Stage-B3 (挂 `0x00D401CC`) -> `seg2`
- 每一级均内置双 32-bit 原厂 2.15 锚点守卫：非 2.15 机身自动跳过热补丁并安全回退原厂冷启动。

用法示例：
    python build_fastboot.py --stock-sd stock_sd --fwup-dat FWUP0015.DAT --target-boot sd_build/ffboot.bin --out sd_fastboot
"""

from __future__ import annotations

import argparse
import hashlib
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "tools"))
from fw_tools import dis  # noqa: E402

# ---------------------------------------------------------------------------
# 内存布局常量（严格避开 0x00011D20..0x00023600 BSS/栈区及 0x00040000 内核入口）
# ---------------------------------------------------------------------------
BOOT_SOURCE_VA    = 0x00010ED4  # X-H1 2.15 Loader 启动源（RAM）
BOOT0_VA          = 0x00024000  # 主核判断 20 B + 可选手柄适配 16 B + 电源跳板 472 B
STAGE_A_VA        = 0x00024200  # Stage-A (Loader 0x0000069C 钩子, 120 B)
TBL_PTRS_VA       = 0x000242F0  # [seg1_ptr, gvff_entry2_ptr, seg2_ptr, seg0_ptr]
PATCH_DATA_START  = 0x00024300  # 打包后的 4 组差分补丁表起始地址
SAFE_LIMIT_VA     = 0x00037000  # 保守安全红线（实测 0x00037000 以下稳定秒开机）

STAGE_B_LZ_VA     = 0x00E78EC0  # seg0 尾洞 LZ77 解压版 Stage-B 入口 (272 B)
STAGE_B_RAW_VA    = 0x00E78F28  # seg0 尾洞纯原样拷贝版 Stage-B 入口 (176 B)
STAGE_B_LIMIT_VA  = 0x00E78FE0

LOADER_CACHE_FN   = 0x000020A8  # Loader 同步清 D-Cache + 无效化 I-Cache
SEG0_CACHE_FN     = 0x00D3A8E0  # seg0 全系统 Cache 同步函数
LOADER_STAGE_A_AT = 0x0000069C  # 原指令 mov r6, r0 (0xE1A06000)
SEG0_HOOK_B1_VA   = 0x00D24C04  # seg1 加载收尾，原指令 mov r0, r6 (0xE1A00006)
SEG0_HOOK_B2_VA   = 0x00D4018C  # GVFF + Entry2 加载收尾，原指令 mov r9, r0 (0xE1A09000)
SEG0_HOOK_B3_VA   = 0x00D401CC  # seg2 加载收尾，原指令 mov r9, r0 (0xE1A09000)

LZ_FLAG           = 0x80000000  # hunk length 高位标记：采用极简 LZ77 压缩流

# FujiMod 预加载跳过补丁区：纯机身 Flash 冷启动路径不得打入这 3 处
EXCLUDED_RANGES = (
    (0x00D24BBC, 0x00D24BC0),
    (0x00D258B8, 0x00D25908),
    (0x00D25A14, 0x00D25A18),
)


def rd32(buf: bytes | bytearray, va: int) -> int:
    return struct.unpack_from("<I", buf, va)[0]


def enc_b(src: int, dst: int, cond: int = 0xE, link: bool = False) -> int:
    delta = (dst - (src + 8)) >> 2
    assert -0x800000 <= delta <= 0x7FFFFF, f"分支超距: {src:#x} -> {dst:#x}"
    op = 0x0B000000 if link else 0x0A000000
    return (cond << 28) | op | (delta & 0xFFFFFF)


def enc_movw(rd: int, imm16: int, cond: int = 0xE) -> int:
    return (cond << 28) | 0x03000000 | (((imm16 >> 12) & 0xF) << 16) | (rd << 12) | (imm16 & 0xFFF)


def enc_movt(rd: int, imm16: int, cond: int = 0xE) -> int:
    return (cond << 28) | 0x03400000 | (((imm16 >> 12) & 0xF) << 16) | (rd << 12) | (imm16 & 0xFFF)


def is_excluded(va: int) -> bool:
    return any(s <= va < e for s, e in EXCLUDED_RANGES)


def lz_compress(src: bytes) -> bytes:
    """极简 LZ77 token 流压缩器：
    - 0x00          : 流结束标记
    - 0x01..0x7F (n): 紧跟 n 个字面量字节
    - 0x80..0xFF (b): 紧跟 1 字节 t；dist = ((b & 0x7F) << 4) | (t >> 4) [1..2047]，cnt = (t & 0x0F) + 3 [3..18]
    """
    n = len(src)
    out = bytearray()
    lit = bytearray()

    def flush_lit() -> None:
        i = 0
        while i < len(lit):
            chunk = lit[i : i + 127]
            out.append(len(chunk))
            out.extend(chunk)
            i += len(chunk)
        lit.clear()

    ht: dict[bytes, list[int]] = {}
    pos = 0
    while pos < n:
        best_len = 0
        best_dist = 0
        if pos + 3 <= n:
            cands = ht.get(src[pos : pos + 3])
            if cands:
                ml = min(18, n - pos)
                for p in reversed(cands[-32:]):
                    d = pos - p
                    if d > 2047:
                        break
                    l = 0
                    while l < ml and src[p + l] == src[pos + l]:
                        l += 1
                    if l >= 3 and l > best_len:
                        best_len = l
                        best_dist = d
                        if l == 18:
                            break
        if best_len >= 3:
            flush_lit()
            for k in range(best_len):
                if pos + k + 3 <= n:
                    ht.setdefault(src[pos + k : pos + k + 3], []).append(pos + k)
            out.append(0x80 | (best_dist >> 4))
            out.append(((best_dist & 0x0F) << 4) | (best_len - 3))
            pos += best_len
        else:
            if pos + 3 <= n:
                ht.setdefault(src[pos : pos + 3], []).append(pos)
            lit.append(src[pos])
            pos += 1
    flush_lit()
    out.append(0)
    return bytes(out)


def lz_decompress(buf: bytes | bytearray, start: int) -> tuple[bytes, int]:
    """与 ARMv7 Stage-B 解压循环逐字节等价的参考解码器，返回 (解出字节, 结束偏移)。"""
    # Distance zero is forbidden in v1. The new Stage B uses that pair as
    # its format tag and preserves all four group headers and raw records.
    if buf[start:start+2] == b"\x80\x00":
        return unpack_compact(buf, start+2)
    out = bytearray()
    i = start
    while True:
        b = buf[i]
        i += 1
        if b == 0:
            break
        if (b & 0x80) == 0:
            out.extend(buf[i : i + b])
            i += b
        else:
            t = buf[i]
            i += 1
            dist = ((b & 0x7F) << 4) | (t >> 4)
            cnt = (t & 0x0F) + 3
            assert 1 <= dist <= len(out), f"非法回溯距离: dist={dist}, out={len(out)}"
            for _ in range(cnt):
                out.append(out[-dist])
    return bytes(out), i


def unpack_compact(buf: bytes | bytearray, pos: int) -> tuple[bytes, int]:
    """Reference decoding for compact_packets.S, after its two-byte tag."""
    out = bytearray()
    while pos < len(buf):
        token = buf[pos]
        pos += 1
        if token == 0:
            return bytes(out), pos
        if token < 32:
            out.extend(buf[pos:pos+token])
            pos += token
            continue
        if token < 64:
            out.extend(bytes(token-31))
            continue
        if token < 128:
            length = token-60
            if token == 127:
                length += buf[pos]
                pos += 1
            distance, = struct.unpack_from("<H", buf, pos)
            pos += 2
        else:
            tail = buf[pos]
            pos += 1
            distance = (token-128)*16 + (tail>>4)
            length = 3 + (tail & 15)
        if not 1 <= distance <= len(out):
            raise ValueError("Invalid compact backreference")
        for _ in range(length):
            out.append(out[-distance])
    raise ValueError("Missing compact terminator")


def unpack_fflz(data: bytes, start: int) -> bytes:
    """解码 Fujifilm FFLZ 压缩固件段（20 B 头 + 字面量/回溯 token 流）。"""
    size, packed, pages, page_size, method = struct.unpack_from("<5I", data, start)
    if (page_size, method) != (0x4000, 4) or pages != (packed + 0x3FFF) // 0x4000:
        raise ValueError(f"FFLZ 压缩头校验失败 @ {start:#x}")
    stream = memoryview(data)[start + 20 : start + packed]
    out = bytearray()
    pos = 0
    while pos < len(stream):
        token = stream[pos]
        pos += 1
        if token < 128:
            out.extend(stream[pos : pos + token])
            pos += token
        else:
            tail = stream[pos]
            pos += 1
            dist = ((token & 127) << 4) | (tail >> 4)
            cnt = tail & 15
            src = len(out) - dist
            pat = out[src : src + min(dist, cnt)]
            out.extend((pat * ((cnt + len(pat) - 1) // len(pat)))[:cnt])
    if len(out) != size:
        raise ValueError(f"FFLZ 解包长度不匹配 @ {start:#x}: {len(out)} != {size}")
    return bytes(out)


def unpack_pure_flash_215(fwup_dat: Path) -> bytes:
    """从官方 FWUP0015.DAT 展开纯机身 Flash 5 段基准映像（不含 FujiMod 预加载补丁）。"""
    raw = fwup_dat.read_bytes()
    inv = raw.translate(bytes(range(255, -1, -1)))
    tbl_off, tbl_base, bias = 0x120274, 0x00950000, 0x274
    tbl_rows = [struct.unpack_from("<9I", inv, tbl_off + 0x40 + n * 36) for n in range(8)]

    pure = bytearray(0x030DC000)
    pure[0:0x40000] = inv[0x20274 : 0x20274 + 0x40000]
    pure[tbl_base : tbl_base + 0x400] = inv[tbl_off : tbl_off + 0x400]
    for row in tbl_rows:
        _sid, dest, length, _zero, _zlen, flash, allocated, _hdr, comp = row
        extent = 0x00A84000 if (dest == 0 and length != 0 and comp == 0) else allocated
        decoded = (
            unpack_fflz(inv, bias + flash)
            if comp == 1
            else inv[bias + flash : bias + flash + (extent if dest == 0 else length)]
        )
        target = 0x02658000 if (dest == 0 and length != 0) else dest
        if target:
            pure[target : target + len(decoded)] = decoded
    return bytes(pure)


def build_boot0_trampoline(stock_boot: bytes, force_boot_source: int | None = None) -> bytes:
    """仅主核在进入电源跳板前可选地统一启动源。省略参数时保留原快启字节。"""
    guard = struct.pack(
        "<5I",
        0xEE100FB0,  # mrc p15, 0, r0, c0, c0, 5  (读取 MPIDR，区分 CPU0 与从核)
        0xE3100003,  # tst r0, #3
        0x0A000001,  # beq +1 -> 0x00024014 (CPU0 路径)
        0xE51FF004,  # ldr pc, [pc, #-4]    (从核直接跳回 0x00000100 原厂从核入口)
        0x00000100,
    )
    tramp = stock_boot[0x00103000 : 0x001031D8]
    assert rd32(tramp, 0x50) == 0x00000100, "原版 0x00103000 绿灯跳板校验失败！"
    if force_boot_source is None:
        return guard + tramp

    # 移植 dengjunhao303-dotcom 的 PR #2。这里的快启 Loader 只在值为 1 时
    # 才加载机身镜像，其他值会选择预加载路径，而快启包没有预加载完整镜像。
    if force_boot_source != 1:
        raise ValueError("X-H1 2.15 手柄快启只支持 --force-boot-source 1")
    normalize = struct.pack(
        "<4I",
        enc_movw(3, BOOT_SOURCE_VA & 0xFFFF),
        enc_movt(3, BOOT_SOURCE_VA >> 16),
        0xE3A02001,  # mov r2, #1
        0xE5832000,  # str r2, [r3]
    )
    return guard + normalize + tramp


def build_stage_a_stub(va: int) -> bytes:
    """Stage-A (0x00024200)：Loader 加载 seg0 完成后的同步热补丁桩（8 字节栈对齐 + 保护 ip）。"""
    insns: list[int] = []
    cur = lambda: va + len(insns) * 4
    emit = insns.append

    emit(0xE1A06000)                           # mov  r6, r0        ; 执行被替换的原指令
    emit(0xE3560000)                           # cmp  r6, #0        ; 仅加载成功时打补丁
    emit(0x112FFF1E)                           # bxne lr
    emit(0xE92D503F)                           # push {r0-r5, ip, lr}
    emit(enc_movw(0, (TBL_PTRS_VA + 12) & 0xFFFF))
    emit(enc_movt(0, (TBL_PTRS_VA + 12) >> 16))
    emit(0xE5900000)                           # ldr  r0, [r0]      ; seg0 补丁表指针
    emit(0xE8B0001E)                           # ldmia r0!, {r1-r4} ; 双 32-bit 2.15 锚点
    emit(0xE5915000)                           # ldr  r5, [r1]
    emit(0xE1550002)                           # cmp  r5, r2
    idx_skip1 = len(insns); emit(0)            # bne  .skip
    emit(0xE5935000)                           # ldr  r5, [r3]
    emit(0xE1550004)                           # cmp  r5, r4
    idx_skip2 = len(insns); emit(0)            # bne  .skip

    lbl_hunk = cur()
    emit(0xE4901004)                           # ldr  r1, [r0], #4  ; dst_va (0 终止)
    emit(0xE3510000)                           # cmp  r1, #0
    idx_done = len(insns); emit(0)             # beq  .flush
    emit(0xE4902004)                           # ldr  r2, [r0], #4  ; byte_len
    emit(0xE0803002)                           # add  r3, r0, r2
    lbl_copy = cur()
    emit(0xE4D04001)                           # ldrb r4, [r0], #1
    emit(0xE4C14001)                           # strb r4, [r1], #1
    emit(0xE1500003)                           # cmp  r0, r3
    emit(enc_b(cur(), lbl_copy, cond=0x1))     # bne  .copy
    emit(0xE2800003)                           # add  r0, r0, #3    ; 4 字节对齐
    emit(0xE3C00003)                           # bic  r0, r0, #3
    emit(enc_b(cur(), lbl_hunk))               # b    .hunk

    lbl_flush = cur()
    emit(enc_b(cur(), LOADER_CACHE_FN, link=True))
    emit(0xF57FF04F)                           # dsb  sy
    emit(0xF57FF06F)                           # isb  sy

    lbl_skip = cur()
    emit(0xE8BD903F)                           # pop  {r0-r5, ip, pc}

    insns[idx_skip1] = enc_b(va + idx_skip1 * 4, lbl_skip, cond=0x1)
    insns[idx_skip2] = enc_b(va + idx_skip2 * 4, lbl_skip, cond=0x1)
    insns[idx_done]  = enc_b(va + idx_done  * 4, lbl_flush, cond=0x0)
    return struct.pack(f"<{len(insns)}I", *insns)


def build_stage_b_stub(va: int, enable_lz: bool = True) -> tuple[bytes, int, int, int]:
    """Stage-B：seg1 / (GVFF+Entry2) / seg2 三级热补丁执行器（enable_lz=True 时支持极简 LZ77 压缩流）。"""
    insns: list[int] = []
    cur = lambda: va + len(insns) * 4
    emit = insns.append

    # B1 入口 (0x00D24C04: 原 mov r0, r6)
    b1_va = cur()
    emit(0xE92D503F)
    emit(0xE3A00000)
    idx_bl1 = len(insns); emit(0)
    emit(0xE8BD503F)
    emit(0xE1A00006)
    emit(0xE12FFF1E)

    # B2 入口 (0x00D4018C: 原 mov r9, r0)
    b2_va = cur()
    emit(0xE92D503F)
    emit(0xE3A00001)
    idx_b23 = len(insns); emit(0)

    # B3 入口 (0x00D401CC: 原 mov r9, r0)
    b3_va = cur()
    emit(0xE92D503F)
    emit(0xE3A00002)
    lbl_b23 = cur()
    idx_bl23 = len(insns); emit(0)
    emit(0xE8BD503F)
    emit(0xE1A09000)
    emit(0xE12FFF1E)

    # 共享执行核心: stage_b_apply(r0 = idx in 0..2)
    lbl_apply = cur()
    emit(0xE92D4040)                           # push {r6, lr} (8 B 对齐)
    emit(enc_movw(1, TBL_PTRS_VA & 0xFFFF))
    emit(enc_movt(1, TBL_PTRS_VA >> 16))
    emit(0xE7910100)                           # ldr  r0, [r1, r0, lsl #2]
    emit(0xE8B0001E)                           # ldmia r0!, {r1-r4}
    emit(0xE5915000)                           # ldr  r5, [r1]
    emit(0xE1550002)                           # cmp  r5, r2
    idx_sk1 = len(insns); emit(0)
    emit(0xE5935000)                           # ldr  r5, [r3]
    emit(0xE1550004)                           # cmp  r5, r4
    idx_sk2 = len(insns); emit(0)

    lbl_hunk = cur()
    emit(0xE4901004)                           # ldr  r1, [r0], #4  ; dst_va
    emit(0xE3510000)                           # cmp  r1, #0
    idx_dn = len(insns); emit(0)               # beq  .flush
    emit(0xE4902004)                           # ldr  r2, [r0], #4  ; len / LZ_FLAG

    idx_lz = -1
    if enable_lz:
        emit(0xE3120102)                       # tst  r2, #0x80000000
        idx_lz = len(insns); emit(0)           # bne  .lz

    emit(0xE0803002)                           # add  r3, r0, r2
    lbl_cp = cur()
    emit(0xE4D04001)                           # ldrb r4, [r0], #1
    emit(0xE4C14001)                           # strb r4, [r1], #1
    emit(0xE1500003)                           # cmp  r0, r3
    emit(enc_b(cur(), lbl_cp, cond=0x1))
    lbl_align = cur()
    emit(0xE2800003)                           # add  r0, r0, #3
    emit(0xE3C00003)                           # bic  r0, r0, #3
    emit(enc_b(cur(), lbl_hunk))

    if enable_lz:
        lbl_lz = cur()
        emit(0xE4D03001)                       # ldrb r3, [r0], #1
        emit(0xE3530000)                       # cmp  r3, #0
        emit(enc_b(cur(), lbl_align, cond=0x0))
        emit(0xE3130080)                       # tst  r3, #0x80
        idx_match = len(insns); emit(0)        # bne  .match
        lbl_lit = cur()
        emit(0xE4D04001)                       # ldrb r4, [r0], #1
        emit(0xE4C14001)                       # strb r4, [r1], #1
        emit(0xE2533001)                       # subs r3, r3, #1
        emit(enc_b(cur(), lbl_lit, cond=0x1))
        emit(enc_b(cur(), lbl_lz))

        lbl_match = cur()
        emit(0xE4D04001)                       # ldrb r4, [r0], #1
        emit(0xE203307F)                       # and  r3, r3, #0x7F
        emit(0xE1A03203)                       # mov  r3, r3, lsl #4
        emit(0xE1833224)                       # orr  r3, r3, r4, lsr #4
        emit(0xE204400F)                       # and  r4, r4, #0x0F
        emit(0xE2844003)                       # add  r4, r4, #3
        emit(0xE0415003)                       # sub  r5, r1, r3
        lbl_mloop = cur()
        emit(0xE4D56001)                       # ldrb r6, [r5], #1
        emit(0xE4C16001)                       # strb r6, [r1], #1
        emit(0xE2544001)                       # subs r4, r4, #1
        emit(enc_b(cur(), lbl_mloop, cond=0x1))
        emit(enc_b(cur(), lbl_lz))

        insns[idx_lz]    = enc_b(va + idx_lz    * 4, lbl_lz,    cond=0x1)
        insns[idx_match] = enc_b(va + idx_match * 4, lbl_match, cond=0x1)

    lbl_flush = cur()
    emit(enc_b(cur(), SEG0_CACHE_FN, link=True))
    emit(0xE3A00000)
    emit(0xEE070F15)                           # mcr  p15, 0, r0, c7, c5, 0 (ICIALLU)
    emit(0xF57FF04F)                           # dsb  sy
    emit(0xF57FF06F)                           # isb  sy

    lbl_skip = cur()
    emit(0xE8BD8040)

    insns[idx_bl1]  = enc_b(va + idx_bl1  * 4, lbl_apply, link=True)
    insns[idx_b23]  = enc_b(va + idx_b23  * 4, lbl_b23)
    insns[idx_bl23] = enc_b(va + idx_bl23 * 4, lbl_apply, link=True)
    insns[idx_sk1]  = enc_b(va + idx_sk1  * 4, lbl_skip, cond=0x1)
    insns[idx_sk2]  = enc_b(va + idx_sk2  * 4, lbl_skip, cond=0x1)
    insns[idx_dn]   = enc_b(va + idx_dn   * 4, lbl_flush, cond=0x0)

    blob = struct.pack(f"<{len(insns)}I", *insns)
    assert va + len(blob) <= STAGE_B_LIMIT_VA, f"Stage-B 超出 seg0 空洞: {len(blob)} B"
    return blob, b1_va, b2_va, b3_va


def lcd_exposure_span(target: bytes) -> tuple[int, int] | None:
    """Locate the S3 exposure glyphs by descriptors, independent of film count.

    A reconstructed DAT has zero padding here. On a warm SD start the matching
    bytes need not be zero. Include all blank rows and the final space glyph.
    """
    from tools.classic_lcd_assets import EXPOSURE_FONT_HEIGHT, EXPOSURE_FONT_SPECS

    start, limit = 0x010EC7B0, 0x010ECFE0  # S3 SEG0_TAIL, exclusive end
    count = len(EXPOSURE_FONT_SPECS)
    stride = (EXPOSURE_FONT_HEIGHT + 3) & ~3
    for desc in range(start, limit - 8 * count + 1, 8):
        first = rd32(target, desc + 4)
        end = first + (count - 1) * stride + EXPOSURE_FONT_HEIGHT
        if first < desc + count * 8 or first % 4 or end > limit:
            continue
        if all(struct.unpack_from("<BBHI", target, desc + 8 * i)
               == (width, EXPOSURE_FONT_HEIGHT, 0, first + stride * i)
               for i, (_, width, _) in enumerate(EXPOSURE_FONT_SPECS)):
            return first, end
    return None


def extract_hunks(
    pure: bytes,
    target: bytes,
    ranges: list[tuple[int, int]],
    extra_patches: list[tuple[int, bytes]] = (),
    merge_gap: int = 8,
) -> list[tuple[int, bytes]]:
    merged: list[list[int]] = []
    for s, e in ranges:
        i = s
        while i < e:
            if pure[i] != target[i] and not is_excluded(i):
                rs = i
                while i < e and pure[i] != target[i] and not is_excluded(i):
                    i += 1
                if merged and rs - merged[-1][1] <= merge_gap and not any(is_excluded(x) for x in range(merged[-1][1], rs)):
                    merged[-1][1] = i
                else:
                    merged.append([rs, i])
            else:
                i += 1

    hunks = [(a, target[a:b]) for a, b in merged]
    for pva, pdata in extra_patches:
        for a, d in hunks:
            assert not (pva < a + len(d) and a < pva + len(pdata)), f"补丁地址重叠: {pva:#x} vs {a:#x}"
        hunks.append((pva, pdata))
    hunks.sort(key=lambda x: x[0])
    return hunks


def pack_patch_group(anchor1: tuple[int, int], anchor2: tuple[int, int], hunks: list[tuple[int, bytes]]) -> bytes:
    out = bytearray()
    out.extend(struct.pack("<4I", anchor1[0], anchor1[1], anchor2[0], anchor2[1]))
    for va, data in hunks:
        assert va != 0 and len(data) > 0
        out.extend(struct.pack("<2I", va, len(data)))
        out.extend(data)
        pad = (-len(data)) & 3
        if pad:
            out.extend(b"\x00" * pad)
    out.extend(struct.pack("<I", 0))
    return bytes(out)


def pack_lz_group(
    anchor1: tuple[int, int],
    anchor2: tuple[int, int],
    target: bytes,
    ranges: list[tuple[int, int]],
) -> bytes:
    out = bytearray()
    out.extend(struct.pack("<4I", anchor1[0], anchor1[1], anchor2[0], anchor2[1]))
    for s, e in ranges:
        raw = target[s:e]
        comp = lz_compress(raw)
        dec, end_i = lz_decompress(comp, 0)
        assert dec == raw and end_i == len(comp), f"LZ77 往返校验失败 @ {s:#x}"
        out.extend(struct.pack("<2I", s, LZ_FLAG | len(raw)))
        out.extend(comp)
        pad = (-len(comp)) & 3
        if pad:
            out.extend(b"\x00" * pad)
    out.extend(struct.pack("<I", 0))
    return bytes(out)


def simulate_apply_group(mem: bytearray, mini_img: bytes, tbl_va: int) -> bool:
    p = tbl_va
    a1, e1, a2, e2 = struct.unpack_from("<4I", mini_img, p)
    p += 16
    if rd32(mem, a1) != e1 or rd32(mem, a2) != e2:
        return False
    while True:
        dest = struct.unpack_from("<I", mini_img, p)[0]
        p += 4
        if dest == 0:
            break
        length = struct.unpack_from("<I", mini_img, p)[0]
        p += 4
        if length & LZ_FLAG:
            dec, end_p = lz_decompress(mini_img, p)
            assert len(dec) == (length & 0x7FFFFFFF)
            mem[dest : dest + len(dec)] = dec
            p = (end_p + 3) & ~3
        else:
            mem[dest : dest + length] = mini_img[p : p + length]
            p = (p + length + 3) & ~3
    return True


def build_fastboot_package(
    stock_sd: Path,
    fwup_dat: Path,
    target_boot: Path,
    out_dir: Path,
    use_lz: bool = True,
    verbose: bool = False,
    force_boot_source: int | None = None,
) -> dict:
    stock_boot_path = stock_sd / "ffboot.bin"
    ffsys_path = stock_sd / "ffsys.bin"
    for p in (stock_boot_path, ffsys_path, fwup_dat, target_boot):
        if not p.is_file():
            raise FileNotFoundError(f"缺少输入文件: {p}")

    pure = unpack_pure_flash_215(fwup_dat)
    target = target_boot.read_bytes()
    stock_boot = stock_boot_path.read_bytes()
    ffsys = ffsys_path.read_bytes()

    if len(target) != len(pure):
        raise ValueError(f"目标镜像长度异常: {len(target)} != {len(pure)}")

    # 1. 自动检查 seg0 尾洞可用空间并构建 3 段汇编桩
    enable_lz = use_lz and (not any(target[STAGE_B_LZ_VA:STAGE_B_LIMIT_VA]))
    stage_b_va = STAGE_B_LZ_VA if enable_lz else STAGE_B_RAW_VA

    if force_boot_source is not None:
        # 只为已核对的冷启动 Loader 启用手柄适配，完整 SD 镜像不走这里。
        read_source = struct.pack("<4I", enc_movw(3, BOOT_SOURCE_VA & 0xFFFF),
                                  enc_movt(3, BOOT_SOURCE_VA >> 16), 0xE5933000, 0xE3530001)
        for addr in (0x59C, 0x5E8, 0x66C):
            if pure[addr:addr+len(read_source)] != read_source:
                raise ValueError(f"快启 Loader 启动源判定不匹配 @ {addr:#x}")
    boot0_blob = build_boot0_trampoline(stock_boot, force_boot_source)
    stage_a_blob = build_stage_a_stub(STAGE_A_VA)
    stage_b_blob, b1_va, b2_va, b3_va = build_stage_b_stub(stage_b_va, enable_lz=enable_lz)

    assert BOOT0_VA + len(boot0_blob) <= STAGE_A_VA
    assert STAGE_A_VA + len(stage_a_blob) <= TBL_PTRS_VA
    assert rd32(pure, SEG0_HOOK_B1_VA) == 0xE1A00006
    assert rd32(pure, SEG0_HOOK_B2_VA) == 0xE1A09000
    assert rd32(pure, SEG0_HOOK_B3_VA) == 0xE1A09000
    assert rd32(pure, LOADER_STAGE_A_AT) == 0xE1A06000
    assert not any(target[stage_b_va : stage_b_va + len(stage_b_blob)]), "seg0 尾洞非全零！"

    # 2. 提取 4 组差分补丁表
    seg0_extra = [
        (stage_b_va, stage_b_blob),
        (SEG0_HOOK_B1_VA, struct.pack("<I", enc_b(SEG0_HOOK_B1_VA, b1_va, link=True))),
        (SEG0_HOOK_B2_VA, struct.pack("<I", enc_b(SEG0_HOOK_B2_VA, b2_va, link=True))),
        (SEG0_HOOK_B3_VA, struct.pack("<I", enc_b(SEG0_HOOK_B3_VA, b3_va, link=True))),
    ]
    seg0_ranges = [(0x00B51000, 0x010ED000)]
    exposure = lcd_exposure_span(target)
    if exposure:
        lo, hi = exposure
        seg0_ranges = [(0x00B51000, lo), (hi, 0x010ED000)]
        seg0_extra.append((lo, target[lo:hi]))
    h0 = extract_hunks(pure, target, seg0_ranges, extra_patches=seg0_extra, merge_gap=8)
    h1 = extract_hunks(pure, target, [(0x0156D000, 0x01D03000)], merge_gap=8)
    h3 = extract_hunks(pure, target, [(0x02658000, 0x030DC000)], merge_gap=8)

    if enable_lz:
        gvff_end = max(i for i in range(0x00614000, 0x00620000) if target[i] != 0) + 1
        e2_end   = max(i for i in range(0x00781000, 0x00790000) if target[i] != 0) + 1
        assert not any(pure[0x00614000:gvff_end]), "原厂 GVFF 尾洞非全零！"
        assert not any(pure[0x00781000:e2_end]), "原厂 Entry2 尾洞非全零！"
        # 确认 GVFF 与 Entry2 除尾洞外无额外差异
        assert pure[0x001E0000:0x00614000] == target[0x001E0000:0x00614000]
        assert pure[0x006F0000:0x00781000] == target[0x006F0000:0x00781000]
        g0 = pack_patch_group((0x00B51004, rd32(pure, 0x00B51004)), (SEG0_HOOK_B2_VA, rd32(pure, SEG0_HOOK_B2_VA)), h0)
        g1 = pack_patch_group((0x0156D004, rd32(pure, 0x0156D004)), (0x0156D01C, rd32(pure, 0x0156D01C)), h1)
        g2 = pack_lz_group((0x001E0000, rd32(pure, 0x001E0000)), (0x006F0000, rd32(pure, 0x006F0000)), target, [(0x00614000, gvff_end), (0x00781000, e2_end)])
        g3 = pack_patch_group((0x02658000, rd32(pure, 0x02658000)), (0x0265823C, rd32(pure, 0x0265823C)), h3)
    else:
        h2 = extract_hunks(pure, target, [(0x001E0000, 0x00620000), (0x006F0000, 0x00790000)], merge_gap=12)
        g0 = pack_patch_group((0x00B51004, rd32(pure, 0x00B51004)), (SEG0_HOOK_B1_VA, 0xE1A00006), h0)
        g1 = pack_patch_group((0x0156D004, rd32(pure, 0x0156D004)), (0x01751164, rd32(pure, 0x01751164)), h1)
        g2 = pack_patch_group((0x005B5E98, rd32(pure, 0x005B5E98)), (0x006F0000, rd32(pure, 0x006F0000)), h2)
        g3 = pack_patch_group((0x026581D0, rd32(pure, 0x026581D0)), (0x029D33E4, rd32(pure, 0x029D33E4)), h3)

    cursor = PATCH_DATA_START
    tbl0_va = cursor; cursor = (cursor + len(g0) + 3) & ~3
    tbl1_va = cursor; cursor = (cursor + len(g1) + 3) & ~3
    tbl2_va = cursor; cursor = (cursor + len(g2) + 3) & ~3
    tbl3_va = cursor; cursor = (cursor + len(g3) + 3) & ~3
    limit = SAFE_LIMIT_VA if enable_lz else 0x0003FF00
    assert cursor <= limit, f"快启补丁表超出安全空区: {cursor:#x} > {limit:#x}"

    mini_size = (cursor + 0xFFF) & ~0xFFF

    # 3. 组装迷你快启 ffboot.bin（复用原厂 72 KiB 内置 Flash 冷启动 Loader）
    mini = bytearray(mini_size)
    mini[0x00000000 : 0x00024000] = pure[0x00000000 : 0x00024000]
    struct.pack_into("<I", mini, 0x00000020, BOOT0_VA)
    assert rd32(mini, LOADER_STAGE_A_AT) == 0xE1A06000
    struct.pack_into("<I", mini, LOADER_STAGE_A_AT, enc_b(LOADER_STAGE_A_AT, STAGE_A_VA, link=True))

    mini[BOOT0_VA : BOOT0_VA + len(boot0_blob)] = boot0_blob
    mini[STAGE_A_VA : STAGE_A_VA + len(stage_a_blob)] = stage_a_blob
    struct.pack_into("<4I", mini, TBL_PTRS_VA, tbl1_va, tbl2_va, tbl3_va, tbl0_va)
    mini[tbl0_va : tbl0_va + len(g0)] = g0
    mini[tbl1_va : tbl1_va + len(g1)] = g1
    mini[tbl2_va : tbl2_va + len(g2)] = g2
    mini[tbl3_va : tbl3_va + len(g3)] = g3
    assert not any(mini[0x00011D20 : 0x00020000]), "Loader BSS/栈区 [0x11D20..0x20000) 非全零！"

    # 4. 五段字节级回环仿真验证（逐字节比对 + 非 2.15 锚点安全回退测试）
    sim = bytearray(pure)
    if exposure:
        lo, hi = exposure
        sim[lo:hi] = b"\xff" * (hi - lo)
    assert simulate_apply_group(sim, mini, tbl0_va)
    assert simulate_apply_group(sim, mini, tbl1_va)
    assert simulate_apply_group(sim, mini, tbl2_va)
    assert simulate_apply_group(sim, mini, tbl3_va)

    expected = bytearray(target)
    for s, e in EXCLUDED_RANGES:
        expected[s:e] = pure[s:e]
    for pva, pdata in seg0_extra:
        expected[pva : pva + len(pdata)] = pdata

    for name, s, e in (
        ("seg0",   0x00B51000, 0x010EE000),
        ("seg1",   0x0156D000, 0x01D03000),
        ("seg2",   0x02658000, 0x030DC000),
        ("GVFF",   0x001E0000, 0x00620000),
        ("Entry2", 0x006F0000, 0x00790000),
    ):
        assert sim[s:e] == expected[s:e], f"{name} 仿真回环校验失败！"

    bad = bytearray(pure)
    struct.pack_into("<I", bad, 0x00B51004, 0xDEADBEEF)
    assert not simulate_apply_group(bad, mini, tbl0_va)

    if verbose:
        for title, base_va, blob in (
            ("Boot-0 CPU / source", BOOT0_VA, boot0_blob[:-472]),
            ("Stage-A", STAGE_A_VA, stage_a_blob),
            ("Stage-B", stage_b_va, stage_b_blob),
        ):
            print(f"\n--- {title} ({base_va:#010x}..{base_va+len(blob):#010x}) ---")
            for off in range(0, len(blob), 4):
                va = base_va + off
                w = struct.unpack_from("<I", blob, off)[0]
                print(f"  {va:#010x}: {w:08x}  {dis(w, va)}")

    # 5. 落盘并生成 SHA256SUMS.txt
    out_dir.mkdir(parents=True, exist_ok=True)
    out_boot = out_dir / "ffboot.bin"
    out_sys = out_dir / "ffsys.bin"
    out_boot.write_bytes(mini)
    out_sys.write_bytes(ffsys)

    boot_sha = hashlib.sha256(mini).hexdigest()
    sys_sha = hashlib.sha256(ffsys).hexdigest()
    (out_dir / "SHA256SUMS.txt").write_text(
        f"{boot_sha}  ffboot.bin\n{sys_sha}  ffsys.bin\n",
        encoding="ascii",
    )
    return {
        "out_dir": str(out_dir),
        "mini_size": len(mini),
        "mode": "LZ77" if enable_lz else "RAW",
        "end_va": cursor,
        "headroom_to_kernel": 0x40000 - cursor,
        "boot_sha256": boot_sha,
        "sys_sha256": sys_sha,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stock-sd", type=Path, required=True, help="含原版 X-H1 2.15 ffboot.bin 与 ffsys.bin 的目录")
    parser.add_argument("--fwup-dat", type=Path, required=True, help="官方 X-H1 2.15 升级包 FWUP0015.DAT")
    parser.add_argument("--target-boot", type=Path, required=True, help="目标 51 MB 完整增强版 ffboot.bin")
    parser.add_argument("--out", type=Path, required=True, help="输出快启包目录")
    parser.add_argument("--no-lz", action="store_true", help="禁用 LZ77 压缩流，强制使用原样拷贝模式")
    parser.add_argument("--force-boot-source", type=lambda v: int(v, 0), choices=(1,),
                        help="VPB-XH1 增能手柄兼容快启，主核将启动源设为 1。省略时保留原快启行为")
    parser.add_argument("--verbose", action="store_true", help="打印各汇编桩反汇编明细")
    args = parser.parse_args()

    info = build_fastboot_package(
        args.stock_sd.resolve(),
        args.fwup_dat.resolve(),
        args.target_boot.resolve(),
        args.out.resolve(),
        use_lz=not args.no_lz,
        verbose=args.verbose,
        force_boot_source=args.force_boot_source,
    )
    print(f"X-H1 2.15 Ultimate 快启包（{info['mode']}）构建并 5 段回环验证通过 -> {info['out_dir']}")
    if args.force_boot_source is not None:
        print("  VPB-XH1 增能手柄兼容快启已启用，主核启动源为 1")
    print(f"  ffboot.bin : {info['mini_size']:,} B ({info['mini_size'] // 1024} KiB, 尾址 {info['end_va']:#08x}, 距 0x40000 富余 {info['headroom_to_kernel']:,} B)")
    print(f"  ffboot SHA : {info['boot_sha256']}")
    print(f"  ffsys  SHA : {info['sys_sha256']}")


if __name__ == "__main__":
    main()
