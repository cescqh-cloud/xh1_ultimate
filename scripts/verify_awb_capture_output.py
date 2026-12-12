"""Run the native still WB parameter builder with controlled camera records."""
from __future__ import annotations

import argparse
from pathlib import Path
import struct

from unicorn.arm_const import UC_ARM_REG_R4, UC_ARM_REG_R6, UC_ARM_REG_R8

from verify_awb_integration import CONTEXT, RAM, RECORD, NativeMachine


PHOTO_CONTEXT = 0x01300BA8
STILL_WB_HANDOFF = 0x0186AC30
STILL_WB_HANDOFF_END = 0x0186AC5C
REQUEST = RAM + 0x6800
AUX = RAM + 0x6900
WARM = (302, 380, 877)
DAYLIGHT = (302, 642, 512)
INDOOR = (302, 439, 753)
PRIORITIES = {12: (-113, 133), 13: (164, -143)}


def pack_gains(gains: tuple[int, int, int]) -> bytes:
    return struct.pack("<3H", *gains)


def native_capture(machine: NativeMachine, variant: int, scene: tuple[int, int, int]) -> None:
    machine.prepare_record(0)
    for offset in (0xCAE, 0x2960, 0x296C):
        machine.uc.mem_write(RECORD + offset, pack_gains(scene))
    if variant:
        machine.uc.mem_write(RECORD + 0x354, b"\x20")
        machine.uc.mem_write(RECORD + 0x38E, b"\x02")
    machine.call(0x018A9064, (CONTEXT,))
    machine.call(0x018A9264, (CONTEXT, variant))


def device_gains(machine: NativeMachine, variant: int) -> tuple[int, int, int]:
    machine.uc.mem_write(REQUEST, bytes(0x500))
    machine.call(STILL_WB_HANDOFF, stop=STILL_WB_HANDOFF_END, extra={
        UC_ARM_REG_R4: REQUEST,
        UC_ARM_REG_R6: RECORD,
        UC_ARM_REG_R8: 3 if variant else 0,
    })
    pointer, = struct.unpack("<I", machine.uc.mem_read(REQUEST + 0x3E0, 4))
    assert pointer == REQUEST + 0x464, "native request did not publish the WB block"
    r, g, b = struct.unpack("<3H", machine.uc.mem_read(pointer + 2, 6))
    return g, r, b


def expected_output(
    original: tuple[int, int, int], scene: tuple[int, int, int], ui: int,
) -> tuple[int, int, int]:
    g, r, b = original
    _g, raw_r, raw_b = scene
    warmth = min(256, max(0, ((raw_b * 256 - raw_r * 269) * 140) // 65536))
    if not warmth or not raw_r or not raw_b:
        return original
    red, blue = PRIORITIES[ui]
    target_r = min(0x7FFF, (r * (262144 + red * warmth) + 131072) // 262144)
    target_b = min(0x7FFF, (b * (262144 + blue * warmth) + 131072) // 262144)
    return g, target_r, target_b


def check_passthrough(machine: NativeMachine, original: tuple[int, int, int]) -> None:
    for address, inactive in (
        (PHOTO_CONTEXT, 0x1D),
        (PHOTO_CONTEXT + 0x56, 7),
        (RECORD + 0x363, 7),
        (RECORD + 0x350, 9),
        (RECORD + 0x28, 7),
        (RECORD + 0x28, 8),
    ):
        previous = bytes(machine.uc.mem_read(address, 1))
        machine.uc.mem_write(address, bytes([inactive]))
        assert device_gains(machine, 0) == original, (hex(address), inactive)
        machine.uc.mem_write(address, previous)


def verify(image: bytes) -> None:
    machine = NativeMachine(image)
    machine.initialise_defaults()
    for variant in (0, 1):
        for scene in (WARM, INDOOR, DAYLIGHT):
            native_capture(machine, variant, scene)
            machine.uc.mem_write(PHOTO_CONTEXT, b"\x21")
            original = device_gains(machine, variant)
            assert all(original), (variant, scene, original)
            snapshot = bytes(machine.uc.mem_read(RECORD, 0x4000))
            for ui in PRIORITIES:
                assert machine.set_wb(ui) == 1
                expected = expected_output(original, scene, ui)
                for _ in range(3):
                    actual = device_gains(machine, variant)
                    assert actual == expected, (variant, scene, ui, original, expected, actual)
                    assert bytes(machine.uc.mem_read(RECORD, 0x4000)) == snapshot, "WB record modified"
            assert machine.set_wb(0) == 1
            assert device_gains(machine, variant) == original

    native_capture(machine, 0, DAYLIGHT)
    # The native primary estimator commits a new unshifted measurement before
    # the alternate AUTO cache catches up. The still output must use that result.
    machine.uc.mem_write(AUX, pack_gains(WARM))
    machine.call(0x01866794, (RECORD, AUX, 0))
    machine.uc.mem_write(RECORD + 0x2E4A, b"\x01")
    machine.call(0x018A9264, (CONTEXT, 0))
    original = device_gains(machine, 0)
    assert machine.set_wb(12) == 1
    assert device_gains(machine, 0) == expected_output(original, WARM, 12)
    check_passthrough(machine, original)

    large = (302, 32000, 32760)
    machine.uc.mem_write(RECORD + 0x2960, pack_gains(large))
    assert device_gains(machine, 0) == expected_output(large, WARM, 12)
    machine.uc.mem_write(RECORD + 0x296C, pack_gains((302, 256, 270)))
    assert device_gains(machine, 0) == large


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path)
    args = parser.parse_args()
    verify(args.image.read_bytes())
    print("Still WB output passed, including cached input, both native variants and repeated exports")


if __name__ == "__main__":
    main()
