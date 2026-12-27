"""Add persistent I.Q. photo effects to the 2026-12-26 X-H1 2.15 v1.1.7 fastboot."""
from __future__ import annotations

import argparse
import hashlib
from pathlib import Path
import struct
import subprocess
import tempfile
import zipfile

import build_fastboot as fb
import film_selection as fs
import patch_xh1_ultimate as ultimate
from patch_xh1_film_suite import (
    MSG_EXT_BASE_REFS, MSG_EXT_MAX_F78_REFS, MSG_EXT_MAX_F79_REFS,
    build_msg_ext_entry, patch_movw_imm_preserve_reg, patch_movw_movt_addr, wr_u32,
)

ROOT = Path(__file__).resolve().parent
DEFAULT_ZIG = ROOT.parent / "analysis/stage_m_armv7/toolchain/zig-x86_64-windows-0.15.2/zig.exe"
BOOT_HASH = "36a47388f4be82393a413d887591ebfda6b24d7684a72ae313ad867651fef7d1"
SYS_HASH = "d9fc088f618e529dc8a69417762a9a35b6df3f3d844ef26e3ee01a10287eb693"
STOCK_HASH = "fb00fe1ad3b76ed228fe949d2cf4479a9b6307ca7cbfd8829c6179cb28f063c0"
# 0x2D0/1 have vacant storage slots but the UI supplies synthetic readbacks.
MIST, STAMP, HALO = 0x350, 0x351, 0x352
# IDs 0x356, 0x357 and 0x35d override the stored value on menu entry.
GRAIN, LEAK, STYLE, RATE = 0x49b, 0x496, 0x497, 0x495
STOCK_GRAIN = 0x012f32fb
BUSY = 0x0156CF08
# 0xD2B894/0xD2B8F0 use bytes 0..15 of each 32-byte secondary record.
# Keep record 0 (legacy favorites), 1 (F-Log) and C1-C7 at 0xF24 intact.
OFFSET = 0xE64 + 2*32 + 16
PERSIST = 0x013872CC + OFFSET
TAG = 0x5846
GET_BODY = 0x01B218E0
SD_HOOK, OPEN = 0x00D33A88, 0x00D36008
# seg0 code and read-only data lose write access before B1 (D4101C).
# Install the fixed entry points in A. These slots are in seg0 writable
# data, before the BSS zero fill starting at 010ED000.
READ_ENTRY, WRITE_ENTRY, SLOT_LITERAL = 0xe78eb4, 0xe78eba, 0xe78fd0
FILE_ENTRY, SLOTS = 0xe78ff8, 0x10ecfd8
INITIAL_SLOTS = struct.pack("<3I", 0xc10a80, 0xc06014, OPEN)
SEG0_RO = (0xb51000, 0x10c7000)
SEG1_RO = (0x156d000, 0x1cd1000)
MODULE, MODULE_SIZE, STATUS = 0x00782C00, 7168, 0x00784880
PENDING, READY = 0xa6a6a6a6, 1
JPEG = 0x0179A130
CODE, CODE_LIMIT = 0x02D63100, 0x02D63FE0
OLD_MSG, MSG = 0x0078D3C0, 0x00781400
CAP_END = 0x0078EF98
VAL, DISP = OLD_MSG, 0x0078D490
NODES = (0x0078D980, 0x0078DAC0, 0x0078DC00)
LABELS = ("黑柔", "时间水印", "关", "轻", "标准", "强", "复古日期", "小号日期加时分", "红光晕 未载入", "弱", "自动")
HALO_SUFFIX = MSG + (81+8)*66 + 2*len("红光晕")
LIMIT = 0x32000
# The trusted bootstrap is staged beyond the 200 KiB image, below the OS.
SD_LOADER, SD_CODE, SD_END = LIMIT, 0x33000, 0x37000
# Keep the whole 200 KiB area for the release loader and its native packets.
# Two extra preloaded pages are reserved only for bundled photo processing.
BUNDLE_CODE, BUNDLE_END, BUNDLE_TAG = LIMIT, 0x34000, b"FX17ARM2"
BUNDLE_CODE_118, BUNDLE_END_118, BUNDLE_TAG_118 = 0x34000, 0x36000, b"FX18ARM1"
FLOG_KEY = 0x5a
ASPECT_CODE, ASPECT_LIMIT, ASPECT_MAGIC = 0x02d63100, 0x02d63fe0, 0x41535038
CONV15 = 0x10ecc40
IQ_SIZE_NODE, Q_SIZE_NODE = 0x00f67ac0, 0x00f9ec50
OLD_SIZE_VALS, OLD_SIZE_DISP = 0x00f3e1a0, 0x00f3e230
SIZE_VALS, SIZE_DISP, CAP15 = 0x00786620, 0x007866a0, 0x007869a0
CAP_INDEX_240_ENTRY, STOCK_CAP_240 = 0x0078e980, 0x00f17d90
D1_TABLE, D2_TABLE = 0x0172c570, 0x01734ea8
XPAN_MAX_CMP = 0x00e78cac
TONES_118, TONES2_118 = 0x00783240, 0x00780400
ASPECT_LABELS = ("L 4:3", "L 65:24", "M 4:3", "M 65:24", "S 4:3", "S 65:24")
BEAUTY, BEAUTY_KEY = 0x494, 0x63
BEAUTY_OFFSET, BEAUTY_PERSIST, BEAUTY_TAG = OFFSET + 4, PERSIST + 4, 0x5942
BEAUTY_LABELS = ("人像美颜", "自然柔肤", "柔光磨皮")
BEAUTY_NODE_VA = 0x0078fc60  # 0x0078fc60..0x0078fea0 (576 B 空洞: 节点32 + vals 32 + disp 192 = 256 B)
ASPECT_ICON_FIRST, ICO_EXT_OLD_MAX, ICO_EXT_NEW_MAX = 0xff000c07, 0x0c06, 0x0c0c
ASPECT_ICON_TABLE_VA = 0x00781390  # 0x00781000 + (0x0c07 - 0x0bbb) * 12 = 0x00781390 (6 x 12 = 72 B)
ASPECT_GVFF_CAVES = (
    (0x00784240, 0x00784880),  # 1,600 B (紧邻 TONES_118 尾部, 装 804+776=1,580 B)
    (0x0078efe0, 0x0078f4b0),  # 1,232 B (避开 CAP 索引尾部)
    (0x00780c00, 0x00781000),  # 1,024 B (紧邻 TONES2_118 尾部)
    (0x0061ad88, 0x0061b148),  #   960 B (原厂 GVFF 段 XIS1 尾部)
    (0x0078e5c0, 0x0078e8b0),  #   752 B
)
STATUS_240_ENTRY, STATUS_240_STOCK, STATUS_240_SUB, STATUS_240_HIDE = 0x0173d1a8, 0x01743adc, 0x01743b40, 0x017485cc
IQ_51_SENTINEL_VA = 0x0173c2a8
APP_READY, READY_BODY, READY_END = 0x157a0b8, 0x1b21b48, 0x1b21ba0
CORE_READY, PAGE_MARKER = 0x35353535, 0x5848314b
MIST_SUFFIX = MSG + 81*66 + 2*len(LABELS[0])
STAMP_SUFFIX = MSG + 82*66 + 2*len(LABELS[1])
SD_LABELS = tuple(s+" 未载入" if i < 2 else s for i, s in enumerate(LABELS))
FILM_LABELS = SD_LABELS + ("银盐颗粒 未载入", "细柔", "电影", "粗粒", "重度",
                          "胶片漏光 未载入", "漏光风格", "漏光概率", "随机", "边缘",
                          "暖橙", "红色", "齿孔", "100%", "50%", "25%")
GRAIN_SUFFIX = MSG + (81+11)*66 + 2*len("银盐颗粒")
BUNDLED_LABELS = tuple(s.removesuffix(" 未载入") for s in FILM_LABELS)
LEAK_SUFFIX = MSG + (81+16)*66 + 2*len("胶片漏光")
LIGHT, TONES = 0x785d00, 0x783000
CAP5, CONV5 = 0x78e580, 0x10ecbc0
CONV3, CONV4 = 0x10ecf44, 0x10ecf84
MUSL_SHA = "26f3ae83a89a52640f3979df81eb50a431e75c83d5c18f1487325a39ee84fb73"



def check(ok: bool, message: str) -> None:
    if not ok:
        raise ValueError(message)


def words(*values: int) -> bytes:
    return struct.pack(f"<{len(values)}I", *values)


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_base(path: Path) -> tuple[bytes, bytes]:
    with zipfile.ZipFile(path) as z:
        data = []
        for n, size, sha in (("ffboot.bin", LIMIT, BOOT_HASH), ("ffsys.bin", 2048, SYS_HASH)):
            check(z.namelist().count(n) == 1 and z.getinfo(n).file_size == size, f"Unexpected {n}")
            raw = z.read(n)
            check(digest(raw) == sha, f"Wrong v1.1.7 revision: {n}")
            data.append(raw)
    return data[0], data[1]


def expand(stock: bytes, mini: bytes) -> bytes:
    check(digest(stock) == STOCK_HASH, "Expected X-H1 2.15 stock SD")
    image = bytearray(stock)
    if len(mini) == BUNDLE_END and mini.endswith(BUNDLE_TAG):
        image[BUNDLE_CODE:BUNDLE_END] = mini[BUNDLE_CODE:BUNDLE_END]
    elif len(mini) == BUNDLE_END_118 and mini.endswith(BUNDLE_TAG_118):
        image[BUNDLE_CODE_118:BUNDLE_END_118] = mini[BUNDLE_CODE_118:BUNDLE_END_118]
    elif len(mini) == LIMIT and mini.endswith(b"FX17BND2"):
        # Preserve the original test layout for offline comparisons.
        image[0x30000:LIMIT] = mini[0x30000:LIMIT]
    for p in sorted(struct.unpack_from("<4I", mini, fb.TBL_PTRS_VA)):
        check(fb.simulate_apply_group(image, mini, p), f"Stage anchor mismatch at {p:#x}")
    return bytes(image)


