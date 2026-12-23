# M4：离线拼接原型

## 状态

- 原型状态：CONDITIONAL GO，仅限离线软件仿真和覆盖保持验证。
- 相机状态：BLOCKED。没有连接相机，没有执行位移控制，没有写入机身 Flash。
- 画幅结论：NO EVIDENCE。软件测试中的扩幅来自几何平移模型，不是 X-H1 实拍光学覆盖证据。

## 输入来源与 License

上游为 Nostalgia-OM，固定提交 `8ca4f8fd5d1c4d9b8bf6ff8217676509b5bc8083`，Apache-2.0。核查过的本地副本 SHA-256：

| 文件 | SHA-256 |
| --- | --- |
| README.md | `58b202dd1c7c438a08490061c59df99f45bb283e5476798672677a67f79bae6e` |
| research/is-step_A3_CONTROLLER.md | `bb525f850855751c6998bb3a1c0e44835ed353a0ad7b5bd066f16eff4c94b5e0` |
| docs/dev/IBIS_AND_SHIFT_PITFALLS.md | `8ca2d7b26dcccdd767e78a1b239c26ab1c60eb72780ceed56608a2b910d3606d` |
| firmware/experimental/shift-mosaic_README.md | `3946df4551c58ea1bff88667a82ff8fdea4d5dd8d8e76b4be49b33c2543de88b` |
| research/shift-mosaic/stitch.py | `379c5a3567df742e33d85a285574bbb950d40405a9c2fef3a628610e36103502` |
| research/shift-mosaic/test_stitch.py | `ee1b31c18aa7e1571240e899310dc3dbe1e23170604d269e5b4c028bcef92992` |
| tools/a53/shift/s2_v21_core.h | `caa6b12d69f337acca821482c546b7d7108892c68810496c61bbc7ad8a126dcd` |
| tools/a53/shift/s2shift64.c | `e64521a9e5c082d1f25110a50be1cca42e899fe4affcf020ee43eccee219de27` |
| tools/a53/shift/s2_v21_stream.h | `f865eea54a9cadf28f95438cac9700635ea9a028320174eb78ca78696c5442a1` |
| tools/a53/shift/test_pc_stream.c | `2842b2e8ce4fc2e839773c749cadccf16e9866270bb931af51cce70b172b66a0` |
| LICENSE | `cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30` |
| NOTICE | `a0d0bec6cc9be0ef35c48dbd29eac1b8e6fb74470f09e950e827508b45b51a2c` |

NOTICE 说明该项目基于 Caduceus/caduceus-ep7，并包含字体、样例和依赖例外。M4 借鉴的是通用验证流程和状态机教训，不复制厂商数据、控制器参数或固件。若未来把借鉴的代码实体带入仓库，必须在此记录来源、修改说明和 Apache-2.0 归属；当前实现是独立编写的 RGB 原型。

## 已借鉴的思想

- 先用纹理配准证明输入不是重复帧。
- 拒绝低置信度配准、旋转、视差或运动内容，不把理论平移当作事实。
- 用帧足迹（footprint）求保守覆盖，并输出二值真实源覆盖掩码。
- 只在覆盖内寻找目标宽高比的最大居中裁切，不插值、不补黑边、不伪造边缘。
- 分块处理重叠帧，保留每个输出像素的真实来源计数。

## 未移植到 X-H1 的实现

- OM-3 A53 控制链、串口包、默认中心值、±3000/±4500 工厂检查量、等待时间和状态机：全部未移植。
- `s2_v21_core.h` 的 BAYER12、`5208×3912`、stride `8576`、`6048×4680` / `6048×2224`、2 px Bayer 对齐、四通道增益/暗角匹配、DP seam、220 px border fade 和 Wiener merge：全部未移植。X-H1 是 X-Trans III 6×6 CFA，与 Bayer 2×2 假设不兼容。
- `s2shift64.c` 的 A53/NEON、`/dev/mem`、56,760,832 字节画布、ORF 流式读取、cache clean、DNG/JPEG 输出路径：全部未移植。X-H1 的 CPU、内存、CFA、文件格式的验证均缺失。
- 上游实验位移量、9 帧和 XPan 状态机：只作为流程资料，不构成 X-H1 可行位移证据。

