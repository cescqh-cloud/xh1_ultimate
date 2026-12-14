"""X-H1 Ver. 2.15 组合快捷键一键录像补丁模块（路线 B：基于原生 cmd 0xB5 临时电影模式）。

功能概述：
- 在静态拍照取景主态（如驱动拨盘位于 S 单拍档，machine 0x46, state=5）下，
  **按住机顶副 LCD 背光键（`KEY_CODE_TOP_LCD = 0x003F`）并点按 `AE-L`（`0x2023`）**，
  无需拧动驱动拨盘即可立即切入原厂临时电影模式并自动开始录像；
- 录像期间按快门停止（或录满/卡满自动停止），待录像状态机收尾回到空闲（`0x016A0F50` / `0x016A1044`）后，
  经原厂正统临时电影开关节点自动触发 `0x016C2970` 排队 `cmd 0xB5(0x83)`，原样还原备份的静态拍照参数并回到原拍照取景；
- 同时提供**手动随时退出机制**：处于临时电影待机态（`TEMP_MOVIE_FLAG == 1` 且未在录像/写卡）时，
  再次**按住修饰键 + 点按 `AE-L`**，立即同步发送 `cmd 0xB5(0x83)` 退回原静态拍照（防止异常停录或想手动取消录像时卡在电影态）；
- 录像中途若用户主动拧动物理驱动拨盘，比对 `eDriveDialStatus (0x0137FC91)` 发现变化后立即退让清零，
  完全交还原厂驱动拨盘接管，绝不抢模式；
- 完整安全护栏：仅在 `UI_MODE==3`、`MAIN_STATE==3`、非原生 MOVIE 档 (`EXPOSURE_MODE!=0x2C`)、
  非熄屏待机 (`RENDER_SCREEN!=0x41AA`)、未半按/全按快门 (S1/S2)、未连接 USB/HDMI、
  未录像/保存中、未静态连拍/写卡中、原厂无卡/卡锁校验 (`0x00C346DC(0)==0`) 且未锁键时才触发；
- 与 `--ael-wlan` 链式正交共存：单按 `AE-L` 仍走原厂 `AE-L`（或 `--ael-wlan` 一键无线速传），
  按住修饰键再按 `AE-L` 则由本模块优先拦截，绝不穿透误触无线或 AE 锁定；
- 采用紧凑基址偏移寻址，全部代码仅 ~500 B 位于 `seg1` 头部安全空洞（满载全特性开启仍有充裕余量），
  运行期 3 字节状态槽位于已验证 RW 的 `SEG2_TAIL_CAVE` 尾余区 (`0x030DBB00..0x030DBB03`，
  镜像中全零，0 字节快启体积增量)，0 字节触碰 `seg0`、`Entry2` 或 Flash。
"""

from __future__ import annotations

import struct

import patch_xh1_film_suite as arm


# ---------------------------------------------------------------------------
# 支持的修饰键预设（均经 X-H1 2.15 KEY_HELD 0x00E79014 区间表实证）
# ---------------------------------------------------------------------------
KEY_TOP_LCD = 0x003F       # 机顶副 LCD 背光键（开机链路按键，零 UI 冲突，推荐默认）
KEY_CMDL_PUSH = 0x0023     # 指令拨盘 1 按压（备选）
KEY_CMD2_PUSH = 0x201F     # 指令拨盘 2 按压（备选）
KEY_AEL = 0x2023           # 触发主键：实体 AE-L 键

MOD_KEY_PRESETS: dict[str, int] = {
    "top-lcd": KEY_TOP_LCD,
    "cmd1-push": KEY_CMDL_PUSH,
    "cmd2-push": KEY_CMD2_PUSH,
}
DEFAULT_MOD_KEY = "top-lcd"