def compile_effects(zig: Path, *, external: bool = False, film: bool = False,
                    highlight: bool = False, selector: bool = False) -> bytes:
    check(not selector or film, "Film selection requires the SD film build")
    start, end = (fs.CORE if selector else SD_CODE, SD_END) if external else (CODE, CODE_LIMIT)
    check(not film or external, "Film effects require the external SD kernel")
    check(not highlight or film, "Highlight mist requires the film effects kernel")
    return compile_thumb(zig, "photo_effects", "photo_effects.c", start, end, film=film,
                         highlight=highlight)


def compile_loader(zig: Path, code: bytes, tables: bytes, *, film: bool = False,
                   selector: bool = False) -> bytes:
    """Use the unmodified public-domain SHA-256 implementation bundled with Zig."""
    path = zig.resolve().parent / "lib/libc/musl/src/crypt/crypt_sha256.c"
    raw = path.read_bytes()
    check(digest(raw) == MUSL_SHA, "Expected bundled musl from the project's Zig 0.15.2")
    source = raw.decode("ascii")
    sha = source[source.index("/* public domain sha256 implementation"):source.index("static const unsigned char b64")]
    loader, start = (fs.LOADER, fs.CORE) if selector else (SD_LOADER, SD_CODE)
    constants = dict(CODE_ADDR=start, CODE_END=SD_END, CODE_LEN=len(code),
                     PAGE_MARKER=PAGE_MARKER, CORE_READY=CORE_READY, STATE_ADDR=STATUS,
                     TABLE_ADDR=TONES if film else MODULE, TABLE_LEN=len(tables), MIST_END=MIST_SUFFIX,
                     STAMP_END=STAMP_SUFFIX, HALO_END=HALO_SUFFIX)
    if film:
        constants.update(GRAIN_END=GRAIN_SUFFIX, LEAK_END=LEAK_SUFFIX)
    if selector:
        for name in ("GRAIN_END", "LEAK_END", "MIST_END", "STAMP_END", "HALO_END"):
            constants[name] += fs.MSG-MSG
    header = "".join(f"#define {k} {v:#x}u\n" for k, v in constants.items())
    for name, data in (("code", code), ("table", tables)):
        value = ", ".join(map(str, hashlib.sha256(data).digest()))
        header += f"static const uint8_t {name}_sha[32] = {{{value}}};\n"
    return compile_thumb(zig, "start_module", "sd_effect_loader.c", loader, fs.MENU_CODE if selector else start,
                         {"pack.h": header, "musl_sha256.h": sha}, film=film)


def compile_thumb(zig: Path, symbol: str, filename: str, start: int, end: int,
                  headers: dict[str, str] | None = None, *, film: bool = False,
                  highlight: bool = False, tones_addr: int = TONES,
                  tones2_addr: int | None = None) -> bytes:
    """Only one fixed-address, non-writable ELF load region. No host runtime."""
    src = ROOT / "xh1_computational_engine/armv7" / filename
    with tempfile.TemporaryDirectory() as tmp:
        for name, text in (headers or {}).items():
            (Path(tmp)/name).write_text(text, encoding="ascii")
        ld = Path(tmp) / "effects.ld"
        ld.write_text(f"""
ENTRY({symbol})
PHDRS {{ effects PT_LOAD FLAGS(5); }}
SECTIONS {{
  . = {start:#x};
  .text : {{ KEEP(*(.text.entry)) *(.text*) *(.rodata*) }} :effects
  .data : {{ *(.data*) *(.bss*) }} :effects
  ASSERT(SIZEOF(.data) == 0, "unexpected static storage")
  /DISCARD/ : {{ *(.ARM.exidx*) *(.ARM.extab*) *(.comment*) }}
}}
""", encoding="ascii")
        subprocess.run([
            str(zig.resolve()), "cc", "-target", "thumb-freestanding-eabi", "-mcpu=cortex_a9",
            "-mthumb", "-mfloat-abi=soft", "-Oz", "-ffreestanding", "-fno-builtin",
            "-fno-strict-aliasing", "-fno-stack-protector", "-fno-unwind-tables",
            "-nostdlib", "-Wall", "-Wextra", "-Werror", "-Wl,-T,effects.ld", f"-Wl,-e,{symbol}", "-I.",
            *([f"-DLIGHT_ADDR={LIGHT}", f"-DTONES_ADDR={tones_addr}", f"-DSTOCK_GRAIN={STOCK_GRAIN}",
               "-DFILM_FX=1"] if film else []),
            *([f"-DTONES2_ADDR={tones2_addr}"] if tones2_addr is not None else []),
            *(["-DHIGHLIGHT_MIST=1"] if highlight else []),
            str(src), "-o", "effects.elf",
        ], check=True, cwd=tmp)
        data = (Path(tmp) / "effects.elf").read_bytes()
    entry, phoff = struct.unpack_from("<II", data, 24)
    phsize, count = struct.unpack_from("<HH", data, 42)
    segments = [struct.unpack_from("<8I", data, phoff + i*phsize) for i in range(count)]
    seg, = [s for s in segments if s[0] == 1]
    _, offset, addr, _, size, mem, flags, _ = seg
    check(data[:6] == b"\x7fELF\x01\x01" and struct.unpack_from("<H", data, 18)[0] == 40,
          "Expected little-endian ARM32")
    check(addr == start and entry == start + 1 and size == mem and flags == 5,
          f"Unexpected ELF layout {entry:#x} {seg}")
    blob = data[offset:offset+size] + bytes(-size % 4) + (b"BM3!" if highlight else b"") + b"FX17"
    check(len(blob) <= end - start, f"{symbol} code overflow: {len(blob)}")
    return blob


