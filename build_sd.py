"""从本地原厂固件构建 X-H1 2.15 Ultimate SD 镜像。"""

import argparse
import hashlib
import shutil
import tempfile
from pathlib import Path

import patch_xh1_quick_movie as quick_movie
from patch_xh1_ultimate import patch_ffboot_ultimate


def main() -> None:
    root = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stock-sd", type=Path, required=True, help="含原版 ffboot.bin 和 ffsys.bin 的目录")
    parser.add_argument("--gfx-dat", type=Path, required=True, help="GFX 50S 4.52 的 GXUP0001.DAT")
    parser.add_argument("--out", type=Path, help="输出到新目录")
    parser.add_argument("--ricoh", action="store_true", help="构建含理光胶片的 27 档配置（默认使用原 22 档）")
    parser.add_argument("--natural-color", action="store_true", help="在理光 27 档上追加日光实验胶片 HN，保留 RA")
    parser.add_argument("--compact-24", action="store_true", help="24 款，理光只保留黑白，含半按白平衡增强与胶卷图标")
    parser.add_argument("--all-films", action="store_true", help="构建 29 款，保留 EB 及独立的理光正片 PF、HN")
    parser.add_argument("--imaging-test", action="store_true", help="29 款理光黑白及半按白平衡实验")
    parser.add_argument("--experimental-top-lcd-film", action="store_true",
                        help="构建独立的照片肩屏胶片标识实验包（默认关闭）")
    parser.add_argument("--experimental-classic-lcd", action="store_true",
                        help="构建复古胶卷肩屏实验包（默认关闭，含实时光圈/快门/ISO 与屏幕设置原生开关）")
    parser.add_argument("--classic-lcd-mode", choices=("vintage", "vintage-always", "diag"), default="vintage",
                        help="复古肩屏模式：vintage（默认，在「屏幕设置 -> 复古胶卷肩屏」独立开关）/ vintage-always / diag（S1诊断）")
    parser.add_argument("--experimental-open-theme", action="store_true",
                        help="构建时导入开放主题资源（默认关闭，需与 --experimental-classic-lcd 同用）")
    parser.add_argument("--theme-package", type=Path, help="供 --experimental-open-theme 使用的 .xh1theme 包路径")
    parser.add_argument("--distinct-effect-help", action="store_true", help="修正效果菜单三档重复帮助")
    parser.add_argument("--tone-main-menu-only", action="store_true",
                        help="仅在主菜单与 C1–C7 启用半档高光/阴影，Q 菜单保留原厂整数档（默认关闭，即全菜单含 Q 菜单同步启用 0.5 档）")
    parser.add_argument("--experimental-xpan", action="store_true",
                        help="构建 XPan 65:24 宽画幅实验包（屏幕设置 3 档开关：关 / 仅遮幅 / 65:24直出，默认关闭）")
    parser.add_argument("--experimental-af-boost", action="store_true",
                        help="构建 AF 增能提速实验包（电源管理 3 档开关：关 / 全时BOOST / 极速AF+100fps，默认关闭）")
    parser.add_argument("--ael-wlan", action="store_true",
                        help="将实体 AE-L 键改为拍摄/回放一键无确认开启无线通信快捷键（默认关闭）")
    parser.add_argument("--quick-movie", action="store_true",
                        help="实验性静态档组合快捷键一键录像（默认关闭；按住机顶副 LCD 背光键 + AE-L）")
    parser.add_argument("--quick-movie-mod", choices=tuple(quick_movie.MOD_KEY_PRESETS),
                        default=quick_movie.DEFAULT_MOD_KEY,
                        help="配合 --quick-movie 使用的修饰键：top-lcd（默认）/ cmd1-push / cmd2-push")
    args = parser.parse_args()
    if args.compact_24:
        if args.all_films or args.ricoh or args.natural_color:
            parser.error("--compact-24 不能与其他胶片配置混用")
        args.imaging_test = True
    if args.all_films and (args.ricoh or args.natural_color):
        parser.error("--all-films 已包含理光和 HN，请勿与旧版档位同时指定")
    if args.imaging_test and not (args.all_films or args.compact_24):
        parser.error("--imaging-test 需搭配 --all-films")
    tone_main_menu_only = args.tone_main_menu_only

    stock_boot = args.stock_sd.resolve() / "ffboot.bin"
    stock_sys = args.stock_sd.resolve() / "ffsys.bin"
    gfx = args.gfx_dat.resolve()
    for source in (stock_boot, stock_sys, gfx):
        if not source.is_file():
            parser.error(f"缺少输入文件 {source}")

    default_out = "sd_build"
    if args.experimental_classic_lcd:
        default_out = f"sd_classic_lcd_{args.classic_lcd_mode}_experimental"
    elif args.experimental_top_lcd_film:
        default_out = "sd_top_lcd_film_experimental"
    if args.experimental_open_theme:
        default_out += "_open_theme"
    if args.experimental_xpan:
        default_out += "_xpan"
    if args.experimental_af_boost:
        default_out += "_af_boost"
    if args.distinct_effect_help:
        default_out = "sd_top_lcd_film_effect_help_experimental" if args.experimental_top_lcd_film else "sd_effect_help_test"
    if args.compact_24:
        default_out += "_24"
        config = root / "xh1_ultimate_24.json"
    elif args.all_films:
        default_out += "_29"
        config = root / "xh1_ultimate_29.json"
    elif args.natural_color:
        default_out += "_ricoh_hn"
        config = root / "xh1_natural_color_experimental.json"
    else:
        if args.ricoh:
            default_out += "_ricoh"
        config = root / ("xh1_ultimate_27_ricoh.json" if args.ricoh else "xh1_ultimate_22_experimental.json")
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
            config_override=config,
            standby_seconds=30,
            tone_main_menu_only=tone_main_menu_only,
            experimental_top_lcd_film=args.experimental_top_lcd_film,
            distinct_effect_help=args.distinct_effect_help,
            experimental_classic_lcd=args.experimental_classic_lcd,
            classic_lcd_mode=args.classic_lcd_mode,
            experimental_open_theme=args.experimental_open_theme,
            theme_package=args.theme_package,
            imaging_test=args.imaging_test,
            experimental_xpan=args.experimental_xpan,
            experimental_af_boost=args.experimental_af_boost,
            ael_wlan_shortcut=args.ael_wlan,
            quick_movie_shortcut=args.quick_movie,
            quick_movie_mod_key=args.quick_movie_mod,
        )
        shutil.copyfile(stock_sys, staging / "ffsys.bin")
        sys_digest = hashlib.sha256((staging / "ffsys.bin").read_bytes()).hexdigest()
        (staging / "SHA256SUMS.txt").write_text(
            f"{result['output_sha256']}  ffboot.bin\n{sys_digest}  ffsys.bin\n",
            encoding="ascii",
        )
        staging.rename(output)
    tone_scope = "主菜单半档" if tone_main_menu_only else "全菜单（含 Q 菜单）0.5 档"
    film_count = 20 + len(result["experimental_films"])
    print(f"{film_count} 款胶片、{tone_scope}及 30 秒熄屏待机已构建到 {output}")
    if args.experimental_top_lcd_film:
        print("肩屏胶片标识实验包：离线构建，真机待测。")
    if args.experimental_classic_lcd:
        if args.classic_lcd_mode == "diag":
            print("复古肩屏 S1 大尺寸诊断包：NC=32×26 / EB=64×64 / NN=96×96 / RA=128×128，其余胶片保持原厂肩屏。")
        elif args.classic_lcd_mode == "vintage":
            print(f"复古胶卷肩屏 S3 包（全 {film_count} 款 128×128 + 实时快门/光圈/ISO）：可在「屏幕设置 → 复古胶卷肩屏」随时开关，关闭即切回原厂专业肩屏。")
        else:
            print(f"复古胶卷肩屏 S3 包（全 {film_count} 款 128×128 + 实时快门/光圈/ISO，静态拍照 P/S/A/M 始终显示）。")
    if args.experimental_open_theme:
        print(f"开放主题实验包：已嵌入 {args.theme_package}，离线构建，真机待测。")
    if args.distinct_effect_help:
        print("效果菜单使用强 / 弱 / 关独立说明。")
    if args.experimental_xpan:
        print("XPan 65:24 宽画幅已注入（设置 → 屏幕设置 → 65:24 宽幅 (XPan)：关 / 仅遮幅 / 65:24直出），离线仿真通过，真机待测。")
    if args.experimental_af_boost:
        print("AF 增能提速已注入（设置 → 电源管理 → AF 增能提速：关 / 开(全时BOOST)），离线仿真通过，真机待测。")
    if args.ael_wlan:
        print("已启用实体 AE-L 一键无确认开启无线通信快捷键（拍摄实时取景 + 回放看图，真机待测）。")
    if args.quick_movie:
        print(
            f"已启用静态拍照组合快捷键一键录像（修饰键={args.quick_movie_mod} "
            f"[{quick_movie.resolve_mod_key(args.quick_movie_mod):#06x}] + AE-L，离线验证版，真机待测）。"
        )


if __name__ == "__main__":
    main()
