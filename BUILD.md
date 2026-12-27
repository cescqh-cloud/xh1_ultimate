# X-H1 Ultimate 开发基底构建指南

准备 Python 3.10 或更新版本。进入包含 `build_sd.py` 的构建工具目录。只想修改滤镜颜色，可先看[自定义滤镜教程](docs/CUSTOM_FILTERS.md)。

1. 在 FujiMod Recovery 中加载 X-H1 2.15 官方 `FWUP0015.DAT`。把生成的原版 `ffboot.bin` 和 `ffsys.bin` 放到 `stock_sd` 目录。原版 `ffboot.bin` 大小为 51,232,768 字节，SHA-256 为 `fb00fe1ad3b76ed228fe949d2cf4479a9b6307ca7cbfd8829c6179cb28f063c0`。[X-H1 2.15 固件](https://www.fujifilm-x.com/global/support/download/firmware/cameras/x-h1/) · [FujiMod Recovery](https://fujimod.com/recovery/)
2. 把 GFX 50S 4.52 的 `GXUP0001.DAT` 放在 `build_sd.py` 旁。脚本会从这份固件提取 Classic Neg. 曲线和图标模板。[GFX 50S 4.52 固件](https://www.fujifilm-x.com/global/support/download/firmware/cameras/gfx-50s/)
3. 执行下方命令。可以把输入参数换成实际路径，并为 `--out` 指定一个尚未存在的目录。

## 构建 24 款正式版

`--compact-24` 自动开启影像增强。以下命令生成与 v1.1.6 相同配置的完整包和手柄兼容快启包。原厂输入准备好后，在仓库根目录执行。

以下路径为示例。仿真测试需安装 `unicorn` 并启用断言。

```sh
python build_sd.py --stock-sd stock_sd --gfx-dat GXUP0001.DAT --out sd24 --compact-24 --experimental-classic-lcd --distinct-effect-help
python build_fastboot.py --stock-sd stock_sd --fwup-dat FWUP0015.DAT --target-boot sd24/ffboot.bin --out fast24 --force-boot-source 1
python scripts/verify_lcd_decimal.py sd24/ffboot.bin fast24/ffboot.bin FWUP0015.DAT
python scripts/verify_extra_films.py --out sd24/ffboot.bin --config xh1_ultimate_24.json
python scripts/verify_imaging29.py sd24/ffboot.bin
```

如需逐项对比旧版，在同一份源码上构建两个对照镜像。

```sh
python build_sd.py --stock-sd stock_sd --gfx-dat GXUP0001.DAT --out sd29 --all-films --imaging-test --experimental-classic-lcd --distinct-effect-help
python build_sd.py --stock-sd stock_sd --gfx-dat GXUP0001.DAT --out sd22 --experimental-classic-lcd --distinct-effect-help
python scripts/verify_compact24.py sd24/ffboot.bin sd29/ffboot.bin sd22/ffboot.bin
```


[构建验证和边界](IMAGING_TEST.md) · [校验值](docs/releases/v1.1.6.md)

不带胶片配置开关时默认构建 22 款基础版。保留其余配置用于研究和历史复现。

## 构建理光 27 档

```sh
python build_sd.py --stock-sd "stock_sd" --gfx-dat "GXUP0001.DAT" --out "sd_ricoh" --ricoh --experimental-classic-lcd --distinct-effect-help
```

`--ricoh` 使用 `xh1_ultimate_27_ricoh.json`。理光正片沿用社区版的 EB 模式编号，另外五款各有独立模式。27 档的肩屏使用 `--experimental-classic-lcd`，可在机身「屏幕设置 → 复古胶卷肩屏」中开关。

自定义肩屏时，在 Ultimate Link 的 Display Studio 中选择 **22 档**并导出 `.xh1theme`。给上面的构建命令加上 `--experimental-open-theme --theme-package "我的主题.xh1theme"`，可用 `examples/open_theme/demo.xh1theme` 试构建。主题在构建时写入 SD 镜像。Link 里为 EB 导出的封面会应用到 27 档的 PF，其余五款理光胶片使用内置封面。[Display Studio 导出说明](https://github.com/cescqh-cloud/xh1_ultimate_link/blob/31610010cb02891bdd7c7bfd2df62a010fc5d445/docs/DISPLAY_STUDIO.md)

生成快启版时，使用本机原版 `FWUP0015.DAT` 和刚生成的 `sd_ricoh/ffboot.bin`。

```sh
python build_fastboot.py --stock-sd "stock_sd" --fwup-dat "FWUP0015.DAT" --target-boot "sd_ricoh/ffboot.bin" --out "sd_ricoh_fastboot"
```

把完整或快启输出目录中的两份启动文件一起复制到测试卡根目录。开机组合键和返回原厂的方法见 [SD 卡使用教程](README.md#从测试卡启动和返回原厂)。

## 构建日光实验版

`--natural-color` 读取 `xh1_natural_color_experimental.json`，在随源码提供的理光 27 档配置上追加 HN。默认构建与单独使用 `--ricoh` 都不添加 HN。与 27 档相同，开启开放主题时可导入 Link 的 22 档主题，HN 仍用内置肩屏封面。

```sh
python build_sd.py --stock-sd "stock_sd" --gfx-dat "GXUP0001.DAT" --out "sd_hn" --natural-color --experimental-classic-lcd --distinct-effect-help
python build_fastboot.py --stock-sd "stock_sd" --fwup-dat "FWUP0015.DAT" --target-boot "sd_hn/ffboot.bin" --out "sd_hn_fastboot" --force-boot-source 1
```

第二步启用 VPB-XH1 增能手柄兼容选项。同一快启包用于带手柄和裸机测试。适配移植自 [dengjunhao303-dotcom 的 PR #2](https://github.com/cescqh-cloud/xh1_ultimate/pull/2)，只影响 SD 快启的主核启动路径。2.15 快启加载器要求启动源为 1，因此此处仅接受 1，省略参数会保留原快启行为。完整镜像无需该参数。

安装 Python 的 unicorn 后，可以对上文生成的 27 和 28 档完整镜像运行以下离线检查。脚本使用完整镜像的地址，不能直接把快启文件传给脚本。

```sh
python scripts/verify_awb_focus.py sd_ricoh/ffboot.bin
python scripts/verify_awb_focus.py sd_hn/ffboot.bin
python scripts/verify_extra_films.py --out sd_hn/ffboot.bin --config xh1_natural_color_experimental.json
python scripts/verify_natural_color.py sd_ricoh/ffboot.bin sd_hn/ffboot.bin
python scripts/verify_custom_presets.py sd_hn/ffboot.bin --presets
```

验证手柄兼容时，用同一份完整镜像再生成原快启对照。以下脚本直接检查两份快启文件，并模拟主核和从核的启动判断。

```sh
python build_fastboot.py --stock-sd "stock_sd" --fwup-dat "FWUP0015.DAT" --target-boot "sd_hn/ffboot.bin" --out "sd_hn_control"
python scripts/verify_fastboot_grip.py sd_hn_control/ffboot.bin sd_hn_fastboot/ffboot.bin
```

## 构建 v1.1.8 测试版（五效果 + 洁净室人像美颜 + 统一 15 项画幅）

基于 `v1.1.7` 29 档官方快启底包 `X-H1_2.15_Ultimate_v1.1.7_fastboot.zip`（`ffboot.bin` SHA-256 `36a47388...`）与原厂 `stock_sd/ffboot.bin`，使用 Zig 0.15.2 工具链编译并生成 `216 KiB (0x36000)` 双文件测试包（输出目录必须位于源码树之外）。

```powershell
python build_photo_effects.py `
  --base "X-H1_2.15_Ultimate_v1.1.7_fastboot.zip" `
  --stock-sd "stock_sd" `
  --out "..\out_v118" `
  --v118
```

如需构建 **51 MB（`51,232,768 B`）完整版**（精确剥离 3 条 Stage-B 快启钩子与 272 B 解压器，保留 FujiMod 原厂引导与 `0x34000..0x36000` 五效果+美颜内核），追加 `--full-sd`：

```powershell
python build_photo_effects.py `
  --base "X-H1_2.15_Ultimate_v1.1.7_fastboot.zip" `
  --stock-sd "stock_sd" `
  --out "..\out_v118_full" `
  --v118 --full-sd
```

运行全链 9 项离线 ARM / Unicorn 验收（含脏 RAM 回放、菜单冲突审计、全 9 项效果/F-Log/美颜双向切换、15 项画幅矩阵、OSD 遮幅、4:3 / 65:24 渲染联动、人像美颜边缘保持/背景无损及完整版零快启钩子校验）：

```powershell
$env:XH1_BASE = "X-H1_2.15_Ultimate_v1.1.7_fastboot.zip"
$env:XH1_FAST = "..\out_v118\ffboot.bin"
$env:XH1_FULL = "..\out_v118_full\ffboot.bin"
python -B -X utf8 -m unittest -v scripts.verify_v118
```

详见 [v1.1.8-beta 发布说明](docs/releases/v1.1.8.md)。

[日光实验版范围、对照测试与回退方法](docs/research/hn-daylight-test.md)

## v1.1.4 历史构建记录

v1.1.4 固件包同时启用照片肩屏标识与逐档帮助。`--experimental-top-lcd-film`、`--distinct-effect-help` 均默认关闭；省略两个开关生成原 v1.1.3 对照，单独保留其中一个则只测试对应功能。肩屏仅覆盖 P/S/A/M，原厂副显示屏设置中需选择胶片模拟图标项。[定位、资源和验证](docs/research/top-lcd-film/README.md)

把 `sd_build` 内的 `ffsys.bin` 和 `ffboot.bin` 复制到 FAT32 测试卡根目录。开机组合键、退出 SD 启动和机内半档设置见 [README 使用教程](README.md#从测试卡启动和返回原厂)。

七组配方需在机身「图像质量设置 → 编辑/保存自定义设置 → 选择对应 C 组 → 重设所有」分别载入。之后可修改保存；正常开机不会强制覆盖。WB R/B 微调沿用机身共享设置。

所有以下 `ffboot.bin` 均为 51,232,768 字节：

| 构建 | SHA-256 |
| --- | --- |
| v1.1.4 组合（两个开关） | `4ed7b38d49285f6424c006b2be9dd48345116be062d26e906aa12d8814c1e1e9` |
| 仅肩屏 | `8ed54c3e9dba4587ffa6f4cf7076afd60acfd66424f5fff4044f191af6dd8535` |
| 仅逐档帮助 | `e681aae40b4c449888ae6e60d4a22ff1a5800b173e566fac592cc8e611d35e51` |
| 两个新开关关闭（v1.1.3 对照） | `0fe72c56d9ea8408ac8fe6d16a29ea395668a81eb697d551c96c8c3ec726a584` |

`ffsys.bin` 沿用原件，2,048 字节，SHA-256 `d9fc088f618e529dc8a69417762a9a35b6df3f3d844ef26e3ee01a10287eb693`。

历史离线回归和受控 AA 检查命令见[旧版验收文档](https://github.com/cescqh-cloud/xh1_ultimate/blob/2580c8fd240ef03c85cb735d6cb7c61d325de004/README.md#运行离线验收)，本版结果及图片见 [v1.1.4 研究](docs/research/v1.1.4/README.md)。**离线通过，真机待测。** WA/AA 成像旁路、当前效果值的重启恢复和 X-H1 启动提速未由本版修复。

