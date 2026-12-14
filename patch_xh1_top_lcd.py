"""Opt-in, still-photo DotLCD film glyphs for the X-H1 2.15 SD image."""
from __future__ import annotations

import struct

import patch_xh1_film_suite as arm


STOCK_SHA256 = 'fb00fe1ad3b76ed228fe949d2cf4479a9b6307ca7cbfd8829c6179cb28f063c0'
NATIVE_TEMPLATE = 0x02D37A24
TEMPLATE_SIZE = 0x54
FIRST_GLYPH = 0x1DF  # Keep the original 0x1DE null descriptor unchanged.
FILMS = (('NC', 6, 19), ('EB', 2, 20), ('NN', 4, 21),
         ('RA', 27, 22), ('FC', 25, 23), ('P4', 26, 24))
FILMS_24 = (*FILMS, ('BW', 32, 29), ('HN', 33, 30))
LOOKUPS = ((0x00CE3848, 0), (0x00CE38E0, 3), (0x00CE3D8C, 3))
GLYPH_FONT = {
    'N': ('10001', '11001', '11001', '10101', '10011', '10011', '10001'),
    'C': ('01111', '10000', '10000', '10000', '10000', '10000', '01111'),
    'E': ('11111', '10000', '10000', '11110', '10000', '10000', '11111'),
    'B': ('11110', '10001', '10001', '11110', '10001', '10001', '11110'),
    'R': ('11110', '10001', '10001', '11110', '10100', '10010', '10001'),
    'A': ('01110', '10001', '10001', '11111', '10001', '10001', '10001'),
    'F': ('11111', '10000', '10000', '11110', '10000', '10000', '10000'),
    'P': ('11110', '10001', '10001', '11110', '10000', '10000', '10000'),
    '4': ('00010', '00110', '01010', '10010', '11111', '00010', '00010'),
    'W': ('10001', '10001', '10001', '10101', '10101', '11011', '10001'),
    'H': ('10001', '10001', '10001', '11111', '10001', '10001', '10001'),
}


def selected_films(films: list[dict]) -> list[tuple[str, int, int]]:
    if len(films) in (4, 6):
        expected = FILMS[:len(films)]
    elif len(films) == 8:
        expected = FILMS_24
    else:
        raise ValueError('肩屏实验仅支持已核对的 20/22/24 档胶片映射')
    if any((film['key'], film['ui_id'], film['mode_id']) != spec
           for film, spec in zip(films, expected)):
        raise ValueError('肩屏实验仅支持已核对的 20/22/24 档胶片映射')
    return list(expected)


def film_bitmap(key: str) -> bytes:
    """Fixed 32x26, MSB-first 1bpp assets; no run-time text renderer."""
    if key not in {film[0] for film in FILMS_24}:
        raise ValueError(f'未知肩屏标识 {key}')
    pixels = [[0] * 32 for _ in range(26)]
    for x in range(2, 30):
        pixels[2][x] = pixels[23][x] = 1
    for y in range(3, 23):
        pixels[y][1] = pixels[y][30] = 1
    for index, char in enumerate(key):
        for y, row in enumerate(GLYPH_FONT[char]):
            for x, bit in enumerate(row):
                if bit == '1':
                    for dy in (0, 1):
                        for dx in (0, 1):
                            pixels[6 + y * 2 + dy][5 + index * 12 + x * 2 + dx] = 1
    return bytes(sum(pixels[y][x + bit] << (7 - bit) for bit in range(8))
                 for y in range(26) for x in range(0, 32, 8))


