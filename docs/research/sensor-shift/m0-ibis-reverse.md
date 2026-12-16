# M0：X-H1 原厂 IBIS 只读逆向

## 结论

- **M0 主动位移控制结论：BLOCKED。**
- 静态固件证据只证明 X-H1 2.15 中存在命名完整的 BIS/IBIS 子系统，以及错误、事件、任务名和诊断字符串引用链。
- 没有找到合法位置控制入口、坐标单位、轴序、机械/软件限位、曝光期间位置保持、位置反馈、回中/故障保护、校准或 NVRAM 参数语义。
- 没有连接相机，没有驱动 IBIS，没有写机身 Flash，没有修改 IBIS MCU/校准/NVRAM，没有做机械端点扫描。
- 不得把 OM-3 的地址、命令、默认中心值、±3000/±4500 实验位移或等待时间移植到 X-H1。
- 现有证据不足以证明 XPan、Extended Frame XL 或 Full Frame 可行。

## 来源与镜像

研究目标来自 issue #5：在 FUJIFILM X-H1 2.15、X-Trans III 23.5×15.6 mm、6000×4000 条件下，判断传感器位移扩幅的技术可行性。

| 项目 | 值 |
| --- | --- |
| 官方升级包 | `C:/Users/cescq/AppData/Local/Temp/FWUP0015.DAT` |
| 官方包大小 | 54,407,600 字节 |
| 官方包 SHA-256 | `98187635e5b3e8356fbd9ad91d2d9b45863f2b451d8ce04f3a418d06e99646d0` |
| 解包纯镜像 | `C:/Users/cescq/AppData/Local/Temp/xh1_pure.bin` |
| 纯镜像大小 | 51,232,768 字节 |
| 纯镜像 SHA-256 | `39043b6c34a90cfb8d6a678557466549b930c7519889c64ba12d348abe87abd6` |
| 解包方法 | 仓库 `build_fastboot.py` 的 `unpack_pure_flash_215()` |

**来源边界：**`xh1_pure.bin` 是由官方 DAT 经仓库脚本生成的纯机身 Flash 映像，未证明与 BUILD.md 中 FujiMod Recovery 生成的原版 `ffboot.bin` 逐字节相同。BUILD.md 记录的原版 `ffboot.bin` SHA-256 为 `fb00fe1ad3b76ed228fe949d2cf4479a9b6307ca7cbfd8829c6179cb28f063c0`。本机另有一个非权威 `ffboot.bin`：`C:/Users/cescq/Documents/xwechat_files/cesc408130863_00ee/msg/file/2026-12/ffboot.bin`，大小 196,608 字节，SHA-256 `90324ba84e256b783a99e054a97ccdcdf8846dde8b502b969a030975057971bd`，向量重置 `0x24000`；它不是 51 MB 原版，不作为权威依据。

## 地址模型与验证方法

在本纯镜像中，**文件偏移等于 VA**。FujiMod xh1 2.15 catalog 的 6/6 `code_check` 锚点在该镜像上验证通过。例如：

- `0x00d24c04` = `06 00 a0 e1` → `mov r0, r6`
- `0x00c13aec` = `7c 0d 06 e3 f1 00 40 e3` → `movw r0,#0x6d7c; movt r0,#0xf1`

未发现需要额外 code base、地址 masking 或 `0x61800000` 一类 OM-3 地址重定位的证据。

重要段范围：

| 段 | 范围 |
| --- | --- |
| loader | `0x00000000..0x00040000` |
| seg0 | `0x00b51000..0x010ed000` |
| seg1 | `0x0156d000..0x01d03000` |
| seg2 | `0x02658000..0x030dc000` |

官方 DAT 段表：

| sid | dest | len | flash | alloc | comp |
| --- | ---: | ---: | ---: | ---: | ---: |
| 0 | `0x40000` | `0x1bb00` | `0x60000` | `0x20000` | 0 |
| 1 | `0x1e0000` | `0x433af8` | `0x1570000` | `0x440000` | 0 |
| 2 | `0x6f0000` | `0x90330` | `0x1b30000` | `0xa0000` | 0 |
| 3 | `0x950400` | `0x392c0` | `0x130000` | `0x40000` | 0 |
| 4 | `0xa50400` | `0x392c0` | `0x1b0000` | `0x40000` | 0 |
| 5 | `0xb51000` | `0x59c000` | `0x230000` | `0x2a0000` | 1 |
| 6 | `0x156d000` | `0x796000` | `0x4d0000` | `0x430000` | 1 |
| 7 | `0` | `0x796000` | `0x900000` | `0xa90000` | 0，解包特殊映射到 `0x2658000` |

纯镜像分段哈希：

