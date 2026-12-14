# Fujifilm X-H1 Ultimate

给富士 X-H1 增加胶片模拟、半档高光／阴影和复古胶卷肩屏。基于原厂 **X-H1 2.15**，从 **SD 卡启动**，不刷机身固件。

[下载正式版](https://github.com/cescqh-cloud/xh1_ultimate/releases/latest) · [自定义滤镜教程](docs/CUSTOM_FILTERS.md) · [源码构建](BUILD.md) · [更新日志](CHANGELOG.md)

> [!IMPORTANT]
> 非官方社区项目，仅供学习。先备份照片和相机设置，使用独立测试卡。**不要把项目文件拿去做机身固件升级。** 即使不刷机，仍可能启动失败或发生数据丢失。

## 能做什么

- **24 款胶片模拟**：16 款原厂模式，加上 Classic Neg.、ETERNA Bleach Bypass、Nostalgic Neg.、REALA ACE、FORTE CHROME、PORTRA 400、RICOH B&W 和 HASSELBLAD。新增模式用于照片取景、JPEG 直出和机内 RAW 转换；第三方风格是近似，不等于原机色彩。
- **机内调色**：高光／阴影可调半档，支持色彩效果、彩色铬蓝、白色优先／氛围优先自动白平衡，以及 C1–C7 配方。
- **拍摄体验**：可开关复古胶卷肩屏，显示胶片标识和曝光参数；支持 30 秒熄屏、半按唤醒。

![复古肩屏离线预览，非真机照片](docs/research/v1.1.6/classic-lcd-24.png)

## 从测试卡启动和返回原厂

1. 确认机身为 **X-H1 原厂 2.15**。[正式版 Assets](https://github.com/cescqh-cloud/xh1_ultimate/releases/latest) 首选文件名以 `_fastboot.zip` 结尾的包。快启不适配再试同一正式版的 `_full.zip`。GitHub 自动生成的 `Source code` 不是开机包。
2. 备份照片、配方和原来的启动文件。把**同一个包**里的 `ffboot.bin` 和 `ffsys.bin` 放进独立 **FAT32、MBR** 测试卡的根目录；可用包内 `SHA256SUMS.txt` 核对。不要混用两个包的文件。
3. 关机并拔掉 USB，插入测试卡。**向内按住后指令拨盘，同时按住机顶副 LCD 背光键，再将电源拨到 ON。** 进入「图像质量设置 → 胶片模拟」确认能看到 Classic Neg. 等新增选项。
4. 返回原厂前，把当前胶片、胶片包围和 C1–C7 中用到的扩展胶片换回原厂选项（如 PROVIA），白平衡切回 AUTO。等写卡结束后关机、取出测试卡，再正常开机。若需回到旧 SD 构建，关机后换回备份的同一组启动文件。

从旧的 27／29 档等扩展构建切到正式 24 档时，先处理旧槽位和配方，详见[切换说明](COMPACT24.md#切换和回退)。

## 自定义滤镜

- **想调一套自己的直出配方？** 直接在机内改胶片模拟、白平衡和色调，再存进 C1–C7，不用电脑。
- **想改某个滤镜本身的颜色？** 在电脑上改该滤镜的色彩矩阵或 RGB 曲线，再构建自己的 SD 启动包。教程用现有 NC 槽位示范，不增加菜单档位。

[从这里开始：自定义滤镜教程](docs/CUSTOM_FILTERS.md)

## 其他文档

| 想找什么 | 去哪里 |
| --- | --- |
| 历史改动和旧包 | [更新日志](CHANGELOG.md) · [全部发布](https://github.com/cescqh-cloud/xh1_ultimate/releases) |
| 构建参数、实验配置及离线验证 | [构建指南](BUILD.md) · [影像验证](IMAGING_TEST.md) |
| 自定义肩屏封面 | [开放主题说明](docs/research/top-lcd-classic/OPEN_THEME_FORMAT.md)；需要实验构建，正式下载包不含此功能 |
| 逆向笔记、兼容限制及旧首页资料 | [开发记录](JOURNEY.md) · [扩容研究](docs/research/film-expansion-limits.md) · [旧首页存档](https://github.com/cescqh-cloud/xh1_ultimate/blob/2580c8fd240ef03c85cb735d6cb7c61d325de004/README.md) |

## 致谢

- **[Yiliiiiiiii/fujifilm-xt3-r6-firmware](https://github.com/Yiliiiiiiii/fujifilm-xt3-r6-firmware)**：半档色调、色彩效果与双优先白平衡的实现参考。
- **[justjake/fujimod](https://github.com/justjake/fujimod)** & **[FujiMod Recovery](https://fujimod.com/recovery/)**：SD 启动方案与工具链。
- **[johnborillo/xt3-cfw](https://github.com/johnborillo/xt3-cfw)** & **[0x5ea000000/xt3-cfw](https://github.com/0x5ea000000/xt3-cfw)**：富士自定义固件与胶片模拟研究。
- **[tiredboffin/fffw](https://github.com/tiredboffin/fffw)**：富士 DAT 解包与格式研究。
- 富士官方固件：X-H1 2.15 和 GFX 50S 4.52。
