# Sensor Shift Mosaic 阶段交叉验证

## 决策矩阵

| 阶段 | 状态 | 依据 |
| --- | --- | --- |
| M0 原厂 IBIS 只读逆向 | **BLOCKED（主动控制）** | 静态镜像确认 BIS 命名和诊断/事件/状态引用链，但未找到合法位置控制入口、坐标单位、轴序、限位、位置反馈、曝光期间保持、回中或故障保护证据。 |
| M1 被动遥测与光学基线 | **未启动 / 需协议** | 尚无可证明不改变 IBIS 行为的观察方案；不得先接入相机。 |
| M2 受控位置验证 | **BLOCKED** | 缺少用户明确同意、实验协议、停止条件、原厂恢复流程、独立复核和可证明的安全位移域。 |
| M3 多帧采集状态机 | **BLOCKED** | 依赖 M0/M2 合法控制路径和恢复闭环。 |
| M4 离线拼接原型 | **CONDITIONAL GO** | 19 项离线软件测试通过；仅限合成/离线仿真覆盖保持验证，不能证明真实光学扩幅。 |
| M5 X-Trans RAW 域融合 | **NO GO（当前）** | X-Trans 6×6 CFA 相位、active area、黑/白电平、坏点、镜头阴影校正与 joint reconstruction 均未证明；不得照搬 Bayer 2×2 方案。 |
| M6 机内合成 | **NO GO（当前）** | X-H1 处理器、RAM、DMA/cache、编码与回放数据库证据缺失；不得照搬 A53/NEON 和 56.76 MB 画布方案。 |
| XPan Shift 实拍可行性 | **BLOCKED / NO EVIDENCE** | 无真实位移实拍与光学覆盖测量。 |
| Extended Frame XL 实拍可行性 | **BLOCKED / NO EVIDENCE** | 无二维安全域、四角可达性、连续覆盖和镜头像圈证据。 |
| Full Frame Mosaic | **NO EVIDENCE / 不承诺** | 36×24 mm 只来自几何目标；无 X-H1 实测位移和完整有效光学覆盖。 |

## M0 与 M4 的交叉结论

M0 的静态证据和 M4 的软件结果不能互相替代：

- M0 只证明原厂 2.15 镜像中存在 BIS/IMGSTABI 命名、错误、事件、任务名及状态呈现路径；没有证明可控位移。
- M4 证明一组离线输入在给定 sidecar 位移下能完成配准校核、覆盖 mask、最大居中裁切和分块融合；没有证明这些位移来自 X-H1 传感器。
- 因此当前唯一可继续的工作是离线软件复核和安全协议设计；任何“扩幅成功”的结论都必须等待真实捕获。

## 关键证据链

### 原厂固件

- 官方 FWUP0015.DAT SHA-256 `98187635e5b3e8356fbd9ad91d2d9b45863f2b451d8ce04f3a418d06e99646d0`
- 解包纯镜像 xh1_pure.bin SHA-256 `39043b6c34a90cfb8d6a678557466549b930c7519889c64ba12d348abe87abd6`
- FujiMod xh1 2.15 catalog 6/6 `code_check` 锚点验证通过，确认纯镜像文件偏移等于 VA。
- BIS 字符串和 enum-dispatch `MOVW/MOVT` 引用链存在；直接 `u32` 指针和 PC-relative literal load 对主要 BIS 字符串为零结果。
- `A_SYS_BIS_CONTROL 0xf02d1c` 在 `0x10d5c54` 有直接表指针。
- 没有可证明安全的控制命令、位移单位、轴序、机械/软件限位、反馈或回中路径。
- OM-3 的 `0x61860775..0x61860793` 未在本镜像出现；`0x1133f..0x1135b`、`12500`、`3000`、`4500` 仅有无语义的偶发现值，不能迁移。

### 离线拼接

- 固定上游 commit `8ca4f8fd5d1c4d9b8bf6ff8217676509b5bc8083`，Apache-2.0；NOTICE 和 11 个研究文件已记录 SHA-256。
- 本仓库独立实现了 RGB sidecar 拼接原型，未复制 OM-3 控制器数值、Bayer/A53 实现或原厂数据。
- 覆盖来自帧足迹，输出有真实源覆盖 mask；低纹理、重复帧、错误 sidecar、旋转/视差、覆盖缺口被拒绝；不补边、不插值冒充扩幅。
- 验证命令 `python -m pytest -q xh1_computational_engine/tests`，结果 `19 passed`。
- 上游 PC reference stitcher 的 `3 passed` 只说明其参考代码可运行，不说明相机能力。

## 放行条件

进入真机 M1/M2 之前，必须同时满足：

1. 用户书面明确同意真机实验范围。
2. 有完整实验协议、停止条件、异常/低电量/过热/镜头变化处理、回中确认和原厂恢复流程。
3. 有独立复核；只使用已证明属于原厂正常工作的范围，不扫端点、不绕过限位。
4. 证明状态/位置数据来源与曝光期间实际位置相关，ACK 不等于到位。
5. 每组保留原片、sidecar、覆盖 mask、实测位移、有效面积、裁切系数、接缝/重影、耗时、内存和失败日志。
6. 实测与模拟分开标注；任何画幅命名只按实际有效光学覆盖决定。

## 安全边界复核

本阶段没有连接或驱动相机，没有写机身 Flash，没有修改 IBIS MCU 固件、出厂校准或 NVRAM，没有机械端点扫描，没有绕过限位，没有复制 OM-3 参数。离线测试产生的输出均为软件仿真，不构成实拍证据。

完整证据见：

- `docs/research/sensor-shift/m0-ibis-reverse.md`
- `docs/research/sensor-shift/m0-evidence.json`
- `docs/research/sensor-shift/m4-offline-stitch.md`