def build_resources(start: int, films: list[dict]) -> tuple[bytes, list[tuple[int, int, int, str]], dict]:
    specs = selected_films(films)
    count = len(specs)
    last = FIRST_GLYPH + count - 1
    bitmap_start = start + count * 8
    blob = bytearray()
    for index in range(count):
        blob += struct.pack('<BBHI', 32, 26, 0, bitmap_start + index * 104)
    for key, _, _ in specs:
        blob += film_bitmap(key)
    patches = []
    # Each lookup preserves every register except the displaced LDR's r4,
    # including live LR/max-height and IP/loop bound. All code/data stays in
    # seg0, so stock glyphs acquire no early cross-segment dependency.
    for site, source in LOOKUPS:
        entry = start + len(blob)
        words = [0xE92D1000, 0xE10FC000,  # push {ip}; mrs ip,cpsr
                 arm.enc_movw(4, FIRST_GLYPH), 0xE1500004 | source << 16,
                 0, arm.enc_movw(4, last), 0xE1500004 | source << 16, 0,
                 arm.enc_movw(4, (start - FIRST_GLYPH * 8) & 0xFFFF),
                 arm.enc_movt(4, (start - FIRST_GLYPH * 8) >> 16), 0,
                 0xE51B4030,  # original ldr r4,[fp,#-0x30]
                 0xE128F00C, 0xE8BD1000, 0]  # msr cpsr_f,ip; pop {ip}; b resume
        words[4] = arm.enc_b(entry + 16, entry + 44, cond=3)  # LO -> native
        words[7] = arm.enc_b(entry + 28, entry + 44, cond=8)  # HI -> native
        words[10] = arm.enc_b(entry + 40, entry + 48)
        words[14] = arm.enc_b(entry + 56, site + 4)
        blob += struct.pack(f'<{len(words)}I', *words)
        patches.append((site, 0xE51B4030, arm.enc_b(site, entry), 'DotLCD glyph resource lookup'))
    patches.extend((
        (0x00CE3834, arm.enc_movw(12, 0x1DD), arm.enc_movw(12, last), 'DotLCD height resource bound'),
        (0x00CE38D4, arm.enc_movw(2, 0x1DE), arm.enc_movw(2, last), 'DotLCD bitmap resource bound'),
    ))
    return bytes(blob), patches, {
        'descriptor_va': hex(start), 'bitmap_va': hex(bitmap_start),
        'glyph_ids': {key: hex(FIRST_GLYPH + i) for i, (key, _, _) in enumerate(specs)},
        'resource_bytes': len(blob), 'dimensions': [32, 26],
    }


def build_templates(
    buf: bytes | bytearray,
    films: list[dict],
    *,
    glyph_ids: list[int] | None = None,
) -> bytes:
    specs = selected_films(films)
    if glyph_ids is None:
        glyph_ids = [FIRST_GLYPH + index for index in range(len(specs))]
    if len(glyph_ids) != len(specs):
        raise ValueError('肩屏模板 glyph_ids 数量与胶片数不匹配')
    native = bytes(buf[NATIVE_TEMPLATE:NATIVE_TEMPLATE + TEMPLATE_SIZE])
    if (struct.unpack_from('<I', native, 4)[0] != 0x9F
            or struct.unpack_from('<I', native, 12)[0] != 0x12
            or struct.unpack_from('<2H', native, 24) != (32, 26)):
        raise ValueError('原厂肩屏胶片模板格式异常')
    result = bytearray()
    for gid in glyph_ids:
        template = bytearray(native)
        struct.pack_into('<I', template, 4, gid)
        result += template
    return bytes(result)


