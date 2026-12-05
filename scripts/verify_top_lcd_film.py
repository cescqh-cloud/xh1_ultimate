"""Execute the X-H1 shoulder selector and native 1bpp compositor offline.

No camera or SD card is accessed. Journal begin/end and memory primitives
are modelled; film getters, conversions and the compositor execute ARM.
Selector tests observe its enqueue interface. A separate test executes the
native enqueue and checks that its queue owns a copy after stack return.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
from pathlib import Path

from unicorn import UC_ARCH_ARM, UC_HOOK_CODE, UC_MODE_ARM, Uc
from unicorn.arm_const import (
    UC_ARM_REG_C1_C0_2, UC_ARM_REG_CPSR, UC_ARM_REG_D8, UC_ARM_REG_D9,
    UC_ARM_REG_FPEXC, UC_ARM_REG_LR, UC_ARM_REG_PC,
    UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3,
    UC_ARM_REG_R4, UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_R7,
    UC_ARM_REG_R8, UC_ARM_REG_R9, UC_ARM_REG_R10, UC_ARM_REG_R11,
    UC_ARM_REG_R12, UC_ARM_REG_SP,
)

REGS = (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3,
        UC_ARM_REG_R4, UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_R7,
        UC_ARM_REG_R8, UC_ARM_REG_R9, UC_ARM_REG_R10, UC_ARM_REG_R11,
        UC_ARM_REG_R12)
RAM, STACK, RETURN = 0x04000000, 0x04008000, 0x04000100
SELECT, ENQUEUE = 0x029D32A4, 0x0265AFFC
PHOTO, FLAG, CACHE = 0x01300BA8, 0x013841DF, 0x012F3491
TABLE, DOT, FRAME = 0x0102D724, 0x011437DC, 0x01143844
FIRST = 0x1DF
RENDER, RENDER_END = 0x00CE37F8, 0x00CE3D54
LOOKUPS = ((0x00CE3848, 0), (0x00CE38E0, 3), (0x00CE3D8C, 3))
POINT = (30, 102)
EXTRA = {19: ('NC', 6, 0x1DF), 20: ('EB', 2, 0x1E0),
         21: ('NN', 4, 0x1E1), 22: ('RA', 27, 0x1E2),
         23: ('FC', 25, 0x1E3), 24: ('P4', 26, 0x1E4)}
STOCK = {0: 0x9F, 1: 0x97, 3: 0xA1, 5: 0xA0, 7: 0x98,
         8: 0x9A, 9: 0x9B, 10: 0x99, 11: 0x9E, 12: 0x9D,
         13: 0x9C, 14: 0x93, 15: 0x95, 16: 0x96, 17: 0x94, 18: 0x1A7}
# Frozen after independently inspecting the six 32x26 assets. These hashes
# deliberately do not come from the builder or the image under test.
BITMAP_SHA256 = {
    'NC': '8a32171d117f7253acb42c7b4fea84ec69c1aa9ce62083e1d94b1696f8d28e7b',
    'EB': '771539167454ab5c637bbbbdf119dcb584b783fe3c4df92fa82ae119b522d2bc',
    'NN': 'ff5e84553e11ca5203b79ded5597ba99fb27638c78891c1e26d830da4971c489',
    'RA': 'c1df1354658b6f3ff6877fb247c9b649c970a76057fd79ecfd31cdcf8b5330ae',
    'FC': 'bfcb118d4d18e7e0b6a86f195d292c86f5a6375fd979c9ec8f6ab349ca559a3b',
    'P4': '9010bfad2cfe55fded4a5792aec48713871b278f385a814ae8e929003815ce9c',
}


class Machine:
    def __init__(self, image: bytes, *, early: bool = False) -> None:
        self.uc = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        end = 0x01500000 if early else (len(image) + 0xFFF) & ~0xFFF
        self.uc.mem_map(0x1000, end - 0x1000)
        self.uc.mem_write(0x1000, image[0x1000:end])
        self.uc.mem_map(RAM, 0x10000)
        self.uc.reg_write(UC_ARM_REG_C1_C0_2, 0xF00000)
        self.uc.reg_write(UC_ARM_REG_FPEXC, 0x40000000)
        self.calls: list[tuple[int, ...]] = []
        self.inputs: dict[str, int] = {}
        self.state_override: tuple[int, int] | None = None
        self.actual_enqueue = False
        self.aspect_exclusion = False
        self.high_word = False
        self.stop_address = RETURN
        for address in (RETURN, RENDER_END, 0x016D5B6C,
                        *(site + 4 for site, _ in LOOKUPS)):
            self.uc.hook_add(UC_HOOK_CODE, self.stop_at_boundary, begin=address, end=address)
        for address in (ENQUEUE, 0x029D3318, 0x00D420D0, 0x00D420FC,
                        0x00D3B3CC, 0x00D3B5B0):
            self.uc.hook_add(UC_HOOK_CODE, self.boundary, begin=address, end=address)
        self.uc.mem_write(0x012F170C, struct.pack('<I', PHOTO))
        self.uc.mem_write(0x012D3848, b'\x01')

    def stop_at_boundary(self, uc, address: int, _size: int, _data: object) -> None:
        # Unicorn may reuse a translated block that spans a later emu_start's
        # end address. Use an explicit instruction boundary when reusing it.
        if address == self.stop_address:
            uc.emu_stop()

    def boundary(self, uc, address: int, _size: int, _data: object) -> None:
        if address == 0x029D3318:
            if self.state_override is not None:
                uc.reg_write(UC_ARM_REG_R4, self.state_override[0])
                uc.reg_write(UC_ARM_REG_R5, self.state_override[1])
            if self.aspect_exclusion:
                uc.reg_write(UC_ARM_REG_D9, 6)
            if self.high_word:
                uc.reg_write(UC_ARM_REG_D8, uc.reg_read(UC_ARM_REG_D8) | (1 << 32))
            self.inputs = {'live_ui': uc.reg_read(UC_ARM_REG_D8),
                           'cache': uc.reg_read(UC_ARM_REG_R8)}
            return
        if address == ENQUEUE:
            body = uc.mem_read(uc.reg_read(UC_ARM_REG_R0), 0x54)
            self.calls.append((struct.unpack_from('<I', body, 4)[0],
                               struct.unpack_from('<I', body, 12)[0],
                               *struct.unpack_from('<4H', body, 20)))
            if self.actual_enqueue:
                return
        elif address in (0x00D3B3CC, 0x00D3B5B0):
            dest, source, length = (uc.reg_read(reg) for reg in REGS[:3])
            payload = (bytes(uc.mem_read(source, length)) if address == 0x00D3B3CC
                       else bytes([source & 255]) * length)
            uc.mem_write(dest, payload)
        else:
            uc.reg_write(UC_ARM_REG_R0, 0)
        uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

    def run(self, address: int, arg0: int = 0, arg1: int = 0,
            *, stop: int = RETURN) -> None:
        self.uc.reg_write(UC_ARM_REG_CPSR, 0x13)
        for i, reg in enumerate(REGS):
            self.uc.reg_write(reg, 0x11110000 + i * 0x101)
        self.uc.reg_write(UC_ARM_REG_R0, arg0)
        self.uc.reg_write(UC_ARM_REG_R1, arg1)
        self.uc.reg_write(UC_ARM_REG_SP, STACK)
        self.uc.reg_write(UC_ARM_REG_LR, RETURN)
        self.stop_address = stop
        self.uc.emu_start(address, stop, count=3000000)
        if self.uc.reg_read(UC_ARM_REG_PC) != stop:
            raise RuntimeError(f'ARM instruction limit at {self.uc.reg_read(UC_ARM_REG_PC):#x}')

    def select(self, mode: int, cache: int, flag: int, *, context: int = 0x21,
               state: tuple[int, int] | None = None, actual: bool = False,
               aspect: bool = False, high_word: bool = False) -> list[tuple[int, ...]]:
        self.uc.mem_write(PHOTO, bytes([context]))
        self.uc.mem_write(PHOTO + 0x6F, bytes([mode]))
        self.uc.mem_write(FLAG, bytes([flag]))
        self.uc.mem_write(CACHE, bytes([cache]))
        self.uc.mem_write(CACHE - 2, b'\x05' if aspect else b'\0')
        self.uc.mem_write(0x012F32E3, b'\x10')  # movie backup; deliberately independent
        self.uc.mem_write(0x0251E4B4, bytes(0x1700))
        self.calls.clear()
        self.state_override, self.actual_enqueue = state, actual
        self.aspect_exclusion, self.high_word = aspect, high_word
        self.run(SELECT, *POINT)
        assert self.uc.reg_read(UC_ARM_REG_SP) == STACK
        for i, reg in enumerate(REGS[4:12], 4):
            assert self.uc.reg_read(reg) == 0x11110000 + i * 0x101
        return self.calls.copy()

    def populate_cache(self, mode: int, context: int) -> tuple[int, int]:
        self.uc.mem_write(PHOTO, bytes([context]))
        self.uc.mem_write(PHOTO + 0x6F, bytes([mode]))
        self.uc.mem_write(CACHE, b'\xff')
        self.uc.mem_write(CACHE + 0x1704, b'\xff')
        self.run(0x016D5B3C, stop=0x016D5B6C)
        return self.uc.mem_read(CACHE, 1)[0], self.uc.mem_read(CACHE + 0x1704, 1)[0]

    def render(self, glyphs: tuple[int, ...], *, point: tuple[int, int] = POINT,
               fill: int = 0xFF) -> tuple[int, bytes, int]:
        uc = self.uc
        uc.mem_write(DOT, bytes(0x8868))
        uc.mem_write(FRAME, bytes([fill]) * 0x800)
        uc.mem_write(DOT + 0x16, bytes(point))
        uc.mem_write(DOT + 0x1A, struct.pack(f'<{len(glyphs)}H', *glyphs))
        uc.mem_write(DOT + 0x56, bytes([len(glyphs)]))
        uc.mem_write(STACK - 0x30, struct.pack('<I', TABLE))
        uc.mem_write(STACK - 0x80, struct.pack('<I', DOT))
        uc.reg_write(UC_ARM_REG_CPSR, 0x13)
        uc.reg_write(UC_ARM_REG_SP, STACK - 0x90)
        uc.reg_write(UC_ARM_REG_R11, STACK)
        uc.reg_write(UC_ARM_REG_R9, DOT)
        self.stop_address = RENDER_END
        uc.emu_start(RENDER, RENDER_END, count=3000000)
        assert uc.reg_read(UC_ARM_REG_PC) == RENDER_END
        height = struct.unpack('<I', uc.mem_read(STACK - 0x44, 4))[0]
        return uc.reg_read(UC_ARM_REG_R4), bytes(uc.mem_read(FRAME, 0x800)), height


def verify(stock: bytes, baseline: bytes, image: bytes, film_count: int) -> dict:
    failures: list[str] = []
    counts: dict[str, int] = {}

    def check(group: str, valid: bool, detail: object) -> None:
        counts[group] = counts.get(group, 0) + 1
        if not valid:
            failures.append(f'{group}: {detail}')

    original, before, after = Machine(stock), Machine(baseline), Machine(image)
    active = dict(list(EXTRA.items())[:film_count - 16])
    for mode, glyph in STOCK.items():
        for flag in (0, 1):
            native = original.select(mode, mode, flag)
            expected = [(glyph, 0x12, *POINT, 32, 26)]
            check('stock_16', native == before.select(mode, mode, flag)
                  == after.select(mode, mode, flag) == expected, (mode, flag, native))
    for context in range(0x21, 0x25):
        for mode, (name, ui, glyph) in active.items():
            caches = after.populate_cache(mode, context)
            check('native_cache_producer', caches == before.populate_cache(mode, context)
                  == (ui, ui), (name, context, caches))
            for flag, cache in ((0, 255), (1, caches[0])):
                actual = after.select(mode, cache, flag, context=context)
                check('new_film', actual == [(glyph, 0x12, *POINT, 32, 26)],
                      (name, context, flag, actual))
    for mode in (*STOCK, *EXTRA, 2, 4, 6, 25, 127, 255):
        for flag in (0, 1, 2):
            for cache in (0, 2, 4, 6, 15, 19, 22, 25, 26, 27, 255):
                for context in (0, 0x20, 0x21, 0x24, 0x2C):
                    previous = before.select(mode, cache, flag, context=context)
                    current = after.select(mode, cache, flag, context=context)
                    enabled = (mode in active and context in range(0x21, 0x25)
                               and (flag == 0 or flag == 1 and cache == active[mode][1]))
                    if not enabled:
                        check('unchanged_inputs', current == previous,
                              (mode, cache, flag, context, previous, current))
    for mode, (name, ui, _) in active.items():
        for cache in range(256):
            if cache != ui:
                check('stale_cache', after.select(mode, cache, 1)
                      == before.select(mode, cache, 1), (name, cache))
        for flag in (0, 1):
            for state in ((1, 0), (0, 1), (1, 1)):
                check('suppressed', after.select(mode, ui, flag, state=state)
                      == before.select(mode, ui, flag, state=state), (name, flag, state))
            for context in range(0x21, 0x25):
                check('aspect_exclusion', after.select(mode, ui, flag, context=context, aspect=True)
                      == before.select(mode, ui, flag, context=context, aspect=True) == [],
                      (name, flag, context))
                check('wide_live_ui', after.select(mode, ui, flag, context=context, high_word=True)
                      == before.select(mode, ui, flag, context=context, high_word=True),
                      (name, flag, context))
    for mode in range(256):
        if mode not in STOCK and mode not in active:
            for flag in (0, 1):
                check('unknown_modes', after.select(mode, 255, flag)
                      == before.select(mode, 255, flag), (mode, flag))
    # A real enqueue must copy the stack template's glyph and coordinates.
    for mode, (name, ui, glyph) in active.items():
        calls = after.select(mode, ui, 0, actual=True)
        queue = after.uc.mem_read(0x0251F038, 16)
        check('native_enqueue_copy', calls == [(glyph, 0x12, *POINT, 32, 26)]
              and struct.unpack_from('<I', queue, 8)[0] == glyph
              and struct.unpack_from('<2H', queue, 4) == POINT,
              (name, calls, queue.hex()))

    # These machines deliberately do not map seg1. The renderer's resource
    # lookups must remain usable before any seg1 code is present.
    old_draw, new_draw = Machine(baseline, early=True), Machine(image, early=True)
    resource_bases: dict[int, int] = {}
    # Execute each displaced resource lookup with live LR, IP, all flags and
    # SP sentinels. The patched adapters may change only the LDR destination.
    for site, source in LOOKUPS:
        for glyph in (*range(0x1E6), 0xFFF, 0x1000, 0x1001, 0x1002, 0xFFFF):
            for cpsr in (0xA8000013, 0xF8000013):
                uc = new_draw.uc
                for i, reg in enumerate(REGS):
                    uc.reg_write(reg, 0x11110000 + i * 0x101)
                uc.reg_write(UC_ARM_REG_R11, STACK)
                uc.reg_write(REGS[source], glyph)
                uc.reg_write(UC_ARM_REG_SP, STACK - 0x90)
                uc.reg_write(UC_ARM_REG_LR, 0x12345678)
                uc.reg_write(UC_ARM_REG_CPSR, cpsr)
                uc.mem_write(STACK - 0x30, struct.pack('<I', TABLE))
                preserved = [(reg, uc.reg_read(reg)) for reg in (*REGS, UC_ARM_REG_SP, UC_ARM_REG_LR)
                             if reg != UC_ARM_REG_R4]
                new_draw.stop_address = site + 4
                uc.emu_start(site, site + 4, count=200)
                custom = FIRST <= glyph < FIRST + len(active)
                base = uc.reg_read(UC_ARM_REG_R4)
                if custom:
                    name = EXTRA[19 + glyph - FIRST][0]
                    descriptor = bytes(uc.mem_read(base + glyph * 8, 8))
                    width, height, reserved, pointer = struct.unpack('<BBHI', descriptor)
                    valid = ((width, height, reserved) == (32, 26, 0)
                             and 0x00B00000 <= pointer < 0x01500000 - 104)
                    check('lookup_descriptor', valid, (hex(site), name, descriptor.hex()))
                    if valid:
                        digest = hashlib.sha256(bytes(uc.mem_read(pointer, 104))).hexdigest()
                        check('fixed_bitmap', digest == BITMAP_SHA256[name], (hex(site), name, digest))
                    resource_bases.setdefault(glyph, base)
                    check('lookup_base', base == resource_bases[glyph], (hex(site), name, hex(base)))
                check('lookup_registers', all(uc.reg_read(reg) == value for reg, value in preserved)
                      and uc.reg_read(UC_ARM_REG_CPSR) == cpsr and (custom or base == TABLE),
                      (hex(site), glyph, hex(cpsr)))
    check('stock_resource_table', baseline[TABLE:TABLE + 0x1DF * 8]
          == image[TABLE:TABLE + 0x1DF * 8], 'original descriptors changed')
    for glyph in range(0x1DF):
        for tokens, point, fill in (((glyph,), POINT, 0xFF),
                                    ((0x1001, glyph), (0, 0), 0)):
            check('native_pixels', new_draw.render(tokens, point=point, fill=fill)
                  == old_draw.render(tokens, point=point, fill=fill), glyph)
    for glyph in (*range(FIRST + len(active), 0x1E5), 0x1E5, 0x1FF, 0xFFF, 0x1000, 0x1001, 0x1002, 0xFFFF):
        check('unknown_glyphs', new_draw.render((glyph,)) == old_draw.render((glyph,)), glyph)
    # Resolve the patched draw lookup, then feed the same resource to the
    # untouched native renderer under an original glyph ID as the oracle.
    oracle_ids = {glyph: index + 1 for index, (_, _, glyph) in enumerate(active.values())}
    for index, (name, _, glyph) in enumerate(active.values()):
        uc = new_draw.uc
        uc.mem_write(STACK - 0x30, struct.pack('<I', TABLE))
        uc.reg_write(UC_ARM_REG_R11, STACK)
        uc.reg_write(UC_ARM_REG_R3, glyph)
        uc.reg_write(UC_ARM_REG_SP, STACK - 0x90)
        new_draw.stop_address = 0x00CE38E4
        uc.emu_start(0x00CE38E0, 0x00CE38E4, count=200)
        descriptor = bytes(uc.mem_read(uc.reg_read(UC_ARM_REG_R4) + glyph * 8, 8))
        width, height, _, pointer = struct.unpack('<BBHI', descriptor)
        check('new_dimensions', (width, height) == (32, 26), (name, width, height))
        if (width, height) != (32, 26):
            continue
        bitmap = bytes(uc.mem_read(pointer, 104))
        oracle_bitmap = RAM + 0x2000 + index * 104
        old_draw.uc.mem_write(TABLE + oracle_ids[glyph] * 8, descriptor[:4] + struct.pack('<I', oracle_bitmap))
        old_draw.uc.mem_write(oracle_bitmap, bitmap)
    for name, _, glyph in active.values():
        neighbor = FIRST + (glyph - FIRST + 1) % len(active)
        for point in ((0, 0), POINT, (96, 102), (127, 127)):
            for prefix in ((), (0x1001,), (0x1002,)):
                for sequence in ((glyph,), (glyph, 0x5F), (0x5F, glyph),
                                 (glyph, 0x93), (0x5F, glyph, 0x5F),
                                 (glyph, neighbor), (neighbor, 0x5F, glyph)):
                    reference = tuple(oracle_ids.get(item, item) for item in sequence)
                    check('new_native_pixels', new_draw.render((*prefix, *sequence), point=point)
                          == old_draw.render((*prefix, *reference), point=point),
                          (name, point, prefix, sequence))
    return {'checks_passed': not failures, 'film_count': film_count,
            'image_sha256': hashlib.sha256(image).hexdigest(),
            'baseline_sha256': hashlib.sha256(baseline).hexdigest(),
            'scope': __doc__, 'counts': counts, 'failures': failures}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--stock', type=Path, required=True)
    parser.add_argument('--baseline', type=Path, required=True)
    parser.add_argument('--image', type=Path, required=True)
    parser.add_argument('--film-count', type=int, choices=(20, 22), required=True)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    result = verify(args.stock.read_bytes(), args.baseline.read_bytes(), args.image.read_bytes(), args.film_count)
    if args.output:
        args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    print(json.dumps({k: v for k, v in result.items() if k not in ('scope', 'failures')}, ensure_ascii=False))
    for failure in result['failures'][:12]:
        print(failure)
    if result['failures']:
        raise SystemExit(f"FAIL: {len(result['failures'])} checks")


if __name__ == '__main__':
    main()