def install_menu(image: bytearray, labels_text=LABELS, *, film: bool = False,
                 selector: bool = False, v118: bool = False) -> None:
    # Move the resource block as a unit. Its original 81 IDs and payloads are stable.
    orig = bytes(image)
    msg = fs.MSG if selector else MSG
    if selector:
        labels_text += fs.LABELS
    if v118:
        labels_text += ASPECT_LABELS + BEAUTY_LABELS
    labels = orig[OLD_MSG:OLD_MSG + 81*66] + b"".join(
        build_msg_ext_entry(t, (0, 0, 30, 36, 48)) for t in labels_text)
    msg_limit = TONES_118 if v118 else (TONES if film else MODULE)
    check(not any(orig[msg:msg+len(labels)]) and msg + len(labels) <= msg_limit,
          f"MSG space: end={msg+len(labels):#x} limit={msg_limit:#x}")
    image[msg:msg+len(labels)] = labels
    for va in MSG_EXT_BASE_REFS:
        patch_movw_movt_addr(image, va, OLD_MSG, msg, "photo effects MSG_EXT")
    for refs, old in ((MSG_EXT_MAX_F79_REFS, 0xfc5), (MSG_EXT_MAX_F78_REFS, 0xfc4)):
        for va in refs:
            patch_movw_imm_preserve_reg(image, va, old, old+len(labels_text), "photo effects labels")

    # Reclaim only the relocated text and old I.Q. lists. Keep all capability
    # addresses intact, extending the index into the freed I.Q. parent tables.
    iq = ultimate.IQ_MENU_NODE_VA
    old_v, old_d = struct.unpack_from("<II", orig, iq+20)
    check((old_v, old_d) == (0x78efa0, 0x78f060) and not any(orig[CAP_END:old_v]), "I.Q. base")
    image[OLD_MSG:OLD_MSG+81*66] = bytes(81*66)
    image[old_v:0x78f4b0] = bytes(0x78f4b0-old_v)
    caps = [(MIST, 0xf158dc), (STAMP, 0xf162a8), (HALO, 0xf158dc)]
    disp, nodes = DISP, NODES
    inserts = []
    parent_conv = fb.rd32(orig, ultimate.SEG0_CONV_INDEX_VA + 8*4)
    # v1.1.8: 将非空闲的 F-Log 父菜单键 0xF2 迁移到四表全空的 0x5A。
    orig_parent = bytearray(orig)
    key = 0xf2
    if v118:
        check(fb.rd32(orig, 0x173b8fc + FLOG_KEY*4) == 0x173c8b4
              and fb.rd32(orig, 0x173ddac + FLOG_KEY*4) == 0x1748448
              and fb.rd32(orig, 0xc3ec94 + FLOG_KEY*4) == 0xc3f2a4
              and struct.unpack_from("<4I", orig, parent_conv + FLOG_KEY*16) == (0x7ffffffe,)*4,
              f"Reserved F-Log parent key {FLOG_KEY:#x}")
        flog_key_va = old_v + 7*8
        check(struct.unpack_from("<2I", orig_parent, flog_key_va) == (0xf2, 0x78f4b0),
              "Unexpected F-Log IQ row 7")
        struct.pack_into("<I", orig_parent, flog_key_va, FLOG_KEY)
        key = FLOG_KEY
    # Parent keys have their own native status dispatch, independent of the
    # child setting IDs. 0xf0 consults film BKT (0x26c), 0xfb consults 0x31.
    # Use vacant keys on both status paths, leaving the journal IDs intact.
    controls = ((MIST, 0x5c, 0, (2, 3, 4, 5)), (HALO, 0x5d, 8, (2, 9, 5, 10)),
                (STAMP, 0x5e, 1, (2, 6, 7)))
    if film:
        controls += ((GRAIN, 0x5f, 11, (2, 12, 13, 14, 15)), (LEAK, 0x60, 16, (2, 9, 5)),
                     (STYLE, 0x61, 17, (19, 20, 21, 22, 23)), (RATE, 0x62, 18, (24, 25, 26)))
        disp = 0x78d4c0
        nodes = tuple((0x78daa0 if selector else 0x78da80) + 0x180*i for i in range(len(controls)))
        cap5 = orig[0xf158dc:0xf158dc+48] + words(4, 0x1010101, 0x1010101, 0x7ffffffe, 0, 0)
        check(not any(image[CAP5:CAP5+len(cap5)]), "Capability space")
        image[CAP5:CAP5+len(cap5)] = cap5
        caps += [(GRAIN, CAP5), (LEAK, 0xf162a8), (STYLE, CAP5), (RATE, 0xf162a8)]
    if v118:
        caps.append((BEAUTY, 0xf162a8))
    index = b"".join(words(*entry) for entry in caps) + words(0, 0)
    image[CAP_END:CAP_END+len(index)] = index
    for i, (item, subkey, label, names) in enumerate(controls):
        check(fb.rd32(orig, 0x173b8fc + subkey*4) == 0x173c8b4
              and fb.rd32(orig, 0x173ddac + subkey*4) == 0x1748448
              and fb.rd32(orig, 0xc3ec94 + subkey*4) == 0xc3f2a4
              and struct.unpack_from("<4I", orig, parent_conv + subkey*16) == (0x7ffffffe,)*4,
              f"Reserved I.Q. parent key {subkey:#x}")
        node = nodes[i]
        choices = b"".join(words(n, 0) for n in range(len(names))) + words(0x7ffffffe, 0)
        texts = b"".join(words(0, 0xfc6+n, 0xfc6+n) + bytes(36) for n in names) + b"\xff"*48
        screen = 0x38e + (item - MIST if i < 3 else i)
        child = words(0x42, item, 8, 0, iq, node+32, node+32+len(choices), screen) + choices + texts
        check(not any(image[node:node+len(child)]) and node+len(child) < 0x78e8b0, "Child space")
        image[node:node+len(child)] = child
        inserts.append((key, subkey, node, (0x5cb, 0xfc6+label, *([0]*10))))
        key = subkey
    if selector:
        inserts.append((key, fs.KEY, fs.MANAGER, (0x5cb, 0xfc6+len(FILM_LABELS), *([0]*10))))
    if v118:
        # 美颜 (BEAUTY=0x494, key=0x63): 挂在 I.Q. 末尾，使用已核实四表全空的 0x63 与 0x0078FC60 洞区
        check(fb.rd32(orig, 0x173b8fc + BEAUTY_KEY*4) == 0x173c8b4
              and fb.rd32(orig, 0x173ddac + BEAUTY_KEY*4) == 0x1748448
              and fb.rd32(orig, 0xc3ec94 + BEAUTY_KEY*4) == 0xc3f2a4
              and struct.unpack_from("<4I", orig, parent_conv + BEAUTY_KEY*16) == (0x7ffffffe,)*4,
              f"Reserved Beauty parent key {BEAUTY_KEY:#x}")
        b_lbl = 0xfc6 + len(BUNDLED_LABELS) + len(ASPECT_LABELS)
        b_names = (0xfc6 + 2, b_lbl + 1, b_lbl + 2)  # 关 / 自然柔肤 / 柔光磨皮
        b_choices = b"".join(words(n, 0) for n in range(3)) + words(0x7ffffffe, 0)
        b_texts = b"".join(words(0, m, m) + bytes(36) for m in b_names) + b"\xff"*48
        b_child = words(0x42, BEAUTY, 8, 0, iq, BEAUTY_NODE_VA+32, BEAUTY_NODE_VA+32+len(b_choices), 0x395) + b_choices + b_texts
        check(not any(image[BEAUTY_NODE_VA:BEAUTY_NODE_VA+len(b_child)]) and BEAUTY_NODE_VA+len(b_child) <= 0x78fea0,
              "Beauty node cave overflow")
        image[BEAUTY_NODE_VA:BEAUTY_NODE_VA+len(b_child)] = b_child
        inserts.append((key, BEAUTY_KEY, BEAUTY_NODE_VA, (0x5cb, b_lbl, *([0]*10))))
    vals, displays = ultimate.expand_parent_menu_tables(orig_parent, old_v, old_d, inserts)
    if v118:
        # 30 行 + 终止行 = 31 行：vals 放进 0x78fd60 (248 B)，displays 占 0x78d3c0 (1,488 B)
        vals_va = BEAUTY_NODE_VA + 0x100
        disp_va = VAL
        check(vals_va + len(vals) <= 0x78fea0 and disp_va + len(displays) <= nodes[0], "Parent space (v118)")
        check(not any(image[vals_va:vals_va+len(vals)]), "IQ_VALS_118 cave occupied")
        image[vals_va:vals_va+len(vals)] = vals
        image[disp_va:disp_va+len(displays)] = displays
        struct.pack_into("<II", image, iq+20, vals_va, disp_va)
    else:
        check(VAL+len(vals) <= disp and disp+len(displays) <= nodes[0], "Parent space")
        image[VAL:VAL+len(vals)] = vals
        image[disp:disp+len(displays)] = displays
        struct.pack_into("<II", image, iq+20, VAL, disp)

    # The fourth word is one-based. A real second word would open a sub-dialog.
    conv = b"".join(words(i, 0x7ffffffe, i, i+1) for i in range(4)) + words(*([0xffff]*4))
    check(orig[CONV3:CONV4] == conv[:48] + conv[-16:], "Unexpected three-choice table")
    check(not any(orig[CONV4:CONV4+len(conv)]), "Conversion table space")
    image[CONV4:CONV4+len(conv)] = conv
    if film:
        conv5 = conv[:-16] + words(4, 0x7ffffffe, 4, 5) + conv[-16:]
        check(not any(orig[CONV5:CONV5+len(conv5)]), "Five-value conversion table space")
        image[CONV5:CONV5+len(conv5)] = conv5
    for item, _, _, names in controls:
        table = {3: CONV3, 4: CONV4, 5: CONV5}[len(names)]
        check(fb.rd32(image, 0x172c570 + (item-9)*4) == 0x1733884, "Expected generic dispatch")
        check(fb.rd32(image, 0x1734ea8 + (item-13)*4) == 0x173a6e0, "Expected generic readback")
        wr_u32(image, ultimate.SEG0_CONV_INDEX_VA + item*4, table, 0, "conversion")
        wr_u32(image, ultimate.SEG0_NVRAM_READ_TBL + (item-1)*4, READ_ENTRY+1, 0xc10a80, "getter")
        wr_u32(image, ultimate.SEG0_NVRAM_WRITE_TBL + (item-1)*4, WRITE_ENTRY+1, 0xc06014, "setter")
    if v118:
        check(fb.rd32(image, 0x172c570 + (BEAUTY-9)*4) == 0x1733884, "Expected generic beauty dispatch")
        check(fb.rd32(image, 0x1734ea8 + (BEAUTY-13)*4) == 0x173a6e0, "Expected generic beauty readback")
        wr_u32(image, ultimate.SEG0_CONV_INDEX_VA + BEAUTY*4, CONV3, 0, "beauty conversion")


def checksum(data: bytes) -> int:
    # FNV-1a catches incorrect resource packs. Nothing in them is executable.
    value = 0x811c9dc5
    for x in data:
        value = ((value ^ x) * 0x01000193) & 0xffffffff
    return value


def effect_module() -> bytes:
    """1 KiB source response, three 2 KiB tables for weak, strong and adaptive glow."""
    blob = bytearray()
    for cr in range(16):
        for y in range(64):
            # Cool highlights contribute less than neutral or tungsten light.
            source = min(1.0, max(0.0, (4*y + 2 - 208) / 44))
            blob.append(round(255 * source**2 * min(1.0, (cr+1)/8)))
    for peak, knee, rolloff in ((32, 208, 1.45), (64, 222, 1.25), (56, 174, 1.90)):
        for y in range(32):
            background = max(0.0, 1.0 - (8*y + 4) / knee)
            for energy in range(64):
                gain = 1 - (1 - energy/63)**2
                blob.append(round(peak * gain * background**rolloff))
    check(len(blob) == MODULE_SIZE, "Invalid resource layout")
    return bytes(blob)


