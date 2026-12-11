# Stage S：Classic Shoulder Display 大尺寸肩屏与复古胶卷

> **S1 真机 PASS / GO（用户交接确认）；S2 全 22 款已构建并通过离线验证，真机待测。**
>
> 2026-12-09 复核：真机结论只继承用户对 S1 的确认，本次未附原始照片或测试日期。S2 的 ARM、像素、SPI 与快启回环结果均为离线证据，不能代替 S2 真机验收。
>
> **2026-12-10 追加**：Stage S3T「开放主题」已实现并通过离线验证，**真机待测**；本文件第六节之前的 S2/S3E 结论与哈希未做任何改动。S3T 详见 [第七节](#七stage-s3t开放主题构建时资源导入) · [格式规范](OPEN_THEME_FORMAT.md) · [真机清单](HARDWARE_CHECKLIST_OPEN_THEME.md)。

![S1 四级诊断图案离线 ARM 仿真预览（非真机照片）](s1_offline_preview.png)

---

## 一、S0 基线复核

| 项目 | 数值 / 状态 |
| --- | --- |
| 仓库 HEAD Commit | `d829ebb97b8f79312ab16ad4ae90d26f9cf7bf49`（v1.1.5 184 KiB LZ77 快启版） |
| 本地未提交变更 | `patch_xh1_ael_wlan.py`、`scripts/verify_ael_wlan.py` 及 `--ael-wlan` 默认关闭入口（已完整保留，未触碰） |
| 原厂 2.15 `ffboot.bin`（51,232,768 B） | `fb00fe1ad3b76ed228fe949d2cf4479a9b6307ca7cbfd8829c6179cb28f063c0` |
| 原厂 2.15 `ffsys.bin`（2,048 B） | `d9fc088f618e529dc8a69417762a9a35b6df3f3d844ef26e3ee01a10287eb693` |
| v1.1.5 正式完整版 `ffboot.bin` | `1b1175d96bd31d465064eaf9120099379d2063bbecf2cb4bd2817cda80494d21`（关闭 `--experimental-classic-lcd` 重建已校验**逐字节一致**） |
| v1.1.5 正式快启版 `ffboot.bin`（188,416 B） | `57b327cd805dee6457417a3fcf7e5192058d8fc89d33a74e8b11c4ec4a25c528` |
| 既有 32×26 肩屏补丁状态 | 已合并进 v1.1.4 / v1.1.5（`patch_xh1_top_lcd.py`）；离线通过，真机专项仍待测 |

**S0 关键空间发现**：v1.1.5 正式版同时开启 `--experimental-top-lcd-film` 时，`SEG0_CODE_CAVE [0x00E78940..0x00E78FE0)` 已占至 `0x00E78E9C`，距快启 Stage-B LZ77 解压器入口 `0x00E78EC0` 仅剩 **36 字节**。因此 S1/S2 绝不可继续把位图放入 `SEG0_CODE_CAVE`。

---

## 二、S1 核心逆向发现（完整 DotLCD 软硬件管线）

### 1. 原厂已内置 128×128 全屏字模 `0x1DD`（铁证）
对原厂字模描述符表 `0x0102D724`（`0x000..0x1DE`，每项 8 B：`<u8 w, u8 h, u16 reserved, u32 ptr>`）全量扫描发现：
- 最后一条有效原厂字模 **`0x1DD`** 规格即为 **`128×128`（`stride = 16 B`，`2,048 B`，位图位于 `0x01029DA8`）**，图案为富士原厂出厂检测用的 16×16 棋盘格。
- 官方工厂测试函数 `0x017BF5E0`（`0x017BF66C..0x017BF708`）直接通过 `0x00CE2758([0x01DD, 0], x=0, y=0, cb)` + `0x00CE2678(0, cb)` 将其满屏绘制并提交。

### 2. 完整调用链与各层容量/限制（全部地址对应 X-H1 2.15）

```mermaid
flowchart LR
    A["UI 场景表 0x02A2C830\n(195 场景共用 +0x10)"] --> B["总分派器 0x02713424\n检查 0x1DA 与 ui_state"]
    B -->|"静态拍照 (bl 0x0271346C)"| C["0x029CD994\n或 S1 诊断钩子"]
    B -->|"录像 / 特殊态"| D["0x028E4FC0 (原厂不动)"]
    C --> E["模板入队 0x0265AFFC\ncase 0x12 -> 0x0251F034\n(仅拷 glyph_id, x, y)"]
    E --> F["帧提交引擎 0x0268F350\n双缓冲差分 -> 0x0265C318 全屏清屏\n-> 32× 0x017B131C -> 0x00CE2678 刷屏"]
    F --> G["邮箱 0x8E (深度 48×84B)\n任务 0x00CE3634 (栈 3072 B)"]
    G --> H["1bpp 合成器 0x00CE37F8\n帧缓冲 0x01143844 (2048 B)\n180° 物理映射 + 无符号硬件裁剪"]
    H --> I["SPI DMA 打包 0x00CE2F1C\n0x0114C048 (两批×64行)\n自动应用背景/背光反色"]
```

关键核对结论：
1. **描述符与步长**：`w`、`h` 均为无符号 `u8`（支持 `1..128`），合成器在 `0x00CE391C..0x00CE3928` 计算 `stride = (w >> 3) + (1 if (w & 7) else 0)`，精确支持任意非 8 对齐或满幅宽度（`32×26`→4 B/行、`64×64`→8 B/行、`96×96`→12 B/行、`128×128`→16 B/行）。
2. **坐标、方向与越界裁剪**：
   - `0x00CE37F8..0x00CE3814` 仅要求起始坐标 `0 <= x <= 127` 且 `0 <= y <= 127`。
   - 合成器按 `fb_x = 127 - x - col`、`fb_y = 127 - y - row` 写入帧缓冲 `0x01143844`（补偿机身肩屏物理倒装 180°），循环内建无符号边界检查（`cmp sb, #0x7f; bhi` 与 `cmp r1, #0xf; bhi`），**越界像素自动安全裁剪，绝不溢出帧缓冲或相邻闪烁属性图 `0x01144044`**。
   - **唯一约束**：绘制完一个宽 `128` 的字模后，光标 `x` 更新为 `128`；若同一 `cmd=2` 序列后紧跟第二个字模，会触发 `0x00CE38CC` 报错 `-255`。因此全屏图必须作为单字模条目提交（多图元混排应拆分为多个队列条目，最多 32 条）。
3. **黑白背景与背光反色自动继承**：`0x00CE2F1C` 打包 SPI 帧缓冲 `0x0114C048` 时读取 `DOT_CTX+0x66`（黑白背景设置）与 `DOT_CTX+0x67`（背光标志）并直接对像素字按位 `mvn` 取反，无需绘图侧单独适配。
4. **队列与栈余量**：
   - 上层双缓冲队列 `0x0251E4B4`（`prev[32]` + `curr[32]`，每条 92 B），帧无变化时 `0x0268F1BC` 直接跳过清屏与重绘，零冗余闪烁。
   - RTOS 邮箱 `0x8E`（`0x00CE24D8` 创建）容量 **48 条 × 84 B**，单帧最大发送 34 条（1 清屏 + 32 槽位 + 1 刷屏），富余 14 条。
   - DotLCD 任务（`0x00CE2518` 创建）栈深 **3,072 B (`0xC00`)**，主循环 + SPI 刷屏峰值占用 < 300 B，剩余 > 2.7 KiB。
   - 上层模板入队 `0x0265AFFC` (`case 0x12`) **仅复制 `glyph_id`、`x`、`y`**，不对模板宽/高做截断或拒绝。

---

## 三、安全资源区域、生命周期与快启兼容性审计

### 1. S1 实测零冲突布局（0 字节触碰 `Entry2` 0x0078A3E7 与快启 Stage-B LZ 空洞）

| 区域 | 地址范围 | 审计状态 | S1 用途与占用 | 加载时机 / 依赖安全 |
| --- | --- | --- | --- | --- |
| `SEG0_CODE_CAVE` | `0x00E78940..0x00E78EC0` | 已验证可执行；严格避开 `0x00E78EC0` Stage-B LZ | 3 处查找适配器（**180 B**） | seg0 早期常驻，原厂字模零跨段依赖 |
| `SEG0_TAIL_CAVE` | `0x010EC7B0..0x010ECFE0` | 全固件 **0 引用**，位于 seg0 `len=0x59C000` 内 | 扩展描述符表 + `32×26` + `64×64` 位图（**648 B**；合入 32×26 胶片时 **1,320 B**） | seg0 早期常驻 |
| `SEG2_TAIL_CAVE` | `0x030DB280..0x030DBF80` | 全固件 **0 引用**，MMU **RW 可写** | `96×96` (1,152 B) + `128×128` (2,048 B) = **3,200 B** | 仅 seg2 活跃期由 `0x0271346C` 入队后访问 |
| `SEG1_RO_CAVE` | `0x01BAADB0..0x01BAB5C0` | 已验证零引用空洞 | 4 个 84 B 入队模板（**336 B**） | seg1 加载后常驻 |
| `SEG1_HEAD_CAVE` | `0x0156D8BC..0x0156DFE0` | 已验证可执行空洞 | `0x0271346C` 调度守卫钩子（**128 B**） | seg1 加载后常驻，距 `0x0271346C` 18.5 MB（单条 ARM `BL` 直达） |
| `Entry2` 尾洞 | `0x00781000..0x0078A3E7` | 严格锁定不越线 | **0 B 新增**（S1 尾址 `0x0078A228`；组合包 `0x0078A3E7`） | 与 v1.1.5 快启红线零冲突 |

### 2. S2 架构、动态切换与异步生命周期

![S2 全 22 款原创 128×128 单色复古胶卷标签（离线预览，非真机照片）](s2_vintage_22_preview.png)

素材由 [classic_lcd_assets.py](../../../tools/classic_lcd_assets.py) 生成，逐款校验值见 [s2_assets_manifest.json](s2_assets_manifest.json)。只使用原创像素字、齿孔和几何纹理；固件位图生成不依赖 Pillow，图片导入与预览导出才需要 Pillow。

| 模式 | 启用条件 | 静态拍照肩屏 |
| --- | --- | --- |
| `vintage`（默认） | `--experimental-classic-lcd` | 读取原厂 `0x026B2AE0(5..8)`，任一底部槽返回完整 64 位值 `0x14`（胶片模拟）即显示复古标签，否则回退原厂参数布局 |
| `vintage-always` | 再传 `--classic-lcd-mode vintage-always` | P/S/A/M 下始终显示对应复古标签，不查询副屏槽位 |
| `diag` | 再传 `--classic-lcd-mode diag` | 保留 S1 的 NC / EB / NN / RA 四级尺寸诊断 |

原厂 16 款、NC/EB/NN/RA，以及 22 档构建中的 FC/P4 均使用独立标签；MODE 22（RA）与 MODE 15/16/17（ACROS 滤镜）严格分开。20 档构建屏蔽 MODE 23/24。录像、回放、菜单、非 P/S/A/M、空上下文及未知 MODE 均走原厂路径。组合包关闭复古显示后恢复参数布局，同时保留其已启用的 32×26 胶片标识。

原厂邮箱只复制 glyph ID，位图稍后由 DotLCD 任务读取。因此生产者只提交唯一 glyph ID（22 档为 `0x1E5..0x1FA`）；**仅在消费者位图读取点 `0x00CE38E0` 按 glyph ID 解压**，同一任务串行独占 `0x030DB300..0x030DBB00` 的 2 KiB 缓存。`last_tag` 位于 `0x030DB2FC`，同字模重复读取跳过解压，唯一 glyph ID 使原厂队列差分能识别胶片变化。

交接包原先在生产者解压，连续切胶片时会覆盖尚未消费的前帧。已用「NC → ACROS 连续入队、延迟消费 NC」复现并修复，同时验证生产者不改写正在使用的缓存。修复后的包名含 `_verified_`；交接中的旧 S2 快启哈希 `da2972...` / `2b719a...` 已被下表替代，旧目录仅保留作对照。

### 3. S2 空间账单（当前源码实测）

| 区域 / 数据 | 22 档 vintage | 组合包差异 |
| --- | ---: | --- |
| 原始 22 张 128×128 1bpp | 45,056 B | 相同 |
| 独立 LZ77 流 | 10,108 B | 相同；以本次构建结果为准，修正交接中的 10,002 B |
| Entry2 指针表 + 流 | 88 + 10,108 = **10,196 B** | 起址 `0x0078A420`；普通包起址 `0x0078A228` |
| Entry2 已分配尾址（不含） | `0x0078C9FC` | `0x0078CBF4`；均低于 `0x0078FFC0` |
| seg0 三处查找桩 | 204 B | 相同；仅复古位图读取调用跨段解压函数 |
| seg0 尾洞描述符 / 位图 | 176 B | 848 B，含 6 款 32×26 资源 |
| seg1 MODE 映射 | 28 B | 相同 |
| seg1 消费者解压 / 调度钩子 | 160 / 204 B | 相同；`vintage-always` 调度为 148 B |
| seg2 尾洞 | 84 B 模板 + 4 B 标记 + 2,048 B 零初始化缓存 | 相同 |

消费者查找调用新增最大栈占用 80 B（保存活寄存器和 helper 栈），保持 8 B 对齐。原厂及 32×26 字模无需访问解压函数；早期仅映射 seg0 时的 479 个原厂字模保持像素一致。`0x00E78EC0..0x00E78FE0` 快启 Stage-B 空洞保持全零。没有用离线指令数推断真机解压延迟。

---

## 四、构建、离线验证与测试包

### 1. 可复现命令

以下从仓库根目录执行，输出目录须尚不存在；原厂固件和生成的 `.bin` 不进入 Git。`build_sd.py` 固定使用根目录 `xh1_ultimate_22_experimental.json` 并启用 30 秒待机；20 档须使用底层入口且不传 `--config-json`。

```powershell
$Py = 'E:\富士胶片模拟\.analysis-venv\Scripts\python.exe'
$Stock = '..\xh1_stock_sd'
$Gfx = 'E:\富士胶片模拟\analysis\GXUP0001.DAT'
$Fwup = 'E:\富士胶片模拟\analysis\FWUP0015.DAT'

# 22 档动态版；组合包再加 --experimental-top-lcd-film --distinct-effect-help
& $Py build_sd.py --stock-sd $Stock --gfx-dat $Gfx --out ..\xh1_classic_s2_vintage_verified_full --experimental-classic-lcd
# 22 档常开对照
& $Py build_sd.py --stock-sd $Stock --gfx-dat $Gfx --out ..\xh1_classic_s2_always_22_verified_full --experimental-classic-lcd --classic-lcd-mode vintage-always
# 20 档边界，不传 --config-json
& $Py patch_xh1_ultimate.py "$Stock/ffboot.bin" --gfx-dat $Gfx -o ..\xh1_classic_s2_vintage_20_verified_full\ffboot.bin --standby-seconds 30 --experimental-classic-lcd
# S1 诊断：必须显式指定 diag，默认模式现在是 S2 vintage
& $Py build_sd.py --stock-sd $Stock --gfx-dat $Gfx --out ..\xh1_classic_s1_full --experimental-classic-lcd --classic-lcd-mode diag
# 关闭 classic 的 v1.1.5 对照
& $Py build_sd.py --stock-sd $Stock --gfx-dat $Gfx --out ..\base_v115 --experimental-top-lcd-film --distinct-effect-help

# 将已构建的完整版转为快启版，内置五段逐字节回环及非 2.15 锚点回退
& $Py build_fastboot.py --stock-sd $Stock --fwup-dat $Fwup --target-boot ..\xh1_classic_s2_vintage_verified_full\ffboot.bin --out ..\xh1_classic_s2_vintage_verified_fastboot
# 肩屏专用验证（默认执行突变拒绝自检），baseline 使用同配置但关闭 classic 的完整版
& $Py scripts/verify_top_lcd_classic.py --stock "$Stock/ffboot.bin" --baseline ..\base_22\ffboot.bin --image ..\xh1_classic_s2_vintage_verified_full\ffboot.bin --mode vintage --film-count 22 --output s2_vintage_result.json
# 既有全量回归，包括 JSON 重建字节一致
& $Py scripts/verify_ultimate_all.py --orig "$Stock/ffboot.bin" --out ..\xh1_classic_s2_vintage_verified_full\ffboot.bin --gfx-dat $Gfx --config xh1_ultimate_22_experimental.json --standby-seconds 30 --experimental-classic-lcd --classic-lcd-mode vintage
```

普通 `base_22` 的构建命令与 22 档动态版相同，去掉 `--experimental-classic-lcd` 并改输出目录。20 档底层命令只生成 `ffboot.bin`；做完整 SD 对照时另复制原厂 `ffsys.bin`。

### 2. 2026-12-09 离线验收

详细机器结果：[s2_verification_summary.json](s2_verification_summary.json)。S1 当前回归：[verification_summary.json](verification_summary.json)。

| 用例 | 肩屏验证通过项 | 拒绝突变 | 既有全量回归 / JSON 回环 |
| --- | ---: | ---: | --- |
| `s2_vintage_full` | 2,309 / 2,309 | 6 / 6 | 8/8 PASS |
| `s2_combo_full` | 2,309 / 2,309 | 6 / 6 | 8/8 PASS |
| `s2_always_22` | 2,304 / 2,304 | 6 / 6 | 8/8 PASS |
| `s2_vintage_20` | 2,299 / 2,299 | 6 / 6 | 8/8 PASS |
| `s1_diag` | 2,172 / 2,172 | 5 / 5 | 8/8 PASS |

合计 **11,393 项通过，29/29 损坏突变被拒绝**。包括全部有效 MODE 的实际 ARM 解压、逐像素及 SPI 正常/背景反色/背光反色，动态槽位、同胶片缓存、延迟消费、原厂回退、早期 seg0 字模与寄存器/CPSR 保护。验证器同时修正了 S1 静态图被清零和连续帧漏重置原厂刷新标志的问题，原有断言保持有效。

关闭 classic 的普通 22 档基线及 v1.1.5 组合基线均通过 8/8 回归和 JSON 回环；后者与本地 `xh1_v115_final_full/ffboot.bin` **逐字节一致**，SHA-256 为 `1b1175d96bd31d465064eaf9120099379d2063bbecf2cb4bd2817cda80494d21`。仅含 Stage S 的暂存快照在没有 AE-L 模块且阻断 Pillow 的环境下，独立构建 S2 组合包、v1.1.5 基线和 S1 诊断包，三者产物均与已验证镜像逐字节一致，并分别通过 8/8 回归。这些检查不包含完整菜单到 ISP 的集成或 S2 真机显示效果。

### 3. 修复后快启包（仓库外，与仓库同级）

| 目录 | 大小 | 尾址 / 距 `0x037000` 余量 | `ffboot.bin` SHA-256 |
| --- | ---: | --- | --- |
| `xh1_classic_s2_vintage_verified_fastboot` | 192,512 B (188 KiB) | `0x02ef2c` / 32,980 B | `60a9f704d656f66c6652f7a7d095cb07e4ef8cf4bed0ffe65cf4346709336d89` |
| `xh1_classic_s2_combo_verified_fastboot` | 196,608 B (192 KiB) | `0x02f3b0` / 31,824 B | `b6ee05b2a9a3b72120e893d40e4896c1d088e27e20b36415ae26176431a3151a` |
| `xh1_classic_s2_always_22_verified_fastboot` | 192,512 B (188 KiB) | `0x02eef4` / 33,036 B | `4879038f28e45f52d109e39b1072947d2c73e2e4e00c1d3cb6f8724d3d3765a8` |
| `xh1_classic_s2_vintage_20_verified_fastboot` | 188,416 B (184 KiB) | `0x02d154` / 40,620 B | `544fa64ff0348c6e2f4b5659bd74388aaa78eb9af10b3a408eda1fd6c2aed747` |
| `xh1_classic_s1_fastboot` | 192,512 B (188 KiB) | `0x02e324` / 36,060 B | `21bc58356f3d4b461bd9321fb98f8657ca1bf98a95a43ae5585f15acf7404ce9` |

以上五包均重新执行五段回环与非 2.15 锚点回退；S1 重建快启包与原测试包逐字节一致。所有包共用原厂 `ffsys.bin`（2,048 B），SHA-256 `d9fc088f618e529dc8a69417762a9a35b6df3f3d844ef26e3ee01a10287eb693`。

### 4. 对应完整版

| 目录 | `ffboot.bin` SHA-256（均 51,232,768 B） |
| --- | --- |
| `xh1_classic_s2_vintage_verified_full` | `fbd6bf2105b6b2f89f0319c31830830bfd4176c816e40d243bdbbc0a7a7a11fe` |
| `xh1_classic_s2_combo_verified_full` | `63554ff50d640a54eaf82f5d1ebca22d08322a0521d6a4f7825c5e4466e8be8a` |
| `xh1_classic_s2_always_22_verified_full` | `3b8066d0cc77b7a8e9ee93c4d898c4727012e89e7cac4f5be8e8612164706a3f` |
| `xh1_classic_s2_vintage_20_verified_full` | `50ca3fc19b3ee11a22b00f486752ecf700cb89aeca68b1067e64c9e3d65855d9` |
| `xh1_classic_s1_full` | `e1bd278adccbbacf45d2d351df54bbd13e22ecf90b356e5567995018b58e7120` |

---

## 五、阶段结论与真机验收

- **S1：PASS / GO**，依据用户交接确认，保留四级诊断模式供复测。
- **S2：真机实拍通过**（用户实机验证 P400 复古胶卷盒肩屏正常点亮）。
- **S3：离线 GO（9,219 项 Unicorn ARM 仿真 + 23/23 突变拒绝 + 192 KiB 快启 5 段回环通过），真机待测**。

---

## 六、Stage S3 升级：实时曝光参数（快门 / 光圈 / ISO）+ 原生菜单开关

在 S2 真机实拍确认基础上，Stage S3 完成两项核心能力升级：

1. **复古胶卷数据背三栏实时曝光显示（快门 / 光圈 / ISO）**
   - 保留 22 款 128×128 原创胶卷盒辨识度（上下 12px 35mm 齿孔 + 每款招牌顶栏与大字主视觉），底部 `y = 84..114` 统一为三栏复古数据背曝光槽：**`SHUTTER` | `F-STOP` | `ISO`**。
   - 在调度钩子 `0x0271346C` 中直接调用原厂实时曝光格式化器 `0x026A6BE0(2 / 3 / 4)`（分别对应快门速度、光圈值、ISO），智能规范化显示（常规快门自动补 `1/` 前缀如 `1/250`、`1/4000`、`1/32000`；慢门保留 `30"`、`1.3"`；超长曝光 `G`/`Z` 自动映射为 `2'00"`；B 门显示 `BULB`；光圈自动加 `F` 前缀如 `F1.4`、`F2.8`、`F16`、`F---`；ISO 完整覆盖 `100..51200` / `AUTO` / `----`）。
   - 在 `SEG0_TAIL_CAVE` 注册 23 个 11px 高清晰加粗静态曝光字模（`glyph_id 0x1FB..0x211`，`bitmap_prepare` 增加上限判断零解压直读），生产者通过 `enqueue_exp_text` 将快门 / 光圈 / ISO 作为 Slot 1–3 直接写入原厂双缓冲 `0x0251E4B4`（含 `+0x40` ASCII 差分串），原厂双缓冲差分 `0x0268F1BC` 自动实现“静止 0 刷新零闪烁、任意参数或胶片变化即时整帧重绘”，无生产者-消费者竞态。
   - 离线仿真硬件帧缓冲解包预览：[s3_vintage_exposure_22_preview.png](s3_vintage_exposure_22_preview.png) · 多边界曝光与反色模拟：[s3_exposure_edge_cases_preview.png](s3_exposure_edge_cases_preview.png)。

2. **机身原生独立开关（`MENU` → 设置 → `屏幕设置` → `复古胶卷肩屏`：开 / 关）**
   - 使用经全固件四重零占用审计的 `item_id = 0x030` 与 Main NVRAM 零占用字节 `+0x0F22`（`0x012F3F72`，ROM 复位模板 `0x010C7000 + 0x0F22 == 0x00`，不进 C1–C7，切回原厂 2.15 零污染）。
   - 扩充原厂「屏幕设置 (`0x00F49010`)」父菜单，在「副显示屏背景色 (`key=0x110`)」下方新增「复古胶卷肩屏 (`key=0x114`, `node_id=0x388`)」，复用原厂 2 档恒等 `ConvTable (0x00F29578)` 与 `MSG_FUJI_OFF (0x05AC)`：
     - **`0 = 开`（默认）**：启用复古胶卷盒 + 实时快门 / 光圈 / ISO 肩屏；
     - **`1 = 关`**：O(1) 实时回退 100% 原厂专业参数肩屏（保留原厂模式 32×26 胶片标识），无需重启；
     - 支持跨重启持久化、越界值钳位与设置复位归默认。

3. **Stage S3 离线验收汇总（2026-12-10）**
   - `22film_vintage_s3`：2,355 / 2,355 PASS，6/6 突变拒绝（`Entry2` 尾址 `0x0078D50C`，`seg0` 距快启空洞 `0x00E78EC0` 仍余 576 B）；
   - `22film_vintage_always`：2,343 / 2,343 PASS，6/6 突变拒绝；
   - `20film_vintage_s3`：2,343 / 2,343 PASS，6/6 突变拒绝；
   - `22film_s1_diag`：2,178 / 2,178 PASS，5/5 突变拒绝；
   - 既有全量回归 `scripts/verify_ultimate_all.py`：8/8 PASS（含 `--config-json` 比特级回环）；
   - 快启秒开机打包 `build_fastboot.py`：`ffboot.bin` 仅 **196,608 B（192 KiB）**，尾址 `0x02F6A4`（距内核边界 `0x40000` 余 67,932 B），5 段 LZ77 回环校验通过。

---

## 七、Stage S3T：开放主题（构建时资源导入）

在 S3 的复古胶卷肩屏与原生开关基础上，S3T 增加**用户自定义肩屏主题**：把自备图片转成
128×128、1bpp、MSB-first 位图，打包成 `.xh1theme` v1，由固件构建链**在构建时**导入。

![S3T 开放主题离线 ARM 仿真预览（非真机照片）](open_theme_preview.png)

> **离线通过，真机待测。** 本节全部结论均为 Unicorn ARMv7 仿真与字节级回环证据，
> 不构成真机验收，也不构成发布依据。

### 1. 设计边界

- **仅构建时导入。** `.xh1theme` 是 `build_sd.py` / `patch_xh1_ultimate.py` 的输入；
  相机**不**在运行时从 SD 卡读取主题包，**不**通过 PTP/MTP 接收主题包。
- **0 字节写入机身 Flash。** 主题资源只进 SD 启动镜像 `ffboot.bin`。
- **不新增菜单项 / NVRAM 字节。** 复用 S3 原生「复古胶卷肩屏」开关（`item_id = 0x030`、`+0x0F22`）。
- **整屏资源。** 主题是完整 128×128 位图，固件不做运行时任意矩形合成；曝光叠层仍由机身绘制。
- **新 flag 关闭时输出与同配置 HEAD 构建逐字节一致**（已复核，见 §5）。

### 2. 运行时选择与回退

| 条件 | 肩屏行为 |
| --- | --- |
| 复古胶卷肩屏开关 = 关 | 100% 原厂专业参数肩屏 |
| 开关 = 开，非静态拍照 / 录像 / 回放 / 菜单 / 非 P·S·A·M / 空上下文 / 未知 MODE | 原厂路径 |
| 开关 = 开，MODE 命中主题映射 | **主题位图**（`exposure_bar=true` 时叠加实时快门 / 光圈 / ISO） |
| 开关 = 开，MODE 未映射 | 内置 vintage 标签（现有 S2/S3 行为，不变） |

调度钩子在任何越界 / 未映射 / 空指针情况下都跳回内置 glyph 分支，**不做部分绘制**。

### 3. 资源布局

| 项 | 值 |
| --- | --- |
| 自定义 glyph 起址 | `0x212`（紧接 S3 曝光字模 `0x1FB..0x211`） |
| 描述符 | 8 B/资源（`<u8 128, u8 128, u16 0, u32 0x030DB300>`），写入 `SEG0_TAIL_CAVE` |
| Entry2 指针表 + LZ77 流 | 紧跟内置 vintage 包之后；demo 包 `0x78d510` / 268 B |
| MODE→slot 映射 | 25 B + 3 B 填充（`0xFF` = 未映射），写入 `SEG1_RO_CAVE`（demo `0x1baaecc`） |
| 解压缓冲 | `0x030DB300..0x030DBB00`，与内置共用 |
| 缓存 tag `0x030DB2FC` | 内置 `slot + 1`；自定义 `0x10000000` 或上 `slot + 1` |

**tag 命名空间分离**是本阶段的关键修复：若内置与自定义共用 `slot+1`，相同 slot 编号会让
消费者误判缓存命中，导致「内置图 ⇄ 主题图」互相串图。离线验证专门包含
`cache_tag_namespace`（22 项）与 `fast_switch_no_cross_contamination`（4 项）。

### 4. 格式与工具

| 文件 | 作用 |
| --- | --- |
| [OPEN_THEME_FORMAT.md](OPEN_THEME_FORMAT.md) | 冻结的 v1 规范（容器、manifest、摘要、拒绝清单、空间预算） |
| `tools/open_theme_format.py` | 格式权威实现：解析、严格校验、确定性 ZIP 写出 |
| `tools/compile_open_theme.py` | `build` / `lint` / `inspect` / `preview` |
| `tools/test_open_theme_format.py` | 6 项单测（正常包、CRC 损坏、版本 / 固件 / 尺寸错误、越界资源、重复 MODE、曝光区污染、profile mask、路径穿越） |
| `patch_xh1_open_theme.py` | 构建期资源导入：描述符、LZ77 包、MODE 映射、双区间解压桩 |
| `scripts/audit_theme_caves.py` | 洞区与空间预算审计 |
| `scripts/verify_open_theme.py` | Unicorn ARMv7 离线验证 + 突变拒绝 |
| `examples/open_theme/` | golden vector：`demo.theme.json` / `demo.xh1theme` / `demo_preview.png` / `SHA256SUMS.txt` |

golden 包 `examples/open_theme/demo.xh1theme`（3,081 B）SHA-256
`b339ac89437a53cac1d74b2e17c8e325f67768a9b304ac44acfa96b530cf6c28`，只映射 **MODE 19（NC）**——
这样同一张卡可同时验证「命中」与「未命中」两条路径。

### 5. 离线验证（2026-12-10）

| 项目 | 结果 |
| --- | --- |
| 格式单测 | `python -m unittest tools/test_open_theme_format.py` → **6/6 OK** |
| 洞区审计 | [open_theme_cave_audit.json](open_theme_cave_audit.json) → `pass: true`，22 资源上限投影下四处洞区全部有余量 |
| 22 档主题构建 | `797428e1a3b173f05e500190f30d9f5e72421437163cfb918c01186189f7d46c` → **1,336 项通过，0 失败** |
| 20 档主题构建 | `917590dd488bd2321d2e866b6bdac060c545f8fecc5875fc0452592f74225cf6` → **1,328 项通过，0 失败**（含 `film20_boundary_native: 2`） |
| 突变拒绝 | **7/7**（主题 LZ 流损坏、内置 MODE 误绑主题、tag 命名空间塌缩、自定义描述符宽度损坏、回退分支破坏 `r2`、高度回滚越界、快启 Stage-B 空洞污染） |
| 无 flag 基线 | `332985595af27dc778dd8bb6cb15b9e64ec76b39cdfb3278b288abfa91da746a` — 关闭 `--experimental-open-theme` 与关闭 classic 的同配置构建**逐字节一致** |
| 全量回归 | `scripts/verify_ultimate_all.py` **8/8 PASS**（含 `--config-json` 比特级回环） |
| 快启回环 | `build_fastboot.py` → `ffboot.bin` **196,608 B（192 KiB）**，SHA-256 `73cf570d0a669364d57a598a4409f1c818f2cddca22b43c0790b525dcbe9ff94`，5 段 LZ77 回环通过 |

22 档构建布局：内置包 `0x78a9f0` / 11,040 B，主题包 `0x78d510` / 268 B，
内置 MODE 映射 `0x1baadb0`，主题 MODE 映射 `0x1baaecc`，调度钩子 `0x156d9ac`，
解压桩 `0x156d8bc`，描述符 `0x10eb8b8`，`Entry2` 尾址 `0x78d61b`。

覆盖范围包括：原厂字模表完好、`Entry2` 安全线、快启 Stage-B 空洞全零、运行时缓冲镜像内为零、
主题指针表与 manifest 一致、LZ77 回环、自定义描述符 128×128、曝光保留区空白、
**未新增菜单 / NVRAM（5 项）**、调度 glyph 选择（88 项）、队列提交（22 项）、
消费者解压精确（22 项）、逐像素精确（22 项）、SPI 打包与反色（22 项）、
tag 命名空间（22 项）、未知 MODE 原厂回退（936 项）、快速切换无串图、
曝光边界、开关关闭回原厂（21 项）、录像 / UI 状态 / 非 P·S·A·M / 空上下文原厂路径、
基线差分、profile mask 遵循、延迟消费、生产者不改写活动位图、寄存器 / CPSR 保护。

### 6. 洞区预算

`Entry2` 的占用取决于**位图压缩率**，因此区分三种情形；另三块只随资源数线性增长。

| 洞区 / 情形 | S3 结束 | 投影结束 | 上限 | 余量 |
| --- | --- | --- | --- | ---: |
| `Entry2` · 本包实际（1 资源，264 B 流） | `0x78d50c` | `0x78d618` | `0x78ffc0` | **10,664 B** |
| `Entry2` · 典型 22 资源（每资源 264 B 流） | `0x78d50c` | `0x78ec14` | `0x78ffc0` | **5,036 B** |
| `Entry2` · 最坏 22 资源（每资源 2,048 B 不可压缩） | `0x78d50c` | `0x798564` | `0x78ffc0` | **−34,212 B（装不下）** |
| `SEG0_CODE` | `0xe78c80` | `0xe78d4c` | `0xe78ec0`（Stage-B LZ） | **372 B** |
| `SEG1_HEAD` | `0x156dcc0` | `0x156de04` | `0x156dfe0` | **476 B** |
| `SEG1_RO` | `0x1bab3b8` | `0x1bab3d4` | `0x1bab5c0` | **492 B** |

自定义 glyph 区间 `0x212..0x227`；审计 `pass: true`（仅判定「按本包压缩率外推 22 资源」可行）。

**`Entry2` 是唯一瓶颈**：每资源 `4 B 指针 + LZ77 流`。22 个资源全部装满要求**平均流长 ≤ 492 B**；
全黑 / 全白位图约 20 B，手写线条图约 264 B，照片 / 噪点类可接近 2,048 B。
**最坏情形下 `Entry2` 只能装 5 个资源**（`worst_case_max_resources: 5`）——这是洞区硬边界，不是实现缺陷。
分配器 `wr_zero_cave` 越界即报错，构建失败而不是写出越界镜像。

### 7. 可复现命令

```bash
python -m unittest tools/test_open_theme_format.py -v
python tools/compile_open_theme.py build --source examples/open_theme/demo.theme.json \
    --out examples/open_theme/demo.xh1theme --preview examples/open_theme/demo_preview.png
python tools/compile_open_theme.py lint    --package examples/open_theme/demo.xh1theme
python tools/compile_open_theme.py inspect --package examples/open_theme/demo.xh1theme
python scripts/audit_theme_caves.py --stock <stock>/ffboot.bin --baseline <baseline>/ffboot.bin \
    --package examples/open_theme/demo.xh1theme --max-resources 22 \
    --output docs/research/top-lcd-classic/open_theme_cave_audit.json
python build_sd.py --stock-sd <stock> --gfx-dat <GXUP0001.DAT> --out <out> \
    --experimental-classic-lcd --experimental-open-theme \
    --theme-package examples/open_theme/demo.xh1theme
python scripts/verify_open_theme.py --stock <stock>/ffboot.bin --baseline <baseline>/ffboot.bin \
    --image <out>/ffboot.bin --theme-package examples/open_theme/demo.xh1theme \
    --output docs/research/top-lcd-classic/open_theme_verification.json \
    --preview docs/research/top-lcd-classic/open_theme_preview.png
python scripts/verify_ultimate_all.py --orig <stock>/ffboot.bin --out <out>/ffboot.bin \
    --gfx-dat <GXUP0001.DAT> --config xh1_ultimate_22_experimental.json --standby-seconds 30 \
    --experimental-classic-lcd --experimental-open-theme \
    --theme-package examples/open_theme/demo.xh1theme
python build_fastboot.py --stock-sd <stock> --fwup-dat <FWUP0015.DAT> --target-boot <out>/ffboot.bin --out <fastboot-out>
```

`--experimental-open-theme` 必须与 `--experimental-classic-lcd` 同开，且 `--classic-lcd-mode`
不得为 `diag`，否则直接报错。

### 8. Link 联动（Ultimate Link Display Studio）

Android 端 `Ultimate Link` 提供离线 **Display Studio**：把自备图片转成 128×128 1bpp 位图并
导出 `.xh1theme` 到本地文件。**只写本地文件——不连相机、不上传、不写机身、不触碰 PTP 只读白名单。**

- 格式实现：`theme/ThemePackage.kt` + `theme/ThemeImageCodec.kt`（纯 Kotlin，零新依赖）。
- 互认证据：Link 测试资源原样拷贝固件 golden 包；`ThemePackageTest` 的
  `goldenRepacksByteIdentically` 证明「解析 golden → Kotlin `ThemeCodec.pack` 重写 → 逐字节一致」。
- Link 侧验证（2026-12-10）：`:app:testDebugUnitTest` **39 项全绿**（`ThemePackageTest` 17、
  `ThemeImageCodecTest` 15、既有 `FujiWifiProtocolTest` 7，无回归）；`:app:assembleDebug` 成功。
- **未验证**：Studio 界面未在真机 / 模拟器操作过；导出包未在 X-H1 2.15 真机显示过。

### 9. 后续方向研究结论（本轮不实现代码）

| 方向 | 结论 | 依据 |
| --- | --- | --- |
| **SD 卡动态主题加载** | **NO GO** | 相机运行时没有任何从 SD 读取自定义字模资源的安全入口；原厂字模表 `0x0102D724` 在 seg0 常驻且零引用洞区已被审计占用，运行时读卡引入文件系统依赖、启动时序与快启包冲突。构建时导入是当前唯一可验证路径。 |
| **PTP / MTP 主题同步** | **NO GO** | 主题必须随固件镜像一起进 SD 启动包，PTP 侧没有写入 `ffboot.bin` 的通道；Link 侧 PTP 白名单为只读，写机身方案另需固件写入能力，风险与本阶段边界冲突。 |
| **关机常驻 / 休眠显示** | **BLOCKED** | 需先确认 DotLCD 任务在关机态是否仍被供电与调度；S2/S3 均未验证关机态肩屏行为。列为真机研究项，不在本轮实现。 |
| **HDR / 堆栈 / 无线传输进度联动** | **BLOCKED** | 与肩屏模板队列的耦合未验证；HDR 自身三帧合成在机内尚未打通，联动缺乏前置条件。 |
| **新增第二个菜单项 / NVRAM 字节** | **NO GO** | 复用现有开关即可覆盖全部状态；新增 NVRAM 字节会引入 C1–C7 与复位污染面，风险高于收益。 |

### 10. 阶段结论

- **S3T：离线 GO（22 档 1,336 项 + 20 档 1,328 项 Unicorn ARMv7 仿真、7/7 突变拒绝、
  无 flag 基线逐字节一致、8/8 全量回归、192 KiB 快启 5 段回环），真机待测。**
- 真机验收清单：[HARDWARE_CHECKLIST_OPEN_THEME.md](HARDWARE_CHECKLIST_OPEN_THEME.md)。
- **真机 PASS 之前不发布**任何开放主题固件或 APK。
