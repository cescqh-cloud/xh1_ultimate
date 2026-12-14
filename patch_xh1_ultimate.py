#!/usr/bin/env python3
"""Fujifilm X-H1 (Ver. 2.15) 纯内存 SD 卡双启动全能增强固件构建脚本（Ultimate Edition）。

当前已集成全部四大模块（零刷机、0 破坏原厂设置、支持 JSON 参数微调）：
  [Base]    20 款独立胶片模拟全家桶（原厂 16 + 新增 NC / EB / NN / RA，含 20 个官方风 GVFF 图标 + 中文简介 + EXIF 0x800..0xB00）
  [Stage C] Color Chrome Effect (色彩效果：关 / 弱 / 强) × Color Chrome FX Blue (彩色铬蓝：关 / 弱 / 强)
            - 3×3 正交实时硬件 ISP（Liveview 实时取景 + Still 静态直出同步生效，覆盖全 20 款彩色胶片，黑白/ACROS 自动保护）
            - 白点严格守恒 3×3 Q10 线性矩阵增量（每行之和严格 = 0，灰卡/中性白 0 偏色）+ 28 点 RGB/B 通道明度阶调深度曲线
            - 原生融入 IQ 图像质量主菜单（紧邻颗粒效果下方）与 C1–C7 编辑保存自定义设置菜单，支持 C1–C7 保存/切换与复位归零
  [Stage A] 全胶片 0.5 档高光 / 阴影（−2 ~ +4 共 13 档）
            - 覆盖全部 20 款胶片模拟，Liveview + Still + 机内 RAW 实时 50/50 曲线混合
            - 6 个官方风 80×48 Q 菜单矢量数字图标，扩容 8 个菜单节点（隔离视频 0x285/0x287），官方 EXIF 0x1040/0x1041 (±8)
  [Stage B] 双优先自动白平衡：自动 (白色优先 WA) / 自动 (氛围优先 AA)
            - 静态成像请求应用暖光增益补偿，沿用原厂校准和增益缓存
            - 纯物理色温自适应缩放（日光/阴天自动直通不动，仅暖光区平滑介入，防 IIR 闭环漂移），支持 WB R/B 微调网格叠加
            - 4 个官方风矢量图标（80×48 Q 菜单大图标 + 36×36 菜单/Fn 小图标），接入全部 5 个 WB 菜单 + C1–C7 + 官方 EXIF 0x1002
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import struct
import sys
from pathlib import Path

# 复用已真机验证的 20 胶片基建（GVFF 编解码、图标生成、ARM 编码器、原厂常量）
SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import patch_xh1_ael_wlan as ael_wlan  # noqa: E402
import patch_xh1_film_suite as base  # noqa: E402
import patch_xh1_presets as presets  # noqa: E402
import patch_xh1_quick_movie as quick_movie  # noqa: E402
import patch_xh1_standby as standby  # noqa: E402
import patch_xh1_top_lcd as top_lcd  # noqa: E402
import patch_xh1_top_lcd_classic as top_lcd_classic  # noqa: E402
import patch_xh1_open_theme as open_theme  # noqa: E402
import patch_xh1_xpan as xpan_mod  # noqa: E402
import patch_xh1_af_boost as af_boost_mod  # noqa: E402

# ---------------------------------------------------------------------------
# 1. 全固件安全黄金空洞布局（已实锤全零、0 引用、MMU 映射区内）
# ---------------------------------------------------------------------------
# Entry 2 (FDL Font: 0x006F0000..0x00780330, MMU mapped to 0x00790000) 尾区 60 KB 空洞
ENTRY2_CAVE_START = 0x00781000
ENTRY2_CAVE_END   = 0x0078FFC0
NEW_ICO_EXT_VA    = 0x00781000  # 每项 12 B，表尾不得越过 NEW_MSG_EXT_VA
NEW_MSG_EXT_VA    = 0x00781400  # 到 ENTRY2_DYN_START 最多容纳 77 条 66 B 文案
ENTRY2_DYN_START  = 0x00782800  # CapTableIndex / C1-C7 白名单 / 新增菜单 / 未来阶段 A/B 资源

# seg0 .text 尾区可执行空洞 [0x00E78940..0x00E78FE0) (1,696 B)
SEG0_CODE_CAVE_START = 0x00E78940
SEG0_CODE_CAVE_END   = 0x00E78FE0

# seg1 .text 头部可执行空洞 [0x0156D040..0x0156DFE0) (4,000 B, 0 引用, MMU flags=R|X)
SEG1_HEAD_CAVE_START = 0x0156D040
SEG1_HEAD_CAVE_END   = 0x0156DFE0

# seg1 .text 尾部可执行空洞两段（均经 0x0157A020 实锤 flags=5: R|X，严格避让 0x01B21A80..0x01B21B94）
SEG1_TEXT_TAIL_A_START = 0x01B218E0
SEG1_TEXT_TAIL_A_END   = 0x01B21A80  # 416 B
SEG1_TEXT_TAIL_START   = 0x01B21BA0
SEG1_TEXT_TAIL_END     = 0x01B22000  # 1,120 B

# X-H1 2.15 经 0x00D4101C / 0x0157A020 反汇编实锤的 MMU 可执行 (X=1) 区间；严禁向 XN=1 数据段写入任何指令
MMU_EXEC_RANGES = (
    (0x00B51000, 0x00E79000),  # seg0.text (flags=5: R|X)
    (0x0156D000, 0x01B22000),  # seg1.text (flags=5: R|X)
)


def assert_mmu_exec_range(va: int, size: int, desc: str) -> None:
    """强制红线：所有可执行 ARM 补丁必须落在已实锤的 MMU R|X 区间，严禁落入 XN=1 数据洞。"""
    if not any(s <= va and va + size <= e for s, e in MMU_EXEC_RANGES):
        raise ValueError(f"MMU XN 违规：{desc} @ {va:#x}..{va + size:#x} 不在实锤可执行区间 {MMU_EXEC_RANGES}")

# seg1 .rodata 静态数据空洞 [0x01BAA800..0x01BAB5C0) (3,520 B, 0 引用)
SEG1_RO_CAVE_START   = 0x01BAA800
SEG1_RO_CAVE_END     = 0x01BAB5C0

# X-H1 2.15 map at 0x0157a058..6c: writable initialized SEG1 data ends at
# 0x01d03000. Reserve one aligned word in its zero-fill tail, outside the
# executable/constant pools, native WB caches, and all persistent settings.
WB_SNAPSHOT = 0x01D02F80

# ---------------------------------------------------------------------------
# 2. 阶段 C 常量（已实锤四重零占用 item_id、NVRAM 零占用偏移、原生菜单坐标）
# ---------------------------------------------------------------------------
CCE_ITEM_ID   = 0x033  # Color Chrome Effect (色彩效果)
CCFXB_ITEM_ID = 0x039  # Color Chrome FX Blue (彩色铬蓝)
CCFXB_BYPASS_PRESETS = (7, 8)  # PRO Neg. Hi / CLASSIC CHROME

# Main NVRAM (0x012F3050, size=0x1704) & C1-C7 7x256B (+0xF24..+0x1623) 绝对空闲偏移
NVRAM_MAIN_BASE   = 0x012F3050
NVRAM_SHADOW_BASE = 0x0113A0A0
NVRAM_BANK_STRIDE = 0x1704

CCE_MAIN_OFF   = 0x0F20  # 0x010C7000+0xF20 == 0 (复位天然归零)
CCFXB_MAIN_OFF = 0x0F21  # 0x010C7000+0xF21 == 0
CCE_C17_OFF    = presets.PROFILE_MAIN_OFF + presets.CCE_OFF
CCFXB_C17_OFF  = presets.PROFILE_MAIN_OFF + presets.CFXB_OFF

# seg0 核心系统表地址
SEG0_CONV_INDEX_VA   = base.SEG0_CONV_INDEX_VA
BASE_EXTRA_FILM_KEYS = ("FC", "P4")
EXPERIMENTAL_FILM_KEYS = (*BASE_EXTRA_FILM_KEYS, "NF", "RV", "RT", "RS", "BW")
NATURAL_FILM_KEYS = (*EXPERIMENTAL_FILM_KEYS, "HN")
ALL_FILM_KEYS = (*NATURAL_FILM_KEYS, "PF")
COMPACT_KEYS = ("FC", "P4", "BW", "HN")
SEG0_NVRAM_READ_TBL  = 0x00C0682C  # u32[0x59B] (item_id - 1) -> getter case
SEG0_NVRAM_WRITE_TBL = 0x00BCB324  # u32[0x59B] (item_id - 1) -> setter case
SEG0_NVRAM_R_DEFAULT = 0x00C10A80
SEG0_NVRAM_W_DEFAULT = 0x00C06014
SEG0_NVRAM_W_TAIL    = 0x00C06790

# C1-C7 保存/加载白名单 (0x00F18FCC, 25 x u16, 唯一调用点 0x00BC9EC4)
C17_WHITELIST_OLD_VA   = 0x00F18FCC
C17_WHITELIST_MOVW_VA  = 0x00BC9ED4
C17_WHITELIST_ADD_VA   = 0x00BC9EDC  # 原 add r1, r3, #0x30 (0xE2831030)

# CapTableIndex (0x00F16D7C, 218 x 8 B, 以 ptr==0 结束) 全部 18 处 MOVW/MOVT 引用
CAP_INDEX_OLD_VA = 0x00F16D7C
CAP_INDEX_MOVW_REFS = [
    0x00C13AEC, 0x00C13B00, 0x00C13B10, 0x00C13B38,
    0x00C13CE8, 0x00C13CFC, 0x00C13D0C, 0x00C13D34,
    0x00C13E74, 0x00C13E88, 0x00C13E98, 0x00C13EC0,
    0x00C14070, 0x00C14084, 0x00C14094,
    0x00C141A4, 0x00C141B8, 0x00C141C8,
]
GRAIN_CAP_TABLE_VA = 0x00F18F9C  # 原厂 3 档能力表 (val 0=OFF全允许, 1=WEAK拍照允许, 2=STRONG拍照允许)

# IQ 主菜单 & C1-C7 编辑保存菜单坐标
IQ_MENU_NODE_VA   = 0x00F61B20
IQ_MENU_OLD_VAL   = 0x00F5FA08
IQ_MENU_OLD_DISP  = 0x00F998C8
IQ_GRAIN_KEY      = 0x000000E8
IQ_CCE_KEY        = 0x000000ED
IQ_CCFXB_KEY      = 0x000000EE
IQ_GRAIN_NODE_VA  = 0x00F680E0

C17_MENU_NODE_VA  = 0x00F75108
C17_MENU_OLD_VAL  = 0x00F3A890
C17_MENU_OLD_DISP = 0x00F93B90
C17_GRAIN_KEY     = 0x00000005
C17_CCE_KEY       = 0x0000000E
C17_CCFXB_KEY     = 0x0000000F
C17_GRAIN_NODE_VA = 0x00F95A20

# 富士原生多语言“强 / 弱 / 关”字符串 MSG_ID
MSG_FUJI_STRONG = 0x000005AA
MSG_FUJI_WEAK   = 0x000005AB
MSG_FUJI_OFF    = 0x000005AC

# Stage S3 复古胶卷肩屏独立开关菜单坐标（屏幕设置 -> 紧邻副显示屏背景色下方）
SCREEN_SETUP_NODE_VA         = 0x00F49010
SCREEN_SETUP_OLD_VAL         = 0x00F71E68
SCREEN_SETUP_OLD_DISP        = 0x00F39F28
SCREEN_SETUP_SUB_BG_KEY      = 0x00000110
SCREEN_SETUP_CLASSIC_LCD_KEY = 0x00000114
SCREEN_SETUP_SUB_BG_NODE_VA  = 0x00F5A8C8
CONV_2LEVEL_IDENTITY_VA      = 0x00F29578  # 原厂 0x1C 共享 2 档恒等 ConvTable (0->0, 1->1)
CLASSIC_LCD_NODE_ID          = 0x00000388

# ---------------------------------------------------------------------------
# 2B. 阶段 A 常量（全胶片 0.5 档高光 / 阴影：−2 ~ +4 共 13 档，向后兼容 0..8）
# ---------------------------------------------------------------------------
HL_ITEM_ID = 0x284
SH_ITEM_ID = 0x286
HL_CONV_OLD_VA = 0x00F25688
SH_CONV_OLD_VA = 0x00F1BDC0
HL_CAP_OLD_VA  = 0x00F17BC8
SH_CAP_OLD_VA  = 0x00F18768
HL_Q_NODE_VA = 0x00F468A8
SH_Q_NODE_VA = 0x00F534C8

# 6 个新增半档：(val_id, insert_after_id, label, dev_para_signed, exif_val)
# 严禁使用 7(MAX) / 8(IGNORE_SET) / 9(BACKUP_GET) / 10(PREV_GET)，避免触发 0x00B58354/0x00B58394 AUTOSET 断言死机
HALF_STEP_SPECS = [
    (11, 0, "+3.5",  35, -56),
    (12, 1, "+2.5",  25, -40),
    (13, 2, "+1.5",  15, -24),
    (14, 3, "+0.5",   5,  -8),
    (15, 4, "-0.5",  -5,   8),
    (16, 5, "-1.5", -15,  24),
]

# seg1 阶段 A 5 处精确挂钩点
XH1_TONE_CURVE_LOAD_VA = 0x01751164  # 原 0xE92D4878 push {r3,r4,r5,r6,fp,lr}
XH1_HL_SET_DEFAULT_VA  = 0x01760FC4  # 原 0xEA00000E b 0x01761004
XH1_SH_SET_DEFAULT_VA  = 0x01761220  # 原 0xEA00000E b 0x01761260
XH1_HL_EXIF_DEFAULT_VA = 0x018B7D90  # 原 0xEA000014 b 0x018B7DE8
XH1_SH_EXIF_DEFAULT_VA = 0x018B7E58  # 原 0xEA000014 b 0x018B7EB0

# ---------------------------------------------------------------------------
# 2C. 阶段 B 常量（双优先自动白平衡：白色优先 WA=12 / 氛围优先 AA=13）
# ---------------------------------------------------------------------------
WB_ITEM_ID      = 0x204
WB_MAIN_OFF     = 0x243  # Main NVRAM 0x012F3050 + 0x243 (C1-C7 +0x0C，原生已在 C1-C7 白名单首项)
WB_WA_UI_ID     = 12     # 自动 (白色优先) -> 原生 AUTO 的 MODE=0 / DevPara=2
WB_AA_UI_ID     = 13     # 自动 (氛围优先) -> 原生 AUTO 的 MODE=0 / DevPara=2
WB_CONV_OLD_VA  = 0x00F1CB10
WB_CAP_OLD_VA   = 0x00F15978
WB_CAP_SLOT_VA  = 0x00F16E98  # CapTableIndex[35].ptr (item_id = 0x204 @ 0x00F16E94)
WB_AUTO_SM_GVFF = 0x003EE678  # 原厂 36x36 AUTO 小图标 (0xFF00061D) GVFF 载体

# seg1 阶段 B 精确挂钩点
XH1_STILL_WB_HOOK_VA  = 0x01869B44  # cmp r0, #0 after the still R/G/B parameters are copied
XH1_PREVIEW_WB_HOOK_VA = 0x017622D4  # last store in the preview init/refresh setter
XH1_PREVIEW_GRB_VA = 0x02052E64      # before the common exposure multiplier in 0x019105ec
XH1_EXIF_WB_DEFAULT_VA = 0x018B8EE8  # 原 0xEA00001E b 0x018B8F68 (EXIF 0x1002 AUTO 出口)
XH1_WB_UI_HOOK_VA      = 0x0173644C  # 原 0xE3500F81 cmp r0, #0x204


# ---------------------------------------------------------------------------
# 3. 阶段 C 默认色彩科学参数（严格白点守恒：3x3 增量矩阵每行和 == 0）
# ---------------------------------------------------------------------------
def _gauss(i: int, mu: float, sigma: float) -> float:
    t = i / 27.0
    return math.exp(-(((t - mu) / sigma) ** 2))


def default_stage_c_config(use_chinese: bool = True) -> dict:
    """生成 Color Chrome Effect 与 Color Chrome FX Blue 的默认标定参数（可经 JSON 随时微调）。"""
    # CCE 全通道质感阶调微下压（端值 0 与 27 严格归零，防高光飘白、增加高饱和色彩厚重立体感）
    cce_curve_weak = [0] + [int(round(-110.0 * _gauss(i, 0.52, 0.24))) for i in range(1, 27)] + [0]
    cce_curve_strong = [0] + [int(round(-220.0 * _gauss(i, 0.52, 0.24))) for i in range(1, 27)] + [0]

    # CCFXB 默认采用 100% 灰卡零色偏纯白点守恒矩阵压暗蓝天，B 通道独立曲线默认 0（可在 JSON 中自由微调）
    ccfxb_b_weak = [0] * 28
    ccfxb_b_strong = [0] * 28

    return {
        "cce": {
            "title": "色彩效果" if use_chinese else "COLOR CHROME EFFECT",
            "comment": "加深高饱和色阶调层次" if use_chinese else "Deepens rich color gradations",
            # 每行之和严格为 0（白点守恒：灰卡/白色 0 偏色）
            "weak_matrix_delta":   [48, -32, -16,  -20, 40, -20,  -16, -24, 40],
            "strong_matrix_delta": [92, -62, -30,  -38, 76, -38,  -30, -46, 76],
            "weak_curve_delta":    cce_curve_weak,
            "strong_curve_delta":  cce_curve_strong,
        },
        "ccfxb": {
            "title": "彩色铬蓝" if use_chinese else "COLOR CHROME FX BLUE",
            "comment": "增强蓝色深度与立体感" if use_chinese else "Deepens blue tones and depth",
            # 每行之和严格为 0（纯蓝天明度压暗约 6%/12% 且纯度加深，中性灰 R==G==B 精确 0.0000 零色偏！）
            "weak_matrix_delta":   [24, 10, -34,   10, 28, -38,  -20, -14, 34],
            "strong_matrix_delta": [48, 20, -68,   20, 56, -76,  -40, -28, 68],
            "weak_b_curve_delta":   ccfxb_b_weak,
            "strong_b_curve_delta": ccfxb_b_strong,
        },
    }


def validate_stage_c_config(cfg: dict) -> None:
    for key, mat_keys, crv_keys in [
        ("cce",   ("weak_matrix_delta", "strong_matrix_delta"), ("weak_curve_delta", "strong_curve_delta")),
        ("ccfxb", ("weak_matrix_delta", "strong_matrix_delta"), ("weak_b_curve_delta", "strong_b_curve_delta")),
    ]:
        sec = cfg[key]
        for mk in mat_keys:
            m = sec[mk]
            if len(m) != 9 or any(not (-512 <= v <= 512) for v in m):
                raise ValueError(f"stage_c.{key}.{mk} 非法: {m}")
            # 强校验白点守恒（每行之和必须为 0，确保中性灰与高光白零偏色）
            for r in range(3):
                s = m[r * 3] + m[r * 3 + 1] + m[r * 3 + 2]
                if s != 0:
                    raise ValueError(f"stage_c.{key}.{mk} 第 {r} 行之和={s} != 0（破坏白点守恒！）")
        for ck in crv_keys:
            c = sec[ck]
            if len(c) != 28 or c[0] != 0 or c[27] != 0 or any(not (-2048 <= v <= 2048) for v in c):
                raise ValueError(f"stage_c.{key}.{ck} 曲线增量非法（需 28 点且端值为 0）")


def default_stage_b_config(use_chinese: bool = True) -> dict:
    """生成阶段 B（双优先自动白平衡 WA/AA）默认物理色温标定参数（可经 JSON 随时微调）。"""
    return {
        "wa_title":   "自动 (白色优先)" if use_chinese else "AUTO (WHITE PRIO.)",
        "wa_comment": "暖光下还原纯净白色" if use_chinese else "Prioritize neutral whites under warm light",
        "aa_title":   "自动 (氛围优先)" if use_chinese else "AUTO (AMBIENCE)",
        "aa_comment": "保留暖色光源自然氛围" if use_chinese else "Preserve warm ambiance under tungsten light",
        # 暖光启动阈值 B/R (Q8: 269/256 ≈ 1.05, 约 4600K 以上日光/阴天自动直通原厂 0 干预)
        "onset_ratio_q8": 269,
        # 暖光爬升斜率 (Q8: 140 使 2856K 钨丝灯 B≈870, R≈380 精准达到满档 t=256)
        "slope_q8": 140,
        # 白色优先 WA 满档增益变化 (Q10: R -11.0%, B +13.0%, G=302 严格不变)
        "wa_r_delta_q10": -113,
        "wa_b_delta_q10": 133,
        # 氛围优先 AA 满档增益变化 (Q10: R +16.0%, B -14.0%, G=302 严格不变)
        "aa_r_delta_q10": 164,
        "aa_b_delta_q10": -143,
    }


def validate_stage_b_config(cfg: dict) -> None:
    if not (128 <= cfg["onset_ratio_q8"] <= 512):
        raise ValueError(f"stage_b.onset_ratio_q8 超界: {cfg['onset_ratio_q8']}")
    if not (16 <= cfg["slope_q8"] <= 512):
        raise ValueError(f"stage_b.slope_q8 超界: {cfg['slope_q8']}")
    for k in ("wa_r_delta_q10", "wa_b_delta_q10", "aa_r_delta_q10", "aa_b_delta_q10"):
        if not (-400 <= cfg[k] <= 400):
            raise ValueError(f"stage_b.{k} 超界: {cfg[k]}")


# ---------------------------------------------------------------------------
# 4. 通用 ARMv7 辅助编码器 & 菜单扩容辅助
# ---------------------------------------------------------------------------
def enc_ldrb_uimm(rd: int, rn: int, imm12: int, cond: int = 0xE) -> int:
    assert 0 <= imm12 <= 0xFFF
    return (cond << 28) | 0x05D00000 | (rn << 16) | (rd << 12) | imm12


def enc_strb_uimm(rd: int, rn: int, imm12: int, cond: int = 0xE) -> int:
    assert 0 <= imm12 <= 0xFFF
    return (cond << 28) | 0x05C00000 | (rn << 16) | (rd << 12) | imm12


def enc_ldr_uimm(rt: int, rn: int, imm12: int, cond: int = 0xE) -> int:
    assert 0 <= imm12 <= 0xFFF
    return (cond << 28) | 0x05900000 | (rn << 16) | (rt << 12) | imm12


def enc_mul(rd: int, rm: int, rs: int, cond: int = 0xE) -> int:
    # MUL{cond} Rd, Rm, Rs -> Rd = Rm * Rs (ARMv7: Rd at [19:16], Rs at [11:8], Rm at [3:0])
    assert rd != rm
    return (cond << 28) | 0x00000090 | (rd << 16) | (rs << 8) | rm


def enc_mla(rd: int, rm: int, rs: int, rn: int, cond: int = 0xE) -> int:
    # MLA{cond} Rd, Rm, Rs, Rn -> Rd = Rm * Rs + Rn
    assert rd != rm
    return (cond << 28) | 0x00200090 | (rd << 16) | (rn << 12) | (rs << 8) | rm


def enc_add_reg_lsl(rd: int, rn: int, rm: int, shift: int, cond: int = 0xE) -> int:
    assert 0 <= shift <= 31
    return (cond << 28) | 0x00800000 | (rn << 16) | (rd << 12) | (shift << 7) | rm


def expand_parent_menu_tables(
    buf: bytearray,
    old_val_va: int,
    old_disp_va: int,
    insertions: list[tuple[int, int, int, tuple[int, ...]]],
) -> tuple[bytes, bytes]:
    """扩充父级菜单的 (key, sub_node_ptr) val_table 与 48B disp_table。
    insertions 每项: (anchor_key, new_key, new_sub_ptr, new_disp_12_u32)。
    """
    vals: list[tuple[int, int]] = []
    pos = old_val_va
    while True:
        k, sub = struct.unpack_from("<2I", buf, pos)
        if k == 0x7FFFFFFE:
            val_term = (k, sub)
            break
        vals.append((k, sub))
        pos += 8
        if len(vals) > 128:
            raise ValueError(f"parent val_table {old_val_va:#x} 未找到 0x7FFFFFFE 结束符")

    disps: list[bytes] = []
    pos = old_disp_va
    while True:
        if base.rd_u32(buf, pos) == 0xFFFFFFFF:
            disp_term = bytes(buf[pos : pos + 48])
            break
        disps.append(bytes(buf[pos : pos + 48]))
        pos += 48
        if len(disps) > 128:
            raise ValueError(f"parent disp_table {old_disp_va:#x} 未找到 0xFFFFFFFF 结束符")

    if len(vals) != len(disps):
        raise ValueError(f"parent val_table({len(vals)}) != disp_table({len(disps)}) @ {old_val_va:#x}/{old_disp_va:#x}")

    for anchor_key, new_key, new_sub_ptr, new_disp_words in insertions:
        if len(new_disp_words) != 12:
            raise ValueError("disp_table 条目必须为 12 个 u32")
        matches = [i for i, (k, _) in enumerate(vals) if k == anchor_key]
        if len(matches) != 1:
            raise ValueError(f"parent val_table {old_val_va:#x} 锚点 key={anchor_key:#x} 匹配数={len(matches)}")
        ins_idx = matches[0] + 1
        vals.insert(ins_idx, (new_key, new_sub_ptr))
        disps.insert(ins_idx, struct.pack("<12I", *new_disp_words))

    val_blob = bytearray()
    for k, sub in vals:
        val_blob.extend(struct.pack("<2I", k, sub))
    val_blob.extend(struct.pack("<2I", *val_term))
    return bytes(val_blob), b"".join(disps) + disp_term


# ---------------------------------------------------------------------------
# 5. seg0 NVRAM 读写桩（严格镜像原厂 Grain 0x00C0AEC0 / 0x00BE08A0）
# ---------------------------------------------------------------------------
def build_seg0_nvram_read_stub(va: int, main_off: int, c17_off: int) -> bytes:
    """NVRAM Read case: r1=bank(0/1), r2=is_default(0/1), r3=slot(0..6=C1..C7, 7=Main) -> r0=u8."""
    insns: list[int] = []
    emit = insns.append

    emit(0xE3520001)                                         # cmp    r2, #1
    emit(0x03A00000)                                         # moveq  r0, #0          ; default = 0 (OFF)
    emit(0x08BD8818)                                         # popeq  {r3, r4, fp, pc}
    emit(base.enc_movw(0, NVRAM_MAIN_BASE & 0xFFFF))         # movw   r0, #0x3050
    emit(base.enc_movt(0, (NVRAM_MAIN_BASE >> 16) & 0xFFFF)) # movt   r0, #0x012f
    emit(base.enc_movw(2, NVRAM_BANK_STRIDE))                # movw   r2, #0x1704
    emit(enc_mla(0, 2, 1, 0))                                # mla    r0, r2, r1, r0  ; r0 += bank * 0x1704
    emit(0xE3530007)                                         # cmp    r3, #7
    emit(enc_ldrb_uimm(0, 0, main_off, cond=0x0))            # ldrbeq r0, [r0, #main_off]
    emit(enc_add_reg_lsl(0, 0, 3, 8, cond=0x1))              # addne  r0, r0, r3, lsl #8
    emit(enc_ldrb_uimm(0, 0, c17_off, cond=0x1))             # ldrbne r0, [r0, #c17_off]
    emit(0xE8BD8818)                                         # pop    {r3, r4, fp, pc}
    return struct.pack(f"<{len(insns)}I", *insns)


def build_seg0_nvram_write_stub(va: int, main_off: int, c17_off: int) -> bytes:
    """NVRAM Write case: r4=val, r5=bank, r6=r3=slot(0..6/7), r7=is_reset -> b 0x00C06790."""
    insns: list[int] = []
    cur = lambda: va + len(insns) * 4
    emit = insns.append

    emit(0xE3570000)                                         # cmp    r7, #0          ; is reset (0x1AFFFFFF)?
    emit(0x13A04000)                                         # movne  r4, #0          ; reset default = 0 (OFF)
    emit(0xE3540002)                                         # cmp    r4, #2          ; clamp > 2 -> 0
    emit(0x83A04000)                                         # movhi  r4, #0
    emit(0xE3530007)                                         # cmp    r3, #7          ; Main vs C1-C7
    idx_beq_main = len(insns); emit(0)

    # --- C1-C7 slot write ---
    emit(0xE3550000)                                         # cmp    r5, #0
    idx_bne_c17 = len(insns); emit(0)
    emit(base.enc_movw(1, NVRAM_SHADOW_BASE & 0xFFFF))
    emit(base.enc_movt(1, (NVRAM_SHADOW_BASE >> 16) & 0xFFFF))
    emit(base.enc_movw(3, NVRAM_MAIN_BASE & 0xFFFF))
    emit(base.enc_movt(3, (NVRAM_MAIN_BASE >> 16) & 0xFFFF))
    emit(enc_add_reg_lsl(1, 1, 6, 8))                        # add    r1, r1, r6, lsl #8
    emit(enc_add_reg_lsl(3, 3, 6, 8))                        # add    r3, r3, r6, lsl #8
    emit(enc_ldrb_uimm(2, 3, c17_off))                       # ldrb   r2, [r3, #c17_off]
    emit(enc_strb_uimm(2, 1, c17_off))                       # strb   r2, [r1, #c17_off]
    lbl_c17_store = cur()
    emit(base.enc_movw(3, NVRAM_MAIN_BASE & 0xFFFF))
    emit(base.enc_movt(3, (NVRAM_MAIN_BASE >> 16) & 0xFFFF))
    emit(base.enc_movw(2, NVRAM_BANK_STRIDE))
    emit(enc_mla(3, 2, 5, 3))                                # mla    r3, r2, r5, r3
    emit(enc_add_reg_lsl(3, 3, 6, 8))                        # add    r3, r3, r6, lsl #8
    emit(enc_strb_uimm(4, 3, c17_off))                       # strb   r4, [r3, #c17_off]
    emit(base.enc_b(cur(), SEG0_NVRAM_W_TAIL, cond=0xE))     # b      0x00C06790

    # --- Main struct write ---
    lbl_main = cur()
    emit(0xE3550000)                                         # cmp    r5, #0
    idx_bne_main = len(insns); emit(0)
    emit(base.enc_movw(1, NVRAM_SHADOW_BASE & 0xFFFF))
    emit(base.enc_movt(1, (NVRAM_SHADOW_BASE >> 16) & 0xFFFF))
    emit(base.enc_movw(3, NVRAM_MAIN_BASE & 0xFFFF))
    emit(base.enc_movt(3, (NVRAM_MAIN_BASE >> 16) & 0xFFFF))
    emit(enc_ldrb_uimm(2, 3, main_off))
    emit(enc_strb_uimm(2, 1, main_off))
    lbl_main_store = cur()
    emit(base.enc_movw(3, NVRAM_MAIN_BASE & 0xFFFF))
    emit(base.enc_movt(3, (NVRAM_MAIN_BASE >> 16) & 0xFFFF))
    emit(base.enc_movw(2, NVRAM_BANK_STRIDE))
    emit(enc_mla(3, 2, 5, 3))                                # mla    r3, r2, r5, r3
    emit(enc_strb_uimm(4, 3, main_off))
    emit(base.enc_b(cur(), SEG0_NVRAM_W_TAIL, cond=0xE))     # b      0x00C06790

    insns[idx_beq_main] = base.enc_b(va + idx_beq_main * 4, lbl_main, cond=0x0)
    insns[idx_bne_c17]  = base.enc_b(va + idx_bne_c17 * 4,  lbl_c17_store, cond=0x1)
    insns[idx_bne_main] = base.enc_b(va + idx_bne_main * 4, lbl_main_store, cond=0x1)
    return struct.pack(f"<{len(insns)}I", *insns)


def build_seg0_nvram_read_main_only_stub(va: int, main_off: int, default_val: int = 0) -> bytes:
    """Main-only NVRAM Read case（如屏幕设置类全局开关，不进 C1-C7）：r1=bank, r2=is_default -> r0=u8."""
    insns = [
        0xE3520001,                                         # cmp    r2, #1
        0x03A00000 | (default_val & 0xFF),                  # moveq  r0, #default_val
        0x08BD8818,                                         # popeq  {r3, r4, fp, pc}
        base.enc_movw(0, NVRAM_MAIN_BASE & 0xFFFF),
        base.enc_movt(0, (NVRAM_MAIN_BASE >> 16) & 0xFFFF),
        base.enc_movw(2, NVRAM_BANK_STRIDE),
        enc_mla(0, 2, 1, 0),                                # r0 += bank * 0x1704
        enc_ldrb_uimm(0, 0, main_off),                      # ldrb   r0, [r0, #main_off]
        0xE8BD8818,                                         # pop    {r3, r4, fp, pc}
    ]
    return struct.pack(f"<{len(insns)}I", *insns)


def build_seg0_nvram_write_main_only_stub(va: int, main_off: int, max_val: int = 1, default_val: int = 0) -> bytes:
    """Main-only NVRAM Write case（不进 C1-C7）：r4=val, r5=bank, r7=is_reset -> b 0x00C06790."""
    insns: list[int] = []
    cur = lambda: va + len(insns) * 4
    emit = insns.append

    emit(0xE3570000)                                         # cmp    r7, #0
    emit(0x13A04000 | (default_val & 0xFF))                  # movne  r4, #default_val
    emit(0xE3540000 | (max_val & 0xFF))                      # cmp    r4, #max_val
    emit(0x83A04000 | (default_val & 0xFF))                  # movhi  r4, #default_val
    emit(0xE3550000)                                         # cmp    r5, #0
    idx_bne = len(insns); emit(0)                            # bne    lbl_store
    emit(base.enc_movw(1, NVRAM_SHADOW_BASE & 0xFFFF))
    emit(base.enc_movt(1, (NVRAM_SHADOW_BASE >> 16) & 0xFFFF))
    emit(base.enc_movw(3, NVRAM_MAIN_BASE & 0xFFFF))
    emit(base.enc_movt(3, (NVRAM_MAIN_BASE >> 16) & 0xFFFF))
    emit(enc_ldrb_uimm(2, 3, main_off))
    emit(enc_strb_uimm(2, 1, main_off))
    lbl_store = cur()
    emit(base.enc_movw(3, NVRAM_MAIN_BASE & 0xFFFF))
    emit(base.enc_movt(3, (NVRAM_MAIN_BASE >> 16) & 0xFFFF))
    emit(base.enc_movw(2, NVRAM_BANK_STRIDE))
    emit(enc_mla(3, 2, 5, 3))
    emit(enc_strb_uimm(4, 3, main_off))
    emit(base.enc_b(cur(), SEG0_NVRAM_W_TAIL, cond=0xE))
    insns[idx_bne] = base.enc_b(va + idx_bne * 4, lbl_store, cond=0x1)
    return struct.pack(f"<{len(insns)}I", *insns)


def build_seg0_nvram_main_only_shared_bundle(
    va: int,
    items: list[tuple[str, int, int]],
) -> tuple[bytes, dict[str, tuple[int, int]]]:
    """构建共享型 Main-only NVRAM Read/Write 桩组（总占 96 + 16*N B，严守 SEG0_CODE_CAVE 空间）。

    items: [(name, main_off, max_val), ...]，所有项复位默认值均为 0。
    返回: (machine_code_bytes, {name: (read_entry_va, write_entry_va)})。
    """
    insns: list[int] = []
    labels: dict[str, int] = {}
    fixups: list[tuple[int, str, int]] = []
    emit = insns.append

    def mark(name: str) -> None:
        labels[name] = va + len(insns) * 4

    def branch(target: str, cond: int = 0xE) -> None:
        fixups.append((len(insns), target, cond))
        emit(0)

    # 共享 Read 主体：r3 = main_off, r1 = bank, r2 = is_default -> r0 = u8 (36 B)
    mark("common_read")
    emit(0xE3520001)                                         # cmp    r2, #1
    emit(0x03A00000)                                         # moveq  r0, #0
    emit(0x08BD8818)                                         # popeq  {r3, r4, fp, pc}
    emit(base.enc_movw(0, NVRAM_MAIN_BASE & 0xFFFF))
    emit(base.enc_movt(0, (NVRAM_MAIN_BASE >> 16) & 0xFFFF))
    emit(base.enc_movw(2, NVRAM_BANK_STRIDE))
    emit(enc_mla(0, 2, 1, 0))                                # r0 += bank * 0x1704
    emit(0xE7D00003)                                         # ldrb   r0, [r0, r3]
    emit(0xE8BD8818)                                         # pop    {r3, r4, fp, pc}

    # 共享 Write 主体：ip = main_off, (若各项目 max_val 一致则直接立即数比较，否则用 r2)
    uniform_max = items[0][2] if items and all(m == items[0][2] for _, _, m in items) else None
    mark("common_write")
    emit(0xE3570000)                                         # cmp    r7, #0
    emit(0x13A04000)                                         # movne  r4, #0
    if uniform_max is not None:
        emit(0xE3540000 | (uniform_max & 0xFF))              # cmp    r4, #uniform_max
    else:
        emit(0xE1540002)                                     # cmp    r4, r2
    emit(0x83A04000)                                         # movhi  r4, #0
    emit(base.enc_movw(3, NVRAM_MAIN_BASE & 0xFFFF))
    emit(base.enc_movt(3, (NVRAM_MAIN_BASE >> 16) & 0xFFFF))
    emit(0xE3550000)                                         # cmp    r5, #0
    branch("w_store", cond=0x1)                              # bne    w_store
    emit(base.enc_movw(1, NVRAM_SHADOW_BASE & 0xFFFF))
    emit(base.enc_movt(1, (NVRAM_SHADOW_BASE >> 16) & 0xFFFF))
    emit(0xE7D3200C)                                         # ldrb   r2, [r3, ip]
    emit(0xE7C1200C)                                         # strb   r2, [r1, ip]
    mark("w_store")
    emit(base.enc_movw(2, NVRAM_BANK_STRIDE))
    emit(enc_mla(3, 2, 5, 3))
    emit(0xE7C3400C)                                         # strb   r4, [r3, ip]
    emit(base.enc_b(va + len(insns) * 4, SEG0_NVRAM_W_TAIL, cond=0xE))

    entries: dict[str, tuple[int, int]] = {}
    for name, main_off, max_val in items:
        r_va = va + len(insns) * 4
        emit(base.enc_movw(3, main_off))
        branch("common_read")
        w_va = va + len(insns) * 4
        emit(base.enc_movw(12, main_off))
        if uniform_max is None:
            emit(0xE3A02000 | (max_val & 0xFF))              # mov    r2, #max_val
        branch("common_write")
        entries[name] = (r_va, w_va)

    for idx, target, cond in fixups:
        insns[idx] = base.enc_b(va + idx * 4, labels[target], cond=cond)
    return struct.pack(f"<{len(insns)}I", *insns), entries


# ---------------------------------------------------------------------------
# 6. seg1 终极实时硬件 ISP 钩子（20 款胶片 + 阶段 C 3×3 正交矩阵与曲线）
# ---------------------------------------------------------------------------
def build_matrix_hook_ultimate_stub(
    va: int,
    data_film_matrices_va: int,
    data_cce_mats_va: int,
    data_ccfxb_mats_va: int,
    film_count: int = 4,
    mono_slot: int | None = None,
) -> bytes:
    """挂接在 matrix_loader 0x01756CA4：
    1) 若 slot=[r5+0x91] in 1..4，加载新增胶片 3x3 Q10 矩阵；
    2) 若正常彩色胶片模式（排除黑白/Sepia/ACROS），分别叠加 CCE 与 CCFXB 的白点守恒 3x3 矩阵增量（3x3 正交）。
    """
    insns: list[int] = []
    cur = lambda: va + len(insns) * 4
    emit = insns.append

    emit(0xE92D101F)                                         # push  {r0, r1, r2, r3, r4, ip}

    # --- Step 1: 自定义 4 款胶片矩阵覆写 ---
    emit(enc_ldrb_uimm(3, 5, base.CTX_CUSTOM_SLOT_OFF))      # ldrb  r3, [r5, #0x91]
    emit(base.enc_sub_imm8(3, 3, 1))
    emit(base.enc_cmp_imm8(3, film_count - 1))
    idx_skip_film = len(insns); emit(0)

    emit(base.enc_movw(0, data_film_matrices_va & 0xFFFF))
    emit(base.enc_movt(0, (data_film_matrices_va >> 16) & 0xFFFF))
    emit(0xE0833103)                                         # add   r3, r3, r3, lsl #2 (r3*5)
    emit(0xE0800103)                                         # add   r0, r0, r3, lsl #2 (r0+=r3*20)
    emit(0xE24B106C)                                         # sub   r1, fp, #0x6c
    emit(0xE2812048)                                         # add   r2, r1, #72
    lbl_film_loop = cur()
    emit(0xE0D030F2)                                         # ldrsh r3, [r0], #2
    emit(0xE4813004)                                         # str   r3, [r1], #4
    emit(0xE1A03FC3)                                         # mov   r3, r3, asr #31
    emit(0xE4813004)                                         # str   r3, [r1], #4
    emit(0xE1510002)                                         # cmp   r1, r2
    emit(base.enc_b(cur(), lbl_film_loop, cond=0x1))

    # --- Step 2: 过滤黑白 / Sepia / ACROS 与特殊模式 ---
    lbl_after_film = cur()
    if mono_slot is not None:
        # BW shares the stock colour preset. Its three rows are already
        # identical. Neither colour matrix delta may be added to those rows.
        emit(enc_ldrb_uimm(3, 5, base.CTX_CUSTOM_SLOT_OFF))
        emit(base.enc_cmp_imm8(3, mono_slot))
        idx_mono_done = len(insns); emit(0)
    emit(enc_ldrb_uimm(3, 5, 0x51))                          # [ctx+0x51] != 0
    emit(0xE3530000)
    idx_done_1 = len(insns); emit(0)
    emit(enc_ldrb_uimm(3, 5, 0x144))                         # [ctx+0x144] != 1
    emit(0xE3530001)
    idx_done_2 = len(insns); emit(0)
    emit(enc_ldrb_uimm(3, 5, 0x52))                          # preset = [ctx+0x52]
    emit(base.enc_sub_imm8(2, 3, 2))                         # 2,3 = B&W / Sepia
    emit(base.enc_cmp_imm8(2, 1))
    idx_done_3 = len(insns); emit(0)
    emit(base.enc_sub_imm8(2, 3, 10))                        # 10..13 = ACROS
    emit(base.enc_cmp_imm8(2, 3))
    idx_done_4 = len(insns); emit(0)

    # 加载 Main NVRAM 基址 r4 = 0x012F3050
    emit(base.enc_movw(4, NVRAM_MAIN_BASE & 0xFFFF))
    emit(base.enc_movt(4, (NVRAM_MAIN_BASE >> 16) & 0xFFFF))

    # --- Step 3: 叠加 CCE 矩阵增量 (弱=1, 强=2) ---
    emit(enc_ldrb_uimm(3, 4, CCE_MAIN_OFF))
    emit(base.enc_sub_imm8(3, 3, 1))
    emit(base.enc_cmp_imm8(3, 1))                            # unsigned <= 1 => val in (1, 2)
    idx_skip_cce = len(insns); emit(0)

    emit(base.enc_movw(0, data_cce_mats_va & 0xFFFF))
    emit(base.enc_movt(0, (data_cce_mats_va >> 16) & 0xFFFF))
    emit(0xE0833103)                                         # r3*5
    emit(0xE0800103)                                         # r0 += r3*20
    emit(0xE24B106C)                                         # sub   r1, fp, #0x6c
    emit(0xE2812048)                                         # add   r2, r1, #72
    lbl_cce_loop = cur()
    emit(0xE0D030F2)                                         # ldrsh r3, [r0], #2
    emit(0xE591C000)                                         # ldr   ip, [r1]        ; low 32
    emit(0xE08CC003)                                         # add   ip, ip, r3
    emit(0xE481C004)                                         # str   ip, [r1], #4
    emit(0xE1A0CFCB)                                         # oops? verify: mov ip, ip, asr #31 -> 0xE1A0CFCC!
    insns[-1] = 0xE1A0CFCC                                   # mov   ip, ip, asr #31 ; sign-ext hi 32
    emit(0xE481C004)                                         # str   ip, [r1], #4
    emit(0xE1510002)                                         # cmp   r1, r2
    emit(base.enc_b(cur(), lbl_cce_loop, cond=0x1))

    # --- Step 4: 跳过易偏色的预设，再叠加 CCFXB 矩阵增量 ---
    lbl_after_cce = cur()
    emit(enc_ldrb_uimm(3, 5, base.CTX_PRESET_OFF))
    emit(base.enc_sub_imm8(3, 3, CCFXB_BYPASS_PRESETS[0]))
    emit(base.enc_cmp_imm8(3, len(CCFXB_BYPASS_PRESETS) - 1))
    idx_skip_ccfxb_preset = len(insns); emit(0)

    emit(enc_ldrb_uimm(3, 4, CCFXB_MAIN_OFF))
    emit(base.enc_sub_imm8(3, 3, 1))
    emit(base.enc_cmp_imm8(3, 1))
    idx_skip_ccfxb = len(insns); emit(0)

    emit(base.enc_movw(0, data_ccfxb_mats_va & 0xFFFF))
    emit(base.enc_movt(0, (data_ccfxb_mats_va >> 16) & 0xFFFF))
    emit(0xE0833103)
    emit(0xE0800103)
    emit(0xE24B106C)
    emit(0xE2812048)
    lbl_ccfxb_loop = cur()
    emit(0xE0D030F2)                                         # ldrsh r3, [r0], #2
    emit(0xE591C000)                                         # ldr   ip, [r1]
    emit(0xE08CC003)                                         # add   ip, ip, r3
    emit(0xE481C004)                                         # str   ip, [r1], #4
    emit(0xE1A0CFCC)                                         # mov   ip, ip, asr #31
    emit(0xE481C004)                                         # str   ip, [r1], #4
    emit(0xE1510002)
    emit(base.enc_b(cur(), lbl_ccfxb_loop, cond=0x1))

    lbl_done = cur()
    emit(0xE8BD101F)                                         # pop   {r0, r1, r2, r3, r4, ip}
    emit(0xE5D53046)                                         # ldrb  r3, [r5, #0x46] ; 原厂被替换指令
    emit(0xE12FFF1E)                                         # bx    lr

    insns[idx_skip_film]  = base.enc_b(va + idx_skip_film * 4,  lbl_after_film, cond=0x8)  # bhi
    if mono_slot is not None:
        insns[idx_mono_done] = base.enc_b(va + idx_mono_done * 4, lbl_done, cond=0)
    insns[idx_done_1]     = base.enc_b(va + idx_done_1 * 4,     lbl_done,       cond=0x0)  # beq
    insns[idx_done_2]     = base.enc_b(va + idx_done_2 * 4,     lbl_done,       cond=0x0)  # beq
    insns[idx_done_3]     = base.enc_b(va + idx_done_3 * 4,     lbl_done,       cond=0x9)  # bls
    insns[idx_done_4]     = base.enc_b(va + idx_done_4 * 4,     lbl_done,       cond=0x9)  # bls
    insns[idx_skip_cce]   = base.enc_b(va + idx_skip_cce * 4,   lbl_after_cce,  cond=0x8)  # bhi
    insns[idx_skip_ccfxb_preset] = base.enc_b(va + idx_skip_ccfxb_preset * 4, lbl_done, cond=0x9)
    insns[idx_skip_ccfxb] = base.enc_b(va + idx_skip_ccfxb * 4, lbl_done,       cond=0x8)  # bhi
    return struct.pack(f"<{len(insns)}I", *insns)


def build_curve_3ch_ultimate_stub(
    va: int,
    data_film_curves_va: int,
    data_cce_curves_va: int,
    data_ccfxb_curves_va: int,
    film_count: int = 4,
    mono_slot: int | None = None,
) -> bytes:
    """终极 3 通道曲线构建桩（Liveview + Still 共享）：
    1) 生成全 20 款胶片 3x28 基础曲线；
    2) 在非黑白/ACROS 模式下，叠加 CCE 全通道阶调下压与 CCFXB B 通道深蓝压暗（严格钳位 [0, 16383]）。
    """
    insns: list[int] = []
    cur = lambda: va + len(insns) * 4
    emit = insns.append

    emit(0xE92D41F0)                                         # push  {r4, r5, r6, r7, r8, lr}
    emit(0xE1A04000)                                         # mov   r4, r0          ; ctx
    emit(0xE1A05001)                                         # mov   r5, r1          ; buf_3x28
    emit(base.enc_b(cur(), base.XH1_BUILD_CURVE_1CH_VA, link=True))

    # --- Step 1: 4 款自定义胶片曲线 vs 原厂 16 款复制 ---
    emit(enc_ldrb_uimm(3, 4, 0x51))
    emit(0xE3530000)
    idx_dup_1 = len(insns); emit(0)
    emit(enc_ldrb_uimm(3, 4, 0x144))
    emit(0xE3530001)
    idx_dup_2 = len(insns); emit(0)

    emit(enc_ldrb_uimm(3, 4, base.CTX_CUSTOM_SLOT_OFF))
    emit(base.enc_sub_imm8(3, 3, 1))
    emit(base.enc_cmp_imm8(3, film_count - 1))
    idx_dup_3 = len(insns); emit(0)

    # 拷贝 168 B 3通道曲线 (r0 = data_film_curves_va + r3 * 168)
    emit(base.enc_movw(0, data_film_curves_va & 0xFFFF))
    emit(base.enc_movt(0, (data_film_curves_va >> 16) & 0xFFFF))
    emit(0xE0836103)                                         # r6 = r3 * 5
    emit(0xE0866203)                                         # r6 = r3 * 21
    emit(0xE0800186)                                         # r0 += r6 * 8 (r3 * 168)
    emit(0xE1A01005)                                         # mov   r1, r5
    emit(0xE28520A8)                                         # add   r2, r5, #0xa8
    lbl_copy = cur()
    emit(0xE0D030B2)                                         # ldrh  r3, [r0], #2
    emit(0xE0C130B2)                                         # strh  r3, [r1], #2
    emit(0xE1510002)
    emit(base.enc_b(cur(), lbl_copy, cond=0x1))
    idx_to_stage_c = len(insns); emit(0)

    # 原厂 16 款：复制 ch0 到 ch1/ch2
    lbl_dup = cur()
    emit(0xE1A00005)
    emit(0xE2852038)
    lbl_dup_loop = cur()
    emit(0xE1D030B0)                                         # ldrh  r3, [r0]
    emit(base.enc_strh_uimm(3, 0, 0x38))
    emit(base.enc_strh_uimm(3, 0, 0x70))
    emit(0xE2800002)
    emit(0xE1500002)
    emit(base.enc_b(cur(), lbl_dup_loop, cond=0x1))

    # --- Step 2: 阶段 C 实时曲线增量（仅正常彩色胶片模式） ---
    lbl_stage_c = cur()
    emit(enc_ldrb_uimm(3, 4, 0x51))
    emit(0xE3530000)
    idx_ret_1 = len(insns); emit(0)
    emit(enc_ldrb_uimm(3, 4, 0x144))
    emit(0xE3530001)
    idx_ret_2 = len(insns); emit(0)
    emit(enc_ldrb_uimm(3, 4, 0x52))                          # preset
    emit(base.enc_sub_imm8(2, 3, 2))
    emit(base.enc_cmp_imm8(2, 1))
    idx_ret_3 = len(insns); emit(0)
    emit(base.enc_sub_imm8(2, 3, 10))
    emit(base.enc_cmp_imm8(2, 3))
    idx_ret_4 = len(insns); emit(0)

    emit(base.enc_movw(7, NVRAM_MAIN_BASE & 0xFFFF))         # r7 = 0x012F3050
    emit(base.enc_movt(7, (NVRAM_MAIN_BASE >> 16) & 0xFFFF))
    emit(base.enc_movw(8, 0x3FFF))                           # r8 = 16383 clamp ceiling

    # --- Step 2a: CCE 全通道 (R/G/B) 28 点有符号增量叠加 ---
    emit(enc_ldrb_uimm(3, 7, CCE_MAIN_OFF))
    emit(base.enc_sub_imm8(3, 3, 1))
    emit(base.enc_cmp_imm8(3, 1))
    idx_skip_cce = len(insns); emit(0)

    emit(base.enc_movw(0, data_cce_curves_va & 0xFFFF))
    emit(base.enc_movt(0, (data_cce_curves_va >> 16) & 0xFFFF))
    emit(0xE3530000)                                         # cmp   r3, #0
    emit(0x12800038)                                         # addne r0, r0, #56 (strong = +56B)
    emit(0xE3A06000)                                         # mov   r6, #0 (byte offset 0..54)
    lbl_cce_cloop = cur()
    emit(0xE19020F6)                                         # ldrsh r2, [r0, r6]    ; delta
    # 对 R (+0x00), G (+0x38), B (+0x70) 逐个叠加并钳位 [0, 16383]
    emit(0xE0851006)                                         # add   r1, r5, r6      ; &R[i]
    for ch_off in (0x00, 0x38, 0x70):
        emit(base.enc_ldrh_uimm(3, 1, ch_off))               # ldrh  r3, [r1, #ch_off]
        emit(0xE0833002)                                     # add   r3, r3, r2
        emit(0xE1C33FC3)                                     # bic   r3, r3, r3, asr #31 (clamp >= 0)
        emit(0xE1530008)                                     # cmp   r3, r8
        emit(0xA1A03008)                                     # movge r3, r8 (clamp <= 16383)
        emit(base.enc_strh_uimm(3, 1, ch_off))
    emit(0xE2866002)                                         # add   r6, r6, #2
    emit(0xE3560038)                                         # cmp   r6, #56
    emit(base.enc_b(cur(), lbl_cce_cloop, cond=0x1))

    # --- Step 2b: CCFXB 仅对 B 通道 (+0x70) 叠加 28 点深蓝明度压暗 ---
    lbl_after_cce = cur()
    if mono_slot is not None:
        # Shared CCE tone is permitted. Even a nonzero custom FX Blue
        # B-only curve must leave the monochrome channels identical.
        emit(enc_ldrb_uimm(3, 4, base.CTX_CUSTOM_SLOT_OFF))
        emit(base.enc_cmp_imm8(3, mono_slot))
        idx_mono_ret = len(insns); emit(0)
    emit(enc_ldrb_uimm(3, 4, base.CTX_PRESET_OFF))
    emit(base.enc_sub_imm8(3, 3, CCFXB_BYPASS_PRESETS[0]))
    emit(base.enc_cmp_imm8(3, len(CCFXB_BYPASS_PRESETS) - 1))
    idx_skip_ccfxb_preset = len(insns); emit(0)

    emit(enc_ldrb_uimm(3, 7, CCFXB_MAIN_OFF))
    emit(base.enc_sub_imm8(3, 3, 1))
    emit(base.enc_cmp_imm8(3, 1))
    idx_skip_ccfxb = len(insns); emit(0)

    emit(base.enc_movw(0, data_ccfxb_curves_va & 0xFFFF))
    emit(base.enc_movt(0, (data_ccfxb_curves_va >> 16) & 0xFFFF))
    emit(0xE3530000)
    emit(0x12800038)                                         # addne r0, r0, #56
    emit(0xE2851070)                                         # add   r1, r5, #0x70   ; &B[0]
    emit(0xE2816038)                                         # add   r6, r1, #56     ; end
    lbl_ccfxb_cloop = cur()
    emit(0xE0D020F2)                                         # ldrsh r2, [r0], #2
    emit(0xE1D130B0)                                         # ldrh  r3, [r1]
    emit(0xE0833002)                                         # add   r3, r3, r2
    emit(0xE1C33FC3)                                         # bic   r3, r3, r3, asr #31
    emit(0xE1530008)                                         # cmp   r3, r8
    emit(0xA1A03008)                                         # movge r3, r8
    emit(0xE0C130B2)                                         # strh  r3, [r1], #2
    emit(0xE1510006)                                         # cmp   r1, r6
    emit(base.enc_b(cur(), lbl_ccfxb_cloop, cond=0x1))

    lbl_ret = cur()
    emit(0xE8BD81F0)                                         # pop   {r4, r5, r6, r7, r8, pc}

    insns[idx_dup_1]      = base.enc_b(va + idx_dup_1 * 4,      lbl_dup,       cond=0x0)
    insns[idx_dup_2]      = base.enc_b(va + idx_dup_2 * 4,      lbl_dup,       cond=0x0)
    insns[idx_dup_3]      = base.enc_b(va + idx_dup_3 * 4,      lbl_dup,       cond=0x8)
    insns[idx_to_stage_c] = base.enc_b(va + idx_to_stage_c * 4, lbl_stage_c,   cond=0xE)
    if mono_slot is not None:
        insns[idx_mono_ret] = base.enc_b(va + idx_mono_ret * 4, lbl_ret, cond=0)
    insns[idx_ret_1]      = base.enc_b(va + idx_ret_1 * 4,      lbl_ret,       cond=0x0)
    insns[idx_ret_2]      = base.enc_b(va + idx_ret_2 * 4,      lbl_ret,       cond=0x0)
    insns[idx_ret_3]      = base.enc_b(va + idx_ret_3 * 4,      lbl_ret,       cond=0x9)
    insns[idx_ret_4]      = base.enc_b(va + idx_ret_4 * 4,      lbl_ret,       cond=0x9)
    insns[idx_skip_cce]   = base.enc_b(va + idx_skip_cce * 4,   lbl_after_cce, cond=0x8)
    insns[idx_skip_ccfxb_preset] = base.enc_b(va + idx_skip_ccfxb_preset * 4, lbl_ret, cond=0x9)
    insns[idx_skip_ccfxb] = base.enc_b(va + idx_skip_ccfxb * 4, lbl_ret,       cond=0x8)
    return struct.pack(f"<{len(insns)}I", *insns)


def build_still_copy_3ch_to_target(va: int, build_curve_target_va: int) -> bytes:
    """Still 三通道曲线拷贝桩，指向新的终极 build_curve_3ch_ultimate_stub。"""
    insns: list[int] = []
    cur = lambda: va + len(insns) * 4
    emit = insns.append

    emit(0xE92D4810)  # push {r4, fp, lr}
    emit(0xE28DB008)  # add  fp, sp, #8
    emit(0xE24DD0B4)  # sub  sp, sp, #0xb4
    emit(0xE1A04001)  # mov  r4, r1
    emit(0xE24B10B4)  # sub  r1, fp, #0xb4
    emit(0xE24B20B6)  # sub  r2, fp, #0xb6
    emit(0xE24B30B8)  # sub  r3, fp, #0xb8
    emit(base.enc_b(cur(), build_curve_target_va, link=True))

    emit(0xE24B30B4)
    emit(0xE1A02004)
    emit(0xE24BC07C)
    lbl_loop = cur()
    emit(base.enc_ldrh_uimm(1, 3, 0x00)); emit(base.enc_strh_uimm(1, 2, 0x4A))
    emit(base.enc_ldrh_uimm(1, 3, 0x02)); emit(base.enc_strh_uimm(1, 2, 0x4C))
    emit(base.enc_ldrh_uimm(0, 3, 0x38)); emit(base.enc_strh_uimm(0, 2, 0x86))
    emit(base.enc_ldrh_uimm(0, 3, 0x3A)); emit(base.enc_strh_uimm(0, 2, 0x88))
    emit(base.enc_ldrh_uimm(0, 3, 0x70)); emit(base.enc_strh_uimm(0, 2, 0xC2))
    emit(base.enc_ldrh_uimm(0, 3, 0x72)); emit(base.enc_strh_uimm(0, 2, 0xC4))
    emit(0xE2833004); emit(0xE2822004); emit(0xE153000C)
    emit(base.enc_b(cur(), lbl_loop, cond=0x1))

    emit(0xE15B2BB8); emit(0xE1C428B2)
    emit(0xE15B3BB6); emit(0xE1C438B4)
    emit(0xE1C42BBE); emit(0xE1C43CB0)
    emit(0xE1C42FBA); emit(0xE1C43FBC)
    emit(0xE24BD008); emit(0xE8BD8810)
    return struct.pack(f"<{len(insns)}I", *insns)


# ---------------------------------------------------------------------------
# 6B. 阶段 A（及阶段 B 共享）官方风 80x48 Q 菜单矢量文本 GVFF 生成器 & seg1 半档钩子
# ---------------------------------------------------------------------------
def _glyph_polys(ch: str) -> list[list[tuple[float, float]]]:
    """返回归一化 [0,1]x[0,1] (y=0 底部, y=1 顶部) 的清晰粗体矢量字形多边形（含内外洞）。"""
    if ch == "+":
        return [[
            (0.40, 0.14), (0.60, 0.14), (0.60, 0.40), (0.90, 0.40), (0.90, 0.60), (0.60, 0.60),
            (0.60, 0.86), (0.40, 0.86), (0.40, 0.60), (0.10, 0.60), (0.10, 0.40), (0.40, 0.40),
        ]]
    if ch == "-":
        return [[(0.10, 0.40), (0.90, 0.40), (0.90, 0.60), (0.10, 0.60)]]
    if ch == ".":
        return [[(0.22, 0.00), (0.78, 0.00), (0.78, 0.22), (0.22, 0.22)]]
    if ch == "0":
        outer = [
            (0.20, 0.00), (0.80, 0.00), (0.96, 0.14), (1.00, 0.30), (1.00, 0.70), (0.96, 0.86), (0.80, 1.00),
            (0.20, 1.00), (0.04, 0.86), (0.00, 0.70), (0.00, 0.30), (0.04, 0.14),
        ]
        hole = [
            (0.28, 0.18), (0.72, 0.18), (0.76, 0.28), (0.76, 0.72), (0.72, 0.82),
            (0.28, 0.82), (0.24, 0.72), (0.24, 0.28),
        ]
        return [outer, hole]
    if ch == "1":
        return [[
            (0.18, 0.00), (0.88, 0.00), (0.88, 0.17), (0.66, 0.17), (0.66, 1.00),
            (0.44, 1.00), (0.18, 0.82), (0.18, 0.64), (0.42, 0.78), (0.42, 0.17), (0.18, 0.17),
        ]]
    if ch == "2":
        return [[
            (0.02, 0.00), (0.98, 0.00), (0.98, 0.19), (0.34, 0.19), (0.82, 0.54), (0.96, 0.68),
            (0.98, 0.80), (0.90, 0.94), (0.72, 1.00), (0.28, 1.00), (0.08, 0.92), (0.02, 0.74),
            (0.25, 0.74), (0.31, 0.82), (0.66, 0.82), (0.74, 0.75), (0.70, 0.64), (0.02, 0.17),
        ]]
    if ch == "3":
        return [[
            (0.06, 0.24), (0.28, 0.24), (0.34, 0.17), (0.68, 0.17), (0.75, 0.25), (0.75, 0.37),
            (0.66, 0.44), (0.38, 0.44), (0.38, 0.60), (0.65, 0.60), (0.73, 0.67), (0.73, 0.77),
            (0.66, 0.83), (0.34, 0.83), (0.28, 0.76), (0.06, 0.76), (0.14, 0.93), (0.32, 1.00),
            (0.72, 1.00), (0.92, 0.91), (0.97, 0.75), (0.93, 0.60), (0.80, 0.52), (0.95, 0.42),
            (0.99, 0.26), (0.92, 0.09), (0.72, 0.00), (0.28, 0.00), (0.10, 0.09),
        ]]
    if ch == "5":
        return [[
            (0.04, 0.24), (0.27, 0.24), (0.33, 0.17), (0.67, 0.17), (0.74, 0.26), (0.74, 0.43),
            (0.66, 0.50), (0.30, 0.50), (0.08, 0.45), (0.14, 1.00), (0.92, 1.00), (0.92, 0.82),
            (0.34, 0.82), (0.32, 0.64), (0.72, 0.66), (0.93, 0.56), (0.98, 0.36), (0.93, 0.14),
            (0.74, 0.00), (0.28, 0.00), (0.10, 0.10),
        ]]
    if ch == "W":
        return [[
            (0.00, 1.00), (0.20, 1.00), (0.31, 0.34), (0.43, 0.84), (0.57, 0.84), (0.69, 0.34),
            (0.80, 1.00), (1.00, 1.00), (0.82, 0.00), (0.61, 0.00), (0.50, 0.48), (0.39, 0.00), (0.18, 0.00),
        ]]
    if ch == "A":
        return base._letter_polys("A")
    raise ValueError(f"不支持的 Q 菜单矢量字符: {ch!r}")


def _parse_gvff_at(buf: bytes | bytearray, ptr: int) -> dict:
    """从固件缓冲区指定偏移解析完整 GVFF 矢量对象。"""
    hdr_size, n_paths, n_paints = struct.unpack_from("<3I", buf, ptr + 0x10)
    pos = ptr + hdr_size + n_paints * 36
    for _ in range(n_paths):
        n_cmds, coord_bytes = struct.unpack_from("<2I", buf, pos + 44)
        pos += 52 + ((n_cmds + 4) & ~3) + coord_bytes
    return base.parse_gvff(bytes(buf[ptr:pos]))


def _extract_stock_tone_glyphs(buf: bytearray, gfx_dat: Path) -> tuple[dict, dict[str, tuple[list[int], list[float], float, float, float, float]]]:
    """从 X-H1 2.15 原厂图标与 GFX 50S 4.52 提取原生富士矢量字形 (+, -, 0, 1, 2, 3, 5, .)。"""
    MAIN_ICO_TBL = 0x00369688
    ARG_CNT = {0: 0, 2: 2, 4: 2, 6: 1, 8: 1, 10: 4, 12: 6}

    def get_xh1_gvff(idx: int) -> dict:
        w, h, _fl, ptr = struct.unpack_from("<HHII", buf, MAIN_ICO_TBL + idx * 12)
        if (w, h) != (80, 48) or buf[ptr : ptr + 4] != b"GVFF":
            raise ValueError(f"原厂 Q 菜单色调图标 0x{idx:x} 校验失败")
        return _parse_gvff_at(buf, ptr)

    def split_subpaths(cmds: list[int], coords: list[float]) -> list[tuple[list[int], list[float]]]:
        subs, cur_c, cur_xy, ci = [], [], [], 0
        for cmd in cmds:
            n = ARG_CNT[cmd]
            args = coords[ci : ci + n]
            ci += n
            if cmd == 2 and cur_c:
                subs.append((cur_c, cur_xy))
                cur_c, cur_xy = [], []
            cur_c.append(cmd)
            cur_xy.extend(args)
        if cur_c:
            subs.append((cur_c, cur_xy))
        if ci != len(coords):
            raise ValueError("GVFF 子路径解析坐标长度异常")
        return subs

    def make_glyph(cmds: list[int], coords: list[float]) -> tuple[list[int], list[float], float, float, float, float]:
        xs, ys = coords[0::2], coords[1::2]
        return (list(cmds), list(coords), min(xs), max(xs), min(ys), max(ys))

    g_p4 = get_xh1_gvff(0x6D2)
    g_p3 = get_xh1_gvff(0x6D3)
    g_p2 = get_xh1_gvff(0x6D4)
    g_p1 = get_xh1_gvff(0x6D5)
    g_0  = get_xh1_gvff(0x6D6)
    g_m1 = get_xh1_gvff(0x6D7)

    # 从 GFX 50S 4.52 提取同坐标系 (-40, -12, 40, -60) 原生矢量数字 '5'
    gfx_inv = gfx_dat.read_bytes().translate(bytes(range(255, -1, -1)))
    pat = struct.pack("<4f", -40.0, -12.0, 40.0, -60.0)
    pos, digit_hits = 0, []
    while True:
        i = gfx_inv.find(pat, pos)
        if i < 0:
            break
        if i >= 0x28 and gfx_inv[i - 0x28 : i - 0x24] == b"GVFF":
            g_cand = _parse_gvff_at(gfx_inv, i - 0x28)
            if len(g_cand["paths"]) == 2:
                xs = g_cand["paths"][1]["coords"][0::2]
                if xs and min(xs) >= 21.0 and max(xs) <= 39.0:
                    digit_hits.append(g_cand)
                    if len(digit_hits) == 6:
                        break
        pos = i + 4
    if len(digit_hits) < 6 or len(digit_hits[5]["paths"][1]["cmds"]) != 15:
        raise ValueError("未在 GXUP0001.DAT 中找到原生富士数字 '5' GVFF 图标")
    g_5 = digit_hits[5]

    minus_sub = split_subpaths(g_m1["paths"][1]["cmds"], g_m1["paths"][1]["coords"])[0]
    minus_cmds = list(minus_sub[0]) + ([0] if minus_sub[0][-1] != 0 else [])
    # 小数点方块与原厂 +/- 保持相同负绕向，兼容 VG_NON_ZERO (0x1901)
    dot_cmds = [2, 4, 4, 4, 0]
    dot_xy = [0.0, 0.0, 0.0, 4.0, 4.0, 4.0, 4.0, 0.0]

    glyphs = {
        "+": make_glyph(g_p4["paths"][1]["cmds"], g_p4["paths"][1]["coords"]),
        "-": make_glyph(minus_cmds, minus_sub[1]),
        "0": make_glyph(g_0["paths"][1]["cmds"], g_0["paths"][1]["coords"]),
        "1": make_glyph(g_p1["paths"][2]["cmds"], g_p1["paths"][2]["coords"]),
        "2": make_glyph(g_p2["paths"][2]["cmds"], g_p2["paths"][2]["coords"]),
        "3": make_glyph(g_p3["paths"][2]["cmds"], g_p3["paths"][2]["coords"]),
        "5": make_glyph(g_5["paths"][1]["cmds"], g_5["paths"][1]["coords"]),
        ".": make_glyph(dot_cmds, dot_xy),
    }
    return g_p4, glyphs


def build_qmenu_half_tone_gvff(
    g_tmpl: dict,
    glyphs: dict[str, tuple[list[int], list[float], float, float, float, float]],
    text: str,
) -> dict:
    """以原厂 0x6D2 (+4) 80x48 GVFF 为容器，复用原生富士矢量字形合成右半栏零重叠半档图标。"""
    g = {
        "hdr": bytearray(g_tmpl["hdr"]),
        "paints": [{"raw": bytes(p["raw"])} for p in g_tmpl["paints"]],
        "paths": [dict(g_tmpl["paths"][0])],  # 保留原厂透明锚框 [-40..40, -60..-12]
    }
    sy = 0.78
    y_bot = -36.0 - 16.0 * sy
    sx_digit = 0.62
    widths: dict[str, float] = {}
    for ch in text:
        _, _, x0, x1, _y0, _y1 = glyphs[ch]
        if ch in "+-":
            widths[ch] = 8.2
        elif ch == ".":
            widths[ch] = 2.8
        elif ch == "1":
            widths[ch] = 6.2
        else:
            widths[ch] = (x1 - x0) * sx_digit
    gap = 1.2
    total_w = sum(widths[c] for c in text) + gap * (len(text) - 1)
    # 右对齐到 x=38.8，严格避开左半栏 H/S 徽标 [-39..-1] 并留出清晰呼吸间距
    x_cur = 38.8 - total_w
    all_cmds: list[int] = []
    all_xy: list[float] = []
    for ch in text:
        cmds, coords, x0, x1, y0, y1 = glyphs[ch]
        w = widths[ch]
        sx = w / (x1 - x0)
        if ch in "+-":
            h_new = (y1 - y0) * (0.62 if ch == "+" else 0.78)
            sy_c = h_new / (y1 - y0)
            yb = -36.0 - h_new * 0.5
        elif ch == ".":
            h_new = 3.6
            sy_c = h_new / (y1 - y0)
            yb = y_bot
        else:
            sy_c = sy
            yb = y_bot
        all_cmds.extend(cmds)
        for i in range(0, len(coords), 2):
            all_xy.append(x_cur + (coords[i] - x0) * sx)
            all_xy.append(yb + (coords[i + 1] - y0) * sy_c)
        x_cur += w + gap

    fg = dict(g_tmpl["paths"][2])
    fg["hdr"] = bytearray(fg["hdr"])
    fg["cmds"] = all_cmds
    fg["coords"] = all_xy
    g["paths"].append(fg)
    payload = base.encode_gvff(g)
    assert base.encode_gvff(base.parse_gvff(payload)) == payload
    return {"kind": f"Q_{text}", "w": 80, "h": 48, "flags": 1, "payload": payload}


def build_qmenu_text_gvff(qmenu_template_ic: dict, text: str) -> dict:
    """以官方 80x48 QMENU GVFF 为安全容器，合成纯白前景粗体矢量数字/标签图标（双绕向合规）。"""
    g = base.parse_gvff(qmenu_template_ic["payload"])
    # QMENU 模板 (80x48): path[2] 是纯白前景文字层 (坐标系 x in [0..80], y in [-48..0])
    # 仅保留 1 条纯白填充路径（删除胶片筒背景 path[0]/path[1]），让图标直接浮在 Q 菜单半透明格子上！
    white_path = dict(g["paths"][2])
    white_path["hdr"] = bytearray(white_path["hdr"])
    struct.pack_into("<I", white_path["hdr"], 0x18, 0x1900)  # VG_EVEN_ODD

    # 计算字符排布（在 80x48 中居中，字高 24px -> y in [-38.0 .. -14.0]）
    char_widths = {"+": 12.5, "-": 12.5, ".": 6.5, "0": 15.0, "1": 14.0, "2": 15.0, "3": 15.0, "5": 15.0, "W": 21.0, "A": 18.0}
    gap = 2.5
    total_w = sum(char_widths[c] for c in text) + gap * max(0, len(text) - 1)
    x_cur = (80.0 - total_w) * 0.5
    y_bot, y_top = -38.0, -14.0

    all_subs = []
    for c in text:
        cw = char_widths[c]
        polys = _glyph_polys(c)
        all_subs.extend(base._map_letter_with_winding(polys, (x_cur, x_cur + cw, y_bot, y_top), outer_sign=1.0))
        x_cur += cw + gap

    white_path["cmds"], white_path["coords"] = base.join_subpaths(all_subs)
    g["paths"] = [white_path]
    payload = base.encode_gvff(g)
    assert base.encode_gvff(base.parse_gvff(payload)) == payload
    return {"kind": f"Q_{text}", "w": 80, "h": 48, "flags": qmenu_template_ic["flags"], "payload": payload}


def build_stage_a_half_step_stubs(start_va: int) -> tuple[bytes, list[tuple[int, int, int, str]]]:
    """生成阶段 A 全部 5 个 seg1 代码桩（全胶片 0.5 档高光/阴影 22 点实时插值 + setter + EXIF ±8）。"""
    insns: list[int] = []
    patches: list[tuple[int, int, int, str]] = []
    cur = lambda: start_va + len(insns) * 4
    emit = insns.append

    # 1. STUB_TONE_CURVE_HALF_STEP (挂接 0x01751164):
    #    原型: void load_22pt_tone_curve(r0=mode, r1=tone_idx, r2=submode, r3=out_22_u16)
    #    若 r1 in 11..16: lo=r1-11 (0..5), hi=lo+1 (1..6), 分别调原厂加载器两次，逐点 (a + b + 1) >> 1！
    t_tone = cur()
    emit(base.enc_sub_imm8(12, 1, 11))                       # sub   ip, r1, #11
    emit(base.enc_cmp_imm8(12, 5))                           # cmp   ip, #5 (unsigned <= 5 => 11..16)
    idx_pass = len(insns); emit(0)                           # bhi   lbl_orig

    # 半档插值路径
    emit(0xE92D41F0)                                         # push  {r4, r5, r6, r7, r8, lr}
    emit(0xE24DD030)                                         # sub   sp, sp, #48 (22*2=44B + 4B对齐)
    emit(0xE1A04000)                                         # mov   r4, r0      ; mode
    emit(0xE1A0500C)                                         # mov   r5, ip      ; lo = r1 - 11 (0..5)
    emit(0xE1A06002)                                         # mov   r6, r2      ; submode
    emit(0xE1A07003)                                         # mov   r7, r3      ; out_22_u16

    # 第 1 次调用原厂: orig(mode, lo, submode, out_22_u16)
    emit(0xE1A01005)                                         # mov   r1, r5
    idx_bl1 = len(insns); emit(0)                            # bl    lbl_orig

    # 第 2 次调用原厂: orig(mode, lo + 1, submode, sp)
    emit(0xE1A00004)                                         # mov   r0, r4
    emit(base.enc_add_imm8(1, 5, 1))                         # add   r1, r5, #1
    emit(0xE1A02006)                                         # mov   r2, r6
    emit(0xE1A0300D)                                         # mov   r3, sp
    idx_bl2 = len(insns); emit(0)                            # bl    lbl_orig

    # 22 点 50/50 实时混合: out[i] = (out[i] + tmp[i] + 1) >> 1
    emit(0xE1A00007)                                         # mov   r0, r7      ; &out[0]
    emit(0xE1A0100D)                                         # mov   r1, sp      ; &tmp[0]
    emit(0xE287202C)                                         # add   r2, r7, #44 ; &out[22]
    lbl_avg = cur()
    emit(0xE1D030B0)                                         # ldrh  r3, [r0]
    emit(0xE0D180B2)                                         # ldrh  r8, [r1], #2
    emit(0xE0833008)                                         # add   r3, r3, r8
    emit(0xE2833001)                                         # add   r3, r3, #1
    emit(0xE1A030A3)                                         # mov   r3, r3, lsr #1
    emit(0xE0C030B2)                                         # strh  r3, [r0], #2
    emit(0xE1500002)                                         # cmp   r0, r2
    emit(base.enc_b(cur(), lbl_avg, cond=0x1))               # bne   lbl_avg

    emit(0xE28DD030)                                         # add   sp, sp, #48
    emit(0xE8BD81F0)                                         # pop   {r4, r5, r6, r7, r8, pc}

    # 原厂入口跳板（整数档 0..8 直通，也被上面两次 BL 复用！）
    lbl_orig = cur()
    emit(0xE92D4878)                                         # push  {r3, r4, r5, r6, fp, lr}
    emit(base.enc_b(cur(), XH1_TONE_CURVE_LOAD_VA + 4, cond=0xE))

    insns[idx_pass] = base.enc_b(start_va + idx_pass * 4, lbl_orig, cond=0x8)  # bhi
    insns[idx_bl1]  = base.enc_b(start_va + idx_bl1 * 4,  lbl_orig, link=True)
    insns[idx_bl2]  = base.enc_b(start_va + idx_bl2 * 4,  lbl_orig, link=True)
    patches.append((XH1_TONE_CURVE_LOAD_VA, 0xE92D4878, t_tone, "StageA tone_curve 0.5-step 50/50 blend"))

    # 2. Highlight setter 放行 11..16 (0x01760FC4: 原 b 0x01761004)
    t_hl_set = cur()
    emit(base.enc_sub_imm8(3, 4, 11))                        # sub   r3, r4, #11
    emit(base.enc_cmp_imm8(3, 5))                            # cmp   r3, #5
    emit(base.enc_b(cur(), 0x01761004, cond=0x8))            # bhi   0x01761004 (原 default=4)
    emit(0xE1A03004)                                         # mov   r3, r4
    emit(base.enc_b(cur(), 0x01761030, cond=0xE))            # b     0x01761030 (strb r3, [r5]; pop)
    patches.append((XH1_HL_SET_DEFAULT_VA, 0xEA00000E, t_hl_set, "StageA HL setter allow 11..16"))

    # 3. Shadow setter 放行 11..16 (0x01761220: 原 b 0x01761260)
    t_sh_set = cur()
    emit(base.enc_sub_imm8(3, 4, 11))
    emit(base.enc_cmp_imm8(3, 5))
    emit(base.enc_b(cur(), 0x01761260, cond=0x8))
    emit(0xE1A03004)
    emit(base.enc_b(cur(), 0x0176128C, cond=0xE))
    patches.append((XH1_SH_SET_DEFAULT_VA, 0xEA00000E, t_sh_set, "StageA SH setter allow 11..16"))

    # 4. Highlight EXIF 0x1041 (0x018B7D90: 原 b 0x018B7DE8): r3 in 11..16 -> ((r3-11)<<4) - 56 -> [r1, #0xd8]
    t_hl_exif = cur()
    emit(base.enc_sub_imm8(2, 3, 11))                        # sub   r2, r3, #11 (0..5)
    emit(base.enc_cmp_imm8(2, 5))                            # cmp   r2, #5
    emit(base.enc_b(cur(), 0x018B7DE8, cond=0x8))            # bhi   0x018b7de8 (原 default=0)
    emit(0xE1A02202)                                         # mov   r2, r2, lsl #4 (0,16,32,48,64,80)
    emit(base.enc_sub_imm8(3, 2, 56))                        # sub   r3, r2, #56 (-56,-40,-24,-8,+8,+24)
    emit(0xE58130D8)                                         # str   r3, [r1, #0xd8]
    emit(base.enc_b(cur(), 0x018B7E24, cond=0xE))            # b     0x018b7e24 (ret)
    patches.append((XH1_HL_EXIF_DEFAULT_VA, 0xEA000014, t_hl_exif, "StageA HL EXIF 0x1041 half-step +-8"))

    # 5. Shadow EXIF 0x1040 (0x018B7E58: 原 b 0x018B7EB0): r3 in 11..16 -> ((r3-11)<<4) - 56 -> [r1, #0xdc]
    t_sh_exif = cur()
    emit(base.enc_sub_imm8(2, 3, 11))
    emit(base.enc_cmp_imm8(2, 5))
    emit(base.enc_b(cur(), 0x018B7EB0, cond=0x8))
    emit(0xE1A02202)
    emit(base.enc_sub_imm8(3, 2, 56))
    emit(0xE58130DC)                                         # str   r3, [r1, #0xdc]
    emit(base.enc_b(cur(), 0x018B7EEC, cond=0xE))
    patches.append((XH1_SH_EXIF_DEFAULT_VA, 0xEA000014, t_sh_exif, "StageA SH EXIF 0x1040 half-step +-8"))

    return struct.pack(f"<{len(insns)}I", *insns), patches


def tone_integer_rounder() -> list[int]:
    """将 r0 中的半档编号 (11..16) 映射为靠近零的整数档。"""
    return [
        0xE3500006,  # cmp   r0, #6
        0x912FFF1E,  # bxls  lr
        0xE240000B,  # sub   r0, r0, #11
        0xE3500004,  # cmp   r0, #4
        0x32800001,  # addlo r0, r0, #1   (11..14 -> 1..4)
        0x312FFF1E,  # bxlo  lr
        0xE3500005,  # cmp   r0, #5       (15, 16 -> 4, 5)
        0x83A00004,  # movhi r0, #4       (其它异常值含旧 9/10 -> 0 档)
        0xE12FFF1E,  # bx    lr
    ]


def build_stock_tone_compat(start_va: int) -> tuple[bytes, list[tuple[int, int, int, str]]]:
    """在照片高光、阴影设置的读写边界兼容旧版已保存的半档。"""
    insns = tone_integer_rounder()
    read_return = 0xE8BD8818  # pop {r3, r4, fp, pc}
    read_stub = start_va + len(insns) * 4
    insns.extend((base.enc_b(read_stub, start_va, link=True), read_return))
    patches = [
        (site, read_return, read_stub, "整数档高光/阴影读取")
        for site in (0x00C0AE04, 0x00C0AE24, 0x00C0AE7C, 0x00C0AE9C)
    ]

    # 原厂 setter 已在 r3 算出当前设置或 C1–C7 槽的写入地址。
    for site, offset in ((0x00BE0424, 4), (0x00BE0500, 0x2A7),
                         (0x00BE06E0, 5), (0x00BE07BC, 0x2A9)):
        stub = start_va + len(insns) * 4
        insns.extend((
            0xE1A00004,                                    # mov  r0, r4
            base.enc_b(stub + 4, start_va, link=True),
            0xE5C30000 | offset,                           # strb r0, [r3, #offset]
            base.enc_b(stub + 12, SEG0_NVRAM_W_TAIL),
        ))
        patches.append((site, 0xE5C34000 | offset, stub, "整数档高光/阴影写入"))

    return struct.pack(f"<{len(insns)}I", *insns), patches


def build_q_tone_integer_stubs(start_va: int) -> tuple[bytes, list[tuple[int, int, int, str]]]:
    """仅在照片 Q 菜单查询图标或光标时使用整数档编号。"""
    insns = tone_integer_rounder()
    patches: list[tuple[int, int, int, str]] = []

    def current_va() -> int:
        return start_va + len(insns) * 4

    def finish_hook(site: int, original: int, entry: int, skip_branches: tuple[int, ...], desc: str) -> None:
        resume = current_va()
        for index in skip_branches:
            insns[index] = base.enc_b(start_va + index * 4, resume, cond=0x1)
        insns.extend((original, base.enc_b(resume + 4, site + 4)))
        patches.append((site, original, entry, desc))

    display_entry = current_va()
    insns.append(base.enc_cmp_imm8(0, 3))  # 照片 Q 菜单的页面编号
    skip_page = len(insns)
    insns.extend((
        0,  # bne 原厂入口
        base.enc_movw(12, HL_ITEM_ID),
        0xE151000C,  # cmp r1, ip
        base.enc_movw(12, SH_ITEM_ID, cond=0x1),
        0x1151000C,  # cmpne r1, ip
    ))
    skip_item = len(insns)
    insns.extend((
        0,            # bne 原厂入口
        0xE92D4001,  # push {r0, lr}
        0xE1A00002,  # mov r0, r2
    ))
    insns.append(base.enc_b(current_va(), start_va, link=True))
    insns.extend((
        0xE1A02000,  # mov r2, r0
        0xE8BD4001,  # pop {r0, lr}
    ))
    finish_hook(0x0157AA80, 0xE92D4FF0, display_entry, (skip_page, skip_item), "Q 高光/阴影图标")

    row_entry = current_va()
    insns.extend((
        base.enc_movw(12, HL_Q_NODE_VA & 0xFFFF),
        base.enc_movt(12, HL_Q_NODE_VA >> 16),
        0xE151000C,  # cmp r1, ip
        base.enc_movw(12, SH_Q_NODE_VA & 0xFFFF, cond=0x1),
        base.enc_movt(12, SH_Q_NODE_VA >> 16, cond=0x1),
        0x1151000C,  # cmpne r1, ip
    ))
    skip_node = len(insns)
    insns.extend((0, 0xE92D4008))  # bne 原厂入口 / push {r3, lr}
    insns.append(base.enc_b(current_va(), start_va, link=True))
    insns.append(0xE8BD4008)  # pop {r3, lr}
    finish_hook(0x0157EDFC, 0xE92D0BF0, row_entry, (skip_node,), "Q 高光/阴影光标")

    return struct.pack(f"<{len(insns)}I", *insns), patches


# ---------------------------------------------------------------------------
# 6C. 阶段 B 36x36 官方风 WB 小图标生成器 & seg1 AWB WA/AA + EXIF 0x1002 钩子
# ---------------------------------------------------------------------------
def build_wb_small_gvff(buf: bytearray, text: str) -> dict:
    """以原厂 36x36 AUTO 小图标 (0xFF00061D @ 0x003EE678) 为安全载体，合成 36x36 纯白粗体 WA / AA 图标。"""
    p = WB_AUTO_SM_GVFF
    hdr_sz, n_paths, n_paints = struct.unpack_from("<III", buf, p + 0x10)
    pos = p + hdr_sz + n_paints * 36
    for _ in range(n_paths):
        n_cmds, coord_bytes = struct.unpack_from("<II", buf, pos + 44)
        pos += 44 + 8 + ((n_cmds + 4) & ~3) + coord_bytes
    g = base.parse_gvff(bytes(buf[p:pos]))

    # 保留 path[0] 透明定位框 [0..36]x[-36..0]，用 path[1] 纯白画笔绘制 2 字母粗体 (WA / AA)
    frame_path = dict(g["paths"][0])
    white_path = dict(g["paths"][1])
    white_path["hdr"] = bytearray(white_path["hdr"])
    struct.pack_into("<I", white_path["hdr"], 0x18, 0x1900)  # VG_EVEN_ODD

    char_widths = {"W": 15.5, "A": 13.5}
    gap = 2.0
    total_w = sum(char_widths[c] for c in text) + gap * max(0, len(text) - 1)
    x_cur = (36.0 - total_w) * 0.5
    y_bot, y_top = -29.0, -7.0  # 与原厂 AUTO 小图标 y=[-29.5..-8.0] 严格对齐

    all_subs = []
    for c in text:
        cw = char_widths[c]
        polys = _glyph_polys(c)
        all_subs.extend(base._map_letter_with_winding(polys, (x_cur, x_cur + cw, y_bot, y_top), outer_sign=1.0))
        x_cur += cw + gap

    white_path["cmds"], white_path["coords"] = base.join_subpaths(all_subs)
    g["paths"] = [frame_path, white_path]
    payload = base.encode_gvff(g)
    assert base.encode_gvff(base.parse_gvff(payload)) == payload
    return {"kind": f"SM_{text}", "w": 36, "h": 36, "flags": 1, "payload": payload}


def build_stage_b_awb_stubs(start_va: int, params_va: int, imaging_test: bool = False) -> tuple[bytes, list[tuple[int, int, int, str]]]:
    """生成阶段 B 的 AWB、EXIF 与拍照菜单身份代码桩。"""
    insns: list[int] = []
    patches: list[tuple[int, int, int, str]] = []
    cur = lambda: start_va + len(insns) * 4
    emit = insns.append

    # 1. Scale the copy sent to still development. The estimator, per-camera
    # calibration and both gain caches complete before this handoff. Leave
    # them native so cached and freshly measured gains are adjusted once.
    t_awb = cur()
    # Imaging test also saves r7 (preview-only write pointer) and r10 (mode tag).
    saved_still = 0x57BF if imaging_test else 0x533F
    saved_preview = 0x57FF if imaging_test else 0x537F
    emit(0xE92D0000 | saved_still)
    skip: list[tuple[int, int]] = []

    def skip_if(cond: int) -> None:
        skip.append((len(insns), cond))
        emit(0)

    emit(enc_ldrb_uimm(1, 4, 0x363))                         # capture record's native WB mode
    emit(base.enc_cmp_imm8(1, 0))
    skip_if(0x1)
    emit(enc_ldrb_uimm(1, 4, 0x350))                         # same still record kinds as native AUTO cache
    emit(base.enc_cmp_imm8(1, 1))
    emit(0x13C11002)                                         # bicne r1, r1, #2
    emit(0x13510004)                                         # cmpne r1, #4 (kinds 4 and 6)
    skip_if(0x1)
    emit(enc_ldrb_uimm(1, 4, 0x28))
    emit(base.enc_sub_imm8(1, 1, 7))
    emit(base.enc_cmp_imm8(1, 1))
    skip_if(0x9)                                            # special record classes 7/8

    # 0x01866794 saves the primary pre-shift measurement at +296c. A change
    # of the recalculation flag or record variant alone must not select a
    # different warmth. Fall back to the AUTO copy only if R/B are missing.
    emit(base.enc_movw(0, 0x296C))
    emit(0xE0840000)                                         # add r0, r4, r0
    emit(base.enc_ldrh_uimm(1, 0, 2))
    emit(base.enc_ldrh_uimm(2, 0, 4))
    emit(base.enc_cmp_imm8(1, 0))
    emit(0x13520000)                                         # cmpne r2, #0
    emit(base.enc_movw(1, 0x0CAE, cond=0x0))
    emit(0x00840001)                                         # addeq r0, r4, r1
    emit(0xE1A04000)                                         # mov r4, r0
    if imaging_test:
        emit(0xE3A07000)                                     # still path is read-only
    still_call = len(insns)
    emit(0)
    done = cur()
    emit(0xE8BD0000 | saved_still)
    emit(0xE3500000)                                         # displaced cmp r0, #0
    emit(base.enc_b(cur(), XH1_STILL_WB_HOOK_VA + 4))
    for index, cond in skip:
        insns[index] = base.enc_b(start_va + index * 4, done, cond=cond)
    skip.clear()
    patches.append((XH1_STILL_WB_HOOK_VA, 0xE3500000, t_awb, "StageB still WB output priority"))

    # 0x01906214 and 0x019068b4 each pass a fresh, calibrated RGB triple.
    # Adjust only the output copy at +aa/ac/ae, never the live meter/cache.
    t_preview = cur()
    emit(0xE1C03ABE)                                         # displaced strh r3, [r0, #0xae]
    emit(0xE92D0000 | saved_preview)                         # also save r6 (setter pushed fp)
    emit(0xE10F6000)                                         # mrs r6, apsr
    emit(base.enc_add_imm8(5, 0, 0xA8))
    emit(base.enc_movw(4, XH1_PREVIEW_GRB_VA & 0xFFFF))
    emit(base.enc_movt(4, XH1_PREVIEW_GRB_VA >> 16))
    if imaging_test:
        emit(base.enc_movw(7, WB_SNAPSHOT & 0xffff))
        emit(base.enc_movt(7, WB_SNAPSHOT >> 16))
    preview_call = len(insns)
    emit(0)
    emit(0xE128F006)                                         # msr apsr_nzcvq, r6
    emit(0xE8BD0000 | saved_preview)
    emit(base.enc_b(cur(), XH1_PREVIEW_WB_HOOK_VA + 4))
    patches.append((XH1_PREVIEW_WB_HOOK_VA, 0xE1C03ABE, t_preview, "StageB live WB output priority"))

    # Shared priority function. r4 = unshifted GRB, r5+2 = calibrated RGB.
    for index in (still_call, preview_call):
        insns[index] = base.enc_b(start_va + index * 4, cur(), link=True)
    emit(base.enc_movw(2, 0x0BA8))
    emit(base.enc_movt(2, 0x0130))
    emit(enc_ldrb_uimm(1, 2, 0))
    emit(base.enc_sub_imm8(1, 1, 0x21))
    emit(base.enc_cmp_imm8(1, 3))                            # ordinary P/S/A/M
    skip_if(0x8)
    if imaging_test:
        emit(0xE1A0AA01)                                     # r10 = mode index << 20
        emit(0xE38AA4A5)                                     # tag prefix 0xA5
    emit(enc_ldrb_uimm(1, 2, 0x56))                         # current native WB mode
    emit(base.enc_cmp_imm8(1, 0))
    skip_if(0x1)
    emit(base.enc_movw(1, NVRAM_MAIN_BASE & 0xFFFF))
    emit(base.enc_movt(1, NVRAM_MAIN_BASE >> 16))
    emit(enc_ldrb_uimm(1, 1, WB_MAIN_OFF))
    emit(base.enc_sub_imm8(8, 1, WB_WA_UI_ID))
    emit(base.enc_cmp_imm8(8, 1))
    skip_if(0x8)

    if imaging_test:
        # Idle preview publishes one word. While S1 or S2 is down, the
        # preview and still output may reuse only its *priority strength*.
        # Never cache the native calibrated RGB gains or alter the meter.
        emit(0xE18AA808)                                     # orr r10,r10,r8,lsl #16
        emit(base.enc_movw(9, params_va & 0xffff))
        emit(base.enc_movt(9, params_va >> 16))
        emit(base.enc_movw(0, standby.UI_MODE & 0xffff))
        emit(base.enc_movt(0, standby.UI_MODE >> 16))
        emit(enc_ldrb_uimm(0,0,0))
        emit(base.enc_cmp_imm8(0,3))
        to_record = len(insns); emit(0)
        emit(base.enc_cmp_imm8(7,0))
        emit(0x13A00000)                                     # movne r0,#0
        emit(0x15870000)                                     # strne r0,[r7]
        emit(0xE3A07000)                                     # no latch outside record UI
        to_fresh = len(insns); emit(0)
        insns[to_record] = base.enc_b(start_va+to_record*4,cur(),cond=0)
        emit(base.enc_movw(0, standby.KEY_WORD & 0xffff))
        emit(base.enc_movt(0, standby.KEY_WORD >> 16))
        emit(enc_ldr_uimm(0,0,0))
        emit(0xE3100D06)                                     # tst r0,#0x180
        idle = len(insns); emit(0)
        emit(base.enc_movw(0, WB_SNAPSHOT & 0xffff))
        emit(base.enc_movt(0, WB_SNAPSHOT >> 16))
        emit(enc_ldr_uimm(3,0,0))
        emit(0xE043300A)                                     # sub r3,r3,r10
        emit(0xE3530C01)                                     # only matching tag and t <= 256
        use_snapshot = len(insns); emit(0)
        insns[to_fresh] = base.enc_b(start_va+to_fresh*4,cur())
        insns[idle] = base.enc_b(start_va+idle*4,cur(),cond=0)
        emit(base.enc_ldrh_uimm(0,4,0))                     # G cannot be zero
        emit(base.enc_cmp_imm8(0,0))
        skip_if(0)

    emit(base.enc_ldrh_uimm(1, 4, 2))                        # R
    emit(base.enc_ldrh_uimm(2, 4, 4))                        # B
    emit(base.enc_cmp_imm8(1, 0))
    emit(0x13520000)                                         # cmpne r2, #0
    skip_if(0x0)
    emit(base.enc_movw(9, params_va & 0xFFFF))
    emit(base.enc_movt(9, params_va >> 16))
    emit(enc_ldr_uimm(0, 9, 0))                              # onset_ratio_q8
    emit(enc_mul(12, 1, 0))
    emit(0xE1A03402)                                         # mov r3, r2, lsl #8
    emit(0xE053300C)                                         # subs r3, r3, ip
    if imaging_test:
        # Keep the original curve at G=302. Dividing only after a 64-bit
        # product preserves small warm signals. The shifted numerator
        # is < 2**26, positive and safe for the XPP native SDIV.
        emit(0xD3A03000)                                     # movle r3,#0 (daylight latch is valid)
        emit(enc_ldr_uimm(0,9,4))
        emit(base.enc_movw(1,302))
        emit(enc_mul(0,1,0))
        emit(0xE0821093)                                     # umull r1,r2,r3,r0
        emit(0xE1A01821)                                     # mov r1,r1,lsr #16
        emit(0xE1811802)                                     # orr r1,r1,r2,lsl #16
        emit(base.enc_ldrh_uimm(2,4,0))
        emit(base.enc_cmp_imm8(2,0))                        # meter may have been refreshed
        skip_if(0)
        emit(0xE713F211)                                     # sdiv r3,r1,r2
    else:
        skip_if(0xD)
        emit(0xE3530601)                                     # cmp r3, #0x100000
        emit(0xC3A03601)
        emit(enc_ldr_uimm(0, 9, 4))
        emit(enc_mul(3, 0, 3))
        emit(0xE1A03823)
        emit(base.enc_cmp_imm8(3, 0))
        skip_if(0x0)
    emit(0xE3530C01)
    emit(0x83A03C01)                                         # min(t, 256)
    if imaging_test:
        emit(base.enc_cmp_imm8(7,0))
        emit(0x108A0003)                                     # addne r0,r10,r3
        emit(0x15870000)                                     # strne r0,[r7]
        insns[use_snapshot] = base.enc_b(start_va+use_snapshot*4,cur(),cond=9)
        emit(base.enc_cmp_imm8(3,0))
        emit(0x012FFF1E)                                     # bxeq lr
    emit(base.enc_add_imm8(9, 9, 8))
    emit(0xE0899188)                                         # add r9, r9, r8, lsl #3

    # Keep the calibrated G gain and the rest of the native request intact.
    # This output is R/G/B at +2/+4/+6. The color unit uses 15-bit gains.
    for dst_off, delta_off in ((2, 0), (6, 4)):
        emit(enc_ldr_uimm(0, 9, delta_off))
        emit(0xE3A0C804)                                     # mov ip, #0x40000
        emit(enc_mla(0, 3, 0, 12))                           # scale_q18 = (1 << 18) + t * delta
        emit(base.enc_ldrh_uimm(12, 5, dst_off))
        emit(0xE082109C)                                     # umull r1, r2, ip, r0
        emit(0xE2911802)                                     # adds r1, r1, #0x20000
        emit(0xE2A22000)                                     # adc r2, r2, #0
        emit(0xE1A01921)                                     # mov r1, r1, lsr #18
        emit(0xE1811702)                                     # orr r1, r1, r2, lsl #14
        emit(base.enc_movw(0, 0x7FFF))
        emit(0xE1510000)                                     # cmp r1, r0
        emit(0x81A01000)                                     # movhi r1, r0
        emit(base.enc_strh_uimm(1, 5, dst_off))

    if imaging_test:
        emit(0xE12FFF1E)                                     # success
    done = cur()
    if imaging_test:
        emit(base.enc_cmp_imm8(7,0))
        emit(0x13A00000)                                     # invalidate ineligible preview
        emit(0x15870000)
    emit(0xE12FFF1E)                                         # bx lr
    for index, cond in skip:
        insns[index] = base.enc_b(start_va + index * 4, done, cond=cond)

    # 2. STUB_EXIF_WB_1002 (挂接 0x018B8EE8: 原 b 0x018B8F68):
    #    AUTO 模式下读取 Main NVRAM WB (+0x243): 12 -> 0x0001 (WA), 13 -> 0x0002 (AA), 其余 -> 0x0000 (AUTO)
    t_exif_wb = cur()
    emit(base.enc_movw(3, NVRAM_MAIN_BASE & 0xFFFF))
    emit(base.enc_movt(3, (NVRAM_MAIN_BASE >> 16) & 0xFFFF))
    emit(enc_ldrb_uimm(3, 3, WB_MAIN_OFF))                   # ldrb  r3, [r3, #0x243]
    emit(base.enc_cmp_imm8(3, WB_WA_UI_ID))                  # cmp   r3, #12
    emit(0x03A00001)                                         # moveq r0, #1
    emit(base.enc_b(cur(), 0x018B8F74, cond=0x0))            # beq   0x018B8F74
    emit(base.enc_cmp_imm8(3, WB_AA_UI_ID))                  # cmp   r3, #13
    emit(0x03A00002)                                         # moveq r0, #2
    emit(base.enc_b(cur(), 0x018B8F74, cond=0x0))            # beq   0x018B8F74
    emit(0xE3A00000)                                         # mov   r0, #0
    emit(base.enc_b(cur(), 0x018B8F74, cond=0xE))            # b     0x018B8F74
    patches.append((XH1_EXIF_WB_DEFAULT_VA, 0xEA00001E, t_exif_wb, "StageB EXIF 0x1002 WA(1)/AA(2)"))

    # Both priority modes intentionally retain native AUTO MODE=0. The native
    # menu getter otherwise reverses that shared MODE to the first AUTO row.
    # Restore only their UI identity in ordinary P/S/A/M; forced AUTO scenes,
    # movie item 0x205 and the existing context 0x2c branch stay native.
    t_wb_ui = cur()
    emit(0xE3500F81)                                         # cmp r0, #0x204 (displaced)
    emit(base.enc_b(cur(), XH1_WB_UI_HOOK_VA + 4, cond=0x1)) # bne native, with cmp flags intact
    emit(base.enc_movw(3, 0x0BA8))
    emit(base.enc_movt(3, 0x0130))
    emit(enc_ldrb_uimm(1, 3, 0))                            # current photo context
    emit(base.enc_sub_imm8(1, 1, 0x21))
    emit(base.enc_cmp_imm8(1, 3))
    emit(base.enc_b(cur(), 0x01736454, cond=0x8))            # outside P/S/A/M
    emit(enc_ldrb_uimm(1, 3, 0x56))                         # native WB MODE
    emit(base.enc_cmp_imm8(1, 0))
    emit(base.enc_b(cur(), 0x01736454, cond=0x1))            # manual/native WB
    emit(base.enc_movw(3, NVRAM_MAIN_BASE & 0xFFFF))
    emit(base.enc_movt(3, (NVRAM_MAIN_BASE >> 16) & 0xFFFF))
    emit(enc_ldrb_uimm(1, 3, WB_MAIN_OFF))
    emit(base.enc_sub_imm8(2, 1, WB_WA_UI_ID))
    emit(base.enc_cmp_imm8(2, 1))
    emit(base.enc_b(cur(), 0x01736454, cond=0x8))            # other saved values
    emit(0xE1A00001)                                         # mov r0, r1; BKUP=UI 12/13
    emit(base.enc_b(cur(), 0x01736488))                      # native result store and epilogue
    patches.append((XH1_WB_UI_HOOK_VA, 0xE3500F81, t_wb_ui, "StageB P/S/A/M WB menu identity"))

    return struct.pack(f"<{len(insns)}I", *insns), patches


# ---------------------------------------------------------------------------
# 7. 主构建流程
# ---------------------------------------------------------------------------
def load_ultimate_config(path: Path) -> dict:
    """只从项目内固定的配置组合 24 / 28 / 29 款，旧构建的编号和参数保持不变。"""
    data = json.loads(path.read_text(encoding="utf-8"))
    if "extends" not in data:
        return data
    root = Path(__file__).resolve().parent
    if (data.get("extends") == "xh1_ultimate_29.json"
            and data.get("keep_extra") == list(COMPACT_KEYS)
            and not data.keys() - {"extends", "keep_extra", "shadow_delta_14bit"}):
        profile = load_ultimate_config(root / "xh1_ultimate_29.json")
        profile["extra_films"] = {k: profile["extra_films"][k] for k in COMPACT_KEYS}
        # Same increment for all channels at each original knot, preserving
        # neutral BW and the existing EB channel differences. No x resampling.
        if "shadow_delta_14bit" in data:
            shifts = data["shadow_delta_14bit"]
            if not isinstance(shifts, dict) or set(shifts) != {"BW", "EB"}:
                raise ValueError("Expected both BW and EB shadow adjustments")
            for key, film in (("BW", profile["extra_films"]["BW"]), ("EB", profile["films"]["EB"])):
                delta = shifts[key]
                if (not isinstance(delta, list) or len(delta) != 28
                        or any(type(v) is not int or not 0 <= v <= 256 for v in delta)
                        or delta[0] or any(delta[13:])):
                    raise ValueError(f"{key} invalid shadow offsets")
                for channel in film["curves_rgb"]:
                    adjusted = [v + inc for v, inc in zip(channel, delta, strict=True)]
                    if adjusted != sorted(adjusted) or adjusted[-1] > 16383:
                        raise ValueError(f"{key} non-monotone or clipped curve")
                    channel[:] = adjusted
        return profile
    restore_eb = data == {"extends": "xh1_natural_color_experimental.json",
                          "restore_eb_from": "xh1_ultimate_22_experimental.json"}
    if restore_eb:
        data = json.loads((root / data["extends"]).read_text(encoding="utf-8"))
    if (data.get("extends") != "xh1_ultimate_27_ricoh.json"
            or data.keys() - {"extends", "extra_films", "research"}
            or not isinstance(data.get("extra_films"), dict)
            or data["extra_films"].keys() != {"HN"}):
        raise ValueError("Natural Color 配置只允许在 27 档基础上追加 HN")
    base_path = root / "xh1_ultimate_27_ricoh.json"
    profile = json.loads(base_path.read_text(encoding="utf-8"))
    if profile["extra_films"].keys() != set(EXPERIMENTAL_FILM_KEYS):
        raise ValueError("理光 27 档基底不完整")
    profile["extra_films"]["HN"] = data["extra_films"]["HN"]
    if restore_eb:
        # 旧理光配置用 EB 槽保存正片。将正片完整移到新槽，恢复原版 EB。
        original = json.loads((root / "xh1_ultimate_22_experimental.json").read_text(encoding="utf-8"))
        profile["extra_films"]["PF"] = profile["films"]["EB"]
        profile["films"]["EB"] = original["films"]["EB"]
    return profile


def experimental_film_specs(config: dict, use_chinese: bool) -> list[dict]:
    """按 MODE 顺序追加 HN、PF。菜单中最后插入的 PF 紧跟 EB，排在 NF 之前。"""
    if "extra_films" not in config:
        return []
    extras = config["extra_films"]
    if not isinstance(extras, dict) or extras.keys() not in (
        set(COMPACT_KEYS), set(BASE_EXTRA_FILM_KEYS), set(EXPERIMENTAL_FILM_KEYS), set(NATURAL_FILM_KEYS), set(ALL_FILM_KEYS),
    ):
        raise ValueError("extra_films 需要 FC/P4，理光配置另需 NF/RV/RT/RS/BW，可依次追加 HN、PF")
    table = {
        "FC": dict(slot=5, ui=25, mode=23, dev=21, ptp=0x14, after=1,
                   title="FORTE CHROME", zh="高饱和反转片实验风格", en="Vivid reversal film study",
                   letters=("F", "C")),
        "P4": dict(slot=6, ui=26, mode=24, dev=22, ptp=0x15, after=12,
                   title="PORTRA 400", zh="柔和肤色彩负片实验风格", en="Soft colour negative study",
                   letters=("P", "4")),
        "NF": dict(slot=7, ui=28, mode=25, dev=23, ptp=0x16, after=2,
                   title="RICOH NEGATIVE", zh="理光负片，浓郁负片色彩", en="Ricoh negative film",
                   letters=("N", "F")),
        "RV": dict(slot=8, ui=29, mode=26, dev=24, ptp=0x17, after=28,
                   title="RICOH VIVID", zh="理光鲜艳，高饱和通透", en="Ricoh vivid",
                   letters=("R", "V")),
        "RT": dict(slot=9, ui=30, mode=27, dev=25, ptp=0x18, after=29,
                   title="RICOH RETRO", zh="理光复古，浓郁低反差", en="Ricoh retro",
                   letters=("R", "T")),
        "RS": dict(slot=10, ui=31, mode=28, dev=26, ptp=0x19, after=30,
                   title="RICOH STANDARD", zh="理光标准，自然通透", en="Ricoh standard",
                   letters=("R", "S")),
        "BW": dict(slot=11, ui=32, mode=29, dev=27, ptp=0x1A, after=31,
                   title="RICOH B&W", zh="理光黑白，暗部硬朗", en="Ricoh monochrome",
                   letters=("B", "W")),
        "HN": dict(slot=12, ui=33, mode=30, dev=28, ptp=0x1B, after=32,
                   title="HASSELBLAD",
                   zh="哈苏自然色实验版，日光下肤色柔和", en="Natural color daylight test",
                   letters=("H", "N")),
        "PF": dict(slot=13, ui=34, mode=31, dev=29, ptp=0x1C, after=2,
                   title="POSITIVE FILM", zh="理光正片原厂矩阵，红纯蓝深", en="Ricoh positive film",
                   letters=("P", "F")),
    }
    films = []
    if extras.keys() == set(COMPACT_KEYS):
        # Keep external IDs (BW 29, HN 30), densely pack the runtime tables.
        table["BW"].update(slot=7, after=2)
        table["HN"].update(slot=8)
    for key in (k for k in ALL_FILM_KEYS if k in extras):
        spec = extras[key]
        if not isinstance(spec, dict) or not {"matrix_q10", "curves_rgb"} <= spec.keys():
            raise ValueError(f"{key} 缺少 matrix_q10 或 curves_rgb")
        t = table[key]
        films.append({
            "key": key,
            "slot": t["slot"],
            "ui_id": t["ui"],
            "mode_id": t["mode"],
            "bkup_id": t["mode"],
            "dev_id": t["dev"],
            "ptp_id": t["ptp"],
            "insert_after_ui": t["after"],
            "letters": t["letters"],
            "use_official_nc_gvff": False,
            "title": t["title"],
            "comment": t["zh"] if use_chinese else t["en"],
            "matrix_q10": spec["matrix_q10"],
            "curves_rgb": spec["curves_rgb"],
        })
    return films


def patch_ffboot_ultimate(
    ffboot_in: Path,
    gfx_dat: Path,
    ffboot_out: Path,
    use_chinese: bool = True,
    config_override: Path | None = None,
    standby_seconds: int = 0,
    stock_tone: bool = False,
    tone_main_menu_only: bool = False,
    experimental_top_lcd_film: bool = False,
    distinct_effect_help: bool = False,
    experimental_classic_lcd: bool = False,
    classic_lcd_mode: str = "vintage",
    experimental_open_theme: bool = False,
    theme_package: Path | None = None,
    imaging_test: bool = False,
    experimental_xpan: bool = False,
    experimental_af_boost: bool = False,
    ael_wlan_shortcut: bool = False,
    quick_movie_shortcut: bool = False,
    quick_movie_mod_key: str = quick_movie.DEFAULT_MOD_KEY,
) -> dict:
    buf = bytearray(ffboot_in.read_bytes())
    if len(buf) < base.XH1_FFBOOT_MIN_SIZE:
        raise ValueError(f"ffboot.bin 大小不足: {len(buf):,} B")
    if stock_tone and tone_main_menu_only:
        raise ValueError("整数档构建和主菜单半档构建只能选择一项")
    if experimental_top_lcd_film and hashlib.sha256(buf).hexdigest() != top_lcd.STOCK_SHA256:
        raise ValueError("肩屏实验补丁需要校验一致的原版 X-H1 2.15 ffboot.bin")
    if experimental_classic_lcd:
        if hashlib.sha256(buf).hexdigest() != top_lcd_classic.STOCK_SHA256:
            raise ValueError("复古肩屏实验补丁需要校验一致的原版 X-H1 2.15 ffboot.bin")
        if classic_lcd_mode not in top_lcd_classic.CLASSIC_MODES:
            raise ValueError(f"不支持的复古肩屏模式 {classic_lcd_mode}，可选 {top_lcd_classic.CLASSIC_MODES}")
    if (experimental_xpan or experimental_af_boost) and hashlib.sha256(buf).hexdigest() != top_lcd_classic.STOCK_SHA256:
        raise ValueError("XPan / AF 提速补丁需要校验一致的原版 X-H1 2.15 ffboot.bin")
    if ael_wlan_shortcut and hashlib.sha256(buf).hexdigest() != standby.STOCK_FFBOOT_SHA256:
        raise ValueError("实体 AE-L 一键无线补丁需要校验一致的原版 X-H1 2.15 ffboot.bin")
    if quick_movie_shortcut and hashlib.sha256(buf).hexdigest() != standby.STOCK_FFBOOT_SHA256:
        raise ValueError("组合快捷键一键录像补丁需要校验一致的原版 X-H1 2.15 ffboot.bin")
    theme_pkg = None
    theme_data = b""
    if experimental_open_theme:
        if not experimental_classic_lcd or classic_lcd_mode == "diag":
            raise ValueError("开放主题仅支持 experimental_classic_lcd 的 vintage/vintage-always 模式")
        if theme_package is None:
            raise ValueError("开启 --experimental-open-theme 必须提供 --theme-package")
        theme_data = Path(theme_package).read_bytes()
        theme_pkg = open_theme.parse_theme(theme_data)
    if standby_seconds:
        if standby_seconds not in standby.TIMEOUTS:
            raise ValueError(f"拍摄待机时间应为 {standby.TIMEOUTS} 秒")
        if hashlib.sha256(buf).hexdigest() != standby.STOCK_FFBOOT_SHA256:
            raise ValueError("拍摄待机补丁需要校验一致的原版 X-H1 2.15 ffboot.bin")
    half_step_specs = () if stock_tone else HALF_STEP_SPECS

    # 0. 段头与所有黄金空洞全零强校验
    if base.rd_u32(buf, base.XH1_SEG0_BASE + 4) != base.XH1_SEG0_BASE or base.rd_u32(buf, base.XH1_SEG0_BASE + 28) != 0xAAAAFFFF:
        raise ValueError("未找到 X-H1 2.15 seg0 段头")
    if base.rd_u32(buf, base.XH1_SEG1_BASE + 4) != base.XH1_SEG1_BASE or base.rd_u32(buf, base.XH1_SEG1_BASE + 28) != 0xAAAAFFFF:
        raise ValueError("未找到 X-H1 2.15 seg1 段头")
    for cname, s, e in [
        ("GVFF_CAVE",      base.GVFF_CAVE_START, base.GVFF_CAVE_END),
        ("ENTRY2_CAVE",    ENTRY2_CAVE_START,    ENTRY2_CAVE_END),
        ("SEG0_CODE_CAVE", SEG0_CODE_CAVE_START, SEG0_CODE_CAVE_END),
        ("SEG1_HEAD_CAVE", SEG1_HEAD_CAVE_START, SEG1_HEAD_CAVE_END),
        ("SEG1_TAIL_CAVE", base.SEG1_CAVE_START, base.SEG1_CAVE_END),
        ("SEG1_RO_CAVE",   SEG1_RO_CAVE_START,   SEG1_RO_CAVE_END),
    ]:
        if any(buf[s:e]):
            raise ValueError(f"{cname} [{s:#x}..{e:#x}) 非全零，请传入原版未改动 ffboot.bin！")

    # 强校验 NVRAM ROM 默认值全为 0（保证菜单复位与 C1-C7 重置原生归零 OFF）
    if any(buf[0x010C7000 + CCE_MAIN_OFF : 0x010C7000 + CCFXB_MAIN_OFF + 1]):
        raise ValueError("Main NVRAM ROM 默认模板 +0xF20/+0xF21 非零！")
    for slot in range(7):
        if any(buf[presets.DEFAULTS_VA + slot * 0x100 + presets.CCE_OFF : presets.DEFAULTS_VA + slot * 0x100 + presets.CFXB_OFF + 1]):
            raise ValueError(f"C1-C7 ROM 默认模板 slot {slot} 扩展字节非零！")

    # 1. 加载默认配置并应用外部 JSON 覆写
    nc_curves_rgb, nc_template_icons = base.extract_gfx50s_nc_assets(gfx_dat)
    films = base.default_custom_film_specs(nc_curves_rgb, use_chinese=use_chinese)
    stage_c = default_stage_c_config(use_chinese=use_chinese)
    stage_b = default_stage_b_config(use_chinese=use_chinese)
    extra_films = []
    custom_presets = None

    if config_override is not None:
        ov = load_ultimate_config(config_override)
        films_ov = ov.get("films", ov)
        for f in films:
            if f["key"] in films_ov:
                item = films_ov[f["key"]]
                for k in ("title", "comment", "matrix_q10", "curves_rgb"):
                    if k in item:
                        f[k] = item[k]
        if "stage_c" in ov:
            for k in ("cce", "ccfxb"):
                if k in ov["stage_c"]:
                    stage_c[k].update(ov["stage_c"][k])
        if "stage_b" in ov:
            stage_b.update(ov["stage_b"])
        extra_films = experimental_film_specs(ov, use_chinese)
        custom_presets = ov.get("custom_presets")
    films.extend(extra_films)
    compact = tuple(f["key"] for f in extra_films) == COMPACT_KEYS
    mono_slot = None
    if imaging_test:
        if hashlib.sha256(buf).hexdigest() != standby.STOCK_FFBOOT_SHA256:
            raise ValueError("影像测试只接受原版 X-H1 2.15")
        if not standby_seconds or not (compact or len(films) == 13 and [f["key"] for f in films[-3:]] == ["BW", "HN", "PF"]):
            raise ValueError("影像测试需要 24 或 29 款配置和拍摄待机")
        if any(buf[0x01D027A0:0x01D03000]) or WB_SNAPSHOT % 4:
            raise ValueError("SEG1 运行时数据区不匹配")
        bw = next(f for f in films if f["key"] == "BW")
        mono_slot = bw["slot"]
        if (mono_slot != (7 if compact else 11) or bw["matrix_q10"] != bw["matrix_q10"][:3]*3
                or bw["curves_rgb"] != bw["curves_rgb"][:1]*3):
            raise ValueError("RICOH B&W 必须使用三行相同的矩阵与三条相同的曲线")
    ricoh_profile = any(f["key"] == "NF" for f in extra_films)
    separate_pf = any(f["key"] == "PF" for f in extra_films)
    if ricoh_profile and not separate_pf:
        next(film for film in films if film["key"] == "EB")["letters"] = ("P", "F")

    for f in films:
        if len(f["matrix_q10"]) != 9 or any(not (-4096 <= v <= 4095) for v in f["matrix_q10"]):
            raise ValueError(f"{f['key']} 矩阵系数非法")
        if len(f["curves_rgb"]) != 3 or any(len(ch) != 28 for ch in f["curves_rgb"]):
            raise ValueError(f"{f['key']} 曲线维度非法")
    for f in extra_films:
        if any(type(value) is not int for value in f["matrix_q10"]):
            raise ValueError(f"{f['key']} 矩阵需要整数系数")
        if any(type(value) is not int or not 0 <= value <= 16383
               for channel in f["curves_rgb"] for value in channel):
            raise ValueError(f"{f['key']} 曲线需要 0 到 16383 的整数控制点")
        if f["key"] == "HN":
            m = f["matrix_q10"]
            if any(sum(m[i:i+3]) != 1024 for i in (0, 3, 6)):
                raise ValueError("HN 矩阵每行之和应为 1024")
            if any(ch[0] != 0 or ch != sorted(ch) for ch in f["curves_rgb"]):
                raise ValueError("HN 曲线应从 0 单调上升")
    validate_stage_c_config(stage_c)
    validate_stage_b_config(stage_b)

    # 空间分配器：GVFF 尾洞放 20 个胶片 GVFF 图标 + 10 组胶片菜单；Entry 2 尾洞放全局扩展表 + 阶段 C 菜单/能力表
    gvff_cursor = base.GVFF_CAVE_START
    entry2_cursor = ENTRY2_DYN_START
    seg0_cursor = SEG0_CODE_CAVE_START
    seg1_head_cursor = SEG1_HEAD_CAVE_START
    seg1_text_tail_a_cursor = SEG1_TEXT_TAIL_A_START
    seg1_text_tail_cursor = SEG1_TEXT_TAIL_START
    seg1_ro_cursor = SEG1_RO_CAVE_START

    def alloc_gvff(blob: bytes, desc: str) -> int:
        nonlocal gvff_cursor
        va = gvff_cursor
        base.wr_zero_cave(buf, base.GVFF_CAVE_START, base.GVFF_CAVE_END, va, blob, desc)
        gvff_cursor = (gvff_cursor + len(blob) + 3) & ~3
        return va

    def alloc_entry2(blob: bytes, desc: str) -> int:
        nonlocal entry2_cursor
        va = entry2_cursor
        base.wr_zero_cave(buf, ENTRY2_CAVE_START, ENTRY2_CAVE_END, va, blob, desc)
        entry2_cursor = (entry2_cursor + len(blob) + 3) & ~3
        return va

    def alloc_seg0_code(blob: bytes, desc: str) -> int:
        nonlocal seg0_cursor
        va = seg0_cursor
        assert_mmu_exec_range(va, len(blob), desc)
        base.wr_zero_cave(buf, SEG0_CODE_CAVE_START, SEG0_CODE_CAVE_END, va, blob, desc)
        seg0_cursor = (seg0_cursor + len(blob) + 3) & ~3
        return va

    def alloc_seg1_head(blob: bytes, desc: str) -> int:
        nonlocal seg1_head_cursor
        va = seg1_head_cursor
        assert_mmu_exec_range(va, len(blob), desc)
        base.wr_zero_cave(buf, SEG1_HEAD_CAVE_START, SEG1_HEAD_CAVE_END, va, blob, desc)
        seg1_head_cursor = (seg1_head_cursor + len(blob) + 3) & ~3
        return va

    def alloc_seg1_text_tail_a(blob: bytes, desc: str) -> int:
        nonlocal seg1_text_tail_a_cursor
        va = seg1_text_tail_a_cursor
        assert_mmu_exec_range(va, len(blob), desc)
        base.wr_zero_cave(buf, SEG1_TEXT_TAIL_A_START, SEG1_TEXT_TAIL_A_END, va, blob, desc)
        seg1_text_tail_a_cursor = (seg1_text_tail_a_cursor + len(blob) + 3) & ~3
        return va

    def alloc_seg1_text_tail(blob: bytes, desc: str) -> int:
        nonlocal seg1_text_tail_cursor
        va = seg1_text_tail_cursor
        assert_mmu_exec_range(va, len(blob), desc)
        base.wr_zero_cave(buf, SEG1_TEXT_TAIL_START, SEG1_TEXT_TAIL_END, va, blob, desc)
        seg1_text_tail_cursor = (seg1_text_tail_cursor + len(blob) + 3) & ~3
        return va

    def pick_seg1_exec_slot(size: int) -> tuple[str, int]:
        """在已实锤 R|X 的 seg1.text 空洞（head -> tail_a -> tail_b）中按容量选址。"""
        if seg1_head_cursor + size <= SEG1_HEAD_CAVE_END:
            return "seg1_head", seg1_head_cursor
        if seg1_text_tail_a_cursor + size <= SEG1_TEXT_TAIL_A_END:
            return "seg1_text_tail_a", seg1_text_tail_a_cursor
        if seg1_text_tail_cursor + size <= SEG1_TEXT_TAIL_END:
            return "seg1_text_tail_b", seg1_text_tail_cursor
        raise ValueError(
            f"seg1.text 可执行空洞不足（需 {size} B；head 剩 {SEG1_HEAD_CAVE_END - seg1_head_cursor} B，"
            f"tail_a 剩 {SEG1_TEXT_TAIL_A_END - seg1_text_tail_a_cursor} B，"
            f"tail_b 剩 {SEG1_TEXT_TAIL_END - seg1_text_tail_cursor} B）"
        )

    def commit_seg1_exec_slot(slot_name: str, blob: bytes, desc: str) -> int:
        if slot_name == "seg1_head":
            return alloc_seg1_head(blob, desc)
        if slot_name == "seg1_text_tail_a":
            return alloc_seg1_text_tail_a(blob, desc)
        return alloc_seg1_text_tail(blob, desc)

    def alloc_seg1_ro(blob: bytes, desc: str) -> int:
        nonlocal seg1_ro_cursor
        va = seg1_ro_cursor
        base.wr_zero_cave(buf, SEG1_RO_CAVE_START, SEG1_RO_CAVE_END, va, blob, desc)
        seg1_ro_cursor = (seg1_ro_cursor + len(blob) + 3) & ~3
        return va

    # 2. 构建 20 个胶片 GVFF 矢量图标 + 搬迁 ICO_EXT 至 Entry 2 黄金空洞 (0x00781000)
    ico_ext_blob = bytearray(buf[base.OLD_ICO_EXT_VA : base.OLD_ICO_EXT_VA + 12])
    if struct.unpack_from("<II", ico_ext_blob, 0) != (0x00180014, 1):
        raise ValueError("原厂 ICO_EXT 格式异常")

    next_ico_id = 0xFF000BBC
    total_icons = 0
    for f in films:
        ch1, ch2 = f["letters"]
        if compact and f["key"] == "HN":
            icon_set = base.build_cutout_h(nc_template_icons)
        elif ricoh_profile:
            icon_set = base.build_compact_film_gvff_set(nc_template_icons, f["letters"])
        else:
            icon_set = base.build_film_gvff_set(nc_template_icons, ch1, ch2, f["use_official_nc_gvff"])
        f["ico_ids"] = {}
        # 理光配置采用紧凑图标，存入 GVFF 以给 Entry2 的肩屏及主题资源留空间。
        in_entry2 = f["key"] in (*BASE_EXTRA_FILM_KEYS, "PF") or (compact and f["key"] == "BW")
        alloc_icon = alloc_entry2 if in_entry2 else alloc_gvff
        for ic in icon_set:
            va = alloc_icon(ic["payload"], f"{f['key']}_{ic['kind']}")
            wh = (ic["h"] << 16) | ic["w"]
            ico_ext_blob.extend(struct.pack("<III", wh, ic["flags"], va))
            f["ico_ids"][ic["kind"]] = next_ico_id
            next_ico_id += 1
            total_icons += 1

    # 阶段 A: 6 个原生富士字体 80x48 Q 菜单半档矢量数字图标 (+3.5, +2.5, +1.5, +0.5, -0.5, -1.5)
    # 存入 GVFF 尾洞剩余空闲区 (0x0061E860..0x0061FFC0)，避免推高 Entry2 尾址！
    qmenu_tmpl = nc_template_icons[3]  # QMENU 80x48
    half_step_ico_ids: dict[int, int] = {}
    if not tone_main_menu_only:
        stock_tone_tmpl, stock_tone_glyphs = _extract_stock_tone_glyphs(buf, gfx_dat)
        for val_id, _after, label, _dev, _exif in half_step_specs:
            ic = build_qmenu_half_tone_gvff(stock_tone_tmpl, stock_tone_glyphs, label)
            va = alloc_gvff(ic["payload"], f"Q_HALF_{label}")
            wh = (ic["h"] << 16) | ic["w"]
            ico_ext_blob.extend(struct.pack("<III", wh, ic["flags"], va))
            half_step_ico_ids[val_id] = next_ico_id
            next_ico_id += 1
            total_icons += 1

    # 阶段 B: 4 个官方风 WA/AA 矢量图标 (80x48 Q 菜单大图标 + 36x36 菜单/Fn 小图标)
    wb_ico_ids: dict[str, int] = {}
    for key, ic in [
        ("wa_q",  build_qmenu_text_gvff(qmenu_tmpl, "WA")),
        ("aa_q",  build_qmenu_text_gvff(qmenu_tmpl, "AA")),
        ("wa_sm", build_wb_small_gvff(buf, "WA")),
        ("aa_sm", build_wb_small_gvff(buf, "AA")),
    ]:
        va = alloc_entry2(ic["payload"], f"WB_ICO_{key}")
        wh = (ic["h"] << 16) | ic["w"]
        ico_ext_blob.extend(struct.pack("<III", wh, ic["flags"], va))
        wb_ico_ids[key] = next_ico_id
        next_ico_id += 1
        total_icons += 1

    max_ico_id = (next_ico_id - 1) & 0xFFFF
    base.wr_zero_cave(buf, ENTRY2_CAVE_START, NEW_MSG_EXT_VA, NEW_ICO_EXT_VA, bytes(ico_ext_blob), "NEW_ICO_EXT")
    for va in base.ICO_EXT_BASE_REFS:
        base.patch_movw_movt_addr(buf, va, base.OLD_ICO_EXT_VA, NEW_ICO_EXT_VA, "ICO_EXT base")
    for va in base.ICO_EXT_MAX_REFS:
        base.patch_movw_imm_preserve_reg(buf, va, 0x0BBB, max_ico_id, f"ICO_EXT max -> {max_ico_id:#x}")

    # 3. 搬迁 MSG_EXT 至 Entry 2 黄金空洞 (0x00781400)：原 6 条 + 16 胶片 + 4 阶段C + 6 阶段A + 4 阶段B
    msg_ext_blob = bytearray(buf[base.OLD_MSG_EXT_VA : base.OLD_MSG_EXT_VA + 6 * 66])
    eterna_props = struct.unpack_from("<5H", buf, 0x001E0000 + 3481 * 10)
    raw_eterna_props = struct.unpack_from("<5H", buf, 0x001E0000 + 3827 * 10)
    grain_title_props = struct.unpack_from("<5H", buf, 0x001E0000 + 0x5A6 * 10)
    grain_desc_props = struct.unpack_from("<5H", buf, 0x001E0000 + 0x5A7 * 10)
    hl_val_props = struct.unpack_from("<5H", buf, 0x001E0000 + 0x618 * 10)
    wb_title_props = struct.unpack_from("<5H", buf, 0x001E0000 + 0x6CE * 10)
    wb_desc_props = struct.unpack_from("<5H", buf, 0x001E0000 + 0x4DC * 10)

    next_msg_id = 0x0F7B

    def add_msg(text: str, props: tuple[int, int, int, int, int]) -> int:
        nonlocal next_msg_id
        mid = next_msg_id
        next_msg_id += 1
        msg_ext_blob.extend(base.build_msg_ext_entry(text, props))
        return mid

    for f in films:
        # 29 款全功能构建的 80 条文案超过 77 条上限。包围与主菜单的名称和属性完全相同。
        title_id = add_msg(f["title"], eterna_props)
        f["msg_ids"] = {
            "VALM":    title_id,
            "COMMENT": add_msg(f["comment"], eterna_props),
            "BKT":     title_id if separate_pf else add_msg(f["title"], eterna_props),
            "RAW":     add_msg(f["title"],   raw_eterna_props),
        }

    # 阶段 C 菜单标题与帮助说明（4 条）
    msg_cce_title   = add_msg(stage_c["cce"]["title"],     grain_title_props)
    msg_cce_desc    = add_msg(stage_c["cce"]["comment"],   grain_desc_props)
    msg_ccfxb_title = add_msg(stage_c["ccfxb"]["title"],   grain_title_props)
    msg_ccfxb_desc  = add_msg(stage_c["ccfxb"]["comment"], grain_desc_props)

    # 阶段 A 半档高光/阴影数字文案（6 条，高光与阴影菜单共用）
    half_step_msg_ids: dict[int, int] = {}
    for val_id, _after, label, _dev, _exif in half_step_specs:
        half_step_msg_ids[val_id] = add_msg(label, hl_val_props)

    # 阶段 B 双优先自动白平衡标题与说明（4 条）
    msg_wa_title = add_msg(stage_b["wa_title"],   wb_title_props)
    msg_wa_desc  = add_msg(stage_b["wa_comment"], wb_desc_props)
    msg_aa_title = add_msg(stage_b["aa_title"],   wb_title_props)
    msg_aa_desc  = add_msg(stage_b["aa_comment"], wb_desc_props)

    # Append only when requested: existing IDs and default binary stay intact.
    effect_help = {"cce": (msg_cce_desc,) * 3, "ccfxb": (msg_ccfxb_desc,) * 3}
    if distinct_effect_help:
        help_text = {
            "cce": ("略微加深高饱和色阶调", "关闭色彩效果") if use_chinese
                   else ("Mild color gradation", "Disable Color Chrome"),
            "ccfxb": ("略微加深蓝色阶调", "关闭蓝色增强") if use_chinese
                     else ("Mild blue enhancement", "Disable blue enhancement"),
        }
        for key, strong in (("cce", msg_cce_desc), ("ccfxb", msg_ccfxb_desc)):
            effect_help[key] = (strong, *(add_msg(text, grain_desc_props) for text in help_text[key]))

    # Stage S3 复古胶卷肩屏原生开关菜单文案（仅启用 vintage 模式时追加，关闭时基线逐字节不变）
    classic_lcd_menu_switch = bool(experimental_classic_lcd and classic_lcd_mode == "vintage")
    classic_lcd_msg_ids: dict[str, int] = {}
    if classic_lcd_menu_switch:
        sub_bg_title_props = struct.unpack_from("<5H", buf, 0x001E0000 + 0x0E60 * 10)
        sub_bg_opt_props   = struct.unpack_from("<5H", buf, 0x001E0000 + 0x0E61 * 10)
        sub_bg_help_props  = struct.unpack_from("<5H", buf, 0x001E0000 + 0x0E71 * 10)
        classic_lcd_msg_ids = {
            "title":    add_msg("复古胶卷肩屏" if use_chinese else "CLASSIC SUB LCD", sub_bg_title_props),
            "on":       add_msg("开" if use_chinese else "ON", sub_bg_opt_props),
            "on_help":  add_msg("胶卷盒与光圈快门ISO显示" if use_chinese else "Film box with SS/F/ISO", sub_bg_help_props),
            "off_help": add_msg("恢复原厂专业参数肩屏" if use_chinese else "Restore native sub monitor", sub_bg_help_props),
        }

    # 实验性 XPan 65:24 宽幅开关文案（仅启用 --experimental-xpan 时追加，关闭时逐字节不变）
    xpan_msg_ids: dict[str, int] = {}
    if experimental_xpan:
        x_title_props = struct.unpack_from("<5H", buf, 0x001E0000 + 0x0E60 * 10)
        x_opt_props   = struct.unpack_from("<5H", buf, 0x001E0000 + 0x0E61 * 10)
        x_help_props  = struct.unpack_from("<5H", buf, 0x001E0000 + 0x0E71 * 10)
        xpan_msg_ids = {
            "title":     add_msg("65:24 宽幅 (XPan)" if use_chinese else "65:24 XPAN ASPECT", x_title_props),
            "crop":      add_msg("65:24 直出" if use_chinese else "65:24 DIRECT CROP", x_opt_props),
            "crop_help": add_msg("选16:9即直出65:24 录像不受影响" if use_chinese else "16:9 -> 65:24 still, movie safe", x_help_props),
            "mask":      add_msg("仅遮幅 (保3:2)" if use_chinese else "FRAME MASK ONLY", x_opt_props),
            "mask_help": add_msg("取景65:24黑边 成片保留全画幅" if use_chinese else "65:24 mask, full 3:2 output", x_help_props),
            "off_help":  add_msg("关闭宽幅 恢复原厂16:9画幅" if use_chinese else "Restore stock 16:9 aspect", x_help_props),
        }

    # 实验性 AF 增能提速开关文案（仅启用 --experimental-af-boost 时追加，关闭时逐字节不变）
    af_boost_msg_ids: dict[str, int] = {}
    if experimental_af_boost:
        a_title_props = struct.unpack_from("<5H", buf, 0x001E0000 + 0x0E60 * 10)
        a_opt_props   = struct.unpack_from("<5H", buf, 0x001E0000 + 0x0E61 * 10)
        a_help_props  = struct.unpack_from("<5H", buf, 0x001E0000 + 0x0E71 * 10)
        af_boost_msg_ids = {
            "title":     add_msg("AF 增能提速" if use_chinese else "AF SPEED BOOST", a_title_props),
            "on":        add_msg("开 (全时BOOST)" if use_chinese else "ON (ALWAYS BOOST)", a_opt_props),
            "on_help":   add_msg("拍照解锁手柄级BOOST 保留过热保护" if use_chinese else "Keep BOOST, thermal/bat safe", a_help_props),
            "off_help":  add_msg("关闭提速 恢复原厂电源管理" if use_chinese else "Restore stock power management", a_help_props),
        }

    max_msg_id = next_msg_id - 1
    base.wr_zero_cave(buf, ENTRY2_CAVE_START, ENTRY2_DYN_START, NEW_MSG_EXT_VA, bytes(msg_ext_blob), "NEW_MSG_EXT")
    for va in base.MSG_EXT_BASE_REFS:
        base.patch_movw_movt_addr(buf, va, base.OLD_MSG_EXT_VA, NEW_MSG_EXT_VA, "MSG_EXT base")
    for va in base.MSG_EXT_MAX_F79_REFS:
        base.patch_movw_imm_preserve_reg(buf, va, 0x0F79, max_msg_id, f"MSG_EXT max -> {max_msg_id:#x}")
    for va in base.MSG_EXT_MAX_F78_REFS:
        base.patch_movw_imm_preserve_reg(buf, va, 0x0F78, max_msg_id - 1, f"MSG_EXT max-1 -> {max_msg_id-1:#x}")

    # 4. 胶片 ConvTable 与能力表，及阶段 A 高光/阴影能力表
    base.patch_film_conv_tables(buf, films, alloc_entry2)

    def expand_generic_cap_table(old_va: int, extra_vals: list[int], flags_8b: bytes) -> bytes:
        rows = bytearray()
        p = old_va
        while True:
            val = base.rd_u32(buf, p)
            if val == 0x7FFFFFFE:
                term = bytes(buf[p : p + 12])
                break
            rows.extend(buf[p : p + 12])
            p += 12
            if len(rows) > 12 * 64:
                raise ValueError(f"CapTable {old_va:#x} 未找到结束符")
        for ev in extra_vals:
            rows.extend(struct.pack("<I", ev) + flags_8b)
        rows.extend(term)
        return bytes(rows)

    # 先拷贝原 CapTableIndex (218 项)，同步替换 4 张胶片能力表 + 高光(0x284)/阴影(0x286) 13 档能力表，并追加 CCE/CCFXB
    cap_entries = bytearray()
    pos = CAP_INDEX_OLD_VA
    cap_old_count = 0
    cap_ptr_override: dict[int, int] = {}
    new_mode_ids = [f["mode_id"] for f in films]
    for ptr_slot_va, old_tbl_va, flags_8b, desc in base.CAP_TABLE_PTRS:
        new_cap_blob = base.expand_cap_table(buf, old_tbl_va, new_mode_ids, flags_8b)
        cap_ptr_override[ptr_slot_va] = alloc_entry2(new_cap_blob, desc)

    # 阶段 A: 扩容 Highlight (0x284, slot 0x00F17020) & Shadow (0x286, slot 0x00F17028) 能力表 (+6 半档 9..14)
    if not stock_tone:
        hs_extra_ids = [s[0] for s in HALF_STEP_SPECS]
        hs_flags_8b = bytes([0, 1, 0, 1, 1, 1, 1, 1])  # 与原厂 +4/+3/+2/+1/-1/-2 完全一致
        new_hl_cap_va = alloc_entry2(expand_generic_cap_table(HL_CAP_OLD_VA, hs_extra_ids, hs_flags_8b), "CapHighlight_13")
        new_sh_cap_va = alloc_entry2(expand_generic_cap_table(SH_CAP_OLD_VA, hs_extra_ids, hs_flags_8b), "CapShadow_13")
        cap_ptr_override[0x00F17020] = new_hl_cap_va
        cap_ptr_override[0x00F17028] = new_sh_cap_va

    # 阶段 B: 扩容 White Balance (0x204, slot 0x00F16E98) 能力表 (+2: WA=12, AA=13)
    wb_flags_8b = bytes([1, 1, 0, 1, 1, 1, 1, 1])  # 与原厂非默认 WB 项完全一致（保持 AUTO=0 为唯一默认回退 2）
    new_wb_cap_va = alloc_entry2(
        expand_generic_cap_table(WB_CAP_OLD_VA, [WB_WA_UI_ID, WB_AA_UI_ID], wb_flags_8b),
        "CapWB_14",
    )
    cap_ptr_override[WB_CAP_SLOT_VA] = new_wb_cap_va

    while True:
        ptr = base.rd_u32(buf, pos + 4)
        if ptr == 0:
            break
        entry = bytearray(buf[pos : pos + 8])
        if (pos + 4) in cap_ptr_override:
            struct.pack_into("<I", entry, 4, cap_ptr_override[pos + 4])
        cap_entries.extend(entry)
        pos += 8
        cap_old_count += 1
    if cap_old_count != 218:
        raise ValueError(f"原厂 CapTableIndex 长度异常: {cap_old_count} != 218")

    # 追加 CCE (0x033) 和 CCFXB (0x039) 能力项（复用原厂 3 档 Grain CapTable 0x00F18F9C: 0=OFF全允许, 1/2拍照允许）
    cap_entries.extend(struct.pack("<HBBI", CCE_ITEM_ID,   0, 0, GRAIN_CAP_TABLE_VA))
    cap_entries.extend(struct.pack("<HBBI", CCFXB_ITEM_ID, 0, 0, GRAIN_CAP_TABLE_VA))
    cap_entries.extend(b"\x00" * 8)  # 结束哨兵
    new_cap_index_va = alloc_entry2(bytes(cap_entries), "NEW_CAP_TABLE_INDEX_220")

    for va in CAP_INDEX_MOVW_REFS:
        base.patch_movw_movt_addr(buf, va, CAP_INDEX_OLD_VA, new_cap_index_va, "CapTableIndex base")

    # 扩充 10 组胶片菜单（存入 GVFF 尾洞，视频菜单一并开放全部新增胶片含 FC/P4）
    def make_film_insertions(kind: str):
        ins = []
        for f in films:
            ico, msg = f["ico_ids"], f["msg_ids"]
            if kind == "still_main":
                w = (0x047D, ico["VALS"], msg["VALM"], msg["COMMENT"], ico["MAIN"], 0, 0, 0, 0, 0, 0, 0)
            elif kind == "still_fn":
                w = (0x047D, ico["VALS"], msg["VALM"], msg["COMMENT"], ico["MAIN"], 0, ico["OL"], 0, 0, 0, 0, 0)
            elif kind == "still_qlist":
                w = (0x047D, 0, msg["VALM"], msg["COMMENT"], ico["MAIN"], 0, 0, 0, 0, 0, 0, 0)
            elif kind == "still_qgrid":
                w = (0x0BD7, 0, 0, 0, ico["QMENU"], 0, 0, 0, 0, 0, 0, 0)
            elif kind == "movie_main":
                w = (0x0DCF, ico["VALS"], msg["VALM"], msg["COMMENT"], ico["MAIN"], 0, 0, 0, 0, 0, 0, 0)
            elif kind == "movie_qlist":
                w = (0x0DCF, 0, msg["VALM"], msg["COMMENT"], ico["MAIN"], 0, 0, 0, 0, 0, 0, 0)
            elif kind == "movie_qgrid":
                w = (0x0EDB, 0, 0, 0, ico["QMENU"], 0, 0, 0, 0, 0, 0, 0)
            elif kind == "bracket":
                w = (0, ico["VALS"], msg["BKT"], 0, 0, 0, 0, 0, 0, 0, 0, 0)
            else:
                raise ValueError(kind)
            ins.append((f["insert_after_ui"], f["ui_id"], w))
        return ins

    film_menu_groups = [
        ("Still Main & C1-C7", [0x00F69B28, 0x00F887C8], 0x00F5FE58, 0x00F4AC58, "still_main"),
        ("Still Fn / Preview", [0x00F97638],             0x00F2D618, 0x00F2BDA0, "still_fn"),
        ("Still Q-Menu List",  [0x00F9D7F0],             0x00F520C0, 0x00F4BD18, "still_qlist"),
        ("Still Q-Menu Grid",  [0x00F87798],             0x00F47908, 0x00F6E9A8, "still_qgrid"),
        ("Movie Main Menu",    [0x00F58E88, 0x00F867E8], 0x00F96BF8, 0x00F66AD0, "movie_main"),
        ("Movie Q/Fn List",    [0x00F43430, 0x00F67AE0], 0x00F49AF8, 0x00F60E78, "movie_qlist"),
        ("Movie Q-Menu Grid",  [0x00F55AC0],             0x00F3AA50, 0x00F746D8, "movie_qgrid"),
        ("Film Sim Bracket 1", [0x00F86C00],             0x00F48D28, 0x00F9E350, "bracket"),
        ("Film Sim Bracket 2", [0x00F2AE80],             0x00F9F9D8, 0x00F64838, "bracket"),
        ("Film Sim Bracket 3", [0x00F67D18],             0x00F46300, 0x00F5A948, "bracket"),
    ]
    # The three bracket selectors share immutable, byte-identical tables.
    # Reuse exact matches only, keeping separate descriptors and settings.
    film_tables: dict[bytes, int] = {}

    def alloc_film_table(blob: bytes, desc: str) -> int:
        if not compact:
            return alloc_gvff(blob, desc)
        key = bytes(blob)
        if key not in film_tables:
            film_tables[key] = alloc_gvff(blob, desc)
        return film_tables[key]

    for gname, desc_vas, old_val, old_disp, mkind in film_menu_groups:
        val_blob, disp_blob = base.expand_menu_tables(buf, old_val, old_disp, make_film_insertions(mkind))
        new_val_va = alloc_film_table(val_blob, f"{gname} val")
        new_disp_va = alloc_film_table(disp_blob, f"{gname} disp")
        for dva in desc_vas:
            base.wr_u32(buf, dva + 0x14, new_val_va,  expected=old_val,  desc=f"{gname} val_ptr")
            base.wr_u32(buf, dva + 0x18, new_disp_va, expected=old_disp, desc=f"{gname} disp_ptr")

    # 5. 阶段 C seg0 接入：ConvTable + NVRAM Read/Write 桩 + C1-C7 白名单 + IQ/C1-C7 菜单节点
    # 5a. 3 档共享 ConvTable (UI/BKUP 0=OFF, 1=WEAK, 2=STRONG -> DevPara 0, 1, 2)
    conv_3level_blob = struct.pack(
        "<16I",
        0, 0x7FFFFFFE, 0, 1,        # val 0 = OFF
        1, 0x7FFFFFFE, 1, 2,        # val 1 = WEAK
        2, 0x7FFFFFFE, 2, 3,        # val 2 = STRONG
        0xFFFF, 0xFFFF, 0xFFFF, 0xFFFF,
    )
    conv_3level_va = alloc_entry2(conv_3level_blob, "CONV_3LEVEL_STAGE_C")
    base.wr_u32(buf, SEG0_CONV_INDEX_VA + CCE_ITEM_ID * 4,   conv_3level_va, expected=0, desc="Conv[0x033] CCE")
    base.wr_u32(buf, SEG0_CONV_INDEX_VA + CCFXB_ITEM_ID * 4, conv_3level_va, expected=0, desc="Conv[0x039] CCFXB")

    # 5b. NVRAM Read / Write 桩（置于 seg0 .text 尾洞 0x00E78940）
    r_cce_va   = alloc_seg0_code(build_seg0_nvram_read_stub(seg0_cursor, CCE_MAIN_OFF, CCE_C17_OFF),     "NVRAM_R_CCE")
    r_ccfxb_va = alloc_seg0_code(build_seg0_nvram_read_stub(seg0_cursor, CCFXB_MAIN_OFF, CCFXB_C17_OFF), "NVRAM_R_CCFXB")
    w_cce_va   = alloc_seg0_code(build_seg0_nvram_write_stub(seg0_cursor, CCE_MAIN_OFF, CCE_C17_OFF),     "NVRAM_W_CCE")
    w_ccfxb_va = alloc_seg0_code(build_seg0_nvram_write_stub(seg0_cursor, CCFXB_MAIN_OFF, CCFXB_C17_OFF), "NVRAM_W_CCFXB")

    base.wr_u32(buf, SEG0_NVRAM_READ_TBL + (CCE_ITEM_ID - 1) * 4,    r_cce_va,   expected=SEG0_NVRAM_R_DEFAULT, desc="NV_R[0x033]")
    base.wr_u32(buf, SEG0_NVRAM_READ_TBL + (CCFXB_ITEM_ID - 1) * 4,  r_ccfxb_va, expected=SEG0_NVRAM_R_DEFAULT, desc="NV_R[0x039]")
    base.wr_u32(buf, SEG0_NVRAM_WRITE_TBL + (CCE_ITEM_ID - 1) * 4,   w_cce_va,   expected=SEG0_NVRAM_W_DEFAULT, desc="NV_W[0x033]")
    base.wr_u32(buf, SEG0_NVRAM_WRITE_TBL + (CCFXB_ITEM_ID - 1) * 4, w_ccfxb_va, expected=SEG0_NVRAM_W_DEFAULT, desc="NV_W[0x039]")

    # Native C1 copy has a fixed scalar list, separate from the menu whitelist.
    # Append both effects and retain the native name/journal save that follows.
    copy_va = alloc_seg0_code(presets.build_effect_copy_stub(seg0_cursor), "C17_EFFECT_COPY")
    base.wr_u32(buf, presets.COPY_HOOK, base.enc_b(presets.COPY_HOOK, copy_va),
                expected=0xE58D6000, desc="C1-C7 copy effects")
    base.wr_u32(buf, presets.CURRENT_PROFILE_SIZE_VA, 0x96,
                expected=0x94, desc="Current C1-C7 structure length")

    if custom_presets is not None:
        film_backup = dict(presets.STOCK_FILM_BACKUP)
        film_backup.update({film["key"]: film["bkup_id"] for film in films})
        presets.patch_defaults(buf, custom_presets, film_backup, half_steps=not stock_tone)
        name_va = alloc_seg0_code(presets.build_default_name_stub(seg0_cursor), "C17_DEFAULT_NAMES")
        base.wr_u32(buf, presets.NAME_HOOK, base.enc_b(presets.NAME_HOOK, name_va),
                    expected=0xE1A00004, desc="C1-C7 ROM default names")

    # 5c. C1-C7 保存/加载白名单扩容（25 项 -> 27 项，追加 0x033 与 0x039）
    old_c17_wl = list(struct.unpack_from("<25H", buf, C17_WHITELIST_OLD_VA))
    if old_c17_wl[0] != 0x0204 or old_c17_wl[12] != 0x002F or old_c17_wl[-1] != 0x059C:
        raise ValueError(f"原厂 C1-C7 白名单异常: {old_c17_wl}")
    new_c17_wl = old_c17_wl[:-1] + [CCE_ITEM_ID, CCFXB_ITEM_ID, old_c17_wl[-1], 0]
    new_c17_wl_va = alloc_entry2(struct.pack(f"<{len(new_c17_wl)}H", *new_c17_wl), "NEW_C17_WHITELIST_27")
    base.patch_movw_movt_addr(buf, C17_WHITELIST_MOVW_VA, C17_WHITELIST_OLD_VA, new_c17_wl_va, "C1-C7 whitelist base")
    # 原 0x00BC9EDC: add r1, r3, #0x30 (遍历 24 项 0x02..0x30) -> 改为 #0x34 (遍历 26 项 0x02..0x34)
    base.wr_u32(buf, C17_WHITELIST_ADD_VA, 0xE2831034, expected=0xE2831030, desc="C1-C7 whitelist len +4B")

    # 5d. 构建阶段 C 菜单子值表（菜单从上到下：强(2) -> 弱(1) -> 关(0)）与 4 个菜单节点（IQ + C1-C7）
    sub_val_3level_blob = struct.pack("<8I", 2, 0, 1, 0, 0, 0, 0x7FFFFFFE, 0)
    sub_val_3level_va = alloc_entry2(sub_val_3level_blob, "SUB_VAL_STRONG_WEAK_OFF")

    def make_3level_disp(help_ids: tuple[int, int, int]) -> bytes:
        rows = [struct.pack("<12I", 0, title, help_id, *([0] * 9))
                for title, help_id in zip((MSG_FUJI_STRONG, MSG_FUJI_WEAK, MSG_FUJI_OFF), help_ids)]
        rows.append(struct.pack("<12I", *([0xFFFFFFFF] * 12)))
        return b"".join(rows)

    disp_cce_va   = alloc_entry2(make_3level_disp(effect_help["cce"]),   "DISP_CCE_3LEVEL")
    disp_ccfxb_va = alloc_entry2(make_3level_disp(effect_help["ccfxb"]), "DISP_CCFXB_3LEVEL")

    # 克隆原厂 Grain_IQ (0x00F680E0, 32 B) 与 Grain_C17 (0x00F95A20, 32 B) 构造 4 个原生级菜单节点
    def clone_menu_node(tmpl_va: int, item_id: int, val_va: int, disp_va: int, node_id: int) -> bytes:
        raw = bytearray(buf[tmpl_va : tmpl_va + 32])
        struct.pack_into("<I", raw, 0x04, item_id)
        struct.pack_into("<I", raw, 0x14, val_va)
        struct.pack_into("<I", raw, 0x18, disp_va)
        struct.pack_into("<I", raw, 0x1C, node_id)
        return bytes(raw)

    cce_iq_node_va    = alloc_entry2(clone_menu_node(IQ_GRAIN_NODE_VA,  CCE_ITEM_ID,   sub_val_3level_va, disp_cce_va,   0x384), "NODE_CCE_IQ")
    ccfxb_iq_node_va  = alloc_entry2(clone_menu_node(IQ_GRAIN_NODE_VA,  CCFXB_ITEM_ID, sub_val_3level_va, disp_ccfxb_va, 0x385), "NODE_CCFXB_IQ")
    cce_c17_node_va   = alloc_entry2(clone_menu_node(C17_GRAIN_NODE_VA, CCE_ITEM_ID,   sub_val_3level_va, disp_cce_va,   0x386), "NODE_CCE_C17")
    ccfxb_c17_node_va = alloc_entry2(clone_menu_node(C17_GRAIN_NODE_VA, CCFXB_ITEM_ID, sub_val_3level_va, disp_ccfxb_va, 0x387), "NODE_CCFXB_C17")

    # 插入到 IQ 图像质量主菜单 (0x00F61B20，紧邻颗粒效果 0xE8 之后)
    iq_val_blob, iq_disp_blob = expand_parent_menu_tables(
        buf, IQ_MENU_OLD_VAL, IQ_MENU_OLD_DISP,
        [
            (IQ_GRAIN_KEY, IQ_CCE_KEY,   cce_iq_node_va,   (0x05CB, msg_cce_title,   0, 0, 0, 0, 0, 0, 0, 0, 0, 0)),
            (IQ_CCE_KEY,   IQ_CCFXB_KEY, ccfxb_iq_node_va, (0x05CB, msg_ccfxb_title, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0)),
        ],
    )
    new_iq_val_va  = alloc_entry2(iq_val_blob,  "NEW_IQ_MENU_VAL")
    new_iq_disp_va = alloc_entry2(iq_disp_blob, "NEW_IQ_MENU_DISP")
    base.wr_u32(buf, IQ_MENU_NODE_VA + 0x14, new_iq_val_va,  expected=IQ_MENU_OLD_VAL,  desc="IQ_MENU val_ptr")
    base.wr_u32(buf, IQ_MENU_NODE_VA + 0x18, new_iq_disp_va, expected=IQ_MENU_OLD_DISP, desc="IQ_MENU disp_ptr")

    # 插入到 C1-C7 编辑保存自定义设置菜单 (0x00F75108，紧邻颗粒效果 key=5 之后)
    c17_val_blob, c17_disp_blob = expand_parent_menu_tables(
        buf, C17_MENU_OLD_VAL, C17_MENU_OLD_DISP,
        [
            (C17_GRAIN_KEY, C17_CCE_KEY,   cce_c17_node_va,   (0, 0, msg_cce_title,   0, 0, 0, 0, 0, 0, 0, 0, 0)),
            (C17_CCE_KEY,   C17_CCFXB_KEY, ccfxb_c17_node_va, (0, 0, msg_ccfxb_title, 0, 0, 0, 0, 0, 0, 0, 0, 0)),
        ],
    )
    new_c17_val_va  = alloc_entry2(c17_val_blob,  "NEW_C17_EDIT_VAL")
    new_c17_disp_va = alloc_entry2(c17_disp_blob, "NEW_C17_EDIT_DISP")
    base.wr_u32(buf, C17_MENU_NODE_VA + 0x14, new_c17_val_va,  expected=C17_MENU_OLD_VAL,  desc="C17_MENU val_ptr")
    base.wr_u32(buf, C17_MENU_NODE_VA + 0x18, new_c17_disp_va, expected=C17_MENU_OLD_DISP, desc="C17_MENU disp_ptr")

    # 5B. 照片高光与阴影的转换表及菜单。
    if stock_tone:
        tone_compat, tone_hooks = build_stock_tone_compat(seg0_cursor)
        alloc_seg0_code(tone_compat, "STOCK_TONE_COMPAT")
        for site, original, target, desc in tone_hooks:
            base.wr_u32(buf, site, base.enc_b(site, target), expected=original, desc=desc)
    else:
        def build_hs_conv_15rows(old_conv_va: int) -> bytes:
            rows = bytearray(buf[old_conv_va : old_conv_va + 7 * 16])
            # 保留行号与 UI 值相同：7(MAX)、8(IGNORE_SET)、9(BACKUP_GET)、10(PREV_GET) 均为占位，11..16 是半档。
            rows.extend(struct.pack("<16I", *([0x7FFFFFFE] * 16)))
            for val_id, _after, _lbl, dev_s, _exif in HALF_STEP_SPECS:
                rows.extend(struct.pack("<4I", val_id, 0x7FFFFFFE, val_id, dev_s & 0xFFFFFFFF))
            rows.extend(struct.pack("<4I", 0xFFFF, 0xFFFF, 0xFFFF, 0xFFFF))
            return bytes(rows)

        new_hl_conv_va = alloc_entry2(build_hs_conv_15rows(HL_CONV_OLD_VA), "CONV_HIGHLIGHT_13")
        new_sh_conv_va = alloc_entry2(build_hs_conv_15rows(SH_CONV_OLD_VA), "CONV_SHADOW_13")
        base.wr_u32(buf, SEG0_CONV_INDEX_VA + HL_ITEM_ID * 4, new_hl_conv_va, expected=HL_CONV_OLD_VA, desc="Conv[0x284] HL")
        base.wr_u32(buf, SEG0_CONV_INDEX_VA + SH_ITEM_ID * 4, new_sh_conv_va, expected=SH_CONV_OLD_VA, desc="Conv[0x286] SH")

        def make_hs_insertions(kind: str):
            ins = []
            for val_id, after_id, _lbl, _dev, _exif in HALF_STEP_SPECS:
                mid = half_step_msg_ids[val_id]
                if kind in ("hl_list", "sh_list"):
                    # 原厂高光 (w1=0x0618..0x061E, w2=0x0611..0x0617) 与阴影 (w1=0x0626..0x062C, w2=0x061F..0x0625)
                    # 的 w1/w2 均为对应档位数值本身；此前硬编码 0x0611/0x061F 会导致全部 6 个半档在 w2 显示为 "+4"。
                    w = (0, mid, mid, 0, 0, 0, 0, 0, 0, 0, 0, 0)
                elif kind == "hl_q":
                    w = (0x0BDB, 0, 0, 0xFF0006FB, half_step_ico_ids[val_id], 0, 0, 0, 0, 0, 0, 0)
                elif kind == "sh_q":
                    w = (0x0BDC, 0, 0, 0xFF0006FC, half_step_ico_ids[val_id], 0, 0, 0, 0, 0, 0, 0)
                else:
                    raise ValueError(kind)
                ins.append((after_id, val_id, w))
            return ins

        hs_menu_groups = [
            ("HL IQ & MyMenu", [0x00F8FF20, 0x00F462E0], 0x00F3F308, 0x00F362B0, "hl_list"),
            ("HL C1-C7 Edit",  [0x00F8A010],             0x00F94670, 0x00F4BAF0, "hl_list"),
            ("SH IQ & MyMenu", [0x00F55740, 0x00F634C8], 0x00F594B0, 0x00F2D478, "sh_list"),
            ("SH C1-C7 Edit",  [0x00F72020],             0x00F3CB80, 0x00F56478, "sh_list"),
        ]
        if tone_main_menu_only:
            q_compat, q_hooks = build_q_tone_integer_stubs(seg0_cursor)
            alloc_seg0_code(q_compat, "Q_TONE_INTEGER_STUBS")
            for site, original, target, desc in q_hooks:
                base.wr_u32(buf, site, base.enc_b(site, target), expected=original, desc=desc)
        else:
            hs_menu_groups.insert(2, ("HL Q-Menu", [HL_Q_NODE_VA], 0x00F53448, 0x00F8D3D8, "hl_q"))
            hs_menu_groups.append(("SH Q-Menu", [SH_Q_NODE_VA], 0x00F2D1D8, 0x00F86C20, "sh_q"))
        # 将 Q 菜单两张 13 档表存入 NEW_MSG_EXT 之后的 Entry2 前置空闲区 (0x00782100..0x00782800)，
        # 严格保持 ENTRY2_DYN_START (0x00782800..0x0078A3E7) 全部地址与尾址与 220 KiB 稳定基线零偏移！
        q_table_cursor = (NEW_MSG_EXT_VA + len(msg_ext_blob) + 15) & ~15

        def alloc_q_table(blob: bytes, desc: str) -> int:
            nonlocal q_table_cursor
            if q_table_cursor + len(blob) > ENTRY2_DYN_START:
                return alloc_entry2(blob, desc)
            va = q_table_cursor
            base.wr_zero_cave(buf, ENTRY2_CAVE_START, ENTRY2_DYN_START, va, blob, desc)
            q_table_cursor = (q_table_cursor + len(blob) + 3) & ~3
            return va

        for gname, desc_vas, old_val, old_disp, kind in hs_menu_groups:
            vblob, dblob = base.expand_menu_tables(buf, old_val, old_disp, make_hs_insertions(kind))
            alloc_fn = alloc_q_table if kind in ("hl_q", "sh_q") else alloc_entry2
            n_vva = alloc_fn(vblob, f"{gname} val")
            n_dva = alloc_fn(dblob, f"{gname} disp")
            for dva in desc_vas:
                base.wr_u32(buf, dva + 0x14, n_vva, expected=old_val,  desc=f"{gname} val_ptr")
                base.wr_u32(buf, dva + 0x18, n_dva, expected=old_disp, desc=f"{gname} disp_ptr")

    # 5C. 阶段 B seg0 接入：扩容 White Balance (0x204) ConvTable (12->14 行) 与全部 5 个 WB 菜单节点
    #     WA (12) / AA (13) 保留独立 BKUP，映射至原生 AUTO 的 MODE=0 / DevPara=2。
    wb_conv_rows = bytearray(buf[WB_CONV_OLD_VA : WB_CONV_OLD_VA + 12 * 16])
    if struct.unpack_from("<4I", buf, WB_CONV_OLD_VA + 12 * 16) != (0xFFFF, 0xFFFF, 0xFFFF, 0xFFFF):
        raise ValueError("原厂 WB ConvTable 0x00F1CB10 长度异常")
    wb_conv_rows.extend(struct.pack("<4I", WB_WA_UI_ID, 0, 0, 2))
    wb_conv_rows.extend(struct.pack("<4I", WB_AA_UI_ID, 0, 0, 2))
    wb_conv_rows.extend(struct.pack("<4I", 0xFFFF, 0xFFFF, 0xFFFF, 0xFFFF))
    new_wb_conv_va = alloc_entry2(bytes(wb_conv_rows), "CONV_WB_14")
    base.wr_u32(buf, SEG0_CONV_INDEX_VA + WB_ITEM_ID * 4, new_wb_conv_va, expected=WB_CONV_OLD_VA, desc="Conv[0x204] WB")

    # 扩充全部 5 个 WB 菜单节点（AUTO=0 之后紧接 WA=12、AA=13，完整保留 WB R/B 偏移微调子菜单！）
    wb_menu_groups = [
        ("WB IQ & MyMenu", [0x00F60CD0, 0x00F8ED18], 0x00F47CC0, 0x00F62010, [
            (0,           WB_WA_UI_ID, 0x00F435F0, (0x0484, msg_wa_title, msg_wa_desc, 0, wb_ico_ids["wa_sm"], 0, 0, 0, 0, 0, 0, 0)),
            (WB_WA_UI_ID, WB_AA_UI_ID, 0x00F435F0, (0x0484, msg_aa_title, msg_aa_desc, 0, wb_ico_ids["aa_sm"], 0, 0, 0, 0, 0, 0, 0)),
        ]),
        ("WB C1-C7 Edit", [0x00F54C28], 0x00F41130, 0x00F9E810, [
            (0,           WB_WA_UI_ID, 0,          (0x0484, msg_wa_title, msg_wa_desc, 0, wb_ico_ids["wa_sm"], 0, 0, 0, 0, 0, 0, 0)),
            (WB_WA_UI_ID, WB_AA_UI_ID, 0,          (0x0484, msg_aa_title, msg_aa_desc, 0, wb_ico_ids["aa_sm"], 0, 0, 0, 0, 0, 0, 0)),
        ]),
        ("WB Fn Menu",    [0x00F31DC0], 0x00F51F48, 0x00F6ED70, [
            (0,           WB_WA_UI_ID, 0x00F53928, (0x0484, 0,            msg_wa_desc, 0, wb_ico_ids["wa_sm"], 0, 0, 0, 0, 0, 0, 0)),
            (WB_WA_UI_ID, WB_AA_UI_ID, 0x00F53928, (0x0484, 0,            msg_aa_desc, 0, wb_ico_ids["aa_sm"], 0, 0, 0, 0, 0, 0, 0)),
        ]),
        ("WB Q-Menu",     [0x00F9CD98], 0x00F4CFB0, 0x00F5FAA8, [
            (0,           WB_WA_UI_ID, 0,          (0x0BDA, 0, 0, 0, wb_ico_ids["wa_q"], wb_ico_ids["wa_sm"], 0, 0, 0, 0, 0, 0)),
            (WB_WA_UI_ID, WB_AA_UI_ID, 0,          (0x0BDA, 0, 0, 0, wb_ico_ids["aa_q"], wb_ico_ids["aa_sm"], 0, 0, 0, 0, 0, 0)),
        ]),
    ]
    for gname, desc_vas, old_val, old_disp, ins in wb_menu_groups:
        vblob, dblob = expand_parent_menu_tables(buf, old_val, old_disp, ins)
        n_vva = alloc_entry2(vblob, f"{gname} val")
        n_dva = alloc_entry2(dblob, f"{gname} disp")
        for dva in desc_vas:
            base.wr_u32(buf, dva + 0x14, n_vva, expected=old_val,  desc=f"{gname} val_ptr")
            base.wr_u32(buf, dva + 0x18, n_dva, expected=old_disp, desc=f"{gname} disp_ptr")

    # 6. seg1 补丁：preset=1 辅助表修正 + 4 款胶片曲线/矩阵 + 阶段 C 增量表 + 终极实时 ISP 钩子 + 阶段 A 半档钩子
    for va, exp_u16, new_u16, desc in base.PRESET1_AUX_U16_PATCHES:
        base.wr_u16(buf, va, new_u16, expected=exp_u16, desc=desc)

    # 模式跳板留在 seg1 尾区。实验版的曲线和矩阵需要连续的 .rodata 空间。
    curves_blob = bytearray()
    matrices_blob = bytearray()
    for f in films:
        for ch in f["curves_rgb"]:
            curves_blob.extend(struct.pack("<28H", *ch))
        matrices_blob.extend(struct.pack("<9hH", *f["matrix_q10"], 0))

    stub_sw, sw_patches = base.build_multi_switch_trampolines(base.STUB_SWITCHES_VA, len(films), compact=compact)
    if base.STUB_SWITCHES_VA + len(stub_sw) > base.DATA_CURVES_VA:
        raise ValueError("胶片模式跳板超过保留空间")
    base.wr_zero_cave(buf, base.SEG1_CAVE_START, base.SEG1_CAVE_END, base.STUB_SWITCHES_VA, stub_sw, "switch_trampolines")
    film_curves_va = base.DATA_CURVES_VA
    film_matrices_va = base.DATA_MATRICES_VA
    if not extra_films:
        base.wr_zero_cave(buf, base.SEG1_CAVE_START, base.SEG1_CAVE_END, film_curves_va, bytes(curves_blob), "film curves")
        base.wr_zero_cave(buf, base.SEG1_CAVE_START, base.SEG1_CAVE_END, film_matrices_va, bytes(matrices_blob), "film matrices")

    for pva, exp_old, tgt_va, desc in sw_patches:
        base.wr_u32(buf, pva, base.enc_b(pva, tgt_va, link=False), expected=exp_old, desc=desc)

    # 阶段 C 矩阵与曲线增量表置于 seg1 .rodata 空洞 (0x01BAA800)
    cce_mats_blob = (
        struct.pack("<9hH", *stage_c["cce"]["weak_matrix_delta"], 0)
        + struct.pack("<9hH", *stage_c["cce"]["strong_matrix_delta"], 0)
    )
    ccfxb_mats_blob = (
        struct.pack("<9hH", *stage_c["ccfxb"]["weak_matrix_delta"], 0)
        + struct.pack("<9hH", *stage_c["ccfxb"]["strong_matrix_delta"], 0)
    )
    cce_curves_blob = (
        struct.pack("<28h", *stage_c["cce"]["weak_curve_delta"])
        + struct.pack("<28h", *stage_c["cce"]["strong_curve_delta"])
    )
    ccfxb_curves_blob = (
        struct.pack("<28h", *stage_c["ccfxb"]["weak_b_curve_delta"])
        + struct.pack("<28h", *stage_c["ccfxb"]["strong_b_curve_delta"])
    )
    data_cce_mats_va     = alloc_seg1_ro(cce_mats_blob,     "STAGE_C_CCE_MATS")
    data_ccfxb_mats_va   = alloc_seg1_ro(ccfxb_mats_blob,   "STAGE_C_CCFXB_MATS")
    data_cce_curves_va   = alloc_seg1_ro(cce_curves_blob,   "STAGE_C_CCE_CURVES")
    data_ccfxb_curves_va = alloc_seg1_ro(ccfxb_curves_blob, "STAGE_C_CCFXB_CURVES")
    stage_b_params_blob = struct.pack(
        "<6i",
        stage_b["onset_ratio_q8"],
        stage_b["slope_q8"],
        stage_b["wa_r_delta_q10"],
        stage_b["wa_b_delta_q10"],
        stage_b["aa_r_delta_q10"],
        stage_b["aa_b_delta_q10"],
    )
    data_stage_b_params_va = alloc_seg1_ro(stage_b_params_blob, "STAGE_B_AWB_PARAMS")
    if extra_films:
        film_curves_va = alloc_seg1_ro(curves_blob, "Film curves")
        film_matrices_va = alloc_seg1_ro(matrices_blob, "Film matrices")

    # 终极矩阵钩子 & 曲线钩子 & 阶段 A 半档高光阴影钩子置于 seg1 头部 4 KB 黄金空洞 (0x0156D040)
    stub_mat_va = seg1_head_cursor
    stub_mat = build_matrix_hook_ultimate_stub(stub_mat_va, film_matrices_va, data_cce_mats_va, data_ccfxb_mats_va, len(films), mono_slot)
    alloc_seg1_head(stub_mat, "MATRIX_HOOK_ULTIMATE")

    stub_curve_va = seg1_head_cursor
    stub_curve = build_curve_3ch_ultimate_stub(stub_curve_va, film_curves_va, data_cce_curves_va, data_ccfxb_curves_va, len(films), mono_slot)
    alloc_seg1_head(stub_curve, "BUILD_CURVE_3CH_ULTIMATE")

    stub_still_va = seg1_head_cursor
    stub_still = build_still_copy_3ch_to_target(stub_still_va, stub_curve_va)
    alloc_seg1_head(stub_still, "STILL_COPY_3CH_ULTIMATE")

    stub_stage_a_va = None
    if not stock_tone:
        stub_stage_a_va = seg1_head_cursor
        stub_stage_a, stage_a_patches = build_stage_a_half_step_stubs(stub_stage_a_va)
        alloc_seg1_head(stub_stage_a, "STAGE_A_HALF_STEP_STUBS")
        for pva, exp_old, tgt_va, desc in stage_a_patches:
            base.wr_u32(buf, pva, base.enc_b(pva, tgt_va, link=False), expected=exp_old, desc=desc)

    # 阶段 B 的 AWB、EXIF 和拍照菜单身份钩子。
    stub_stage_b_va = seg1_head_cursor
    stub_stage_b, stage_b_patches = build_stage_b_awb_stubs(stub_stage_b_va, data_stage_b_params_va, imaging_test)
    alloc_seg1_head(stub_stage_b, "STAGE_B_AWB_STUBS")
    for pva, exp_old, tgt_va, desc in stage_b_patches:
        base.wr_u32(buf, pva, base.enc_b(pva, tgt_va, link=False), expected=exp_old, desc=desc)

    # 挂接 matrix_loader / Still curve / Liveview 3-ch curve
    base.wr_u32(buf, base.XH1_MATRIX_HOOK_VA, base.enc_b(base.XH1_MATRIX_HOOK_VA, stub_mat_va, link=True),
                expected=0xE5D53046, desc="matrix_loader hook -> ultimate")
    base.wr_u32(buf, base.XH1_STILL_CURVE_COPY_VA, base.enc_b(base.XH1_STILL_CURVE_COPY_VA, stub_still_va, link=False),
                expected=0xE92D4830, desc="still_curve_copy -> ultimate")

    for va, old, new, desc in [
        (0x01754C10, 0xE24DD044, 0xE24DD0B4, "LV sub sp #0xb4"),
        (0x01754C18, 0xE24B1044, 0xE24B10B4, "LV sub r1 fp #0xb4"),
        (0x01754C1C, 0xE24B2046, 0xE24B20B6, "LV sub r2 fp #0xb6"),
        (0x01754C20, 0xE24B3048, 0xE24B30B8, "LV sub r3 fp #0xb8"),
        (0x01754C24, 0xEB0009D9, base.enc_b(0x01754C24, stub_curve_va, link=True), "LV bl build_curve_3ch_ultimate"),
        (0x01754C28, 0xE24B0044, 0xE24B00B4, "LV sub r0 fp #0xb4"),
        (0x01754C2C, 0xE24B1046, 0xE24B10B6, "LV sub r1 fp #0xb6"),
        (0x01754C30, 0xE24B2048, 0xE24B20B8, "LV sub r2 fp #0xb8"),
    ]:
        base.wr_u32(buf, va, new, expected=old, desc=desc)

    lv_ch1_offsets = [240 + i * 8 for i in range(28)]
    lv_ch2_offsets = [464 + i * 8 for i in range(15)] + [588 + i * 12 for i in range(13)]
    for ch_idx, (offsets, src_base) in enumerate(((lv_ch1_offsets, 0x38), (lv_ch2_offsets, 0x70)), start=1):
        for i, rel_off in enumerate(offsets):
            va = base.XH1_LV_CURVE_PACK_VA + rel_off
            rd = 4 if (ch_idx == 2 and 14 <= i <= 26) else 12
            base.wr_u32(buf, va, base.enc_ldrh_uimm(rd, 0, src_base + i * 2),
                        expected=base.enc_ldrh_uimm(rd, 0, i * 2), desc=f"LV curve_pack ch{ch_idx}[{i}]")

    if standby_seconds:
        standby_code, standby_hooks = standby.build_standby_stubs(
            seg1_head_cursor, standby_seconds, wb_snapshot=WB_SNAPSHOT if imaging_test else None)
        alloc_seg1_head(standby_code, "SHOOTING_STANDBY_STUBS")
        for va, old, target, desc in standby_hooks:
            base.wr_u32(buf, va, base.enc_b(va, target, link=True), expected=old, desc=desc)

    top_lcd_info = None
    classic_lcd_info = None
    seg0_tail_cursor = top_lcd_classic.SEG0_TAIL_START
    seg2_tail_cursor = top_lcd_classic.SEG2_TAIL_START
    screen_setup_expanded = False
    xpan_node_va = None
    xpan_disp_va = None

    if experimental_classic_lcd:
        # 统一校验尾洞全零，避免任何未知覆盖
        for cname, s, e in (
            ("SEG0_TAIL_CAVE", top_lcd_classic.SEG0_TAIL_START, top_lcd_classic.SEG0_TAIL_END),
            ("SEG2_TAIL_CAVE", top_lcd_classic.SEG2_TAIL_START, top_lcd_classic.SEG2_TAIL_END),
        ):
            if any(buf[s:e]):
                raise ValueError(f"{cname} [{s:#x}..{e:#x}) 非全零！")

    if experimental_classic_lcd:
        if classic_lcd_mode == "diag":
            s1_res = top_lcd_classic.build_s1_resources(
                seg0_cursor,
                films_for_32x26=films if experimental_top_lcd_film else None,
            )
            alloc_seg0_code(s1_res["lookup_code"], "CLASSIC_LCD_LOOKUP_STUBS")
            base.wr_zero_cave(
                buf, top_lcd_classic.SEG0_TAIL_START, top_lcd_classic.SEG0_TAIL_END,
                s1_res["seg0_tail_va"], s1_res["seg0_tail_blob"], "CLASSIC_LCD_SEG0_TAIL",
            )
            seg0_tail_cursor = max(seg0_tail_cursor, s1_res["seg0_tail_va"] + len(s1_res["seg0_tail_blob"]))
            base.wr_zero_cave(
                buf, top_lcd_classic.SEG2_TAIL_START, top_lcd_classic.SEG2_TAIL_END,
                s1_res["seg2_tail_va"], s1_res["seg2_tail_blob"], "CLASSIC_LCD_SEG2_TAIL",
            )
            seg2_tail_cursor = max(seg2_tail_cursor, s1_res["seg2_tail_va"] + len(s1_res["seg2_tail_blob"]))
            s1_tpl_va = alloc_seg1_ro(top_lcd_classic.build_s1_templates(buf), "CLASSIC_LCD_S1_TEMPLATES")
            s1_hook_blob, s1_hook_patches = top_lcd_classic.build_s1_dispatch_hook(seg1_head_cursor, s1_tpl_va)
            s1_hook_va = alloc_seg1_head(s1_hook_blob, "CLASSIC_LCD_S1_DISPATCH")
            all_lcd_patches = [*s1_res["lookup_patches"], *s1_hook_patches]
            classic_lcd_info = dict(s1_res["meta"])
            classic_lcd_info["templates_va"] = hex(s1_tpl_va)
            classic_lcd_info["dispatch_hook_va"] = hex(s1_hook_va)
            merged_32 = s1_res["meta"]["merged_32x26_films"]
        else:
            # S3 复古胶卷 + 实时快门/光圈/ISO + 原生屏幕设置菜单开关
            film_total = 16 + len(films)
            dyn_toggle = classic_lcd_mode == "vintage"
            # 先分配可能同时开启的 32×26 模板，再以对齐后的 entry2_cursor 放置压缩包
            templates_32_va = None
            if experimental_top_lcd_film:
                gids_32 = top_lcd_classic.merged_32x26_glyph_ids(film_total, films, with_exposure_bar=True)
                tpl_32_blob = top_lcd.build_templates(buf, films, glyph_ids=gids_32)
                if len(films) > 6:
                    # 24 档共 8 张 32×26 模板 (672 B)：放入 SEG2_TAIL_CAVE 尾余 (避开 S2 缓冲与 quick_movie 槽 0x030DBB00..0x030DBB10)
                    tpl_32_va = 0x030DBB10
                    base.wr_zero_cave(
                        buf, top_lcd_classic.SEG2_TAIL_START, top_lcd_classic.SEG2_TAIL_END,
                        tpl_32_va, tpl_32_blob, "TOP_LCD_FILM_TEMPLATES_SEG2",
                    )
                    seg2_tail_cursor = max(seg2_tail_cursor, tpl_32_va + len(tpl_32_blob))
                    templates_32_va = tpl_32_va
                else:
                    templates_32_va = alloc_entry2(tpl_32_blob, "TOP_LCD_FILM_TEMPLATES")
            # 若为 vintage 模式，挂接「屏幕设置 -> 复古胶卷肩屏 (开/关)」独立原生菜单开关
            menu_switch_meta = None
            if dyn_toggle:
                sw_item = top_lcd_classic.CLASSIC_LCD_ITEM_ID
                sw_off = top_lcd_classic.CLASSIC_LCD_MAIN_OFF
                base.wr_u32(buf, SEG0_CONV_INDEX_VA + sw_item * 4, CONV_2LEVEL_IDENTITY_VA,
                            expected=0, desc="Conv[0x030] Classic Sub LCD")
                r_sw_va = alloc_seg0_code(
                    build_seg0_nvram_read_main_only_stub(seg0_cursor, sw_off, default_val=0),
                    "NVRAM_R_CLASSIC_LCD",
                )
                w_sw_va = alloc_seg0_code(
                    build_seg0_nvram_write_main_only_stub(seg0_cursor, sw_off, max_val=1, default_val=0),
                    "NVRAM_W_CLASSIC_LCD",
                )
                base.wr_u32(buf, SEG0_NVRAM_READ_TBL + (sw_item - 1) * 4, r_sw_va,
                            expected=SEG0_NVRAM_R_DEFAULT, desc="NV_R[0x030] Classic Sub LCD")
                base.wr_u32(buf, SEG0_NVRAM_WRITE_TBL + (sw_item - 1) * 4, w_sw_va,
                            expected=SEG0_NVRAM_W_DEFAULT, desc="NV_W[0x030] Classic Sub LCD")

                # 2 档子选项表（上=0 开，下=1 关），克隆原厂 0x00F5A8C8 (副显示屏背景色)
                sw_val_blob = struct.pack("<6I", 0, 0, 1, 0, 0x7FFFFFFE, 0)
                sw_disp_blob = b"".join([
                    struct.pack("<12I", 0, classic_lcd_msg_ids["on"], classic_lcd_msg_ids["on_help"], *([0] * 9)),
                    struct.pack("<12I", 0, MSG_FUJI_OFF, classic_lcd_msg_ids["off_help"], *([0] * 9)),
                    struct.pack("<12I", *([0xFFFFFFFF] * 12)),
                ])
                alloc_scr_meta = alloc_seg1_ro if experimental_xpan else alloc_entry2
                sw_val_va = alloc_scr_meta(sw_val_blob, "SUB_VAL_CLASSIC_LCD_2LEVEL")
                sw_disp_va = alloc_scr_meta(sw_disp_blob, "DISP_CLASSIC_LCD_2LEVEL")
                sw_node_va = alloc_scr_meta(
                    clone_menu_node(SCREEN_SETUP_SUB_BG_NODE_VA, sw_item, sw_val_va, sw_disp_va, CLASSIC_LCD_NODE_ID),
                    "NODE_CLASSIC_LCD_SCREEN_SETUP",
                )
                scr_insertions = [
                    (
                        SCREEN_SETUP_SUB_BG_KEY,
                        SCREEN_SETUP_CLASSIC_LCD_KEY,
                        sw_node_va,
                        (0x05D3, 0, classic_lcd_msg_ids["title"], 0, 0, 0, 0, 0, 0, 0, 0, 0),
                    ),
                ]
                # 若同时开启 XPan，则合并为单次 SCREEN_SETUP 扩容以节省 Entry2 空间
                if experimental_xpan:
                    xpan_disp_blob = b"".join([
                        struct.pack("<12I", 0, xpan_msg_ids["crop"], xpan_msg_ids["crop_help"], *([0] * 9)),
                        struct.pack("<12I", 0, xpan_msg_ids["mask"], xpan_msg_ids["mask_help"], *([0] * 9)),
                        struct.pack("<12I", 0, MSG_FUJI_OFF,         xpan_msg_ids["off_help"],  *([0] * 9)),
                        struct.pack("<12I", *([0xFFFFFFFF] * 12)),
                    ])
                    xpan_disp_va = alloc_seg1_ro(xpan_disp_blob, "DISP_XPAN_3LEVEL")
                    xpan_node_va = alloc_seg1_ro(
                        clone_menu_node(SCREEN_SETUP_SUB_BG_NODE_VA, xpan_mod.XPAN_ITEM_ID,
                                        sub_val_3level_va, xpan_disp_va, xpan_mod.XPAN_NODE_ID),
                        "NODE_XPAN_SCREEN_SETUP",
                    )
                    scr_insertions.append((
                        SCREEN_SETUP_CLASSIC_LCD_KEY,
                        xpan_mod.SCREEN_SETUP_XPAN_KEY,
                        xpan_node_va,
                        (0x05D3, 0, xpan_msg_ids["title"], 0, 0, 0, 0, 0, 0, 0, 0, 0),
                    ))
                scr_val_blob, scr_disp_blob = expand_parent_menu_tables(
                    buf, SCREEN_SETUP_OLD_VAL, SCREEN_SETUP_OLD_DISP, scr_insertions,
                )
                new_scr_val_va = alloc_scr_meta(scr_val_blob, "NEW_SCREEN_SETUP_VAL")
                new_scr_disp_va = alloc_entry2(scr_disp_blob, "NEW_SCREEN_SETUP_DISP")
                base.wr_u32(buf, SCREEN_SETUP_NODE_VA + 0x14, new_scr_val_va,
                            expected=SCREEN_SETUP_OLD_VAL, desc="SCREEN_SETUP val_ptr")
                base.wr_u32(buf, SCREEN_SETUP_NODE_VA + 0x18, new_scr_disp_va,
                            expected=SCREEN_SETUP_OLD_DISP, desc="SCREEN_SETUP disp_ptr")
                screen_setup_expanded = True
                menu_switch_meta = {
                    "item_id": hex(sw_item),
                    "nvram_main_off": hex(sw_off),
                    "nvram_va": hex(top_lcd_classic.CLASSIC_LCD_NVRAM_VA),
                    "read_stub_va": hex(r_sw_va),
                    "write_stub_va": hex(w_sw_va),
                    "node_va": hex(sw_node_va),
                    "screen_setup_val_va": hex(new_scr_val_va),
                    "screen_setup_disp_va": hex(new_scr_disp_va),
                    "msg_ids": {k: hex(v) for k, v in classic_lcd_msg_ids.items()},
                }

            entry2_pack_va = (entry2_cursor + 3) & ~3
            open_theme_bundle = None
            open_theme_pack_va = entry2_pack_va
            bitmap_prepare_blob = top_lcd_classic.build_s2_bitmap_prepare(
                seg1_head_cursor, entry2_pack_va, film_count=film_total,
            )
            builtin_pack_len = sum(
                len(top_lcd_classic.fb_lz.lz_compress(
                    top_lcd_classic.assets.render_vintage_film_bitmap(mode_id, film_count=film_total)
                ))
                for _slot, mode_id, *_rest in top_lcd_classic.active_vintage_specs(film_total)
            ) + film_total * 4
            builtin_pack_len = (builtin_pack_len + 3) & ~3
            if theme_pkg is not None:
                open_theme_bundle = open_theme.build_open_theme_bundle(
                    buf,
                    theme_pkg,
                    film_total,
                    entry2_pack_va=entry2_pack_va,
                    bitmap_prepare_va=0,
                    package_sha256=hashlib.sha256(theme_data).hexdigest(),
                    builtin_pack_bytes=builtin_pack_len,
                )
                open_theme_pack_va = int(open_theme_bundle["meta"]["entry2_pack_va"], 16)
                bitmap_prepare_blob = open_theme.build_open_theme_bitmap_prepare(
                    seg1_head_cursor,
                    entry2_pack_va,
                    builtin_film_count=film_total,
                    theme_resource_count=open_theme_bundle["meta"]["resource_count"],
                    theme_ptr_table_va=open_theme_pack_va,
                )
            bitmap_prepare_va = alloc_seg1_head(bitmap_prepare_blob, "CLASSIC_LCD_S2_BITMAP_PREPARE")
            s2_res = top_lcd_classic.build_s2_vintage_bundle(
                buf,
                seg0_cursor,
                entry2_pack_va,
                film_total,
                bitmap_prepare_va=bitmap_prepare_va,
                films_for_32x26=films if experimental_top_lcd_film else None,
                dynamic_toggle=dyn_toggle,
                with_exposure_bar=True,
                extra_descriptors=[
                    (int(info["glyph_id"], 16), 128, 128, top_lcd_classic.S2_DECOMP_BUF_VA)
                    for info in open_theme_bundle["meta"]["resources"].values()
                ] if open_theme_bundle else [],
            )
            alloc_seg0_code(s2_res["lookup_code"], "CLASSIC_LCD_LOOKUP_STUBS")
            actual_pack_va = alloc_entry2(s2_res["entry2_pack_blob"], "CLASSIC_LCD_S2_LZ_PACK")
            if open_theme_bundle is not None:
                actual_open_theme_pack_va = alloc_entry2(open_theme_bundle["entry2_pack_blob"], "OPEN_THEME_LZ_PACK")
                if actual_open_theme_pack_va != open_theme_pack_va:
                    raise ValueError(f"开放主题压缩包地址偏移异常: {actual_open_theme_pack_va:#x} != {open_theme_pack_va:#x}")
            if actual_pack_va != entry2_pack_va:
                raise ValueError(f"S3 压缩包地址偏移异常: {actual_pack_va:#x} != {entry2_pack_va:#x}")
            base.wr_zero_cave(
                buf, top_lcd_classic.SEG0_TAIL_START, top_lcd_classic.SEG0_TAIL_END,
                s2_res["seg0_tail_va"], s2_res["seg0_tail_blob"], "CLASSIC_LCD_SEG0_TAIL",
            )
            seg0_tail_cursor = max(seg0_tail_cursor, s2_res["seg0_tail_va"] + len(s2_res["seg0_tail_blob"]))
            base.wr_zero_cave(
                buf, top_lcd_classic.SEG2_TAIL_START, top_lcd_classic.SEG2_TAIL_END,
                s2_res["seg2_tail_va"], s2_res["seg2_tail_blob"], "CLASSIC_LCD_SEG2_TAIL",
            )
            # S2/S3 在 SEG2_TAIL_CAVE 预留了 [0x030DB300..0x030DBB00) 作为 2,048 B 运行时解压缓冲区，须完整避让
            seg2_tail_cursor = max(
                seg2_tail_cursor,
                s2_res["seg2_tail_va"] + len(s2_res["seg2_tail_blob"]),
                top_lcd_classic.S2_DECOMP_BUF_VA + 2048,
            )
            mode_map_va = alloc_seg1_ro(s2_res["mode_map_blob"], "CLASSIC_LCD_S2_MODE_MAP")
            char_tables_va = alloc_seg1_ro(s2_res["char_tables_blob"], "CLASSIC_LCD_S3_CHAR_TABLES")
            if open_theme_bundle is not None:
                theme_map_va = alloc_seg1_ro(open_theme_bundle["mode_map_blob"], "OPEN_THEME_MODE_MAP")
            s2_hook_blob, s2_hook_patches = top_lcd_classic.build_s2_dispatch_hook(
                seg1_head_cursor,
                mode_map_va,
                dynamic_toggle=dyn_toggle,
                char_tables_va=char_tables_va,
                theme_map_va=theme_map_va if open_theme_bundle else None,
                theme_first_glyph=open_theme.first_theme_glyph(film_total) if open_theme_bundle else None,
                film_count=film_total,
            )
            s2_hook_va = alloc_seg1_head(s2_hook_blob, "CLASSIC_LCD_S3_DISPATCH")
            all_lcd_patches = [*s2_res["lookup_patches"], *s2_hook_patches]
            classic_lcd_info = dict(s2_res["meta"])
            classic_lcd_info["mode_map_va"] = hex(mode_map_va)
            classic_lcd_info["char_tables_va"] = hex(char_tables_va)
            classic_lcd_info["dispatch_hook_va"] = hex(s2_hook_va)
            classic_lcd_info["dispatch_hook_bytes"] = len(s2_hook_blob)
            classic_lcd_info["bitmap_prepare_va"] = hex(bitmap_prepare_va)
            classic_lcd_info["bitmap_prepare_bytes"] = len(bitmap_prepare_blob)
            if open_theme_bundle is not None:
                classic_lcd_info["open_theme"] = {
                    **open_theme_bundle["meta"],
                    "mode_map_va": hex(theme_map_va),
                    # bundle 构建时 bitmap_prepare 尚未分配，这里回填真实地址
                    "bitmap_prepare_va": hex(bitmap_prepare_va),
                }
            classic_lcd_info["menu_switch"] = menu_switch_meta
            merged_32 = s2_res["meta"]["merged_32x26_films"]

        if experimental_top_lcd_film:
            if classic_lcd_mode == "diag":
                templates_32_va = alloc_entry2(top_lcd.build_templates(buf, films), "TOP_LCD_FILM_TEMPLATES")
            sel_probe, _ = top_lcd.build_selectors(SEG1_HEAD_CAVE_START, films, templates_32_va)
            sel_slot, sel_va = pick_seg1_exec_slot(len(sel_probe))
            selectors, selector_patches = top_lcd.build_selectors(sel_va, films, templates_32_va)
            commit_seg1_exec_slot(sel_slot, selectors, "TOP_LCD_FILM_SELECTORS")
            all_lcd_patches.extend(selector_patches)
            top_lcd_info = {
                "merged_into_classic_lcd": True,
                "selector_va": hex(sel_va),
                "templates_va": hex(templates_32_va),
                "glyph_ids": {k: v["glyph_id"] for k, v in merged_32.items()},
            }
        for va, old, new, desc in all_lcd_patches:
            base.wr_u32(buf, va, new, expected=old, desc=desc)
    elif experimental_top_lcd_film:
        resources, resource_patches, top_lcd_info = top_lcd.build_resources(seg0_cursor, films)
        alloc_seg0_code(resources, "TOP_LCD_FILM_RESOURCES")
        templates_va = alloc_entry2(top_lcd.build_templates(buf, films), "TOP_LCD_FILM_TEMPLATES")
        selectors, selector_patches = top_lcd.build_selectors(seg1_head_cursor, films, templates_va)
        top_lcd_info['selector_va'] = hex(alloc_seg1_head(selectors, "TOP_LCD_FILM_SELECTORS"))
        top_lcd_info['templates_va'] = hex(templates_va)
        for va, old, new, desc in (*resource_patches, *selector_patches):
            base.wr_u32(buf, va, new, expected=old, desc=desc)

    # 若启用 XPan 或 AF-Boost，在纯可执行 SEG0_CODE_CAVE 预构建共享 Main-only NVRAM R/W 桩组，
    # 并在 seg1.rodata 构造全列对称的设置菜单 3 档 ConvTable（col0/col1/col2 均有效，兼容设置菜单全路径）
    # （绝不向 XN=1 的 SEG0_TAIL_CAVE 放入任何指令！）
    shared_nvram_entries: dict[str, tuple[int, int]] = {}
    conv_3level_setup_va: int | None = None
    if experimental_xpan or experimental_af_boost:
        conv_3level_setup_blob = struct.pack(
            "<16I",
            0, 0, 0, 1,
            1, 1, 1, 2,
            2, 2, 2, 3,
            0xFFFF, 0xFFFF, 0xFFFF, 0xFFFF,
        )
        conv_3level_setup_va = alloc_seg1_ro(conv_3level_setup_blob, "CONV_3LEVEL_SETUP_MENU")
        nv_specs: list[tuple[str, int, int]] = []
        if experimental_xpan:
            nv_specs.append(("xpan", xpan_mod.XPAN_MAIN_OFF, 2))
        if experimental_af_boost:
            nv_specs.append(("af_boost", af_boost_mod.AF_BOOST_MAIN_OFF, 2))
        nv_blob, shared_nvram_entries = build_seg0_nvram_main_only_shared_bundle(seg0_cursor, nv_specs)
        alloc_seg0_code(nv_blob, "NVRAM_RW_SHARED_XPAN_AF")

    # 实验性模块：XPan 65:24 宽画幅（0=关 / 1=仅遮幅 / 2=65:24直出）
    xpan_info = None
    if experimental_xpan:
        x_item = xpan_mod.XPAN_ITEM_ID
        x_off = xpan_mod.XPAN_MAIN_OFF
        assert conv_3level_setup_va is not None
        base.wr_u32(buf, SEG0_CONV_INDEX_VA + x_item * 4, conv_3level_setup_va,
                    expected=0, desc="Conv[0x04B] XPan 65:24")
        r_x_va, w_x_va = shared_nvram_entries["xpan"]
        base.wr_u32(buf, SEG0_NVRAM_READ_TBL + (x_item - 1) * 4, r_x_va,
                    expected=SEG0_NVRAM_R_DEFAULT, desc="NV_R[0x04B] XPan 65:24")
        base.wr_u32(buf, SEG0_NVRAM_WRITE_TBL + (x_item - 1) * 4, w_x_va,
                    expected=SEG0_NVRAM_W_DEFAULT, desc="NV_W[0x04B] XPan 65:24")

        if not screen_setup_expanded:
            xpan_disp_blob = b"".join([
                struct.pack("<12I", 0, xpan_msg_ids["crop"], xpan_msg_ids["crop_help"], *([0] * 9)),
                struct.pack("<12I", 0, xpan_msg_ids["mask"], xpan_msg_ids["mask_help"], *([0] * 9)),
                struct.pack("<12I", 0, MSG_FUJI_OFF,         xpan_msg_ids["off_help"],  *([0] * 9)),
                struct.pack("<12I", *([0xFFFFFFFF] * 12)),
            ])
            xpan_disp_va = alloc_seg1_ro(xpan_disp_blob, "DISP_XPAN_3LEVEL")
            xpan_node_va = alloc_seg1_ro(
                clone_menu_node(SCREEN_SETUP_SUB_BG_NODE_VA, x_item,
                                sub_val_3level_va, xpan_disp_va, xpan_mod.XPAN_NODE_ID),
                "NODE_XPAN_SCREEN_SETUP",
            )
            scr_val_blob, scr_disp_blob = expand_parent_menu_tables(
                buf, SCREEN_SETUP_OLD_VAL, SCREEN_SETUP_OLD_DISP,
                [(SCREEN_SETUP_SUB_BG_KEY, xpan_mod.SCREEN_SETUP_XPAN_KEY, xpan_node_va,
                  (0x05D3, 0, xpan_msg_ids["title"], 0, 0, 0, 0, 0, 0, 0, 0, 0))],
            )
            new_scr_val_va = alloc_seg1_ro(scr_val_blob, "NEW_SCREEN_SETUP_VAL_XPAN")
            new_scr_disp_va = alloc_seg1_ro(scr_disp_blob, "NEW_SCREEN_SETUP_DISP_XPAN")
            base.wr_u32(buf, SCREEN_SETUP_NODE_VA + 0x14, new_scr_val_va,
                        expected=SCREEN_SETUP_OLD_VAL, desc="SCREEN_SETUP val_ptr (XPan)")
            base.wr_u32(buf, SCREEN_SETUP_NODE_VA + 0x18, new_scr_disp_va,
                        expected=SCREEN_SETUP_OLD_DISP, desc="SCREEN_SETUP disp_ptr (XPan)")

        # seg0 XPan 4 钩子全部放入纯可执行 SEG0_CODE_CAVE (flags=R|X)
        xpan_seg0_blob, xpan_seg0_patches, xpan_seg0_map = xpan_mod.build_seg0_xpan_stubs(seg0_cursor)
        xpan_seg0_va = alloc_seg0_code(xpan_seg0_blob, "XPAN_SEG0_STUBS")
        # seg2 XPan 遮幅钩子放入纯可执行 SEG1_TEXT_TAIL (flags=R|X，距 0x02792070 仅 -12.4 MB，单条 BL 直达)
        xpan_seg2_blob, xpan_seg2_patches = xpan_mod.build_seg2_xpan_overlay_stub(seg1_text_tail_cursor)
        xpan_seg2_va = alloc_seg1_text_tail(xpan_seg2_blob, "XPAN_SEG2_OVERLAY_STUB")
        for va, old, new, desc in (*xpan_seg0_patches, *xpan_seg2_patches):
            base.wr_u32(buf, va, new, expected=old, desc=desc)
        xpan_info = {
            "item_id": hex(x_item),
            "nvram_main_off": hex(x_off),
            "nvram_va": hex(xpan_mod.XPAN_NVRAM_VA),
            "read_stub_va": hex(r_x_va),
            "write_stub_va": hex(w_x_va),
            "node_va": hex(xpan_node_va),
            "seg0_stub_va": hex(xpan_seg0_va),
            "seg0_stub_bytes": len(xpan_seg0_blob),
            "seg2_stub_va": hex(xpan_seg2_va),
            "seg2_stub_bytes": len(xpan_seg2_blob),
            "entries": {k: hex(v) for k, v in xpan_seg0_map.items()},
            "msg_ids": {k: hex(v) for k, v in xpan_msg_ids.items()},
        }

    # 实验性模块：AF 增能提速（0=关 / 1=开(全时BOOST)，挂载于「设置 → 电源管理」，无闪屏）
    af_boost_info = None
    if experimental_af_boost:
        a_item = af_boost_mod.AF_BOOST_ITEM_ID
        a_off = af_boost_mod.AF_BOOST_MAIN_OFF
        assert conv_3level_setup_va is not None
        base.wr_u32(buf, SEG0_CONV_INDEX_VA + a_item * 4, conv_3level_setup_va,
                    expected=0, desc="Conv[0x04C] AF Speed Boost")
        r_a_va, w_a_va = shared_nvram_entries["af_boost"]
        base.wr_u32(buf, SEG0_NVRAM_READ_TBL + (a_item - 1) * 4, r_a_va,
                    expected=SEG0_NVRAM_R_DEFAULT, desc="NV_R[0x04C] AF Speed Boost")
        base.wr_u32(buf, SEG0_NVRAM_WRITE_TBL + (a_item - 1) * 4, w_a_va,
                    expected=SEG0_NVRAM_W_DEFAULT, desc="NV_W[0x04C] AF Speed Boost")

        af_val_blob = struct.pack("<6I", 1, 0, 0, 0, 0x7FFFFFFE, 0)
        af_disp_blob = b"".join([
            struct.pack("<12I", 0, af_boost_msg_ids["on"], af_boost_msg_ids["on_help"],  *([0] * 9)),
            struct.pack("<12I", 0, MSG_FUJI_OFF,           af_boost_msg_ids["off_help"], *([0] * 9)),
            struct.pack("<12I", *([0xFFFFFFFF] * 12)),
        ])
        af_val_va = alloc_seg1_ro(af_val_blob, "SUB_VAL_AF_BOOST_2LEVEL")
        af_disp_va = alloc_seg1_ro(af_disp_blob, "DISP_AF_BOOST_2LEVEL")
        af_node_va = alloc_seg1_ro(
            clone_menu_node(af_boost_mod.POWER_MGMT_PERF_NODE_VA, a_item,
                            af_val_va, af_disp_va, af_boost_mod.AF_BOOST_NODE_ID),
            "NODE_AF_BOOST_POWER_MGMT",
        )
        pm_val_blob, pm_disp_blob = expand_parent_menu_tables(
            buf, af_boost_mod.POWER_MGMT_OLD_VAL, af_boost_mod.POWER_MGMT_OLD_DISP,
            [(af_boost_mod.POWER_MGMT_PERF_KEY, af_boost_mod.POWER_MGMT_AF_BOOST_KEY, af_node_va,
              (0x05D5, 0, af_boost_msg_ids["title"], 0, 0, 0, 0, 0, 0, 0, 0, 0))],
        )
        new_pm_val_va = alloc_seg1_ro(pm_val_blob, "NEW_POWER_MGMT_VAL")
        new_pm_disp_va = alloc_seg1_ro(pm_disp_blob, "NEW_POWER_MGMT_DISP")
        base.wr_u32(buf, af_boost_mod.POWER_MGMT_NODE_VA + 0x14, new_pm_val_va,
                    expected=af_boost_mod.POWER_MGMT_OLD_VAL, desc="POWER_MGMT val_ptr")
        base.wr_u32(buf, af_boost_mod.POWER_MGMT_NODE_VA + 0x18, new_pm_disp_va,
                    expected=af_boost_mod.POWER_MGMT_OLD_DISP, desc="POWER_MGMT disp_ptr")

        # seg0 AF-Boost 钩子放入纯可执行 SEG0_CODE_CAVE (flags=R|X)，不挂 0x01A38D78 避免闪屏
        af_seg0_blob, af_seg0_patches = af_boost_mod.build_seg0_af_boost_stub(seg0_cursor)
        af_seg0_va = alloc_seg0_code(af_seg0_blob, "AF_BOOST_SEG0_STUB")
        for va, old, new, desc in af_seg0_patches:
            base.wr_u32(buf, va, new, expected=old, desc=desc)
        af_boost_info = {
            "item_id": hex(a_item),
            "nvram_main_off": hex(a_off),
            "nvram_va": hex(af_boost_mod.AF_BOOST_NVRAM_VA),
            "read_stub_va": hex(r_a_va),
            "write_stub_va": hex(w_a_va),
            "node_va": hex(af_node_va),
            "power_mgmt_val_va": hex(new_pm_val_va),
            "power_mgmt_disp_va": hex(new_pm_disp_va),
            "seg0_stub_va": hex(af_seg0_va),
            "seg0_stub_bytes": len(af_seg0_blob),
            "msg_ids": {k: hex(v) for k, v in af_boost_msg_ids.items()},
        }

    # 硬保护：不得侵入快启 Stage-B LZ77 空洞 0x00E78EC0
    if seg0_cursor > 0x00E78EC0:
        raise ValueError(f"SEG0_CODE_CAVE 越过快启 Stage-B 入口 0x00E78EC0: {seg0_cursor:#x}")

    # 实验性模块：实体 AE-L 一键无线速传（支持与 --quick-movie 链式共存，100% 放入实锤 R|X 的 seg1.text 空洞）
    ael_wlan_info = None
    chained_ael_down: tuple[int, int] | None = None
    chained_ael_up: tuple[int, int] | None = None
    if ael_wlan_shortcut:
        ael_probe_code, _ = ael_wlan.build_ael_wlan_stubs(SEG1_TEXT_TAIL_A_START)
        ael_slot, ael_stub_va = pick_seg1_exec_slot(len(ael_probe_code))
        ael_code, ael_patches = ael_wlan.build_ael_wlan_stubs(ael_stub_va)
        commit_seg1_exec_slot(ael_slot, ael_code, "AEL_WLAN_SHORTCUT_STUBS")
        for va, old, new, desc in ael_patches:
            base.wr_u32(buf, va, new, expected=old, desc=desc)
            if va == quick_movie.SHOOT_AEL_DOWN_VA:
                chained_ael_down = (quick_movie.decode_branch_target(va, new), new)
            elif va == quick_movie.SHOOT_AEL_UP_VA:
                chained_ael_up = (quick_movie.decode_branch_target(va, new), new)
        ael_wlan_info = {
            "stub_va": hex(ael_stub_va),
            "stub_cave": ael_slot,
            "stub_size": len(ael_code),
            "hooks": [hex(va) for va, _, _, _ in ael_patches],
        }

    # 实验性模块：静态拍照档组合快捷键一键录像（默认按住副 LCD 背光键 + AE-L，100% 放入实锤 R|X 的 seg1.text 空洞）
    quick_movie_info = None
    if quick_movie_shortcut:
        qm_probe_code, _, _ = quick_movie.build_quick_movie_stubs(
            SEG1_TEXT_TAIL_START,
            mod_key=quick_movie_mod_key,
            chained_down_entry=chained_ael_down[0] if chained_ael_down else None,
            chained_down_expected=chained_ael_down[1] if chained_ael_down else None,
            chained_up_entry=chained_ael_up[0] if chained_ael_up else None,
            chained_up_expected=chained_ael_up[1] if chained_ael_up else None,
        )
        qm_slot, qm_stub_va = pick_seg1_exec_slot(len(qm_probe_code))
        qm_code, qm_patches, _qm_labels = quick_movie.build_quick_movie_stubs(
            qm_stub_va,
            mod_key=quick_movie_mod_key,
            chained_down_entry=chained_ael_down[0] if chained_ael_down else None,
            chained_down_expected=chained_ael_down[1] if chained_ael_down else None,
            chained_up_entry=chained_ael_up[0] if chained_ael_up else None,
            chained_up_expected=chained_ael_up[1] if chained_ael_up else None,
        )
        commit_seg1_exec_slot(qm_slot, qm_code, "QUICK_MOVIE_SHORTCUT_STUBS")
        # 强校验运行期 3 字节 RW 状态槽在镜像中保持全零（位于 SEG2_TAIL_CAVE 尾余 0x030DBB00，不占快启体积）
        if any(buf[quick_movie.QM_STATE_VA : quick_movie.QM_STATE_VA + 4]):
            raise ValueError(f"QUICK_MOVIE 运行期状态槽 {quick_movie.QM_STATE_VA:#x} 非全零，存在冲突！")
        for va, old, new, desc in qm_patches:
            base.wr_u32(buf, va, new, expected=old, desc=desc)
        quick_movie_info = {
            "stub_va": hex(qm_stub_va),
            "stub_cave": qm_slot,
            "stub_size": len(qm_code),
            "mod_key": quick_movie_mod_key,
            "mod_key_code": hex(quick_movie.resolve_mod_key(quick_movie_mod_key)),
            "chained_with_ael_wlan": chained_ael_down is not None,
            "state_va": hex(quick_movie.QM_STATE_VA),
            "hooks": [hex(va) for va, _, _, _ in qm_patches],
        }

    ffboot_out.parent.mkdir(parents=True, exist_ok=True)
    ffboot_out.write_bytes(buf)

    return {
        "output_sha256": hashlib.sha256(buf).hexdigest(),
        "output_size": len(buf),
        "total_icons": total_icons,
        "experimental_films": [f["title"] for f in extra_films],
        "standby_seconds": standby_seconds,
        "experimental_top_lcd_film": top_lcd_info,
        "experimental_classic_lcd": classic_lcd_info,
        "experimental_xpan": xpan_info,
        "experimental_af_boost": af_boost_info,
        "ael_wlan_shortcut": ael_wlan_info,
        "quick_movie_shortcut": quick_movie_info,
        "distinct_effect_help": distinct_effect_help,
        "max_ico_id": hex(0xFF000000 | max_ico_id),
        "max_msg_id": hex(max_msg_id),
        "gvff_free_bytes": base.GVFF_CAVE_END - gvff_cursor,
        "entry2_free_bytes": ENTRY2_CAVE_END - entry2_cursor,
        "seg0_code_free_bytes": 0x00E78EC0 - seg0_cursor,
        "seg0_tail_free_bytes": top_lcd_classic.SEG0_TAIL_END - seg0_tail_cursor,
        "seg1_head_free_bytes": SEG1_HEAD_CAVE_END - seg1_head_cursor,
        "seg1_text_tail_a_free_bytes": SEG1_TEXT_TAIL_A_END - seg1_text_tail_a_cursor,
        "seg1_text_tail_free_bytes": SEG1_TEXT_TAIL_END - seg1_text_tail_cursor,
        "seg1_ro_free_bytes": SEG1_RO_CAVE_END - seg1_ro_cursor,
        "seg2_tail_free_bytes": top_lcd_classic.SEG2_TAIL_END - seg2_tail_cursor,
        "stage_c": {
            "cce_item_id": hex(CCE_ITEM_ID),
            "ccfxb_item_id": hex(CCFXB_ITEM_ID),
            "r_cce_va": hex(r_cce_va),
            "w_cce_va": hex(w_cce_va),
            "r_ccfxb_va": hex(r_ccfxb_va),
            "w_ccfxb_va": hex(w_ccfxb_va),
            "new_cap_index_va": hex(new_cap_index_va),
            "new_c17_wl_va": hex(new_c17_wl_va),
            "stub_mat_va": hex(stub_mat_va),
            "stub_curve_va": hex(stub_curve_va),
            "stub_still_va": hex(stub_still_va),
            "msg_ids": {
                "cce_title": hex(msg_cce_title), "cce_desc": hex(msg_cce_desc),
                "ccfxb_title": hex(msg_ccfxb_title), "ccfxb_desc": hex(msg_ccfxb_desc),
            },
        },
        "stage_a": {
            "stub_va": hex(stub_stage_a_va) if stub_stage_a_va is not None else None,
            "half_step_ico_ids": {str(k): hex(v) for k, v in half_step_ico_ids.items()},
            "half_step_msg_ids": {str(k): hex(v) for k, v in half_step_msg_ids.items()},
        },
        "stage_b": {
            "params_va": hex(data_stage_b_params_va),
            "stub_va": hex(stub_stage_b_va),
            "new_wb_conv_va": hex(new_wb_conv_va),
            "new_wb_cap_va": hex(new_wb_cap_va),
            "ico_ids": {k: hex(v) for k, v in wb_ico_ids.items()},
            "msg_ids": {
                "wa_title": hex(msg_wa_title), "wa_desc": hex(msg_wa_desc),
                "aa_title": hex(msg_aa_title), "aa_desc": hex(msg_aa_desc),
            },
        },
    }


def export_ultimate_config(gfx_dat: Path, out_json: Path, use_chinese: bool = True) -> None:
    nc_curves_rgb, _ = base.extract_gfx50s_nc_assets(gfx_dat)
    films = base.default_custom_film_specs(nc_curves_rgb, use_chinese=use_chinese)
    doc = {
        "films": {
            f["key"]: {
                "title": f["title"], "comment": f["comment"],
                "matrix_q10": f["matrix_q10"], "curves_rgb": f["curves_rgb"],
            }
            for f in films
        },
        "stage_c": default_stage_c_config(use_chinese=use_chinese),
        "stage_b": default_stage_b_config(use_chinese=use_chinese),
    }
    out_json.write_text(json.dumps(doc, indent=2, ensure_ascii=False), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("ffboot_in", type=Path, help="原版 X-H1 2.15 ffboot.bin")
    parser.add_argument("-o", "--output", type=Path, required=True, help="输出打完补丁的 ffboot.bin")
    parser.add_argument("--gfx-dat", type=Path, default=SCRIPT_DIR / "GXUP0001.DAT")
    parser.add_argument("--en", action="store_true", help="使用英文菜单文案（默认简体中文）")
    parser.add_argument("--config-json", type=Path, default=None, help="可选：自定义调色参数 JSON")
    parser.add_argument("--imaging-test", action="store_true", help="29 款黑白及半按白平衡实验")
    parser.add_argument("--standby-seconds", type=int, choices=(0, *standby.TIMEOUTS), default=0,
                        help="实验性拍摄熄屏待机时间（默认关闭）")
    tone_group = parser.add_mutually_exclusive_group()
    tone_group.add_argument("--stock-tone", action="store_true", help="使用原厂整数档高光和阴影，兼容旧版半档设置")
    tone_group.add_argument("--tone-main-menu-only", action="store_true",
                            help="保留主菜单及 C1–C7 的半档高光与阴影，Q 使用整数档")
    parser.add_argument("--export-json", type=Path, default=None, help="导出完整可调参 JSON")
    parser.add_argument("--experimental-top-lcd-film", action="store_true",
                        help="实验性照片肩屏胶片标识（默认关闭，真机待测）")
    parser.add_argument("--experimental-classic-lcd", action="store_true",
                        help="实验性复古胶卷肩屏补丁（默认关闭，含 22 款 128×128 复古标签与动态原厂切换）")
    parser.add_argument("--experimental-open-theme", action="store_true",
                        help="构建时导入 .xh1theme（需与 --experimental-classic-lcd 同用）")
    parser.add_argument("--theme-package", type=Path, help=".xh1theme 包路径")
    parser.add_argument("--meta-json", type=Path, default=None,
                        help="可选：把本次构建的完整元数据（含开放主题地址）写出为 JSON")
    parser.add_argument("--classic-lcd-mode", choices=top_lcd_classic.CLASSIC_MODES, default="vintage",
                        help="配合 --experimental-classic-lcd 使用：vintage（默认，含副屏胶片槽动态切换）/ vintage-always / diag（S1诊断）")
    parser.add_argument("--distinct-effect-help", action="store_true",
                        help="修正色彩效果/彩色铬蓝三档帮助文字（默认关闭，单独对照）")
    parser.add_argument("--experimental-xpan", action="store_true",
                        help="实验性 XPan 65:24 宽画幅（屏幕设置原生 3 档开关：关 / 仅遮幅 / 65:24直出，默认关闭）")
    parser.add_argument("--experimental-af-boost", action="store_true",
                        help="实验性 AF 增能提速（电源管理原生 3 档开关：关 / 全时BOOST / 极速AF+100fps，默认关闭）")
    parser.add_argument("--ael-wlan", action="store_true",
                        help="将实体 AE-L 键改为拍摄/回放一键无确认开启无线通信快捷键（默认关闭）")
    parser.add_argument("--quick-movie", action="store_true",
                        help="实验性静态档组合快捷键一键录像（默认关闭；按住修饰键 + AE-L 切入临时电影态自动录像，停录自动回拍照）")
    parser.add_argument("--quick-movie-mod", choices=tuple(quick_movie.MOD_KEY_PRESETS),
                        default=quick_movie.DEFAULT_MOD_KEY,
                        help="配合 --quick-movie 使用的修饰键：top-lcd（默认，机顶副 LCD 背光键 0x003F）/ cmd1-push / cmd2-push")
    args = parser.parse_args()

    use_cn = not args.en
    if args.export_json is not None:
        export_ultimate_config(args.gfx_dat, args.export_json, use_chinese=use_cn)

    info = patch_ffboot_ultimate(args.ffboot_in, args.gfx_dat, args.output, use_chinese=use_cn,
                                config_override=args.config_json, standby_seconds=args.standby_seconds,
                                stock_tone=args.stock_tone, tone_main_menu_only=args.tone_main_menu_only,
                                experimental_top_lcd_film=args.experimental_top_lcd_film,
                                distinct_effect_help=args.distinct_effect_help,
                                experimental_classic_lcd=args.experimental_classic_lcd,
                                classic_lcd_mode=args.classic_lcd_mode,
                                experimental_open_theme=args.experimental_open_theme,
                                theme_package=args.theme_package, imaging_test=args.imaging_test,
                                experimental_xpan=args.experimental_xpan,
                                experimental_af_boost=args.experimental_af_boost,
                                ael_wlan_shortcut=args.ael_wlan,
                                quick_movie_shortcut=args.quick_movie,
                                quick_movie_mod_key=args.quick_movie_mod)
    print("=======================================================================")
    film_count = 20 + len(info["experimental_films"])
    tone = "原厂整数档" if args.stock_tone else "0.5 档"
    print(f"X-H1 2.15 Ultimate（{film_count} 款胶片 + 彩色铬蓝 + {tone}高光阴影 + 双优先 AWB）构建成功")
    if info["experimental_films"]:
        print("  实验胶片     " + " / ".join(info["experimental_films"]))
    if info["standby_seconds"]:
        print(f"  拍摄熄屏待机 {info['standby_seconds']} 秒（真机测试版）")
    if args.tone_main_menu_only:
        print("  半档入口     图像质量菜单与 C1–C7，Q 菜单采用原厂整数档")
    if info['experimental_top_lcd_film']:
        print(f"  肩屏实验     {json.dumps(info['experimental_top_lcd_film'], ensure_ascii=False)}")
    if info['experimental_classic_lcd']:
        summary = {k: v for k, v in info['experimental_classic_lcd'].items() if k not in ('vintage_films', 'diag_glyphs')}
        print(f"  复古肩屏     {json.dumps(summary, ensure_ascii=False)}")
    if info['experimental_xpan']:
        print(f"  XPan 65:24   {json.dumps(info['experimental_xpan'], ensure_ascii=False)}")
    if info['experimental_af_boost']:
        print(f"  AF 增能提速  {json.dumps(info['experimental_af_boost'], ensure_ascii=False)}")
    if info['ael_wlan_shortcut']:
        print(f"  AE-L 无线热键 {json.dumps(info['ael_wlan_shortcut'], ensure_ascii=False)}")
    if info['quick_movie_shortcut']:
        print(f"  一键录像热键 {json.dumps(info['quick_movie_shortcut'], ensure_ascii=False)}")
    if args.distinct_effect_help:
        print("  效果说明     强 / 弱 / 关使用独立帮助文字")
    print(f"  输出镜像     : {args.output} ({info['output_size']:,} B)")
    print(f"  SHA-256      : {info['output_sha256']}")
    print(f"  GVFF 图标    : {info['total_icons']} 个（上限 {info['max_ico_id']}）")
    print(f"  MSG_EXT 文案 : 上限 {info['max_msg_id']}")
    print(f"  空间余量     : GVFF={info['gvff_free_bytes']:,}B | Entry2={info['entry2_free_bytes']:,}B | "
          f"seg0={info['seg0_code_free_bytes']:,}B | seg1_head={info['seg1_head_free_bytes']:,}B | seg1_ro={info['seg1_ro_free_bytes']:,}B")
    print(f"  Stage C 坐标 : {json.dumps(info['stage_c'], ensure_ascii=False)}")
    print(f"  Stage A 坐标 : {json.dumps(info['stage_a'], ensure_ascii=False)}")
    print(f"  Stage B 坐标 : {json.dumps(info['stage_b'], ensure_ascii=False)}")
    if args.meta_json is not None:
        args.meta_json.parent.mkdir(parents=True, exist_ok=True)
        args.meta_json.write_text(json.dumps(info, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print("=======================================================================")


if __name__ == "__main__":
    main()
