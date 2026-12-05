#!/usr/bin/env python3
"""Run the X-H1 standby hooks and their native ARM callers in Unicorn."""

from __future__ import annotations

import argparse
import struct
from pathlib import Path

from unicorn import UC_ARCH_ARM, UC_HOOK_CODE, UC_MODE_ARM, Uc
from unicorn.arm_const import (
    UC_ARM_REG_FP, UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0,
    UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_R4,
    UC_ARM_REG_R6, UC_ARM_REG_SP,
)


UI_EVENT = 0x01377208
UI_MODE = 0x0137F1FC
MAIN_STATE = 0x01EAB4E0
EXPOSURE_MODE = 0x01300BA8
KEYS = 0x0137EB50
MOVIE_REC = 0x01380229
MOVIE_SAVE = 0x0138022A
STILL_EXECUTE = 0x0137FC59
WRITING_START = 0x0137FC6C
WRITING_STOP = 0x0137FC6D
WRITING_START_ALT = 0x0137FC6F
RENDER_SCREEN = 0x0259807C
PENDING_SCREEN = 0x0137F538
TIMER3 = 0x0137EBF0
TIMER4 = 0x0137EBF4

AUTO_OFF_START = 0x016ACA50
AUTO_OFF_CANCEL = 0x016ACA3C
UI_EVENT_LOOP = 0x015B4F98
UI_DISPATCH_CALL = 0x015B5768
STANDBY_EVENT = 0xA0AF

STACK = 0x04002000
STOP = 0x04003000


class CameraProbe:
    def __init__(self, image: bytes):
        self.cpu = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        self.cpu.mem_map(0x00B51000, 0x02A00000 - 0x00B51000)
        self.cpu.mem_write(0x00B51000, image[0x00B51000:0x02A00000])
        self.cpu.mem_map(0x04000000, 0x4000)
        self.calls = []
        self.auto_off = 0
        self.native_redraw = False
        self.put(UI_MODE, 3, 1)
        self.put(MAIN_STATE, 3, 2)
        self.put(EXPOSURE_MODE, 0x21, 1)
        self.put(RENDER_SCREEN, 0x4036, 2)
        self.cpu.hook_add(UC_HOOK_CODE, self.on_code)

    def put(self, address, value, size=4):
        self.cpu.mem_write(address, value.to_bytes(size, "little"))

    def get(self, address, size=4):
        return int.from_bytes(self.cpu.mem_read(address, size), "little")

    def on_code(self, cpu, address, _size, _data):
        r0, r1, r2, r3 = (cpu.reg_read(reg) for reg in (
            UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3,
        ))
        result = 0
        if address == 0x00B510B8:
            assert r1 == 0
            result = {0x57: self.auto_off, 0x216: 0, 0x49D: 0xFF}[r0]
        elif address == 0x00D1FAE8:
            self.calls.append(("timer", r3, r0, r1, r2))
            assert self.get(r3) == 0, "定时器仍登记时重复注册"
            self.put(r3, r2)
        elif address == 0x00D1FD2C:
            self.calls.append(("cancel", r0))
        elif address in (0x00D23A88, 0x00C34D0C, 0x00C34DD0, 0x00C34D98):
            pass
        elif address == 0x00D42330:
            self.calls.append(("post", self.get(r0), self.get(r0 + 4)))
        elif address == 0x01582290:
            self.calls.append(("stock", self.get(UI_EVENT)))
            if self.native_redraw:
                self.put(RENDER_SCREEN, 0x40F2, 2)
            result = 9
        elif address == 0x0266454C:
            self.calls.append(("prepare_screen", r0))
        elif address in (0x017B2838, 0x00CE3E3C):
            # Backend image data and display worker terminate at these calls.
            pass
        elif address == 0x017B2A60:
            self.calls.append(("render", self.get(r0, 2)))
        else:
            return
        assert cpu.reg_read(UC_ARM_REG_SP) % 8 == 0, hex(address)
        cpu.reg_write(UC_ARM_REG_R0, result)
        cpu.reg_write(UC_ARM_REG_PC, cpu.reg_read(UC_ARM_REG_LR))

    def run(self, address, end=STOP):
        self.cpu.reg_write(UC_ARM_REG_SP, STACK)
        self.cpu.reg_write(UC_ARM_REG_FP, 0x12345678)
        self.cpu.reg_write(UC_ARM_REG_LR, STOP)
        self.cpu.emu_start(address, end, count=8000)
        assert self.cpu.reg_read(UC_ARM_REG_PC) == end, hex(address)
        assert self.cpu.reg_read(UC_ARM_REG_SP) == STACK, hex(address)
        assert self.cpu.reg_read(UC_ARM_REG_FP) == 0x12345678, hex(address)
        return self.cpu.reg_read(UC_ARM_REG_R0)

    def event(self, event, *, loop=False):
        self.put(UI_EVENT, event)
        self.calls.clear()
        if loop:
            self.cpu.reg_write(UC_ARM_REG_R4, UI_EVENT)
            self.cpu.reg_write(UC_ARM_REG_R6, UI_EVENT + 0x7928)
        return self.run(UI_EVENT_LOOP if loop else UI_DISPATCH_CALL, UI_DISPATCH_CALL + 4)