def dispatch(zig: Path, code: bytes, module: bytes, loader: bytes = b"", *,
             film: bool = False, selector: bool = False, bundled: bool = False,
             bundle_code: int = BUNDLE_CODE, bundle_end: int = BUNDLE_END) -> tuple[bytes, int, int, int]:
    src = ROOT / "xh1_computational_engine/armv7/photo_dispatch.S"
    defines = dict(PERSIST_ADDR=PERSIST, RECORD_OFFSET=OFFSET, PHOTO_CODE=CODE,
                   FIRST_WORD=fb.rd32(code, 0), LAST_WORD=fb.rd32(code, len(code)-4),
                   LAST_OFFSET=len(code)-4, MODULE_ADDR=MODULE, MODULE_LEN=MODULE_SIZE,
                   HALO_SUFFIX=HALO_SUFFIX, STATUS_ADDR=STATUS, PENDING_WORD=PENDING, MODULE_SUM=checksum(module))
    if film:
        defines["FILM_FX"] = 1
    if bundled:
        check(film and not loader and not selector and 4096 < len(code) <= 8192
              and bundle_code+8192 == bundle_end, "Unexpected bundled kernel layout")
        defines.update(BUNDLED_FX=1, PHOTO_CODE=bundle_code, CORE_READY=CORE_READY,
                       CORE_PAGE_OFF=(bundle_code >> 10)-1, PHOTO_LEN=len(code), PHOTO_SUM=checksum(code))
    if loader:
        boot = fs.LOADER if selector else SD_LOADER
        defines.update(SD_KERNEL=1, PHOTO_CODE=fs.CORE if selector else SD_CODE, CORE_READY=CORE_READY,
                       BOOT_LOADER=boot, BOOT_DESC_OFF=(boot>>10)-1, BOOT_FIRST=fb.rd32(loader, 0),
                       BOOT_LAST_OFF=len(loader)-4, BOOT_END=fb.rd32(loader, len(loader)-4))
    with tempfile.TemporaryDirectory() as tmp:
        ld = Path(tmp) / "dispatch.ld"
        ld.write_text(f"""
ENTRY(get_item)
PHDRS {{ dispatch PT_LOAD FLAGS(5); }}
journal = 0xd420fc;
jpeg_resume = {JPEG+4:#x};
open_file = {OPEN:#x};
stat_file = 0xd35f8c;
read_file = 0xd36164;
close_file = 0xd360f8;
SECTIONS {{
  . = {GET_BODY:#x};
  .text : {{
    *(.text*)
    LONG(set_item)
    LONG(jpeg_gate)
    LONG({"0" if bundled else "sd_open"})
  }} :dispatch
  /DISCARD/ : {{ *(.ARM.exidx*) *(.ARM.extab*) *(.comment*) }}
}}
""", encoding="ascii")
        subprocess.run([
            str(zig.resolve()), "cc", "-target", "arm-freestanding-eabi", "-mcpu=cortex_a9",
            "-mfloat-abi=soft", "-nostdlib", "-Wl,-T,dispatch.ld", "-Wl,-e,get_item",
            *(f"-D{k}={v:#x}" for k, v in defines.items()), str(src), "-o", "dispatch.elf",
        ], check=True, cwd=tmp)
        elf = (Path(tmp) / "dispatch.elf").read_bytes()
        ph, = struct.unpack_from("<I", elf, 28)
        _, offset, addr, _, size, mem, flags, _ = struct.unpack_from("<8I", elf, ph)
        check(addr == GET_BODY and flags == 5 and size == mem, "Unexpected seg1 ELF")
        raw = elf[offset:offset+size]
    data = raw[:-12]
    setter, gate, load = struct.unpack("<3I", raw[-12:])
    check(len(data) <= 416 and fb.rd32(data, 0) == 0x20004601, f"seg1 overflow: {len(data)}")
    check(all(GET_BODY <= p < GET_BODY+len(data) for p in (setter, gate))
          and setter & 1 and not gate & 3, "Invalid entry points")
    check(load == 0 if bundled else GET_BODY <= load < GET_BODY+len(data) and load & 3 == 1,
          "Unexpected SD callback")
    return data, setter, gate, load


def patch(stock: bytes, mini: bytes, zig: Path, *, kernel: bytes | None = None,
          film: bool = False, highlight: bool = False, selector: bool = False) -> tuple[bytes, bytes, int]:
    check(digest(mini) == BOOT_HASH, "Base fastboot hash mismatch")
    before = expand(stock, mini)
    target = bytearray(before)
    check(not any(target[0x156c300:BUSY+(8 if film else 4)]), "Unexpected scratch data")
    check(fb.rd32(target, 0xd294f8) == fb.rd32(target, 0xd29f24) == 0x1388130
          and fb.rd32(target, 0xd29f28) == 0x11ef04c, "Secondary backup layout changed")
    code = compile_effects(zig, external=kernel is not None, film=film, highlight=highlight, selector=selector)
    tables = effect_module()
    startup = []
    if kernel is not None:
        check(kernel == code, "Only the exact project-built kernel may be packaged")
        boot, start = (fs.LOADER, fs.CORE) if selector else (SD_LOADER, SD_CODE)
        check(boot <= LIMIT <= start < SD_END <= fb.SAFE_LIMIT_VA
              and before[boot:SD_END] == b"\xff"*(SD_END-boot),
              "Unexpected low memory layout")
        startup.append((boot, compile_loader(zig, code, tables, film=film, selector=selector)))
        for p in (*range(start, SD_END, 4096), SD_END-4):
            startup.append((p, words(PAGE_MARKER)))
        for va, blob in startup:
            target[va:va+len(blob)] = blob
    data, setter, gate, loader = dispatch(zig, code, tables, startup[0][1] if startup else b"", film=film, selector=selector)
    install_menu(target, FILM_LABELS if film else SD_LABELS if startup else LABELS, film=film, selector=selector)
    selection = fs.install(target, zig, 0xfc6+len(FILM_LABELS)) if selector else None
    if film:
        check(TONES == MODULE+1024 and not any(target[LIGHT:LIGHT+1024]), "Light response space")
    check(not any(target[TONES if film else MODULE:STATUS+8]) and STATUS+8 <= 0x7848d0
          and MODULE+MODULE_SIZE+64 <= STATUS, "Entry2 resource space")
    check(fb.rd32(target, SD_HOOK-4) == 0xe3a01000 and fb.rd32(target, SD_HOOK+4) == 0xe2507000,
          "Expected native FFDB read-only open")
    install_entries(target, setter, loader)
    embedded = b"" if startup else code
    for addr, data in [(GET_BODY, data), (CODE, embedded), (STATUS, words(PENDING))]:
        check(not any(target[addr:addr+len(data)]), f"Occupied code space at {addr:#x}")
        target[addr:addr+len(data)] = data
    wr_u32(target, JPEG, fb.enc_b(JPEG, gate), 0xe92d4800, "UniJpeg")
    new, end = repack(stock, mini, bytes(target), embedded, startup, film=film, selection=selection)
    check(expand(stock, new) == target, "Fastboot replay mismatch")
    return new, bytes(target), end


def optimal_lz(src: bytes) -> bytes:
    """Find a minimum-size stream using the original ARM Stage-B tokens."""
    n = len(src)
    costs = [0] * (n+1)
    choices = [(0, 0)] * n
    for i in range(n-1, -1, -1):
        cost, step = min((costs[i+j]+j+1, j) for j in range(1, min(127, n-i)+1))
        back = 0
        length = 3
        while length <= min(n-i, 18):
            p = src.rfind(src[i:i+length], max(0, i-2047), i+length-1)
            if p < 0:
                break
            while length <= min(n-i, 18) and src[i+length-1] == src[p+length-1]:
                if costs[i+length] + 2 < cost:
                    cost, step, back = costs[i+length]+2, length, i-p
                length += 1
        choices[i] = (step, back)
        costs[i] = cost
    out = bytearray()
    i = 0
    while i < n:
        size, dist = choices[i]
        if dist:
            out.extend((128 | dist >> 4, (dist & 15) << 4 | (size - 3)))
        else:
            out.append(size)
            out.extend(src[i:i+size])
        i += size
    out.append(0)
    return bytes(out)


def encode_group(anchor: bytes, hunks: list[tuple[int, bytes]], use_lz: bool, *,
                 compact: bool = False) -> bytes:
    out = bytearray(anchor)
    for dest, raw in hunks:
        encoded = (fs.pack(raw) if compact else optimal_lz(raw)) if use_lz and len(raw)>4 else raw
        use = len(encoded) < len(raw)
        out += words(dest, len(raw) | (fb.LZ_FLAG if use else 0))
        out += encoded if use else raw
        out += bytes(-len(out) % 4)
    return bytes(out) + words(0)


def install_entries(image: bytearray, setter: int, loader: int = 0) -> None:
    """Select the stock operations until the complete seg1 bodies exist."""
    def entry(addr, reg, offset):
        # Thumb LDR literal; LDR.W pc, [reg, #offset]. Both scratch registers
        # were saved and repurposed by the original dispatch prologues.
        distance = SLOT_LITERAL - ((addr+4) & ~3)
        check(0 <= distance <= 1020 and distance % 4 == 0, "Bad literal placement")
        return struct.pack("<3H", 0x4800 | reg << 8 | distance//4,
                           0xf8d0 | reg, 0xf000 | offset)

    blocks = [(SLOTS, words(GET_BODY+1, setter, loader or OPEN)),
              (SLOT_LITERAL, words(SLOTS)), (READ_ENTRY, entry(READ_ENTRY, 4, 0)),
              (WRITE_ENTRY, entry(WRITE_ENTRY, 1, 4))]
    if loader:
        # ARM LDR ip, [pc, #-0x30]; LDR pc, [ip, #8].
        check(FILE_ENTRY+8-0x30 == SLOT_LITERAL, "Bad file entry")
        blocks.append((FILE_ENTRY, words(0xe51fc030, 0xe59cf008)))
        wr_u32(image, SD_HOOK, fb.enc_b(SD_HOOK, FILE_ENTRY, link=True),
               fb.enc_b(SD_HOOK, OPEN, link=True), "File entry")
    for addr, block in blocks:
        check(not any(image[addr:addr+len(block)]), f"Occupied entry at {addr:#x}")
        image[addr:addr+len(block)] = block


