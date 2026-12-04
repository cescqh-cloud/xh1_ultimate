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
    parser.add_argument("--out", type=Path, default=Path("sd_build"), help="输出到新目录")
    args = parser.parse_args()

    stock_boot = args.stock_sd.resolve() / "ffboot.bin"
    stock_sys = args.stock_sd.resolve() / "ffsys.bin"
    gfx = args.gfx_dat.resolve()
    for source in (stock_boot, stock_sys, gfx):
        if not source.is_file():
            parser.error(f"缺少输入文件 {source}")

    output = args.out.resolve()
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
            tone_main_menu_only=True,
        )
        shutil.copyfile(stock_sys, staging / "ffsys.bin")
        sys_digest = hashlib.sha256((staging / "ffsys.bin").read_bytes()).hexdigest()
        (staging / "SHA256SUMS.txt").write_text(
            f"{result['output_sha256']}  ffboot.bin\n{sys_digest}  ffsys.bin\n",
            encoding="ascii",
        )
        staging.rename(output)
    print(f"22 款胶片、主菜单半档及 30 秒熄屏待机已构建到 {output}")


if __name__ == "__main__":
    main()
