"""Opt-in display standby for the X-H1 2.15 SD image."""

from __future__ import annotations

import struct

import patch_xh1_film_suite as arm


TIMEOUTS = (30, 60)
STOCK_FFBOOT_SHA256 = "fb00fe1ad3b76ed228fe949d2cf4479a9b6307ca7cbfd8829c6179cb28f063c0"
STANDBY_EVENT = 0xA0AF  # Outside the stock UI event range, consumed by this patch.
STANDBY_TIMER = 4        # Reserved UI_TIMER_STANDBY slot, distinct from auto-off (3).
UI_TASK = 0x123

UI_EVENT = 0x01377208
UI_MODE = 0x0137F1FC
MAIN_STATE = 0x01EAB4E0
EXPOSURE_MODE = 0x01300BA8
STILL_EXECUTE = 0x0137FC59
WRITING_START = 0x0137FC6C
WRITING_STOP = 0x0137FC6D
WRITING_START_ALT = 0x0137FC6F
MOVIE_REC = 0x01380229
MOVIE_SAVE = 0x0138022A
PENDING_SCREEN = 0x0137F538
RENDER_SCREEN = 0x0259807C

TIMER_START = 0x016ABB78
TIMER_CANCEL = 0x016ABC54
TIMER_ACTIVE = 0x016AC5F0
TIMER_EXPIRED = 0x016AC3E4
POST_EVENT = 0x00C17F64
KEY_HELD = 0x00C15888
KEY_WORD = 0x0137EB50  # native KEY_HELD(7/8), first word of the logical key state
STOCK_DISPATCH = 0x01582290
QUEUE_SCREEN = 0x01707860
SEND_SCREEN = 0x0170777C
FLUSH_SCREEN = 0x01707998

LCD_OFF = 0x506
PHOTO_LIVE_VIEW = 0x102
DISPLAY_OFF = 0x41AA  # renderer command produced by UI_LIB_LCD_OFF

PUSH_R4_LR = 0xE92D4010
POP_R4_PC = 0xE8BD8010
EQ, NE, HI, AL = 0, 1, 8, 14


