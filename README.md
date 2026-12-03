# Fujifilm X-H1 (Ver. 2.15) Ultimate 增强固件

> 给第三代旗舰 **Fujifilm X-H1（X-Processor Pro / Ver. 2.15）** 带来新一代富士机身核心直出体验：  
> **20 款独立胶片模拟 + 3×3 正交色彩效果/彩色铬蓝 + 全胶片 0.5 档高光/阴影 + 双优先自动白平衡 (WA/AA)**。  
> **纯内存 SD 卡双启动（仅替换 `ffboot.bin`）** —— 零刷机、零覆盖原厂 16 款胶片、拔卡或常规开机即回原厂 2.15。

---

## 核心特性总览

| 模块 | 核心功能 | 覆盖范围与细节 |
| --- | --- | --- |
| **Base：20 款独立胶片模拟** | 保留全部原厂 16 款，独立新增 **Classic Neg. (NC)**、**ETERNA Bleach Bypass (EB)**、**Nostalgic Neg. (NN)**、**REALA ACE (RA)** | Liveview / 直出 / 机内 RAW / 胶片包围全支持；20 个官方风 GVFF 矢量图标 + 简体中文标题与简介 + 官方 EXIF `0x1401` (`0x800..0xB00`) |
| **Stage C：色彩效果 × 彩色铬蓝** | **Color Chrome Effect（色彩效果：关 / 弱 / 强）** × **Color Chrome FX Blue（彩色铬蓝：关 / 弱 / 强）** 3×3 正交实时硬件 ISP | Liveview + 直出同步生效，黑白 / ACROS 自动跳过；白点严格守恒 3×3 矩阵增量（灰卡 `0.0000` 零偏色）；接入 IQ 主菜单与 C1–C7 编辑菜单，独立 NVRAM 持久化与复位归零 |
| **Stage A：0.5 档高光 / 阴影** | `-2 ~ +4` 共 **13 档**（新增 `+3.5 / +2.5 / +1.5 / +0.5 / -0.5 / -1.5`） | 实时 50/50 混合相邻原厂 22 点曲线，自动覆盖全部 20 款胶片（Liveview / 直出 / 机内 RAW）；6 个 `80×48` Q 菜单矢量数字图标；隔离视频模式（`0x285/0x287` 不动）；官方 EXIF `0x1040/0x1041` (`±8`) |
| **Stage B：双优先自动白平衡** | 新增 **自动 (白色优先 WA)** 与 **自动 (氛围优先 AA)** | 100% 保留单机出厂 EEPROM 白平衡校准；Liveview / S1 半按锁定 / 直出 / RAF 同步生效；日光/阴天自动直通原厂，仅暖光区平滑介入（G 通道守恒防偏绿/品红）；支持叠加原厂 WB R/B 偏移微调网格；4 个 `80×48` & `36×36` 矢量图标 + 5 处 WB 菜单 + 官方 EXIF `0x1002` (`0x0001/0x0002`) |
| **全参数 JSON 微调** | 所有自定义胶片色调、彩色铬蓝力度、WA/AA 暖光拐点与强度均暴露在 `xh1_ultimate_config.json` | 改完 JSON 一条命令 1 秒重编，无需懂汇编即可按个人审美调出专属直出配方 |

### 新增矢量图标预览（离线 GVFF 渲染）

![GVFF Vector Icons Preview](docs/icons_preview.png)

---

## 仓库结构

```text
xh1_ultimate/
├── patch_xh1_ultimate.py        # 终极全能构建脚本（Base 20胶片 + Stage C + Stage A + Stage B）
├── patch_xh1_film_suite.py      # 独立 20 胶片基线与 OpenVG GVFF / ARMv7 公共库
├── extract_film_profiles.py     # 富士官方固件胶片曲线/矩阵提取辅助脚本
├── xh1_ultimate_config.json     # 全参数可微调默认配置（胶片 / 色彩效果与铬蓝 / WA 与 AA）
├── tools/
│   └── fw_tools.py              # 轻量 ARMv7 反汇编辅助工具
├── scripts/
│   └── verify_ultimate_all.py   # 全维度离线验收脚本（反汇编、白点守恒、色温仿真、图标往返、JSON 回环）
├── docs/
│   └── icons_preview.png        # 矢量图标渲染预览图
├── CHANGELOG.md                 # 简洁更新日志
└── JOURNEY.md                   # 完整逆向、排雷与开发心路历程
```

> **版权声明**：本仓库**不包含也不分发任何 Fujifilm 原厂固件二进制文件**（如 `FWUP0015.DAT`、`GXUP0001.DAT`、`ffsys.bin`、`ffboot.bin`）。所有固件素材需由使用者自行从 Fujifilm 官网及合法双启动工具获取后在本地生成。

