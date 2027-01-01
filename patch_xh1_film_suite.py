#!/usr/bin/env python3
"""Fujifilm X-H1 (Ver. 2.15) 纯内存多胶片扩展套件构建脚本（独立新增 4 款，总计 20 款机内胶片模拟）。

核心特性（零刷机、0 覆盖原厂 16 款胶片、原生官方风矢量图标、全场景菜单、官方标准 EXIF）：
  1. 完整保留 X-H1 原厂全部 16 款胶片模拟（PROVIA / Velvia / ASTIA / Classic Chrome / PRO Neg / ETERNA / ACROS 等）。
  2. 独立新增 4 款富士后续新机经典胶片模拟：
     - CLASSIC Neg. (NC)          : UI=6,  MODE=19, BKUP=19, DevPara=17, EXIF=0x0800 (GFX 50S 4.52 原厂曲线 + 5 个官方 GVFF 图标)
     - ETERNA BLEACH BYPASS (EB)  : UI=2,  MODE=20, BKUP=20, DevPara=18, EXIF=0x0900 (高反差低饱和银盐漂白 + 5 个官方风 EB 图标)
     - NOSTALGIC Neg. (NN)        : UI=4,  MODE=21, BKUP=21, DevPara=19, EXIF=0x0A00 (琥珀暖高光怀旧负片 + 5 个官方风 NN 图标)
     - REALA ACE (RA)             : UI=27, MODE=22, BKUP=22, DevPara=20, EXIF=0x0B00 (硬朗暗部中性通透直出 + 5 个官方风 RA 图标)
  3. 架构级安全保证：
     - 帧级独立槽标识：利用已实锤全 ISP 0 占用的 2 字节对齐填充位 ctx[+0x91] 存储自定义槽 (0=原厂, 1..4=NC/EB/NN/RA)，
       mode_jump 入口自动清零防复用残留，支持胶片模拟包围 3 帧并发 0 串号；ctx[+0x52] 始终为合法槽 1 (0<=1<=13) 0 越界。
     - 同步修正 preset=1 的 2 张辅助表（0x01BA30E4 / 0x01BA3D94）由 Velvia 对齐至纯净负片 PRO Neg. Hi。
     - 4 张模式能力表 (0x264 主拍照/录像 + 0x26C/26D/26E 胶片包围) 扩容迁移至 GVFF 黄金空洞，完整放行 4 款新胶片。
     - UI Core 文本上限全量放行（27 处 0xF79->0xF8A、2 处 0xF78->0xF89，保留 0x029FFE70=0xF79 防主表越界），
       并采用实锤验证的富士内置字库内码 (<=0xFF 映射至 +0xE100)。
     - 切回原厂 2.15 时 NVRAM 100% 安全回退为 PROVIA，绝不崩溃。
  4. 支持 --export-json / --config-json 随时微调任意一款的曲线、3x3 Q10 色彩矩阵、名称与描述。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import struct
from collections.abc import Callable
from pathlib import Path

# ---------------------------------------------------------------------------
# 1. 官方母本常量与内存空洞布局
# ---------------------------------------------------------------------------
GFX50S_452_SHA256 = "6bbc740ec4c6fe410a24a2bba48fe5b1736cc221beb76827b838243b06cfa515"
GFX50S_SEG0_DAT_OFFSET = 0x23025C
GFX50S_CURVE_BANK_VA = 0x00FE8B54
GFX50S_SUPERIA_CURVE_IDS = (52, 53, 54)

GFX50S_GVFF_TBL_HDR_SIG_OFF = 0x014E3694
GFX50S_GVFF_TBL_OFF = GFX50S_GVFF_TBL_HDR_SIG_OFF + 8
GFX50S_GVFF_FILE_MINUS_VA = 0x0129025C
GFX50S_NC_ICONS = [
    ("OL",    676,  36, 36),
    ("INFO", 1183,  60, 30),
    ("MAIN", 1395,  36, 36),
    ("QMENU", 1508, 80, 48),
    ("VALS", 1716, 150, 42),
]

XH1_FFBOOT_MIN_SIZE = 51_232_768  # 0x030DC000
XH1_SEG0_BASE = 0x00B51000
XH1_SEG1_BASE = 0x0156D000
XH1_CURVE_BANK_VA = 0x00F13A78  # 动态查表用不到，直接从 X-H1 原厂曲线点生成

# GVFF 静态段预留尾区黄金空洞 [0x00614000..0x00620000) (48 KB，已验证全零 0 引用)
GVFF_CAVE_START   = 0x00614000
GVFF_CAVE_END     = 0x0061FFC0
NEW_ICO_EXT_VA    = 0x00614000  # 21 x 12 = 252 B (0xFF000BBB .. 0xFF000BCF)
NEW_MSG_EXT_VA    = 0x00614200  # 22 x 66 = 1452 B (0x0F75 .. 0x0F8A)
NEW_CAP_TABLES_VA = 0x00614800  # 4 张扩容能力表 (~1056 B)
NEW_DYNAMIC_START = 0x00614D00  # 20 个 GVFF 图标 (~32 KB) + 10 组扩容菜单 (~10 KB)

OLD_ICO_EXT_VA = 0x005B5E98
OLD_MSG_EXT_VA = 0x005B5AA8

ICO_EXT_BASE_REFS = [0x02A00038, 0x02A00094, 0x02A000F0, 0x02A0014C]
ICO_EXT_MAX_REFS = [
    # 上层 UI 控件图标绘制/度量上限检查 (5 处)
    0x0265823C, 0x02659E40, 0x0265A164, 0x0265A410, 0x0265ABE8,
    # 底层资源库 ICO_EXT 查找上限检查 (9 处)
    0x029FB0E4, 0x029FB19C, 0x029FFDC8, 0x02A0001C, 0x02A00078,
    0x02A000D4, 0x02A00130, 0x02A00284, 0x02A0037C,
]

MSG_EXT_BASE_REFS = [0x029FF8EC, 0x029FF97C, 0x029FFA58, 0x029FFAE4, 0x029FFB70, 0x029FFECC]
MSG_EXT_MAX_F79_REFS = [
    # 上层 UI 控件文本渲染/排版上限检查 (8 处)
    0x026581D0, 0x02658528, 0x02658DE0, 0x02659F30,
    0x0265A3A4, 0x0265AB7C, 0x026793D0, 0x026795F8,
    # 底层资源库 MSG/MSG_EXT 查找与度量上限检查 (19 处)
    0x029FA39C, 0x029FA658, 0x029FB0B8, 0x029FB13C, 0x029FB780, 0x029FC008,
    0x029FF8D0, 0x029FF960, 0x029FFA3C, 0x029FFAC8, 0x029FFB54, 0x029FFBC0,
    0x029FFC6C, 0x029FFD94, 0x029FFE28, 0x029FFEA8, 0x029FFF90,
    0x02A001AC, 0x02A002E0,
]  # 注：0x029FFE70 直接索引主语言表 [0x02D5B170]+r0*8，刻意保留原厂 0x0F79 防止主表越界
MSG_EXT_MAX_F78_REFS = [0x029F9550, 0x029FF9DC]

# seg0 ConvTable 基址
SEG0_CONV_INDEX_VA = 0x010D15B8
CONV_MAIN_BASE_VA = 0x00F28258
CONV_BKT_BASE_VA  = 0x00F1F540
FILM_MAIN_CONV_ITEMS = range(0x264, 0x26A)
FILM_BKT_CONV_ITEMS = range(0x26C, 0x272)
REALA_UI_ID = 27

# seg0 Capability Table 索引指针位置 (0x00F16D7C 数组中指向 4 张胶片能力表的指针)
CAP_TABLE_PTRS = [
    # (ptr_slot_va, old_table_va, new_flags_8bytes, desc)
    (0x00F16E88, 0x00F162D8, bytes([1, 1, 0, 1, 1, 1, 1, 1]), "CapMain(0x264) Still/Movie"),
    (0x00F17118, 0x00F174CC, bytes([0, 0, 0, 1, 1, 1, 1, 0]), "CapBkt1(0x26C) Bracket 1"),
    (0x00F17120, 0x00F175A4, bytes([0, 0, 0, 1, 1, 1, 1, 0]), "CapBkt2(0x26D) Bracket 2"),
    (0x00F17128, 0x00F1767C, bytes([0, 0, 0, 1, 1, 1, 1, 0]), "CapBkt3(0x26E) Bracket 3"),
]

# X-H1 seg1 关键原厂函数与挂钩点
XH1_BUILD_CURVE_1CH_VA = 0x01757390
XH1_STILL_CURVE_COPY_VA = 0x01757600
XH1_LV_CURVE_ENTRY_VA = 0x01754C08
XH1_LV_CURVE_PACK_VA = 0x017548CC
XH1_MATRIX_HOOK_VA = 0x01756CA4
XH1_MODE_JUMP_VA = 0x01761784
XH1_SETTING_READ_VA = 0x00C06810

# ctx[+0x91]: 实锤验证全 ISP 0 占用的 2 字节对齐填充字节 (0=原厂, 1=NC, 2=EB, 3=NN, 4=RA)
CTX_CUSTOM_SLOT_OFF = 0x91
CTX_PRESET_OFF = 0x52
PRESET_MODE_SAFE = 1  # 原废弃 FRAME_PRESETMODE_F1 (0 <= 1 <= 13，全部 14 列表零越界)

# seg1 .text 尾区全零空洞 [0x01B218E0..0x01B22000) (1,824 B)
SEG1_CAVE_START         = 0x01B218E0
SEG1_CAVE_END           = 0x01B21FE0
STUB_BUILD_CURVE_3CH_VA = 0x01B218E0  # ~148 B
STUB_STILL_COPY_3CH_VA  = 0x01B21980  # 148 B
STUB_MATRIX_HOOK_VA     = 0x01B21A20  # ~88 B
STUB_SWITCHES_VA        = 0x01B21A80  # 9 个跳板 (~260 B)
DATA_CURVES_VA          = 0x01B21BC0  # 4 x 168 B = 672 B (0x01B21BC0..0x01B21E60)
DATA_MATRICES_VA        = 0x01B21E80  # 4 x 20 B  = 80 B  (0x01B21E80..0x01B21ED0)

# preset=1 辅助表修正（原指向 Velvia，改为纯净负片 PRO Neg. Hi）
PRESET1_AUX_U16_PATCHES = [
    (0x01BA3D94 + 1 * 2, 0xF021, 0xF023, "aux_tbl_3d94[1] Velvia->ProNegHi"),
    (0x01BA30E4 + 0 * 28 + 2, 0xF4D7, 0xF4D9, "aux_tbl_30e4[0][1] Velvia->ProNegHi"),
    (0x01BA30E4 + 1 * 28 + 2, 0xF4E1, 0xF4E3, "aux_tbl_30e4[1][1] Velvia->ProNegHi"),
    (0x01BA30E4 + 2 * 28 + 2, 0xF4F5, 0xF4F7, "aux_tbl_30e4[2][1] Velvia->ProNegHi"),
    (0x01BA30E4 + 3 * 28 + 2, 0xF4EB, 0xF4ED, "aux_tbl_30e4[3][1] Velvia->ProNegHi"),
    (0x01BA30E4 + 4 * 28 + 2, 0xF509, 0xF50B, "aux_tbl_30e4[4][1] Velvia->ProNegHi"),
]

# X-H1 原厂曲线参考（用于生成 EB / NN / RA 初始标定曲线，均为标准 28 点 u14）
XH1_CURVE_PROVIA = [0, 197, 955, 1138, 1389, 1643, 1901, 2460, 3048, 3573, 4753, 5527, 6239, 7618, 8648, 9535, 10409, 11109, 11695, 12297, 12738, 13163, 13986, 14554, 15070, 15576, 16026, 16383]
XH1_CURVE_PNH    = [0, 13, 830, 1043, 1283, 1500, 1729, 2185, 2761, 3262, 4352, 5382, 6199, 7638, 8611, 9469, 10327, 11031, 11659, 12284, 12708, 13147, 14017, 14729, 15330, 15910, 16323, 16383]
XH1_CURVE_PNS    = [0, 1521, 1199, 1632, 1889, 2155, 2417, 2941, 3383, 3853, 4798, 5525, 6239, 7618, 8648, 9535, 10409, 11109, 11695, 12297, 12738, 13163, 13986, 14554, 15070, 15576, 16026, 16383]
XH1_CURVE_CC     = [0, 207, 977, 1126, 1369, 1588, 1814, 2270, 2806, 3271, 4351, 5250, 6037, 7620, 8865, 9813, 10763, 11421, 11995, 12575, 12988, 13386, 14157, 14679, 15183, 15619, 16056, 16383]


def _clamp_curve(vals: list[float]) -> list[int]:
    out = [max(0, min(16383, int(round(v)))) for v in vals]
    out[0] = 0
    out[27] = 16383
    for i in range(1, 27):
        if out[i] < out[i - 1]:
            out[i] = out[i - 1]
    return out


def _gauss(i: int, mu: float, sigma: float) -> float:
    t = i / 27.0
    return math.exp(-(((t - mu) / sigma) ** 2))


def default_custom_film_specs(nc_curves_rgb: tuple[list[int], list[int], list[int]], use_chinese: bool = False) -> list[dict]:
    """返回 4 款独立新增胶片的完整规格（严格对应 slot 1..4 -> MODE 19..22 -> EXIF 0x800..0xB00）。"""
    # EB (ETERNA Bleach Bypass)
    eb_base = [0.55 * XH1_CURVE_CC[i] + 0.45 * XH1_CURVE_PNH[i] for i in range(28)]
    eb_s = [-680.0 * _gauss(i, 0.25, 0.14) + 520.0 * _gauss(i, 0.62, 0.15) - 240.0 * _gauss(i, 0.88, 0.10) for i in range(28)]
    eb_r = _clamp_curve([eb_base[i] + eb_s[i] - 45.0 * _gauss(i, 0.22, 0.15) + 55.0 * _gauss(i, 0.72, 0.16) for i in range(28)])
    eb_g = _clamp_curve([eb_base[i] + eb_s[i] for i in range(28)])
    eb_b = _clamp_curve([eb_base[i] + eb_s[i] + 95.0 * _gauss(i, 0.24, 0.16) - 70.0 * _gauss(i, 0.74, 0.16) for i in range(28)])

    # NN (Nostalgic Neg.)
    nn_base = [0.60 * XH1_CURVE_PROVIA[i] + 0.40 * XH1_CURVE_PNS[i] for i in range(28)]
    nn_lift = [220.0 * _gauss(i, 0.16, 0.12) for i in range(28)]
    nn_r = _clamp_curve([nn_base[i] + nn_lift[i] - 90.0 * _gauss(i, 0.30, 0.12) + 640.0 * _gauss(i, 0.65, 0.18) for i in range(28)])
    nn_g = _clamp_curve([nn_base[i] + nn_lift[i] + 160.0 * _gauss(i, 0.65, 0.18) for i in range(28)])
    nn_b = _clamp_curve([nn_base[i] + nn_lift[i] - 110.0 * _gauss(i, 0.26, 0.14) - 430.0 * _gauss(i, 0.66, 0.19) for i in range(28)])

    # RA (REALA ACE)
    ra_base = [0.55 * XH1_CURVE_PNH[i] + 0.45 * XH1_CURVE_PROVIA[i] for i in range(28)]
    ra_d = [-140.0 * _gauss(i, 0.26, 0.14) + 120.0 * _gauss(i, 0.60, 0.16) for i in range(28)]
    ra_r = _clamp_curve([ra_base[i] + ra_d[i] for i in range(28)])
    ra_g = _clamp_curve([ra_base[i] + ra_d[i] for i in range(28)])
    ra_b = _clamp_curve([ra_base[i] + ra_d[i] - 35.0 * _gauss(i, 0.24, 0.14) for i in range(28)])

    return [
        {
            "key": "NC",
            "slot": 1,
            "ui_id": 6,          # 原废弃 UI_FILM_SIM_CHROME
            "bkup_id": 19,
            "mode_id": 19,
            "dev_id": 17,
            "ptp_id": 0x10,
            "exif_filmmode": 0x0800,
            "conv_expected_main": (6, 0x7FFFFFFE, 6, 0x7FFFFFFE),
            "conv_expected_bkt":  (6, 0x7FFFFFFE, 6, 0x7FFFFFFE),
            "insert_after_ui": 14,  # 紧跟 CLASSIC CHROME 之后
            "letters": ("N", "C"),
            "use_official_nc_gvff": True,
            "title": "CLASSIC Neg.",
            "comment": "高对比度经典负片色彩" if use_chinese else "Hard tonality, rich color",
            "curves_rgb": [nc_curves_rgb[0], nc_curves_rgb[1], nc_curves_rgb[2]],
            "matrix_q10": [1060, -173, 137, -111, 1000, 135, 120, -216, 1120],
        },
        {
            "key": "EB",
            "slot": 2,
            "ui_id": 2,          # 原废弃 UI_FILM_SIM_F1C
            "bkup_id": 20,
            "mode_id": 20,
            "dev_id": 18,
            "ptp_id": 0x11,
            "exif_filmmode": 0x0900,
            "conv_expected_main": (2, 0x7FFFFFFE, 2, 0x7FFFFFFE),
            "conv_expected_bkt":  (2, 0x7FFFFFFE, 2, 0x7FFFFFFE),
            "insert_after_ui": 15,  # 紧跟 ETERNA 之后
            "letters": ("E", "B"),
            "use_official_nc_gvff": False,
            "title": "ETERNA BLEACH BYPASS",
            "comment": "高反差低饱和漂白银盐质感" if use_chinese else "High contrast, low color",
            "curves_rgb": [eb_r, eb_g, eb_b],
            "matrix_q10": [576, 391, 57, 147, 794, 83, 163, 270, 591],
        },
        {
            "key": "NN",
            "slot": 3,
            "ui_id": 4,          # 原废弃 UI_FILM_SIM_BW
            "bkup_id": 21,
            "mode_id": 21,
            "dev_id": 19,
            "ptp_id": 0x12,
            "exif_filmmode": 0x0A00,
            "conv_expected_main": (4, 0x7FFFFFFE, 4, 0x7FFFFFFE),
            "conv_expected_bkt":  (4, 0x7FFFFFFE, 4, 0x7FFFFFFE),
            "insert_after_ui": 6,   # 紧跟 CLASSIC Neg. 之后
            "letters": ("N", "N"),
            "use_official_nc_gvff": False,
            "title": "NOSTALGIC Neg.",
            "comment": "琥珀暖高光怀旧负片风格" if use_chinese else "Amber highlights, rich tone",
            "curves_rgb": [nn_r, nn_g, nn_b],
            "matrix_q10": [1005, 58, -39, -24, 1068, -20, 72, -148, 1100],
        },
        {
            "key": "RA",
            "slot": 4,
            "ui_id": REALA_UI_ID,  # 16 是原厂 ACROS 子菜单入口，25/26 留给 FC/P4
            "bkup_id": 22,
            "mode_id": 22,
            "dev_id": 20,
            "ptp_id": 0x13,
            "exif_filmmode": 0x0B00,
            "insert_after_ui": 4,   # 紧跟 NOSTALGIC Neg. 之后
            "letters": ("R", "A"),
            "use_official_nc_gvff": False,
            "title": "REALA ACE",
            "comment": "忠实色彩与硬朗暗部反差" if use_chinese else "Faithful color, crisp tone",
            "curves_rgb": [ra_r, ra_g, ra_b],
            "matrix_q10": [992, -32, 64, -52, 1118, -42, 78, -210, 1156],
        },
    ]


# ---------------------------------------------------------------------------
# 2. ARMv7-A 编码与强校验读写辅助
# ---------------------------------------------------------------------------
def enc_b(pc: int, target: int, link: bool = False, cond: int = 0xE) -> int:
    delta = target - (pc + 8)
    if delta % 4 != 0:
        raise ValueError(f"分支目标未 4 字节对齐: {pc:#x} -> {target:#x}")
    imm24 = delta >> 2
    if not -(1 << 23) <= imm24 < (1 << 23):
        raise ValueError(f"分支偏移超出 ±32MB: {pc:#x} -> {target:#x}")
    return (cond << 28) | ((0xB if link else 0xA) << 24) | (imm24 & 0xFFFFFF)


def enc_movw(rd: int, imm16: int, cond: int = 0xE) -> int:
    return (cond << 28) | 0x03000000 | (((imm16 >> 12) & 0xF) << 16) | (rd << 12) | (imm16 & 0xFFF)


def enc_movt(rd: int, imm16: int, cond: int = 0xE) -> int:
    return (cond << 28) | 0x03400000 | (((imm16 >> 12) & 0xF) << 16) | (rd << 12) | (imm16 & 0xFFF)


def enc_ldrh_uimm(rd: int, rn: int, offset: int, cond: int = 0xE) -> int:
    return (cond << 28) | 0x01D000B0 | (rn << 16) | (rd << 12) | (((offset >> 4) & 0xF) << 8) | (offset & 0xF)


def enc_strh_uimm(rd: int, rn: int, offset: int, cond: int = 0xE) -> int:
    return (cond << 28) | 0x01C000B0 | (rn << 16) | (rd << 12) | (((offset >> 4) & 0xF) << 8) | (offset & 0xF)


def enc_cmp_imm8(rn: int, imm8: int, cond: int = 0xE) -> int:
    return (cond << 28) | 0x03500000 | (rn << 16) | (imm8 & 0xFF)


def enc_sub_imm8(rd: int, rn: int, imm8: int, cond: int = 0xE) -> int:
    return (cond << 28) | 0x02400000 | (rn << 16) | (rd << 12) | (imm8 & 0xFF)


def enc_add_imm8(rd: int, rn: int, imm8: int, cond: int = 0xE) -> int:
    return (cond << 28) | 0x02800000 | (rn << 16) | (rd << 12) | (imm8 & 0xFF)


def enc_mov_imm(rd: int, imm8: int, rot_bits: int = 0, cond: int = 0xE) -> int:
    return (cond << 28) | 0x03A00000 | (rd << 12) | ((rot_bits & 0xF) << 8) | (imm8 & 0xFF)


def rd_u32(buf: bytearray | bytes, va: int) -> int:
    return struct.unpack_from("<I", buf, va)[0]


def rd_u16(buf: bytearray | bytes, va: int) -> int:
    return struct.unpack_from("<H", buf, va)[0]


def wr_u32(buf: bytearray, va: int, val: int, expected: int | None = None, desc: str = "") -> None:
    actual = rd_u32(buf, va)
    if expected is not None and actual != expected:
        raise ValueError(f"原厂 u32 校验失败 @ {va:#010x} ({desc}): 实际 {actual:#010x} != 期望 {expected:#010x}")
    struct.pack_into("<I", buf, va, val)


def wr_u16(buf: bytearray, va: int, val: int, expected: int | None = None, desc: str = "") -> None:
    actual = rd_u16(buf, va)
    if expected is not None and actual != expected:
        raise ValueError(f"原厂 u16 校验失败 @ {va:#010x} ({desc}): 实际 {actual:#06x} != 期望 {expected:#06x}")
    struct.pack_into("<H", buf, va, val)


def patch_movw_imm_preserve_reg(buf: bytearray, va: int, exp_imm16: int, new_imm16: int, desc: str) -> None:
    w = rd_u32(buf, va)
    if (w & 0x0FF00000) != 0x03000000:
        raise ValueError(f"@ {va:#010x} ({desc}) 不是 MOVW 指令: {w:#010x}")
    cur_imm = ((w >> 4) & 0xF000) | (w & 0xFFF)
    if cur_imm != exp_imm16:
        raise ValueError(f"@ {va:#010x} ({desc}) MOVW 立即数不匹配: {cur_imm:#x} != {exp_imm16:#x}")
    cond = (w >> 28) & 0xF
    rd = (w >> 12) & 0xF
    struct.pack_into("<I", buf, va, enc_movw(rd, new_imm16, cond=cond))


def patch_movw_movt_addr(buf: bytearray, va: int, exp_addr: int, new_addr: int, desc: str) -> None:
    w0, w1 = rd_u32(buf, va), rd_u32(buf, va + 4)
    if (w0 & 0x0FF00000) != 0x03000000 or (w1 & 0x0FF00000) != 0x03400000:
        raise ValueError(f"@ {va:#010x} ({desc}) 不是连续 MOVW/MOVT 对")
    cond0, rd0 = (w0 >> 28) & 0xF, (w0 >> 12) & 0xF
    cond1, rd1 = (w1 >> 28) & 0xF, (w1 >> 12) & 0xF
    if cond0 != cond1 or rd0 != rd1:
        raise ValueError(f"@ {va:#010x} ({desc}) MOVW/MOVT 寄存器或条件不一致")
    cur = ((((w1 >> 4) & 0xF000) | (w1 & 0xFFF)) << 16) | (((w0 >> 4) & 0xF000) | (w0 & 0xFFF))
    if cur != exp_addr:
        raise ValueError(f"@ {va:#010x} ({desc}) 地址不匹配: {cur:#010x} != {exp_addr:#010x}")
    struct.pack_into("<I", buf, va,     enc_movw(rd0, new_addr & 0xFFFF, cond=cond0))
    struct.pack_into("<I", buf, va + 4, enc_movt(rd0, (new_addr >> 16) & 0xFFFF, cond=cond0))


def wr_zero_cave(buf: bytearray, cave_start: int, cave_end: int, va: int, payload: bytes, desc: str) -> None:
    if not (cave_start <= va and va + len(payload) <= cave_end):
        raise ValueError(f"{desc} ({va:#x}..{va+len(payload):#x}) 超出空洞 [{cave_start:#x}..{cave_end:#x})")
    if any(buf[va : va + len(payload)]):
        raise ValueError(f"空洞 {va:#010x} ({desc}) 非全零，拒绝覆盖！")
    buf[va : va + len(payload)] = payload


# ---------------------------------------------------------------------------
# 3. 从 GFX 50S 4.52 提取原生 Classic Neg. 曲线 + 5 个官方 GVFF 图标模板
# ---------------------------------------------------------------------------
def unpack_fflz(data: bytes, start: int) -> bytes:
    size, packed, pages, page_size, method = struct.unpack_from("<5I", data, start)
    if (page_size, method) != (0x4000, 4) or pages != (packed + 0x3FFF) // 0x4000:
        raise ValueError("GFX 50S 固件段压缩头校验失败")
    stream = memoryview(data)[start + 20 : start + packed]
    out = bytearray()
    pos = 0
    while pos < len(stream):
        token = stream[pos]
        pos += 1
        if token < 128:
            out.extend(stream[pos : pos + token])
            pos += token
        else:
            tail = stream[pos]
            pos += 1
            dist = ((token & 127) << 4) | (tail >> 4)
            cnt = tail & 15
            src = len(out) - dist
            pat = out[src : src + min(dist, cnt)]
            out.extend((pat * ((cnt + len(pat) - 1) // len(pat)))[:cnt])
    if len(out) != size or struct.unpack_from("<I", out, 28)[0] != 0xAAAAFFFF:
        raise ValueError("GFX 50S seg0 解包长度或段头校验失败")
    return bytes(out)


def extract_gfx50s_nc_assets(gfx_dat_path: Path) -> tuple[tuple[list[int], list[int], list[int]], list[dict]]:
    raw = gfx_dat_path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if digest != GFX50S_452_SHA256:
        raise ValueError(f"GXUP0001.DAT SHA-256 不匹配: {digest}")
    inv = raw.translate(bytes(range(255, -1, -1)))

    seg0 = unpack_fflz(inv, GFX50S_SEG0_DAT_OFFSET)
    seg0_base = struct.unpack_from("<I", seg0, 4)[0]
    bank_off = GFX50S_CURVE_BANK_VA - seg0_base
    count = struct.unpack_from("<I", seg0, bank_off - 8)[0]
    curves: dict[int, list[int]] = {}
    for i in range(count):
        entry = bank_off + i * 72
        cid = struct.unpack_from("<I", seg0, entry)[0]
        if cid in GFX50S_SUPERIA_CURVE_IDS:
            widths = struct.unpack_from("<9B", seg0, entry + 4)
            if widths != (2, 2, 3, 4, 5, 5, 5, 6, 6):
                raise ValueError(f"GFX 50S 曲线 {cid} 宽度指数异常")
            curves[cid] = list(struct.unpack_from("<28H", seg0, entry + 14))
    if set(curves.keys()) != set(GFX50S_SUPERIA_CURVE_IDS):
        raise ValueError("未能完整提取 GFX 50S 曲线 52/53/54")

    if struct.unpack_from("<II", inv, GFX50S_GVFF_TBL_HDR_SIG_OFF) != (0x00180014, 1):
        raise ValueError("GFX 50S GVFF 表头签名校验失败")
    icons: list[dict] = []
    for kind, gfx_id, exp_w, exp_h in GFX50S_NC_ICONS:
        p, wh, fl = struct.unpack_from("<3I", inv, GFX50S_GVFF_TBL_OFF + gfx_id * 12)
        w, h = wh & 0xFFFF, wh >> 16
        if (w, h, fl) != (exp_w, exp_h, 1):
            raise ValueError(f"GFX 50S 图标 {kind} 尺寸异常: ({w}x{h}, fl={fl})")
        foff = p + GFX50S_GVFF_FILE_MINUS_VA
        if inv[foff : foff + 4] != b"GVFF":
            raise ValueError(f"GFX 50S 图标 {kind} 缺少 GVFF 魔数")
        nxt = inv.find(b"GVFF", foff + 4)
        if nxt == -1 or not (128 <= nxt - foff <= 16384):
            raise ValueError(f"GFX 50S 图标 {kind} 长度异常")
        icons.append({"kind": kind, "w": w, "h": h, "flags": fl, "payload": inv[foff:nxt]})

    return (curves[52], curves[53], curves[54]), icons


# ---------------------------------------------------------------------------
# 4. 富士 OpenVG GVFF 编解码器与官方风矢量图标生成器（支持 EVEN_ODD + NON_ZERO 双重绕向合规）
# ---------------------------------------------------------------------------
VG_CMD_FLOATS = {0x00: 0, 0x02: 2, 0x04: 2, 0x0C: 6}


def _signed_area(pts: list[tuple[float, float]]) -> float:
    a = 0.0
    n = len(pts)
    for i in range(n):
        x0, y0 = pts[i]
        x1, y1 = pts[(i + 1) % n]
        a += x0 * y1 - x1 * y0
    return 0.5 * a


def _subpath_signed_area(cmds: list[int], coords: list[float]) -> float:
    pts: list[tuple[float, float]] = []
    ci = 0
    for c in cmds:
        if c == 0x02 or c == 0x04:
            pts.append((coords[ci], coords[ci + 1])); ci += 2
        elif c == 0x0C:
            pts.append((coords[ci + 4], coords[ci + 5])); ci += 6
    return _signed_area(pts)


def split_subpaths(cmds: list[int], coords: list[float]):
    subs, cur_c, cur_xy = [], [], []
    ci = 0
    for c in cmds:
        n = VG_CMD_FLOATS[c]
        seg = coords[ci : ci + n]; ci += n
        if c == 0x02 and cur_c:
            subs.append((cur_c, cur_xy)); cur_c, cur_xy = [], []
        cur_c.append(c); cur_xy.extend(seg)
    if cur_c:
        subs.append((cur_c, cur_xy))
    assert ci == len(coords)
    return subs


def join_subpaths(subs):
    cmds, coords = [], []
    for c, xy in subs:
        cmds.extend(c); coords.extend(xy)
    return cmds, coords


def parse_gvff(data: bytes) -> dict:
    assert data[:4] == b"GVFF"
    hdr_size, n_paths, n_paints = struct.unpack_from("<3I", data, 0x10)
    assert hdr_size == 0x38
    pos = hdr_size
    paints = [{"raw": data[pos + i * 36 : pos + (i + 1) * 36]} for i in range(n_paints)]
    pos += n_paints * 36
    paths = []
    for _ in range(n_paths):
        p_hdr = bytearray(data[pos : pos + 44])
        n_cmds, coord_bytes = struct.unpack_from("<2I", data, pos + 44)
        pos += 52
        cmds = list(data[pos : pos + n_cmds])
        pos += (n_cmds + 4) & ~3
        coords = list(struct.unpack_from(f"<{coord_bytes // 4}f", data, pos))
        pos += coord_bytes
        paths.append({"hdr": p_hdr, "cmds": cmds, "coords": coords})
    assert pos == len(data)
    return {"hdr": bytearray(data[:hdr_size]), "paints": paints, "paths": paths}


def encode_gvff(g: dict) -> bytes:
    out = bytearray(g["hdr"])
    struct.pack_into("<2I", out, 0x14, len(g["paths"]), len(g["paints"]))
    for p in g["paints"]:
        out.extend(p["raw"])
    for path in g["paths"]:
        out.extend(path["hdr"])
        n_cmds = len(path["cmds"])
        out.extend(struct.pack("<2I", n_cmds, len(path["coords"]) * 4))
        out.extend(bytes(path["cmds"]))
        out.extend(b"\x00" * (((n_cmds + 4) & ~3) - n_cmds))
        out.extend(struct.pack(f"<{len(path['coords'])}f", *path["coords"]))
    return bytes(out)


def _letter_polys(ch: str) -> list[list[tuple[float, float]]]:
    if ch == "F":
        return [[(0, 0), (0.25, 0), (0.25, 0.43), (0.87, 0.43), (0.87, 0.64),
                 (0.25, 0.64), (0.25, 0.79), (1, 0.79), (1, 1), (0, 1)]]
    if ch == "C":
        return [[(1, 0.11), (0.72, 0), (0.31, 0), (0, 0.20), (0, 0.80), (0.31, 1),
                 (0.72, 1), (1, 0.89), (0.91, 0.70), (0.68, 0.79), (0.40, 0.79),
                 (0.25, 0.68), (0.25, 0.32), (0.40, 0.21), (0.68, 0.21), (0.91, 0.30)]]
    if ch == "P":
        return [[(0, 0), (0.26, 0), (0.26, 0.35), (0.69, 0.35), (0.88, 0.42),
                 (1, 0.59), (1, 0.76), (0.90, 0.91), (0.72, 1), (0, 1)],
                [(0.26, 0.55), (0.26, 0.79), (0.64, 0.79), (0.74, 0.73),
                 (0.74, 0.62), (0.64, 0.55)]]
    if ch == "4":
        return [[(0.62, 0), (0.86, 0), (0.86, 0.21), (1, 0.21), (1, 0.42),
                 (0.86, 0.42), (0.86, 1), (0.56, 1), (0, 0.41), (0, 0.21), (0.62, 0.21)],
                [(0.27, 0.42), (0.62, 0.42), (0.62, 0.81)]]
    if ch == "E":
        t, s = 0.24, 0.27
        return [[
            (0.0, 0.0), (1.0, 0.0), (1.0, t), (s, t),
            (s, 0.5 - t * 0.46), (0.90, 0.5 - t * 0.46), (0.90, 0.5 + t * 0.46), (s, 0.5 + t * 0.46),
            (s, 1.0 - t), (1.0, 1.0 - t), (1.0, 1.0), (0.0, 1.0),
        ]]
    if ch == "N":
        s = 0.25
        return [[
            (0.0, 0.0), (s, 0.0), (s, 0.62), (1.0 - s, 0.0), (1.0, 0.0),
            (1.0, 1.0), (1.0 - s, 1.0), (1.0 - s, 0.38), (s, 1.0), (0.0, 1.0),
        ]]
    if ch == "B":
        outer = [
            (0.0, 0.0), (0.72, 0.0), (0.88, 0.04), (0.97, 0.13), (1.0, 0.26),
            (0.97, 0.39), (0.87, 0.48), (0.76, 0.51),
            (0.86, 0.55), (0.94, 0.64), (0.96, 0.75), (0.93, 0.87), (0.84, 0.96), (0.68, 1.0),
            (0.0, 1.0),
        ]
        hole_top = [(0.25, 0.60), (0.25, 0.83), (0.62, 0.83), (0.70, 0.79), (0.72, 0.72), (0.69, 0.64), (0.61, 0.60)]
        hole_bot = [(0.25, 0.17), (0.25, 0.42), (0.64, 0.42), (0.73, 0.37), (0.75, 0.29), (0.72, 0.21), (0.63, 0.17)]
        return [outer, hole_top, hole_bot]
    if ch == "R":
        outer = [
            (0.0, 0.0), (0.25, 0.0), (0.25, 0.40), (0.52, 0.40), (0.75, 0.0), (1.0, 0.0),
            (0.75, 0.44), (0.87, 0.50), (0.95, 0.60), (0.98, 0.72), (0.95, 0.85), (0.85, 0.95), (0.68, 1.0),
            (0.0, 1.0),
        ]
        hole = [(0.25, 0.57), (0.25, 0.82), (0.62, 0.82), (0.71, 0.78), (0.73, 0.70), (0.70, 0.61), (0.61, 0.57)]
        return [outer, hole]
    if ch == "A":
        outer = [(0.0, 0.0), (0.24, 0.0), (0.32, 0.24), (0.68, 0.24), (0.76, 0.0), (1.0, 0.0), (0.64, 1.0), (0.36, 1.0)]
        hole = [(0.38, 0.42), (0.50, 0.78), (0.62, 0.42)]
        return [outer, hole]
    if ch == "W":
        return [[(0.0, 1.0), (0.20, 1.0), (0.35, 0.32), (0.50, 0.80),
                 (0.65, 0.32), (0.80, 1.0), (1.0, 1.0), (0.74, 0.0),
                 (0.58, 0.0), (0.50, 0.42), (0.42, 0.0), (0.26, 0.0)]]
    if ch == "H":
        return [[(0.0, 0.0), (0.25, 0.0), (0.25, 0.42), (0.75, 0.42), (0.75, 0.0),
                 (1.0, 0.0), (1.0, 1.0), (0.75, 1.0), (0.75, 0.61), (0.25, 0.61),
                 (0.25, 1.0), (0.0, 1.0)]]
    if ch == "D":
        outer = [(0.0, 0.0), (0.58, 0.0), (0.82, 0.10), (0.95, 0.30), (1.0, 0.50),
                 (0.95, 0.70), (0.82, 0.90), (0.58, 1.0), (0.0, 1.0)]
        hole = [(0.25, 0.18), (0.55, 0.18), (0.70, 0.28), (0.76, 0.50),
                (0.70, 0.72), (0.55, 0.82), (0.25, 0.82)]
        return [outer, hole]
    if ch == "V":
        return [[(0.0, 1.0), (0.22, 1.0), (0.5, 0.12), (0.78, 1.0), (1.0, 1.0),
                 (0.62, 0.0), (0.38, 0.0)]]
    if ch == "S":
        return [[(0.05, 0.0), (0.82, 0.0), (1.0, 0.15), (1.0, 0.46),
                 (0.86, 0.59), (0.24, 0.59), (0.22, 0.64), (0.22, 0.75),
                 (0.27, 0.80), (0.96, 0.80), (0.96, 1.0), (0.16, 1.0),
                 (0.0, 0.84), (0.0, 0.55), (0.14, 0.40), (0.74, 0.40),
                 (0.78, 0.36), (0.78, 0.25), (0.73, 0.20), (0.05, 0.20)]]
    if ch == "T":
        return [[(0.0, 1.0), (1.0, 1.0), (1.0, 0.78), (0.62, 0.78), (0.62, 0.0),
                 (0.38, 0.0), (0.38, 0.78), (0.0, 0.78)]]
    if ch == "M":
        return [[(0.0, 0.0), (0.28, 0.0), (0.5, 0.42), (0.72, 0.0), (1.0, 0.0),
                 (1.0, 1.0), (0.76, 1.0), (0.76, 0.45), (0.55, 0.85), (0.45, 0.85),
                 (0.24, 0.45), (0.24, 1.0), (0.0, 1.0)]]
    raise ValueError(f"不支持的字母: {ch}")


def _map_letter_with_winding(polys, box, outer_sign: float):
    """Map normalized letter polygons to box and enforce exact winding order for outer & inner holes."""
    x0, x1, y_bot, y_top = box
    out_subs = []
    for idx, poly in enumerate(polys):
        mapped = [(x0 + u * (x1 - x0), y_bot + v * (y_top - y_bot)) for u, v in poly]
        want_sign = outer_sign if idx == 0 else -outer_sign
        if _signed_area(mapped) * want_sign < 0:
            mapped.reverse()
        cmds = [0x02] + [0x04] * (len(mapped) - 1) + [0x00]
        coords = []
        for x, y in mapped:
            coords.extend([x, y])
        out_subs.append((cmds, coords))
    return out_subs


def build_film_gvff_set(nc_template_icons: list[dict], ch1: str, ch2: str, use_official_nc: bool) -> list[dict]:
    if use_official_nc:
        return [dict(ic) for ic in nc_template_icons]

    # (big_paths, big_sub_idx, canister_sub_idx, big_box, sml_paths, sml_sub_idx, sml_box)
    specs = [
        ([4, 5], 1, 0, (6.0, 18.0, 8.0, 26.0),       [2, 3], 0, (22.6, 33.4, 3.6, 18.4)),
        ([1],    5, 6, (14.45, 27.55, -25.0, -7.0),  [1],    0, (39.0, 49.0, -29.0, -15.0)),
        ([4, 5], 1, 0, (6.0, 18.0, 8.0, 26.0),       [2, 3], 0, (23.0, 33.0, 4.0, 18.0)),
        ([1],    1, 0, (10.87, 31.29, -38.03, -14.0),[2],    0, (52.94, 74.0, -46.0, -28.0)),
        ([1],    4, 5, (7.04, 24.82, -34.57, -10.14),[1],    6, (40.36, 53.93, -40.0, -21.0)),
    ]
    p1, p2 = _letter_polys(ch1), _letter_polys(ch2)
    out = []
    for ic, (big_ps, big_si, can_si, big_box, sml_ps, sml_si, sml_box) in zip(nc_template_icons, specs):
        g = parse_gvff(ic["payload"])
        # Determine canister outer polygon winding sign so ch1 cuts out cleanly under BOTH EVEN_ODD and NON_ZERO!
        ref_subs = split_subpaths(g["paths"][big_ps[0]]["cmds"], g["paths"][big_ps[0]]["coords"])
        can_sign = 1.0 if _subpath_signed_area(*ref_subs[can_si]) >= 0 else -1.0
        big_subs = _map_letter_with_winding(p1, big_box, outer_sign=-can_sign)
        sml_subs = _map_letter_with_winding(p2, sml_box, outer_sign=can_sign)

        if big_ps == sml_ps:
            pi = big_ps[0]
            subs = split_subpaths(g["paths"][pi]["cmds"], g["paths"][pi]["coords"])
            for si, new_s in sorted([(big_si, big_subs), (sml_si, sml_subs)], key=lambda t: -t[0]):
                subs[si : si + 1] = new_s
            g["paths"][pi]["cmds"], g["paths"][pi]["coords"] = join_subpaths(subs)
            struct.pack_into("<I", g["paths"][pi]["hdr"], 0x18, 0x1900)
        else:
            for pi in big_ps:
                subs = split_subpaths(g["paths"][pi]["cmds"], g["paths"][pi]["coords"])
                subs[big_si : big_si + 1] = big_subs
                g["paths"][pi]["cmds"], g["paths"][pi]["coords"] = join_subpaths(subs)
                struct.pack_into("<I", g["paths"][pi]["hdr"], 0x18, 0x1900)
            for pi in sml_ps:
                g["paths"][pi]["cmds"], g["paths"][pi]["coords"] = join_subpaths(sml_subs)
                struct.pack_into("<I", g["paths"][pi]["hdr"], 0x18, 0x1900)

        payload = encode_gvff(g)
        assert encode_gvff(parse_gvff(payload)) == payload
        out.append({"kind": ic["kind"], "w": ic["w"], "h": ic["h"], "flags": ic["flags"], "payload": payload})
    return out


def _winged_h_paths(width: int, height: int, bottom: int):
    """HN 的翼形 H。字形按高度等比缩放，宽版 Q 格不横向拉伸。"""
    # 左右留白、上下留白、切角、字高。VALS 只使用左侧 60 像素。
    left, top, corner, cap = {
        (36, 36): (1, 3, 4, 20),
        (60, 30): (5, 2, 4, 18),
        (80, 48): (5, 4, 5, 29),
        (60, 42): (2, 4, 5, 24),
    }[width, height]
    right, foot = width - left, height - top
    frame = [(left+corner, top), (right-corner, top), (right, top+corner),
             (right, foot-corner), (right-corner, foot), (left+corner, foot),
             (left, foot-corner), (left, top+corner)]
    wing = [(0, 0), (13.7, 0), (11.6, 8), (19, 8), (21.1, 0), (26, 0),
            (20.75, 20), (15.85, 20), (17.95, 12), (10.55, 12), (8.45, 20),
            (3.55, 20), (7.25, 6), (5, 6), (3.55, 4), (7.77, 4), (8.1, 2.7), (2, 2.7)]
    # 草图采用左上原点。沿用模板的原点与朝向，并略向左补偿斜体重心。
    canvas = (0, 1, bottom + height, bottom + height - 1)
    mark = [(width / 2 - 0.4 + (x - 13) * cap / 20, height / 2 + (y - 10) * cap / 20)
            for x, y in wing]
    return (_map_letter_with_winding([frame], canvas, -1.0),
            _map_letter_with_winding([mark], canvas, -1.0))


def build_cutout_h(templates: list[dict]) -> list[dict]:
    """A single ink path with an oppositely wound H hole, using native paint IDs."""
    result = []
    for icon in templates:
        g = parse_gvff(icon["payload"])
        kind = icon["kind"]
        w = 60 if kind == "VALS" else icon["w"]
        h = icon["h"]
        frame, mark = _winged_h_paths(w, h, 0 if kind in ("OL", "MAIN") else -h)
        cmds, xy = mark[0]
        points = list(zip(xy[::2], xy[1::2]))
        cut = _map_letter_with_winding([points], (0, 1, 0, 1), 1.0)
        path = g["paths"][4 if kind in ("OL", "MAIN") else 1]
        struct.pack_into("<I", path["hdr"], 0x18, 0x1900)
        path["cmds"], path["coords"] = join_subpaths(frame + cut)
        g["paths"] = [path]
        result.append({**icon, "payload": encode_gvff(g)})
    return result


def build_compact_film_gvff_set(templates: list[dict], letters: tuple[str, str]) -> list[dict]:
    """为拍摄叠层、信息页、主菜单、Q 菜单和档位栏分别绘制胶片标识。"""
    badge = [[(0.04, 0.18), (0.11, 0.10), (0.89, 0.10), (0.96, 0.18),
              (0.96, 0.82), (0.89, 0.90), (0.11, 0.90), (0.04, 0.82)]]
    winged_h = letters == ("H", "N")
    glyphs = [] if winged_h else [_letter_polys(letter) for letter in letters]
    icons = []
    for icon in templates:
        graphic = parse_gvff(icon["payload"])
        native_fill = graphic["paths"][0]["hdr"]
        graphic["paints"] = [graphic["paints"][1], graphic["paints"][-1]]
        graphic["paths"] = []
        # 档位栏为 150×42，沿用原厂图标占用的左侧范围。
        width = 60 if icon["kind"] == "VALS" else icon["w"]
        height = icon["h"]
        bottom = 0 if icon["kind"] in ("OL", "MAIN") else -height
        if winged_h:
            background, foreground = _winged_h_paths(width, height, bottom)
        else:
            background = _map_letter_with_winding(badge, (0, width, bottom, bottom + height), 1.0)
            foreground = []
            for polygon, left, right in zip(glyphs, (0.18, 0.54), (0.46, 0.82)):
                box = (width * left, width * right, bottom + height * 0.26, bottom + height * 0.74)
                foreground.extend(_map_letter_with_winding(polygon, box, 1.0))

        for paint, subpaths in enumerate((background, foreground)):
            header = bytearray(native_fill)
            struct.pack_into("<I", header, 0x10, paint)
            struct.pack_into("<I", header, 0x18, 0x1900)
            commands, coords = join_subpaths(subpaths)
            graphic["paths"].append({"hdr": header, "cmds": commands, "coords": coords})
        payload = encode_gvff(graphic)
        assert encode_gvff(parse_gvff(payload)) == payload
        icons.append({**icon, "payload": payload})
    return icons


# ---------------------------------------------------------------------------
# 5. 富士内置字库 MSG_EXT 编码、能力表与菜单表扩容
# ---------------------------------------------------------------------------
def patch_film_conv_tables(buf: bytearray, films: list[dict], allocate: Callable[[bytes, str], int]) -> None:
    """扩展胶片转换表，保留原厂选项、控制值和已保存的胶片编号。"""
    stock_count = 21
    row_size = 16
    unsupported = 0x7FFFFFFE
    empty = (unsupported,) * 4
    empty_row = struct.pack("<4I", *empty)
    sentinel = struct.pack("<4I", *([0xFFFF] * 4))
    row_count = max(stock_count, max(film["ui_id"] for film in films) + 1)

    for items, old_va, bracket, desc in (
        (FILM_MAIN_CONV_ITEMS, CONV_MAIN_BASE_VA, False, "Film ConvTable"),
        (FILM_BKT_CONV_ITEMS, CONV_BKT_BASE_VA, True, "Film BKT ConvTable"),
    ):
        stock_end = old_va + stock_count * row_size
        if buf[stock_end:stock_end + row_size] != sentinel:
            raise ValueError(f"{desc} {old_va:#x} 终止行不符")
        rows = buf[old_va:stock_end] + empty_row * (row_count - stock_count)
        expected_key = "conv_expected_bkt" if bracket else "conv_expected_main"
        for film in films:
            ui = film["ui_id"]
            if 21 <= ui <= 24:
                raise ValueError(f"胶片 {film['key']} 占用了固件控制值 {ui}")
            expected = film.get(expected_key, empty)
            offset = ui * row_size
            if struct.unpack_from("<4I", rows, offset) != expected:
                raise ValueError(f"{desc}[{ui}] {film['key']} 的原值不符")
            ptp = unsupported if bracket else film["ptp_id"]
            dev = unsupported if bracket else film["dev_id"]
            struct.pack_into("<4I", rows, offset, film["bkup_id"], ptp, film["mode_id"], dev)

        new_va = allocate(bytes(rows) + sentinel, desc)
        for item in items:
            wr_u32(buf, SEG0_CONV_INDEX_VA + item * 4, new_va, expected=old_va, desc=f"Conv[{item:#x}] {desc}")


def build_msg_ext_entry(text: str, props: tuple[int, int, int, int, int]) -> bytes:
    """构造 66 字节富士原生 MSG_EXT 条目（ASCII/Latin-1 加 0xE100，CJK 保持原 Unicode）。"""
    codes = [((ord(ch) - 0x1F00) & 0xFFFF) if ord(ch) <= 0xFF else ord(ch) for ch in text]
    codes.append(0)
    enc = struct.pack(f"<{len(codes)}H", *codes)
    if len(enc) > 56:
        raise ValueError(f"MSG_EXT 字符串超出 56 字节限制 ({len(enc)} B): {text!r}")
    return enc.ljust(56, b"\x00") + struct.pack("<5H", *props)


def expand_cap_table(buf: bytearray, old_va: int, new_mode_ids: list[int], new_flags: bytes) -> bytes:
    """读取原 12 字节/行能力表（以 0x7FFFFFFE 结尾），在结束符前追加新胶片 MODE 行。"""
    rows = bytearray()
    pos = old_va
    seen_eterna = False
    while True:
        val = rd_u32(buf, pos)
        fl = bytes(buf[pos + 4 : pos + 12])
        if val == 0x7FFFFFFE:
            term = bytes(buf[pos : pos + 12])
            break
        if val == 18:
            if fl != new_flags:
                raise ValueError(f"原厂能力表 {old_va:#x} ETERNA flags 不匹配: {list(fl)} != {list(new_flags)}")
            seen_eterna = True
        rows.extend(buf[pos : pos + 12])
        pos += 12
        if len(rows) > 12 * 64:
            raise ValueError(f"能力表 {old_va:#x} 未找到 0x7FFFFFFE 结束符")
    if not seen_eterna:
        raise ValueError(f"能力表 {old_va:#x} 中未找到 ETERNA(18)")
    for mid in new_mode_ids:
        rows.extend(struct.pack("<I", mid) + new_flags)
    rows.extend(term)
    return bytes(rows)


def expand_menu_tables(buf: bytearray, old_val_va: int, old_disp_va: int, insertions: list[tuple[int, int, tuple[int, ...]]]) -> tuple[bytes, bytes]:
    """同步扩充一对 val_table (8B/项) 与 disp_table (48B/项)。insertions 每项为 (anchor_ui_id, new_ui_id, new_disp_12_u32)。"""
    vals: list[tuple[int, int]] = []
    pos = old_val_va
    while True:
        v, sub = struct.unpack_from("<2I", buf, pos)
        if v == 0x7FFFFFFE:
            val_term = (v, sub)
            break
        vals.append((v, sub))
        pos += 8
        if len(vals) > 64:
            raise ValueError(f"val_table {old_val_va:#x} 未找到结束符")

    disps: list[bytes] = []
    pos = old_disp_va
    while True:
        if rd_u32(buf, pos) == 0xFFFFFFFF:
            disp_term = bytes(buf[pos : pos + 48])
            break
        disps.append(bytes(buf[pos : pos + 48]))
        pos += 48
        if len(disps) > 64:
            raise ValueError(f"disp_table {old_disp_va:#x} 未找到结束符")

    if len(vals) != len(disps):
        raise ValueError(f"val_table({len(vals)}) 与 disp_table({len(disps)}) 长度不一致")

    for anchor_ui, new_ui, new_disp_words in insertions:
        if len(new_disp_words) != 12:
            raise ValueError("disp_table 条目必须为 12 个 u32")
        matches = [i for i, (v, _) in enumerate(vals) if v == anchor_ui]
        if len(matches) != 1:
            raise ValueError(f"val_table {old_val_va:#x} 锚点 UI={anchor_ui} 匹配数异常: {len(matches)}")
        ins_idx = matches[0] + 1
        vals.insert(ins_idx, (new_ui, 0))
        disps.insert(ins_idx, struct.pack("<12I", *new_disp_words))

    val_blob = bytearray()
    for v, sub in vals:
        val_blob.extend(struct.pack("<2I", v, sub))
    val_blob.extend(struct.pack("<2I", *val_term))
    return bytes(val_blob), b"".join(disps) + disp_term


# ---------------------------------------------------------------------------
# 6. 构建 seg1 ARMv7 多胶片代码桩（支持 4 款独立三通道曲线/矩阵 + EXIF 0x800..0xB00）
# ---------------------------------------------------------------------------
def build_curve_3ch_multi_stub(va: int) -> bytes:
    """检查 [ctx+0x51]!=0 && [ctx+0x144]!=1 && (slot=[ctx+0x91]) in 1..4，按槽拷贝对应 168 B 三通道曲线。"""
    insns: list[int] = []
    cur = lambda: va + len(insns) * 4
    emit = insns.append

    emit(0xE92D4070)  # push {r4, r5, r6, lr}
    emit(0xE1A04000)  # mov  r4, r0          ; ctx
    emit(0xE1A05001)  # mov  r5, r1          ; buf_3x28
    emit(enc_b(cur(), XH1_BUILD_CURVE_1CH_VA, link=True))

    emit(0xE5D43051)  # ldrb r3, [r4, #0x51]
    emit(0xE3530000)  # cmp  r3, #0
    idx_beq1 = len(insns); emit(0)

    emit(0xE5D43144)  # ldrb r3, [r4, #0x144]
    emit(0xE3530001)  # cmp  r3, #1
    idx_beq2 = len(insns); emit(0)

    emit(0xE5D43000 | CTX_CUSTOM_SLOT_OFF)  # ldrb r3, [r4, #0x91] ; custom slot (0=stock, 1..4=NC/EB/NN/RA)
    emit(enc_sub_imm8(3, 3, 1))             # sub  r3, r3, #1
    emit(enc_cmp_imm8(3, 3))                # cmp  r3, #3 (unsigned <= 3 => slot in 1..4)
    idx_bhi = len(insns); emit(0)

    # r0 = DATA_CURVES_VA + r3 * 168 (纯移位加法：r6 = r3*5 -> r3*21 -> r0 += r6*8，绝对零乘法约束)
    emit(enc_movw(0, DATA_CURVES_VA & 0xFFFF))
    emit(enc_movt(0, (DATA_CURVES_VA >> 16) & 0xFFFF))
    emit(0xE0836103)                        # add  r6, r3, r3, lsl #2   ; r6 = r3 * 5
    emit(0xE0866203)                        # add  r6, r6, r3, lsl #4   ; r6 = r3 * 21
    emit(0xE0800186)                        # add  r0, r0, r6, lsl #3   ; r0 += r3 * 168
    emit(0xE1A01005)                        # mov  r1, r5
    emit(0xE28520A8)                        # add  r2, r5, #0xa8
    lbl_copy = cur()
    emit(0xE0D030B2)                        # ldrh r3, [r0], #2
    emit(0xE0C130B2)                        # strh r3, [r1], #2
    emit(0xE1510002)                        # cmp  r1, r2
    emit(enc_b(cur(), lbl_copy, cond=0x1))
    idx_bret = len(insns); emit(0)

    # .dup_mono：原厂 16 款胶片复制 ch0 到 ch1/ch2（100% 零回归）
    lbl_dup = cur()
    emit(0xE1A00005)                        # mov  r0, r5
    emit(0xE2852038)                        # add  r2, r5, #0x38
    lbl_dup_loop = cur()
    emit(0xE1D030B0)                        # ldrh r3, [r0]
    emit(enc_strh_uimm(3, 0, 0x38))
    emit(enc_strh_uimm(3, 0, 0x70))
    emit(0xE2800002)                        # add  r0, r0, #2
    emit(0xE1500002)                        # cmp  r0, r2
    emit(enc_b(cur(), lbl_dup_loop, cond=0x1))

    lbl_ret = cur()
    emit(0xE8BD8070)                        # pop  {r4, r5, r6, pc}

    insns[idx_beq1] = enc_b(va + idx_beq1 * 4, lbl_dup, cond=0x0)
    insns[idx_beq2] = enc_b(va + idx_beq2 * 4, lbl_dup, cond=0x0)
    insns[idx_bhi]  = enc_b(va + idx_bhi * 4,  lbl_dup, cond=0x8)  # bhi
    insns[idx_bret] = enc_b(va + idx_bret * 4, lbl_ret, cond=0xE)
    return struct.pack(f"<{len(insns)}I", *insns)


def build_still_copy_3ch_stub(va: int) -> bytes:
    """1:1 复刻 GFX 50S 0x015EDCCC 的 Still 三通道曲线拷贝函数。"""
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
    emit(enc_b(cur(), STUB_BUILD_CURVE_3CH_VA, link=True))

    emit(0xE24B30B4)  # sub  r3, fp, #0xb4
    emit(0xE1A02004)  # mov  r2, r4
    emit(0xE24BC07C)  # sub  ip, fp, #0x7c
    lbl_loop = cur()
    emit(enc_ldrh_uimm(1, 3, 0x00)); emit(enc_strh_uimm(1, 2, 0x4A))
    emit(enc_ldrh_uimm(1, 3, 0x02)); emit(enc_strh_uimm(1, 2, 0x4C))
    emit(enc_ldrh_uimm(0, 3, 0x38)); emit(enc_strh_uimm(0, 2, 0x86))
    emit(enc_ldrh_uimm(0, 3, 0x3A)); emit(enc_strh_uimm(0, 2, 0x88))
    emit(enc_ldrh_uimm(0, 3, 0x70)); emit(enc_strh_uimm(0, 2, 0xC2))
    emit(enc_ldrh_uimm(0, 3, 0x72)); emit(enc_strh_uimm(0, 2, 0xC4))
    emit(0xE2833004); emit(0xE2822004); emit(0xE153000C)
    emit(enc_b(cur(), lbl_loop, cond=0x1))

    emit(0xE15B2BB8); emit(0xE1C428B2)
    emit(0xE15B3BB6); emit(0xE1C438B4)
    emit(0xE1C42BBE); emit(0xE1C43CB0)
    emit(0xE1C42FBA); emit(0xE1C43FBC)
    emit(0xE24BD008); emit(0xE8BD8810)
    return struct.pack(f"<{len(insns)}I", *insns)


def build_matrix_hook_multi_stub(va: int) -> bytes:
    """挂接在 matrix_loader 0x01756CA4：当 (slot=[r5+0x91]) in 1..4 时按槽覆盖 3x3 Q10 色彩矩阵。"""
    insns: list[int] = []
    cur = lambda: va + len(insns) * 4
    emit = insns.append

    emit(0xE5D53000 | CTX_CUSTOM_SLOT_OFF)  # ldrb r3, [r5, #0x91]
    emit(enc_sub_imm8(3, 3, 1))             # sub  r3, r3, #1
    emit(enc_cmp_imm8(3, 3))                # cmp  r3, #3
    idx_bhi = len(insns); emit(0)

    emit(0xE92D0007)                        # push {r0, r1, r2}
    emit(enc_movw(0, DATA_MATRICES_VA & 0xFFFF))
    emit(enc_movt(0, (DATA_MATRICES_VA >> 16) & 0xFFFF))
    # r0 += r3 * 20: add r3, r3, r3, lsl #2 (=r3*5); add r0, r0, r3, lsl #2 (=r3*20)
    emit(0xE0833103)                        # add  r3, r3, r3, lsl #2
    emit(0xE0800103)                        # add  r0, r0, r3, lsl #2
    emit(0xE24B106C)                        # sub  r1, fp, #0x6c
    emit(0xE2812048)                        # add  r2, r1, #72
    lbl_loop = cur()
    emit(0xE0D030F2)                        # ldrsh r3, [r0], #2
    emit(0xE4813004)                        # str   r3, [r1], #4
    emit(0xE1A03FC3)                        # mov   r3, r3, asr #31
    emit(0xE4813004)                        # str   r3, [r1], #4
    emit(0xE1510002)                        # cmp   r1, r2
    emit(enc_b(cur(), lbl_loop, cond=0x1))
    emit(0xE8BD0007)                        # pop   {r0, r1, r2}

    lbl_done = cur()
    emit(0xE5D53046)                        # ldrb r3, [r5, #0x46] ; 原厂被替换指令
    emit(0xE12FFF1E)                        # bx   lr

    insns[idx_bhi] = enc_b(va + idx_bhi * 4, lbl_done, cond=0x8)
    return struct.pack(f"<{len(insns)}I", *insns)


def build_multi_switch_trampolines(start_va: int, film_count: int = 4, *, compact: bool = False, rp_hn: bool = False) -> tuple[bytes, list[tuple[int, int, int, str]]]:
    """生成模式选择、调校、MakerNote 和 RAW 冲图的扩展分支。"""
    insns: list[int] = []
    patches: list[tuple[int, int, int, str]] = []
    cur = lambda: start_va + len(insns) * 4
    emit = insns.append

    def check_index(*, restore: int = 0) -> None:
        # R2 is MODE-19 (or RAW-17). Only indices 0..5 and 10..11 are live.
        # Return LS for valid indices. The caller branches immediately on flags.
        if rp_hn:
            # 自订 24 款：低段 19..24 密集（0..5 共 6 项），高段 HN 30 / PF 31（11..12，比 compact 高一位）。
            # restore=6 时 remap 后 +6 再 +1 = runtime slot 7/8（与 RP_HN 密集打包一致）。
            emit(enc_cmp_imm8(2, 6))
            if restore:
                emit(enc_b(cur(), cur() + 16, cond=3))  # blo: 0..5 already valid
            emit(enc_sub_imm8(2, 2, 11, cond=2))       # subhs, retains flags
            emit(enc_cmp_imm8(2, 1, cond=2))           # cmphs
            if restore:
                emit(enc_add_imm8(2, 2, restore, cond=9))
            return
        if not compact:
            emit(enc_cmp_imm8(2, film_count - 1))
            return
        if film_count != 8:
            raise ValueError("24-film dispatch needs eight extra profiles")
        emit(enc_cmp_imm8(2, 6))
        if restore:
            emit(enc_b(cur(), cur() + 16, cond=3))  # blo: 0..5 already valid
        emit(enc_sub_imm8(2, 2, 10, cond=2))       # subhs, retains flags
        emit(enc_cmp_imm8(2, 1, cond=2))           # cmphs
        if restore:
            emit(enc_add_imm8(2, 2, restore, cond=9))

    delta_off = CTX_CUSTOM_SLOT_OFF - CTX_PRESET_OFF  # 0x91 - 0x52 = 0x3F

    # 0. mode_jump 入口前置清零 (0x01761784): 原 str fp, [sp, #-4]! (0xE52DB004)
    #    每次进入 mode_jump 先把 ctx[+0x91] ([r0, #0x3F]) 清零，杜绝复用的 ctx 残留旧滤镜槽！
    t_va = cur()
    emit(0xE52DB004)                                   # str  fp, [sp, #-4]!
    emit(0xE28DB000)                                   # add  fp, sp, #0
    emit(enc_mov_imm(3, 0))                            # mov  r3, #0
    emit(0xE5C03000 | delta_off)                       # strb r3, [r0, #0x3f]
    emit(enc_b(cur(), 0x0176178C, cond=0xE))           # b    0x176178c (sub r1, r1, #1)
    patches.append((0x01761784, 0xE52DB004, t_va, "mode_jump entry clear ctx[+0x91]"))

    # 1. mode_jump 默认分支 (0x01761798): 原 b 0x1761844 (0xEA000029), r1 = MODE - 1 (18..21 -> slot 1..4)
    t_va = cur()
    emit(enc_sub_imm8(2, 1, 18))                       # sub  r2, r1, #18
    check_index(restore=6)  # dense BW/HN parameters at slots 7/8
    emit(enc_b(cur(), 0x01761844, cond=0x8))           # bhi  0x1761844 (原 default)
    emit(enc_add_imm8(2, 2, 1))                        # add  r2, r2, #1 (slot 1..4)
    emit(0xE5C02000 | delta_off)                       # strb r2, [r0, #0x3f] (ctx[+0x91] = slot)
    emit(enc_mov_imm(3, PRESET_MODE_SAFE))             # mov  r3, #1 (安全 preset=1)
    emit(enc_b(cur(), 0x01761850, cond=0xE))           # b    0x1761850 (*r0=r3; ret)
    patches.append((0x01761798, 0xEA000029, t_va, "mode_jump MODE 19..22 -> preset=1, slot=1..4"))

    # 2. Switch A 调校块 (0x01869B74): r3 in 19..22 -> 走 ETERNA 0x1869BC4 (0xF002)
    t_va = cur()
    emit(enc_sub_imm8(2, 3, 19))                       # sub  r2, r3, #19
    check_index()
    emit(enc_b(cur(), 0x01869BC4, cond=0x9))           # bls  0x1869bc4
    emit(enc_b(cur(), 0x01869C04, cond=0xE))           # b    0x1869c04
    patches.append((0x01869B74, 0xEA000022, t_va, "Switch A cal MODE 19..22 -> 0xF002"))

    # 3. Switch B 调校块 (0x01869C1C): r3 in 19..22 -> 走 ETERNA 0x1869CCC (0xF00C)
    t_va = cur()
    emit(enc_sub_imm8(2, 3, 19))                       # sub  r2, r3, #19
    check_index()
    emit(enc_b(cur(), 0x01869CCC, cond=0x9))           # bls  0x1869ccc
    emit(enc_b(cur(), 0x01869D0C, cond=0xE))           # b    0x1869d0c
    patches.append((0x01869C1C, 0xEA00003A, t_va, "Switch B cal MODE 19..22 -> 0xF00C"))

    # 4. Switch C EXIF 黑白/色彩标记 (0x018B82E4): r3 = MODE-1 in 18..21 -> 走 0x18B8380
    t_va = cur()
    emit(enc_sub_imm8(2, 3, 18))                       # sub  r2, r3, #18
    check_index()
    emit(enc_b(cur(), 0x018B8380, cond=0x9))           # bls  0x18b8380
    emit(enc_b(cur(), 0x018B8330, cond=0xE))           # b    0x18b8330
    patches.append((0x018B82E4, 0xEA000011, t_va, "Switch C EXIF color MODE 19..22"))

    # 5. Switch D EXIF 饱和度/动态 (0x018B91C4): r3 in 19..22 -> 走 ETERNA 0x18B921C
    t_va = cur()
    emit(enc_sub_imm8(2, 3, 19))                       # sub  r2, r3, #19
    check_index()
    emit(enc_b(cur(), 0x018B921C, cond=0x9))           # bls  0x18b921c
    emit(enc_b(cur(), 0x018B935C, cond=0xE))           # b    0x18b935c
    patches.append((0x018B91C4, 0xEA000064, t_va, "Switch D EXIF tone MODE 19..22"))

    # 6. Switch E EXIF MakerNote FilmMode (0x018B9894): r3 = MODE-1 in 18..21 -> 0x800, 0x900, 0xA00, 0xB00!
    t_va = cur()
    emit(enc_sub_imm8(2, 3, 18))                       # sub  r2, r3, #18 (0=NC, 1=EB, 2=NN, 3=RA)
    # restore 必须等于 rp_hn/compact 的 sub 常量（10/11），把高位索引精确还原成 MODE-19，
    # 令后续 0xF000 族编码继续以 MODE-19 为基准（compact: BW/F7 + HN/F8；rp_hn: HN/F8 + PF/F9）。
    check_index(restore=11 if rp_hn else 10)  # preserve 0xf700 and 0xf800
    emit(enc_b(cur(), 0x018B98E0, cond=0x8))           # bhi  0x18b98e0 (原 default)
    if film_count > 4:
        emit(enc_cmp_imm8(2, 3))
        emit(enc_add_imm8(0, 2, 8, cond=0x9))          # NC/EB/NN/RA 保留现有编码
        emit(enc_sub_imm8(0, 2, 3, cond=0x8))
        emit(0xE1A00400)                               # lsl r0, r0, #8
        emit(0x83800A0F)                               # orrhi r0, r0, #0xf000
    else:
        emit(enc_add_imm8(0, 2, 8))
        emit(0xE1A00400)
    emit(enc_b(cur(), 0x018B9934, cond=0xE))           # b    0x18b9934 (return r0)
    patches.append((0x018B9894, 0xEA000011, t_va, "Switch E EXIF FilmMode 0x800..0xB00"))

    # 7. Switch F reccfSetDevelopParaFilmSimulation (0x018D30CC): r3 in 19..22 -> [r4,#0x21d] = r3 - 2 (17..20)
    t_va = cur()
    emit(enc_sub_imm8(2, 3, 19))                       # sub  r2, r3, #19
    check_index()
    emit(enc_b(cur(), 0x018D31DC, cond=0x8))           # bhi  0x18d31dc
    emit(enc_sub_imm8(3, 3, 2))                        # sub  r3, r3, #2 (17..20)
    emit(0xE584321D)                                   # str  r3, [r4, #0x21d]
    emit(enc_b(cur(), 0x018D31FC, cond=0xE))           # b    0x18d31fc
    patches.append((0x018D30CC, 0xEA000042, t_va, "Switch F SetDevelopPara 19..22 -> 17..20"))

    # 8. reccfGetDevelopParaFsim (0x018D39F4): r3 = Dev-1 in 16..19 -> [r4,#5] = r3 + 3 (19..22)
    t_va = cur()
    emit(enc_sub_imm8(2, 3, 16))                       # sub  r2, r3, #16
    check_index()
    emit(enc_b(cur(), 0x018D3AF8, cond=0x8))           # bhi  0x18d3af8
    emit(enc_add_imm8(3, 3, 3))                        # add  r3, r3, #3 (19..22)
    emit(0xE5C43005)                                   # strb r3, [r4, #0x5]
    emit(enc_b(cur(), 0x018D3B18, cond=0xE))           # b    0x18d3b18
    patches.append((0x018D39F4, 0xEA00003F, t_va, "GetDevelopParaFsim 17..20 -> 19..22"))

    return struct.pack(f"<{len(insns)}I", *insns), patches


# ---------------------------------------------------------------------------
# 7. 主补丁构建流程
# ---------------------------------------------------------------------------
def patch_ffboot_suite(
    ffboot_in: Path,
    gfx_dat: Path,
    ffboot_out: Path,
    use_chinese: bool = False,
    config_override: Path | None = None,
) -> dict:
    buf = bytearray(ffboot_in.read_bytes())
    if len(buf) < XH1_FFBOOT_MIN_SIZE:
        raise ValueError(f"ffboot.bin 大小不足: {len(buf):,} < {XH1_FFBOOT_MIN_SIZE:,} B")

    # 0. 段头与双空洞全零强校验
    if rd_u32(buf, XH1_SEG0_BASE + 4) != XH1_SEG0_BASE or rd_u32(buf, XH1_SEG0_BASE + 28) != 0xAAAAFFFF:
        raise ValueError("ffboot.bin 0x00B51000 处未找到 X-H1 2.15 seg0 段头")
    if rd_u32(buf, XH1_SEG1_BASE + 4) != XH1_SEG1_BASE or rd_u32(buf, XH1_SEG1_BASE + 28) != 0xAAAAFFFF:
        raise ValueError("ffboot.bin 0x0156D000 处未找到 X-H1 2.15 seg1 段头")
    if any(buf[GVFF_CAVE_START:GVFF_CAVE_END]):
        raise ValueError(f"GVFF 尾区空洞 {GVFF_CAVE_START:#x}..{GVFF_CAVE_END:#x} 非全零，请传入原版未改动 ffboot.bin！")
    if any(buf[SEG1_CAVE_START:SEG1_CAVE_END]):
        raise ValueError(f"seg1 尾区空洞 {SEG1_CAVE_START:#x}..{SEG1_CAVE_END:#x} 非全零，请传入原版未改动 ffboot.bin！")

    # 1. 提取 GFX 50S Classic Neg. 曲线 + 5 个官方 GVFF 模板，并组装 4 款胶片配置
    nc_curves_rgb, nc_template_icons = extract_gfx50s_nc_assets(gfx_dat)
    films = default_custom_film_specs(nc_curves_rgb, use_chinese=use_chinese)

    # 支持外部 JSON 覆写任意一款的 curves_rgb / matrix_q10 / title / comment
    if config_override is not None:
        ov = json.loads(config_override.read_text(encoding="utf-8"))
        for f in films:
            if f["key"] in ov:
                item = ov[f["key"]]
                for k in ("title", "comment", "matrix_q10", "curves_rgb"):
                    if k in item:
                        f[k] = item[k]

    # 强校验 4 款曲线单调性与矩阵维度
    for f in films:
        mat = f["matrix_q10"]
        if len(mat) != 9 or any(not (-4096 <= v <= 4095) for v in mat):
            raise ValueError(f"{f['key']} 矩阵系数非法: {mat}")
        if len(f["curves_rgb"]) != 3 or any(len(ch) != 28 for ch in f["curves_rgb"]):
            raise ValueError(f"{f['key']} 曲线必须为 3x28")

    # 2. 动态分配 GVFF 尾区空间：20 个 GVFF 图标 + 新 ICO_EXT 表 (0xFF000BBB..0xFF000BCF)
    ico_ext_blob = bytearray(buf[OLD_ICO_EXT_VA : OLD_ICO_EXT_VA + 12])
    if struct.unpack_from("<II", ico_ext_blob, 0) != (0x00180014, 1):
        raise ValueError("原厂 ICO_EXT 0x005B5E98 格式异常")

    dyn_cursor = NEW_DYNAMIC_START

    def alloc_gvff_cave(blob: bytes, desc: str) -> int:
        nonlocal dyn_cursor
        va = dyn_cursor
        wr_zero_cave(buf, GVFF_CAVE_START, GVFF_CAVE_END, va, blob, desc)
        dyn_cursor = (dyn_cursor + len(blob) + 3) & ~3
        return va

    next_ico_id = 0xFF000BBC
    total_icons = 0
    for f in films:
        ch1, ch2 = f["letters"]
        icon_set = build_film_gvff_set(nc_template_icons, ch1, ch2, f["use_official_nc_gvff"])
        f["ico_ids"] = {}
        for ic in icon_set:
            va = alloc_gvff_cave(ic["payload"], f"{f['key']}_{ic['kind']}")
            wh = (ic["h"] << 16) | ic["w"]
            ico_ext_blob.extend(struct.pack("<III", wh, ic["flags"], va))
            f["ico_ids"][ic["kind"]] = next_ico_id
            next_ico_id += 1
            total_icons += 1

    max_ico_id = (next_ico_id - 1) & 0xFFFF  # 0x0BCF
    wr_zero_cave(buf, GVFF_CAVE_START, GVFF_CAVE_END, NEW_ICO_EXT_VA, bytes(ico_ext_blob), "NEW_ICO_EXT")
    for va in ICO_EXT_BASE_REFS:
        patch_movw_movt_addr(buf, va, OLD_ICO_EXT_VA, NEW_ICO_EXT_VA, "ICO_EXT base")
    for va in ICO_EXT_MAX_REFS:
        patch_movw_imm_preserve_reg(buf, va, 0x0BBB, max_ico_id, f"ICO_EXT max 0x0BBB->{max_ico_id:#x}")

    # 3. 搬迁 MSG_EXT (原 6 条 0x0F75..0x0F7A) 并追加 4x4=16 条富士内码文本 (0x0F7B..0x0F8A)
    msg_ext_blob = bytearray(buf[OLD_MSG_EXT_VA : OLD_MSG_EXT_VA + 6 * 66])
    eterna_props = struct.unpack_from("<5H", buf, 0x001E0000 + 3481 * 10)
    raw_eterna_props = struct.unpack_from("<5H", buf, 0x001E0000 + 3827 * 10)
    next_msg_id = 0x0F7B
    for f in films:
        f["msg_ids"] = {
            "VALM": next_msg_id,
            "COMMENT": next_msg_id + 1,
            "BKT": next_msg_id + 2,
            "RAW": next_msg_id + 3,
        }
        next_msg_id += 4
        msg_ext_blob.extend(build_msg_ext_entry(f["title"],   eterna_props))
        msg_ext_blob.extend(build_msg_ext_entry(f["comment"], eterna_props))
        msg_ext_blob.extend(build_msg_ext_entry(f["title"],   eterna_props))
        msg_ext_blob.extend(build_msg_ext_entry(f["title"],   raw_eterna_props))

    max_msg_id = next_msg_id - 1  # 0x0F8A
    wr_zero_cave(buf, GVFF_CAVE_START, GVFF_CAVE_END, NEW_MSG_EXT_VA, bytes(msg_ext_blob), "NEW_MSG_EXT")
    for va in MSG_EXT_BASE_REFS:
        patch_movw_movt_addr(buf, va, OLD_MSG_EXT_VA, NEW_MSG_EXT_VA, "MSG_EXT base")
    for va in MSG_EXT_MAX_F79_REFS:
        patch_movw_imm_preserve_reg(buf, va, 0x0F79, max_msg_id, f"MSG_EXT max 0xF79->{max_msg_id:#x}")
    for va in MSG_EXT_MAX_F78_REFS:
        patch_movw_imm_preserve_reg(buf, va, 0x0F78, max_msg_id - 1, f"MSG_EXT max 0xF78->{max_msg_id-1:#x}")

    # 4. 扩展胶片转换表以分离 RA 和 ACROS 的界面编号。
    patch_film_conv_tables(buf, films, alloc_gvff_cave)

    # 5. 扩容 4 张模式能力表 (0x264 / 0x26C / 0x26D / 0x26E) 并搬迁至 NEW_CAP_TABLES_VA
    cap_cursor = NEW_CAP_TABLES_VA
    new_mode_ids = [f["mode_id"] for f in films]
    for ptr_slot_va, old_tbl_va, flags_8b, desc in CAP_TABLE_PTRS:
        new_cap_blob = expand_cap_table(buf, old_tbl_va, new_mode_ids, flags_8b)
        wr_zero_cave(buf, GVFF_CAVE_START, GVFF_CAVE_END, cap_cursor, new_cap_blob, desc)
        wr_u32(buf, ptr_slot_va, cap_cursor, expected=old_tbl_va, desc=f"{desc} ptr")
        cap_cursor = (cap_cursor + len(new_cap_blob) + 3) & ~3
    if cap_cursor > NEW_DYNAMIC_START:
        raise ValueError(f"扩容能力表超出预留区: {cap_cursor:#x} > {NEW_DYNAMIC_START:#x}")

    # 6. 全场景 10 组 (13 个 MenuDescriptor) 菜单同步扩容 (+4 项 -> 20 款胶片)
    def make_insertions(kind: str):
        ins = []
        for f in films:
            ico = f["ico_ids"]
            msg = f["msg_ids"]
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

    menu_groups = [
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

    patched_descriptors = 0
    for gname, desc_vas, old_val, old_disp, mkind in menu_groups:
        val_blob, disp_blob = expand_menu_tables(buf, old_val, old_disp, make_insertions(mkind))
        new_val_va = alloc_gvff_cave(val_blob, f"{gname} val_table")
        new_disp_va = alloc_gvff_cave(disp_blob, f"{gname} disp_table")
        for dva in desc_vas:
            wr_u32(buf, dva + 0x14, new_val_va,  expected=old_val,  desc=f"{gname} {dva:#x} val_ptr")
            wr_u32(buf, dva + 0x18, new_disp_va, expected=old_disp, desc=f"{gname} {dva:#x} disp_ptr")
            patched_descriptors += 1

    # 7. 修正 seg1 中 preset=1 的 2 张 Velvia 辅助表 -> PRO Neg. Hi
    for va, exp_u16, new_u16, desc in PRESET1_AUX_U16_PATCHES:
        wr_u16(buf, va, new_u16, expected=exp_u16, desc=desc)

    # 8. 写入 seg1 多胶片代码桩、9 个跳板、4 套曲线 (672 B) 与 4 套矩阵 (80 B)
    curves_blob = bytearray()
    matrices_blob = bytearray()
    for f in films:
        for ch in f["curves_rgb"]:
            curves_blob.extend(struct.pack("<28H", *ch))
        matrices_blob.extend(struct.pack("<9hH", *f["matrix_q10"], 0))  # 20 B 对齐步长

    stub_build = build_curve_3ch_multi_stub(STUB_BUILD_CURVE_3CH_VA)
    stub_still = build_still_copy_3ch_stub(STUB_STILL_COPY_3CH_VA)
    stub_mat   = build_matrix_hook_multi_stub(STUB_MATRIX_HOOK_VA)
    stub_sw, sw_patches = build_multi_switch_trampolines(STUB_SWITCHES_VA)

    wr_zero_cave(buf, SEG1_CAVE_START, SEG1_CAVE_END, STUB_BUILD_CURVE_3CH_VA, stub_build, "build_curve_3ch_multi")
    wr_zero_cave(buf, SEG1_CAVE_START, SEG1_CAVE_END, STUB_STILL_COPY_3CH_VA,  stub_still, "still_copy_3ch")
    wr_zero_cave(buf, SEG1_CAVE_START, SEG1_CAVE_END, STUB_MATRIX_HOOK_VA,     stub_mat,   "matrix_hook_multi")
    wr_zero_cave(buf, SEG1_CAVE_START, SEG1_CAVE_END, STUB_SWITCHES_VA,        stub_sw,    "switch_trampolines_multi")
    wr_zero_cave(buf, SEG1_CAVE_START, SEG1_CAVE_END, DATA_CURVES_VA,          bytes(curves_blob), "curves_4x3x28")
    wr_zero_cave(buf, SEG1_CAVE_START, SEG1_CAVE_END, DATA_MATRICES_VA,        bytes(matrices_blob), "matrices_4x3x3")

    for pva, exp_old, tgt_va, desc in sw_patches:
        wr_u32(buf, pva, enc_b(pva, tgt_va, link=False), expected=exp_old, desc=desc)

    wr_u32(buf, XH1_MATRIX_HOOK_VA, enc_b(XH1_MATRIX_HOOK_VA, STUB_MATRIX_HOOK_VA, link=True),
           expected=0xE5D53046, desc="matrix_loader hook")
    wr_u32(buf, XH1_STILL_CURVE_COPY_VA, enc_b(XH1_STILL_CURVE_COPY_VA, STUB_STILL_COPY_3CH_VA, link=False),
           expected=0xE92D4830, desc="still_curve_copy redirect")

    for va, old, new, desc in [
        (0x01754C10, 0xE24DD044, 0xE24DD0B4, "LV sub sp #0xb4"),
        (0x01754C18, 0xE24B1044, 0xE24B10B4, "LV sub r1 fp #0xb4"),
        (0x01754C1C, 0xE24B2046, 0xE24B20B6, "LV sub r2 fp #0xb6"),
        (0x01754C20, 0xE24B3048, 0xE24B30B8, "LV sub r3 fp #0xb8"),
        (0x01754C24, 0xEB0009D9, enc_b(0x01754C24, STUB_BUILD_CURVE_3CH_VA, link=True), "LV bl build_curve_3ch_multi"),
        (0x01754C28, 0xE24B0044, 0xE24B00B4, "LV sub r0 fp #0xb4"),
        (0x01754C2C, 0xE24B1046, 0xE24B10B6, "LV sub r1 fp #0xb6"),
        (0x01754C30, 0xE24B2048, 0xE24B20B8, "LV sub r2 fp #0xb8"),
    ]:
        wr_u32(buf, va, new, expected=old, desc=desc)

    lv_ch1_offsets = [240 + i * 8 for i in range(28)]
    lv_ch2_offsets = [464 + i * 8 for i in range(15)] + [588 + i * 12 for i in range(13)]
    lv_pack_patched = 0
    for ch_idx, (offsets, src_base) in enumerate(((lv_ch1_offsets, 0x38), (lv_ch2_offsets, 0x70)), start=1):
        for i, rel_off in enumerate(offsets):
            va = XH1_LV_CURVE_PACK_VA + rel_off
            rd = 4 if (ch_idx == 2 and 14 <= i <= 26) else 12
            wr_u32(buf, va, enc_ldrh_uimm(rd, 0, src_base + i * 2),
                   expected=enc_ldrh_uimm(rd, 0, i * 2), desc=f"LV curve_pack ch{ch_idx}[{i}]")
            lv_pack_patched += 1

    ffboot_out.parent.mkdir(parents=True, exist_ok=True)
    ffboot_out.write_bytes(buf)

    return {
        "output_sha256": hashlib.sha256(buf).hexdigest(),
        "output_size": len(buf),
        "gvff_cave_end_used": hex(dyn_cursor),
        "gvff_cave_free_bytes": GVFF_CAVE_END - dyn_cursor,
        "seg1_switches_end": hex(STUB_SWITCHES_VA + len(stub_sw)),
        "seg1_data_end": hex(DATA_MATRICES_VA + len(matrices_blob)),
        "total_icons": total_icons,
        "max_ico_id": hex(0xFF000000 | max_ico_id),
        "max_msg_id": hex(max_msg_id),
        "patched_descriptors": patched_descriptors,
        "patched_switches": len(sw_patches),
        "lv_pack_patched": lv_pack_patched,
        "films": [
            {
                "key": f["key"], "title": f["title"], "comment": f["comment"],
                "ui": f["ui_id"], "mode": f["mode_id"], "exif": hex(f["exif_filmmode"]),
                "matrix_q10": f["matrix_q10"],
            }
            for f in films
        ],
    }


def export_default_config(gfx_dat: Path, out_json: Path, use_chinese: bool = False) -> None:
    nc_curves_rgb, _ = extract_gfx50s_nc_assets(gfx_dat)
    films = default_custom_film_specs(nc_curves_rgb, use_chinese=use_chinese)
    doc = {
        f["key"]: {
            "title": f["title"],
            "comment": f["comment"],
            "matrix_q10": f["matrix_q10"],
            "curves_rgb": f["curves_rgb"],
        }
        for f in films
    }
    out_json.write_text(json.dumps(doc, indent=2, ensure_ascii=False), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("ffboot_in", type=Path, help="fujimod 生成的原版 X-H1 2.15 ffboot.bin")
    parser.add_argument("-o", "--output", type=Path, required=True, help="输出打完补丁的 ffboot.bin")
    parser.add_argument("--gfx-dat", type=Path, default=Path(__file__).resolve().parent / "GXUP0001.DAT")
    parser.add_argument("--cn", action="store_true", help="菜单简介使用简体中文（默认全语言英文简介）")
    parser.add_argument("--config-json", type=Path, default=None, help="可选：覆盖任意胶片的曲线/矩阵/名称 JSON")
    parser.add_argument("--export-json", type=Path, default=None, help="顺带导出当前 4 款胶片的可编辑参数 JSON")
    args = parser.parse_args()

    if args.export_json is not None:
        export_default_config(args.gfx_dat, args.export_json, use_chinese=args.cn)

    info = patch_ffboot_suite(args.ffboot_in, args.gfx_dat, args.output, use_chinese=args.cn, config_override=args.config_json)
    print("=======================================================================")
    print("X-H1 2.15 多胶片全家桶 (20 款独立胶片模拟) ffboot.bin 构建成功！")
    for f in info["films"]:
        print(f"  + [{f['key']}] {f['title']:22s} | UI={f['ui']:2d} MODE={f['mode']} EXIF={f['exif']} | {f['comment']!r}")
    print(f"  GVFF 矢量图标   : {info['total_icons']} 个（ID 0xFF000BBC..{info['max_ico_id']}）")
    print(f"  MSG_EXT 文本    : 16 条（上限 {info['max_msg_id']}，全 UI Core 27 处放行 + 富士 0xE100 内码）")
    print(f"  GVFF 黄金空洞   : 已用至 {info['gvff_cave_end_used']}（剩余 {info['gvff_cave_free_bytes']:,} B）")
    print(f"  seg1 黄金空洞   : 跳板末尾 {info['seg1_switches_end']}，数据末尾 {info['seg1_data_end']}")
    print(f"  扩充菜单描述头  : {info['patched_descriptors']} 个 + 4 张扩容能力表 + 6 处 Velvia 辅助表修正")
    print(f"  输出文件        : {args.output} ({info['output_size']:,} B)")
    print(f"  输出 SHA-256    : {info['output_sha256']}")
    print("=======================================================================")


if __name__ == "__main__":
    main()
