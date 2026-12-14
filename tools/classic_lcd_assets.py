"""X-H1 Classic Shoulder Display 统一 1bpp 绘图工具与 22 款原创复古胶卷标签生成器。

提供能力：
1. PNG / PBM 图像导入 -> 居中裁剪/缩放 -> 阈值二值化 / 可选反色 -> 128×128 1bpp MSB-first 打包与 SHA-256 校验；
2. 原创 22 款单色复古胶卷盒标签（不复制商业商标与未授权包装，采用原创胶片齿孔、黑白反色色块、
   几何纹理、大字缩写与副标题区分 22 款胶片，针对阳光反射与背光高对比度可读性专门优化）；
3. 导出原尺寸 128×128 PNG、3× 放大单图预览及 22 款拼图总览图，方便离线审图与校验。
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from PIL import Image

# 全部 22 款胶片的权威 MODE ID 映射（已逐字模核对原厂 0x0102D724 + 0x029D32A4）
# 字段: (slot_idx, mode_id, key, big_code, sub_title, tag_right, style, in_20_film)
# 严禁混淆: ACROS+R = MODE 15, ACROS+Ye = MODE 16, ACROS+G = MODE 17, RA = MODE 22
VINTAGE_FILM_SPECS: tuple[tuple[int, int, str, str, str, str, str, bool], ...] = (
    (0,   0, "PROVIA",  "STD",   "PROVIA 100",    "COLOR",  "stripe_diag", True),
    (1,   1, "ASTIA",   "ASTIA", "SOFT COLOR",    "100",    "dots_soft",   True),
    (2,   3, "VELVIA",  "VELV",  "VIVID CHROME",  "50",     "bold_bars",   True),
    (3,   5, "SEPIA",   "SEPIA", "WARM MONO",     "TONE",   "vintage_dbl", True),
    (4,   7, "BW",      "B&W",   "MONOCHROME",    "MONO",   "invert_full", True),
    (5,   8, "BW_R",    "B+R",   "MONO RED FLT",  "RED",    "invert_flt",  True),
    (6,   9, "BW_YE",   "B+Ye",  "MONO YEL FLT",  "YEL",    "invert_flt",  True),
    (7,  10, "BW_G",    "B+G",   "MONO GRN FLT",  "GRN",    "invert_flt",  True),
    (8,  11, "PNS",     "NS",    "PRO NEG STD",   "160",    "grid_fine",   True),
    (9,  12, "PNH",     "NH",    "PRO NEG HI",    "160H",   "grid_bold",   True),
    (10, 13, "CC",      "CC",    "CLASSIC CHRM",  "DOCU",   "band_split",  True),
    (11, 14, "ACROS",   "ACROS", "FINE B&W 100",  "100II",  "acros_dark",  True),
    (12, 15, "ACROS_R", "A+R",   "ACROS RED",     "R-FLT",  "acros_flt",   True),
    (13, 16, "ACROS_Y", "A+Ye",  "ACROS YELLOW",  "Y-FLT",  "acros_flt",   True),
    (14, 17, "ACROS_G", "A+G",   "ACROS GREEN",   "G-FLT",  "acros_flt",   True),
    (15, 18, "ETERNA",  "ETR",   "CINEMA 250D",   "CINE",   "cinema_perf", True),
    (16, 19, "NC",      "NC",    "CLASSIC NEG",   "400",    "classic_neg", True),
    (17, 20, "EB",      "EB",    "BLEACH BYPASS", "CINE",   "cinema_dark", True),
    (18, 21, "NN",      "NN",    "NOSTALGIC NEG", "200",    "step_frame",  True),
    (19, 22, "RA",      "RA",    "REALA ACE",     "ACE",    "ace_prism",   True),
    (20, 23, "FC",      "FC",    "COLOR NEG 100", "100",    "color_100",   False),
    (21, 24, "P4",      "P400",  "PORTRAIT 400",  "400",    "portra_400",  False),
)

RICOH_POSITIVE_SPEC = (17, 20, "EB", "PF", "POSITIVE FILM", "100", "ricoh_diagonal", True)
RICOH_VINTAGE_SPECS = (
    (22, 25, "NF", "NF", "NEGATIVE FILM", "400", "ricoh_negative", False),
    (23, 26, "RV", "RV", "VIVID", "100", "ricoh_bars", False),
    (24, 27, "RT", "RT", "RETRO", "400", "ricoh_retro", False),
    (25, 28, "RS", "RS", "STANDARD", "100", "ricoh_grid", False),
    (26, 29, "BW", "BW", "B&W", "MONO", "ricoh_mono", False),
)
NATURAL_SPEC = (27, 30, "HN", "HN", "HASSELBLAD", "DAYLIGHT", "natural_daylight", False)
VINTAGE_FILM_COUNTS = (20, 22, 24, 27, 28, 29)


def active_vintage_specs(film_count: int) -> list[tuple[int, int, str, str, str, str, str, bool]]:
    if film_count == 20:
        return [spec for spec in VINTAGE_FILM_SPECS if spec[7]]
    if film_count == 22:
        return list(VINTAGE_FILM_SPECS)
    if film_count == 24:
        return [*VINTAGE_FILM_SPECS, (22, *RICOH_VINTAGE_SPECS[-1][1:]), (23, *NATURAL_SPEC[1:])]
    if film_count == 29:
        positive = (28, 31, "PF", *RICOH_POSITIVE_SPEC[3:7], False)
        return [*VINTAGE_FILM_SPECS, *RICOH_VINTAGE_SPECS, NATURAL_SPEC, positive]
    if film_count in (27, 28):
        return [
            *(RICOH_POSITIVE_SPEC if spec[2] == "EB" else spec for spec in VINTAGE_FILM_SPECS),
            *RICOH_VINTAGE_SPECS,
            *([NATURAL_SPEC] if film_count == 28 else []),
        ]
    raise ValueError(f"无法识别的复古肩屏胶片档位: {film_count}")

# 清晰锐利的 5×7 大写/数字/符号像素字库（支持整数倍放大，零抗锯齿毛边）
FONT_5X7: dict[str, tuple[str, ...]] = {
    "A": ("01110", "10001", "10001", "11111", "10001", "10001", "10001"),
    "B": ("11110", "10001", "10001", "11110", "10001", "10001", "11110"),
    "C": ("01111", "10000", "10000", "10000", "10000", "10000", "01111"),
    "D": ("11110", "10001", "10001", "10001", "10001", "10001", "11110"),
    "E": ("11111", "10000", "10000", "11110", "10000", "10000", "11111"),
    "F": ("11111", "10000", "10000", "11110", "10000", "10000", "10000"),
    "G": ("01111", "10000", "10000", "10111", "10001", "10001", "01110"),
    "H": ("10001", "10001", "10001", "11111", "10001", "10001", "10001"),
    "I": ("01110", "00100", "00100", "00100", "00100", "00100", "01110"),
    "J": ("00111", "00010", "00010", "00010", "10010", "10010", "01100"),
    "K": ("10001", "10010", "10100", "11000", "10100", "10010", "10001"),
    "L": ("10000", "10000", "10000", "10000", "10000", "10000", "11111"),
    "M": ("10001", "11011", "10101", "10101", "10001", "10001", "10001"),
    "N": ("10001", "11001", "11001", "10101", "10011", "10011", "10001"),
    "O": ("01110", "10001", "10001", "10001", "10001", "10001", "01110"),
    "P": ("11110", "10001", "10001", "11110", "10000", "10000", "10000"),
    "Q": ("01110", "10001", "10001", "10001", "10101", "10010", "01101"),
    "R": ("11110", "10001", "10001", "11110", "10100", "10010", "10001"),
    "S": ("01111", "10000", "10000", "01110", "00001", "00001", "11110"),
    "T": ("11111", "00100", "00100", "00100", "00100", "00100", "00100"),
    "U": ("10001", "10001", "10001", "10001", "10001", "10001", "01110"),
    "V": ("10001", "10001", "10001", "10001", "10001", "01010", "00100"),
    "W": ("10001", "10001", "10001", "10101", "10101", "11011", "10001"),
    "X": ("10001", "10001", "01010", "00100", "01010", "10001", "10001"),
    "Y": ("10001", "10001", "01010", "00100", "00100", "00100", "00100"),
    "Z": ("11111", "00001", "00010", "00100", "01000", "10000", "11111"),
    "e": ("00000", "00000", "01110", "10001", "11111", "10000", "01111"),
    "0": ("01110", "10011", "10011", "10101", "11001", "11001", "01110"),
    "1": ("00100", "01100", "00100", "00100", "00100", "00100", "01110"),
    "2": ("01110", "10001", "00001", "00110", "01000", "10000", "11111"),
    "3": ("11110", "00001", "00001", "01110", "00001", "00001", "11110"),
    "4": ("00010", "00110", "01010", "10010", "11111", "00010", "00010"),
    "5": ("11111", "10000", "11110", "00001", "00001", "10001", "01110"),
    "6": ("01110", "10000", "11110", "10001", "10001", "10001", "01110"),
    "7": ("11111", "00001", "00010", "00100", "01000", "01000", "01000"),
    "8": ("01110", "10001", "10001", "01110", "10001", "10001", "01110"),
    "9": ("01110", "10001", "10001", "01111", "00001", "00010", "01100"),
    "+": ("00000", "00100", "00100", "11111", "00100", "00100", "00000"),
    "-": ("00000", "00000", "00000", "11111", "00000", "00000", "00000"),
    "&": ("01100", "10010", "10100", "01000", "10101", "10010", "01101"),
    ".": ("00000", "00000", "00000", "00000", "00000", "01100", "01100"),
    "/": ("00001", "00010", "00010", "00100", "01000", "01000", "10000"),
    " ": ("00000", "00000", "00000", "00000", "00000", "00000", "00000"),
}

# 超精致 3×5 微型像素字库（用于底部数据背三栏小标题：SHUTTER / F-NO / ISO）
FONT_3X5: dict[str, tuple[str, ...]] = {
    "A": ("010", "101", "111", "101", "101"),
    "E": ("111", "100", "110", "100", "111"),
    "F": ("111", "100", "110", "100", "100"),
    "H": ("101", "101", "111", "101", "101"),
    "I": ("111", "010", "010", "010", "111"),
    "N": ("101", "111", "111", "101", "101"),
    "O": ("010", "101", "101", "101", "010"),
    "P": ("110", "101", "110", "100", "100"),
    "R": ("110", "101", "110", "101", "101"),
    "S": ("011", "100", "010", "001", "110"),
    "T": ("111", "010", "010", "010", "010"),
    "U": ("101", "101", "101", "101", "111"),
    "-": ("000", "000", "111", "000", "000"),
    " ": ("000", "000", "000", "000", "000"),
}

# Stage S3 复古数据背实时曝光 11px 高清晰加粗像素字库（w <= 8 -> 每行 1 字节，共 11 B/字模）
# 严格覆盖原厂 0x026A6BE0(2/3/4) 全部可能输出字符：0-9 . / " ' - F B U L A T O 空格
# 顺序固定：索引 0..21 对应 glyph_id FIRST_EXP_GLYPH + idx
EXPOSURE_FONT_SPECS: tuple[tuple[str, int, tuple[str, ...]], ...] = (
    ("0", 6, (
        "011100",
        "110110",
        "110110",
        "110110",
        "110110",
        "110110",
        "110110",
        "110110",
        "110110",
        "110110",
        "011100",
    )),
    ("1", 6, (
        "001100",
        "011100",
        "111100",
        "001100",
        "001100",
        "001100",
        "001100",
        "001100",
        "001100",
        "001100",
        "111110",
    )),
    ("2", 6, (
        "011100",
        "110110",
        "100110",
        "000110",
        "001100",
        "011000",
        "110000",
        "110000",
        "110000",
        "111110",
        "111110",
    )),
    ("3", 6, (
        "011100",
        "110110",
        "000110",
        "000110",
        "011100",
        "011100",
        "000110",
        "000110",
        "000110",
        "110110",
        "011100",
    )),
    ("4", 6, (
        "000110",
        "001110",
        "011110",
        "110110",
        "110110",
        "111110",
        "111110",
        "000110",
        "000110",
        "000110",
        "000110",
    )),
    ("5", 6, (
        "111110",
        "111110",
        "110000",
        "110000",
        "111100",
        "000110",
        "000110",
        "000110",
        "000110",
        "110110",
        "011100",
    )),
    ("6", 6, (
        "011100",
        "110110",
        "110000",
        "110000",
        "111100",
        "110110",
        "110110",
        "110110",
        "110110",
        "110110",
        "011100",
    )),
    ("7", 6, (
        "111110",
        "111110",
        "000110",
        "000110",
        "001100",
        "001100",
        "011000",
        "011000",
        "011000",
        "011000",
        "011000",
    )),
    ("8", 6, (
        "011100",
        "110110",
        "110110",
        "110110",
        "011100",
        "011100",
        "110110",
        "110110",
        "110110",
        "110110",
        "011100",
    )),
    ("9", 6, (
        "011100",
        "110110",
        "110110",
        "110110",
        "110110",
        "011110",
        "000110",
        "000110",
        "000110",
        "110110",
        "011100",
    )),
    (".", 3, (
        "000",
        "000",
        "000",
        "000",
        "000",
        "000",
        "000",
        "000",
        "110",
        "110",
        "110",
    )),
    ("/", 5, (
        "00010",
        "00010",
        "00110",
        "00100",
        "00100",
        "01100",
        "01000",
        "01000",
        "11000",
        "10000",
        "10000",
    )),
    ('"', 5, (
        "10100",
        "10100",
        "10100",
        "10100",
        "00000",
        "00000",
        "00000",
        "00000",
        "00000",
        "00000",
        "00000",
    )),
    ("'", 3, (
        "110",
        "110",
        "100",
        "100",
        "000",
        "000",
        "000",
        "000",
        "000",
        "000",
        "000",
    )),
    ("-", 5, (
        "00000",
        "00000",
        "00000",
        "00000",
        "11110",
        "11110",
        "00000",
        "00000",
        "00000",
        "00000",
        "00000",
    )),
    ("F", 6, (
        "111110",
        "111110",
        "110000",
        "110000",
        "111100",
        "111100",
        "110000",
        "110000",
        "110000",
        "110000",
        "110000",
    )),
    ("B", 6, (
        "111100",
        "110110",
        "110110",
        "110110",
        "111100",
        "111100",
        "110110",
        "110110",
        "110110",
        "110110",
        "111100",
    )),
    ("U", 6, (
        "110110",
        "110110",
        "110110",
        "110110",
        "110110",
        "110110",
        "110110",
        "110110",
        "110110",
        "110110",
        "011100",
    )),
    ("L", 6, (
        "110000",
        "110000",
        "110000",
        "110000",
        "110000",
        "110000",
        "110000",
        "110000",
        "110000",
        "111110",
        "111110",
    )),
    ("A", 6, (
        "011100",
        "110110",
        "110110",
        "110110",
        "110110",
        "111110",
        "111110",
        "110110",
        "110110",
        "110110",
        "110110",
    )),
    ("T", 6, (
        "111110",
        "111110",
        "001100",
        "001100",
        "001100",
        "001100",
        "001100",
        "001100",
        "001100",
        "001100",
        "001100",
    )),
    ("O", 6, (
        "011100",
        "110110",
        "110110",
        "110110",
        "110110",
        "110110",
        "110110",
        "110110",
        "110110",
        "110110",
        "011100",
    )),
    (" ", 4, (
        "0000",
        "0000",
        "0000",
        "0000",
        "0000",
        "0000",
        "0000",
        "0000",
        "0000",
        "0000",
        "0000",
    )),
    # --- 底部电量微窗专用 8px 高清晰字模（'a'..'j' = 0..9, '%' = 百分号, '_' = 2px 间隙, 'm' = 8px '-', 'v'..'z' = 0..4 格 16×8 电池图标）---
    ("a", 5, (
        "01100",
        "10010",
        "10010",
        "10010",
        "10010",
        "10010",
        "01100",
        "00000",
    )),
    ("b", 5, (
        "00100",
        "01100",
        "00100",
        "00100",
        "00100",
        "00100",
        "01110",
        "00000",
    )),
    ("c", 5, (
        "01100",
        "10010",
        "00010",
        "00100",
        "01000",
        "10000",
        "11110",
        "00000",
    )),
    ("d", 5, (
        "11100",
        "00010",
        "00010",
        "01100",
        "00010",
        "00010",
        "11100",
        "00000",
    )),
    ("e", 5, (
        "00100",
        "01100",
        "10100",
        "11110",
        "00100",
        "00100",
        "00100",
        "00000",
    )),
    ("f", 5, (
        "11110",
        "10000",
        "11100",
        "00010",
        "00010",
        "10010",
        "01100",
        "00000",
    )),
    ("g", 5, (
        "01100",
        "10000",
        "11100",
        "10010",
        "10010",
        "10010",
        "01100",
        "00000",
    )),
    ("h", 5, (
        "11110",
        "00010",
        "00100",
        "00100",
        "01000",
        "01000",
        "01000",
        "00000",
    )),
    ("i", 5, (
        "01100",
        "10010",
        "10010",
        "01100",
        "10010",
        "10010",
        "01100",
        "00000",
    )),
    ("j", 5, (
        "01100",
        "10010",
        "10010",
        "01110",
        "00010",
        "00100",
        "01000",
        "00000",
    )),
    ("%", 6, (
        "110010",
        "110100",
        "000100",
        "001000",
        "010000",
        "010110",
        "100110",
        "000000",
    )),
    ("m", 5, (
        "00000",
        "00000",
        "00000",
        "11110",
        "00000",
        "00000",
        "00000",
        "00000",
    )),
    ("_", 2, (
        "00",
        "00",
        "00",
        "00",
        "00",
        "00",
        "00",
        "00",
    )),
    # 5 档 16×8 电池图标：v=0格(低电), w=1格, x=2格, y=3格, z=4格(满电)
    ("v", 16, (
        "1111111111111110",
        "1000000000000010",
        "1000000000000011",
        "1000000000000011",
        "1000000000000011",
        "1000000000000011",
        "1000000000000010",
        "1111111111111110",
    )),
    ("w", 16, (
        "1111111111111110",
        "1000000000000010",
        "1011000000000011",
        "1011000000000011",
        "1011000000000011",
        "1011000000000011",
        "1000000000000010",
        "1111111111111110",
    )),
    ("x", 16, (
        "1111111111111110",
        "1000000000000010",
        "1011011000000011",
        "1011011000000011",
        "1011011000000011",
        "1011011000000011",
        "1000000000000010",
        "1111111111111110",
    )),
    ("y", 16, (
        "1111111111111110",
        "1000000000000010",
        "1011011011000011",
        "1011011011000011",
        "1011011011000011",
        "1011011011000011",
        "1000000000000010",
        "1111111111111110",
    )),
    ("z", 16, (
        "1111111111111110",
        "1000000000000010",
        "1011011011011011",
        "1011011011011011",
        "1011011011011011",
        "1011011011011011",
        "1000000000000010",
        "1111111111111110",
    )),
)

EXPOSURE_FONT_HEIGHT = 11
EXPOSURE_CHAR_MAP: dict[str, tuple[int, int, bytes]] = {}
EXPOSURE_CHAR_HEIGHT: dict[str, int] = {}
for _idx, (_ch, _w, _rows) in enumerate(EXPOSURE_FONT_SPECS):
    _h = len(_rows)
    _stride = (_w + 7) // 8
    assert _h in (8, 11) and all(len(r) == _w for r in _rows)
    _b = bytearray(_h * _stride)
    for _ry, _row in enumerate(_rows):
        for _rx, _bit in enumerate(_row):
            if _bit == "1":
                _b[_ry * _stride + (_rx >> 3)] |= 1 << (7 - (_rx & 7))
    EXPOSURE_CHAR_MAP[_ch] = (_idx, _w, bytes(_b))
    EXPOSURE_CHAR_HEIGHT[_ch] = _h

# Stage S3 统一曝光数据背三栏与底部电量微窗几何坐标（全 24 款严格对齐）
EXP_BAR_Y0 = 84
EXP_BAR_Y1 = 114
EXP_TEXT_Y = 98
# (左边界, 宽度) —— 快门 / 光圈 / ISO
EXP_BOX_SHUTTER = (5, 48)    # x=5..52, center=29
EXP_BOX_APERTURE = (56, 28)  # x=56..83, center=70
EXP_BOX_ISO = (87, 37)       # x=87..123, center=105
# 底部齿孔带正中央「电量片边窗」（外框 x=37..90, y=116..127，左右各留 2 个对称 35mm 齿孔）
BAT_WIN_X0 = 37
BAT_WIN_Y0 = 116
BAT_WIN_X1 = 91
BAT_WIN_Y1 = 128
BAT_BOX = (38, 52)           # 内部白区 x=38..89, w=52, center=64
BAT_TEXT_Y = 118             # 8px 电池与百分比居中于 y=118..125（上下各留 1px 白边）


class Canvas1bpp:
    """128×128 1bpp 单色像素画布（1 = 前景深色墨水，0 = 浅底色）。"""

    def __init__(self, width: int = 128, height: int = 128, fill: int = 0) -> None:
        self.w = width
        self.h = height
        self.px = [[1 if fill else 0] * width for _ in range(height)]

    def set(self, x: int, y: int, val: int = 1) -> None:
        if 0 <= x < self.w and 0 <= y < self.h:
            self.px[y][x] = 1 if val else 0

    def fill_rect(self, x0: int, y0: int, x1: int, y1: int, val: int = 1) -> None:
        for y in range(max(0, y0), min(self.h, y1)):
            for x in range(max(0, x0), min(self.w, x1)):
                self.px[y][x] = 1 if val else 0

    def invert_rect(self, x0: int, y0: int, x1: int, y1: int) -> None:
        for y in range(max(0, y0), min(self.h, y1)):
            for x in range(max(0, x0), min(self.w, x1)):
                self.px[y][x] ^= 1

    def rect(self, x0: int, y0: int, x1: int, y1: int, val: int = 1, thick: int = 1) -> None:
        for t in range(thick):
            for x in range(x0 + t, x1 - t):
                self.set(x, y0 + t, val)
                self.set(x, y1 - 1 - t, val)
            for y in range(y0 + t, y1 - t):
                self.set(x0 + t, y, val)
                self.set(x1 - 1 - t, y, val)

    def hline(self, x0: int, x1: int, y: int, val: int = 1, step: int = 1) -> None:
        for x in range(x0, x1, step):
            self.set(x, y, val)

    def vline(self, x: int, y0: int, y1: int, val: int = 1, step: int = 1) -> None:
        for y in range(y0, y1, step):
            self.set(x, y, val)

    def text_width(self, text: str, scale: int = 1, gap: int | None = None) -> int:
        if not text:
            return 0
        g = scale if gap is None else gap
        return len(text) * (5 * scale) + (len(text) - 1) * g

    def draw_text(
        self,
        text: str,
        x0: int,
        y0: int,
        *,
        scale: int = 1,
        gap: int | None = None,
        val: int = 1,
        bold: bool = False,
    ) -> None:
        g = scale if gap is None else gap
        cx = x0
        for ch in text:
            glyph = FONT_5X7.get(ch, FONT_5X7.get(ch.upper(), FONT_5X7[" "]))
            for gy, row in enumerate(glyph):
                for gx, bit in enumerate(row):
                    if bit == "1":
                        for dy in range(scale):
                            for dx in range(scale):
                                self.set(cx + gx * scale + dx, y0 + gy * scale + dy, val)
                                if bold:
                                    self.set(cx + gx * scale + dx + 1, y0 + gy * scale + dy, val)
            cx += 5 * scale + g

    def draw_text_centered(
        self,
        text: str,
        cx0: int,
        cx1: int,
        y0: int,
        *,
        scale: int = 1,
        gap: int | None = None,
        val: int = 1,
        bold: bool = False,
    ) -> None:
        tw = self.text_width(text, scale=scale, gap=gap) + (1 if bold else 0)
        x0 = cx0 + (cx1 - cx0 - tw) // 2
        self.draw_text(text, x0, y0, scale=scale, gap=gap, val=val, bold=bold)

    def draw_text_3x5_centered(self, text: str, cx0: int, cx1: int, y0: int, *, val: int = 1) -> None:
        if not text:
            return
        tw = len(text) * 4 - 1
        cx = cx0 + (cx1 - cx0 - tw) // 2
        for ch in text:
            glyph = FONT_3X5.get(ch.upper(), FONT_3X5[" "])
            for gy, row in enumerate(glyph):
                for gx, bit in enumerate(row):
                    if bit == "1":
                        self.set(cx + gx, y0 + gy, val)
            cx += 4

    def to_1bpp(self) -> bytes:
        stride = (self.w + 7) // 8
        out = bytearray(stride * self.h)
        for y in range(self.h):
            for x in range(self.w):
                if self.px[y][x]:
                    out[y * stride + (x >> 3)] |= 1 << (7 - (x & 7))
        return bytes(out)


def _draw_sprockets_top_bottom(
    cv: Canvas1bpp,
    *,
    dark_band: bool = True,
    count: int = 7,
    band_h: int = 15,
) -> None:
    """绘制顶部与底部 35mm 复古胶片齿孔带（支持 15px 标准带与 12px 紧凑带）。"""
    fg = 1 if dark_band else 0
    hole = 0 if dark_band else 1
    cv.fill_rect(0, 0, 128, band_h, fg)
    cv.fill_rect(0, 128 - band_h, 128, 128, fg)
    # 齿孔间距均匀分布
    step = 18
    start_x = (128 - (count * step - 8)) // 2
    htop = 2 if band_h <= 12 else 3
    hbot = band_h - htop
    btop = 128 - band_h + htop
    bbot = 128 - htop
    for i in range(count):
        hx = start_x + i * step
        cv.fill_rect(hx, htop, hx + 10, hbot, hole)
        cv.fill_rect(hx, btop, hx + 10, bbot, hole)
        # 齿孔四角圆化 1px
        for rx, ry in ((hx, htop), (hx + 9, htop), (hx, hbot - 1), (hx + 9, hbot - 1),
                       (hx, btop), (hx + 9, btop), (hx, bbot - 1), (hx + 9, bbot - 1)):
            cv.set(rx, ry, fg)
    cv.hline(0, 128, band_h, 1)
    cv.hline(0, 128, 127 - band_h, 1)


def _draw_exposure_data_bar(cv: Canvas1bpp) -> None:
    """绘制 Stage S3 统一复古数据背三栏曝光仪表盘（y=84..114，全 22 款像素坐标完全对齐）。

    实时数值区 (y=94..113) 始终留纯白底 (0)，确保动态叠加的 11px 黑字在 22 款胶片、
    普通模式与背光/黑底反色模式下均保持极高反差与零错配。
    """
    # 外框与底色清白
    cv.fill_rect(2, EXP_BAR_Y0, 126, EXP_BAR_Y1 + 1, 0)
    cv.rect(2, EXP_BAR_Y0, 126, EXP_BAR_Y1 + 1, 1, thick=1)
    # 顶部三栏深色标题带 (y=85..93)
    cv.fill_rect(3, EXP_BAR_Y0 + 1, 125, EXP_BAR_Y0 + 10, 1)
    # 标题带白字（SHUTTER / F-STOP / ISO）+ 白细竖分割线
    cv.draw_text_3x5_centered("SHUTTER", 4, 54, EXP_BAR_Y0 + 3, val=0)
    cv.draw_text_3x5_centered("F-STOP", 55, 85, EXP_BAR_Y0 + 3, val=0)
    cv.draw_text_3x5_centered("ISO", 86, 124, EXP_BAR_Y0 + 3, val=0)
    cv.vline(54, EXP_BAR_Y0 + 1, EXP_BAR_Y0 + 10, 0)
    cv.vline(85, EXP_BAR_Y0 + 1, EXP_BAR_Y0 + 10, 0)
    # 数值区竖分割线 (y=94..113)
    cv.vline(54, EXP_BAR_Y0 + 10, EXP_BAR_Y1, 1)
    cv.vline(85, EXP_BAR_Y0 + 10, EXP_BAR_Y1, 1)
    # 底部 35mm 齿孔带正中央「电量片边窗」（纯白底 + 1px 黑框，左右对称保留各 2 个齿孔）
    cv.fill_rect(BAT_WIN_X0, BAT_WIN_Y0, BAT_WIN_X1, BAT_WIN_Y1, 0)
    cv.rect(BAT_WIN_X0, BAT_WIN_Y0, BAT_WIN_X1, BAT_WIN_Y1, 1, thick=1)


def _draw_cinema_sprockets_sides(cv: Canvas1bpp, *, dark_bg: bool = False) -> None:
    """绘制电影胶片风格左右双侧齿孔（ETERNA / EB 专属辨识元素）。"""
    if dark_bg:
        cv.fill_rect(0, 0, 128, 128, 1)
    cv.fill_rect(0, 0, 16, 128, 1)
    cv.fill_rect(112, 0, 128, 128, 1)
    for i in range(7):
        hy = 4 + i * 18
        cv.fill_rect(3, hy, 13, hy + 10, 0)
        cv.fill_rect(115, hy, 125, hy + 10, 0)
        for rx, ry in ((3, hy), (12, hy), (3, hy + 9), (12, hy + 9),
                       (115, hy), (124, hy), (115, hy + 9), (124, hy + 9)):
            cv.set(rx, ry, 1)
    cv.vline(16, 0, 128, 1)
    cv.vline(111, 0, 128, 1)


def _draw_pattern_zone(cv: Canvas1bpp, x0: int, y0: int, x1: int, y1: int, pattern: str, val: int = 1) -> None:
    """在指定装饰带绘制原创单色几何纹理，用于区分不同胶片家族。"""
    for y in range(y0, y1):
        for x in range(x0, x1):
            on = False
            if pattern == "diag":
                on = ((x + y) % 6) < 2
            elif pattern == "dots":
                on = (x % 4 == 1) and (y % 4 == 1)
            elif pattern == "bars":
                on = (x % 6) < 3
            elif pattern == "grid":
                on = (x % 5 == 0) or (y % 5 == 0)
            elif pattern == "checker":
                on = ((x // 3) + (y // 3)) & 1 == 1
            elif pattern == "grain":
                # 确定性伪随机细颗粒（ACROS 银盐质感）
                h = ((x * 73856093) ^ (y * 19349663)) & 0xFF
                on = h < 42
            elif pattern == "prism":
                on = ((abs(x - (x0 + x1) // 2) + abs(y - (y0 + y1) // 2)) % 6) < 2
            elif pattern == "hlines":
                on = (y % 3) == 0
            if on:
                cv.set(x, y, val)


def _draw_ricoh_cover(cv: Canvas1bpp, code: str, title: str, tag: str, style: str) -> None:
    patterns = {
        "ricoh_diagonal": "diag",
        "ricoh_negative": "checker",
        "ricoh_bars": "bars",
        "ricoh_retro": "hlines",
        "ricoh_grid": "grid",
        "ricoh_mono": "grain",
    }
    _draw_sprockets_top_bottom(cv, dark_band=True, band_h=12)
    cv.fill_rect(5, 14, 123, 26, 1)
    cv.fill_rect(91, 16, 120, 24, 0)
    cv.draw_text_centered("RICOH", 7, 87, 17, val=0)
    cv.draw_text_centered(tag, 91, 120, 17)

    cv.rect(5, 27, 123, 82, 1)
    dark = style == "ricoh_mono"
    ink = int(not dark)
    cv.fill_rect(6, 28, 122, 81, int(dark))
    _draw_pattern_zone(cv, 9, 31, 30, 78, patterns[style], val=ink)
    cv.vline(33, 30, 79, ink)
    cv.draw_text_centered(code, 35, 121, 32, scale=5, val=ink)
    cv.draw_text_centered(title, 35, 121, 71, val=ink)


def render_vintage_film_bitmap(mode_id: int, *, with_exposure_bar: bool = True, film_count: int = 22) -> bytes:
    """渲染指定 MODE ID 的 128×128 1bpp 原创复古胶卷盒标签。

    with_exposure_bar=True（Stage S3 默认）：保留复古胶片齿孔与每款招牌大字主视觉，
    底部 y=84..114 统一为三栏复古数据背曝光槽（SHUTTER | F-NO | ISO），供实时叠加。
    """
    spec_map = {s[1]: s for s in active_vintage_specs(film_count)}
    if mode_id not in spec_map:
        raise ValueError(f"不支持的复古肩屏胶片 MODE ID: {mode_id}")
    _slot, _mid, key, big_code, sub_title, tag_right, style, _in20 = spec_map[mode_id]

    cv = Canvas1bpp(128, 128, fill=0)

    if style == "natural_daylight":
        _draw_sprockets_top_bottom(cv, dark_band=True, band_h=12)
        cv.fill_rect(5, 14, 123, 27, 1)
        cv.draw_text_centered(sub_title, 5, 123, 17, gap=4, val=0)
        cv.rect(5, 28, 123, 82, 1)
        cv.draw_text_centered(big_code, 5, 123, 32, scale=5, gap=8, bold=True)
        cv.draw_text_centered(tag_right, 5, 123, 71, gap=2)
        cv.hline(12, 30, 74)
        cv.hline(98, 116, 74)
        if with_exposure_bar:
            _draw_exposure_data_bar(cv)
        return cv.to_1bpp()

    if style.startswith("ricoh_"):
        _draw_ricoh_cover(cv, big_code, sub_title, tag_right, style)
        if with_exposure_bar:
            _draw_exposure_data_bar(cv)
        return cv.to_1bpp()

    if with_exposure_bar:
        # ---- Stage S3 构图：12px 上下齿孔 + y=13..82 复古胶卷盒主视觉 + y=84..114 实时曝光三栏 ----
        if style in ("cinema_perf", "cinema_dark"):
            dark = style == "cinema_dark"
            _draw_sprockets_top_bottom(cv, dark_band=True, count=7, band_h=12)
            # 上部电影场记板宽银幕构图（左右紧凑小齿孔 10px + 中央宽幅片名）
            if dark:
                cv.fill_rect(0, 13, 128, 84, 1)
            cv.fill_rect(0, 13, 12, 84, 1)
            cv.fill_rect(116, 13, 128, 84, 1)
            for i in range(4):
                hy = 17 + i * 17
                cv.fill_rect(2, hy, 10, hy + 9, 0)
                cv.fill_rect(118, hy, 126, hy + 9, 0)
            fg = 0 if dark else 1
            bg = 1 if dark else 0
            cv.rect(14, 14, 114, 83, fg, thick=2)
            cv.fill_rect(16, 16, 112, 29, fg)
            cv.draw_text_centered(sub_title, 16, 112, 19, scale=1, val=bg)
            sc = 4 if len(big_code) <= 3 else 3
            ty = 32 + (40 - 7 * sc) // 2
            cv.draw_text_centered(big_code, 16, 112, ty, scale=sc, gap=3, val=fg, bold=True)
            _draw_pattern_zone(cv, 17, 73, 111, 80, "diag" if not dark else "hlines", val=fg)
            _draw_exposure_data_bar(cv)
            return cv.to_1bpp()

        if style in ("acros_dark", "acros_flt"):
            cv.fill_rect(0, 13, 128, 84, 1)
            _draw_sprockets_top_bottom(cv, dark_band=True, count=7, band_h=12)
            _draw_pattern_zone(cv, 2, 14, 126, 83, "grain", val=0)
            cv.fill_rect(5, 15, 123, 82, 1)
            cv.rect(5, 15, 123, 82, 0, thick=2)
            cv.fill_rect(7, 17, 121, 30, 0)
            cv.draw_text("B&W FILM", 11, 20, scale=1, val=1)
            cv.draw_text(tag_right, 117 - cv.text_width(tag_right, scale=1), 20, scale=1, val=1)
            sc = 4 if len(big_code) <= 4 else 3
            ty = 33 + (37 - 7 * sc) // 2
            cv.draw_text_centered(big_code, 7, 121, ty, scale=sc, gap=2 if sc == 3 else 3, val=0, bold=True)
            cv.draw_text_centered(sub_title, 9, 119, 71, scale=1, val=0)
            if style == "acros_flt":
                for i in range(3):
                    cv.fill_rect(10 + i * 5, 73, 13 + i * 5, 76, 0)
                    cv.fill_rect(115 - i * 5, 73, 118 - i * 5, 76, 0)
            _draw_exposure_data_bar(cv)
            return cv.to_1bpp()

        if style == "classic_neg":
            _draw_sprockets_top_bottom(cv, dark_band=True, count=7, band_h=12)
            cv.rect(2, 14, 126, 83, 1, thick=2)
            # 左侧经典黑条 400 竖标
            cv.fill_rect(4, 16, 30, 81, 1)
            cv.draw_text("4", 12, 20, scale=2, val=0, bold=True)
            cv.draw_text("0", 12, 41, scale=2, val=0, bold=True)
            cv.draw_text("0", 12, 62, scale=2, val=0, bold=True)
            # 右上斜纹装饰带 + 超大 NC 粗体 + 底部经典黑条
            _draw_pattern_zone(cv, 32, 16, 124, 24, "diag", val=1)
            cv.hline(30, 124, 24, 1)
            cv.draw_text_centered("NC", 32, 124, 29, scale=5, gap=5, val=1, bold=True)
            cv.fill_rect(32, 69, 124, 81, 1)
            cv.draw_text_centered("CLASSIC NEG", 32, 124, 72, scale=1, val=0)
            _draw_exposure_data_bar(cv)
            return cv.to_1bpp()

        if style == "portra_400":
            _draw_sprockets_top_bottom(cv, dark_band=False, count=7, band_h=12)
            cv.rect(2, 14, 126, 83, 1, thick=2)
            # 顶栏黑底 PORTRAIT + 白框 400（保留用户最喜欢的真机实拍风格！）
            cv.fill_rect(4, 16, 124, 30, 1)
            cv.draw_text("PORTRAIT", 10, 20, scale=1, val=0)
            cv.fill_rect(86, 18, 120, 28, 0)
            cv.draw_text_centered("400", 86, 120, 20, scale=1, val=1)
            # 中央点阵底 + 白框大号 P400
            _draw_pattern_zone(cv, 5, 32, 123, 81, "dots", val=1)
            cv.fill_rect(10, 36, 118, 76, 0)
            cv.rect(10, 36, 118, 76, 1, thick=1)
            cv.draw_text_centered("P400", 10, 118, 45, scale=3, gap=3, val=1, bold=True)
            _draw_exposure_data_bar(cv)
            return cv.to_1bpp()

        if style in ("invert_full", "invert_flt"):
            _draw_sprockets_top_bottom(cv, dark_band=True, count=7, band_h=12)
            cv.rect(2, 14, 126, 83, 1, thick=2)
            cv.fill_rect(5, 17, 123, 66, 1)
            sc = 4 if len(big_code) <= 3 else 3
            ty = 18 + (47 - 7 * sc) // 2
            cv.draw_text_centered(big_code, 5, 123, ty, scale=sc, gap=3, val=0, bold=True)
            if style == "invert_flt":
                cv.draw_text_centered(sub_title, 4, 124, 71, scale=1, val=1)
            else:
                cv.draw_text_centered("B&W MONOCHROME", 4, 124, 71, scale=1, val=1)
            _draw_exposure_data_bar(cv)
            return cv.to_1bpp()

        # 其余彩色正片 / 专业负片 / 特色负片（保留专属几何纹理 + 招牌大字）
        dark_band = style in ("bold_bars", "band_split", "step_frame", "ace_prism", "grid_bold")
        _draw_sprockets_top_bottom(cv, dark_band=dark_band, count=7, band_h=12)
        cv.rect(2, 14, 126, 83, 1, thick=2)
        cv.fill_rect(4, 16, 124, 29, 1)
        cv.draw_text(key[:8], 9, 19, scale=1, val=0)
        cv.fill_rect(86, 18, 122, 27, 0)
        cv.draw_text_centered(tag_right, 86, 122, 19, scale=1, val=1)

        tex_map = {
            "stripe_diag": "diag",
            "dots_soft":   "dots",
            "bold_bars":   "bars",
            "vintage_dbl": "checker",
            "grid_fine":   "grid",
            "grid_bold":   "bars",
            "band_split":  "hlines",
            "step_frame":  "checker",
            "ace_prism":   "prism",
            "color_100":   "diag",
        }
        _draw_pattern_zone(cv, 5, 30, 123, 37, tex_map.get(style, "diag"), val=1)
        cv.hline(4, 124, 37, 1)

        if style in ("band_split", "grid_bold"):
            cv.fill_rect(4, 38, 16, 81, 1)
            cv.fill_rect(112, 38, 124, 81, 1)
        elif style == "ace_prism":
            for d in range(8):
                cv.hline(5, 5 + (8 - d), 39 + d, 1)
                cv.hline(123 - (8 - d), 123, 39 + d, 1)
        elif style == "step_frame":
            cv.rect(7, 40, 121, 79, 1, thick=1)
        elif style == "vintage_dbl":
            cv.hline(7, 121, 40, 1, step=2)
            cv.hline(7, 121, 79, 1, step=2)

        if len(big_code) <= 2:
            sc, gap = 5, 6
        elif len(big_code) == 3:
            sc, gap = 4, 4
        elif len(big_code) == 4:
            sc, gap = 3, 4
        else:
            sc, gap = 3, 2
        ty = 39 + (40 - 7 * sc) // 2
        cv.draw_text_centered(
            big_code,
            17 if style in ("band_split", "grid_bold") else 5,
            111 if style in ("band_split", "grid_bold") else 123,
            ty,
            scale=sc,
            gap=gap,
            val=1,
            bold=True,
        )
        _draw_exposure_data_bar(cv)
        return cv.to_1bpp()

    # ---- 原 S2 纯胶卷盒构图（with_exposure_bar=False，保留兼容对比） ----
    if style in ("cinema_perf", "cinema_dark"):
        # ETERNA / EB：电影双侧齿孔宽银幕构图
        dark = style == "cinema_dark"
        _draw_cinema_sprockets_sides(cv, dark_bg=dark)
        fg = 0 if dark else 1
        bg = 1 if dark else 0
        cv.rect(19, 4, 109, 124, fg, thick=2)
        # 顶栏标签
        cv.fill_rect(21, 6, 107, 24, fg)
        cv.draw_text_centered("CINE FILM", 21, 107, 11, scale=1, val=bg)
        # 中央大字
        sc = 4 if len(big_code) <= 3 else 3
        cv.draw_text_centered(big_code, 21, 107, 38, scale=sc, gap=sc, val=fg, bold=True)
        # 分隔装饰条
        _draw_pattern_zone(cv, 22, 76, 106, 86, "diag" if not dark else "hlines", val=fg)
        cv.hline(21, 107, 75, fg)
        cv.hline(21, 107, 87, fg)
        # 底部全名与色带标记
        cv.draw_text_centered(sub_title, 21, 107, 94, scale=1, val=fg)
        cv.fill_rect(25, 107, 103, 120, fg)
        cv.draw_text_centered("35MM  " + tag_right, 25, 103, 110, scale=1, val=bg)
        return cv.to_1bpp()

    if style in ("acros_dark", "acros_flt"):
        # ACROS 系列（S2 重点精雕）：深邃黑底 + 银盐细颗粒 + 高反差白框大字 + 滤镜独立徽章
        cv.fill_rect(0, 0, 128, 128, 1)
        _draw_sprockets_top_bottom(cv, dark_band=True, count=7)
        # 两侧细颗粒银盐纹理区
        _draw_pattern_zone(cv, 4, 19, 124, 109, "grain", val=0)
        # 中心纯黑双白框铭牌
        cv.fill_rect(6, 20, 122, 108, 1)
        cv.rect(6, 20, 122, 108, 0, thick=2)
        # 顶部反色白横条
        cv.fill_rect(8, 22, 120, 38, 0)
        cv.draw_text("B&W FILM", 13, 27, scale=1, val=1)
        cv.draw_text(tag_right, 115 - cv.text_width(tag_right, scale=1), 27, scale=1, val=1)
        # 中央超醒目大字
        sc = 4 if len(big_code) <= 4 else 3
        cv.draw_text_centered(big_code, 8, 120, 47, scale=sc, gap=2 if sc == 3 else 3, val=0, bold=True)
        # 底部信息带 + 滤镜大角标（严格区分 ACROS / A+R / A+Ye / A+G）
        cv.hline(10, 118, 84, 0)
        cv.draw_text_centered(sub_title, 10, 118, 91, scale=1, val=0)
        if style == "acros_flt":
            # 额外反色小圆点阵列标明滤镜版
            for i in range(4):
                cv.fill_rect(12 + i * 6, 101, 16 + i * 6, 105, 0)
                cv.fill_rect(112 - i * 6, 101, 116 - i * 6, 105, 0)
        return cv.to_1bpp()

    if style == "classic_neg":
        # NC 经典负片（S2 重点精雕）：标志性经典斜切粗黑条 + 超大粗体 NC + ISO 400 盒标
        _draw_sprockets_top_bottom(cv, dark_band=True, count=7)
        cv.rect(3, 18, 125, 110, 1, thick=2)
        # 左侧粗黑经典竖色块（仿复古负片暗盒侧标）
        cv.fill_rect(5, 20, 35, 108, 1)
        cv.draw_text("4", 14, 30, scale=2, val=0, bold=True)
        cv.draw_text("0", 14, 52, scale=2, val=0, bold=True)
        cv.draw_text("0", 14, 74, scale=2, val=0, bold=True)
        cv.draw_text("36", 13, 95, scale=1, val=0)
        # 右上斜纹装饰带
        _draw_pattern_zone(cv, 37, 20, 123, 33, "diag", val=1)
        cv.hline(35, 123, 33, 1)
        cv.hline(35, 123, 34, 1)
        # 右中超大 NC 粗体字
        cv.draw_text_centered("NC", 37, 123, 41, scale=5, gap=5, val=1, bold=True)
        # 右下黑色底条
        cv.fill_rect(37, 86, 123, 108, 1)
        cv.draw_text_centered("CLASSIC NEG", 37, 123, 94, scale=1, val=0)
        return cv.to_1bpp()

    if style == "portra_400":
        # P4 PORTRA 400（S2 重点精雕）：经典宽框人像负片盒风格，上黑下白大号 P400 + 细密网格底
        _draw_sprockets_top_bottom(cv, dark_band=False, count=7)
        cv.rect(2, 17, 126, 111, 1, thick=2)
        # 顶部粗黑横幅
        cv.fill_rect(4, 19, 124, 37, 1)
        cv.draw_text("PORTRAIT", 10, 25, scale=1, val=0)
        cv.fill_rect(86, 22, 120, 34, 0)
        cv.draw_text_centered("400", 86, 120, 25, scale=1, val=1)
        # 中央点阵边框 + 超大 P400
        _draw_pattern_zone(cv, 6, 39, 122, 86, "dots", val=1)
        cv.fill_rect(10, 44, 118, 82, 0)
        cv.rect(10, 44, 118, 82, 1, thick=1)
        cv.draw_text_centered("P400", 10, 118, 52, scale=3, gap=3, val=1, bold=True)
        # 底栏经典双细线 + 副标题
        cv.hline(6, 122, 89, 1)
        cv.hline(6, 122, 91, 1)
        cv.draw_text_centered("COLOR NEG 36EX", 6, 122, 97, scale=1, val=1)
        return cv.to_1bpp()

    if style in ("invert_full", "invert_flt"):
        # MONOCHROME 系列：高对比黑框白心 + 反色大黑条（与 ACROS 的全黑银盐风明确区分）
        _draw_sprockets_top_bottom(cv, dark_band=True, count=7)
        cv.rect(3, 18, 125, 110, 1, thick=3)
        cv.fill_rect(6, 21, 122, 74, 1)
        sc = 4 if len(big_code) <= 3 else 3
        cv.draw_text_centered(big_code, 6, 122, 34 if sc == 4 else 38, scale=sc, gap=3, val=0, bold=True)
        cv.draw_text_centered(sub_title, 6, 122, 80, scale=1, val=1)
        cv.hline(10, 118, 91, 1)
        if style == "invert_flt":
            cv.fill_rect(12, 94, 116, 106, 1)
            cv.draw_text_centered("FILTER " + tag_right, 12, 116, 97, scale=1, val=0)
        else:
            cv.draw_text_centered("B&W STANDARD", 12, 116, 97, scale=1, val=1)
        return cv.to_1bpp()

    # ---- 其余彩色正片 / 专业负片 / 特色负片（每种按独立纹理 + 色块结构区分） ----
    dark_band = style in ("bold_bars", "band_split", "step_frame", "ace_prism", "grid_bold")
    _draw_sprockets_top_bottom(cv, dark_band=dark_band, count=7)
    cv.rect(3, 18, 125, 110, 1, thick=2)

    # 顶栏信息带
    cv.fill_rect(5, 20, 123, 35, 1)
    cv.draw_text(key[:8], 10, 24, scale=1, val=0)
    cv.fill_rect(85, 22, 121, 33, 0)
    cv.draw_text_centered(tag_right, 85, 121, 24, scale=1, val=1)

    # 不同胶片专属纹理条（位于 y=36..45）
    tex_map = {
        "stripe_diag": "diag",
        "dots_soft":   "dots",
        "bold_bars":   "bars",
        "vintage_dbl": "checker",
        "grid_fine":   "grid",
        "grid_bold":   "bars",
        "band_split":  "hlines",
        "step_frame":  "checker",
        "ace_prism":   "prism",
        "color_100":   "diag",
    }
    _draw_pattern_zone(cv, 6, 36, 122, 46, tex_map.get(style, "diag"), val=1)
    cv.hline(5, 123, 46, 1)

    # 特色侧边装饰（进一步拉开视觉轮廓）
    if style in ("band_split", "grid_bold"):
        cv.fill_rect(5, 47, 17, 92, 1)
        cv.fill_rect(111, 47, 123, 92, 1)
    elif style == "ace_prism":
        # REALA ACE 专属四角钻石切角（与 ACROS+R 彻底两套视觉语言）
        for d in range(10):
            cv.hline(6, 6 + (10 - d), 48 + d, 1)
            cv.hline(122 - (10 - d), 122, 48 + d, 1)
    elif style == "step_frame":
        cv.rect(8, 49, 120, 89, 1, thick=1)
    elif style == "vintage_dbl":
        cv.hline(8, 120, 50, 1, step=2)
        cv.hline(8, 120, 88, 1, step=2)

    # 中央大号缩写（确保居中清晰可读）
    if len(big_code) <= 2:
        sc, gap = 5, 6
    elif len(big_code) == 3:
        sc, gap = 4, 4
    elif len(big_code) == 4:
        sc, gap = 3, 4
    else:
        sc, gap = 3, 2
    ty = 47 + (44 - 7 * sc) // 2
    cv.draw_text_centered(big_code, 18 if style in ("band_split", "grid_bold") else 6,
                          110 if style in ("band_split", "grid_bold") else 122,
                          ty, scale=sc, gap=gap, val=1, bold=True)

    # 底部副标题条
    cv.hline(5, 123, 92, 1)
    if style in ("bold_bars", "color_100", "ace_prism"):
        cv.fill_rect(5, 93, 123, 108, 1)
        cv.draw_text_centered(sub_title, 5, 123, 97, scale=1, val=0)
    else:
        cv.draw_text_centered(sub_title, 5, 123, 97, scale=1, val=1)
    return cv.to_1bpp()


def import_image_to_1bpp(
    src_path: Path,
    *,
    width: int = 128,
    height: int = 128,
    threshold: int = 128,
    invert: bool = False,
) -> bytes:
    """统一外部素材转换工具：PNG / PBM / 任意 PIL 图像 -> 居中裁剪缩放 -> 1bpp MSB-first 字节流。"""
    from PIL import Image

    img = Image.open(src_path).convert("L")
    sw, sh = img.size
    # 按目标纵横比居中裁剪，避免拉伸变形
    target_ratio = width / height
    cur_ratio = sw / sh
    if cur_ratio > target_ratio:
        new_w = int(round(sh * target_ratio))
        left = (sw - new_w) // 2
        img = img.crop((left, 0, left + new_w, sh))
    elif cur_ratio < target_ratio:
        new_h = int(round(sw / target_ratio))
        top = (sh - new_h) // 2
        img = img.crop((0, top, sw, top + new_h))
    img = img.resize((width, height), Image.Resampling.LANCZOS)
    px = img.load()
    stride = (width + 7) // 8
    out = bytearray(stride * height)
    for y in range(height):
        for x in range(width):
            # 深色像素 (< threshold) 映射为前景墨水 bit=1
            bit = 1 if px[x, y] < threshold else 0
            if invert:
                bit ^= 1
            if bit:
                out[y * stride + (x >> 3)] |= 1 << (7 - (x & 7))
    return bytes(out)


def format_shutter_display(raw: str) -> str:
    """将原厂 0x026A6BE0(2) 快门字符串规范化为数据背显示文本（与 ARM 桩逻辑逐字等价）。"""
    if not raw:
        return "----"
    # 将原厂超长曝光特殊符号 'G' -> "'"，'Z' -> '0'
    cleaned = raw.replace("G", "'").replace("Z", "0")
    # 仅包含数字与小数点（无引号/字母/横杠）代表常规 1/N 秒快门，补 "1/" 前缀
    if all(ch in "0123456789." for ch in cleaned):
        cleaned = "1/" + cleaned
    return cleaned[:8]


def format_aperture_display(raw: str) -> str:
    """将原厂 0x026A6BE0(3) 光圈字符串规范化为带 F 前缀的文本（与 ARM 桩逻辑逐字等价）。"""
    if not raw:
        return "F---"
    return ("F" + raw)[:6]


def format_iso_display(raw: str) -> str:
    """将原厂 0x026A6BE0(4) ISO 字符串规范化为数据背显示文本（与 ARM 桩逻辑逐字等价）。"""
    if not raw:
        return "----"
    return raw[:6]


def format_battery_display(raw: str) -> str:
    """将原厂 0x026A6BE0(33) 电池百分比字符串（如 ' 85%' / '100%'）转为 [电池图标]+'_'+迷你数字+'%'。"""
    s = raw.lstrip(" ")
    if not s:
        return "v_mm%"
    pct = 0
    out_chars: list[str] = []
    for ch in s[:4]:
        if "0" <= ch <= "9":
            pct = pct * 10 + (ord(ch) - ord("0"))
            out_chars.append(chr(ord("a") + (ord(ch) - ord("0"))))
        elif ch == "%":
            out_chars.append("%")
        else:
            break
    if pct <= 10:
        ico = "v"
    elif pct <= 30:
        ico = "w"
    elif pct <= 55:
        ico = "x"
    elif pct <= 80:
        ico = "y"
    else:
        ico = "z"
    return f"{ico}_{''.join(out_chars)}"


def overlay_exposure_on_bitmap(
    bmp: bytes,
    raw_shutter: str,
    raw_aperture: str,
    raw_iso: str,
    raw_battery: str = " 85%",
) -> bytes:
    """按硬件合成器 0x00CE37F8 完全相同的覆盖规则，将实时快门/光圈/ISO/电池电量叠加到 128×128 1bpp 上。"""
    out = bytearray(bmp)

    def blit_str(text: str, box_x: int, box_w: int, y0: int) -> None:
        glyphs = []
        total_w = 0
        for ch in text:
            spec = EXPOSURE_CHAR_MAP.get(ch)
            if spec is None:
                ch = " "
                spec = EXPOSURE_CHAR_MAP[" "]
            _idx, gw, gbytes = spec
            gh = EXPOSURE_CHAR_HEIGHT[ch]
            glyphs.append((gw, gh, gbytes))
            total_w += gw
        cx = box_x + max(0, (box_w - total_w) // 2)
        for gw, gh, gbytes in glyphs:
            stride = (gw + 7) // 8
            for gy in range(gh):
                py = y0 + gy
                if not (0 <= py < 128):
                    continue
                row_off = gy * stride
                for gx in range(gw):
                    px = cx + gx
                    if not (0 <= px < 128):
                        continue
                    bit = (gbytes[row_off + (gx >> 3)] >> (7 - (gx & 7))) & 1
                    idx = py * 16 + (px >> 3)
                    mask = 1 << (7 - (px & 7))
                    if bit:
                        out[idx] |= mask
                    else:
                        out[idx] &= ~mask
            cx += gw

    blit_str(format_shutter_display(raw_shutter), *EXP_BOX_SHUTTER, EXP_TEXT_Y)
    blit_str(format_aperture_display(raw_aperture), *EXP_BOX_APERTURE, EXP_TEXT_Y)
    blit_str(format_iso_display(raw_iso), *EXP_BOX_ISO, EXP_TEXT_Y)
    blit_str(format_battery_display(raw_battery), *BAT_BOX, BAT_TEXT_Y)
    return bytes(out)


def bitmap_1bpp_to_pil(data: bytes, width: int = 128, height: int = 128, *, invert: bool = False) -> Image.Image:
    """将 1bpp MSB-first 字节流渲染为模拟反射式 Memory LCD 观感的 RGB 预览图。"""
    from PIL import Image

    stride = (width + 7) // 8
    fg = (232, 236, 229) if invert else (18, 22, 26)
    bg = (18, 22, 26) if invert else (228, 232, 224)
    img = Image.new("RGB", (width, height), bg)
    px = img.load()
    for y in range(height):
        for x in range(width):
            bit = (data[y * stride + (x >> 3)] >> (7 - (x & 7))) & 1
            if bit:
                px[x, y] = fg
    return img


def export_contact_sheet(
    out_path: Path,
    *,
    film_count: int = 22,
    scale: int = 2,
    invert: bool = False,
) -> dict:
    """导出所选胶片配置的肩屏拼图与 SHA-256 校验清单。"""
    from PIL import Image, ImageDraw

    specs = active_vintage_specs(film_count)
    cols = 6
    rows = (len(specs) + cols - 1) // cols
    tile = 128 * scale
    pad = 14
    hdr = 22
    w = cols * tile + (cols + 1) * pad
    h = rows * (tile + hdr) + (rows + 1) * pad
    sheet = Image.new("RGB", (w, h), (28, 30, 34))
    draw = ImageDraw.Draw(sheet)

    manifest: dict[str, dict] = {}
    for idx, (_slot, mode_id, key, big_code, sub_title, _tag, _style, _in20) in enumerate(specs):
        bmp = render_vintage_film_bitmap(mode_id, film_count=film_count)
        sha = hashlib.sha256(bmp).hexdigest()
        manifest[key] = {
            "mode_id": mode_id,
            "code": big_code,
            "subtitle": sub_title,
            "bytes": len(bmp),
            "sha256": sha,
        }
        r, c = divmod(idx, cols)
        ox = pad + c * (tile + pad)
        oy = pad + r * (tile + hdr + pad)
        draw.text((ox, oy + 4), f"M{mode_id:02d} {key} ({big_code})", fill=(230, 235, 240))
        sub = bitmap_1bpp_to_pil(bmp, 128, 128, invert=invert).resize((tile, tile), Image.NEAREST)
        sheet.paste(sub, (ox, oy + hdr))
        draw.rectangle([ox - 1, oy + hdr - 1, ox + tile, oy + hdr + tile], outline=(95, 105, 115))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_path)
    return manifest


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--sheet", type=Path, help="导出 22 款复古胶卷总览图路径 (PNG)")
    ap.add_argument("--manifest", type=Path, help="导出各款资源 SHA-256 校验 JSON")
    ap.add_argument("--film-count", type=int, choices=VINTAGE_FILM_COUNTS, default=22)
    ap.add_argument("--scale", type=int, default=2)
    ap.add_argument("--invert", action="store_true", help="导出反色（黑底白字）预览")
    ap.add_argument("--import-img", type=Path, help="可选：测试导入单张 PNG/PBM 并转为 128×128 1bpp")
    ap.add_argument("--out-1bpp", type=Path, help="配合 --import-img 输出 1bpp 原始文件")
    args = ap.parse_args()

    if args.import_img:
        raw = import_image_to_1bpp(args.import_img, invert=args.invert)
        if args.out_1bpp:
            args.out_1bpp.write_bytes(raw)
        print(f"Converted {args.import_img} -> {len(raw)} B, SHA-256={hashlib.sha256(raw).hexdigest()}")

    if args.sheet:
        manifest = export_contact_sheet(args.sheet, film_count=args.film_count, scale=args.scale, invert=args.invert)
        if args.manifest:
            args.manifest.parent.mkdir(parents=True, exist_ok=True)
            args.manifest.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"Exported {len(manifest)} vintage labels -> {args.sheet}")


if __name__ == "__main__":
    main()
