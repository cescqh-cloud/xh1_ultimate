# -*- coding: utf-8 -*-
"""正片基座：用 positive JSON 构建正片 full -> 打包 LZ77 fastboot（内置回环仿真断言）。"""
import hashlib, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC = HERE / "src"
sys.path.insert(0, str(SRC))

ROOT = HERE.parent
PROJ = HERE.parent.parent.parent
STOCK = ROOT / "stock_sd"
FWUP = PROJ / "FWUP0015.DAT"
GFX = PROJ / "GXUP0001.DAT"
POS_JSON = SRC / "xh1_ultimate_22_experimental_positive.json"

import patch_xh1_ultimate as ult
import build_fastboot as fb

work = HERE / "positive"
work.mkdir(parents=True, exist_ok=True)
full = work / "ffboot_full.bin"

res = ult.patch_ffboot_ultimate(
    STOCK / "ffboot.bin", GFX, full,
    use_chinese=True, config_override=POS_JSON, standby_seconds=30,
    tone_main_menu_only=False,
    experimental_top_lcd_film=False,
    distinct_effect_help=True,
)
full_sha = hashlib.sha256(full.read_bytes()).hexdigest()
print(f"正片 full SHA {full_sha}  size={full.stat().st_size}")

out = work / "fb"
info = fb.build_fastboot_package(STOCK, FWUP, full, out, use_lz=True)
print(f"正片 mini SHA {info['boot_sha256']}  mode={info['mode']} size={info['mini_size']}")
print(f"ffsys SHA {info['sys_sha256']}")
print("OUT:", out)