def strip_stage_hunk(stage: bytes, target_dst: int, target_len: int) -> bytes:
    """移除 Stage-A 尾部指定的冗余 hunk（严格校验头尾与终止符）。"""
    check(stage[-4:] == bytes(4), "Missing Stage A terminator")
    pos = 16
    out = bytearray(stage[:16])
    removed = 0
    while pos < len(stage) - 4:
        dst, sz = struct.unpack_from("<2I", stage, pos)
        raw_sz = sz & 0x7fffffff
        aligned = (raw_sz + 3) & ~3
        record = stage[pos:pos + 8 + aligned]
        if dst == target_dst and sz == target_len:
            removed += 1
        else:
            out.extend(record)
        pos += 8 + aligned
    check(pos == len(stage) - 4 and removed == 1, f"Unexpected hunk strip {target_dst:#x} count={removed}")
    return bytes(out) + bytes(4)


def early_group(mini, offsets, base, target, *, film, selection=None, v118=False):
    """Keep the release's full Stage A records. Append seg0 changes here."""
    stage = mini[offsets[0]:offsets[1]]
    check(stage[-4:] == bytes(4), "Missing Stage A terminator")
    if v118:
        # 剥离底包中漏写首尾 6 字节的旧 CONV3 碎片 (0x10ecf48, len=0x3a)
        stage = strip_stage_hunk(stage, 0x10ecf48, 0x3a)
    a, b = fs.DECODER, fs.DECODER+128
    check(stage.count(base[a:b]) == 1, "Missing original decoder")
    stage = stage.replace(base[a:b], target[a:b])
    # The release diff omits the zero first value and two trailing zero
    # bytes of CONV3. Restore both tables in full, even over retained RAM.
    extras = [(SLOTS, INITIAL_SLOTS), (CONV3, target[CONV3:CONV4+80])]
    if film:
        extras.append((CONV5, target[CONV5:CONV5+96]))
    if v118:
        extras.append((CONV15, target[CONV15:CONV15+256]))
    if selection:
        extras.extend([(fs.CONVERSION, selection[2]), (fs.MENU_CODE, selection[0])])
    extras.extend(fb.extract_hunks(base, target, [(0xb51000, a), (b, CONV5)], merge_gap=8))
    return stage[:-4] + encode_group(b"", extras, False)


def check_stage_writes(stage, hunks):
    """Mirror X-H1 2.15's read-only ranges for the later loading stages."""
    protected = (SEG0_RO,) if stage == 1 else (SEG0_RO, SEG1_RO)
    for address, data in hunks:
        for start, stop in protected:
            check(address >= stop or address+len(data) <= start,
                  f"B{stage} writes to a protected segment at {address:#x}")


def repack(stock: bytes, mini: bytes, target: bytes, code: bytes,
           startup: list[tuple[int, bytes]], *, film: bool = False,
           selection: tuple[bytes, bytes, bytes] | None = None) -> tuple[bytes, int]:
    offsets = sorted(struct.unpack_from("<4I", mini, fb.TBL_PTRS_VA))
    stage_a = early_group(mini, offsets, expand(stock, mini), target, film=film, selection=selection)
    h1 = fb.extract_hunks(stock, target, [(0x156d000, 0x1d03000)], merge_gap=8)
    h1.append((BUSY, bytes(8 if film else 4)))
    h1.extend(startup)
    h1.append((SLOTS, target[SLOTS:SLOTS+12]))
    h2 = fb.extract_hunks(stock, target, [(0x614000, 0x620000), (0x781000, 0x790000)], merge_gap=64)
    if startup:
        # Publish "pending, no core" even when the destination wasn't cleared.
        check((STATUS, words(PENDING)) in h2, "Unexpected module status record")
        h2[h2.index((STATUS, words(PENDING)))] = (STATUS, words(PENDING, 0))
    if selection:
        h2.append((fs.TITLES, selection[1]))
    # Only embedded builds write an engine to the old JPEG text tail.
    h3 = fb.extract_hunks(stock, target, [(0x2658000, CODE), (CODE+len(code), 0x30dc000)],
                          merge_gap=8)
    if code:
        h3.append((CODE, code))
    out = bytearray(mini[:fb.PATCH_DATA_START])
    ptrs = [len(out)]
    out += stage_a
    for p, hunks in zip(offsets[1:], (h1, h2, h3)):
        check_stage_writes(len(ptrs), hunks)
        ptrs.append(len(out))
        out += encode_group(mini[p:p+16], hunks, True, compact=bool(selection))
    limit = fs.LOADER if selection else LIMIT
    check(len(out) <= limit, f"Packed groups {len(out):#x} cross reserved boundary {limit:#x}")
    struct.pack_into("<4I", out, fb.TBL_PTRS_VA, *ptrs[1:], ptrs[0])
    return bytes(out).ljust(LIMIT, b"\x00"), len(out)


def compile_arm_module(zig: Path, filename: str, addr: int, symbols: dict[str, int],
                       entries: tuple[str, ...]) -> tuple[bytes, dict[str, int]]:
    """汇编 ARMv7VE 只读代码块并返回二进制与导出入口地址字典。"""
    src = ROOT / "xh1_computational_engine/armv7" / filename
    with tempfile.TemporaryDirectory() as tmp:
        assigns = "\n".join(f"{k} = {v:#x};" for k, v in symbols.items())
        exps = " ".join(f"LONG({k})" for k in entries)
        ld = Path(tmp) / "mod.ld"
        ld.write_text(f"""ENTRY(packet)
PHDRS {{ mod PT_LOAD FLAGS(5); }}
{assigns}
SECTIONS {{
  . = {addr:#x};
  .text : {{ *(.text*) {exps} }} :mod
  /DISCARD/ : {{ *(.ARM.exidx*) *(.ARM.extab*) *(.comment*) }}
}}""", encoding="ascii")
        subprocess.run([
            str(zig.resolve()), "cc", "-target", "arm-freestanding-eabi",
            "-mcpu=cortex_a15", "-mfloat-abi=soft", "-nostdlib",
            "-Wl,-T,mod.ld", "-Wl,-e,packet", str(src), "-o", "mod.elf",
        ], check=True, cwd=tmp)
        elf = (Path(tmp) / "mod.elf").read_bytes()
    ph, = struct.unpack_from("<I", elf, 28)
    _, off, va, _, size, mem, flags, _ = struct.unpack_from("<8I", elf, ph)
    check(va == addr and size == mem and flags == 5, f"Unexpected ARM ELF {filename}: {va:#x} {size} {flags}")
    raw = elf[off:off+size]
    stop = size - len(entries)*4
    ptrs = struct.unpack_from(f"<{len(entries)}I", raw, stop)
    check(all(addr <= p < addr+stop and p % 4 == 0 for p in ptrs), f"Invalid entry in {filename}")
    return raw[:stop], dict(zip(entries, ptrs))


def _append_poly(cmds: list[int], coords: list[float], pts: list[tuple[float, float]]) -> None:
    """向 GVFF 路径追加一个无自交闭合多边形子路径（Even-Odd 填充安全，Y 向上为正）。"""
    cmds.append(2)
    cmds.extend([4] * (len(pts) - 1))
    cmds.append(0)
    for px, py in pts:
        coords.extend((float(px), float(py)))


def _aspect_glyph_polys(ch: str) -> list[list[tuple[float, float]]]:
    """无自交单轮廓多边形字形（归一化 [0..1]×[0..1]，y=0 底边，y=1 顶边）。"""
    if ch == "L":
        return [[(0.0, 0.0), (0.92, 0.0), (0.92, 0.22), (0.24, 0.22), (0.24, 1.0), (0.0, 1.0)]]
    if ch == "M":
        return [[(0.0, 0.0), (0.20, 0.0), (0.20, 0.66), (0.45, 0.26), (0.55, 0.26),
                 (0.80, 0.66), (0.80, 0.0), (1.0, 0.0), (1.0, 1.0), (0.78, 1.0),
                 (0.50, 0.52), (0.22, 1.0), (0.0, 1.0)]]
    if ch == "S":
        return [[(0.0, 0.0), (0.90, 0.0), (1.0, 0.12), (1.0, 0.48), (0.88, 0.58),
                 (0.22, 0.58), (0.22, 0.78), (0.98, 0.78), (0.98, 1.0), (0.10, 1.0),
                 (0.0, 0.88), (0.0, 0.50), (0.12, 0.40), (0.78, 0.40), (0.78, 0.22), (0.0, 0.22)]]
    if ch == "4":
        return [
            [(0.62, 0.0), (0.86, 0.0), (0.86, 0.21), (1.0, 0.21), (1.0, 0.42),
             (0.86, 0.42), (0.86, 1.0), (0.56, 1.0), (0.0, 0.41), (0.0, 0.21), (0.62, 0.21)],
            [(0.27, 0.42), (0.62, 0.42), (0.62, 0.81)],
        ]
    if ch == "3":
        return [[(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0), (0.0, 0.78), (0.76, 0.78),
                 (0.76, 0.59), (0.20, 0.59), (0.20, 0.41), (0.76, 0.41), (0.76, 0.22), (0.0, 0.22)]]
    if ch == "6":
        return [
            [(0.0, 0.0), (1.0, 0.0), (1.0, 0.58), (0.22, 0.58), (0.22, 0.78),
             (0.96, 0.78), (0.96, 1.0), (0.0, 1.0)],
            [(0.22, 0.20), (0.78, 0.20), (0.78, 0.40), (0.22, 0.40)],
        ]
    if ch == "5":
        return [[(0.0, 0.0), (1.0, 0.0), (1.0, 0.58), (0.22, 0.58), (0.22, 0.78), (1.0, 0.78),
                 (1.0, 1.0), (0.0, 1.0), (0.0, 0.40), (0.78, 0.40), (0.78, 0.22), (0.0, 0.22)]]
    if ch == "2":
        return [[(0.0, 0.0), (1.0, 0.0), (1.0, 0.22), (0.22, 0.22), (0.22, 0.40), (1.0, 0.40),
                 (1.0, 1.0), (0.0, 1.0), (0.0, 0.78), (0.78, 0.78), (0.78, 0.58), (0.0, 0.58)]]
    if ch == ":":
        return [
            [(0.28, 0.64), (0.72, 0.64), (0.72, 0.84), (0.28, 0.84)],
            [(0.28, 0.16), (0.72, 0.16), (0.72, 0.36), (0.28, 0.36)],
        ]
    raise ValueError(f"Unsupported aspect glyph: {ch!r}")


