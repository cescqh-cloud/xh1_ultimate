# Fujifilm X-H1 Ultimate

给富士 X-H1 增加 29 款胶片模拟、半档高光／阴影、机内 `F-Log2 / ARRI LogC3` 曲线、`0x903E` V2 无线热更新、XPan `65:24` 免切直出和复古胶卷肩屏。基于原厂 **X-H1 2.15**，从 **SD 卡启动**，不刷机身固件。

[下载 v1.1.7 正式版](https://github.com/cescqh-cloud/xh1_ultimate/releases/tag/v1.1.7) · [发布说明](docs/releases/v1.1.7.md) · [自定义滤镜教程](docs/CUSTOM_FILTERS.md) · [源码构建](BUILD.md) · [更新日志](CHANGELOG.md)

> [!IMPORTANT]
> 非官方社区项目，仅供学习。先备份照片和相机设置，使用独立测试卡。**不要把项目文件拿去做机身固件升级。** 即使不刷机，仍可能启动失败或发生数据丢失。

## 当前正式版：v1.1.7（2026-12-23）

- **29 款胶片模拟 + 完整原生图标**：16 款原厂模式 + 13 款扩展（`FORTE CHROME`、`CLASSIC Neg.`、`NOSTALGIC Neg.`、`REALA ACE`、`PORTRA 400`、`ETERNA BLEACH BYPASS`、`POSITIVE FILM`、`RICOH NEGATIVE`、`RICOH VIVID`、`RICOH RETRO`、`RICOH STANDARD`、`RICOH B&W`、`HASSELBLAD`），已独立合回 **65 个纯原生完整 GVFF 图标解码器**（主菜单 / Q 菜单 13 款新滤镜完整恢复，0 死机收藏、0 旧标题染色）。
- **零额外重绘彩色详情卡片**：覆盖全部 29 档标准与大界面详情卡片，严格 1 次原厂绘制、0 额外 OSD 刷新，非胶片菜单自动恢复原厂灰底。
- **机内 `F-Log2 / ARRI LogC3` 与双菜单开关**：拍照 `I.Q.` 第 7 行与视频「动画设置」第 5 行均支持直接切换 `原厂 F-Log / F-Log2 / ARRI LogC3`（共用 `item=0x2CD` 与 NVRAM，双向实时联动并与手机 App 同步）。
- **`0x903E` V2 无线协议**：支持无线肩屏 RAM 热更新、188 B 滤镜参数热更新、`C1–C7` 读写以及无线切换 `F-Log2 / LogC3`。
- **XPan `65:24` 免切 `16:9` 直出**：已彻底恢复原厂 `0x00D52CD0`（根治选点跑顶与卡死），取景与 AF 100% 原厂原生，OSD 叠加精确 `65:24` 黑边构图框，静态成片直接输出 `6000×2208 / 4240×1568 / 3008×1104`；`1:1` 与录像 100% 透传原厂。
- **保留稳定体验与精简低稳项**：保留 AF 增能提速、复古肩屏电量、一键快捷录像、半档高光／阴影、AA/WA 白平衡和 30 秒待机唤醒；0 字节修改原厂 JPEG 编码入口 `0x02D5E3A0`，已主动剔除导致卡顿或死锁的机内黑柔、胶片收藏与多帧 HDR。

![复古肩屏离线预览，非真机照片](docs/research/v1.1.6/classic-lcd-24.png)

## 从测试卡启动和返回原厂

1. 确认机身为 **X-H1 原厂 2.15**。[v1.1.7 正式版 Assets](https://github.com/cescqh-cloud/xh1_ultimate/releases/tag/v1.1.7) 首选 `X-H1_2.15_Ultimate_v1.1.7_fastboot.zip`（200.0 KiB 快启包，裸机与 VPB-XH1 手柄通用，表尾 `0x311D8` 比 `v1.1.7-beta` 更小，已加固 `getter[0x2CD]` 热启动魔数守卫）。如需对照完整 SD 加载流程，使用同一版本的 `_full.zip`。GitHub 自动生成的 `Source code` 不是开机包。
2. 备份照片、配方和原来的启动文件。把**同一个包**里的 `ffboot.bin` 和 `ffsys.bin` 放进独立 **FAT32、MBR** 测试卡的根目录；可用 `SHA256SUMS.txt` 核对。不要混用两个包的文件。
3. 关机并拔掉 USB，插入测试卡。**向内按住后指令拨盘，同时按住机顶副 LCD 背光键，再将电源拨到 ON。** 进入「图像质量设置」确认可看到完整 29 款胶片及第 7 行「F-Log 曲线」。
4. 返回原厂前，把「F-Log 曲线」设回 `原厂 F-Log`、XPan 与 AF 增能设回 `关`，将当前胶片、胶片包围和 C1–C7 中用到的扩展胶片换回原厂选项（如 PROVIA），白平衡切回 AUTO。等写卡结束后关机、取出测试卡，再正常开机。若需回到旧 SD 构建，关机后换回备份的同一组启动文件。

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
- **[xp3-eros-lab/Xp3-EROS](https://github.com/xp3-eros-lab/Xp3-EROS)**：感谢其公开分享 X-Pro3 的 SD 卡 RAM-only 启动、胶片模拟与机内影像算法研究，为富士相机跨机型研究提供参考。
- 富士官方固件：X-H1 2.15 和 GFX 50S 4.52。
