"""Verify settings reads before seg1 is available. Requires Unicorn."""

from __future__ import annotations

import argparse
import struct
from pathlib import Path


SEG0_BASE = 0x00B51000
SEG1_BASE = 0x0156D000
SETTING_READ = 0x00C06810
NVRAM_MAIN = 0x012F3050
BANK_STRIDE = 0x1704


def verify(image: bytes) -> None:
    instruction = struct.unpack_from("<I", image, SETTING_READ)[0]
    assert instruction == 0xE92D4818, "设置读取入口未恢复原厂实现"

    from unicorn import UC_ARCH_ARM, UC_MODE_ARM, Uc
    from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R3

    from verify_extra_films import RAM, run, test_saved_reala

    cpu = Uc(UC_ARCH_ARM, UC_MODE_ARM)
    # Only seg0 and its working memory exist during these settings reads.
    # A jump to a seg1 trampoline would fail with an unmapped fetch.
    cpu.mem_map(SEG0_BASE, SEG1_BASE - SEG0_BASE)
    cpu.mem_write(SEG0_BASE, image[SEG0_BASE:SEG1_BASE])
    cpu.mem_map(RAM, 0x10000)

    for bank in (0, 1):
        address = NVRAM_MAIN + bank * BANK_STRIDE + 0x243
        for saved in (0, 12, 13, 16):
            cpu.mem_write(address, bytes([saved]))
            restored = run(cpu, SETTING_READ, regs={
                UC_ARM_REG_R0: 0x204,
                UC_ARM_REG_R1: bank,
                UC_ARM_REG_R3: 7,
            })
            assert restored == saved, (bank, saved, restored)
            assert cpu.mem_read(address, 1) == bytes([saved])

    # These use the native getters for current settings, C1-C7 and bracketing.
    test_saved_reala(cpu, 27, check_conversion=False)
    print("seg1 未加载时，普通设置与旧 RA 配方读取通过")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path)
    args = parser.parse_args()
    verify(args.image.read_bytes())


if __name__ == "__main__":
    main()