def build_standby_stubs(
    start: int, seconds: int, *, wb_snapshot: int | None = None,
) -> tuple[bytes, list[tuple[int, int, int, str]]]:
    if seconds not in TIMEOUTS:
        raise ValueError(f"拍摄待机时间应为 {TIMEOUTS} 秒")

    words: list[int] = []
    labels: dict[str, int] = {}
    fixups: list[tuple[int, str, int, bool]] = []
    emit = words.append

    def pc() -> int:
        return start + len(words) * 4

    def mark(name: str) -> None:
        labels[name] = pc()

    def branch(target: int | str, *, cond: int = AL, link: bool = False) -> None:
        if isinstance(target, str):
            fixups.append((len(words), target, cond, link))
            emit(0)
        else:
            emit(arm.enc_b(pc(), target, link=link, cond=cond))

    def load_constant(reg: int, value: int) -> None:
        emit(arm.enc_movw(reg, value & 0xFFFF))
        if value > 0xFFFF:
            emit(arm.enc_movt(reg, value >> 16))

    def read(reg: int, address: int, instruction: int) -> None:
        load_constant(reg, address)
        emit(instruction | (reg << 16) | (reg << 12))

    def expire_wb(*, on_release: bool = False) -> None:
        if wb_snapshot is None:
            return
        if on_release:
            read(0, KEY_WORD, 0xE5900000)
            emit(0xE3100D06)  # tst r0, #0x180; either shutter switch held
            branch("wb_still_held", cond=NE)
        load_constant(0, wb_snapshot)
        emit(arm.enc_mov_imm(1, 0))
        emit(0xE5801000)      # clear one volatile word
        if on_release:
            mark("wb_still_held")

    # Keep the original return value and the auto-off registration that follows.
    mark("cancel_both")
    emit(PUSH_R4_LR)
    branch(TIMER_CANCEL, link=True)
    emit(0xE1A04000)  # mov r4, r0
    emit(arm.enc_mov_imm(0, STANDBY_TIMER))
    branch(TIMER_CANCEL, link=True)
    emit(0xE1A00004)  # mov r0, r4
    emit(POP_R4_PC)

    mark("arm_if_photo")
    emit(PUSH_R4_LR)
    branch("photo_permitted", link=True)
    emit(arm.enc_cmp_imm8(0, 1))
    branch("arm_timer", link=True, cond=EQ)
    emit(arm.enc_mov_imm(0, 0x57))  # displaced UI_SETP_AUTO_POWER_OFF load
    emit(POP_R4_PC)

    mark("arm_timer")
    load_constant(0, UI_TASK)
    load_constant(1, seconds * 1000)
    callback_index = len(words)
    emit(0)  # filled with MOVW/MOVT of the native timer callback
    emit(0)
    emit(arm.enc_mov_imm(3, STANDBY_TIMER))
    branch(TIMER_START)

    mark("expire")
    emit(PUSH_R4_LR)
    load_constant(0, UI_TASK)
    emit(arm.enc_mov_imm(1, STANDBY_TIMER))
    branch(TIMER_EXPIRED, link=True)
    load_constant(0, STANDBY_EVENT)
    emit(arm.enc_mov_imm(1, 0))
    branch(POST_EVENT, link=True)
    emit(POP_R4_PC)

    mark("photo_permitted")
    emit(PUSH_R4_LR)
    for address, instruction, value, rejected in (
        (UI_MODE, 0xE5D00000, 3, NE),       # record scene
        (MAIN_STATE, 0xE1D000B0, 3, NE),    # main shooting actor
        (0x0138E5B1, 0xE5D00000, 1, EQ),    # normal auto-off eligibility
        (0x01301104, 0xE5D00000, 1, EQ),    # normal auto-off eligibility in record scene
    ):
        read(0, address, instruction)
        emit(arm.enc_cmp_imm8(0, value))
        branch("reject", cond=rejected)
    read(0, EXPOSURE_MODE, 0xE5D00000)
    emit(arm.enc_sub_imm8(0, 0, 0x21))  # P/S/A/M
    emit(arm.enc_cmp_imm8(0, 3))
    branch("reject", cond=HI)
    for key in (0x0C, 0x12):  # USB and HDMI/HDTV detection
        emit(arm.enc_mov_imm(0, key))
        branch(KEY_HELD, link=True)
        emit(arm.enc_cmp_imm8(0, 0))
        branch("reject", cond=NE)
    emit(arm.enc_mov_imm(0, 1))
    emit(POP_R4_PC)
    mark("reject")
    emit(arm.enc_mov_imm(0, 0))
    emit(POP_R4_PC)

    # Both the timer expiry and user input reach this hook on the UI task.
    mark("dispatch")
    emit(0xE92D4030)  # push {r4, r5, lr}
    emit(0xE24DD004)  # sub sp, sp, #4
    read(5, UI_EVENT, 0xE5900000)
    load_constant(4, STANDBY_EVENT)
    emit(0xE1550004)  # cmp r5, r4
    branch("blank_display", cond=EQ)
    branch("photo_permitted", link=True)
    emit(0xE58D0000)  # str r0, [sp] ; eligibility before native state changes
    branch(STOCK_DISPATCH, link=True)
    emit(0xE1A04000)  # mov r4, r0
    emit(0xE3C55B03)  # bic r5, r5, #0xc00 (key up/down modifiers)
    emit(arm.enc_sub_imm8(5, 5, 7))
    emit(arm.enc_cmp_imm8(5, 1))  # S1 or S2; stock dispatch has already seen it
    branch("check_transition", cond=HI)
    expire_wb(on_release=True)
    read(0, UI_MODE, 0xE5D00000)
    emit(arm.enc_cmp_imm8(0, 3))
    branch("dispatch_return", cond=NE)
    read(0, RENDER_SCREEN, 0xE1D000B0)
    load_constant(1, DISPLAY_OFF)
    emit(0xE1500001)  # cmp r0, r1
    branch("ensure_timer", cond=NE)
    load_constant(0, PHOTO_LIVE_VIEW)
    emit(arm.enc_mov_imm(1, 0))
    branch(SEND_SCREEN, link=True)
    branch("ensure_timer")

    mark("check_transition")
    # Native startup/playback actions can reset inactivity before changing to
    # the photo state. Repair that transition after the dispatcher returns.
    # Already-eligible background events must not rearm a posted expiry.
    emit(0xE59D0000)  # ldr r0, [sp]
    emit(arm.enc_cmp_imm8(0, 1))
    branch("dispatch_return", cond=EQ)

    mark("ensure_timer")
    # A shutter event can return before the stock inactivity reset. Start the
    # next interval if that input did not already arm the standby timer.
    read(0, RENDER_SCREEN, 0xE1D000B0)
    load_constant(1, DISPLAY_OFF)
    emit(0xE1500001)  # cmp r0, r1
    branch("dispatch_return", cond=EQ)
    emit(arm.enc_mov_imm(0, STANDBY_TIMER))
    branch(TIMER_ACTIVE, link=True)
    emit(arm.enc_cmp_imm8(0, 0))
    branch("dispatch_return", cond=NE)
    branch("photo_permitted", link=True)
    emit(arm.enc_cmp_imm8(0, 1))
    branch("arm_timer", link=True, cond=EQ)
    branch("dispatch_return")

    mark("blank_display")
    emit(arm.enc_mov_imm(4, 0))
    emit(arm.enc_mov_imm(0, STANDBY_TIMER))
    branch(TIMER_ACTIVE, link=True)
    emit(arm.enc_cmp_imm8(0, 0))
    branch("dispatch_return", cond=NE)  # An intervening input already rearmed it.
    branch("photo_permitted", link=True)
    emit(arm.enc_cmp_imm8(0, 1))
    branch("dispatch_return", cond=NE)
    read(0, RENDER_SCREEN, 0xE1D000B0)
    for screen in (0x4036, 0x40F2, 0x4005):
        load_constant(1, screen)
        emit(0xE1500001)  # cmp r0, r1
        branch("screen_ready", cond=EQ)
    branch("retry_unless_off")

    mark("screen_ready")
    for key in (7, 8):  # No blanking while the shutter is held.
        emit(arm.enc_mov_imm(0, key))
        branch(KEY_HELD, link=True)
        emit(arm.enc_cmp_imm8(0, 0))
        branch("retry", cond=NE)
    for address in (MOVIE_REC, MOVIE_SAVE):
        read(0, address, 0xE5D00000)
        emit(arm.enc_cmp_imm8(0, 0))
        branch("retry", cond=NE)
    # The native still-write start/stop bytes latch until its next operation.
    read(0, WRITING_STOP, 0xE5D00000)
    emit(arm.enc_cmp_imm8(0, 1))
    branch("check_pending_screen", cond=EQ)
    for address in (STILL_EXECUTE, WRITING_START, WRITING_START_ALT):
        read(0, address, 0xE5D00000)
        emit(arm.enc_cmp_imm8(0, 0))
        branch("retry", cond=NE)
    mark("check_pending_screen")
    read(0, PENDING_SCREEN, 0xE5900000)
    emit(arm.enc_cmp_imm8(0, 0))
    branch("retry", cond=NE)
    expire_wb()
    load_constant(0, LCD_OFF)
    branch(QUEUE_SCREEN, link=True)
    branch(FLUSH_SCREEN, link=True)
    branch("dispatch_return")

    mark("retry_unless_off")
    load_constant(1, DISPLAY_OFF)
    emit(0xE1500001)  # cmp r0, r1
    branch("dispatch_return", cond=EQ)
    mark("retry")
    branch("arm_timer", link=True)
    mark("dispatch_return")
    emit(0xE1A00004)  # mov r0, r4
    emit(0xE28DD004)  # add sp, sp, #4
    emit(0xE8BD8030)  # pop {r4, r5, pc}

    for index, label, cond, link in fixups:
        words[index] = arm.enc_b(start + index * 4, labels[label], link=link, cond=cond)
    words[callback_index] = arm.enc_movw(2, labels["expire"] & 0xFFFF)
    words[callback_index + 1] = arm.enc_movt(2, labels["expire"] >> 16)
    return struct.pack(f"<{len(words)}I", *words), [
        (0x016ACA48, 0xEBFFFC81, labels["cancel_both"], "cancel standby with native auto-off timer"),
        (0x016ACAE0, 0xE3A00057, labels["arm_if_photo"], "arm independent shooting standby timer"),
        (0x015B5768, 0xEBFF32C8, labels["dispatch"], "dispatch standby and wake on UI task"),
    ]