def build_aspect_gvff(stock: bytes, size_ch: str, ratio_text: str) -> bytes:
    """以原厂 0x7c9 (150×42) 为模板生成无自交单轮廓原生画幅 GVFF 图标。"""
    from patch_xh1_film_suite import encode_gvff, parse_gvff
    _, _, _, ptr = struct.unpack_from("<HHII", stock, 0x00369688 + 0x7c9 * 12)
    g = ultimate._parse_gvff_at(stock, ptr)
    cmds: list[int] = []
    coords: list[float] = []
    # 左侧大号 L/M/S (x=6..28, y=-35..-7)
    _sx0, _sy0, _sw, _sh = 6.0, -35.0, 22.0, 28.0
    for poly in _aspect_glyph_polys(size_ch):
        _append_poly(cmds, coords, [(_sx0 + px * _sw, _sy0 + py * _sh) for px, py in poly])
    # 竖分隔细线 (x=34..36, y=-33..-9)
    _append_poly(cmds, coords, [(34.0, -33.0), (36.0, -33.0), (36.0, -9.0), (34.0, -9.0)])
    # 右侧比例文字 (4:3 或 65:24)
    if ratio_text == "4:3":
        cw, gap, x = 18.0, 6.0, 44.0
        col_w = {":": 8.0}
    else:
        cw, gap, x = 15.0, 4.0, 42.0
        col_w = {":": 6.0}
    ry_bot, ry_h = -33.0, 24.0
    for ch in ratio_text:
        w = col_w.get(ch, cw)
        for poly in _aspect_glyph_polys(ch):
            _append_poly(cmds, coords, [(x + px * w, ry_bot + py * ry_h) for px, py in poly])
        x += w + gap
    check(x <= 148.0, f"Aspect GVFF overflow for {size_ch} {ratio_text}: x={x}")
    g["paths"][1]["cmds"] = cmds
    g["paths"][1]["coords"] = coords
    blob = encode_gvff(g)
    parsed = parse_gvff(blob)
    check(len(parsed["paths"]) == 2 and blob[:4] == b"GVFF", "Invalid generated GVFF")
    return blob


def install_aspect_v118(target: bytearray, stock: bytes, zig: Path) -> tuple[bytes, list[tuple[int, bytes]], dict[str, int]]:
    """在 v1.1.8 中安装统一 15 项图像尺寸画幅 + 美颜跳板/jpeg_gate_v118（零触碰 0xD52CD0）。"""
    # 硬断言 AF 坐标系函数 0x00D52CD0 与原厂完全一致
    check(target[0xd52cd0:0xd52d28] == stock[0xd52cd0:0xd52d28], "0x00D52CD0 must remain stock")

    # 1. 编译 seg2 统一画幅与美颜模块 (aspect_menu.S @ 0x02D63100) 与 seg0 跳板 (seg0_aspect.S @ 0x00E78D04)
    check(not any(target[ASPECT_CODE:ASPECT_LIMIT]), "ASPECT_CODE cave occupied")
    seg2_code, m_ptrs = compile_arm_module(zig, "aspect_menu.S", ASPECT_CODE, dict(
        stock_d1_240=0x1730710, stock_d2_240=0x1737588, d2_exit=0x173a71c,
        stock_status_240=STATUS_240_STOCK, stock_status_240_sub=STATUS_240_SUB, status_240_hide=STATUS_240_HIDE,
        set_setting=0x00b51098,
        osd_get_x=0x2698330, osd_get_y=0x26983a4, osd_get_w=0x26984a0, osd_get_h=0x2698534,
        osd_draw=0x265affc, osd_exit=0x1b21d04, osd_legacy_6524=0x1b21bbc,
        crop_ret=0x00d505dc, crop_stock=0x00d50538, crop_full=0x00d505c0, crop_zero_x=0x00d505d4,
        beauty_persist_addr=BEAUTY_PERSIST, beauty_record_offset=BEAUTY_OFFSET,
        legacy_persist_addr=PERSIST, journal_fn=0x00d420fc,
        setter_ret0=0x00c066ac, setter_ret1=0x00c06790,
        status_addr=STATUS, core_ready_magic=CORE_READY,
        photo_effects_entry=BUNDLE_CODE_118+1, jpeg_resume=JPEG+4,
    ), ("magic", "d1_size", "d2_size", "status_240", "osd_aspect", "crop_65", "crop_43", "map_h65", "map_w43",
        "beauty_get", "beauty_set", "jpeg_gate_v118"))
    check(len(seg2_code) <= ASPECT_LIMIT - ASPECT_CODE, f"aspect_menu overflow: {len(seg2_code)}")
    check(fb.rd32(seg2_code, 0) == ASPECT_MAGIC, "Unexpected aspect_menu magic")

    seg0_code, s_ptrs = compile_arm_module(zig, "seg0_aspect.S", 0x00e78d04, dict(
        crop_stock=0xd50538, h_ret=0xd508e0, d4f44c_ret=0xd4f450, w_ret=0xd507c8,
        seg2_magic_addr=m_ptrs["magic"],
    ), ("crop_32", "crop_169", "h_hook", "d4f44c_hook", "w_hook", "beauty_get_tramp", "beauty_set_tramp"))
    check(len(seg0_code) <= 0xe78e64 - 0xe78d04, f"seg0_aspect overflow: {len(seg0_code)}")

    target[ASPECT_CODE:ASPECT_CODE+len(seg2_code)] = seg2_code
    target[0xe78d04:0xe78e64] = seg0_code.ljust(0xe78e64 - 0xe78d04, b"\x00")

    # 挂载美颜 NVRAM 读写跳板 (seg0 只读表 -> seg0_aspect.S -> seg2 校验魔数后执行)
    wr_u32(target, ultimate.SEG0_NVRAM_READ_TBL + (BEAUTY-1)*4, s_ptrs["beauty_get_tramp"], 0xc10a80, "beauty getter")
    wr_u32(target, ultimate.SEG0_NVRAM_WRITE_TBL + (BEAUTY-1)*4, s_ptrs["beauty_set_tramp"], 0xc06014, "beauty setter")

    # 2. 更新 seg0 裁剪/宽高表钩子 & 放宽 item=0x4b setter 上限 (0..3)
    wr_u32(target, 0x00d5050c, fb.enc_b(0x00d5050c, s_ptrs["crop_32"]), 0xea04a213, "crop 3:2")
    wr_u32(target, 0x00d50518, fb.enc_b(0x00d50518, s_ptrs["crop_169"]), 0xea04a212, "crop 16:9")
    wr_u32(target, 0x00d508dc, fb.enc_b(0x00d508dc, s_ptrs["h_hook"]), 0xea04a14b, "height table")
    wr_u32(target, 0x00d4f44c, fb.enc_b(0x00d4f44c, s_ptrs["d4f44c_hook"]), 0xea04a678, "d4f44c height")
    wr_u32(target, 0x00d507b4, fb.enc_b(0x00d507b4, s_ptrs["w_hook"]), 0xe30f3b24, "width table")
    wr_u32(target, XPAN_MAX_CMP, 0xe3540003, 0xe3540002, "xpan max 3")

    # 3. 更新 seg1 分发表 (0x240 D1/D2/status_240 + IQ 0x51 哨兵 0x10) 与 OSD 黑边遮幅
    wr_u32(target, D1_TABLE + (0x240-9)*4, m_ptrs["d1_size"], 0x1730710, "D1 0x240")
    wr_u32(target, D2_TABLE + (0x240-13)*4, m_ptrs["d2_size"], 0x1737588, "D2 0x240")
    wr_u32(target, STATUS_240_ENTRY, m_ptrs["status_240"], STATUS_240_STOCK, "status 0x240")
    wr_u32(target, IQ_51_SENTINEL_VA, 0xe3a01010, 0xe3a0100c, "IQ 0x51 sentinel 0x10")
    wr_u32(target, 0x01b21bb4, fb.enc_b(0x01b21bb4, m_ptrs["osd_aspect"]), 0xea000109, "OSD aspect")

    # 4. 生成并分配 6 个 150×42 原生 GVFF 图标 + 扩充 ICO_EXT (0xFF000C07..0xFF000C0C)
    from patch_xh1_film_suite import ICO_EXT_MAX_REFS
    check(not any(target[ASPECT_ICON_TABLE_VA:ASPECT_ICON_TABLE_VA+72]), "ASPECT_ICON_TABLE occupied")
    caves = [[lo, hi] for lo, hi in ASPECT_GVFF_CAVES]
    for lo, hi in ASPECT_GVFF_CAVES:
        check(not any(target[lo:hi]), f"ASPECT_GVFF cave {lo:#x}..{hi:#x} occupied")
    specs = [(sz_ch, ratio) for sz_ch in ("L", "M", "S") for ratio in ("4:3", "65:24")]
    blobs = [build_aspect_gvff(stock, sz_ch, ratio) for sz_ch, ratio in specs]
    placed_map: dict[int, int] = {}
    for idx in sorted(range(len(blobs)), key=lambda i: len(blobs[i]), reverse=True):
        blob = blobs[idx]
        # Best-Fit Decreasing：优先选择装入后剩余最少的洞区，消除碎片浪费
        best = None
        for ci, cave in enumerate(caves):
            cur = (cave[0] + 3) & ~3
            rem = cave[1] - (cur + len(blob))
            if rem >= 0 and (best is None or rem < best[0]):
                best = (rem, ci, cur)
        sz_ch, ratio = specs[idx]
        check(best is not None, f"Out of Entry2 cave space for GVFF {sz_ch} {ratio} ({len(blob)} B)")
        _, ci, cur = best
        target[cur:cur+len(blob)] = blob
        caves[ci][0] = cur + len(blob)
        placed_map[idx] = cur
    icon_chunks: list[tuple[int, bytes]] = [(placed_map[i], blobs[i]) for i in range(len(blobs))]
    icon_table = bytearray()
    for i in range(len(blobs)):
        icon_table.extend(struct.pack("<HHII", 150, 42, 1, placed_map[i]))
    target[ASPECT_ICON_TABLE_VA:ASPECT_ICON_TABLE_VA+len(icon_table)] = icon_table
    for va in ICO_EXT_MAX_REFS:
        patch_movw_imm_preserve_reg(target, va, ICO_EXT_OLD_MAX, ICO_EXT_NEW_MAX,
                                    f"ICO_EXT max {ICO_EXT_OLD_MAX:#x}->{ICO_EXT_NEW_MAX:#x}")

    # 5. 15 项图像尺寸菜单表 (Entry2) + CONV15 (seg0 RW) + CAP15 (Entry2)
    check(not any(target[SIZE_VALS:CAP15+192]), "SIZE_VALS/DISP/CAP15 space occupied")
    check(not any(target[CONV15:CONV15+256]), "CONV15 space occupied")
    size_vals = b"".join(words(i, 0) for i in range(15)) + words(0x7ffffffe, 0)
    first_aspect_msg = 0xfc6 + len(BUNDLED_LABELS)
    size_disp = bytearray()
    for sz in range(3):
        for slot in range(5):
            if slot < 3:
                orig_idx = sz*3 + slot
                size_disp.extend(stock[OLD_SIZE_DISP + orig_idx*48 : OLD_SIZE_DISP + (orig_idx+1)*48])
            else:
                k = sz*2 + (slot - 3)
                mid = first_aspect_msg + k
                size_disp.extend(words(0, ASPECT_ICON_FIRST + k, mid) + bytes(36))
    size_disp.extend(b"\xff"*48)
    cap15 = (target[STOCK_CAP_240:STOCK_CAP_240+36]
             + b"".join(words(i, 0x01010101, 0x01010101) for i in range(3, 15))
             + words(0x7ffffffe, 0, 0))
    conv15 = b"".join(words(i, 0x7ffffffe, i, i+1) for i in range(15)) + words(*([0xffff]*4))
    target[SIZE_VALS:SIZE_VALS+len(size_vals)] = size_vals
    target[SIZE_DISP:SIZE_DISP+len(size_disp)] = size_disp
    target[CAP15:CAP15+len(cap15)] = cap15
    target[CONV15:CONV15+len(conv15)] = conv15

    # 同时挂载 I.Q. (0x00F67AC0) 与 Q 菜单 (0x00F9EC50) 图像尺寸节点
    for node_va, label in ((IQ_SIZE_NODE, "IQ size"), (Q_SIZE_NODE, "Q size")):
        wr_u32(target, node_va+20, SIZE_VALS, OLD_SIZE_VALS, f"{label} vals")
        wr_u32(target, node_va+24, SIZE_DISP, OLD_SIZE_DISP, f"{label} disp")
    check(struct.unpack_from("<2I", target, CAP_INDEX_240_ENTRY) == (0x240, STOCK_CAP_240),
          "Unexpected CAP_INDEX[0x240]")
    wr_u32(target, CAP_INDEX_240_ENTRY+4, CAP15, STOCK_CAP_240, "CAP_INDEX[0x240]")
    wr_u32(target, ultimate.SEG0_CONV_INDEX_VA + 0x240*4, CONV15, 0xf280f8, "CONV_INDEX[0x240]")

    # 6. 更新旧 XPan 帮助文案，提示已并入图像尺寸菜单
    help_va = MSG + (0xfba - 0xf75)*66
    new_help = build_msg_ext_entry("请从图像尺寸直接选4:3或65:24 录像无影响", (0, 0, 30, 36, 48))
    target[help_va:help_va+66] = new_help
    return seg2_code, icon_chunks, m_ptrs