def build_selectors(start: int, films: list[dict], templates: int) -> tuple[bytes, list[tuple[int, int, int, str]]]:
    specs = selected_films(films)
    words: list[int] = []
    labels: dict[str, int] = {}
    fixups: list[tuple[int, str | int, int, bool]] = []
    emit = words.append

    def mark(label: str) -> None:
        labels[label] = start + len(words) * 4

    def branch(target: str | int, cond: int = 14, *, link: bool = False) -> None:
        fixups.append((len(words), target, cond, link))
        emit(0)

    def constant(reg: int, value: int) -> None:
        emit(arm.enc_movw(reg, value & 0xFFFF))
        if value > 0xFFFF:
            emit(arm.enc_movt(reg, value >> 16))

    mark('cache')
    emit(arm.enc_cmp_imm8(0, 0))
    branch(0x029D33E8, 1)  # already matched a stock value: original CMP/branch
    emit(0xE92D000F)
    constant(2, 0x013841DF)
    emit(0xE5D22000)
    emit(arm.enc_cmp_imm8(2, 1))
    branch('cache_reject', 1)
    emit(0xE1942005)  # orrs r2,r4,r5
    branch('cache_reject', 1)
    emit(0xEC510B18)  # vmov r0,r1,d8
    emit(arm.enc_cmp_imm8(1, 0))
    branch('cache_reject', 1)
    emit(0xE1500008)  # cmp r0,r8; no UI/BKUP-domain guessing
    branch('cache_reject', 1)
    emit(arm.enc_mov_imm(3, 1))  # r3=1 -> cache reject path
    branch('match_common')

    mark('cache_reject')
    emit(0xE8BD000F)
    emit(arm.enc_cmp_imm8(0, 0))
    branch(0x029D33E8)

    mark('live')
    branch(0x029D3B00, 1)  # displaced conditional branch: keep native ETERNA
    emit(0xE92D000F)
    constant(2, 0x013841DF)
    emit(0xE5D22000)
    emit(arm.enc_cmp_imm8(2, 0))
    branch('live_reject', 1)
    emit(0xE1942005)  # orrs r2,r4,r5
    branch('live_reject', 1)
    emit(0xEC510B18)  # vmov r0,r1,d8
    emit(arm.enc_cmp_imm8(1, 0))
    branch('live_reject', 1)
    emit(arm.enc_mov_imm(3, 0))  # r3=0 -> live reject path

    mark('match_common')
    constant(2, 0x01300BA8)
    emit(0xE5D22000)
    emit(arm.enc_sub_imm8(2, 2, 0x21))
    emit(arm.enc_cmp_imm8(2, 3))
    branch('common_reject', 8)
    for index, (key, ui, _) in enumerate(specs):
        emit(arm.enc_cmp_imm8(0, ui))
        emit(0x03A01000 | index)  # moveq r1, #index
        branch('enqueue', 0)

    mark('common_reject')
    emit(arm.enc_cmp_imm8(3, 0))
    branch('cache_reject', 1)

    mark('live_reject')
    emit(0xE8BD000F)
    branch(0x029D3B20)

    mark('enqueue')
    # r1 = film index -> r1 = templates + r1 * TEMPLATE_SIZE (84)
    emit(arm.enc_mov_imm(2, TEMPLATE_SIZE))
    emit(0xE0010291)  # mul r1, r1, r2
    constant(2, templates)
    emit(0xE0811002)  # add r1, r1, r2
    # 88-byte local copy keeps 8-byte call alignment. Native enqueue copies
    # glyph/coordinates into its queue before this stack allocation is freed.
    emit(arm.enc_sub_imm8(13, 13, 88))
    emit(0xE1A0000D)
    emit(arm.enc_mov_imm(2, TEMPLATE_SIZE))
    branch(0x00D3B3CC, link=True)
    emit(arm.enc_strh_uimm(7, 13, 0x14))
    emit(arm.enc_strh_uimm(6, 13, 0x16))
    emit(0xE1A0000D)
    branch(0x0265AFFC, link=True)
    emit(arm.enc_add_imm8(13, 13, 88))
    emit(0xE8BD000F)
    branch(0x029D3B20)

    for index, target, cond, link in fixups:
        words[index] = arm.enc_b(start + index * 4, labels[target] if isinstance(target, str) else target,
                                 cond=cond, link=link)
    return struct.pack(f'<{len(words)}I', *words), [
        (0x029D33E4, 0xE3500000, arm.enc_b(0x029D33E4, labels['cache']), 'DotLCD cached film display'),
        (0x029D3AFC, 0x0A000007, arm.enc_b(0x029D3AFC, labels['live']), 'DotLCD live film display'),
    ]