| 起点 | 大小 | SHA-256 |
| ---: | ---: | --- |
| `0x00000000` | 262,144 | `2f6276a812fa218f51f0f5b2ab5d73d8afbdcb6724b4517242877116ba0acd44` |
| `0x001e0000` | 400,120 | `bcb1a3a8e4d53cb8980ef293c4d7207336c9cbb4cd1989997ac973aa1ceb9b54` |
| `0x006f0000` | 590,640 | `6a36069108e76d2c549218ab57f6623967b7529338b02d9c52e0f2634783590d` |
| `0x00950400` | 234,176 | `e83d68ad18d4dd7ee6026754a1b89c99782dc69da3d194a2d02dc15f42f9b422` |
| `0x00a50400` | 234,176 | `7e324b3a7354d9e89b4b5cefa93a6784ab908d44119b9b9f862f7e86375d81e4` |
| `0x00b51000` | 5,881,856 | `7848952fb582d2b72b2ee74e5451f650baf8f2f58a52e158963a179e4313cdaa` |
| `0x0156d000` | 7,954,432 | `b810f24f16856b7e11ed0d387af100a89cd49a63b63d7c508be129a546feb851` |
| `0x02658000` | 7,954,432 | `878e7b302a80964cce0651b0ca384f9e2280b74e057566371abcb43360f3600e` |

## 字符串证据

BIS/IBIS 相关字符串位置：

- `UI_ERR_BIS_COMMUNICATION_ERROR` `0xe8e288`
- `UI_ERR_BIS_CONTROL_ERROR` `0xe8e2a8`
- `BIS_POWER_ON` `0xe8f5c4`
- `BIS_POWER_OFF` `0xe8f5d4`
- `UI_EXE_SYS_BIS_CONTROL` `0xe9e124`
- `TSK_IMGSTABI` `0xeae624`
- `TSK_BISCOM` `0xeae8c8`
- `TSK_BISW` `0xeae8d4`
- `ERR_BIS_COMMUNICATION_ERROR` `0xebf964`
- `ERR_BIS_CONTROL_ERROR` `0xebf980`
- `UI_LIBAPI_SYS_BIS_CONTROL` `0xec4ca0`
- `UI_EVTID_SYS_BIS_CONTROL` `0xef3d90`
- `A_SYS_BIS_CONTROL` `0xf02d1c`
- `$INFO_REC boBisErr` `0xf07711`
- `$INFO_REC boBisCommunicationErr` `0xf07731`
- `biscom` `0xf09bf8`
- `biswatch` `0xf09c00`
- `IMGSTB_S` `0xf09c0c`
- `IMGSTB_E` `0xf09c18`
- `IBW_S` `0xf09be0`
- `IBWAIT` `0xf09be8`
- `IBW_E` `0xf09bf0`
- `RECCONT: IMGSTABI_OS_ERROR` `0xf0a2f8`
- `BIS_BO_S` `0xf0bc2c`
- `BIS_BO_E` `0xf0bc38`
- `biscomtsk fail` `0xe791ec`
- `biscom fail` `0x10dd7a0`
- `biscom error` `0x10dd7e0`
- `sys_bis_reset()` `0x1b25ee4`
- task ID `BCOM` `0x1bbbe74`
- task ID `BISW` `0x1bbbe80`
- `fSta_S` `0x987aa8`
- `fSta_E` `0x987ab0`
- `fEnd_S` `0x987ab8`

这些字符串证明子系统和诊断类别存在，但不证明控制协议、位移量或曝光同步语义。

## 代码引用与调用链

这些字符串大多不是通过 literal pool 或对齐 `u32` 指针引用，而是由生成的 enum-dispatch switch stub 使用 `MOVW`/`MOVT` 把字符串地址装入 `r0`，再跳到公共尾部。直接 `u32` 指针和 PC-relative literal load 扫描对主要 BIS 字符串均为零结果。唯一明确直接表指针是 `A_SYS_BIS_CONTROL 0xf02d1c` 在 `0x10d5c54`，相邻字节为 `1c2df000 302df000 442df000 582df000`。

已确认的引用片段：

### UI 错误名

- `0xb6c548`: `88020ee3 e80040e3 090100ea` = `movw r0,#0xe288; movt r0,#0xe8; b 0xb6c97c` → `UI_ERR_BIS_COMMUNICATION_ERROR`
- `0xb6c554`: `a8020ee3 e80040e3 060100ea` → `UI_ERR_BIS_CONTROL_ERROR`
- dispatcher `0xb6c02c`；selector `0x1c` / `0x1d` 分别在 `0xb6c11c` / `0xb6c124` 比较。未找到该入口的直接 BL 调用者；可能经间接诊断路径到达。

### 电源键名

- `0xb6f4ec`: `c4050fe3 e80040e3 5e0300ea` → `BIS_POWER_ON`
- `0xb6f4f8`: `d4050fe3 e80040e3 5b0300ea` → `BIS_POWER_OFF`
- dispatcher `0xb6cf80`；selector `0x4023` / `0x4024` 在 `0xb6dae0` / `0xb6daec`。
- caller `0xc17fe4` 依次调用 `0xb6cf80`、`0xb93790`、`0xb92354`、`0xbc8d8c`，属于诊断/错误标签解析路径，不是执行器控制。