def patch_bundled(stock: bytes, mini: bytes, zig: Path, *, v118: bool = False) -> tuple[bytes, bytes, int]:
    """Two-file 208 KiB build with the release Stage A and Stage B executors."""
    check(digest(mini) == BOOT_HASH, "Unexpected v1.1.7 base")
    before = expand(stock, mini)
    b_code, b_end = (BUNDLE_CODE_118, BUNDLE_END_118) if v118 else (BUNDLE_CODE, BUNDLE_END)
    check(b_end <= fb.SAFE_LIMIT_VA and
          before[b_code:b_end] == b"\xff"*(b_end-b_code),
          "Preloaded tail outside reserved area")
    check(not any(before[0x156c300:BUSY+8]) and not any(before[GET_BODY:GET_BODY+416]),
          "Photo scratch or dispatcher in use")
    check(fb.rd32(before, SD_HOOK) == fb.enc_b(SD_HOOK, OPEN, link=True),
          "Unexpected native file-open call")
    check(fb.rd32(before, 0xd294f8) == fb.rd32(before, 0xd29f24) == 0x1388130
          and fb.rd32(before, 0xd29f28) == 0x11ef04c, "Secondary backup layout changed")
    tones_addr = TONES_118 if v118 else TONES
    tones2_addr = TONES2_118 if v118 else None
    code = compile_thumb(zig, "photo_effects", "photo_effects.c", b_code, b_end,
                         film=True, highlight=True, tones_addr=tones_addr, tones2_addr=tones2_addr)
    module = effect_module()
    data, setter, gate, _ = dispatch(zig, code, module, film=True, bundled=True,
                                     bundle_code=b_code, bundle_end=b_end)
    target = bytearray(before)
    install_menu(target, BUNDLED_LABELS, film=True, v118=v118)
    seg2_aspect, aspect_icons, aspect_ptrs = install_aspect_v118(target, stock, zig) if v118 else (b"", [], {})
    install_entries(target, setter)
    # Seg1 is writable but still non-executable at B1. Leave both handlers
    # native until the application has completed its own memory setup.
    target[SLOTS:SLOTS+12] = INITIAL_SLOTS
    check(fb.rd32(before, 0x156d00c) == 0x157a020 and
          fb.rd32(before, APP_READY-4) == fb.enc_b(APP_READY-4, 0x1579fc0, link=True),
          "Unexpected application initialization sequence")
    ready, _ = fs.assemble(zig, "photo_ready.S", READY_BODY, {"resume": APP_READY+4},
                           defines=dict(READ_HANDLER=GET_BODY+1, WRITE_HANDLER=setter,
                                        TABLE=SLOTS, SCRATCH=BUSY))
    fs.put(target, READY_BODY, ready, READY_END)
    wr_u32(target, APP_READY, fb.enc_b(APP_READY, READY_BODY), 0xe3a00c01, "App ready")
    if v118:
        check(not any(target[LIGHT:LIGHT+1024]) and not any(target[TONES_118:TONES_118+4096])
              and not any(target[TONES2_118:TONES2_118+2048]) and not any(target[STATUS:STATUS+8]),
              "Occupied v1.1.8 lookup tables")
        target[LIGHT:LIGHT+1024] = module[:1024]
        target[TONES_118:TONES_118+4096] = module[1024:1024+4096]
        target[TONES2_118:TONES2_118+2048] = module[1024+4096:]
    else:
        check(not any(target[LIGHT:LIGHT+1024]) and not any(target[TONES:STATUS+8]),
              "Occupied lookup tables")
        target[LIGHT:LIGHT+1024] = module[:1024]
        target[TONES:TONES+6144] = module[1024:]
    target[GET_BODY:GET_BODY+len(data)] = data
    target[STATUS:STATUS+8] = words(READY, CORE_READY)
    jpeg_entry = aspect_ptrs["jpeg_gate_v118"] if v118 else gate
    wr_u32(target, JPEG, fb.enc_b(JPEG, jpeg_entry), 0xe92d4800, "UniJpeg")

    # B1 installs the executable part of seg1 before it becomes read-only.
    # No image processing until B2 has fully installed the lookup tables.
    offsets = sorted(struct.unpack_from("<4I", mini, fb.TBL_PTRS_VA))
    stage_a = early_group(mini, offsets, before, target, film=True, v118=v118)
    if not v118:
        check(stage_a.startswith(mini[offsets[0]:offsets[1]-4]), "Release Stage A changed")
    h1 = [(GET_BODY, data), (READY_BODY, ready), (JPEG, bytes(target[JPEG:JPEG+4])),
          (APP_READY, bytes(target[APP_READY:APP_READY+4]))]
    if v118:
        h1.extend([
            (D1_TABLE + (0x240-9)*4, bytes(target[D1_TABLE + (0x240-9)*4 : D1_TABLE + (0x240-9)*4 + 4])),
            (D2_TABLE + (0x240-13)*4, bytes(target[D2_TABLE + (0x240-13)*4 : D2_TABLE + (0x240-13)*4 + 4])),
            (STATUS_240_ENTRY, bytes(target[STATUS_240_ENTRY:STATUS_240_ENTRY+4])),
            (IQ_51_SENTINEL_VA, bytes(target[IQ_51_SENTINEL_VA:IQ_51_SENTINEL_VA+4])),
            (0x01b21bb4, bytes(target[0x01b21bb4:0x01b21bb8])),
        ])
    # Retain the release's full contiguous menu region, including the
    # terminator and zero-valued entries, even on a warm start.
    resources = [(0x614000, 0x620000), (0x780300 if v118 else 0x781000, 0x790000)]
    original_ranges = fb.extract_hunks(stock, before, resources, merge_gap=64)
    h2 = [(addr, bytes(target[addr:addr+len(blob)])) for addr, blob in original_ranges]
    if v118:
        h2.extend([(TONES2_118, module[1024+4096:]),
                   (ASPECT_ICON_TABLE_VA, bytes(target[ASPECT_ICON_TABLE_VA:ASPECT_ICON_TABLE_VA+72])),
                   *aspect_icons,
                   (MSG, bytes(target[MSG:MSG+(81+len(BUNDLED_LABELS)+len(ASPECT_LABELS)+len(BEAUTY_LABELS))*66])),
                   (TONES_118, module[1024:1024+4096]),
                   (LIGHT, module[:1024]),
                   (SIZE_VALS, bytes(target[SIZE_VALS:CAP15+192])),
                   (BEAUTY_NODE_VA, bytes(target[BEAUTY_NODE_VA:BEAUTY_NODE_VA+504])),
                   (VAL, bytes(target[VAL:VAL+1488])),
                   (CAP_INDEX_240_ENTRY, bytes(target[CAP_INDEX_240_ENTRY:CAP_INDEX_240_ENTRY+8])),
                   (STATUS, words(READY, CORE_READY))])
    else:
        h2.extend([(MSG, bytes(target[MSG:TONES])), (LIGHT, module[:1024]),
                   (TONES, module[1024:]), (STATUS, words(READY, CORE_READY))])
    if v118:
        # 显式完整写入 seg2_aspect 全长，防止 extract_hunks 裁掉常量池末尾 0x00 字节导致热启动脏 RAM 读错地址
        h3 = fb.extract_hunks(stock, target, [(0x2658000, ASPECT_CODE), (ASPECT_LIMIT, 0x30dc000)], merge_gap=8)
        h3.append((ASPECT_CODE, seg2_aspect))
    else:
        h3 = fb.extract_hunks(stock, target, [(0x2658000, 0x30dc000)], merge_gap=8)

    out = bytearray(mini[:offsets[0]] + stage_a)
    ptrs = []
    regions = ([(0x156d000, 0x1d03000)], resources, [(0x2658000, 0x30dc000)])
    for stage, (p, hunks) in enumerate(zip(offsets[1:], (h1, h2, h3)), 1):
        check_stage_writes(stage, hunks)
        check(all(any(lo <= addr and addr+len(blob) <= hi for lo, hi in regions[stage-1])
                  for addr, blob in hunks),
              f"B{stage} writes outside its own segment")
        ptrs.append(len(out))
        # Keep the original B1 records verbatim. All new records use the
        # original ARM LZ format, including B2 and B3.
        header = mini[p:offsets[2]-4] if stage == 1 else mini[p:p+16]
        out += encode_group(header, hunks, True)
    end = len(out)
    tag = BUNDLE_TAG_118 if v118 else BUNDLE_TAG
    check(end <= b_code and b_code+len(code)+len(tag) <= b_end,
          f"Bundle overflow: B3 ends at {end:#x}")
    struct.pack_into("<3I", out, fb.TBL_PTRS_VA, *ptrs)
    out = bytes(out).ljust(b_code, b"\0") + code
    out = out.ljust(b_end-len(tag), b"\0") + tag
    target[b_code:b_end] = out[b_code:b_end]
    check(expand(stock, out) == target, "Bundle replay mismatch")
    return out, bytes(target), end


