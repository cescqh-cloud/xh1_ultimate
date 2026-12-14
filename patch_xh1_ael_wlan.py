"""X-H1 Ver. 2.15 实体 AE-L 键一键无确认开启无线通信补丁模块。

功能概述：
- 在「拍摄实时取景主态」（machine 0x46, state=5）与「回放单张看图主态」（machine 0x48, state=2）下，
  短按相机实体 `AE-L` 键（键码 `0x2023`），无需在菜单中修改 Fn 绑定，也无需经过任何开启确认弹窗，
  直接调用原厂安全主场景切换器 `0x01701E30(8)` 优雅收尾当前画面并拉起 Wi-Fi 无线热点等待连接；
- 退出无线通信（按 `DISP/BACK` 或 App 传完断开）后，原厂会自动根据 `0x01CEC404` 精准返回之前所在的拍摄或回放画面；
- 完备安全护栏：处于 30s/60s 熄屏待机 (`RENDER_SCREEN == 0x41AA`)、主菜单 / Q 菜单 / 回放菜单 / 确认弹窗、
  半按或全按快门 (S1/S2)、USB/HDMI 连接、录像/保存中、写卡中、原厂无线禁止态 (`0x00C346DC(0) != 0`)
  或按键锁定时，均不会误触发，保持原厂安全行为；
- 完全位于 `seg1` 头部安全空洞内，不触碰 `Entry2` / `GVFF` / `seg0` 与 `0x015B5768`，
  与 22 款胶片、0.5 档高光阴影、双优先 AWB、30 秒熄屏待机及 1 秒快启包 100% 正交兼容。
"""

from __future__ import annotations

import struct

import patch_xh1_film_suite as arm


# ---------------------------------------------------------------------------
# X-H1 Ver. 2.15 已实锤反汇编坐标（VA == 文件偏移）
# ---------------------------------------------------------------------------
KEY_AEL = 0x2023

UI_EVENT = 0x01377208          # [+0x0]=32-bit 键/事件码, [+0x8]=16-bit 修饰状态 (0=DOWN, 0x800=UP)
UI_MODE = 0x0137F1FC           # [UI_EVENT + 0x7FF4]: 3=拍摄, 4=回放, 7=无线通信
NEXT_UI_MODE = 0x0137F1FF      # [UI_EVENT + 0x7FF7]: 目标切换主场景
MAIN_STATE = 0x01EAB4E0        # machine 0 状态: 3=拍摄主态, 4=回放主态, 6=无线通信主态
PLAY_FSM_STATE = 0x01EAB54E    # [MAIN_STATE + 0x37 * 2]: machine 0x37 正常回放状态机当前状态 (1=单张看图, 2=缩放/多格看图, 0x21=回放菜单)

STILL_EXECUTE = 0x0137FC59
WRITING_START = 0x0137FC6C
WRITING_STOP = 0x0137FC6D
WRITING_START_ALT = 0x0137FC6F
MOVIE_REC = 0x01380229
MOVIE_SAVE = 0x0138022A
RENDER_SCREEN = 0x0259807C     # u16 渲染画面 ID
DISPLAY_OFF = 0x41AA           # 熄屏待机状态（来自 patch_xh1_standby.py）

# 原厂函数入口
KEY_HELD = 0x00C15888          # key_held(key_code) -> 0/1
WLAN_BLOCKED_CHECK = 0x00C346DC  # wlan_blocked(0) -> 0 表示允许启动无线
KEY_LOCK_CHECK = 0x016CBA68    # key_locked(key_code) -> 0 表示未锁键
WLAN_PREPARE_TONE = 0x01707AC0 # wlan_prepare_tone(9) -> 播放无线启动提示音
SCENE_SWITCH = 0x01701E30      # scene_switch(8) -> 安全切入 UI_MODE=7 无线通信（自动记原场景到 0x01CEC404）

# 3 处精准挂钩点及原厂期望指令字（全部做严格 expected 校验）
SHOOT_AEL_DOWN_VA = 0x01611F0C     # machine 0x46, st=5, ev=0x60 (AE-L DOWN)
SHOOT_AEL_DOWN_ORIG = 0xE92D4800   # push {fp, lr}
SHOOT_AEL_DOWN_RESUME = 0x01611F14 # 原厂 add fp, sp, #4 之后的续接点

