"""Regression test for the 24-film S3 LCD font in a reconstructed SD fast boot."""
import argparse
from pathlib import Path
import struct

import verify_top_lcd_classic as lcd
import build_fastboot as fast


CASES = [
    ("100", "3.2", "800"), ("100", "1.2", "800"), ("100", "11", "800"),
    ("100", "3.2", "800"), ('1.3"', "2.8", "400"), ('1.2"', "1.2", "800"),
    ('2GZZ"', "---", "AUTO"), ("----", "---", "----"),
]


def check_frames(image):
    vm = lcd.ClassicLcdMachine(image, early_seg0_only=False)
    base = lcd.assets.render_vintage_film_bitmap(18, film_count=24)
    for n, values in enumerate(CASES):
        r = vm.dispatch_frame(mode=18, commit=True, exp_values=values, preserve_state=n > 0)
        buf, spi, heights = vm.render_mailbox_frame(r["msgs"])
        assert buf == spi and heights, (values, heights)
        grid = lcd.unpack_fb_to_logical(buf)
        ref = lcd.assets.overlay_exposure_on_bitmap(base, *values)
        errors = sum(grid[y][x] != ((ref[y * 16 + x // 8] >> (7 - x % 8)) & 1)
                     for y in range(128) for x in range(128))
        assert errors == 0, (values, errors)


def main():
    if not __debug__:
        raise RuntimeError("Run without -O")
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("full", "fastboot", "dat"):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    target = args.full.read_bytes()
    mini = args.fastboot.read_bytes()
    span = fast.lcd_exposure_span(target)
    assert span is not None, "Missing S3 font descriptors"
    lo, hi = span
    cur = lo
    for ch, width, rows in lcd.assets.EXPOSURE_FONT_SPECS:
        rb = (width + 7) // 8
        shift = rb * 8 - width
        expected = b"".join(
            (int(row, 2) << shift).to_bytes(rb, "big")
            for row in rows
        )
        assert target[cur : cur + len(expected)] == expected, ch
        cur += (len(expected) + 3) & ~3
    a, b, c, d = struct.unpack_from("<4I", mini, fast.TBL_PTRS_VA)
    stock = fast.unpack_pure_flash_215(args.dat)
    for fill in (0, 0xff, 0xa5):
        mem = bytearray(stock)
        mem[lo:hi] = bytes([fill]) * (hi - lo)
        for group in (d, a, b, c):
            assert fast.simulate_apply_group(mem, mini, group)
        mismatches = [pos for pos in range(lo, hi) if mem[pos] != target[pos]]
        assert not mismatches, (hex(fill), len(mismatches), hex(mismatches[0]))
        check_frames(bytes(mem))
        print(f"PASS fill={fill:#04x} font={hi - lo} bytes, {len(CASES)} ARM/SPI frames")


if __name__ == "__main__":
    main()