---

## 快速构建与使用指南

### 1. 环境准备
- Python **3.10+**（仅使用标准库，零第三方依赖即可构建；运行验证脚本也仅需标准库）。
- 准备两份富士官方文件放在工作目录（不提交到 Git）：
  1. **原版 X-H1 Ver. 2.15 `ffboot.bin`**（通过 FujiMod 双启动工具链从官方 `FWUP0015.DAT` 解出，大小 `51,232,768 B`）。
  2. **官方 GFX 50S Ver. 4.52 `GXUP0001.DAT`**（用于合法提取原生 Classic Neg. 曲线与 5 个官方 GVFF 图标容器模板）。

### 2. 一键构建全能版 `ffboot.bin`

```bash
# 默认构建（简体中文菜单 + 导出默认可调参 JSON）
python patch_xh1_ultimate.py path/to/orig_ffboot.bin \
  -o sd_ultimate/ffboot.bin \
  --gfx-dat path/to/GXUP0001.DAT \
  --export-json xh1_ultimate_config.json

# 如需英文菜单
python patch_xh1_ultimate.py path/to/orig_ffboot.bin \
  -o sd_ultimate/ffboot.bin \
  --gfx-dat path/to/GXUP0001.DAT --en
```

### 3. 自定义色彩 / 彩色铬蓝 / WA-AA 参数微调

编辑 [xh1_ultimate_config.json](xh1_ultimate_config.json)：
- `films.{NC,EB,NN,RA}`：调整 3×3 Q10 色彩矩阵与 28 点 RGB 阶调曲线；
- `stage_c.{cce,ccfxb}`：调整色彩效果与彩色铬蓝的强/弱矩阵增量（程序会自动强校验每行之和 = 0，确保白点严格守恒不偏色）；
- `stage_b`：调整 `onset_ratio_q8`（暖光启动色温阈值）、`slope_q8`（暖光爬升斜率）及 `wa_r_delta_q10 / wa_b_delta_q10 / aa_r_delta_q10 / aa_b_delta_q10`（白色优先 / 氛围优先满档力度）。

改完后重新编译：

```bash
python patch_xh1_ultimate.py path/to/orig_ffboot.bin \
  -o sd_ultimate/ffboot.bin \
  --gfx-dat path/to/GXUP0001.DAT \
  --config-json xh1_ultimate_config.json
```

### 4. 运行离线全维度验收

```bash
python scripts/verify_ultimate_all.py \
  --orig path/to/orig_ffboot.bin \
  --out sd_ultimate/ffboot.bin \
  --gfx-dat path/to/GXUP0001.DAT \
  --config xh1_ultimate_config.json
```

### 5. SD 卡双启动部署与回退
1. 使用 [FujiMod Recovery](https://fujimod.com/recovery/) 方案准备双启动 SD 卡（根目录含 `ffsys.bin` + `ffboot.bin`）。
2. 将构建好的 `sd_ultimate/ffboot.bin` 复制到 SD 卡根目录覆盖 `ffboot.bin`（**保留 `ffsys.bin`，严禁将任何修改版固件打包为 `.DAT` 刷入机身 NAND**）。
3. 按双启动方式开机即可体验；需要回到原厂 2.15 时直接常规开机或拔卡即可。所有新增 NVRAM 字段（`Main +0xF20/+0xF21`、`C1–C7 +0x80/+0x81`）与编码（半档 `9..14`、WA/AA `12..13`）均设计为**原厂固件向后安全兼容/零污染回退**。

---

## 致谢与原有引用项目

本项目的诞生离不开富士开源社区各位先行者的卓越探索与无私分享，在此郑重标注并致敬以下原有项目：

- **[Yiliiiiiiii/fujifilm-xt3-r6-firmware](https://github.com/Yiliiiiiiii/fujifilm-xt3-r6-firmware)**  
  本项目 Stage C / Stage A / Stage B 的直接灵感与功能标杆（3×3 正交 Color Chrome Effect × Color Chrome FX Blue、全胶片 0.5 档高光/阴影及矢量数字图标、保留出厂单机校准的双优先 AWB WA/AA、C1–C7 持久化与官方 EXIF 兼容架构）。
- **[justjake/fujimod](https://github.com/justjake/fujimod)** & **[FujiMod Recovery](https://fujimod.com/recovery/)**  
  提供了关键的 `ffsys.bin` + `ffboot.bin` 纯内存 SD 卡双启动引导方案，让整个逆向与迭代过程得以在“零刷机、零变砖风险”的前提下安全开展。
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