class NativeActorProbe(CameraProbe):
    """Keep the native actor dispatch and state transitions in the test."""

    def __init__(self, image: bytes):
        super().__init__(image)
        # Native boot initializes distinct event-source IDs. Zero values here
        # would incorrectly match the event's default parameter.
        for offset in (0x7544, 0x755C, 0x7740, 0x75AC):
            self.put(UI_EVENT + offset, 0x10000 + offset)

    def on_code(self, cpu, address, size, data):
        if address == 0x01582290:
            return  # Execute the real dispatcher, not CameraProbe's shortcut.
        if address == 0x00B510B8:
            item = cpu.reg_read(UC_ARM_REG_R0)
            result = {0x57: self.auto_off, 0x216: 0, 0x49D: 0xFF}.get(item, 0)
        elif address in (
            0x01592370, 0x015923C8, 0x0158AEF8, 0x015968C0,
            0x015ADA00, 0x01592250,
        ):
            result = 0x36  # Photo subsystem reports that live view is ready.
        elif address in (
            0x01581468, 0x015814FC, 0x0170D460, 0x017056C4,
            0x01707108, 0x0170F274, 0x016B3078, 0x0159DA6C,
            0x015985E8, 0x016F6C44, 0x016ACD98, 0x00C33E7C,
            0x016AB950, 0x016ABA50, 0x0170E388, 0x00C160B8,
        ):
            # Terminate UI/backend work outside the native actor's activity
            # reset and state transition, which both execute unchanged.
            result = 0
        else:
            return super().on_code(cpu, address, size, data)
        assert cpu.reg_read(UC_ARM_REG_SP) % 8 == 0, hex(address)
        cpu.reg_write(UC_ARM_REG_R0, result)
        cpu.reg_write(UC_ARM_REG_PC, cpu.reg_read(UC_ARM_REG_LR))


def verify_lifecycle(image: bytes, seconds: int) -> None:
    for previous, event in ((0, 0xA005), (4, 1), (4, 7)):
        camera = NativeActorProbe(image)
        camera.put(MAIN_STATE, previous, 2)
        camera.event(event)
        assert camera.get(MAIN_STATE, 2) == 3
        expiry = camera.get(TIMER4)
        assert expiry != 0, f"状态 {previous}->3 后未启动待机计时器"
        assert ("timer", TIMER4, seconds * 1000, 0, expiry) in camera.calls
        camera.run(expiry)
        camera.event(STANDBY_EVENT)
        assert camera.get(RENDER_SCREEN, 2) == 0x41AA

    camera = NativeActorProbe(image)
    camera.run(AUTO_OFF_START)
    expiry = camera.get(TIMER4)
    for _ in range(35):
        camera.event(0xA01F)  # Native NOOPERATION_FPS event is not user input.
        assert camera.get(TIMER4) == expiry
        assert not any(call[0] == "timer" for call in camera.calls)

    # The callback clears the timer slot before the UI consumes A0AF.
    # Background work in between must not arm a timer and discard that expiry.
    camera.run(expiry)
    camera.event(0xA01F)
    assert camera.get(TIMER4) == 0
    camera.event(STANDBY_EVENT)
    assert camera.get(RENDER_SCREEN, 2) == 0x41AA
    camera.event(0xA01F)
    assert camera.get(TIMER4) == 0
    assert camera.get(RENDER_SCREEN, 2) == 0x41AA
    print("原厂启动与回放返回路径、后台事件和待机到期竞态通过")


