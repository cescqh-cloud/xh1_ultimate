"""Fujifilm X-H1 (Ver. 2.15) XPan 65:24 宽画幅双模式扩展补丁。

核心特性（纯内存零刷机、0 新 GVFF 图标、原生菜单 3 档开关、视频模式严格隔离）：
  1. 在「设置 → 屏幕设置」注入原生 3 档开关「65:24 宽幅 (XPan)」：
     - 0 = 关（ROM 复位默认）：100% 原厂路径，3:2 / 16:9 / 1:1 及 DCI 4K 17:9 零变动；
     - 1 = 仅遮幅（保 3:2）：静态拍照 P/S/A/M 下于 EVF/LCD 实时叠加精确 65:24 上下纯黑遮幅 + 1px 半透细白框线，
       拍照文件完整保留全画幅 3:2（6000×4000 JPEG/RAF）；
     - 2 = 65:24 直出：静态拍照 P/S/A/M 下选择 16:9 (aspect=2) 时，运行时将 16:9 动态重定向为
       65:24（L: 6000×2208 / M: 4240×1568 / S: 3008×1104，严格 16px JPEG MCU 对齐）：
       * Liveview 引擎 (0x00D52CD0 -> 0x026867D8) 自动输出原生 65:24 黑边取景与限域 AF 框；
       * JPEG 编码器 (0x00D504D8 / 0x00D50890 / 0x00D4F3F8) 直出真 65:24 宽画幅成片；
       * RAF 编码器 (0x018B70F4 / 0x018B7144 -> 0x00D504D8) 保留完整 24MP 原始数据并自动写入 65:24 Crop 元数据；
       * 选择 3:2 / 1:1 拍照或切入录像模式 (0x2C) 时 100% 透传原厂，绝不破坏 16:9 / DCI 4K 17:9 录像。

架构与安全红线：
  - item_id = 0x04B（全固件四重零占用审计通过）、Main NVRAM +0x0F23 (0x012F3F73, ROM 默认 0=关)；
  - X-H1 2.15 开机 MMU 权限（0x00D4101C / 0x0157A020）将 seg0.data (0x010C8000..0x010ED000) 设为 XN=1（不可执行），
    因此 seg0 全部 4 个钩子必须放于纯可执行 SEG0_CODE_CAVE (0x00E78940..0x00E78EC0, flags=R|X，严守快启 Stage-B 空洞 0x00E78EC0)，
    seg2 遮幅绘制代码放于纯可执行 SEG1_TEXT_TAIL (0x01B21BA0..0x01B22000, flags=R|X，距 0x02792070 仅 -12.4 MB，单条 BL 直达)；
  - 关闭 --experimental-xpan 时与 v1.1.6 基线逐字节一致。
"""
from __future__ import annotations

import struct

import patch_xh1_film_suite as arm

# ---------------------------------------------------------------------------
# 1. X-H1 2.15 实锤锚点与原生开关配置
# ---------------------------------------------------------------------------
XPAN_ITEM_ID = 0x04B
XPAN_MAIN_OFF = 0x0F23
XPAN_NVRAM_VA = 0x012F3050 + XPAN_MAIN_OFF  # 0x012F3F73 (0=关, 1=仅遮幅, 2=65:24真直出)
XPAN_NODE_ID = 0x00000389
# 注意：原厂 0x01641E24 / 0x016469C0 对 item=8, key=0x115 硬编码劫持为 state=0x5C 横排确认弹窗；
# 0x141 经全固件审计在菜单树、0x0162..0x0166 状态机及 3 张大跳表均为 0 占用，完整走通用子菜单路径
SCREEN_SETUP_XPAN_KEY = 0x00000141

# 全局拍摄上下文与 UI 状态地址
PHOTO_CTX_STATIC_VA = 0x01300BA8   # seg0/seg1 常驻拍摄上下文（+0x00: 0x21..0x24 = P/S/A/M, 0x2C = 录像）
PHOTO_CTX_PTR_VA = 0x012F170C      # seg2 拍摄上下文指针
UI_STATE_BASE_VA = 0x02598054      # +0x62 == 0 表示纯实时取景（非菜单/非回放）

# seg0 4 处精确 1-word 挂钩点与原厂基线指令
HOOK_CROP_169_VA = 0x00D50518      # 0x00D504D8 动态裁剪引擎 aspect==2 分支首条指令
HOOK_CROP_169_ORIG = 0xE3A02009    # mov r2, #9
CROP_COMMON_VA = 0x00D50538        # 0x00D504D8 公共裁剪计算入口