## 当前实现

包位置：`xh1_computational_engine/`。

命令行：

```text
python -m xh1_computational_engine.stitch_cli SIDECAR.json -o OUT.png \
  [--report REPORT.json] [--mask MASK.png] [--check-offsets]
```

Sidecar schema：

```json
{
  "aspect": [65, 24],
  "frames": [
    {"path": "frame0.png", "offset": [0, 0]},
    {"path": "frame1.png", "offset": [35, 0]},
    {"path": "frame2.png", "offset": [-35, 0]}
  ]
}
```

相对路径按 sidecar 所在目录解析。`--check-offsets` 会用纹理配准和平移残差验证 sidecar；未指定时 sidecar 位移保持未验证。`alpha_composite` 支持行分块、相对曝光估计、径向暗角反向校正和运动区域回退，报告只记录实际应用的增益与运动像素数。`save_frame` 可写 PNG/JPEG 或最小未压缩 16-bit RGB TIFF；`save_mask` / `read_mask` 写读二值覆盖 PNG。CLI 拒绝覆盖已有输出。

## 验证

在 worktree 根目录执行：

```text
python -m pytest -q xh1_computational_engine/tests
```

结果：`19 passed`，无失败。

实现文件 SHA-256：

| 文件 | 行数 | SHA-256 |
| --- | ---: | --- |
| `__init__.py` | 3 | `875cbc9c4ceb44ebd15eea8893ef7e32cd11596dca68dcc1f20012242dd8b174` |
| `stitch.py` | 455 | `0f4c7c6bd2e98406aa6746ac12a78a852be8b7bc09ed6fab02a3d1ff80f95f8d` |
| `stitch_cli.py` | 75 | `269f84d342661e84854a43d77969004f51d8f2de78ab4f9816a93bacb1b3b783` |
| `tests/test_stitch.py` | 49 | `0bdb9ed364ca36ea14b0c4597b79d93aa74f56c37905aa00f20bad29c984b4d9` |
| `tests/test_pipeline.py` | 57 | `1d06bf147818bebe9bd90a3e43d8850b0b234d017fceca2ba3d5a09f007a81eb` |
| `tests/test_m4_production.py` | 201 | `642b6f83a2fbeb9f218bc2f4bfe40338766885e6069131563e2322a59b9803c6` |

另对固定提交的上游 PC reference stitcher 做过独立 smoke test：将 `/tmp/research_shift-mosaic_stitch.py` 复制为 `/tmp/stitch.py` 后运行上游测试，结果 `3 passed`。该结果只证明上游参考实现可运行，不证明 X-H1 相机或光学系统可扩幅。

## 证据等级

- HIGH：本仓库测试的确定性合成输入、覆盖掩码、CLI 写入/防覆盖行为。
- HIGH：固定上游提交的哈希、License/NOTICE、源码中明确写出的 OM-3/A53 假设。
- MEDIUM：配准与平移残差拒绝错误 sidecar/旋转输入的软件行为；依赖测试纹理，不等同任意真实场景。
- NONE：X-H1 实拍扩展覆盖、机械合法位移、曝光期间位置保持、XPan 或全画幅输出能力。

## 结论与下一步

M4 可以作为离线覆盖保持拼接原型继续存在，但输出只能标注为仿真。真正的画幅扩展判断需要：M0 找到合法只读控制边界；M1 完成被动遥测；M2 在用户同意、实验协议、停止条件、原厂恢复流程和独立复核下取得真实位移实拍；再由 M4 对这些实拍做配准和覆盖测量。缺少任一环节，不得宣称 XPan、Extended Frame XL 或 Full Frame 可行。
