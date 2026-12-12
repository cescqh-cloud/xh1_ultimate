# Fujifilm X-H1 Ultimate

适用于 **Fujifilm X-H1 原厂固件 2.15**。项目通过 FujiMod 从 SD 卡启动，提供胶片模拟、白平衡和复古肩屏等扩展功能。

> [!IMPORTANT]
> 本项目为非官方社区项目。请先备份照片和设置，使用独立测试卡。不要把启动文件放进机身固件升级流程。[使用说明与回退](#从测试卡启动和返回原厂) · [免责声明](#免责声明)

## v1.1.6-beta.3 · 29 款胶片模拟

**2026 年 12 月 12 日 · 影像增强测试版**　保留 EB、理光正片 PF、REALA ACE 和 HASSELBLAD 的独立档位。此版重点是理光黑白和半按时的自动白平衡。已完成离线检查，裸机、VPB-XH1 手柄和实际成片仍待验证。

- **理光黑白**　RICOH B&W 开启色彩效果时只调整明暗，彩色铬蓝不再单独改变蓝通道。切回支持这些效果的彩色胶片后仍使用原设置。
- **半按白平衡**　WA 和 AA 在普通 P/S/A/M 下按绿色增益归一化。有效取景记录存在时，半按和全按期间保持额外补偿强度，松开后更新。原厂自动白平衡仍能重新测量，可能仍有色温变化。
- **其他胶片**　与 29 款 Beta 2 对照，261 组胶片和色彩效果组合中，仅理光黑白的 8 组非全关组合改变了矩阵或曲线。HN 继续使用原日光参数。本版未合入追焦实验。

| 下载 | 适用场景 |
| --- | --- |
| [快启包 · 192 KiB](https://github.com/cescqh-cloud/xh1_ultimate/releases/download/v1.1.6-beta.3/X-H1_2.15_Ultimate_v1.1.6-beta.3_fastboot.zip) | 优先试用。裸机和带 VPB-XH1 的机身使用同一包。 |
| [完整包 · 51.2 MB](https://github.com/cescqh-cloud/xh1_ultimate/releases/download/v1.1.6-beta.3/X-H1_2.15_Ultimate_v1.1.6-beta.3_full.zip) | 同一套 29 款配置，使用完整 SD 加载流程，便于对照快启问题。 |
| [构建源码与资料](https://github.com/cescqh-cloud/xh1_ultimate/releases/download/v1.1.6-beta.3/X-H1_2.15_Ultimate_v1.1.6-beta.3_Builder.zip) | 含脚本、参数、预览图、构建和验证说明。原厂固件需自行准备。 |

表中大小指解压后的 `ffboot.bin`。29 款 Beta 2 和 Beta 3 文件大小相同，请按 [SHA-256](https://github.com/cescqh-cloud/xh1_ultimate/releases/download/v1.1.6-beta.3/SHA256SUMS.txt) 区分。下载一个启动包，将同包的 `ffboot.bin` 和 `ffsys.bin` 放到 FAT32、MBR 测试卡根目录。关机并断开 USB，向内按住后指令拨盘和机顶背光键，再拨至 ON。

**升级提示**　从 27 或 28 款版升级时，原来保存的 PF 会读作 EB。请按需在当前设置、C1–C7 和胶片包围中重新选存 PF。已使用 29 款 Beta 2 的用户可沿用原编号。

[安装、复测与回退](docs/releases/v1.1.6-beta.3.md) · [下载页及校验值](https://github.com/cescqh-cloud/xh1_ultimate/releases/tag/v1.1.6-beta.3) · [离线验证](IMAGING_TEST.md) · [离线资料包](https://github.com/cescqh-cloud/xh1_ultimate/releases/download/v1.1.6-beta.3/X-H1_2.15_Ultimate_v1.1.6-beta.3_Docs.zip) · [构建指南](BUILD.md#构建-29-款发布包) · [稳定版 v1.1.5](https://github.com/cescqh-cloud/xh1_ultimate/releases/tag/v1.1.5)

### EB、理光正片和哈苏

在 **图像质量设置 → 胶片模拟** 中，`HASSELBLAD` 排在 `RICOH B&W` 之后、`ACROS` 之前。主菜单、Q 菜单和拍摄页使用翼形 **H**，复古肩屏保留 **HN**。在 **设置 → 屏幕设置 → 复古胶卷肩屏** 中可切换回原厂布局。

![EB、PF、翼形 H 的菜单、Q 格及复古肩屏预览](docs/research/v1.1.6-beta.2/eb-pf-hn.png)

HN 为第三方日光参考的实验拟合。在一组室内对照中，相比 PROVIA，HN 的中间调更亮，红色偏玫红，黄色更鲜明，蓝色略偏紫。单组观察无法说明与哈苏相机的色彩匹配程度。[颜色来源、局限与对照方法](docs/research/hn-daylight-test.md)

<details>
<summary>展开查看 29 款肩屏封面</summary>

![29 款肩屏底图与演示曝光参数](docs/research/v1.1.6-beta.2/classic-lcd-29.png)

</details>

### 版本与构建选项

- **22 款**是 `build_sd.py` 的默认配置，保留 ETERNA Bleach Bypass（EB）。[beta.1 历史说明](docs/releases/v1.1.6-beta.1.md)
- **27 款**通过 `--ricoh` 选择。理光正片 PF 使用 EB 的位置，另有负片 NF、鲜艳 RV、复古 RT、标准 RS 和黑白 BW。[社区贡献](docs/research/community-27-film-v116/README_改动说明.md)
- **28 款**通过 `--natural-color` 选择。保留独立 REALA ACE，追加 HN。与 27 款相同，该历史配置由 PF 占用 EB 的位置。
- **29 款**通过 `--all-films` 选择。Beta 3 快启和完整包还需加 `--imaging-test`。EB 和 PF 各有独立档位，使用内置肩屏，未启用开放主题。
- **白平衡**在普通 P/S/A/M 取景和静态成像中共用暖光补偿。WA 偏向中性白色，AA 保留环境暖色。原厂测量和校准继续生效，半按时仍可能发生重新测量。
- **手柄快启**移植自 [PR #2](https://github.com/cescqh-cloud/xh1_ultimate/pull/2)。发布的快启包已启用 `--force-boot-source 1`。完整包无需这个参数。

### 实验构建：开放主题（`.xh1theme`）— 离线通过，真机待测，**不提供发布包**

Stage S3T 允许把自备图片做成 128×128 单色肩屏主题，在**构建时**导入 SD 启动镜像。Ultimate Link 的 Display Studio 也可以导出该格式，理光 27 档接受其中的 22 档主题。[Link 主题构建步骤](BUILD.md#构建理光-27-档)

```bash
python build_sd.py --stock-sd stock_sd --gfx-dat GXUP0001.DAT --out sd_theme \
    --experimental-classic-lcd --experimental-open-theme \
    --theme-package examples/open_theme/demo.xh1theme
```

- 必须与 `--experimental-classic-lcd` 同开，且 `--classic-lcd-mode` 不能是 `diag`。
- 不带 `--experimental-open-theme` 时，输出与同配置构建**逐字节一致**。
- **不新增菜单项 / NVRAM 字节**，复用 S3 的「复古胶卷肩屏」开关；未映射的 MODE 回退内置复古标签。
- 主题包只在构建期读取，相机运行时**不读卡、不接收 PTP/MTP 主题**；0 字节写入机身 Flash。
- 配套 Android 端 [Ultimate Link Display Studio](https://github.com/cescqh-cloud/xh1_ultimate_link)
  可离线导出同格式主题包（只写本地文件，不连相机、不上传）。
- 格式规范 [OPEN_THEME_FORMAT.md](docs/research/top-lcd-classic/OPEN_THEME_FORMAT.md) ·
  真机清单 [HARDWARE_CHECKLIST_OPEN_THEME.md](docs/research/top-lcd-classic/HARDWARE_CHECKLIST_OPEN_THEME.md) ·
  研究记录 [top-lcd-classic/README.md §七](docs/research/top-lcd-classic/README.md)。

> [!CAUTION]
> 开放主题目前**只有离线 Unicorn ARMv7 仿真证据**（22 档 1,336 项 / 20 档 1,328 项、7/7 突变拒绝、
> 快启 5 段回环），**真机未测**。本节不提供任何下载链接；真机 PASS 之前不发布相关固件或 APK。

### 早期版本记录

以下为 v1.1.4 及更早版本的说明。[当前测试版下载](https://github.com/cescqh-cloud/xh1_ultimate/releases/tag/v1.1.6-beta.3)

v1.1.4 复用肩屏原有的胶片模拟图标位和刷新队列，在 P/S/A/M 显示 NC / EB / NN / RA / FC / P4。20 档仅启用前四款。C 档编号暂不显示。两个新构建开关默认关闭，关闭时与相同配置的 v1.1.3 逐字节一致；发布包已开启两项。[更新日志](CHANGELOG.md) · [本版研究与图片](docs/research/v1.1.4/README.md) · [v1.1.3 基础修复](docs/releases/v1.1.3.md)

**白平衡：修正 WA/AA 的微调入口，并修复普通 P/S/A/M 下菜单刷新将 WA/AA 误显示为 AUTO 的问题；该显示路径没有把保存值清零。另发现缓存增益处理可绕过旧增益钩子，成像覆盖仍有未修复缺口，不能把菜单显示正常等同真机效果验收。**

本版已通过离线 ARM 回归及构建一致性检查；冷启动、真实 LCD/EVF 熄屏和唤醒、实际闪存写入仍需真机复测。30 秒功能是熄屏待机，机身「自动关机」可保持为「关」。

**离线通过，真机待测。** 本轮 20 组回归通过，六类损坏突变被检出。新增检查覆盖 20/22 档、原厂图标、RA/ACROS 红、未知/陈旧缓存、录像保留和原生像素混排。当前 FX 效果字节的完整重启恢复另有未修复缺口；本包未做 X-H1 启动提速改动。[验证摘要](docs/research/top-lcd-film/verification_summary.json) · [已知限制](docs/releases/v1.1.4.md#已知限制)

### 照片肩屏胶片标识（离线资源预览）

![肩屏固定图标原始与反色预览，非真机照片](docs/research/top-lcd-film/offline_preview.png)

在「屏幕设置 → 副显示屏设置 → 静态模式」把一个图标位选为胶片模拟。照片、视频分别配置；机身菜单可选择固定栏位内容及黑白背景。[肩屏定位与实现](docs/research/top-lcd-film/README.md) · [一页真机清单](docs/research/top-lcd-film/HARDWARE_CHECKLIST.md)

---

## 核心特性总览

| 模块 | 核心功能 | 覆盖范围与细节 |
| --- | --- | --- |
| **beta.3 的 29 款胶片** | 16 款原厂、NC、EB、NN、RA、FC、P4、6 款理光和 HN | 照片 Q 菜单和三组胶片包围列表各 29 项，复古肩屏支持全部 29 款 |
| **22 款基础配置** | 16 款原厂、NC、EB、NN、RA、FC、P4 | 仍可单独构建，详见 [BUILD.md](BUILD.md) |
| **v1.1.4 肩屏标识** | P/S/A/M 的 NC / EB / NN / RA / FC / P4 固定标识 | 复用 32×26 原图标位；原厂 16 款、录像及未知回退保留；构建开关默认关闭 |
| **C1–C7 内置默认配方** | PROVIA / ASTIA / NC / NN / Classic Chrome / P4 / ACROS | 在对应 C 组中选择「重设所有」载入；后续修改可保存并跨重启保留。WB R/B 微调沿用机身共享设置 |
| **Stage C：色彩效果 × 彩色铬蓝** | **Color Chrome Effect（色彩效果：关 / 弱 / 强）** × **Color Chrome FX Blue（彩色铬蓝：关 / 弱 / 强）** | 取景与直出应用矩阵和曲线增量。原厂黑白与 ACROS 跳过两种效果，理光黑白只保留色彩效果的明暗调整，CLASSIC CHROME 与 PRO Neg. Hi 跳过彩色铬蓝。两项接入图像质量菜单和 C1–C7；v1.1.4 可启用逐档帮助。预设读写有离线覆盖，当前效果的冷启动恢复仍有独立缺口 |
| **Stage A：0.5 档高光 / 阴影** | `-2 ~ +4` 共 **13 档**（新增 `+3.5 / +2.5 / +1.5 / +0.5 / -0.5 / -1.5`） | v1.1.5 起图像质量主菜单、C1–C7 与 Q 菜单均使用完整 13 档半档（Q 菜单采用富士原生矢量字体右对齐零重叠图标）。半档插值参与取景、直出和机内 RAW 冲图，写入 EXIF `0x1040/0x1041`，并与视频档位隔离 |
| **Stage B：双优先自动白平衡实验** | **自动 (白色优先 WA)** 与 **自动 (氛围优先 AA)** 菜单、图标和保存值 | 开发基底在普通拍摄取景和静态成像请求应用暖光补偿。WA 降 R、升 B，AA 升 R、降 B，G 保持原厂值，日光输入直通。保留原厂 MODE=0 和 C1–C7 保存值 |
| **全参数 JSON 微调** | 自定义胶片色调、彩色铬蓝力度、WA/AA 暖光拐点与强度暴露在 JSON 配置 | 改完 JSON 后一条命令重编，可调整直出配方 |

### 新增矢量图标预览（离线 GVFF 渲染）

![20 档基线的 GVFF 图标预览](docs/icons_preview.png)

## 胶片滤镜的原理

在 [Beta 3 的 29 款配置](xh1_ultimate_29.json) 中，13 款扩展胶片各有独立编号。相机按所选模式读取矩阵和曲线，用于实时取景、直出 JPEG 和机内 RAW 冲图。[模式映射与转换](patch_xh1_ultimate.py) · [理光配置](xh1_ultimate_27_ricoh.json) · [HN 参数](xh1_natural_color_experimental.json)

- **3×3 色彩矩阵（`matrix_q10`）** 用 9 个系数重新混合红、绿、蓝通道，改变色相和饱和度。系数采用 Q10 定点格式，`1024` 代表 `1.0`。
- **RGB 三通道曲线（`curves_rgb`）** 为每个通道保存 28 个控制点，可分别调整暗部、中间调和高光的反差与色彩倾向。

构建脚本把这两组参数写入 SD 启动镜像 `ffboot.bin`。22 档配置中的 `films` 保存 NC、EB、NN、RA，`extra_films` 保存 FC、P4。修改参数后需要重新构建镜像。[22 档调色配置](xh1_ultimate_22_experimental.json)

![六种新增胶片的 RGB 控制点中文概览](docs/research/v1.1.3/curve_profiles.jpg)

横轴为控制点序号，纵轴为固件 14 位存储值；图示为配置可视化，不能作为实测相机响应。[PNG 预览](docs/research/v1.1.3/curve_control_points.png) · [SVG 矢量图](docs/research/v1.1.3/curve_control_points.svg) · [研究说明](docs/research/v1.1.3/README.md#照片与曲线)

### 22 款基础配置中六款扩展胶片的参数来源

- **Classic Neg.** 采用 GFX 50S 4.52 固件中的三条原厂 `SUPERIA` 曲线，搭配项目为 X-H1 配置的色彩矩阵。[曲线提取](patch_xh1_film_suite.py#L394)
- **ETERNA Bleach Bypass、Nostalgic Neg.、REALA ACE** 以 X-H1 原有胶片曲线为基础，混合曲线并调整各通道的阶调，同时为每款配置独立矩阵，近似目标风格。[基线调色](patch_xh1_film_suite.py#L163)
- **FORTE CHROME** 从两组 X-T6 的 PROVIA / FORTE CHROME 同场景实拍拟合。两组交叉留样的平均 ΔE00 为 2.41 和 4.66，其中一组的部分高饱和颜色偏差较大。[CameraLabs 实拍对照](https://www.cameralabs.com/fujifilm-x-t6-review/)
- **PORTRA 400** 在电脑上采样 Andrea Volpato 的 Spektrafilm Kodak Portra 400 负片和 Kodak Portra Endura 相纸模型，再从模拟结果拟合机内矩阵和曲线。独立 RGB 样本的平均 ΔE00 为 3.59。衍生参数按 CC BY-SA 4.0 提供。[模型来源](https://github.com/andreavolpato/spektrafilm/tree/3bb2c2d2801ff68b92019cf1dbcbb133d60832bc) · [许可](docs/spektrafilm/SPEKTRAFILM_LICENSE.txt) · [衍生变更](docs/spektrafilm/CHANGELOG.txt)

上述色差来自电脑端拟合验证。此次 110 对 RAW/JPEG 支持新增滤镜存在不同成像风格：FC 的粉紫倾向、P4 的冷蓝与抬黑较明显，但不足以证明 28 点曲线逐点准确或官方色彩匹配。没有 RA 样片。FORTE CHROME 和 PORTRA 400 的菜单值分别为 25 和 26，MakerNote FilmMode 使用实验编号 `0xF100` 和 `0xF200`。[实拍观察与限制](docs/research/v1.1.3/README.md#照片与曲线)

---

## 仓库结构

```text
xh1_ultimate/
├── build_sd.py                  # 构建 22、27、28 或 29 款完整 SD 启动包
├── build_fastboot.py            # 快启包构建、可选手柄适配与回环校验
├── patch_xh1_ultimate.py        # 终极全能构建脚本（Base 20胶片 + Stage C + Stage A + Stage B）
├── patch_xh1_film_suite.py      # 独立 20 胶片基线与 OpenVG GVFF / ARMv7 公共库
├── patch_xh1_standby.py         # 独立熄屏计时、状态迁移与唤醒
├── patch_xh1_presets.py         # C1-C7 默认配方、名称及两种色彩效果复制
├── patch_xh1_top_lcd.py         # 默认关闭的照片肩屏固定胶片标识
├── patch_xh1_top_lcd_classic.py # Stage S2/S3 复古胶卷肩屏与实时曝光叠层
├── patch_xh1_open_theme.py      # Stage S3T 构建时开放主题资源导入（实验，真机待测）
├── extract_film_profiles.py     # 富士官方固件胶片曲线/矩阵提取辅助脚本
├── xh1_ultimate_config.json     # 全参数可微调默认配置（胶片 / 色彩效果与铬蓝 / WA 与 AA）
├── xh1_ultimate_22_experimental.json  # 22 款默认配置
├── xh1_ultimate_27_ricoh.json    # 27 款理光配置
├── xh1_natural_color_experimental.json # 在 27 款基础上追加 HN
├── xh1_ultimate_29.json          # 保留 EB，PF 另设独立档位
├── tools/
│   ├── fw_tools.py              # 轻量 ARMv7 反汇编辅助工具
│   ├── open_theme_format.py     # .xh1theme v1 格式权威实现（解析 / 校验 / 确定性写出）
│   ├── compile_open_theme.py    # build / lint / inspect / preview
│   └── test_open_theme_format.py # 格式单测
├── examples/open_theme/         # golden vector：demo.theme.json / demo.xh1theme / 预览 / SHA256SUMS
├── scripts/
│   ├── verify_extra_films.py    # 菜单、拍摄、RAW 和 EXIF
│   ├── verify_natural_color.py  # HN 图标、中文说明、编号与既有档位
│   ├── verify_fastboot_grip.py  # VPB-XH1 快启与原快启对照
│   ├── verify_awb_focus.py      # 取景和静态输出的白平衡检查
│   ├── verify_boot_settings.py  # seg1 未加载时的设置读写
│   ├── verify_custom_presets.py # C1-C7 重置、保存、载入与版本迁移
│   ├── verify_awb_pipeline.py   # 原生读写链与受控 AWB / EXIF 执行
│   ├── verify_wb_menu.py        # 原厂微调节点与菜单设置提交
│   ├── verify_wb_identity.py    # 全部 WB 选项的原厂菜单 actor 刷新
│   ├── verify_wb_persistence.py # WA/AA 的 C1-C7 保存、载入和模型重建
│   ├── verify_awb_integration.py # 核对缓存增益如何进入原厂校准
│   ├── verify_awb_capture_output.py # 验证静态成像请求的 WA/AA 参数与缓存隔离
│   ├── verify_top_lcd_film.py   # 原生肩屏选择器、队列、字模指纹与像素混排
│   ├── verify_effect_help.py    # 三档帮助、标题和参数对应
│   ├── audit_theme_caves.py     # 开放主题洞区与空间预算审计
│   ├── verify_open_theme.py     # 开放主题 Unicorn ARMv7 离线验证 + 突变拒绝
│   └── verify_ultimate_all.py   # 全维度离线验收脚本（反汇编、白点守恒、色温仿真、图标往返、JSON 回环）
├── docs/
│   ├── icons_preview.png        # 矢量图标渲染预览图
│   ├── research/film-expansion-limits.md # 25 档胶片扩容硬边界与避坑指南
│   ├── research/v1.1.4/         # 本版研究与图片索引
│   ├── research/top-lcd-film/  # 肩屏定位、资源预览、验证与真机清单
│   ├── research/top-lcd-classic/ # 复古胶卷肩屏 + 开放主题研究、格式规范与真机清单
│   ├── research/sd-boot/       # 富士快启案例与当前卡的读取证据
│   ├── research/v1.1.3/        # 基础研究与沿用的曲线控制点图
│   ├── releases/v1.1.6-beta.3.md # 发布、下载与回退说明
│   ├── research/v1.1.6-beta.2/ # 沿用的 EB、PF、HN 和肩屏预览
│   ├── research/v1.1.6-beta.3/ # 影像回归数据
│   └── spektrafilm/             # PORTRA 400 衍生参数的许可及变更
├── IMAGING_TEST.md              # Beta 3 算法与测试步骤
├── CHANGELOG.md                 # 简洁更新日志
└── JOURNEY.md                   # 完整逆向、排雷与开发心路历程
```

---

## SD 卡使用教程

### 方式一　直接使用发布包

1. 从 [beta.3 发布页](https://github.com/cescqh-cloud/xh1_ultimate/releases/tag/v1.1.6-beta.3) 选择 `_fastboot.zip` 或 `_full.zip`，解压得到 `ffsys.bin` 和 `ffboot.bin`。包内 `SHA256SUMS.txt` 用于核对这两份文件。
2. 准备一张 **FAT32、MBR** 的测试 SD 卡。若需格式化，先备份卡里的照片和其他文件。已有能用 FujiMod 启动的测试卡可直接复用。
3. 备份卡上的旧启动文件，将同包的两份 `.bin` 文件复制到卡根目录，再按下面的机身步骤开机。

### 方式二　自己生成

1. 安装 **Python 3.10 或更新版本**，下载仓库源码，进入含 `build_sd.py` 的目录。[源码与构建说明](BUILD.md)
2. 取得 X-H1 2.15 官方固件 `FWUP0015.DAT`，在 FujiMod Recovery 中选择该文件。把页面生成的原版 `ffsys.bin` 和 `ffboot.bin` 下载到电脑上的同一目录，例如 `stock_sd`。完成这一步即可开始构建。[X-H1 2.15 固件](https://www.fujifilm-x.com/global/support/download/firmware/cameras/x-h1/) · [FujiMod Recovery](https://fujimod.com/recovery/)
3. 下载 **GFX 50S 4.52** 的 `GXUP0001.DAT`，放到 `build_sd.py` 同一目录供脚本提取色彩资源。[GFX 50S 4.52 固件](https://www.fujifilm-x.com/global/support/download/firmware/cameras/gfx-50s/)
4. 执行下方命令。如果输入文件保存在其他位置，将参数换成对应路径。`sd_build` 是新建的输出目录。

```sh
python build_sd.py --stock-sd "stock_sd" --gfx-dat "GXUP0001.DAT" --out "sd_build" --all-films --imaging-test --experimental-classic-lcd --distinct-effect-help
python build_fastboot.py --stock-sd "stock_sd" --fwup-dat "FWUP0015.DAT" --target-boot "sd_build/ffboot.bin" --out "sd_fastboot" --force-boot-source 1
```

`sd_build` 为完整包，`sd_fastboot` 为手柄兼容快启包。第二步需要本地的 X-H1 2.15 官方固件。移除 `--imaging-test` 可构建 29 款 Beta 2 对照版。只使用同一目录中的一对启动文件。[其他构建选项](BUILD.md)


### 从测试卡启动和返回原厂

1. 相机关机，拔掉 USB 连接线，插入测试 SD 卡。卡根目录应能直接看到 `ffsys.bin` 和 `ffboot.bin`。
2. **按住后指令拨盘和机顶副 LCD 显示屏背光按钮，同时将电源开关拨到 ON**。后指令拨盘需要往里按下。[FujiMod 的 X-H1 启动按键](https://github.com/justjake/fujimod/blob/f10731754c03ee7ddfe2aa751c7b8d1907c86b92/catalog/bodies/xh1/controls.json)
3. 进入照片取景后，打开 **MENU/OK → 图像质量设置 → 胶片模拟**。确认 `RICOH B&W` 后面有翼形 H 和 `HASSELBLAD`。
4. 换回旧版本或返回原厂前，将白平衡切到 AUTO，将当前胶片和包围拍摄所用胶片切到原厂支持的选项。若 C1–C7 保存了旧版不认识的胶片，也请先更换对应档位。等写卡结束，正常关机后取出测试卡，再常规开机返回原厂。机身可能保留拍摄设置。


### 机内功能位置

- **胶片模拟**可从照片 Q 菜单或图像质量菜单选择。旧 RA 保存的 BKUP 值为 22，可直接由新转换表显示为独立 RA 项；不需要改写设置读取入口。
- **半档高光、阴影**在 beta.3 的图像质量菜单、C1–C7 和照片 Q 菜单中均为 13 档，可按 0.5 档调整。若选项不可用，检查「D 范围优先级」是否为「关」。[X-H1 图像质量菜单](https://fujifilm-dsc.com/zhs/manual/x-h1/menu_shooting/image_quality_setting/index.html)
- **30 秒熄屏待机**用于普通照片模式。可将「电源管理 → 自动关机」设为「关」测试待机，熄屏后半按快门唤醒。[X-H1 电源管理](https://fujifilm-dsc.com/en/manual/x-h1/menu_setup/power_management/index.html)
- **理光黑白**可在色彩效果关、弱、强三档之间调整明暗。彩色铬蓝在这一档不参与输出。
- **彩色铬蓝**对 CLASSIC CHROME（CC）和 PRO Neg. Hi（NH）的强、弱档均按关闭处理。

### 载入七组 C1–C7 默认配方

进入 **图像质量设置 → 编辑/保存自定义设置 → 选择 C1 → 重设所有**，按机身提示确认，再对 C2–C7 分别执行。该操作替换当前选中的一组旧配方；正常开机继续恢复已保存设置，之后可自行修改保存。[机身菜单说明](https://fujifilm-dsc.com/zhs/manual/x-h1/menu_shooting/image_quality_setting/index.html)

| 组别 | 机身名称 | 胶片 / 用途 | 高光 | 阴影 | 锐度 | 颗粒 |
| --- | --- | --- | ---: | ---: | ---: | --- |
| C1 | DAILY PROVIA | PROVIA / 日常自然 | -0.5 | 0 | 0 | 关 |
| C2 | SOFT ASTIA | ASTIA / 人像、宠物 | -1 | -0.5 | -1 | 关 |
| C3 | STREET NC | Classic Neg. / 街拍 | -0.5 | +0.5 | 0 | 弱 |
| C4 | CAFE NN | Nostalgic Neg. / 咖啡店、暖调室内 | -0.5 | -0.5 | -1 | 弱 |
| C5 | CITY CC | Classic Chrome / 城市纪实 | -0.5 | 0 | 0 | 弱 |
| C6 | SOFT PORTRA | PORTRA 400 / 柔和负片 | 0 | +0.5 | -1 | 弱 |
| C7 | MONO ACROS | ACROS / 黑白纪实 | 0 | +1 | 0 | 弱 |

七组均使用普通 AUTO、DR100、D范围优先级关、色彩 0、降噪 -2、CCE/彩色铬蓝关。WB R/B 微调是机身共享设置，本组配方按显示 0/0 设计。配置位于 `xh1_ultimate_22_experimental.json` 的 `custom_presets`；机身名称最多 25 个可显示 ASCII 字符。

如果旧版已把 ACROS R 的保存值或名称写坏，请重新选择胶片并保存，或载入对应默认配方；本版不自动猜测修复历史损坏数据。

## 高级构建与验证

### 单独构建 `ffboot.bin`

```bash
# 默认 20 档，简体中文菜单
python patch_xh1_ultimate.py path/to/orig_ffboot.bin \
  -o sd_ultimate/ffboot.bin \
  --gfx-dat path/to/GXUP0001.DAT --config-json xh1_ultimate_config.json

# 22 档发布版，图像质量菜单与 C1–C7 使用半档
python patch_xh1_ultimate.py path/to/orig_ffboot.bin \
  -o sd_ultimate_22/ffboot.bin \
  --gfx-dat path/to/GXUP0001.DAT --config-json xh1_ultimate_22_experimental.json \
  --tone-main-menu-only --standby-seconds 30 \
  --experimental-top-lcd-film --distinct-effect-help

# 如需英文菜单
python patch_xh1_ultimate.py path/to/orig_ffboot.bin \
  -o sd_ultimate/ffboot.bin \
  --gfx-dat path/to/GXUP0001.DAT --config-json xh1_ultimate_config.json --en
```

搭配 FujiMod Recovery 为 X-H1 2.15 生成的原版 `ffsys.bin` 使用。可用 `--stock-tone` 构建全整数档的诊断镜像，旧版已保存的半档会按靠近零的整数档读取。`verify_stock_tone.py` 可检查兼容读写。

### 自定义色彩、彩色铬蓝和白平衡

编辑 [xh1_ultimate_config.json](xh1_ultimate_config.json)：
- `films.{NC,EB,NN,RA}`：调整 3×3 Q10 色彩矩阵与 28 点 RGB 阶调曲线；
- `stage_c.{cce,ccfxb}` 保存色彩效果与彩色铬蓝的强、弱档参数。矩阵增量每行之和为 0，保持三个输入通道相等时的矩阵输出。
- `stage_b`：调整 `onset_ratio_q8`（暖光启动的增益比阈值）、`slope_q8`（爬升斜率）及 `wa_r_delta_q10 / wa_b_delta_q10 / aa_r_delta_q10 / aa_b_delta_q10`（白色优先 / 氛围优先满档力度）。阈值采用原厂 B/R 增益比，参数影响静态成像请求。

实验版编辑 [xh1_ultimate_22_experimental.json](xh1_ultimate_22_experimental.json) 的 `extra_films.FC` 和 `extra_films.P4`，修改后用对应构建命令重编。

### 运行离线验收

beta.3 的 29 款镜像和手柄快启检查见 [验证记录](IMAGING_TEST.md)。下面的命令用于上文单独构建的 22 款主菜单半档配置。

```bash
python -m pip install unicorn
python scripts/verify_ultimate_all.py \
  --orig path/to/orig_ffboot.bin \
  --out sd_ultimate_22/ffboot.bin \
  --gfx-dat path/to/GXUP0001.DAT \
  --config xh1_ultimate_22_experimental.json \
  --tone-main-menu-only --standby-seconds 30

python scripts/verify_extra_films.py \
  --out sd_ultimate_22/ffboot.bin \
  --config xh1_ultimate_22_experimental.json
python scripts/verify_main_tone.py --orig path/to/orig_ffboot.bin --out sd_ultimate_22/ffboot.bin
python scripts/verify_shooting_standby.py sd_ultimate_22/ffboot.bin --seconds 30
python scripts/verify_boot_settings.py sd_ultimate_22/ffboot.bin
python scripts/verify_custom_presets.py sd_ultimate_22/ffboot.bin --presets
python scripts/verify_awb_pipeline.py sd_ultimate_22/ffboot.bin --output awb_results.json
python scripts/verify_wb_menu.py sd_ultimate_22/ffboot.bin --output wb_menu_results.json
python scripts/verify_wb_identity.py sd_ultimate_22/ffboot.bin --output wb_identity_results.json
python scripts/verify_wb_persistence.py sd_ultimate_22/ffboot.bin --output wb_persistence_results.json
python scripts/verify_awb_integration.py sd_ultimate_22/ffboot.bin --output awb_integration_results.json
python scripts/verify_awb_capture_output.py sd_ultimate_22/ffboot.bin
python scripts/verify_top_lcd_film.py --stock path/to/orig_ffboot.bin --baseline path/to/v1.1.3_ffboot.bin --image sd_ultimate_22/ffboot.bin --film-count 22 --output top_lcd_results.json
python scripts/verify_effect_help.py --stock path/to/orig_ffboot.bin --image sd_ultimate_22/ffboot.bin
```

基础验收会重新构建镜像并比对 SHA-256。22 档发布包的离线检查覆盖 34 个扩展 GVFF 图标、140 组 RA/ACROS 保存值往返、CC 和 NH 的彩色铬蓝保护、FC/P4 成像参数、半档、待机状态迁移与到期竞态，以及 C1–C7 名称、保存载入、默认重设和版本迁移。20 档也可用基础验收脚本，传入对应镜像和配置。

直接 AWB 检查在受控输入下执行读写、转换、原厂增益和 EXIF 指令。身份检查执行原厂菜单 actor 至选中行写入，覆盖 P/S/A/M × 全部 14 个 WB 选项。C1–C7 检查执行原厂复制、模型重建和显示读取。`verify_awb_integration.py` 检查原厂校准前的缓存输入。`verify_awb_capture_output.py` 执行原厂静态成像请求的 WB 参数交付，并检查暖光三档、日光、缓存不变和切回 AUTO。以上结果来自离线执行。[历史旁路记录](docs/research/v1.1.3/README.md#aa-氛围优先白平衡)

## 历史扩容记录（v1.1.5 的 25 档边界）

以下边界记录针对发布版 v1.1.5。开发基底的理光 27 档沿用独立分支扩展后的模式映射，并重新核验了菜单、RAW、EXIF 和肩屏路径。[27 档构建](BUILD.md#构建理光-27-档)

经对 X-H1 2.15 全固件反汇编核查，**原厂菜单引擎本身并没有 24 项硬上限**（菜单状态数组 `0x012D2EC4 + 0x20` 为 992 B，UI Core 缓存 `0x02510EA0` 可装 1,000 项，原厂自带 41/31/28 项菜单）。在当前 v1.1.5（22 档）基础上继续往里加滤镜，**加到第 25 款就卡死**主要由以下 5 处补丁边界触发：

| 限制点 | 当前 v1.1.5（22 档）实测余量 / 边界 | 扩至 25+ 档时的处理要求 |
| --- | --- | --- |
| **Entry 2 / GVFF 空洞容量** | `GVFF_CAVE` 余 `1,488 B`，`ENTRY2_CAVE` 余 `23,456 B`；每增 1 款完整 5 图标 + 10 组菜单约需 `8.1 KB`，**第 25 款会爆洞撞穿 `0x00790000` MMU 终点导致死机** | 压缩/精简新增滤镜矢量图标体积（从 `~7.5 KB` 压至 `~1.5 KB`），即可在现有空洞容纳 35~40+ 款而不碰 MMU 段表 |
| **Entry 2 前置固定区踩踏** | `NEW_MSG_EXT_VA (0x00781400)` 已用 48 条，叠加两张 Q 菜单半档表后距 `ENTRY2_DYN_START (0x00782800)` 仅剩约 `~550 B`（< 2 款文案） | 取消 `ICO_EXT`/`MSG_EXT`/`ENTRY2_DYN_START` 固定偏移，改为顺序动态分配，并同步更新全部上限引用 |
| **`seg0` 尾洞（肩屏字模）** | `SEG0_CODE_CAVE` 仅余 `324 B`（开启肩屏标识时每款新字模约 `110 B`，最多再加 2 款） | 将 `32×26` 肩屏字模数据移出 `seg0 .text` 尾洞，放至只读空洞 |
| **`ConvTable` 12 槽 & UI 特判** | 原厂 `ConvMain/ConvBkt` 仅 21 行；`UI Core (0x026ACAA8/0x026ACAE0)` 特判了 `ui_id = 7` 与 `16` 联动查 `0x265` | 扩容搬迁后必须同步更新 `0x010D15B8` 中全部 12 槽（`0x264..0x269` 与 `0x26C..0x271`），且新滤镜避开 `ui_id = 7` |
| **`seg1` 跳板、EXIF 与快启包** | `seg1_ro` 余 `2,064 B`（每款曲线+矩阵 `188 B`）；线性 EXIF 公式 `(r2+8)<<8` 在第 9 款新滤镜（总 25 档）处溢出至 `0x1000` | 将 `seg1` 10 处 `slot` 上限检查、EXIF 映射与 `EXPERIMENTAL_FILM_KEYS` 改为全表驱动，扩容后重跑 `build_fastboot.py` 回环验证 |

完整地址表、反汇编实锤证据与 40+ 款扩容改造方案见：[docs/research/film-expansion-limits.md](docs/research/film-expansion-limits.md)。

## 静态照片 HDR 研究

目标是按一次快门拍摄三张不同曝光，并在机内合成一张照片。已在 X-H1 2.15 中定位连续曝光包围的状态表和双重曝光的保存处理器。电脑端验证了模拟三帧的亮部融合。机内还需确认三帧缓冲区的有效期，以及将合成结果交回 JPEG 管线的入口。当前实验构建提供胶片扩展。[X-H1 曝光包围](https://app.fujifilm-dsc.com/en/manual/x-h1/taking_photo/bracketing/index.html) · [X-T4 HDR](https://fujifilm-dsc.com/en/manual/x-t4/taking_photo/hdr/index.html)

---

## 致谢与原有引用项目

本项目的诞生离不开富士开源社区各位先行者的卓越探索与无私分享，在此郑重标注并致敬以下原有项目：

- **[Yiliiiiiiii/fujifilm-xt3-r6-firmware](https://github.com/Yiliiiiiiii/fujifilm-xt3-r6-firmware)**  
  本项目 Stage C / Stage A / Stage B 的直接灵感与功能标杆（3×3 正交 Color Chrome Effect × Color Chrome FX Blue、全胶片 0.5 档高光/阴影及矢量数字图标、保留出厂单机校准的双优先 AWB WA/AA、C1–C7 持久化与官方 EXIF 兼容架构）。
- **[justjake/fujimod](https://github.com/justjake/fujimod)** & **[FujiMod Recovery](https://fujimod.com/recovery/)**  
  提供 `ffsys.bin` 与 `ffboot.bin` 的 SD 卡双启动方案和工具链。
- **[johnborillo/xt3-cfw](https://github.com/johnborillo/xt3-cfw)** & **[0x5ea000000/xt3-cfw](https://github.com/0x5ea000000/xt3-cfw)**  
  富士 X 系列自定义固件与胶片模拟逆向的社区先驱工作。
- **[tiredboffin/fffw](https://github.com/tiredboffin/fffw)**  
  富士 `.DAT` 固件解包与格式逆向工具。
- **Fujifilm 官方固件**  
  X-H1 Ver. 2.15 (`FWUP0015.DAT`) 与 GFX 50S Ver. 4.52 (`GXUP0001.DAT`)。

---

## 延伸阅读
- 简洁版本变动见：[CHANGELOG.md](CHANGELOG.md)
- 完整逆向与排雷实录见：[JOURNEY.md](JOURNEY.md)
- 25 档胶片扩容限制与二次开发避坑：[docs/research/film-expansion-limits.md](docs/research/film-expansion-limits.md)

## 免责声明
本项目按现状提供，不保证稳定性或兼容性。SD 卡启动不写入机身固件，但不等于没有风险，仍可能出现启动失败、异常或数据丢失。请先备份照片和相机设置，仅在支持的 X-H1 2.15 上使用独立测试卡验证，不要将项目文件刷入机身。
