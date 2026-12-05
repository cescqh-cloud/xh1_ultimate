# X-H1 Ultimate 22 档 v1.1.3 测试版构建指南

准备 Python 3.10 或更新版本。进入包含 `build_sd.py` 的构建工具目录。

1. 在 FujiMod Recovery 中加载 X-H1 2.15 官方 `FWUP0015.DAT`。把生成的原版 `ffboot.bin` 和 `ffsys.bin` 放到 `stock_sd` 目录。原版 `ffboot.bin` 大小为 51,232,768 字节，SHA-256 为 `fb00fe1ad3b76ed228fe949d2cf4479a9b6307ca7cbfd8829c6179cb28f063c0`。[X-H1 2.15 固件](https://www.fujifilm-x.com/global/support/download/firmware/cameras/x-h1/) · [FujiMod Recovery](https://fujimod.com/recovery/)
2. 把 GFX 50S 4.52 的 `GXUP0001.DAT` 放在 `build_sd.py` 旁。脚本会从这份固件提取 Classic Neg. 曲线和图标模板。[GFX 50S 4.52 固件](https://www.fujifilm-x.com/global/support/download/firmware/cameras/gfx-50s/)
3. 执行下方命令。可以把输入参数换成实际路径，并为 `--out` 指定一个尚未存在的目录。

```sh
python build_sd.py --stock-sd "stock_sd" --gfx-dat "GXUP0001.DAT" --out "sd_build"
```

构建脚本应用 22 档配置、主菜单半档、30 秒熄屏待机和七组 C1–C7 默认配方，将两份启动文件与 `SHA256SUMS.txt` 写入 `sd_build`。要修改胶片参数或七组配方，编辑 `xh1_ultimate_22_experimental.json` 后再次运行构建；`patch_xh1_presets.py` 应与主脚本放在同一目录。

把 `sd_build` 内的 `ffsys.bin` 和 `ffboot.bin` 复制到 FAT32 测试卡根目录。开机组合键、退出 SD 启动和机内半档设置见 [README 使用教程](README.md#从测试卡启动和返回原厂)。

七组配方需在机身「图像质量设置 → 编辑/保存自定义设置 → 选择对应 C 组 → 重设所有」分别载入。之后可修改保存；正常开机不会强制覆盖。WB R/B 微调沿用机身共享设置。

发布配置的 `ffboot.bin` 大小为 51,232,768 字节，SHA-256 为 `0fe72c56d9ea8408ac8fe6d16a29ea395668a81eb697d551c96c8c3ec726a584`；`ffsys.bin` 为 2,048 字节，SHA-256 为 `d9fc088f618e529dc8a69417762a9a35b6df3f3d844ef26e3ee01a10287eb693`。

离线回归和受控 AA 检查命令见 [README](README.md#运行离线验收)，方法及证据范围见 [v1.1.3 研究](docs/research/v1.1.3/README.md)。发布版尚待真机冷启动、LCD/EVF 熄屏唤醒及实际闪存保存复测。
