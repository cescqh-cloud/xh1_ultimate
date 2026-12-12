# X-H1 Ultimate · v1.1.6 正式版使用说明

- **AA / WA 白平衡修复**　氛围优先 AA 保留暖光，白色优先 WA 减弱暖光。修复静态成像补偿未生效、取景与成片计算不一致的问题。普通 P/S/A/M 下有有效记录时，半按和全按期间保持附加补偿强度，松开恢复更新。原厂 AUTO 仍可重新测量。
- **哈苏自然色研究**　菜单中选择 HASSELBLAD，图标为翼形 H，肩屏显示 HN。采用第三方日光 SDR 模型的受限拟合，保留富士传感器标定。饱和蓝和橙红仍有偏差，未经哈苏官方认证。
- **理光黑白**　理光只保留 RICOH B&W，原厂黑白和 ACROS 仍在。色彩效果只调明暗，彩色铬蓝不再使其偏色。EB 与理光黑白各有独立位置。
- **样片调色**　依据同场景狗狗样片，小幅提亮理光黑白与 EB 暗部，保留黑点、中高光和原有通道差。HN 沿用原日光拟合。新曲线仍待同场景实拍复核。
- **菜单与肩屏**　扩展图标改用胶卷轮廓与镂空字形，针对实心方块问题调整填充方式。可在「设置 → 屏幕设置 → 复古胶卷肩屏」开关 24 款封面，实时显示快门、光圈和 ISO。快启完整写入曝光字模，处理小数点显示成竖块的问题。
- **拍摄操作**　继续支持 Q 菜单和 C1–C7 高光、阴影半档，普通拍照 30 秒熄屏、半按唤醒，以及[增能手柄快启适配](https://github.com/cescqh-cloud/xh1_ultimate/pull/2)。本版不含追焦实验或开放主题。

**升级前**　从旧扩展版升级时，先备份配方，把当前设置、C1–C7 和包围中用到的 PF、NF、RV、RT、RS 改成原厂胶片。旧 PF 可能读作 EB。关机后替换同一包中的两份启动文件。已有 24 款配置的用户可沿用 BW 和 HN 编号。

**启动和回退**　备份照片和旧文件。将同包的 `ffsys.bin` 与 `ffboot.bin` 放在 FAT32、MBR 测试卡根目录。断开 USB，向内按住后指令拨盘和机顶副 LCD 背光键，再拨至 ON。不要进入机身升级菜单。回退前恢复原厂胶片和 AUTO 白平衡，写卡结束后关机取卡，正常开机。

本版完成了离线验证。真机仍需复测半按、肩屏小数点、图标、手柄和新曲线。第三方 SD 启动存在死机或数据丢失风险，请使用独立卡。

## 切换和回退

1. 在旧版中先把当前设置、C1–C7 和胶片包围中的 PF、NF、RV、RT、RS 改成原厂胶片，例如 PROVIA。拍下配方并备份照片和原来的两个启动文件。旧值在转换表测试中回到 UI 0，但不会自动替你改写已保存的配方。BW 和 HN 的外部编号不变。
2. 先试解压快启包。将同包的 ffboot.bin 和 ffsys.bin 复制到独立 FAT32、MBR 测试卡根目录。完整包用来对照启动问题，只选其中一包。无需 DAT 或机身升级菜单。
3. 关机并拔掉 USB，插卡。向内按住后指令拨盘，同时按住机顶副 LCD 背光键，再拨至 ON。优先检查胶片模拟列表中的 CC → NC → NN → RA，来回滚动比较选中、未选中状态。再检查取景、Q 菜单和肩屏，特别是 EB → BW → HN。测试黑白时可对着红蓝物体，把色彩效果和彩色铬蓝调到强。测试白平衡时在固定光源下比较 AUTO、WA、AA 半按和松手的颜色。
4. 返回原厂前，当前胶片、包围和配方先改回原厂选项，白平衡改为 AUTO。写卡完成后正常关机，取卡常规启动。要恢复旧版本，关机后换回备份的两个启动文件。

## 从源码构建

按 BUILD.md 的开头准备原厂输入。24 款专用参数为 `--compact-24`，自动开启影像增强。以下路径为示例，输出目录须尚未存在。使用 Python 3.10 或更新版本，仿真测试需安装 unicorn 并启用断言。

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