# ---------------------------------------------------------------------------
# X-H1 Ver. 2.15 已实锤反汇编坐标（VA == 文件偏移）
# ---------------------------------------------------------------------------
UI_EVENT = 0x01377208
CAM_STATE_BASE = 0x0137FC00     # 公共状态基址（±0xFFF 覆盖全部拍摄/写卡/录像状态字节）
UI_MODE = 0x0137F1FC            # CAM_STATE_BASE - 0xA04: 3=拍摄, 4=回放, 7=无线通信
MAIN_STATE = 0x01EAB4E0         # machine 0 状态: 3=拍摄主态
EXPOSURE_MODE = 0x01300BA8      # 当前拍摄模式结构体首字节: 0x2C = MOVIE
DRIVE_DIAL_STATUS = 0x0137FC91  # CAM_STATE_BASE + 0x091: eDriveDialStatus 物理驱动拨盘状态
TEMP_MOVIE_FLAG = 0x0138022D    # CAM_STATE_BASE + 0x62D: 原厂临时电影模式标志 (0/1)

STILL_EXECUTE = 0x0137FC59      # CAM_STATE_BASE + 0x059
WRITING_START = 0x0137FC6C      # CAM_STATE_BASE + 0x06C
WRITING_STOP = 0x0137FC6D       # CAM_STATE_BASE + 0x06D
WRITING_START_ALT = 0x0137FC6F  # CAM_STATE_BASE + 0x06F
MOVIE_REC = 0x01380229          # CAM_STATE_BASE + 0x629: boMovieRecFlag
MOVIE_SAVE = 0x0138022A         # CAM_STATE_BASE + 0x62A: boMovieSaveFlag
RENDER_SCREEN = 0x0259807C      # u16 渲染画面 ID
DISPLAY_OFF = 0x41AA            # 熄屏待机画面 ID
MODE_MOVIE = 0x2C               # 原厂 MOVIE 拍摄模式值

# 运行期 RW 状态槽：位于 SEG2_TAIL_CAVE (0x030DB280..0x030DBF80) S2 缓冲 [0x030DB300..0x030DBB00) 之后的零区
QM_STATE_VA = 0x030DBB00        # +0 (u8): 0=空闲, 1=切入临时电影中, 2=已触发录像, 3=切回静态拍照中
QM_SAVED_DIAL_VA = 0x030DBB01   # +1 (u8): 启动瞬间记录的 eDriveDialStatus
QM_SWALLOW_UP_VA = 0x030DBB02   # +2 (u8): 1=需要吞掉本次组合键随后的 AE-L UP

QM_IDLE = 0
QM_ENTERING = 1
QM_RECORDING = 2
QM_EXITING = 3

# 原厂函数入口
KEY_HELD = 0x00C15888           # key_held(key_code) -> 0/1
CARD_BLOCKED_CHECK = 0x00C346DC # blocked_check(0) -> 0 表示允许切入/卡可用
KEY_LOCK_CHECK = 0x016CBA68     # key_locked(key_code) -> 0 表示未锁键
SET_EXE_CMD = 0x00C15684        # set_exe_cmd(cmd_id, arg1, arg2, arg3, [sp]=arg4)
DISPATCH_EXE_CMD = 0x0159DA6C   # 触发命令派发（配套 0x00C15684 使用）
B5_UI_REFRESH = 0x016B9D44      # 0xB5 切换完成后的原厂 UI 刷新函数
MOVIE_SHUTTER_PULSE = 0x016C284C  # 原厂合法 S1+S2 快门脉冲（触发开录）
QUEUE_B5_EXIT = 0x016C2970      # 原厂安全排队 cmd 0xB5(0x83) 退回静态拍照
MOVIE_DONE_CLEANUP = 0x0170CF88 # 录像写卡结束回调 (0x801F) 尾部原厂清理函数

# 7 处精准挂钩点及原厂期望指令字（全部位于 seg1，零 seg0 修改）
SHOOT_AEL_DOWN_VA = 0x01611F0C       # machine 0x46, st=5, ev=0x60 (AE-L DOWN)
SHOOT_AEL_DOWN_ORIG = 0xE92D4800     # push {fp, lr}
SHOOT_AEL_DOWN_RESUME = 0x01611F14   # 原厂 add fp, sp, #4 之后的续接点