SHOOT_AEL_UP_VA = 0x016133C8       # machine 0x46, st=5, ev=0x61 (AE-L UP)
SHOOT_AEL_UP_ORIG = 0xE92D4800     # push {fp, lr}
SHOOT_AEL_UP_RESUME = 0x016133D0   # 原厂 add fp, sp, #4 之后的续接点

PLAY_DISPATCH_EXIT_VA = 0x0158C7BC # machine 0x37 正常回放分发器 0x0158AEF8 出口
PLAY_DISPATCH_EXIT_ORIG = 0xE24B0010  # sub r0, fp, #0x10

EQ, NE, HI, AL = 0, 1, 8, 14


def build_ael_wlan_stubs(
    start: int,
) -> tuple[bytes, list[tuple[int, int, int, str]]]:
    """在 seg1 头部空洞 `start` 处生成实体 AE-L 一键无确认无线通信汇编桩。

    返回 `(blob, patches)`，其中每条 patch 为 `(va, expected_orig_word, new_word, desc)`。
    """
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

    def load_const(reg: int, value: int) -> None:
        emit(arm.enc_movw(reg, value & 0xFFFF))
        if value > 0xFFFF:
            emit(arm.enc_movt(reg, value >> 16))

    def read_u8(reg: int, addr: int) -> None:
        load_const(reg, addr)
        emit(0xE5D00000 | (reg << 16) | (reg << 12))  # ldrb reg, [reg]

    def read_u16(reg: int, addr: int) -> None:
        load_const(reg, addr)
        emit(0xE1D000B0 | (reg << 16) | (reg << 12))  # ldrh reg, [reg]

    def read_u32(reg: int, addr: int) -> None:
        load_const(reg, addr)
        emit(0xE5900000 | (reg << 16) | (reg << 12))  # ldr  reg, [reg]

    def ldrb_off(rt: int, rn: int, off: int) -> None:
        assert 0 <= off <= 0xFFF
        emit(0xE5D00000 | (rn << 16) | (rt << 12) | off)

    def ldrh_off(rt: int, rn: int, off: int) -> None:
        assert 0 <= off <= 0xFF
        emit(0xE1D000B0 | (rn << 16) | (rt << 12) | ((off >> 4) << 8) | (off & 0xF))

    # -----------------------------------------------------------------------
    # 1. 公共核心：安全护栏校验 + 调用原厂一键无确认启动无线通信
    #    返回值：1 = 已触发切换无线；0 = 忙/禁止/熄屏未触发；2 = 原厂按键锁已开启
    # -----------------------------------------------------------------------
    mark("wlan_safe_and_start")
    emit(0xE92D4010)  # push {r4, lr}  (保证 8 字节栈对齐)

    # 1a. 熄屏待机保护（防止 30s/60s 熄屏时在包内误触开启 Wi-Fi）
    read_u16(0, RENDER_SCREEN)
    load_const(1, DISPLAY_OFF)
    emit(0xE1500001)  # cmp r0, r1
    branch("reject_zero", cond=EQ)

    # 1b. 快门 (S1=0x07, S2=0x08) 及 USB (0x0C) / HDMI (0x12) 按住保护（4 键打包循环）
    load_const(4, 0x120C0807)
    mark("key_loop")
    emit(0xE20400FF)  # and  r0, r4, #0xFF
    branch(KEY_HELD, link=True)
    emit(arm.enc_cmp_imm8(0, 0))
    branch("reject_zero", cond=NE)
    emit(0xE1B04424)  # movs r4, r4, lsr #8
    branch("key_loop", cond=NE)

    # 1c/1d. 公共状态基址 r4 = 0x0137FC00（覆盖录像/写卡/连拍全部标志字节）
    cam_base = 0x0137FC00
    load_const(4, cam_base)

    # 1c. 录像及视频落盘保护 (MOVIE_REC | MOVIE_SAVE != 0 -> reject)
    ldrb_off(0, 4, MOVIE_REC - cam_base)
    ldrb_off(1, 4, MOVIE_SAVE - cam_base)
    emit(0xE1900001)  # orrs r0, r0, r1
    branch("reject_zero", cond=NE)

    # 1d. 静态连拍 / 写卡保护（原厂空闲时 WRITING_STOP 保持为 1）
    ldrb_off(0, 4, WRITING_STOP - cam_base)
    emit(arm.enc_cmp_imm8(0, 1))
    branch("check_native_wlan", cond=EQ)
    ldrb_off(0, 4, STILL_EXECUTE - cam_base)
    ldrb_off(1, 4, WRITING_START - cam_base)
    emit(0xE1800001)  # orr  r0, r0, r1
    ldrb_off(1, 4, WRITING_START_ALT - cam_base)
    emit(0xE1900001)  # orrs r0, r0, r1
    branch("reject_zero", cond=NE)

    # 1e. 原厂无线通信准入检查（无卡/特殊模式返回非 0）
    mark("check_native_wlan")
    emit(arm.enc_mov_imm(0, 0))
    branch(WLAN_BLOCKED_CHECK, link=True)
    emit(arm.enc_cmp_imm8(0, 0))
    branch("reject_zero", cond=NE)

    # 1f. 原厂按键锁检查（锁键时返回 2，交回原厂弹“按键已锁定”提示）
    load_const(0, KEY_AEL)
    branch(KEY_LOCK_CHECK, link=True)
    emit(arm.enc_cmp_imm8(0, 0))
    branch("reject_locked", cond=NE)

    # 1g. 一键无确认拉起无线通信（与原厂 0x016D7508 / 0x016308C8 / 0x015CE0A0 完全同源）
    emit(arm.enc_mov_imm(0, 9))
    branch(WLAN_PREPARE_TONE, link=True)
    emit(arm.enc_mov_imm(0, 8))
    branch(SCENE_SWITCH, link=True)
    emit(arm.enc_mov_imm(0, 1))
    emit(0xE8BD8010)  # pop {r4, pc}

    mark("reject_locked")
    emit(arm.enc_mov_imm(0, 2))
    emit(0xE8BD8010)  # pop {r4, pc}

    mark("reject_zero")
    emit(arm.enc_mov_imm(0, 0))
    emit(0xE8BD8010)  # pop {r4, pc}

    # -----------------------------------------------------------------------
    # 2. 拍摄实时取景主态 AE-L DOWN 钩子（挂接于 0x01611F0C）
    #    仅在 machine 0x46, st=5 (纯净拍摄取景) 且 UI_MODE==3, MAIN_STATE==3 时触发
    # -----------------------------------------------------------------------
    mark("ael_shoot_down")
    emit(0xE92D4800)  # push {fp, lr}       ; 与原厂 0x01611F0C 帧一致
    emit(0xE28DB004)  # add  fp, sp, #4     ; 与原厂 0x01611F10 帧一致
    read_u8(0, UI_MODE)
    emit(arm.enc_cmp_imm8(0, 3))
    branch(SHOOT_AEL_DOWN_RESUME, cond=NE)
    read_u16(0, MAIN_STATE)
    emit(arm.enc_cmp_imm8(0, 3))
    branch(SHOOT_AEL_DOWN_RESUME, cond=NE)
    branch("wlan_safe_and_start", link=True)
    emit(arm.enc_cmp_imm8(0, 1))
    branch(SHOOT_AEL_DOWN_RESUME, cond=NE)  # 未触发或已锁键：无缝回退原厂逻辑
    emit(arm.enc_mov_imm(0, 1))             # 返回 1 表示事件已消费
    emit(0xE8BD8800)                        # pop {fp, pc}

    # -----------------------------------------------------------------------
    # 3. 拍摄实时取景主态 AE-L UP 钩子（挂接于 0x016133C8）
    #    若刚通过 AE-L DOWN 发起切往无线 (NEXT_UI_MODE == 7)，干净吞掉随后的 UP
    # -----------------------------------------------------------------------
    mark("ael_shoot_up")
    emit(0xE92D4800)  # push {fp, lr}
    emit(0xE28DB004)  # add  fp, sp, #4
    read_u8(0, NEXT_UI_MODE)
    emit(arm.enc_cmp_imm8(0, 7))
    branch(SHOOT_AEL_UP_RESUME, cond=NE)
    emit(arm.enc_mov_imm(0, 0))
    emit(0xE8BD8800)  # pop {fp, pc}

    # -----------------------------------------------------------------------
    # 4. 回放看图主态 AE-L DOWN 钩子（挂接于 0x0158C7BC, bl 调用）
    #    仅在原厂回放分发未消费该事件 ([fp, #-0x10] == 0)、按键为 AE-L DOWN、
    #    UI_MODE==4、MAIN_STATE==4 且 CUR_STATE[0x37] in (1, 2) (纯净单张/缩放看图) 时触发
    # -----------------------------------------------------------------------
    mark("ael_play_hook")
    emit(0xE92D4010)  # push {r4, lr}  (8 字节对齐)
    load_const(4, UI_EVENT)
    emit(0xE51B0010)  # ldr  r0, [fp, #-0x10]
    emit(0xE5941000)  # ldr  r1, [r4]          ; UI_EVENT key
    load_const(2, KEY_AEL)
    emit(0xE0211002)  # eor  r1, r1, r2        ; 0 iff key == KEY_AEL
    emit(0xE1800001)  # orr  r0, r0, r1
    ldrh_off(1, 4, 8) # ldrh r1, [r4, #8]      ; 0 iff DOWN
    emit(0xE1900001)  # orrs r0, r0, r1        ; 0 iff 未消费 && KEY_AEL && DOWN
    branch("play_ret", cond=NE)
    read_u8(0, UI_MODE)
    emit(arm.enc_cmp_imm8(0, 4))
    branch("play_ret", cond=NE)
    load_const(4, MAIN_STATE)
    ldrh_off(0, 4, 0) # ldrh r0, [r4]          ; MAIN_STATE
    emit(arm.enc_cmp_imm8(0, 4))
    branch("play_ret", cond=NE)
    ldrh_off(0, 4, PLAY_FSM_STATE - MAIN_STATE)
    emit(arm.enc_sub_imm8(0, 0, 1))
    emit(arm.enc_cmp_imm8(0, 1))  # unsigned <= 1 => state in (1, 2)，排除 0x21 菜单及弹窗
    branch("play_ret", cond=HI)
    branch("wlan_safe_and_start", link=True)
    emit(arm.enc_cmp_imm8(0, 1))
    emit(0x050B0010)  # streq r0, [fp, #-0x10] ; 标记事件已消费
    mark("play_ret")
    emit(PLAY_DISPATCH_EXIT_ORIG)  # sub r0, fp, #0x10 ; 执行原厂被替换指令
    emit(0xE8BD8010)               # pop {r4, pc}

    # 回填内部符号分支
    for index, label, cond, link in fixups:
        words[index] = arm.enc_b(start + index * 4, labels[label], link=link, cond=cond)

    blob = struct.pack(f"<{len(words)}I", *words)
    patches = [
        (
            SHOOT_AEL_DOWN_VA,
            SHOOT_AEL_DOWN_ORIG,
            arm.enc_b(SHOOT_AEL_DOWN_VA, labels["ael_shoot_down"], link=False),
            "AE-L shooting DOWN -> one-touch WLAN shortcut",
        ),
        (
            SHOOT_AEL_UP_VA,
            SHOOT_AEL_UP_ORIG,
            arm.enc_b(SHOOT_AEL_UP_VA, labels["ael_shoot_up"], link=False),
            "AE-L shooting UP -> swallow while switching to WLAN",
        ),
        (
            PLAY_DISPATCH_EXIT_VA,
            PLAY_DISPATCH_EXIT_ORIG,
            arm.enc_b(PLAY_DISPATCH_EXIT_VA, labels["ael_play_hook"], link=True),
            "AE-L playback DOWN -> one-touch WLAN shortcut",
        ),
    ]
    return blob, patches
