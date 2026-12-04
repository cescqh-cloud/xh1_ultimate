# X-H1 Ultimate 22 档 v1.1.2 构建指南

准备 Python 3.10 或更新版本。进入包含 `build_sd.py` 的构建工具目录。

1. 在 FujiMod Recovery 中加载 X-H1 2.15 官方 `FWUP0015.DAT`。把生成的原版 `ffboot.bin` 和 `ffsys.bin` 放到 `stock_sd` 目录。原版 `ffboot.bin` 大小为 51,232,768 字节，SHA-256 为 `fb00fe1ad3b76ed228fe949d2cf4479a9b6307ca7cbfd8829c6179cb28f063c0`。[X-H1 2.15 固件](https://www.fujifilm-x.com/global/support/download/firmware/cameras/x-h1/) · [FujiMod Recovery](https://fujimod.com/recovery/)
2. 把 GFX 50S 4.52 的 `GXUP0001.DAT` 放在 `build_sd.py` 旁。脚本会从这份固件提取 Classic Neg. 曲线和图标模板。[GFX 50S 4.52 固件](https://www.fujifilm-x.com/global/support/download/firmware/cameras/gfx-50s/)
3. 执行下方命令。可以把输入参数换成实际路径，并为 `--out` 指定一个尚未存在的目录。

```sh
python build_sd.py --stock-sd "stock_sd" --gfx-dat "GXUP0001.DAT" --out "sd_build"
```

构建脚本应用 22 档配置、主菜单半档和 30 秒熄屏待机，将两份启动文件与 `SHA256SUMS.txt` 写入 `sd_build`。要修改胶片参数，编辑 `xh1_ultimate_22_experimental.json` 后再次运行构建。

把 `sd_build` 内的 `ffsys.bin` 和 `ffboot.bin` 复制到 FAT32 测试卡根目录。开机组合键、退出 SD 启动和机内半档设置见 [README 使用教程](README.md#从测试卡启动和返回原厂)。
