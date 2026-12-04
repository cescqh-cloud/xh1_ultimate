# Fujifilm X-H1 (Ver. 2.15) Ultimate 增强固件

适用于 **Fujifilm X-H1（X-Processor Pro / 固件 2.15）**，通过 FujiMod 从 SD 卡启动。v1.1.2 发布包提供 22 款照片胶片模拟、色彩效果与彩色铬蓝、主菜单半档高光和阴影、双优先自动白平衡，以及 30 秒熄屏待机。

[下载 v1.1.2 SD 固件包](https://github.com/cescqh-cloud/xh1_ultimate/releases/download/v1.1.2/X-H1_2.15_Ultimate_22Film_v1.1.2_SD_Test.zip) · [下载构建工具](https://github.com/cescqh-cloud/xh1_ultimate/releases/download/v1.1.2/X-H1_2.15_Ultimate_22Film_v1.1.2_Builder.zip) · [SD 卡使用教程](#sd-卡使用教程) · [发布说明](https://github.com/cescqh-cloud/xh1_ultimate/releases/tag/v1.1.2)

v1.1.2 分开了 Q 菜单的 REALA ACE 和 ACROS，兼容旧版保存的 RA 配方。CLASSIC CHROME 和 PRO Neg. Hi 会跳过彩色铬蓝，避免旧版全局矩阵引入的偏色。[更新日志](CHANGELOG.md)

---

## 核心特性总览

| 模块 | 核心功能 | 覆盖范围与细节 |
| --- | --- | --- |
| **Base：20 款独立胶片模拟** | 保留全部原厂 16 款，独立新增 **Classic Neg. (NC)**、**ETERNA Bleach Bypass (EB)**、**Nostalgic Neg. (NN)**、**REALA ACE (RA)** | Liveview / 直出 / 机内 RAW / 胶片包围全支持；20 个官方风 GVFF 矢量图标 + 简体中文标题与简介 + 官方 EXIF `0x1401` (`0x800..0xB00`) |
| **22 款胶片实验配置** | 独立新增 **FORTE CHROME (FC)** 和 **PORTRA 400 (P4)** | 照片 Q 菜单与三组胶片包围各有 22 项。模式映射、成像参数和 RAW 冲图转换已通过离线 ARM 验证，真机和直出色彩待测 |
| **Stage C：色彩效果 × 彩色铬蓝** | **Color Chrome Effect（色彩效果：关 / 弱 / 强）** × **Color Chrome FX Blue（彩色铬蓝：关 / 弱 / 强）** | 取景与直出应用矩阵和曲线增量。黑白与 ACROS 跳过两种效果，CLASSIC CHROME 与 PRO Neg. Hi 跳过彩色铬蓝。两项设置均接入图像质量菜单和 C1–C7，支持独立保存与复位 |
| **Stage A：0.5 档高光 / 阴影** | `-2 ~ +4` 共 **13 档**（新增 `+3.5 / +2.5 / +1.5 / +0.5 / -0.5 / -1.5`） | 22 档发布包在图像质量菜单和 C1–C7 使用半档，Q 拨轮使用整数档。半档插值参与取景、直出和机内 RAW 冲图，写入 EXIF `0x1040/0x1041`，并与视频档位隔离 |
| **Stage B：双优先自动白平衡** | 新增 **自动 (白色优先 WA)** 与 **自动 (氛围优先 AA)** | 100% 保留单机出厂 EEPROM 白平衡校准；Liveview / S1 半按锁定 / 直出 / RAF 同步生效；日光/阴天自动直通原厂，仅暖光区平滑介入（G 通道守恒防偏绿/品红）；支持叠加原厂 WB R/B 偏移微调网格；4 个 `80×48` & `36×36` 矢量图标 + 5 处 WB 菜单 + 官方 EXIF `0x1002` (`0x0001/0x0002`) |
| **全参数 JSON 微调** | 所有自定义胶片色调、彩色铬蓝力度、WA/AA 暖光拐点与强度均暴露在 `xh1_ultimate_config.json` | 改完 JSON 一条命令 1 秒重编，无需懂汇编即可按个人审美调出专属直出配方 |

### 新增矢量图标预览（离线 GVFF 渲染）

![20 档基线的 GVFF 图标预览](docs/icons_preview.png)

## 胶片滤镜的原理

22 档包含原厂 16 款和独立新增的 6 款。选中新增胶片后，固件按模式编号读取对应的矩阵和曲线，交给 X-H1 原有的成像管线，用于实时取景、直出 JPEG 和机内 RAW 冲图。[模式映射](patch_xh1_film_suite.py#L929) · [参数接入](patch_xh1_ultimate.py#L1840)

- **3×3 色彩矩阵（`matrix_q10`）** 用 9 个系数重新混合红、绿、蓝通道，改变色相和饱和度。系数采用 Q10 定点格式，`1024` 代表 `1.0`。
- **RGB 三通道曲线（`curves_rgb`）** 为每个通道保存 28 个控制点，可分别调整暗部、中间调和高光的反差与色彩倾向。

构建脚本把这两组参数写入 SD 启动镜像 `ffboot.bin`。22 档配置中的 `films` 保存 NC、EB、NN、RA，`extra_films` 保存 FC、P4。修改参数后需要重新构建镜像。[22 档调色配置](xh1_ultimate_22_experimental.json)

### 六款新增胶片的参数来源

- **Classic Neg.** 采用 GFX 50S 4.52 固件中的三条原厂 `SUPERIA` 曲线，搭配项目为 X-H1 配置的色彩矩阵。[曲线提取](patch_xh1_film_suite.py#L395)
- **ETERNA Bleach Bypass、Nostalgic Neg.、REALA ACE** 以 X-H1 原有胶片曲线为基础，混合曲线并调整各通道的阶调，同时为每款配置独立矩阵，近似目标风格。[基线调色](patch_xh1_film_suite.py#L163)
- **FORTE CHROME** 从两组 X-T6 的 PROVIA / FORTE CHROME 同场景实拍拟合。两组交叉留样的平均 ΔE00 为 2.41 和 4.66，其中一组的部分高饱和颜色偏差较大。[CameraLabs 实拍对照](https://www.cameralabs.com/fujifilm-x-t6-review/)
- **PORTRA 400** 在电脑上采样 Andrea Volpato 的 Spektrafilm Kodak Portra 400 负片和 Kodak Portra Endura 相纸模型，再从模拟结果拟合机内矩阵和曲线。独立 RGB 样本的平均 ΔE00 为 3.59。衍生参数按 CC BY-SA 4.0 提供。[模型来源](https://github.com/andreavolpato/spektrafilm/tree/3bb2c2d2801ff68b92019cf1dbcbb133d60832bc) · [许可](docs/spektrafilm/SPEKTRAFILM_LICENSE.txt) · [衍生变更](docs/spektrafilm/CHANGELOG.txt)

上述色差来自电脑端拟合验证，X-H1 直出色彩待实拍确认。FORTE CHROME 和 PORTRA 400 的菜单值分别为 25 和 26，MakerNote FilmMode 使用实验编号 `0xF100` 和 `0xF200`。

---

## 仓库结构

```text
xh1_ultimate/
├── patch_xh1_ultimate.py        # 终极全能构建脚本（Base 20胶片 + Stage C + Stage A + Stage B）
├── patch_xh1_film_suite.py      # 独立 20 胶片基线与 OpenVG GVFF / ARMv7 公共库
├── extract_film_profiles.py     # 富士官方固件胶片曲线/矩阵提取辅助脚本
├── xh1_ultimate_config.json     # 全参数可微调默认配置（胶片 / 色彩效果与铬蓝 / WA 与 AA）
├── xh1_ultimate_22_experimental.json  # 含 FORTE CHROME 与 PORTRA 400 的实验配置
├── tools/
│   └── fw_tools.py              # 轻量 ARMv7 反汇编辅助工具
├── scripts/
│   ├── verify_extra_films.py    # 离线执行新胶片的 ARM 逻辑
│   └── verify_ultimate_all.py   # 全维度离线验收脚本（反汇编、白点守恒、色温仿真、图标往返、JSON 回环）
├── docs/
│   ├── icons_preview.png        # 矢量图标渲染预览图
│   └── spektrafilm/             # PORTRA 400 衍生参数的许可及变更
├── CHANGELOG.md                 # 简洁更新日志
└── JOURNEY.md                   # 完整逆向、排雷与开发心路历程
```

---

## SD 卡使用教程

### 方式一　直接使用发布包

1. 下载并解压 v1.1.2 SD 固件包，取出 `ffsys.bin` 和 `ffboot.bin`。压缩包中的 `SHA256SUMS.txt` 可用于核对文件。[下载 SD 固件包](https://github.com/cescqh-cloud/xh1_ultimate/releases/download/v1.1.2/X-H1_2.15_Ultimate_22Film_v1.1.2_SD_Test.zip)
2. 准备一张 **FAT32、MBR** 的测试 SD 卡。若需格式化，先备份卡里的照片和其他文件。已有能用 FujiMod 启动的测试卡可直接复用。
3. 把两份 `.bin` 文件一起复制到 SD 卡最外层，再按下面的机身步骤开机。若只收到单独的 `ffboot.bin`，先按方式二的第 2 步生成同机型 2.15 的 `ffsys.bin`。

### 方式二　自己生成

1. 安装 **Python 3.10 或更新版本**，解压构建工具包，进入含 `build_sd.py` 的目录。[下载构建工具](https://github.com/cescqh-cloud/xh1_ultimate/releases/download/v1.1.2/X-H1_2.15_Ultimate_22Film_v1.1.2_Builder.zip)
2. 取得 X-H1 2.15 官方固件 `FWUP0015.DAT`，在 FujiMod Recovery 中选择该文件。把页面生成的原版 `ffsys.bin` 和 `ffboot.bin` 下载到电脑上的同一目录，例如 `stock_sd`。完成这一步即可开始构建。[X-H1 2.15 固件](https://www.fujifilm-x.com/global/support/download/firmware/cameras/x-h1/) · [FujiMod Recovery](https://fujimod.com/recovery/)
3. 下载 **GFX 50S 4.52** 的 `GXUP0001.DAT`，放到 `build_sd.py` 同一目录供脚本提取色彩资源。[GFX 50S 4.52 固件](https://www.fujifilm-x.com/global/support/download/firmware/cameras/gfx-50s/)
4. 执行下方命令。如果输入文件保存在其他位置，将参数换成对应路径。`sd_build` 是新建的输出目录。

```sh
python build_sd.py --stock-sd "stock_sd" --gfx-dat "GXUP0001.DAT" --out "sd_build"
```

把 `sd_build` 中的 `ffsys.bin` 和 `ffboot.bin` 一起复制到 FAT32 测试卡最外层。原版文件的校验值和详细构建参数见 [构建指南](BUILD.md)。

### 从测试卡启动和返回原厂

1. 相机关机，拔掉 USB 连接线，插入测试 SD 卡。卡根目录应能直接看到 `ffsys.bin` 和 `ffboot.bin`。
2. **按住后指令拨盘和机顶副 LCD 显示屏背光按钮，同时将电源开关拨到 ON**。后指令拨盘需要往里按下。[FujiMod 的 X-H1 启动按键](https://github.com/justjake/fujimod/blob/f10731754c03ee7ddfe2aa751c7b8d1907c86b92/catalog/bodies/xh1/controls.json)
3. 进入照片取景后，打开 **MENU/OK → 图像质量设置 → 胶片模拟**。看到 REALA ACE、FORTE CHROME 和 PORTRA 400，即可确认已从测试卡启动。
4. 要回到机身原厂固件，正常关机后取出测试卡，再正常开机。完整关机后若要再次使用增强版，重新按第 2 步从卡启动。

### 机内功能位置

- **胶片模拟**可从照片 Q 菜单或图像质量菜单选择。v1.1.2 能识别旧版 C1–C7 中保存的 RA。
- **半档高光、阴影**在图像质量菜单和 C1–C7 中调整。打开 Q 时，已选半档显示为靠近零的整数图标，实际拍摄继续使用半档。用 Q 拨轮改档会选中整数档。高光或阴影不可选时，检查「D范围优先级」是否为「关」。[X-H1 图像质量菜单](https://fujifilm-dsc.com/zhs/manual/x-h1/menu_shooting/image_quality_setting/index.html)
- **30 秒熄屏待机**用于普通照片模式。可将「电源管理 → 自动关机」设为「关」测试待机，熄屏后半按快门唤醒。[X-H1 电源管理](https://fujifilm-dsc.com/en/manual/x-h1/menu_setup/power_management/index.html)
- **彩色铬蓝**对 CLASSIC CHROME（CC）和 PRO Neg. Hi（NH）的强、弱档均按关闭处理。

本版通过了离线 ARM 回归。Q 菜单的真机显示、实际直出和待机唤醒待实机复测。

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
  --tone-main-menu-only --standby-seconds 30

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
- `stage_b`：调整 `onset_ratio_q8`（暖光启动色温阈值）、`slope_q8`（暖光爬升斜率）及 `wa_r_delta_q10 / wa_b_delta_q10 / aa_r_delta_q10 / aa_b_delta_q10`（白色优先 / 氛围优先满档力度）。

实验版编辑 [xh1_ultimate_22_experimental.json](xh1_ultimate_22_experimental.json) 的 `extra_films.FC` 和 `extra_films.P4`，修改后用对应构建命令重编。

### 运行离线验收

```bash
python scripts/verify_ultimate_all.py \
  --orig path/to/orig_ffboot.bin \
  --out sd_ultimate_22/ffboot.bin \
  --gfx-dat path/to/GXUP0001.DAT \
  --config xh1_ultimate_22_experimental.json \
  --tone-main-menu-only --standby-seconds 30

python -m pip install unicorn
python scripts/verify_extra_films.py \
  --out sd_ultimate_22/ffboot.bin \
  --config xh1_ultimate_22_experimental.json
python scripts/verify_main_tone.py --orig path/to/orig_ffboot.bin --out sd_ultimate_22/ffboot.bin
python scripts/verify_shooting_standby.py sd_ultimate_22/ffboot.bin --seconds 30
```

基础验收会重新构建镜像并比对 SHA-256。22 档发布包的离线检查覆盖 34 个扩展 GVFF 图标、Q 菜单的 RA 和 ACROS、旧版 RA 预设、CC 和 NH 的彩色铬蓝保护、FC 和 P4 的成像参数，以及半档和待机。20 档也可用基础验收脚本，传入对应镜像和配置。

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

## 免责声明
本项目仅用于个人摄影设备的技术学习与研究。尽管采用纯内存 SD 卡双启动并经过全量静态与仿真验收，但修改相机固件运行逻辑仍存在未知风险，使用本项目即代表你自行承担相关责任。请确保电量充足并始终保留原厂备份。