def strip_fastboot_hooks(image: bytes, stock: bytes) -> bytes:
    """将 v1.1.8 展开后的 51 MB 完整镜像中的快启专有钩子与解压器精确剥离。"""
    out = bytearray(image)
    check(len(out) == len(stock) == 51232768, f"Unexpected full image size: {len(out)} / {len(stock)}")
    # 还原 3 条 Stage-B 快启钩子至原厂指令
    for va, orig_word in (
        (fb.SEG0_HOOK_B1_VA, 0xe1a00006),
        (fb.SEG0_HOOK_B2_VA, 0xe1a09000),
        (fb.SEG0_HOOK_B3_VA, 0xe1a09000),
    ):
        check(fb.rd32(stock, va) == orig_word, f"Unexpected stock word at {va:#x}: {fb.rd32(stock, va):#x}")
        check(fb.rd32(out, va) != orig_word, f"Fastboot hook already absent at {va:#x}")
        out[va:va+4] = stock[va:va+4]
    # 清零 272 B Stage-B LZ77 解压器，严禁触碰紧邻 READ/WRITE_ENTRY 与 SLOT_LITERAL/getter[0x2CD]
    check(SLOT_LITERAL - fb.STAGE_B_LZ_VA == 272, "Unexpected Stage-B span")
    check(not any(stock[fb.STAGE_B_LZ_VA:SLOT_LITERAL]), "Stock Stage-B span not empty")
    out[fb.STAGE_B_LZ_VA:SLOT_LITERAL] = bytes(SLOT_LITERAL - fb.STAGE_B_LZ_VA)
    # 硬断言关键区域完好无损
    check(out[:BUNDLE_CODE_118] == stock[:BUNDLE_CODE_118], "Low memory before 0x34000 drifted from stock")
    check(all(out[s:e] == stock[s:e] for s, e in fb.EXCLUDED_RANGES), "EXCLUDED_RANGES drifted from stock")
    check(out[0xd52cd0:0xd52d28] == stock[0xd52cd0:0xd52d28], "0x00D52CD0 AF coords modified")
    check(out[SLOT_LITERAL:SLOT_LITERAL+4] == words(SLOTS), "SLOT_LITERAL corrupted")
    check(out[BUNDLE_END_118-len(BUNDLE_TAG_118):BUNDLE_END_118] == BUNDLE_TAG_118, "FX18ARM1 tag missing")
    return bytes(out)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=Path, required=True, help="Official v1.1.7 fastboot ZIP")
    parser.add_argument("--stock-sd", type=Path, required=True)
    parser.add_argument("--zig", type=Path, default=DEFAULT_ZIG)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--sd-kernel", action="store_true", help="Load the exact ARM kernel from XH1CORE.BIN")
    parser.add_argument("--film-effects", action="store_true", help="Add silver grain and light leaks (includes SD kernel)")
    parser.add_argument("--highlight-mist", action="store_true",
                        help="Use two-scale highlight diffusion in the film effects kernel")
    parser.add_argument("--film-menu", action="store_true",
                        help="Compact build with persistent visibility for all 29 film styles")
    parser.add_argument("--bundled", action="store_true",
                        help="208 KiB two-file five-effect build with v1.1.7 ARM decompression")
    parser.add_argument("--v118", action="store_true",
                        help="v1.1.8 two-file build with menu conflict fixes, dirty-PERSIST recovery and unified 15-item aspect menu")
    parser.add_argument("--full-sd", action="store_true",
                        help="输出剥离快启钩子后的 51,232,768 B 完整版 ffboot.bin（仅支持配合 --v118 使用）")
    args = parser.parse_args()
    if args.full_sd and not args.v118:
        parser.error("--full-sd 仅支持配合 --v118 使用")
    if (args.bundled or args.v118) and (args.sd_kernel or args.film_menu):
        parser.error("The two-file diagnostic cannot load SD extensions or the film selector")
    bundled = args.bundled or args.v118
    film = args.film_effects or args.highlight_mist or args.film_menu
    check(not args.out.resolve().is_relative_to(ROOT), "Choose an output path outside the source tree")
    base, system = read_base(args.base)
    kernel = None
    stock = (args.stock_sd / "ffboot.bin").read_bytes()
    if bundled:
        mini, full_target, end = patch_bundled(stock, base, args.zig, v118=args.v118)
    elif args.sd_kernel or film:
        kernel = compile_effects(args.zig, external=True, film=film, highlight=args.highlight_mist, selector=args.film_menu)
    if not bundled:
        mini, _, end = patch(stock, base, args.zig, kernel=kernel, film=film,
                             highlight=args.highlight_mist, selector=args.film_menu)
    args.out.mkdir(parents=True, exist_ok=False)
    if args.full_sd:
        boot_out = strip_fastboot_hooks(full_target, stock)
        files = {"ffboot.bin": boot_out, "ffsys.bin": system}
    else:
        files = {"ffboot.bin": mini, "ffsys.bin": system}
    if not bundled:
        files["XH1FX.BIN"] = effect_module()
    if kernel is not None:
        files["XH1CORE.BIN"] = kernel
        capacity = SD_END-(fs.CORE if args.film_menu else SD_CODE)
        print(f"SD kernel {len(kernel)} B, slot {capacity} B, free {capacity-len(kernel)} B")
    sums = "".join(f"{digest(data)}  {name}\n" for name, data in files.items())
    files["SHA256SUMS.txt"] = sums.encode("ascii")
    for name, data in files.items():
        (args.out / name).write_bytes(data)
    if args.full_sd:
        print(f"Full SD ffboot.bin {len(files['ffboot.bin'])} B (fastboot hooks stripped), runtime_verified=false\n{sums}")
    else:
        limit = (BUNDLE_CODE_118 if args.v118 else BUNDLE_CODE) if bundled else fs.LOADER if args.film_menu else LIMIT
        print(f"End {end:#x}, unreserved {limit-end} B, runtime_verified=false\n{sums}")


if __name__ == "__main__":
    main()
