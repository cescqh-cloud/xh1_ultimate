# 更新日志 (Changelog)

> 致敬并基于 [Yiliiiiiiii/fujifilm-xt3-r6-firmware](https://github.com/Yiliiiiiiii/fujifilm-xt3-r6-firmware) 的功能蓝图，针对 **Fujifilm X-H1（Ver. 2.15 / X-Processor Pro）** 独立逆向移植与重构。  
> 通过 SD 卡启动，保留原厂 16 款胶片。请配套使用同一包内的 `ffboot.bin` 和 `ffsys.bin`。正常关机、取卡后可常规启动，拍摄设置可能保留。

---

## Unreleased — Stage S3T 开放主题（`.xh1theme`）— 离线通过，真机待测，**不发布**

> 本条目**没有发布包，也没有下载链接**。真机验收完成前不发布任何开放主题固件或 APK。

- **`.xh1theme` v1 格式（frozen）**：确定性 ZIP（STORED、固定时间戳 2026-01-01、`external_attr 0x01A40000`、
  固定条目顺序）+ canonical JSON manifest + SHA256SUMS；128×128 / 1bpp / MSB-first 整屏位图；
  `exposure_bar=true` 时 `x=0..127, y=84..114` 保留区在**写出端与解析端各独立校验一次**。
  权威实现 `tools/open_theme_format.py`，编译 / 校验工具 `tools/compile_open_theme.py`
  （`build` / `lint` / `inspect` / `preview`），单测 `tools/test_open_theme_format.py`（6/6 OK）。
- **构建时资源导入**：`patch_xh1_open_theme.py` + `patch_xh1_ultimate.py` 的
  `--experimental-open-theme` / `--theme-package`。自定义 glyph 起址 `0x212`；
  内置与自定义解压缓存使用不同 tag 命名空间（`slot+1` vs `0x10000000` 或上 `slot+1`），
  避免相同 slot 造成缓存串图。**不新增菜单项 / NVRAM 字节**，复用 S3 的「复古胶卷肩屏」开关；
  未映射 MODE 回退内置复古标签，开关关闭或非静态拍照一律走原厂路径。
- **洞区预算**：`scripts/audit_theme_caves.py` → `pass: true`；`Entry2` 是唯一瓶颈
  （每资源 `4 B 指针 + LZ77 流`）：本包实际余 10,664 B，典型 22 资源余 5,036 B，
  **最坏（全部不可压缩）只能装 5 个资源**；`SEG0_CODE` 余 372 B（快启 Stage-B LZ 红线前）、
  `SEG1_HEAD` 余 476 B、`SEG1_RO` 余 492 B；越界时分配器直接报错而不是写出越界镜像。
- **离线验证**：`scripts/verify_open_theme.py` → 22 档 **1,336 项通过 / 0 失败**，
  20 档 **1,328 项通过 / 0 失败**（含 20 档边界）；**7/7 突变被拒绝**（主题 LZ 流损坏、
  内置 MODE 误绑主题、tag 命名空间塌缩、描述符宽度损坏、回退分支破坏 `r2`、高度回滚越界、
  快启 Stage-B 空洞污染）；`verify_ultimate_all.py` 8/8 PASS；`build_fastboot.py` 192 KiB
  五段 LZ77 回环通过；关闭新 flag 时与同配置构建**逐字节一致**。
- **Link 联动**：Android 端 `Ultimate Link` Display Studio 离线导出同格式主题包
  （只写本地文件，不连相机、不上传、不写机身、不触碰 PTP 只读白名单）。
  Kotlin 端解析固件 golden 包后原样重写**逐字节一致**；`:app:testDebugUnitTest` 39 项全绿、
  `:app:assembleDebug` 成功。**Studio 界面与导出包均未在真机验证。**
- **后续方向结论（本轮不实现）**：SD 卡动态主题加载 **NO GO**；PTP/MTP 主题同步 **NO GO**；
  关机常驻 / 休眠显示 **BLOCKED**；HDR / 堆栈 / 无线传输进度联动 **BLOCKED**；
  新增第二个菜单项 / NVRAM 字节 **NO GO**。
- [格式规范](docs/research/top-lcd-classic/OPEN_THEME_FORMAT.md) ·
  [真机清单](docs/research/top-lcd-classic/HARDWARE_CHECKLIST_OPEN_THEME.md) ·
  [研究记录](docs/research/top-lcd-classic/README.md#七stage-s3t开放主题构建时资源导入)

## v1.1.6-beta.3 · 29 款影像增强测试版（2026-12-12）

- 理光黑白跳过彩色矩阵和独立蓝通道曲线，保留三通道一致的色彩效果阶调调整。
- WA / AA 在 P/S/A/M 下按绿色增益归一化。有效记录存在时，半按和全按共用取景的额外补偿强度。松开或熄屏后清除记录。保留原厂测量和校准。
- 沿用 29 款 Beta 2 的独立 EB、PF、RA、翼形 H、复古肩屏、半档与手柄快启。未修改 HN 参数或追焦算法。
- 增加 `--imaging-test` 与 `scripts/verify_imaging29.py`。261 组对比只有理光黑白的 8 组发生矩阵或曲线变化。通过 576 组增益输入测试，仍待真机验证。
- [下载和回退](docs/releases/v1.1.6-beta.3.md) · [算法与验证](IMAGING_TEST.md) · [复现构建](BUILD.md#构建-29-款发布包)

## v1.1.6-beta.2 · 29 款胶片与 VPB-XH1 快启适配（2026-12-12）

- 在[社区理光 27 款配置](docs/research/community-27-film-v116/README_改动说明.md)上新增 HASSELBLAD 日光实验档。修订后的快启和完整包都保留 22 款版的 EB（MODE 20），理光正片 PF 使用独立的 MODE 31。若从 27 或 28 款版升级，原来保存为 PF 的档位会显示为 EB，请重新选择并保存 PF。
- 菜单、Q 格和拍摄页采用翼形 H。复古肩屏增加 HN 日光封面，保留全部 29 款的实时快门、光圈和 ISO 显示。
- WA / AA 取景初始化、刷新和静态输出共用暖光补偿，减少半按时因计算路径不同引起的色偏。
- 移植 [dengjunhao303-dotcom 的 PR #2](https://github.com/cescqh-cloud/xh1_ultimate/pull/2)。裸机与 VPB-XH1 共用快启包。完整包保留原加载流程。合并版已通过离线检查，真机待测。
- [下载与回退](docs/releases/v1.1.6-beta.2.md) · [图标、肩屏与验证记录](docs/research/v1.1.6-beta.2/README.md) · [日光对照方法](docs/research/hn-daylight-test.md)

## v1.1.6 测试版 (`v1.1.6-beta.1`) — 复古胶卷数据背肩屏（实时光圈/快门/ISO + 菜单开关）

- **Stage S3 复古胶卷肩屏实时曝光三要素**：保留全 22 款原创复古胶卷盒视觉辨识度，底部 `y = 84..114` 升级为三栏复古数据背 **`SHUTTER | F-STOP | ISO`**，实时接入原厂 `0x026A6BE0(2/3/4)`（自动补 `1/`、还原超长曝光 `2'00"`、`BULB`、光圈 `F` 前缀与手动镜 `F---`、`AUTO ISO` 等），经原厂双缓冲差分实现静止 0 刷新、变化无闪烁重绘。
- **机身原生独立开关**：在 `MENU → 设置 → 屏幕设置` 最底端（紧邻「副显示屏背景色」下方）新增 **「复古胶卷肩屏」（开 / 关）**，使用四重零占用 `item_id = 0x030` 与 Main NVRAM `+0x0F22`（不进 C1–C7，ROM 复位默认 `0=开`），关闭立即切回 100% 原厂专业参数肩屏，拔卡回原厂 2.15 零污染。
- **快启与离线验证**：192 KiB LZ77 秒开机快启包（`196,608 B`，5 段回环通过）；Unicorn ARMv7 全链路 9,219 项仿真 + 23/23 突变拒绝 + `verify_ultimate_all.py` 8/8 通过；关闭 `--experimental-classic-lcd` 时与 v1.1.5 基线逐字节一致。[发布说明](docs/releases/v1.1.6-beta.1.md) · [研究与预览](docs/research/top-lcd-classic/README.md)

## v1.1.5 — 高光阴影修复、Q 菜单原厂字体半档、视频胶片与 184 KiB 秒开机

- 修复调节高光/阴影卡死：半档编号从 `9..14` 改为 `11..16`，避开原厂保留值 `9=BACKUP_GET` / `10=PREV_GET` 触发的 `AUTOSET` 断言。
- 修复半档显示成 `+4`：菜单宽栏文字 `w2` 原来固定写成 `0x0611` / `0x061F`（都是 `+4`），现在与 `w1` 一致。
- Q 菜单恢复完整 13 档 0.5 档，并重写 6 个半档图标为 **富士原生矢量字体（取自 X-H1 2.15 + GFX 50S 4.52）+ 右半栏精准对齐**，彻底消除与左侧 `H Tone`/`S Tone` 徽标重叠；`build_sd.py` 保留 `--tone-main-menu-only` 可选参数。
- 优化 `GVFF` 与 `Entry2` 空间布局（6 个半档图标存入 `GVFF` 尾洞，两张 Q 菜单表存入 `Entry2` 前置空隙），将 `Entry2` 尾址严格锁定在 `0x0078A3E7` 安全线内，彻底解决早期快启版开启 Q 菜单半档后黑屏不开机的问题。
- 5 个视频胶片菜单开放 NC / EB / NN / RA / FC / P4 全部 6 款新增胶片。
- 新增 `build_fastboot.py`（支持极简 LZ77 压缩流）：生成经真机实测秒开机通过的 **184 KiB** 快启包，固件本体从机身内置 Flash 只读加载，再用四级内存热补丁写入差分，不写入机身 Flash；带双锚点校验，非 2.15 自动回退。
- 同步更新验证脚本中的半档编号与视频菜单断言。[发布说明](docs/releases/v1.1.5.md)

## v1.1.4 — 照片肩屏胶片标识与逐档帮助

- 在 P/S/A/M 的原厂肩屏胶片图标位补齐 NC / EB / NN / RA；22 档另有 FC / P4。复用固定 32×26 单色资源和刷新队列，原厂 16 款、未知回退和录像行为保留。
- 区分实时 UI、肩屏缓存和保存值；仅在肩屏显示层处理新增款，未修改全局设置读取、缓存生产者或成像。原厂 ACROS 红为 MODE/BKUP 15、UI 18；RA 为 22、UI 27。
- 修复图像质量菜单和 C1–C7 编辑页的彩色铬蓝/色彩效果三档帮助重复。强档保留配置文案，弱/关分别补说明，档位值不变。
- 新增 `--experimental-top-lcd-film` 与 `--distinct-effect-help`，均默认关闭；关闭时同配置的 20/22 档镜像与旧构建逐字节相同。正式发布仅保留一个启用两项功能的 SD 固件包；单项开关供源码构建验证。
- 原生 ARM 回归 20 组通过，20/22 肩屏检查分别为 10,514 / 11,246 项，另用六类损坏突变验证测试器能拒绝错误；补充字模图片、曲线图片、一页真机清单、源码和研究记录，均保留在仓库。
- 只读核对当前 FAT32 卡：两个启动文件均连续；电脑请求粒度影响吞吐。复核 X-T3/FujiMod 快启实现，但本版没有 X-H1 启动提速补丁。
- C 槽编号未加入肩屏；WA/AA 条件成像旁路、当前效果设置的完整重启恢复仍未修复。所有新增显示与物理启动、待机、保存仍需真机复测。[发布说明](docs/releases/v1.1.4.md) · [研究与图片](docs/research/v1.1.4/README.md)

## v1.1.3 — 启动读取、待机与 C1–C7 测试版

- 恢复原厂设置读取入口，移除 v1.1.2 的 `patch_legacy_reala_reads`。该钩子使 seg0 所有设置读取依赖 seg1，并将原厂 ACROS 子项的 BKUP 16 错改为 27。旧 RA 的保存值始终为 BKUP 22，新转换表可直接显示为 UI 27。v1.1.4 进一步核对 raw 15/16 分别为红/黄滤镜。
- 修复原厂先重置计时器、后进入拍摄状态时遗漏 30 秒待机登记的问题。保留快门唤醒，后台事件不会抢占已投递的熄屏事件。
- 将 C1–C7 的 CCE/彩色铬蓝从名称范围内的 `+0x80/+0x81` 移至 `+0x94/+0x95`。补齐原厂核心复制函数中的两项保存、载入、重设操作；当前结构长度扩至 `0x96`，旧版本项保留 `0x94`，覆盖正常启动恢复及旧版迁移。
- 22 档配置内置七组默认配方：PROVIA、ASTIA、NC、NN、Classic Chrome、P4、ACROS。在机内对对应 C 组执行「重设所有」载入；后续手动保存可跨重启保留。WB R/B 微调仍是机身共享设置。
- 增加 seg1 未加载时的设置回归、140 组 RA/ACROS 往返、真实 actor 待机路径、C1–C7 名称隔离和 journal 迁移检查；研究工具可执行受控 AWB/EXIF 原生指令链。
- 发布 110 对 RAW/JPEG 的汇总观察和曲线控制点图。FC 粉紫、P4 冷蓝等风格与当前配置方向相容，尚未完成标准色彩或逐点曲线标定，没有 RA 样片。
- 修正 IQ/MyMenu/Fn 的 WA/AA 微调节点，补充原厂菜单读取及设置提交回归。另复现缓存增益后处理绕过旧 AWB 钩子的路径；输出还会回写缓存，未经证明的钩子迁移可能重复缩放，因此 **WA/AA 成像问题仍未修复**。
- 修复 P/S/A/M 的菜单刷新从共有 MODE=0 将 WA/AA 误显示 AUTO；仅对已保存的 12/13 恢复 UI 身份，不改变原厂模式、视频或强制 AUTO 策略。该原生刷新缺陷并未清零保存值。
- AA 算法和胶片矩阵/曲线沿用现有参数。新镜像通过已列出的离线回归和重建一致性检查，冷启动、实际屏幕/省电及物理闪存写入仍待复测。[完整说明](docs/releases/v1.1.3.md) · [研究](docs/research/v1.1.3/README.md)

## v1.1.2 — REALA ACE 菜单与彩色铬蓝修复

此版本的 RA getter 兼容方案有启动依赖和 ACROS R 编号错误，已由 v1.1.3 移除；以下为当时的发布记录。

- REALA ACE 使用独立菜单编号，和原厂 ACROS 子菜单分开。兼容旧版当前设置、C1–C7 及胶片包围中保存的 RA。
- CLASSIC CHROME 和 PRO Neg. Hi 跳过彩色铬蓝的矩阵及蓝通道曲线增量，避免全局色彩偏移。这两款的彩色铬蓝强、弱档均等效为关闭。
- README 提供直接下载 SD 包和自行构建两条教程，包含 X-H1 的 SD 启动组合键与返回原厂的操作。
- Q 菜单、旧版 RA 预设兼容、彩色铬蓝保护、主菜单半档和 30 秒待机通过离线 ARM 验证。真机显示、直出色彩和待机唤醒待复测。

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
   - 原生接入 IQ 主菜单与 C1–C7 编辑保存菜单（紧邻颗粒效果下方）。早期 C1–C7 使用 `+0x80/+0x81`，v1.1.3 确认其与名称冲突并迁移至 `+0x94/+0x95`；Main 仍为 `+0xF20/+0xF21`。

3. **Stage A：全胶片 0.5 档高光 / 阴影（−2 ~ +4 共 13 档）**
   - 新增 `+3.5 / +2.5 / +1.5 / +0.5 / -0.5 / -1.5` 共 6 个半档，通过 `0x01751164` 单一核心钩子实时 50/50 混合相邻原厂 22 点曲线，自动覆盖全部 20 款胶片（Liveview / 直出 / 机内 RAW 同步）。
   - 配套 6 个 `80×48` 官方风 Q 菜单矢量数字图标（`0xFF000BD0..0xFF000BD5`），扩容全部 8 个静态菜单节点（严格隔离视频模式 `0x285/0x287`），支持 C1–C7 与官方 EXIF `0x1040 / 0x1041` (`±8`)。

4. **Stage B：双优先自动白平衡（白色优先 WA / 氛围优先 AA）**
   - 新增 **自动 (白色优先 WA)** 与 **自动 (氛围优先 AA)**，在 `0x01762FEC` 接入增益处理。早期“全机唯一出口、所有拍摄路径同步生效”的说法未获完整路径或真机验证；v1.1.3 研究补充菜单错误和集成范围核查。
   - 仅在暖光区平滑介入（日光/阴天自动直通原厂、G 通道严格守恒 `302` 防偏绿/品红，无 IIR 闭环漂移），完整保留原厂 WB R/B 偏移微调网格。
   - 配套 4 个官方风矢量图标（`80×48` Q 菜单大图标 + `36×36` 菜单/Fn 小图标，`0xFF000BD6..0xFF000BD9`）与简体中文说明，接入全部 5 个 WB 菜单，支持 C1–C7 与官方 EXIF `0x1002` (`0x0001 / 0x0002`)。

5. **全参数 JSON 可微调与离线全量验证**
   - 全部 4 款新胶片、Stage C 矩阵/曲线、Stage B 色温拐点与强度均开放至 `xh1_ultimate_config.json`，支持 `--config-json` 一键重编并内置 `scripts/verify_ultimate_all.py` 全量验收。

---

## 历史里程碑
- **v0.3 (Stage C + Stage A)**：完成五大黄金空洞盘点、3×3 正交彩色铬蓝、全胶片 0.5 档高光阴影及 Q 菜单矢量数字图标。
- **v0.2 (Film Suite 20)**：从替换式 POC 升级为 0 覆盖独立新增 4 款胶片模拟，攻克 OpenVG GVFF 双绕向防堵洞与富士内置 `MSG_EXT` 简体中文编码。
- **v0.1 (NC POC)**：基于 `ffsys.bin + ffboot.bin` 纯内存双启动在 X-H1 2.15 上首次点亮来自 GFX 50S 的 Classic Neg. 实时取景与直出。