SHOOT_AEL_UP_VA = 0x016133C8         # machine 0x46, st=5, ev=0x61 (AE-L UP)
SHOOT_AEL_UP_ORIG = 0xE92D4800       # push {fp, lr}
SHOOT_AEL_UP_RESUME = 0x016133D0     # 原厂 add fp, sp, #4 之后的续接点

B5_ENTER_OK_CALL_VA = 0x016C2A74     # 0x016C2A20 (0xB5 0x84 成功回调 0x801F 尾部)
B5_ENTER_OK_CALL_ORIG = 0xEBFFDCB2   # bl #0x016B9D44

B5_ENTER_FAIL_RET_VA = 0x015C3F4C    # 0x015C3F28 (0xB5 0x84 失败回调尾部)
B5_ENTER_FAIL_RET_ORIG = 0xE3A00035  # mov r0, #0x35 (后接 pop {fp, pc})

# 录像状态机收到 0x0F 并将录像子状态设回 1(空闲) 后的原厂正统临时电影开关节点：
# 若返回 1，原厂紧接着在 +0x0C 处执行 bl #0x016C2970 (QUEUE_B5_EXIT) 退回拍照
MOVIE_REC_DONE_FSM1_VA = 0x016A0F50      # 0x016A0F24 内 bl #0x00C33E7C
MOVIE_REC_DONE_FSM1_ORIG = 0xEBD64BC9    # bl #0x00C33E7C
MOVIE_REC_DONE_FSM2_VA = 0x016A1044      # 0x016A1028 内 bl #0x00C33E7C
MOVIE_REC_DONE_FSM2_ORIG = 0xEBD64B8C    # bl #0x00C33E7C

B5_EXIT_OK_CALL_VA = 0x016BA4A8      # 0x016BA3CC (0xB5 0x83 切回拍照完成回调尾部)
B5_EXIT_OK_CALL_ORIG = 0xEBFFFE25    # bl #0x016B9D44

EQ, NE, CS, CC, HI, AL = 0, 1, 2, 3, 8, 14


def decode_branch_target(va: int, word: int) -> int:
    """解码 ARMv7 无条件 B/BL 指令的目标虚拟地址（用于与 --ael-wlan 安全链式挂钩）。"""
    if (word & 0x0E000000) != 0x0A000000:
        raise ValueError(f"地址 {va:#x} 处不是 ARM B/BL 分支指令: {word:#010x}")
    imm24 = word & 0x00FFFFFF
    if imm24 & 0x800000:
        imm24 -= 0x1000000
    return (va + 8 + (imm24 << 2)) & 0xFFFFFFFF


def resolve_mod_key(name_or_code: str | int) -> int:
    """将修饰键名称（top-lcd / cmd1-push / cmd2-push）或整数键码解析为固件键码。"""
    if isinstance(name_or_code, int):
        if name_or_code <= 0 or name_or_code >= 0x6000:
            raise ValueError(f"非法修饰键码: {name_or_code:#x}")
        return name_or_code
    key = name_or_code.strip().lower()
    if key in MOD_KEY_PRESETS:
        return MOD_KEY_PRESETS[key]
    raise ValueError(f"不支持的修饰键预设 {name_or_code!r}，可选: {', '.join(MOD_KEY_PRESETS)}")


def _enc_ldrb_off(rt: int, rn: int, offset: int) -> int:
    assert -0xFFF <= offset <= 0xFFF, f"ldrb 偏移超界: {offset:#x}"
    u = 1 if offset >= 0 else 0
    return 0xE5500000 | (u << 23) | (rn << 16) | (rt << 12) | abs(offset)


def _enc_strb_off(rt: int, rn: int, offset: int) -> int:
    assert -0xFFF <= offset <= 0xFFF, f"strb 偏移超界: {offset:#x}"
    u = 1 if offset >= 0 else 0
    return 0xE5400000 | (u << 23) | (rn << 16) | (rt << 12) | abs(offset)


