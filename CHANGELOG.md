# 更新日志 (Changelog)

> 致敬并基于 [Yiliiiiiiii/fujifilm-xt3-r6-firmware](https://github.com/Yiliiiiiiii/fujifilm-xt3-r6-firmware) 的功能蓝图，针对 **Fujifilm X-H1（Ver. 2.15 / X-Processor Pro）** 独立逆向移植与重构。  
> 纯内存 SD 卡双启动（仅替换 `ffboot.bin`），零刷机、零覆盖原厂 16 款胶片、拔卡秒回原厂。

---

## v1.1.1 — 22 胶片与拍摄待机

- 针对 Q 菜单调整高光、阴影时的卡死报告，发布构建在 Q 菜单采用原厂整数档。图像质量菜单和 C1–C7 仍可保存、应用全部半档。
- 普通照片模式提供 30 秒熄屏待机，半按快门恢复取景。
- `build_sd.py` 从本地原厂输入生成 22 档 SD 启动文件与 SHA-256 校验清单，包含 FORTE CHROME 和 PORTRA 400。
- 半档取景、静态曲线、EXIF、自定义设置、Q 拨轮和待机调度已通过离线 ARM 验证。Q 卡死和待机唤醒仍待真机复测。

## v1.0.0 — Ultimate 全能版（20 胶片 + 阶段 C + 阶段 A + 阶段 B）

### 新增功能

1. **Base：独立新增 4 款胶片模拟（共 20 款，0 覆盖原厂）**
   - 新增 **Classic Neg. (NC)**、**ETERNA Bleach Bypass (EB)**、**Nostalgic Neg. (NN)**、**REALA ACE (RA)**。
   - 补齐 20 个官方风 GVFF 矢量图标（`0xFF000BBC..0xFF000BCF`）、简体中文名称与简介，支持 Liveview / 直出 / 机内 RAW / 胶片包围及官方 EXIF `0x1401` (`0x800..0xB00`)。

2. **Stage C：Color Chrome Effect（色彩效果）× Color Chrome FX Blue（彩色铬蓝）**
   - 双开关 **关 / 弱 / 强** 组成 **3×3 正交实时硬件 ISP**（Liveview 与静态直出同步，黑白/ACROS 自动保护跳过）。
   - 采用白点守恒 3×3 Q10 矩阵增量 + 28 点阶调深度曲线，9 种组合中性灰精确 `0.0000` 零色偏。
   - 原生接入 IQ 主菜单与 C1–C7 编辑保存菜单（紧邻颗粒效果下方），独立 NVRAM（Main `+0xF20/+0xF21`、C1–C7 `+0x80/+0x81`），支持 C1–C7 保存/切换与菜单复位一键归零。

3. **Stage A：全胶片 0.5 档高光 / 阴影（−2 ~ +4 共 13 档）**
   - 新增 `+3.5 / +2.5 / +1.5 / +0.5 / -0.5 / -1.5` 共 6 个半档，通过 `0x01751164` 单一核心钩子实时 50/50 混合相邻原厂 22 点曲线，自动覆盖全部 20 款胶片（Liveview / 直出 / 机内 RAW 同步）。
   - 配套 6 个 `80×48` 官方风 Q 菜单矢量数字图标（`0xFF000BD0..0xFF000BD5`），扩容全部 8 个静态菜单节点（严格隔离视频模式 `0x285/0x287`），支持 C1–C7 与官方 EXIF `0x1040 / 0x1041` (`±8`)。

4. **Stage B：双优先自动白平衡（白色优先 WA / 氛围优先 AA）**
   - 新增 **自动 (白色优先 WA)** 与 **自动 (氛围优先 AA)**，挂接全机唯一 AWB 输出出口 `0x01762FEC`，100% 保留单机出厂 EEPROM 白平衡校准，Liveview / S1 半按锁定 / 直出 / RAF 同步生效。
   - 仅在暖光区平滑介入（日光/阴天自动直通原厂、G 通道严格守恒 `302` 防偏绿/品红，无 IIR 闭环漂移），完整保留原厂 WB R/B 偏移微调网格。
   - 配套 4 个官方风矢量图标（`80×48` Q 菜单大图标 + `36×36` 菜单/Fn 小图标，`0xFF000BD6..0xFF000BD9`）与简体中文说明，接入全部 5 个 WB 菜单，支持 C1–C7 与官方 EXIF `0x1002` (`0x0001 / 0x0002`)。

5. **全参数 JSON 可微调与离线全量验证**
   - 全部 4 款新胶片、Stage C 矩阵/曲线、Stage B 色温拐点与强度均开放至 `xh1_ultimate_config.json`，支持 `--config-json` 一键重编并内置 `scripts/verify_ultimate_all.py` 全量验收。

---

## 历史里程碑
- **v0.3 (Stage C + Stage A)**：完成五大黄金空洞盘点、3×3 正交彩色铬蓝、全胶片 0.5 档高光阴影及 Q 菜单矢量数字图标。
- **v0.2 (Film Suite 20)**：从替换式 POC 升级为 0 覆盖独立新增 4 款胶片模拟，攻克 OpenVG GVFF 双绕向防堵洞与富士内置 `MSG_EXT` 简体中文编码。
- **v0.1 (NC POC)**：基于 `ffsys.bin + ffboot.bin` 纯内存双启动在 X-H1 2.15 上首次点亮来自 GFX 50S 的 Classic Neg. 实时取景与直出。
