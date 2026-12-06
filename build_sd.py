"""从本地原厂固件构建 X-H1 2.15 Ultimate 22 胶片 SD 镜像。"""

import argparse
import hashlib
import shutil
import tempfile
from pathlib import Path

from patch_xh1_ultimate import patch_ffboot_ultimate


def main() -> None:
    root = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stock-sd", type=Path, required=True, help="含原版 ffboot.bin 和 ffsys.bin 的目录")
    parser.add_argument("--gfx-dat", type=Path, required=True, help="GFX 50S 4.52 的 GXUP0001.DAT")
    parser.add_argument("--out", type=Path, help="输出到新目录")
    parser.add_argument("--experimental-top-lcd-film", action="store_true",
                        help="构建独立的照片肩屏胶片标识实验包（默认关闭）")
    parser.add_argument("--distinct-effect-help", action="store_true", help="修正效果菜单三档重复帮助")
    parser.add_argument("--tone-main-menu-only", action="store_true",
                        help="（默认已启用）仅在主菜单与 C1–C7 启用半档高光/阴影，Q 菜单保留原厂整数档")
    parser.add_argument("--experimental-q-tone", action="store_true",
                        help="实验开关：同步在 Q 菜单启用 0.5 档（注意：当前在真机上会导致开机黑屏，仅用于研究排查）")
    args = parser.parse_args()
    tone_main_menu_only = not args.experimental_q_tone

    stock_boot = args.stock_sd.resolve() / "ffboot.bin"
    stock_sys = args.stock_sd.resolve() / "ffsys.bin"
    gfx = args.gfx_dat.resolve()
    for source in (stock_boot, stock_sys, gfx):
        if not source.is_file():
            parser.error(f"缺少输入文件 {source}")

    default_out = "sd_build"
    if args.experimental_top_lcd_film:
        default_out = "sd_top_lcd_film_experimental"
    if args.distinct_effect_help:
        default_out = "sd_top_lcd_film_effect_help_experimental" if args.experimental_top_lcd_film else "sd_effect_help_test"
    output = (args.out or Path(default_out)).resolve()
    if output.exists():
        parser.error(f"输出目录已存在，请指定新目录 {output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="xh1-sd-", dir=output.parent) as folder:
        staging = Path(folder) / "build"
        result = patch_ffboot_ultimate(
            stock_boot,
            gfx,
            staging / "ffboot.bin",
            config_override=root / "xh1_ultimate_22_experimental.json",
            standby_seconds=30,
            tone_main_menu_only=tone_main_menu_only,
            experimental_top_lcd_film=args.experimental_top_lcd_film,
            distinct_effect_help=args.distinct_effect_help,
        )
        shutil.copyfile(stock_sys, staging / "ffsys.bin")
        sys_digest = hashlib.sha256((staging / "ffsys.bin").read_bytes()).hexdigest()
        (staging / "SHA256SUMS.txt").write_text(
            f"{result['output_sha256']}  ffboot.bin\n{sys_digest}  ffsys.bin\n",
            encoding="ascii",
        )
        staging.rename(output)
    tone_scope = "主菜单半档" if tone_main_menu_only else "全菜单（含 Q 菜单）0.5 档"
    print(f"22 款胶片、{tone_scope}及 30 秒熄屏待机已构建到 {output}")
    if args.experimental_top_lcd_film:
        print("肩屏胶片标识实验包：离线构建，真机待测。")
    if args.distinct_effect_help:
        print("效果菜单使用强 / 弱 / 关独立说明。")


if __name__ == "__main__":
    main()