def build_quick_movie_stubs(
    start: int,
    *,
    mod_key: str | int = DEFAULT_MOD_KEY,
    chained_down_entry: int | None = None,
    chained_down_expected: int | None = None,
    chained_up_entry: int | None = None,
    chained_up_expected: int | None = None,
) -> tuple[bytes, list[tuple[int, int, int, str]], dict[str, int]]:
    """在 seg1 头部空洞 `start` 处生成组合快捷键一键录像汇编桩。

    支持与 `--ael-wlan` 链式共存：
    - 当 `chained_down_entry` 为 `None` 时，未按修饰键直接回退原厂 `SHOOT_AEL_DOWN_RESUME`；
    - 当传入 `ael_wlan` 的 `ael_shoot_down` / `ael_shoot_up` 入口地址及被占位的指令字时，
      未按修饰键会干净恢复帧并直接尾跳 `ael_shoot_down` / `ael_shoot_up`，实现零冲突共存。

    返回 `(blob, patches, labels)`。
    """
    mod_code = resolve_mod_key(mod_key)
    down_expected = SHOOT_AEL_DOWN_ORIG if chained_down_expected is None else chained_down_expected
    up_expected = SHOOT_AEL_UP_ORIG if chained_up_expected is None else chained_up_expected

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

    def cam_ldrb(rt: int, addr: int, base_reg: int = 4) -> None:
        emit(_enc_ldrb_off(rt, base_reg, addr - CAM_STATE_BASE))

    def qm_ldrb(rt: int, offset: int, base_reg: int = 5) -> None:
        emit(_enc_ldrb_off(rt, base_reg, offset))

    def qm_strb(rt: int, offset: int, base_reg: int = 5) -> None:
        emit(_enc_strb_off(rt, base_reg, offset))

    def read_u8_abs(reg: int, addr: int) -> None:
        load_const(reg, addr)
        emit(_enc_ldrb_off(reg, reg, 0))

    def read_u16_abs(reg: int, addr: int) -> None:
        load_const(reg, addr)
        emit(0xE1D000B0 | (reg << 16) | (reg << 12))  # ldrh reg, [reg]

    # -----------------------------------------------------------------------
    # 1. 公共安全护栏 + 双向切换：
    #    - 静态拍照态 (TEMP_MOVIE_FLAG == 0)：通过全量安全护栏后发 cmd 0xB5(0x84) 进入临时电影并开录
    #    - 临时电影待机态 (TEMP_MOVIE_FLAG == 1 && 未录像/写卡)：手动发 cmd 0xB5(0x83) 立即退回静态拍照
    #    r4 = CAM_STATE_BASE (0x0137FC00), r5 = QM_STATE_VA (0x030DBB00), r6 = 临时键码移位寄存器
    #    返回值：1 = 成功发出 cmd 0xB5；0 = 护栏拦截或状态忙
    # -----------------------------------------------------------------------
    mark("qm_safe_and_enter")
    emit(0xE92D4070)  # push {r4, r5, r6, lr}  (16 字节，严格 8 字节栈对齐)
    load_const(4, CAM_STATE_BASE)
    load_const(5, QM_STATE_VA)

    # 1a. 拍摄主场景检查：UI_MODE == 3 且 MAIN_STATE == 3
    cam_ldrb(0, UI_MODE)
    emit(arm.enc_cmp_imm8(0, 3))
    branch("enter_reject", cond=NE)
    read_u16_abs(0, MAIN_STATE)
    emit(arm.enc_cmp_imm8(0, 3))
    branch("enter_reject", cond=NE)

    # 1b. 若已在临时电影态 (TEMP_MOVIE_FLAG == 1)，转入手控退出分支（随时组合键退回拍照）
    cam_ldrb(0, TEMP_MOVIE_FLAG)
    emit(arm.enc_cmp_imm8(0, 1))
    branch("qm_manual_exit", cond=EQ)
    emit(arm.enc_cmp_imm8(0, 0))
    branch("enter_reject", cond=NE)

    # 1c. 静态进入前置：当前不可处于原生 MOVIE 档 (0x2C)，且不可在录像/落盘中
    read_u8_abs(0, EXPOSURE_MODE)
    emit(arm.enc_cmp_imm8(0, MODE_MOVIE))
    branch("enter_reject", cond=EQ)
    for addr in (MOVIE_REC, MOVIE_SAVE):
        cam_ldrb(0, addr)
        emit(arm.enc_cmp_imm8(0, 0))
        branch("enter_reject", cond=NE)

    # 1d. 防重入保护：若正处于 QM_ENTERING(1) 中则拦截；若此前退出回调丢失但已归拍照态则允许自愈
    qm_ldrb(0, 0)
    emit(arm.enc_cmp_imm8(0, QM_ENTERING))
    branch("enter_reject", cond=EQ)

    # 1e. 熄屏待机保护（防止 30s/60s 熄屏时误触）
    read_u16_abs(0, RENDER_SCREEN)
    load_const(1, DISPLAY_OFF)
    emit(0xE1500001)  # cmp r0, r1
    branch("enter_reject", cond=EQ)

    # 1f. 快门 (S1=7, S2=8) 及 USB (0x0C) / HDMI (0x12) 按住保护（4 字节打包移位循环，紧凑省空间）
    load_const(6, 0x120C0807)
    mark("held_loop")
    emit(0xE20600FF)  # and  r0, r6, #0xFF
    branch(KEY_HELD, link=True)
    emit(arm.enc_cmp_imm8(0, 0))
    branch("enter_reject", cond=NE)
    emit(0xE1B06426)  # movs r6, r6, lsr #8
    branch("held_loop", cond=NE)

    # 1g. 静态连拍 / 写卡保护（原厂空闲时 WRITING_STOP == 1）
    cam_ldrb(0, WRITING_STOP)
    emit(arm.enc_cmp_imm8(0, 1))
    branch("check_card_lock", cond=EQ)
    for addr in (STILL_EXECUTE, WRITING_START, WRITING_START_ALT):
        cam_ldrb(0, addr)
        emit(arm.enc_cmp_imm8(0, 0))
        branch("enter_reject", cond=NE)

    # 1h. 原厂卡/功能准入检查 + 按键锁检查
    mark("check_card_lock")
    emit(arm.enc_mov_imm(0, 0))
    branch(CARD_BLOCKED_CHECK, link=True)
    emit(arm.enc_cmp_imm8(0, 0))
    branch("enter_reject", cond=NE)

    load_const(0, KEY_AEL)
    branch(KEY_LOCK_CHECK, link=True)
    emit(arm.enc_cmp_imm8(0, 0))
    branch("enter_reject", cond=NE)

    # 1i. 记录物理驱动拨盘值 (QM_SAVED_DIAL = +1)，置 QM_STATE = QM_ENTERING(1) (+0)，准备 B5(0x84)
    cam_ldrb(0, DRIVE_DIAL_STATUS)
    qm_strb(0, 1)
    emit(arm.enc_mov_imm(0, QM_ENTERING))
    qm_strb(0, 0)
    emit(arm.enc_mov_imm(1, 0x84))
    branch("send_b5_cmd", link=False)

    # 1m. 手动退出临时电影态：仅在未录像/未写卡且未锁键时同步发 cmd 0xB5(0x83) 退回静态拍照
    mark("qm_manual_exit")
    for addr in (MOVIE_REC, MOVIE_SAVE):
        cam_ldrb(0, addr)
        emit(arm.enc_cmp_imm8(0, 0))
        branch("enter_reject", cond=NE)
    load_const(0, KEY_AEL)
    branch(KEY_LOCK_CHECK, link=True)
    emit(arm.enc_cmp_imm8(0, 0))
    branch("enter_reject", cond=NE)
    emit(arm.enc_mov_imm(0, QM_EXITING))
    qm_strb(0, 0)
    emit(arm.enc_mov_imm(1, 0x83))

    # 1j. 共用 cmd 0xB5(r1 = 0x84 进入 / 0x83 退出) 发送尾段（严格 8 字节栈对齐）
    mark("send_b5_cmd")
    emit(0xE24DD008)  # sub  sp, sp, #8  ([sp] 传第 5 参数 0)
    emit(arm.enc_mov_imm(3, 0))
    emit(0xE58D3000)  # str  r3, [sp]
    emit(arm.enc_mov_imm(0, 0xB5))
    emit(arm.enc_mov_imm(2, 0))
    branch(SET_EXE_CMD, link=True)
    branch(DISPATCH_EXE_CMD, link=True)
    emit(0xE28DD008)  # add  sp, sp, #8

    emit(arm.enc_mov_imm(0, 1))
    emit(0xE8BD8070)  # pop {r4, r5, r6, pc}

    mark("enter_reject")
    emit(arm.enc_mov_imm(0, 0))
    emit(0xE8BD8070)  # pop {r4, r5, r6, pc}

    # -----------------------------------------------------------------------
    # 2. 拍摄主态 AE-L DOWN 钩子（挂接于 0x01611F0C）
    #    仅当按住修饰键 (KEY_HELD(mod_code) == 1) 时介入，否则清零吞 UP 标记并无损透传
    # -----------------------------------------------------------------------
    mark("qm_shoot_down")
    emit(0xE92D4800)  # push {fp, lr}
    emit(0xE28DB004)  # add  fp, sp, #4
    load_const(0, mod_code)
    branch(KEY_HELD, link=True)
    load_const(1, QM_STATE_VA)
    emit(arm.enc_cmp_imm8(0, 0))
    branch("down_passthrough", cond=EQ)

    # 已按住修饰键：置 QM_SWALLOW_UP = 1 (+2)，尝试一键录像并吞掉事件（绝不穿透触发 AE-L/无线）
    emit(arm.enc_mov_imm(0, 1))
    qm_strb(0, 2, base_reg=1)
    branch("qm_safe_and_enter", link=True)
    emit(arm.enc_mov_imm(0, 1))
    emit(0xE8BD8800)  # pop {fp, pc}

    mark("down_passthrough")
    # r0 已为 0, r1 = QM_STATE_VA：顺手清零残留的 QM_SWALLOW_UP (+2)
    qm_strb(0, 2, base_reg=1)
    if chained_down_entry is not None:
        emit(0xE8BD4800)  # pop {fp, lr}
        branch(chained_down_entry, link=False)
    else:
        branch(SHOOT_AEL_DOWN_RESUME, link=False)

    # -----------------------------------------------------------------------
    # 3. 拍摄主态 AE-L UP 钩子（挂接于 0x016133C8）
    #    若 QM_SWALLOW_UP (+2) == 1，清零并干净吞掉 UP；否则透传给原厂或 ael_wlan
    # -----------------------------------------------------------------------
    mark("qm_shoot_up")
    emit(0xE92D4800)  # push {fp, lr}
    emit(0xE28DB004)  # add  fp, sp, #4
    load_const(1, QM_STATE_VA)
    qm_ldrb(0, 2, base_reg=1)
    emit(arm.enc_cmp_imm8(0, 0))
    branch("up_passthrough", cond=EQ)
    emit(arm.enc_mov_imm(0, 0))
    qm_strb(0, 2, base_reg=1)
    emit(0xE8BD8800)  # pop {fp, pc}

    mark("up_passthrough")
    if chained_up_entry is not None:
        emit(0xE8BD4800)  # pop {fp, lr}
        branch(chained_up_entry, link=False)
    else:
        branch(SHOOT_AEL_UP_RESUME, link=False)

    # -----------------------------------------------------------------------
    # 4. cmd 0xB5(0x84) 切入临时电影成功回调钩子（挂接于 0x016C2A74, bl 替换）
    #    先完成原厂 0x016B9D44 UI 刷新；若 QM_STATE == 1 且 TEMP_MOVIE_FLAG == 1，
    #    转入 QM_RECORDING(2) 并自动注入原厂 S1+S2 脉冲开录
    # -----------------------------------------------------------------------
    mark("qm_b5_enter_ok")
    emit(0xE92D4010)  # push {r4, lr}
    branch(B5_UI_REFRESH, link=True)
    load_const(4, QM_STATE_VA)
    qm_ldrb(0, 0, base_reg=4)
    emit(arm.enc_cmp_imm8(0, QM_ENTERING))
    branch("b5_enter_ok_done", cond=NE)
    read_u8_abs(0, TEMP_MOVIE_FLAG)
    emit(arm.enc_cmp_imm8(0, 1))
    branch("b5_enter_ok_abort", cond=NE)
    emit(arm.enc_mov_imm(0, QM_RECORDING))
    qm_strb(0, 0, base_reg=4)
    branch(MOVIE_SHUTTER_PULSE, link=True)
    emit(0xE8BD8010)  # pop {r4, pc}

    mark("b5_enter_ok_abort")
    emit(arm.enc_mov_imm(0, QM_IDLE))
    qm_strb(0, 0, base_reg=4)

    mark("b5_enter_ok_done")
    emit(0xE8BD8010)  # pop {r4, pc}

    # -----------------------------------------------------------------------
    # 5. cmd 0xB5(0x84) 切入临时电影失败回调钩子（挂接于 0x015C3F4C, b 替换）
    #    若 QM_STATE == 1 则归零，恢复原厂返回 0x35 并 pop {fp, pc}
    # -----------------------------------------------------------------------
    mark("qm_b5_enter_fail")
    load_const(1, QM_STATE_VA)
    qm_ldrb(0, 0, base_reg=1)
    emit(arm.enc_cmp_imm8(0, QM_ENTERING))
    emit(0x03A00000)  # moveq r0, #0
    emit(0x05C10000)  # strbeq r0, [r1]
    emit(B5_ENTER_FAIL_RET_ORIG)  # mov r0, #0x35
    emit(0xE8BD8800)              # pop {fp, pc}

    # -----------------------------------------------------------------------
    # 6. 录像状态机空闲收尾钩子（挂接于原厂 0x016A0F50 & 0x016A1044，替换 bl #0x00C33E7C）
    #    纯叶函数（零栈消耗，仅用 r0..r3）：
    #    - 若 QM_STATE == 2 且 TEMP_MOVIE_FLAG == 1 且物理驱动拨盘未变：
    #      置 QM_EXITING(3) 并返回 1，让原厂紧接着在 0x016A0F5C / 0x016A1050 执行 bl QUEUE_B5_EXIT；
    #    - 若中途拨盘变化或已非临时电影态：归零 QM_STATE 退让，返回 0 交还原厂。
    # -----------------------------------------------------------------------
    mark("qm_movie_rec_done")
    load_const(3, QM_STATE_VA)
    qm_ldrb(0, 0, base_reg=3)
    emit(arm.enc_cmp_imm8(0, QM_RECORDING))
    branch("rec_done_ret0", cond=NE)

    load_const(2, CAM_STATE_BASE)
    cam_ldrb(0, TEMP_MOVIE_FLAG, base_reg=2)
    emit(arm.enc_cmp_imm8(0, 1))
    branch("rec_done_yield", cond=NE)

    cam_ldrb(0, DRIVE_DIAL_STATUS, base_reg=2)
    qm_ldrb(1, 1, base_reg=3)
    emit(0xE1500001)  # cmp r0, r1
    branch("rec_done_yield", cond=NE)

    emit(arm.enc_mov_imm(0, QM_EXITING))
    qm_strb(0, 0, base_reg=3)
    emit(arm.enc_mov_imm(0, 1))
    emit(0xE12FFF1E)  # bx lr

    mark("rec_done_yield")
    emit(arm.enc_mov_imm(0, QM_IDLE))
    qm_strb(0, 0, base_reg=3)

    mark("rec_done_ret0")
    emit(arm.enc_mov_imm(0, 0))
    emit(0xE12FFF1E)  # bx lr

    # -----------------------------------------------------------------------
    # 7. cmd 0xB5(0x83) 切回静态拍照完成钩子（挂接于 0x016BA4A8, bl 替换）
    #    先完成原厂 0x016B9D44 刷新；若 QM_STATE == 3 则归零状态与吞 UP 标记。
    # -----------------------------------------------------------------------
    mark("qm_b5_exit_ok")
    emit(0xE92D4010)  # push {r4, lr}
    branch(B5_UI_REFRESH, link=True)
    load_const(1, QM_STATE_VA)
    qm_ldrb(0, 0, base_reg=1)
    emit(arm.enc_cmp_imm8(0, QM_EXITING))
    emit(0x03A00000)  # moveq r0, #0
    emit(0x05C10000)  # strbeq r0, [r1]
    emit(0x05C10002)  # strbeq r0, [r1, #2]
    emit(0xE8BD8010)  # pop {r4, pc}

    # 回填内部符号分支
    for index, label, cond, link in fixups:
        words[index] = arm.enc_b(start + index * 4, labels[label], link=link, cond=cond)

    blob = struct.pack(f"<{len(words)}I", *words)
    patches = [
        (
            SHOOT_AEL_DOWN_VA,
            down_expected,
            arm.enc_b(SHOOT_AEL_DOWN_VA, labels["qm_shoot_down"], link=False),
            f"AE-L shooting DOWN -> quick-movie combo (mod={mod_code:#x})",
        ),
        (
            SHOOT_AEL_UP_VA,
            up_expected,
            arm.enc_b(SHOOT_AEL_UP_VA, labels["qm_shoot_up"], link=False),
            "AE-L shooting UP -> swallow after quick-movie combo",
        ),
        (
            B5_ENTER_OK_CALL_VA,
            B5_ENTER_OK_CALL_ORIG,
            arm.enc_b(B5_ENTER_OK_CALL_VA, labels["qm_b5_enter_ok"], link=True),
            "cmd 0xB5(0x84) complete -> auto trigger movie shutter pulse",
        ),
        (
            B5_ENTER_FAIL_RET_VA,
            B5_ENTER_FAIL_RET_ORIG,
            arm.enc_b(B5_ENTER_FAIL_RET_VA, labels["qm_b5_enter_fail"], link=False),
            "cmd 0xB5(0x84) failed -> reset quick-movie state",
        ),
        (
            MOVIE_REC_DONE_FSM1_VA,
            MOVIE_REC_DONE_FSM1_ORIG,
            arm.enc_b(MOVIE_REC_DONE_FSM1_VA, labels["qm_movie_rec_done"], link=True),
            "movie FSM1 (0x016A0F50) 0x0F idle -> enable stock QUEUE_B5_EXIT return to still",
        ),
        (
            MOVIE_REC_DONE_FSM2_VA,
            MOVIE_REC_DONE_FSM2_ORIG,
            arm.enc_b(MOVIE_REC_DONE_FSM2_VA, labels["qm_movie_rec_done"], link=True),
            "movie FSM2 (0x016A1044) 0x0F idle -> enable stock QUEUE_B5_EXIT return to still",
        ),
        (
            B5_EXIT_OK_CALL_VA,
            B5_EXIT_OK_CALL_ORIG,
            arm.enc_b(B5_EXIT_OK_CALL_VA, labels["qm_b5_exit_ok"], link=True),
            "cmd 0xB5(0x83) complete -> reset quick-movie state to idle",
        ),
    ]
    return blob, patches, labels