### 系统动作

- `0xb7ca30`: `24010ee3 e90040e3 9b0800ea` → `UI_EXE_SYS_BIS_CONTROL`
- dispatcher `0xb7ab1c`；selector `0x1a` 在 `0xb7abfc`。
- caller `0xc15704` 传入 `r0=0xef4d74`、`r1=0xf02e90`、`r2=BIS action string` 给 `0xc4d994`，更像 UI 事件/消息格式化。

### 任务名

- `0xb889f8`: `24060ee3 ea0040e3 d00000ea` → `TSK_IMGSTABI`
- `0xb88c20`: `c8080ee3 ea0040e3 460000ea` → `TSK_BISCOM`
- `0xb88c2c`: `d4080ee3 ea0040e3 430000ea` → `TSK_BISW`
- dispatcher `0xb881b0`；selector `0x4d`、`0x7b`、`0x7c`。caller `0x2668690` 读取 `0x12182b8 + 0xca5c`，把结果用于格式化状态/显示。证明命名和状态呈现，不证明 BIS 算法本体。

### 错误日志、UI API、事件

- `0xb92908`: `64090fe3 eb0040e3 040000ea` → `ERR_BIS_COMMUNICATION_ERROR`
- `0xb92914`: `80090fe3 eb0040e3 010000ea` → `ERR_BIS_CONTROL_ERROR`
- dispatcher `0xb92354`；selector `0x903a` / `0x903b`
- `0xb96e68`: `a00c04e3 ec0040e3 010000ea` → `UI_LIBAPI_SYS_BIS_CONTROL`；selector `0x21`
- `0xbc8748`: `900d03e3 ef0040e3 8a0100ea` → `UI_EVTID_SYS_BIS_CONTROL`；selector `0x01200000`
- event callers `0x16ad9a4` / `0x16ad9c4` 从 `0x1377208` 字段格式化事件参数。

### 未证明的候选表

`0x950400` 和 `0xa50400` 看起来是代码指针字表，首项包括 `0x96777c`、`0x978d00`、`0x966e40`、`0x967004`、`0x966ec4`，A 系列变体包括 `0xa6777c`、`0xa78d00`、`0xa66e40`。`0x96777c` 写 `0x9bfe20/0x9bfe21`、`0x9bfe18`、`0x9bfe1c`，构造 `{0x30,0x58}`，调用 `0xd37bc8`，注册响应描述符，且出现字符串 `media`。这些更像通用 serial/SIF 基础设施线索；**没有证据证明它们是 BIS 协议**。

## 缺失证据

以下项目在本轮静态分析中均无可靠证据：

- 合法的位置控制入口或可调用的位移 API
- 命令 payload、响应解析、ACK 与实际到位之间的关系
- X/Y 轴序、坐标单位、原点语义和默认中心值
- 机械限位、软件限位及任何安全边界
- 曝光开始/结束与传感器位置的同步
- 曝光期间位置反馈或位置保持
- 独立回中、故障保护、错误恢复流程
- 校准数据、NVRAM 字段和可读状态语义

`IBW_S / IBWAIT / IBW_E`、`BIS_BO_S / BIS_BO_E`、`fSta_S / fSta_E / fEnd_S` 只作为字符串存在；未找到对齐 `u32` 指针、PC-relative literal load 或 `MOVW/MOVT` 代码引用。缺失引用不等于功能不存在，但当前不能作为任何控制或同步结论的依据。

## OM-3 参数不可迁移

- OM-3 主处理器光学检查地址 `0x61860775..0x61860793` 在本镜像中按字节不存在。
- `0x1133f..0x1135b` 只作为递增数值序列出现在 `0x10a662c..0x10a669c`，与 BIS 代码无关联。
- `12500` (`0x30d4`)、`3000` (`0xbb8`)、`4500` (`0x1194`) 等数值在镜像别处有偶然出现，但没有 BIS xref 或语义关联。
- OM-3 的 Y/X1/X2 通道、`23 XX XX YY YY` 包、默认中心、工厂检查位移、300 ms 等待、AA 策略、状态和恢复设计均不得移植到 X-H1。

## 决策与前置条件

**M0：BLOCKED。** 只读逆向仅支持“存在 BIS 命名和诊断链”，不支持“存在可安全使用的主动位移控制路径”。

进入 M1 被动遥测前，需要明确：不写入、不控制、不修改限位、不影响正常拍摄，只观察自然 IBIS 行为及可公开/只读状态。进入 M2 前，需要用户明确同意、书面实验协议、位移边界、停止条件、原厂恢复流程、独立复核和真实光学覆盖测量。缺少这些条件，不得主动驱动传感器，也不得据理论位移宣称画幅扩展。