HOOK_ASPECT_169_VA = 0x00D52D20    # 0x00D52CD0 纵横比表 aspect==2 分支首条指令
HOOK_ASPECT_169_ORIG = 0xE3A03009  # mov r3, #9
ASPECT_DONE_VA = 0x00D52D54        # 0x00D52CD0 统一返回尾

HOOK_HEIGHT_TBL_VA = 0x00D508DC    # 0x00D50890 静态高度表读取指令
HOOK_HEIGHT_TBL_ORIG = 0xE7930100  # ldr r0, [r3, r0, lsl #2]
HEIGHT_RET_VA = 0x00D508E0         # 0x00D50890 返回尾

HOOK_RES_TBL_H_VA = 0x00D4F44C     # 0x00D4F3F8 51项分辨率表写输出高度指令
HOOK_RES_TBL_H_ORIG = 0xE1C430B4   # strh r3, [r4, #4]
RES_TBL_RET_VA = 0x00D4F450        # 0x00D4F3F8 下一条指令 b #0xd4f4c0

# seg2 实时遮幅绘制挂钩点（0x02791F24 尾部，所有静态 Liveview 布局每帧必经）
HOOK_OVERLAY_BL_VA = 0x02792070    # bl #0x0265affc
HOOK_OVERLAY_BL_ORIG = 0xEBFB23E1  # bl #0x0265affc
NATIVE_ENQUEUE_VA = 0x0265AFFC     # 原厂 OSD 图元入队函数
NATIVE_MEMCPY_VA = 0x00D3B3CC      # 原厂 memcpy
NATIVE_RECT_TPL_VA = 0x02B21B14    # 原厂构图线实心矩形模板 (0x54 B, type=0x07)
NATIVE_LV_X0_VA = 0x02698330       # 获取 Liveview 区域 X0(5)
NATIVE_LV_Y0_VA = 0x026983A4       # 获取 Liveview 区域 Y0(5)
NATIVE_LV_W_VA = 0x026984A0        # 获取 Liveview 区域 W(5)
NATIVE_LV_H_VA = 0x02698534        # 获取 Liveview 区域 H(5)

# 65:24 宽幅静态 16px MCU 对齐分辨率（与 16:9 三档 L/M/S 一一对应）
XPAN_STILL_SIZES = (
    # (宽度, 原厂 16:9 高度, XPan 65:24 16px 对齐高度)
    (6000, 3376, 2208),
    (4240, 2384, 1568),
    (3008, 1688, 1104),
)


def _enc_load_u32(emit, reg: int, val: int) -> None:
    emit(arm.enc_movw(reg, val & 0xFFFF))
    if val > 0xFFFF:
        emit(arm.enc_movt(reg, val >> 16))


def _enc_udiv(rd: int, rn: int, rm: int, cond: int = 0xE) -> int:
    """ARMv7-A/R UDIV Rd, Rn, Rm（与原厂 0x00D50550 udiv ip, r0, ip 一致）。"""
    return (cond << 28) | 0x0730F010 | (rd << 16) | (rm << 8) | rn


def _enc_mul(rd: int, rm: int, rs: int, cond: int = 0xE) -> int:
    return (cond << 28) | 0x00000090 | (rd << 16) | (rs << 8) | rm


def _enc_cmp_reg(rn: int, rm: int, cond: int = 0xE) -> int:
    return (cond << 28) | 0x01500000 | (rn << 16) | rm


def _enc_ldr_pc_rel(rd: int, pc_va: int, target_va: int, cond: int = 0xE) -> int:
    """编码 LDR Rd, [pc, #±imm12]（目标 4 字节对齐）。"""
    diff = target_va - (pc_va + 8)
    assert -4095 <= diff <= 4095, f"PC 相对加载超距: {pc_va:#x} -> {target_va:#x}"
    u_bit = 1 if diff >= 0 else 0
    return (cond << 28) | 0x051F0000 | (u_bit << 23) | (rd << 12) | abs(diff)


