# X-H1 Ultimate 22 档 v1.1.1 构建指南

准备 Python 3.10 或更新版本，以及以下原厂输入。

- 使用 FujiMod Recovery 和 Fujifilm X-H1 2.15 固件生成原版 `ffboot.bin`、`ffsys.bin`，放在同一个目录。本版待机补丁使用的原版 `ffboot.bin` 的 SHA-256 为 `fb00fe1ad3b76ed228fe949d2cf4479a9b6307ca7cbfd8829c6179cb28f063c0`。[X-H1 2.15 固件](https://www.fujifilm-x.com/global/support/download/firmware/cameras/x-h1/) · [FujiMod Recovery](https://fujimod.com/recovery/)
- 下载 GFX 50S 4.52 固件 `GXUP0001.DAT`，供构建程序提取色彩资源。[GFX 50S 固件](https://www.fujifilm-x.com/global/support/download/firmware/cameras/gfx-50s/)

在解压后的目录执行以下命令，把两个输入路径换成实际路径。

```sh
python build_sd.py --stock-sd "path/to/original-sd-folder" --gfx-dat "path/to/GXUP0001.DAT" --out "sd_build"
```

相机关机后，将 `sd_build` 中的 `ffsys.bin` 和 `ffboot.bin` 放到测试 SD 卡根目录，按 FujiMod Recovery 提示从 SD 启动。构建目录中的 `SHA256SUMS.txt` 可用于核对这两个文件。

在拍照模式按 **MENU/OK → 图像质量设置 → 高光色调或阴影色调** 使用半档，也可在「编辑/保存自定义设置」中保存到 C1–C7。若项目变灰，将「D范围优先级」设为「关」。打开 Q 时，已选半档用相邻整数图标显示，取景和照片仍使用实际半档。用 Q 拨轮改档会选中整数档。[X-H1 图像质量设置](https://fujifilm-dsc.com/zhs/manual/x-h1/menu_shooting/image_quality_setting/index.html)

要使用 30 秒熄屏待机，可将「电源管理 → 自动关机」设为「关」。相机在普通照片模式中闲置后熄屏，半按快门唤醒取景。半档曲线、Q 拨轮、C1–C7 和待机调度通过离线 ARM 验证，实际卡死情况与熄屏唤醒仍待真机确认。[X-H1 电源管理](https://fujifilm-dsc.com/en/manual/x-h1/menu_setup/power_management/index.html)
