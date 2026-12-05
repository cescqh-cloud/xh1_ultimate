# 富士 SD 启动提速案例与 X-H1 2.15 可移植性

2026-12-06。离线复核以本地 `xh1_ultimate` 提交 `1ca525ab88c26b9d4d9b13cd70950f9ea314f263`、原厂 2.15 恢复镜像和 v1.1.3 发布镜像为基准。现有一张 128 GB 卡划出约 30 GB 启动分区，用户观察启动约 15 秒，偶尔更慢。本次没有相机或卡可供计时和测量文件分配情况。

**结论。** X-T3 已有公开的零刷写快启动案例。X-H1 的 `ffsys.bin` 是 DDR 配置。当前整张 `ffboot.bin` 在执行自己的第一条指令前就由机身 Boot ROM 载入，因此 X-T3 的 `ffinit.bin` 快读组件无法原样用在 X-H1。优先用现有卡复测冷启动并查看文件分配区段，随后再判断是否值得验证分阶段读取。

## 公开案例

| 来源 | 计时和证据 | Flash |
| --- | --- | --- |
| **johnborillo/xt3-cfw，X-T3 5.11** | README 记录一台机身上从电源 ON 到拍摄画面，标准 SD 卡方案约 **95 秒**，快启卡约 **5 秒**。文档未给样本分布。README 把 FAT32/exFAT 碎片测试列为模拟器验证。SAFETY 把快启达到 **20 秒或以上**列为其方案可能遇到碎片并走慢路径的提示。这个阈值只对应其 X-T3 测试说明。 [固定版 README](https://github.com/johnborillo/xt3-cfw/blob/1ac513674cdf533cf106d89f865aaf309bf04c20/README.md) · [固定版 SAFETY](https://github.com/johnborillo/xt3-cfw/blob/1ac513674cdf533cf106d89f865aaf309bf04c20/SAFETY.md) | 组合键快启不刷 Flash。免按键自动启动另用可选 Flash stub。 [Flash stub](https://github.com/johnborillo/xt3-cfw/blob/1ac513674cdf533cf106d89f865aaf309bf04c20/docs/optional-flash-stub.md) |
| **Yiliiiiiiii Hardened R10，X-T3 5.11** | README 记录组合键开机约 **3 秒到取景画面**。同页约 **2 秒**指电脑构建 SD 包。源码构建后校验 `ffinit.bin` 与 `ffboot.bin` 的分段表和滚动校验。未见可用的原始逐次计时。 [R10 README](https://github.com/Yiliiiiiiii/fujifilm-xt3-r6-firmware/blob/765b3871e079d4f038715b7876a79656cbfacfd6/README.md) · [R10 构建器](https://github.com/Yiliiiiiiii/fujifilm-xt3-r6-firmware/blob/765b3871e079d4f038715b7876a79656cbfacfd6/build_r10.py#L350-L393) | SD 包 40,808 B 的 `ffinit.bin` 配对 30,937,088 B 的 `ffboot.bin`。可刷写 DAT 是单独输出。 |
| **FujiMod XP4 快读，X-T3 5.11** | 上游记录 ROM 旧路径约 **35 秒到绿灯**，较早的快读版约 **10 秒到绿灯**，后续打包版约 **5 秒到实时取景**。后两组终点有别。实现注明沿用 `xt3-cfw` 的读计划。 [初版快读提交](https://github.com/justjake/fujimod/commit/9de8acc067377ae3fd6b99ffed82e18270d0f81e) · [打包版提交](https://github.com/justjake/fujimod/commit/52f503729ff04fd0c4e3a37beb7279fb526cf556) · [当前源码](https://github.com/justjake/fujimod/blob/98e18fef3ba438b17f2c9bde06bc032f284059a9/crates/recovery/src/xp4/sd_card_fast_read.rs#L1-L24) | 处理发生在卡上的 `ffinit.bin`。 |
| **FujiMod 同代基线，X-T2 4.41** | 上游提交记录实机 Boot ROM 读约 **46.5 MB**，约 **30 秒到绿灯**。它是同代 X-Processor Pro 的常规 SD 启动记录。 [X-T2 发现与真机记录](https://github.com/justjake/fujimod/commit/43656934521e38f9558225cf83e9676e7fad9316) | 绿灯卡和恢复卡均用组合键启动。 |
| **FujiMod #82，X-E3 1.32** | 发帖人报告按键后从 SD 载入约 **47 MB** 时肉眼可见较慢，未提供秒数。基础镜像上机启动、拍照和回放，MENU/Q/USB 有挂起报告。随后评论表示 issue 所述 Python 构建路径和配方尚未提交。 [Issue #82 原帖与评论](https://github.com/justjake/fujimod/issues/82) | 发帖人称试验仅改卡上镜像，无 NAND 写入。 |
| **GRKit，Ricoh GR III/GR III HDF 2.10** | 作者记录从电源 ON 到 GRKit 脚本加载约 **8–10 秒**，使用 fast-boot 固件约 **1–2 秒**。指标是脚本可用时间，机型是 Ricoh。 [GRKit 安装文档](https://github.com/ahonn/grkit/blob/main/resources/INSTALLATION.md#fast-start-optional) | 该提速需要通过相机更新程序安装 fast-boot 固件。 |

`xt3-cfw` 把跳过的长全零区换成装载表，保留的数据压紧存到 `ffboot.bin`。构建器使用至少 64 KiB 的完整零区并按 4 KiB 对齐，写入 RAM 目标偏移和长度，按 64 字节步长做滚动抽样校验。公开文档说明替换后的 `ffinit.bin` 直接操作 SD 控制器做高速多块 DMA，识别 FAT32/exFAT 文件的分配区段，并保留 ROM 回退。上游 FujiMod 快读提交把具体路径写得更明白，先让 ROM 读 4 KiB，再将后续区段交给 CMD18/SDMA，计算全量 CRC32 并回退。后续版使 CRC32 与下一块 DMA 重叠，在进入完整镜像前重建被省掉的零区。 [xt3-cfw 工作原理](https://github.com/johnborillo/xt3-cfw/blob/1ac513674cdf533cf106d89f865aaf309bf04c20/docs/how-it-works.md) · [构建器](https://github.com/johnborillo/xt3-cfw/blob/1ac513674cdf533cf106d89f865aaf309bf04c20/tools/xt3_build.py#L174-L221) · [FujiMod 传输机制](https://github.com/justjake/fujimod/commit/9de8acc067377ae3fd6b99ffed82e18270d0f81e) · [CRC32 重叠与展开](https://github.com/justjake/fujimod/commit/52f503729ff04fd0c4e3a37beb7279fb526cf556)

两套 X-T3 快启包的公开差分可相互印证。解开 `xt3-cfw` 的 XZ 配方并展开 `own` 字节，再按 R10 构建器将 X3P 的第五段应用到 `ffinit.bin` 对应零底区域。A32 反汇编显示两者都向 SDHCI 命令及传输模式位置写入 `0x123A0036` 和 `0x123A0037`，后者设置 DMA Enable。`xt3-cfw` 的对应写指令在文件偏移 `0x30C0`、`0x3158`，R10 在 `0x2DCC`、`0x2E64`。一段传输代码至少有 146 字节逐字节相同。两项目的取景时间各自保留发布者口径，代码比较显示它们共用相同的 CMD18 传输机制。 [xt3-cfw 快读配方](https://github.com/johnborillo/xt3-cfw/blob/1ac513674cdf533cf106d89f865aaf309bf04c20/firmware/recipes/fast-loader.json.xz) · [R10 差分](https://github.com/Yiliiiiiiii/fujifilm-xt3-r6-firmware/blob/765b3871e079d4f038715b7876a79656cbfacfd6/r10_stock511.x3p) · [R10 恢复 `ffinit` 的源码](https://github.com/Yiliiiiiiii/fujifilm-xt3-r6-firmware/blob/765b3871e079d4f038715b7876a79656cbfacfd6/build_r10.py#L372-L389)

## X-H1 2.15 读取路径

1. **上电和 DDR。** FujiMod 将 X-H1 识别为 X-Processor Pro（Agate）。`ffsys.bin` 两个版本都是 2,048 B，逐字节等于官方 DAT `0x484–0xC84` 左闭右开区段的按位反转，起始四个字为 `FFFFFFFF 00000000 55555555 AAAAAAAA`。它由 Boot ROM 消费为 DDR 配置。X-T3 属于 XP4，Boot ROM 会先运行卡上的 `ffinit.bin`。 [X-H1 机型配置](https://github.com/justjake/fujimod/blob/98e18fef3ba438b17f2c9bde06bc032f284059a9/catalog/bodies/xh1/body.json#L1-L15) · [FujiMod 启动文件约定](https://github.com/justjake/fujimod/blob/98e18fef3ba438b17f2c9bde06bc032f284059a9/crates/recovery/README.md#L34-L48) · [XPP 头定位与打包](https://github.com/justjake/fujimod/blob/98e18fef3ba438b17f2c9bde06bc032f284059a9/crates/recovery/src/rom_sd.rs#L555-L619)
2. **初始文件读取。** FujiMod 说明 XPP 的机身 Boot ROM 在进入 `ffboot` 之前装入完整的常驻镜像。基于同代 GFX 50R 布线的公开模拟器测试从 ROM 开始运行，要求调用者自备 ROM 和卡文件，并断言到达 PC 0 后 RAM 0 的字节与整张 `ffboot` 相等。本地两份镜像的 A32 向量 `0xE59FF018` 从镜像偏移 `0x20` 取复位地址 `0x00103000`，第一处镜像差异在 `0x614000`。这些证据把当前卡文件可执行阶段定位在初始读取之后。 [XPP 恢复设计](https://github.com/justjake/fujimod/blob/98e18fef3ba438b17f2c9bde06bc032f284059a9/crates/recovery/README.md#L105-L123) · [XPP ROM 测试](https://github.com/justjake/fujimod/blob/98e18fef3ba438b17f2c9bde06bc032f284059a9/bindings/python/tests/test_xpp_rom_sd.py#L71-L92)
3. **单扇区、簇链和多块证据。** FujiMod 同代历史 Agate 后置 reader 会调用 ROM 的文件接口。公开二进制中的 `0x100158–0x100200` 根据每簇扇区数和 512 B 块位移沿 FAT 链查询、计算 LBA，`0x100224–0x1002A4` 每次传 `0x200` 给 ROM 读接口，使用对齐缓冲区和 cache 维护。这个 reader 在镜像启动后服务于补充的固件数据读取，当前 `xh1_ultimate` 两份启动文件里没有安装它。公开 XPP SDHCI 模型另有 CMD17/PIO 单扇区测试，通用 SDHCI 模型支持 CMD18/SDMA。初始读整张 `ffboot` 的 ROM 指令以及实际卡的时钟/重试序列未获验证，不能把历史 reader 的 512 B 读接口或模拟器硬件接口当作 X-H1 初始启动的 CMD17/18 流量。 [Agate 历史 reader 提交](https://github.com/justjake/fujimod/commit/5830a28e0261328f9c8f4b3409b8d27a2a9809a9) · [历史二进制](https://github.com/justjake/fujimod/blob/5830a28e0261328f9c8f4b3409b8d27a2a9809a9/crates/recovery/assets/xpp-reader.generated.bin) · [XPP 单扇区测试](https://github.com/justjake/fujimod/blob/98e18fef3ba438b17f2c9bde06bc032f284059a9/crates/emulator-xpp/src/sd.rs#L460-L537) · [通用模型的多块测试](https://github.com/justjake/fujimod/commit/b32a40809e2ef7ffd21b9fbd5848dca33a1fdb68)

### 镜像布局计算

| X-H1 2.15 输入 | 当前文件大小 | 512 B 逻辑扇区数 | 可跳过的对齐长零区 | 其余文件字节 |
| --- | ---: | ---: | ---: | ---: |
| 原版恢复 `ffboot.bin` | 51,232,768 B | 100,064 | 9 段，共 20,738,048 B（40.48%） | 30,494,720 B |
| v1.1.3 `ffboot.bin` | 51,232,768 B | 100,064 | 9 段，共 20,652,032 B（40.31%） | 30,580,736 B |

这是按 X-T3 的段划分规则对现有**文件内容**做的统计。逻辑扇区数与 Boot ROM 真正发出的读命令数是两个不同口径。把文件里的零区直接删掉会移动既定 RAM 偏移，必须有验证过的读取和重建阶段才能使用打包镜像。20.65 MB 也不能直接换算成对现有约 15 秒的节省。 [X-H1 构建文件](https://github.com/cescqh-cloud/xh1_ultimate/blob/1ca525ab88c26b9d4d9b13cd70950f9ea314f263/BUILD.md) · [X-T3 零区规则](https://github.com/johnborillo/xt3-cfw/blob/1ac513674cdf533cf106d89f865aaf309bf04c20/tools/xt3_build.py#L179-L204)

### 可借鉴的接口和障碍

- **移植方向。** 文件分段、连续区段合并、CMD18/SDMA、校验及回退可作为设计参考。X-H1 得先验证 Agate Boot ROM 能否通过已有 SD 启动约定，将小型 `ffboot.bin` 载入并交接，然后读另一个文件。需要确定文件长度和装载地址约束、ROM/SD host 交接状态、可用工作区、DMA 物理地址和 cache 一致性、FAT32 碎片读取，以及失败时能否退出到可恢复状态。FujiMod 的 GFX 50R 测试所用 `0xFFF92000` 和银行偏移 `0x200` 仅是同代参考，未在 X-H1 2.15 的开机读路径独立验证。 [GFX 50R XPP 测试配置](https://github.com/justjake/fujimod/blob/98e18fef3ba438b17f2c9bde06bc032f284059a9/bindings/python/tests/test_xpp_rom_sd.py#L16-L66) · [XP4 专用绑定](https://github.com/justjake/fujimod/blob/98e18fef3ba438b17f2c9bde06bc032f284059a9/crates/recovery/src/xp4/sd_card_fast_read.rs#L60-L83)
- **当前约 15 秒的排查优先级。** 128 GB 物理容量和约 30 GB 的启动分区并不能表明 `ffboot.bin` 是否连续，也无法把偶发变慢归因于碎片、卡读重试或应用初始化。X-T2 的 30 秒绿灯和 X-T3 的 5 秒取景同样不能用来预测 X-H1。

## 复核与下一步

从工作区根目录运行。主路径用 Python 标准库，只读官方 DAT 与现有镜像，输出 SHA-256、DDR 配置来源、A32 复位向量和零区。若已取得上文链接的历史二进制的本地副本，可附 `--historical-reader <文件路径>`，由现有 Capstone 对所列区段反汇编。

```powershell
& ./.analysis-venv/Scripts/python.exe -X utf8 -B ./analysis/sd_boot_research/analyze_xh1_sd.py
```

1. 卡接回电脑后，先记录当前卡的文件系统、簇大小、分区起始位置和两份启动文件的 SHA-256。在管理员终端用 `fsutil file queryextents X:\ffboot.bin` 和 `fsutil file queryextents X:\ffsys.bin` 查看连续区段，盘符换为启动分区。若系统拒绝返回区段，计时表对应字段留空。此步骤只查询。 [Microsoft queryextents](https://learn.microsoft.com/en-us/windows-server/administration/windows-commands/fsutil-file) · [FAT/exFAT 区段查询 API](https://learn.microsoft.com/en-us/windows/win32/api/winioctl/ni-winioctl-fsctl_get_retrieval_pointers)
2. 用当前卡拍摄至少 10 对冷启动，交替记录同卡普通开机与按键进入现有 v1.1.3。固定卡槽、镜头、电池重插方法、性能模式和拍摄设置。用视频帧记录电源拨到 ON、首次可见实时取景和可操作三个时点，后者统一用同一个机身响应。活动灯可作为附加观察。CSV 每行一场，时间差为 `(目标帧 − ON 帧) ÷ fps`，对同一口径汇总中位数、P90 与最大值，保留慢启动和失败。
3. 若同一卡的启动延迟仍显著波动，再选择一张已经能双启动的 FAT32 卡重复相同条件，同时记录两卡文件的区段数。只有取得与 X-H1 匹配的自有 ROM 仿真输入或实机只读 SD 总线记录后，才能直接统计启动的 CMD17、CMD18、FAT 元数据读和重试次数。运行时卡点确认后，再评估可逆的两阶段加载验证。

本轮未接相机或 SD 卡，未创建候选启动镜像。结论基于可追溯的第三方机身记录和本地静态检查。

## 当前启动卡的独立只读测量

卡接入后确认 FAT32、16 KiB 簇，Windows IOCTL 与直接 FAT32 簇链扫描均确认两个启动文件各只有一个连续区段。ffboot 的 3,127 簇连续，两个文件 SHA 与上述 v1.1.3 完全相同，因此当前文件数据碎片不支持作为约 15 秒启动的解释。

使用 Win32 FILE_FLAG_NO_BUFFERING，在 0/8/16/24/32 MiB 偏移各读 1 MiB、轮换请求顺序。512 B / 16 KiB / 32 KiB / 128 KiB 请求的中位速率分别为 2.71 / 16.09 / 18.91 / 19.86 MiB/s。簇大小始终为 16 KiB，这不是改簇大小前后的对比，也不是相机计时。Windows 缓存被绕过，卡内与 USB 桥接缓存未控制。[原始 20 组数据](card_read_benchmark.csv)

卡上 10 个用户文件共 117,677,460 B 已备份并逐文件校验 SHA，系统卷元数据目录除外。没有证据支持为消除碎片而重新格式化；物理相机仍需记录同一终点的冷启动序列。

## 卡的交付状态

以上卡测量是在写入实验版前的 v1.1.3 基线状态。随后原位写入肩屏+逐档帮助组合版，ffboot SHA 为 `4ed7b38d49285f6424c006b2be9dd48345116be062d26e906aa12d8814c1e1e9`。写后完整SHA和两路簇链复核通过，仍是LCN4065起的一段3127簇；原版ffsys、FAT32布局及16KiB簇保持。没有格式化，保留原卡其它用户文件。这次写卡是显示实验准备，未包含启动提速代码。相机真实冷启动和长尾仍待测。