def build_seg0_xpan_stubs(
    stub_va: int,
    *,
    nvram_va: int = XPAN_NVRAM_VA,
) -> tuple[bytes, list[tuple[int, int, int, str]], dict[str, int]]:
    """构建 XPan 真直出模式所需的 4 个 seg0 汇编桩及 4 处单指令补丁（紧凑布局 356 B，适配 SEG0_CODE_CAVE）。

    所有桩均严格遵循：
    - 仅当 NVRAM[nvram_va] == 2（真直出）且 PHOTO_CTX[0] 位于 0x21..0x24（P/S/A/M 静态拍照）时生效；
    - 严格排除录像 (0x2C)、回放、菜单及关闭/仅遮幅模式；
    - 零栈消耗，叶函数以空闲调用者保存寄存器临时托管 lr（r4/r2/r1），不破坏任何被调用者保存寄存器。
    """
    words: list[int] = []
    labels: dict[str, int] = {}
    fixups: list[tuple[int, str | int, int, bool]] = []
    lit_fixups: list[tuple[int, int, str]] = []
    emit = words.append

    def mark(name: str) -> None:
        labels[name] = stub_va + len(words) * 4

    def branch(target: str | int, cond: int = 14, *, link: bool = False) -> None:
        fixups.append((len(words), target, cond, link))
        emit(0)

    def ldr_lit(rd: int, lit_name: str) -> None:
        lit_fixups.append((len(words), rd, lit_name))
        emit(0)

    # -----------------------------------------------------------------------
    # 共享检测子程序 check_xpan_true：仅修改 ip 与 NZCV，返回 Z=1 (EQ) 表示命中 XPan 真直出
    # -----------------------------------------------------------------------
    mark("check_xpan_true")
    ldr_lit(12, "lit_nvram")                                 # ldr  ip, =XPAN_NVRAM_VA
    emit(0xE5DCC000)                                         # ldrb ip, [ip]
    emit(arm.enc_cmp_imm8(12, 2))                            # cmp  ip, #2
    emit(0x112FFF1E)                                         # bxne lr  (返回 Z=0 -> NE)
    ldr_lit(12, "lit_ctx")                                   # ldr  ip, =PHOTO_CTX_STATIC_VA
    emit(0xE5DCC000)                                         # ldrb ip, [ip]
    emit(arm.enc_sub_imm8(12, 12, 0x21))                     # sub  ip, ip, #0x21
    emit(arm.enc_cmp_imm8(12, 3))                            # cmp  ip, #3 (若 >3 则 Z=0/NE; 若 <=3 则 LS)
    emit(0x93B0C000)                                         # movlss ip, #0 (仅 LS 时置 ip=0 且 Z=1/EQ!)
    emit(0xE12FFF1E)                                         # bx   lr

    # -----------------------------------------------------------------------
    # 桩 1：0x00D504D8 动态裁剪引擎 aspect==2 分支（入口 r0=src_w, r1=src_h, r3=out_rect; r2/r4/ip 自由）
    # -----------------------------------------------------------------------
    mark("crop_169")
    emit(0xE1A0400E)                                         # mov  r4, lr (r4 已由 0x00D504D8 push {r4, fp} 保存)
    branch("check_xpan_true", link=True)                     # bl   check_xpan_true
    emit(0xE1A0E004)                                         # mov  lr, r4
    branch("crop_orig", cond=1)                              # bne  crop_orig
    # 命中 XPan 真直出：检查是否横向裁剪 (src_h * 65 > src_w * 24)
    emit(arm.enc_mov_imm(2, 24))
    emit(arm.enc_mov_imm(12, 65))
    emit(_enc_mul(4, 1, 12))                                 # r4 = src_h * 65
    emit(0xE0644290)                                         # mls  r4, r0, r2, r4  (r4 = src_h*65 - src_w*24)
    emit(arm.enc_cmp_imm8(4, 0))
    branch(CROP_COMMON_VA, cond=13)                          # ble  原厂通用分支（极窄输入防御）
    # 正常 3:2 静态或 Liveview 裁成 65:24：
    # out_w = src_w；out_h = (src_w * 24) / 65
    # 若 src_w >= 2000（静态大图 / RAF / JPEG）按最近 16px MCU 对齐（6000->2208, 4240->1568, 3008->1104）；
    # 否则（Liveview 预览流）按原厂 4px 对齐（bic #3）。
    emit(0xE5830000)                                         # str  r0, [r3, #0]  ; out_w = src_w
    emit(_enc_mul(2, 0, 2))                                  # r2 = src_w * 24
    emit(_enc_udiv(12, 2, 12))                               # ip = (src_w * 24) / 65
    emit(0xE3500E7D)                                         # cmp  r0, #2000 (0x7D << 4 = 0x7D0)
    emit(0x228CC008)                                         # addcs ip, ip, #8   (>=2000: 最近 16px 舍入)
    emit(0x23CCC00F)                                         # biccs ip, ip, #15
    emit(0x33CCC003)                                         # biclo ip, ip, #3   (<2000:  4px 对齐)
    emit(0xE583C004)                                         # str  ip, [r3, #4]  ; out_h
    emit(0xE06C1001)                                         # rsb  r1, ip, r1    ; diff = src_h - out_h
    emit(0xE1A040A1)                                         # lsr  r4, r1, #1    ; top = diff >> 1
    emit(0xE5834008)                                         # str  r4, [r3, #8]  ; top
    emit(0xE0641001)                                         # rsb  r1, r4, r1    ; bottom = diff - top
    emit(0xE583100C)                                         # str  r1, [r3, #12] ; bottom
    emit(arm.enc_mov_imm(2, 0))
    emit(0xE5832010)                                         # str  r2, [r3, #16] ; left = 0
    emit(0xE5832014)                                         # str  r2, [r3, #20] ; right = 0
    branch(0x00D505DC)                                       # b    原厂统一返回尾 (sub sp, fp, #4; pop {r4, fp}; bx lr)

    mark("crop_orig")
    emit(HOOK_CROP_169_ORIG)                                 # mov  r2, #9
    branch(HOOK_CROP_169_VA + 4)                             # b    0x00D5051C (mov ip, #16; b 0x00D50538)

    # -----------------------------------------------------------------------
    # 桩 2：0x00D52CD0 纵横比表 aspect==2 分支（r0=out_u16_pair, r2/r3/ip 自由）
    # -----------------------------------------------------------------------
    mark("aspect_169")
    emit(0xE1A0200E)                                         # mov  r2, lr (r2 为空闲调用者保存寄存器)
    branch("check_xpan_true", link=True)                     # bl   check_xpan_true
    emit(0xE1A0E002)                                         # mov  lr, r2
    branch("aspect_orig", cond=1)                            # bne  aspect_orig
    emit(arm.enc_mov_imm(3, 24))
    emit(0xE1C030B0)                                         # strh r3, [r0, #0]
    emit(arm.enc_mov_imm(3, 65))
    emit(0xE1C030B2)                                         # strh r3, [r0, #2]
    branch(ASPECT_DONE_VA)

    mark("aspect_orig")
    emit(HOOK_ASPECT_169_ORIG)                               # mov  r3, #9
    branch(HOOK_ASPECT_169_VA + 4)                           # b    0x00D52D24 (strh r3,[r0]; mov r3,#16; ...)

    # -----------------------------------------------------------------------
    # 桩 3：0x00D50890 静态高度表读取（入口 r0=size*5+r2, r2=aspect, r3=0x010AF60C；r1/ip 空闲）
    # -----------------------------------------------------------------------
    mark("height_tbl")
    emit(HOOK_HEIGHT_TBL_ORIG)                               # ldr  r0, [r3, r0, lsl #2]  (原厂高度)
    emit(arm.enc_cmp_imm8(2, 2))                             # 仅拦截 aspect == 2 (16:9)
    branch(HEIGHT_RET_VA, cond=1)                            # bne  orig_ret
    emit(0xE1A0100E)                                         # mov  r1, lr (0x00D508CC 之后 r1 空闲)
    branch("check_xpan_true", link=True)                     # bl   check_xpan_true
    emit(0xE1A0E001)                                         # mov  lr, r1
    branch(HEIGHT_RET_VA, cond=1)                            # bne  orig_ret
    # 精确值无分支替换：3376->2208, 2384->1568, 1688->1104（三组输出值互不碰撞）
    for _w, h_169, h_xpan in XPAN_STILL_SIZES:
        emit(arm.enc_movw(12, h_169))
        emit(_enc_cmp_reg(0, 12))
        emit(arm.enc_movw(0, h_xpan, cond=0))                # movweq r0, #h_xpan
    branch(HEIGHT_RET_VA)

    # -----------------------------------------------------------------------
    # 桩 4：0x00D4F3F8 51项分辨率查表输出高度（入口 r2=W, r3=H, r4=out_struct；lr 已入栈保存）
    # -----------------------------------------------------------------------
    mark("res_tbl_h")
    branch("check_xpan_true", link=True)                     # bl   check_xpan_true
    branch("res_tbl_store", cond=1)                          # bne  res_tbl_store
    for w_val, h_169, h_xpan in XPAN_STILL_SIZES:
        emit(arm.enc_movw(12, w_val))
        emit(_enc_cmp_reg(2, 12))
        emit(arm.enc_movw(12, h_169, cond=0))                # movweq ip, #h_169
        emit(_enc_cmp_reg(3, 12, cond=0))                    # cmpeq  r3, ip
        emit(arm.enc_movw(3, h_xpan, cond=0))                # movweq r3, #h_xpan
    mark("res_tbl_store")
    emit(HOOK_RES_TBL_H_ORIG)                                # strh r3, [r4, #4]
    branch(RES_TBL_RET_VA)

    # 常量池（紧邻末尾，位于 check_xpan_true 的 ±4KB PC 相对加载范围内）
    mark("lit_nvram")
    emit(nvram_va)
    mark("lit_ctx")
    emit(PHOTO_CTX_STATIC_VA)

    for idx, target, cond, link in fixups:
        dst = labels[target] if isinstance(target, str) else target
        words[idx] = arm.enc_b(stub_va + idx * 4, dst, cond=cond, link=link)
    for idx, rd, lit_name in lit_fixups:
        words[idx] = _enc_ldr_pc_rel(rd, stub_va + idx * 4, labels[lit_name])

    patches = [
        (HOOK_CROP_169_VA, HOOK_CROP_169_ORIG,
         arm.enc_b(HOOK_CROP_169_VA, labels["crop_169"]),
         "XPan seg0 dynamic crop engine aspect=2 -> 65:24 hook"),
        (HOOK_ASPECT_169_VA, HOOK_ASPECT_169_ORIG,
         arm.enc_b(HOOK_ASPECT_169_VA, labels["aspect_169"]),
         "XPan seg0 aspect ratio table aspect=2 -> 65:24 hook"),
        (HOOK_HEIGHT_TBL_VA, HOOK_HEIGHT_TBL_ORIG,
         arm.enc_b(HOOK_HEIGHT_TBL_VA, labels["height_tbl"]),
         "XPan seg0 static height table 16:9 -> 65:24 hook"),
        (HOOK_RES_TBL_H_VA, HOOK_RES_TBL_H_ORIG,
         arm.enc_b(HOOK_RES_TBL_H_VA, labels["res_tbl_h"]),
         "XPan seg0 51-entry resolution table H 16:9 -> 65:24 hook"),
    ]
    entry_map = {
        "crop_169": labels["crop_169"],
        "aspect_169": labels["aspect_169"],
        "height_tbl": labels["height_tbl"],
        "res_tbl_h": labels["res_tbl_h"],
    }
    return struct.pack(f"<{len(words)}I", *words), patches, entry_map


