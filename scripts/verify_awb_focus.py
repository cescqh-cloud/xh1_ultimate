"""Run both native preview callers, the update packer and still export under ARM.
The synthetic records isolate two sources of gain jumps. This does not emulate AF.
"""
from pathlib import Path
import argparse
import struct

from unicorn.arm_const import UC_ARM_REG_R4, UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_SP
from verify_awb_capture_output import (
    DAYLIGHT, INDOOR, WARM, NativeMachine, PHOTO_CONTEXT, PRIORITIES, RECORD,
    device_gains, expected_output, native_capture, pack_gains,
)
from verify_awb_integration import PARAM, RAM, STACK

LIVE_GRB = 0x01F713B0
LIVE_RAW = 0x02052E64
PREVIEW = 0x01EAD9D0
UPDATE = RAM + 0x7900
CALLERS = ((0x019061F0, UC_ARM_REG_R5), (0x01906890, UC_ARM_REG_R6))


def preview(machine, caller, raw, gains, *, seed_cache=True):
    start, reg = caller
    mem = machine.uc
    if seed_cache:
        mem.mem_write(LIVE_GRB, pack_gains(gains))
        mem.mem_write(LIVE_RAW, pack_gains(raw))
    mem.mem_write(PREVIEW, b"\xa5" * 0x100)
    machine.call(start, stop=start + 40, extra={reg: PREVIEW})
    assert mem.reg_read(UC_ARM_REG_SP) == STACK and mem.reg_read(reg) == PREVIEW
    assert mem.mem_read(PREVIEW, 0xaa) == b"\xa5" * 0xaa
    assert mem.mem_read(PREVIEW+0xb0, 0x50) == b"\xa5" * 0x50
    if caller == CALLERS[0]:
        mem.mem_write(PREVIEW+0x2E, b"\1")
        machine.call(0x0174D7C4, stop=0x0174D7F8,
                     extra={UC_ARM_REG_R4: PREVIEW, UC_ARM_REG_R5: UPDATE})
        rgb = UPDATE + 0x1350
    else:
        mem.mem_write(UPDATE, bytes(0x40))
        mem.mem_write(UPDATE+6, b"\1")
        machine.call(0x01760A5C, (PREVIEW, UPDATE))
        rgb = UPDATE + 0x18
    assert mem.mem_read(LIVE_GRB, 6) == pack_gains(gains)
    assert mem.mem_read(LIVE_RAW, 6) == pack_gains(raw)
    r, g, b = struct.unpack("<3H", mem.mem_read(rgb, 6))
    return g, r, b


def native_meter_updates(m):
    """Run the native measurement update, gain preparation and both packers."""
    write = m.uc.mem_write
    write(PHOTO_CONTEXT, b"\x21")
    write(PHOTO_CONTEXT + 0x56, b"\0")
    write(LIVE_RAW - 0x48, bytes(0x90))
    write(0x02014C70, b"\0")
    write(0x01D8E8D4, b"\0")
    for red in (128, 154):
        write(PARAM + 0xE9D5, bytes([red, 128, 128]))
        for percent in (80, 100, 140):
            write(LIVE_RAW + 0x28, struct.pack("<H", percent))
            for raw in (WARM, INDOOR, DAYLIGHT):
                write(RAM + 0x8048, pack_gains(raw))
                m.call(0x0190D8C8, (RAM + 0x8000, 0, 0))
                assert 0x019105EC in m.visited
                # Native clipping precedes priority. The measurement that drives
                # priority is independent of exposure and the red calibration.
                base = tuple(max(256, v * percent // 100 * k // 128)
                             for v, k in zip(raw, (128, red, 128)))
                for ui in (0, 12, 13, 0):
                    assert m.set_wb(ui) == 1
                    target = expected_output(base, raw, ui) if ui else base
                    for c in CALLERS:
                        assert preview(m, c, raw, base, seed_cache=False) == target
    print("Native meter, 3 exposure scalings, 2 red calibrations, both packers passed")


def verify(image):
    m = NativeMachine(image)
    m.initialise_defaults()
    write = m.uc.mem_write
    errors = []
    for variant in (0, 1):
        for raw in (WARM, INDOOR, DAYLIGHT):
            native_capture(m, variant, raw)
            write(PHOTO_CONTEXT, b"\x21")
            write(RECORD+0xCAE, pack_gains(INDOOR if raw != INDOOR else DAYLIGHT))
            base = device_gains(m, variant)
            for ui in (0, 12, 13, 0):
                assert m.set_wb(ui) == 1
                target = expected_output(base, raw, ui) if ui else base
                actual = []
                for flag in (0, 1, 0):
                    write(RECORD+0x2E4A, bytes([flag]))
                    snap = bytes(m.uc.mem_read(RECORD, 0x4000))
                    actual.append(device_gains(m, variant))
                    assert bytes(m.uc.mem_read(RECORD, 0x4000)) == snap
                live = [preview(m, c, raw, base) for c in (*CALLERS, CALLERS[1])]
                if actual != [target]*3 or live != [target]*3:
                    errors.append((variant, raw, ui, target, actual, live))
                if not variant and raw == WARM:
                    print(f"ui={ui} GRB still={actual}, preview={live}")
    assert not errors, f"{len(errors)} case(s) differ, first={errors[0]}"
    for ui in PRIORITIES:
        assert m.set_wb(ui) == 1
        for c in CALLERS:
            for mode in range(0x21, 0x25):
                write(PHOTO_CONTEXT, bytes([mode]))
                for gains in ((302, 395, 864), (302, 32000, 32760)):
                    assert preview(m, c, WARM, gains) == expected_output(gains, WARM, ui)
                assert preview(m, c, DAYLIGHT, WARM) == WARM
                assert preview(m, c, (302, 0, 600), WARM) == WARM
            for ctx, wb in ((0x1d, 0), (0x2c, 0), (0x21, 7)):
                write(PHOTO_CONTEXT, bytes([ctx]))
                write(PHOTO_CONTEXT+0x56, bytes([wb]))
                assert preview(m, c, WARM, WARM) == WARM
                write(PHOTO_CONTEXT+0x56, b"\0")
        native_capture(m, 0, WARM)
        write(PHOTO_CONTEXT, b"\x21")
        base = device_gains(m, 0)
        assert m.set_wb(ui) == 1
        write(RECORD+0x296C, bytes(6))
        assert device_gains(m, 0) == expected_output(base, WARM, ui)
    native_meter_updates(m)
    print("Preview init/refresh, still variants, 0/1/0 source flag and bypass checks passed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path)
    verify(parser.parse_args().image.read_bytes())