def verify(image, seconds):
    camera = CameraProbe(image)
    camera.run(AUTO_OFF_START)
    assert len(camera.calls) == 1 and camera.calls[0][:4] == (
        "timer", TIMER4, seconds * 1000, 0,
    ), camera.calls
    expiry = camera.calls[0][4]
    assert 0x0156D040 <= expiry < 0x0156DFE0
    standby_timer = ("timer", TIMER4, seconds * 1000, 0, expiry)

    camera.calls.clear()
    camera.run(expiry)
    assert camera.calls == [("post", STANDBY_EVENT, 0)]
    assert camera.get(TIMER4) == 0
    camera.event(STANDBY_EVENT, loop=True)
    assert camera.calls == [("prepare_screen", 0x1AA), ("render", 0x41AA)], camera.calls
    assert camera.get(RENDER_SCREEN, 2) == 0x41AA

    # S1 down runs the existing input handler first. Redraw only if it left
    # the display off. Cover the native redraw case, too.
    assert camera.event(7) == 9
    assert camera.calls == [("stock", 7), ("prepare_screen", 0x36), ("render", 0x4036), standby_timer]
    camera.put(RENDER_SCREEN, 0x41AA, 2)
    camera.native_redraw = True
    assert camera.event(7) == 9
    assert camera.calls == [("stock", 7)]
    camera.native_redraw = False

    for event in (6, 0xA002, 0xA003):
        camera.put(RENDER_SCREEN, 0x41AA, 2)
        assert camera.event(event) == 9
        assert camera.calls == [("stock", event)]

    camera.put(RENDER_SCREEN, 0x4036, 2)
    camera.run(AUTO_OFF_START)
    camera.event(STANDBY_EVENT)  # already re-armed after the expired event was posted
    assert camera.calls == []
    camera.calls.clear()
    camera.run(AUTO_OFF_CANCEL)
    assert camera.calls == [("cancel", expiry)]
    assert camera.get(TIMER4) == 0

    for address, value, size in (
        (UI_MODE, 4, 1), (MAIN_STATE, 4, 2), (EXPOSURE_MODE, 0x2C, 1),
        (KEYS, 1 << 0xC, 4), (KEYS, 1 << 0x12, 4),
    ):
        previous = camera.get(address, size)
        camera.put(address, value, size)
        camera.event(STANDBY_EVENT)
        assert camera.calls == [], (hex(address), camera.calls)
        camera.put(address, previous, size)

    for address, value, size in (
        (KEYS, 1 << 7, 4), (KEYS, 1 << 8, 4), (MOVIE_REC, 1, 1), (MOVIE_SAVE, 1, 1),
        (STILL_EXECUTE, 1, 1), (WRITING_START, 1, 1), (WRITING_START_ALT, 1, 1),
        (PENDING_SCREEN, 0x102, 4),
    ):
        camera.put(address, value, size)
        camera.event(STANDBY_EVENT)
        assert camera.calls == [standby_timer], (hex(address), camera.calls)
        camera.put(address, 0, size)
        camera.put(TIMER4, 0)

    camera.put(WRITING_START, 1, 1)
    camera.put(WRITING_STOP, 1, 1)
    camera.event(STANDBY_EVENT)
    assert ("render", 0x41AA) in camera.calls
    camera.put(WRITING_START, 0, 1)
    camera.put(WRITING_STOP, 0, 1)
    camera.put(RENDER_SCREEN, 0x4036, 2)

    camera.auto_off = 1
    camera.put(0x0138E644, 300, 2)
    camera.calls.clear()
    camera.run(AUTO_OFF_START)
    assert camera.calls == [
        ("timer", TIMER4, seconds * 1000, 0, expiry),
        ("timer", TIMER3, 300000, 0, 0x016AC568),
    ]
    camera.calls.clear()
    camera.run(AUTO_OFF_CANCEL)
    assert camera.calls == [("cancel", 0x016AC568), ("cancel", expiry)]
    assert camera.get(TIMER3) == camera.get(TIMER4) == 0
    verify_lifecycle(image, seconds)
    print(f"{seconds} 秒待机计时、原厂熄屏和重绘、繁忙延后与自动关机隔离通过")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path)
    parser.add_argument("--seconds", type=int, choices=(30, 60), default=30)
    args = parser.parse_args()
    verify(args.image.read_bytes(), args.seconds)


if __name__ == "__main__":
    main()