def build_seg2_xpan_overlay_stub(
    stub_va: int,
    *,
    nvram_va: int = XPAN_NVRAM_VA,
) -> tuple[bytes, list[tuple[int, int, int, str]]]:
    """构建 XPan「仅遮幅 (NVRAM==1)」实时 EVF/LCD 65:24 纯黑遮幅 + 1px 细白框线汇编桩。

    挂钩于 0x02791F24 尾部 0x02792070 (bl 0x0265AFFC)：
    - 始终先调用原厂 0x0265AFFC(r0)，保证原厂 OSD 100% 不受影响；
    - 仅当 NVRAM == 1 且 ui_state == 0 且静态拍照 P/S/A/M (0x21..0x24) 时，
      动态查询当前 Liveview 显示矩形 (X0, Y0, W, H)，计算精确 65:24 上下黑边高度 bar_h，
      在栈上拷贝 84 B 实心矩形模板 0x02B21B14（零污染原厂全局模板），
      入队上下两条纯黑遮幅 (0xFF000000) 及上下两条 1px 半透细白构图线 (0xC0FFFFFF)。
    - 调用处寄存器约定：0x02791F24 中 r6=base_x, r5=base_y，本桩完整保存恢复 r4..r10, lr。
    """
    words: list[int] = []
    labels: dict[str, int] = {}
    fixups: list[tuple[int, str | int, int, bool]] = []
    emit = words.append

    def mark(name: str) -> None:
        labels[name] = stub_va + len(words) * 4

    def branch(target: str | int, cond: int = 14, *, link: bool = False) -> None:
        fixups.append((len(words), target, cond, link))
        emit(0)

    mark("entry")
    # 保存 r4..r10, lr (8 个寄存器 = 32 B，保持 8 B 栈对齐)
    # 注意此时 r5=base_y, r6=base_x（来自 0x02791F24），先完整执行原厂 0x0265AFFC(r0)
    emit(0xE92D47F0)                                         # push {r4, r5, r6, r7, r8, r9, r10, lr}
    branch(NATIVE_ENQUEUE_VA, link=True)                     # bl   0x0265AFFC(r0)

    # 守卫 1：NVRAM[XPAN_NVRAM_VA] == 1（仅遮幅模式；0=关, 2=真直出由原生 Liveview 自动裁黑边）
    _enc_load_u32(emit, 3, nvram_va)
    emit(0xE5D33000)                                         # ldrb r3, [r3]
    emit(arm.enc_cmp_imm8(3, 1))
    branch("done", cond=1)                                   # bne  done

    # 守卫 2：ui_state == 0（纯实时取景，菜单/回放不画黑边）
    _enc_load_u32(emit, 3, UI_STATE_BASE_VA)
    emit(0xE5D33062)                                         # ldrb r3, [r3, #0x62]
    emit(arm.enc_cmp_imm8(3, 0))
    branch("done", cond=1)                                   # bne  done

    # 守卫 3：PHOTO_CTX 非空且为静态拍照 P/S/A/M (0x21..0x24)
    _enc_load_u32(emit, 3, PHOTO_CTX_PTR_VA)
    emit(0xE5933000)                                         # ldr  r3, [r3]
    emit(arm.enc_cmp_imm8(3, 0))
    branch("done", cond=0)                                   # beq  done
    emit(0xE5D3C000)                                         # ldrb ip, [r3]
    emit(arm.enc_sub_imm8(12, 12, 0x21))
    emit(arm.enc_cmp_imm8(12, 3))
    branch("done", cond=8)                                   # bhi  done

    # 读取当前 EVF/LCD 实时取景区域 (r7=X0, r8=Y0, r9=W, r10=H)，同时保留 r5=base_y, r6=base_x
    emit(arm.enc_mov_imm(0, 5))
    branch(NATIVE_LV_X0_VA, link=True)
    emit(0xE1A07000)                                         # mov  r7, r0   ; X0
    emit(arm.enc_mov_imm(0, 5))
    branch(NATIVE_LV_Y0_VA, link=True)
    emit(0xE1A08000)                                         # mov  r8, r0   ; Y0
    emit(arm.enc_mov_imm(0, 5))
    branch(NATIVE_LV_W_VA, link=True)
    emit(0xE1A09000)                                         # mov  r9, r0   ; W
    emit(arm.enc_mov_imm(0, 5))
    branch(NATIVE_LV_H_VA, link=True)
    emit(0xE1A0A000)                                         # mov  r10, r0  ; H

    # 合法性保护：W >= 65 且 H >= 32
    emit(arm.enc_cmp_imm8(9, 65))
    branch("done", cond=3)                                   # blo  done
    emit(arm.enc_cmp_imm8(10, 32))
    branch("done", cond=3)                                   # blo  done

    # 计算 65:24 视口高度 xpan_h = ((W * 24) / 65) & ~1，bar_h = (H - xpan_h) >> 1
    emit(arm.enc_mov_imm(0, 24))
    emit(_enc_mul(0, 9, 0))                                  # r0 = W * 24
    emit(arm.enc_mov_imm(1, 65))
    emit(_enc_udiv(0, 0, 1))                                 # r0 = (W * 24) / 65
    emit(0xE3C00001)                                         # bic  r0, r0, #1 (偶数对齐)
    emit(arm.enc_add_imm8(1, 0, 4))                          # r1 = xpan_h + 4
    emit(_enc_cmp_reg(10, 1))                                # cmp  H, xpan_h + 4
    branch("done", cond=9)                                   # bls  done (若当前画幅已等于或窄于 65:24 则不画)
    emit(0xE04A4000)                                         # sub  r4, r10, r0 ; H - xpan_h
    emit(0xE1A040A4)                                         # lsr  r4, r4, #1  ; r4 = bar_h

    # 在栈上分配 88 B（8 B 对齐）并内联拷贝原厂 84 B (21 x u32) 实心矩形模板 0x02B21B14（避免跨 ±32MB BL 限制）
    emit(arm.enc_sub_imm8(13, 13, 88))                       # sub  sp, sp, #88
    emit(0xE1A0000D)                                         # mov  r0, sp
    _enc_load_u32(emit, 1, NATIVE_RECT_TPL_VA)
    emit(arm.enc_mov_imm(2, 21))                             # 21 * 4 = 84 B (0x54)
    mark("tpl_copy")
    emit(0xE4913004)                                         # ldr  r3, [r1], #4
    emit(0xE4803004)                                         # str  r3, [r0], #4
    emit(0xE2522001)                                         # subs r2, r2, #1
    branch("tpl_copy", cond=1)                               # bne  tpl_copy

    # 填充公共字段：x=X0([sp+0x10]), base_x=r6([sp+0x14]), base_y=r5([sp+0x16]), w=W([sp+0x18])
    emit(0xE1CD71B0)                                         # strh r7, [sp, #0x10] ; x = X0
    emit(0xE1CD61B4)                                         # strh r6, [sp, #0x14] ; base_x
    emit(0xE1CD51B6)                                         # strh r5, [sp, #0x16] ; base_y
    emit(0xE1CD91B8)                                         # strh r9, [sp, #0x18] ; w = W

    # 1. 上纯黑遮幅：color=0xFF000000, y=Y0, h=bar_h
    _enc_load_u32(emit, 3, 0xFF000000)
    emit(0xE58D3004)                                         # str  r3, [sp, #0x04]
    emit(0xE1CD81B2)                                         # strh r8, [sp, #0x12] ; y = Y0
    emit(0xE1CD41BA)                                         # strh r4, [sp, #0x1A] ; h = bar_h
    emit(0xE1A0000D)                                         # mov  r0, sp
    branch(NATIVE_ENQUEUE_VA, link=True)

    # 2. 下纯黑遮幅：color=0xFF000000, y=Y0+H-bar_h, h=bar_h
    emit(0xE088300A)                                         # add  r3, r8, r10     ; Y0 + H
    emit(0xE0433004)                                         # sub  r3, r3, r4      ; Y0 + H - bar_h
    emit(0xE1CD31B2)                                         # strh r3, [sp, #0x12]
    emit(0xE1CD41BA)                                         # strh r4, [sp, #0x1A]
    emit(0xE1A0000D)                                         # mov  r0, sp
    branch(NATIVE_ENQUEUE_VA, link=True)

    # 3. 上 1px 半透细白框线：color=0xC0FFFFFF, y=Y0+bar_h, h=1
    _enc_load_u32(emit, 3, 0xC0FFFFFF)
    emit(0xE58D3004)                                         # str  r3, [sp, #0x04]
    emit(0xE0883004)                                         # add  r3, r8, r4      ; Y0 + bar_h
    emit(0xE1CD31B2)                                         # strh r3, [sp, #0x12]
    emit(arm.enc_mov_imm(3, 1))
    emit(0xE1CD31BA)                                         # strh r3, [sp, #0x1A] ; h = 1
    emit(0xE1A0000D)                                         # mov  r0, sp
    branch(NATIVE_ENQUEUE_VA, link=True)

    # 4. 下 1px 半透细白框线：color=0xC0FFFFFF, y=Y0+H-bar_h-1, h=1
    emit(0xE088300A)                                         # add  r3, r8, r10     ; Y0 + H
    emit(0xE0433004)                                         # sub  r3, r3, r4      ; Y0 + H - bar_h
    emit(arm.enc_sub_imm8(3, 3, 1))                          # sub  r3, r3, #1
    emit(0xE1CD31B2)                                         # strh r3, [sp, #0x12]
    emit(0xE1A0000D)                                         # mov  r0, sp
    branch(NATIVE_ENQUEUE_VA, link=True)

    emit(arm.enc_add_imm8(13, 13, 88))                       # add  sp, sp, #88

    mark("done")
    emit(0xE8BD87F0)                                         # pop  {r4, r5, r6, r7, r8, r9, r10, pc}

    for idx, target, cond, link in fixups:
        dst = labels[target] if isinstance(target, str) else target
        words[idx] = arm.enc_b(stub_va + idx * 4, dst, cond=cond, link=link)

    patches = [
        (HOOK_OVERLAY_BL_VA, HOOK_OVERLAY_BL_ORIG,
         arm.enc_b(HOOK_OVERLAY_BL_VA, labels["entry"], link=True),
         "XPan seg2 65:24 liveview black-bar overlay hook"),
    ]
    return struct.pack(f"<{len(words)}I", *words), patches
