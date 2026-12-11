# `.xh1theme` v1 开放主题格式规范（frozen）

> **状态：格式已冻结（2026-12-10）。** 本文件是 `.xh1theme` v1 的规范来源；实现见
> [tools/open_theme_format.py](../../../tools/open_theme_format.py)（固件仓库，权威实现）与
> Link 仓库 `app/src/main/java/com/xh1ultimate/link/theme/ThemePackage.kt`（Android 端实现）。
> 两者通过 golden vector 逐字节互认，见 §9。

---

## 1. 设计边界（先读这一段）

| 边界 | 约定 |
| --- | --- |
| 导入时机 | **仅构建时**。`.xh1theme` 是 `build_sd.py` / `patch_xh1_ultimate.py` 的输入，不是相机运行时读取的插件 |
| 运行时读取 | 相机**不**从 SD 卡加载主题包，**不**通过 PTP/MTP 接收主题包 |
| 机身 Flash | 主题资源只写入构建出的 `ffboot.bin`（SD 启动镜像），**0 字节写入机身 Flash** |
| 菜单 / NVRAM | **不新增**菜单项或 NVRAM 字节；复用 S3 原生「复古胶卷肩屏」开关 |
| 原厂字模表 | 不修改原厂字模描述符表 `0x0102D724` 的既有条目；主题描述符追加在扩展区间 |
| Link 端 | 只写本地文件；不连相机、不上传、不自动安装 |

---

## 2. 容器

- 标准 ZIP 容器，扩展名 `.xh1theme`。
- **全部条目 `STORED`（method 0）**，不允许 deflate 或任何压缩。
- 条目时间戳固定为 **2026-01-01 00:00:00**（DOS time `0x0000` / date `0x5C21`）。
- `external_attr` 固定为 **`0x01A40000`**（即 `0o644 << 16`）。
- 其余 ZIP 头字段同样固定（golden 实测）：`create_system = 0`、`extract_version = create_version = 20`、
  `flag_bits = 0`、`internal_attr = 0`、`extra = b""`、`comment = b""`。
- 条目顺序固定：`manifest.json` → `resources/<id>.bin`…（按 `id` 升序）→ `SHA256SUMS.txt`。
- 允许的条目名**只有**三种：`manifest.json`、`resources/<digits>.bin`、`SHA256SUMS.txt`。
  拒绝绝对路径、`\`、`..` 路径段、重复文件名、任何其它条目（含 `previews/`）。
- 写出结果必须**逐字节可复现**：同 manifest + 同位图 → 同文件字节。
- golden 包共 **3 个条目、3,081 B**（无 ZIP 注释、无 extra 字段）。

> **注意**：`previews/` 目录在 v1 中**不存在**。预览图由 `tools/compile_open_theme.py preview`
> 单独导出为仓库内 PNG，不进入包内。

---

## 3. 位图资源

- 画布固定 **128×128**，位深 **1 bpp**，**MSB-first**，行主序。
- 每行 `stride = 16 B`，整幅恰好 **2,048 B**。
- 位寻址：像素 `(x, y)` 位于字节 `y * 16 + (x >> 3)` 的第 `7 - (x & 7)` 位（MSB = x 的低位端）。
- `bit = 1` 为**前景（墨色）**，`bit = 0` 为**背景（纸色）**。预览与机身渲染一致。
- 位图是**整屏**资源，固件不做运行时任意矩形合成。

### 曝光保留区

`options.exposure_bar = true`（默认）时，机身在 `x = 0..127, y = 84..114` 实时绘制
`SHUTTER / F-STOP / ISO` 三栏曝光叠层。资源位图在该区域必须**全 0**。

- `manifest.exposure_rect` 默认为 `[0, 84, 128, 31]`（即 x=0, y=84, w=128, h=31 → 覆盖 y=84..114）。
- **写出端与解析端各自独立校验一次**：违反即拒绝（`pack_theme` 与 `parse_theme` 都会报错）。
  这样即使包由第三方生产者手工拼装，也无法绕过保留区约束。
- `exposure_bar = false` 时不校验保留区，位图可铺满整屏（此时固件不再叠画曝光三栏）。

---

## 4. `manifest.json`

- **canonical JSON**：键升序、紧凑无空白（`separators=(",", ":")`）、UTF-8、**不转义非 ASCII**。
- 顶层字段集合**固定且必需**，出现未知字段即拒绝。

```json
{
  "canvas": {"bit_depth": 1, "height": 128, "msb_first": true, "width": 128},
  "fallback": {"disabled": "stock", "unmapped_mode": "builtin_vintage"},
  "firmware": {"model": "X-H1", "profiles": [20, 22], "version": "2.15"},
  "format": "xh1-open-theme",
  "name": "handwritten-demo",
  "options": {"exposure_bar": true, "exposure_rect": [0, 84, 128, 31]},
  "resources": [
    {
      "crc32": "c019421a",
      "file": "resources/1.bin",
      "film_count_mask": 3,
      "id": 1,
      "kind": "film_bitmap",
      "mode_id": 19,
      "raw_size": 2048,
      "sha256": "57a10e18f6a6015047a84d276f22c4ef155a73edc29be330bb9050b8debe7c96"
    }
  ],
  "version": 1
}
```

### 4.1 顶层字段校验

| 字段 | 约束 |
| --- | --- |
| `format` | 必须为 `"xh1-open-theme"` |
| `version` | 必须为 `1`（非 1 即拒绝，不做前向兼容） |
| `name` | `^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$`，长度 1..64 |
| `firmware.model` | 必须为 `"X-H1"` |
| `firmware.version` | 必须为 `"2.15"` |
| `firmware.profiles` | `[20, 22]` 的**非空子集**，不可重复 |
| `canvas.width/height` | 必须为 `128 / 128` |
| `canvas.bit_depth` | 必须为 `1` |
| `canvas.msb_first` | 必须为 `true` |
| `options.exposure_bar` | 布尔值 |
| `options.exposure_rect` | `[x, y, w, h]`，整数、非负，且 `x+w ≤ 128`、`y+h ≤ 128` |
| `fallback.disabled` | 必须为 `"stock"` |
| `fallback.unmapped_mode` | 必须为 `"builtin_vintage"` |
| `resources` | 数组，长度 `1..22` |

### 4.2 资源条目校验

| 字段 | 约束 |
| --- | --- |
| `id` | 整数 `1..22`，包内不可重复 |
| `kind` | `"film_bitmap"` / `"logo_baked"` / `"signature_baked"` / `"pixel_art"` |
| `mode_id` | 整数 `0..24`，或 `null`（保留资源，v1 构建不导入） |
| `film_count_mask` | 整数 `1..3`；bit0 = 20 档，bit1 = 22 档；不得出现 bit2+ |
| `file` | 必须恰好为 `"resources/<id>.bin"` |
| `raw_size` | 必须为 `2048` |
| `crc32` | 8 位小写十六进制，必须同时匹配 ZIP 条目 CRC32 与 bitmap 内容 |
| `sha256` | 64 位小写十六进制，必须同时匹配 bitmap 内容与 `SHA256SUMS.txt` |

附加规则：

- **profile 引用闭合**：`film_count_mask` 中置位的 bit，其对应的 profile 必须出现在
  `firmware.profiles` 中，否则拒绝（例如只声明 `[20]` 却带 `mask=3` → 拒绝）。
- **同一 `(mode_id, film_count_mask)` 组合不可重复**。
- 同一个 `mode_id` 在同一次构建档位下不可重复（由 `patch_xh1_open_theme.py` 在构建期再校验一次，
  因为 `mask` 不同但同 `mode_id` 的两条资源在单档构建里会冲突）。

### 4.3 MODE 编号对照（22 档）

| MODE | 胶片 | 20 档 |
| ---: | --- | :---: |
| 0 | PROVIA | ✓ |
| 1 | ASTIA | ✓ |
| 3 | VELVIA | ✓ |
| 5 | SEPIA | ✓ |
| 7 | BW | ✓ |
| 8 | BW_R | ✓ |
| 9 | BW_YE | ✓ |
| 10 | BW_G | ✓ |
| 11 | PNS | ✓ |
| 12 | PNH | ✓ |
| 13 | CC | ✓ |
| 14 | ACROS | ✓ |
| 15 | ACROS_R | ✓ |
| 16 | ACROS_Y | ✓ |
| 17 | ACROS_G | ✓ |
| 18 | ETERNA | ✓ |
| 19 | NC | ✓ |
| 20 | EB | ✓ |
| 21 | NN | ✓ |
| 22 | RA | ✓ |
| 23 | FC | ✗ |
| 24 | P4 | ✗ |

MODE 2、4、6 不存在。MODE 22（RA）与 MODE 15/16/17（ACROS 滤镜）严格分开。

---

## 5. `SHA256SUMS.txt`

- ASCII，每行 `<64 位小写十六进制>  <文件名>\n`（**两个空格**分隔）。
- 条目集合必须恰好等于 `{manifest.json} ∪ {resources/<id>.bin …}`，不多不少。
- 每个摘要必须与实际内容一致（`manifest.json` 按**包内原始字节**计算，而非重新序列化结果）。

---

## 6. 解析端拒绝清单

解析器（Python 与 Kotlin）必须拒绝下列全部情况；单测逐一覆盖：

1. 非法 ZIP / 截断包。
2. 条目顺序不是 `manifest.json … SHA256SUMS.txt`。
3. 任何非 STORED 条目。
4. 重复文件名、非法条目名、路径穿越、隐藏条目。
5. 条目列表与 `manifest.resources` 不一致。
6. `format` / `version` 不匹配。
7. `model` / `version` / `profiles` 不匹配。
8. 画布尺寸 / 位深 / 位序不匹配。
9. `fallback` 不匹配。
10. manifest 出现未知字段或缺字段。
11. `id` 越界 / 重复；`mode_id` 越界；`film_count_mask` 越界或含 bit2+。
12. `file` 与 `id` 不对应；`raw_size != 2048`；位图实际长度不等于 2048。
13. `crc32` / `sha256` 格式错误或与内容不匹配。
14. `SHA256SUMS.txt` 非 ASCII、行格式错误、条目集合不匹配、摘要不匹配。
15. `film_count_mask` 指向未声明的 profile。
16. 同一 `(mode_id, mask)` 重复。
17. `exposure_bar=true` 时曝光保留区含前景像素（**解析期独立校验**）。

---

## 7. 构建期行为（固件侧）

### 7.1 CLI

```bash
python build_sd.py --stock-sd <stock> --gfx-dat <GXUP0001.DAT> --out <out> \
    --experimental-classic-lcd --experimental-open-theme \
    --theme-package examples/open_theme/demo.xh1theme
```

- `--experimental-open-theme` **必须**与 `--experimental-classic-lcd` 同开，且
  `--classic-lcd-mode` 不得为 `diag`，否则直接报错。
- `--experimental-open-theme` 关闭时，输出与同配置 HEAD 构建**逐字节一致**（已复核）。
- 未提供 `--theme-package` 时报错。
- 主题包在构建入口即被 `parse_theme` 严格校验，非法包不会产生任何镜像。

### 7.2 资源布局

| 项 | 值 |
| --- | --- |
| 自定义 glyph 起址 | `0x212`（S3 曝光字模占 `0x1FB..0x211` 之后） |
| 描述符 | 8 B/资源：`<u8 w=128, u8 h=128, u16 0, u32 ptr>`，写入 `SEG0_TAIL_CAVE` |
| Entry2 指针表 | 4 B/资源，紧跟内置 vintage 包之后 |
| LZ77 流 | 每个资源一条独立流，与内置包共用 `build_fastboot.lz_compress` |
| MODE→slot 映射 | 25 B + 3 B 填充（`0xFF` = 未映射），写入 `SEG1_RO_CAVE` |
| 解压缓冲 | `0x030DB300..0x030DBB00`（2,048 B），与内置共用 |
| 缓存 tag | `0x030DB2FC`；内置 `slot+1`，自定义 `0x10000000` 或上 `slot+1` |

tag 命名空间分离是为了避免「内置 slot 与自定义 slot 编号相同 → 消费者误判缓存命中 → 串图」。

### 7.3 运行时选择与回退

```
复古胶卷肩屏开关 = 关                      → 100% 原厂肩屏
开关 = 开 + 非静态拍照 / 录像 / 回放 / 菜单
        / 非 P·S·A·M / 空上下文 / 未知 MODE → 原厂路径
开关 = 开 + MODE 命中主题映射              → 主题位图（+ 曝光叠层，若 exposure_bar）
开关 = 开 + MODE 未映射                    → 内置 vintage 标签（现有 S2/S3 行为）
```

调度钩子在任何越界 / 未映射 / 空指针情况下都跳回内置 glyph 分支，**不做部分绘制**。

### 7.4 空间预算

来自 [scripts/audit_theme_caves.py](../../../scripts/audit_theme_caves.py) 的
[open_theme_cave_audit.json](open_theme_cave_audit.json)。`Entry2` 一行区分三种情形，
因为它的占用取决于**位图内容的压缩率**，不能只看资源数：

| 洞区 / 情形 | S3 结束 | 投影结束 | 上限 | 余量 |
| --- | --- | --- | --- | ---: |
| `Entry2` · 本包实际（1 资源，264 B 流） | `0x78d50c` | `0x78d618` | `0x78ffc0` | **10,664 B** |
| `Entry2` · 典型 22 资源（每资源 264 B 流） | `0x78d50c` | `0x78ec14` | `0x78ffc0` | **5,036 B** |
| `Entry2` · 最坏 22 资源（每资源 2,048 B 不可压缩） | `0x78d50c` | `0x798564` | `0x78ffc0` | **−34,212 B（装不下）** |
| `SEG0_CODE` | `0xe78c80` | `0xe78d4c` | `0xe78ec0`（Stage-B LZ 起址） | **372 B** |
| `SEG1_HEAD` | `0x156dcc0` | `0x156de04` | `0x156dfe0` | **476 B** |
| `SEG1_RO` | `0x1bab3b8` | `0x1bab3d4` | `0x1bab5c0` | **492 B** |

- `pass: true`（`pass` 只判定「按本包压缩率外推 22 资源」可行），自定义 glyph 区间 `0x212..0x227`。
- **`Entry2` 是唯一的容量瓶颈**，每资源需 `4 B 指针 + LZ77 流长度`：
  - 整屏全黑 / 全白位图 LZ77 约 20 B；
  - demo 这类手写线条图约 264 B；
  - 照片 / 噪点类复杂位图可接近 2,048 B（几乎不可压缩）。
- 22 个资源全部装满时，要求**平均流长 ≤ 492 B**。
- **最坏情形（全部不可压缩）下 `Entry2` 只能装 5 个资源**（`worst_case_max_resources: 5`）。
  这是格式与洞区的硬边界，不是实现缺陷。
- 分配器 `wr_zero_cave` 在越界时直接报错，**构建失败而不是写出越界镜像**；
  实际可嵌入数由构建期试算决定，超限即报错。
- `SEG0_CODE` 余量 372 B 是四块里最紧的固定余量：新增字模描述符放 `SEG0_TAIL_CAVE`
  而非 `SEG0_CODE_CAVE`，因此该余量不随资源数线性消耗。
- 另三块（`SEG0_CODE` / `SEG1_HEAD` / `SEG1_RO`）的占用与位图内容无关，只随资源数线性增长，
  在 22 资源上限下均有余量。

---

## 8. 源描述（`*.theme.json`）

`tools/compile_open_theme.py build` 的输入，与包内 manifest 不同（更宽松）：

```json
{
  "name": "handwritten-demo",
  "options": {
    "exposure_bar": true,
    "exposure_rect": [0, 84, 128, 31],
    "firmware_profiles": [20, 22]
  },
  "resources": [
    {
      "id": 1,
      "kind": "film_bitmap",
      "mode_id": 19,
      "film_count_mask": 3,
      "file": "nc_custom.png",
      "threshold": 128,
      "invert": false
    }
  ]
}
```

- `resources[].file` 指向 PNG/PBM 源图（相对源描述所在目录）。
- `threshold` / `invert` 是导入参数，不进入 manifest。
- `crc32` / `sha256` / `raw_size` 由编译器根据导入结果填入。
- `format` / `version` / `firmware` / `canvas` / `fallback` 在源描述中省略，由编译器固定填充；
  出现未知顶层字段即报错。

### 导入链

与 `tools/classic_lcd_assets.py::import_image_to_1bpp()` 等价：

```
1:1 居中裁剪 → 面积平均（BOX）缩放到 128×128 → 阈值二值化（灰度 < 阈值 = bit 1）
             → 可选反色 → exposure_bar 时清空 x=0..127, y=84..114
```

- 源图按 1:1 居中裁剪，**不拉伸**。
- 面积平均而非最近邻，避免锯齿。
- 透明像素按白底合成。

---

## 9. 跨语言互认（golden vector）

| 文件 | SHA-256 |
| --- | --- |
| `examples/open_theme/demo.xh1theme`（3,081 B） | `b339ac89437a53cac1d74b2e17c8e325f67768a9b304ac44acfa96b530cf6c28` |
| 包内 `manifest.json` | `61feb5c22d90b1d50b26ce7f6697bd286a56e3bbc4f43c6501ba254d9b7d2b4b` |
| 包内 `resources/1.bin` | `57a10e18f6a6015047a84d276f22c4ef155a73edc29be330bb9050b8debe7c96` |

- **Python 侧**：`python -m unittest tools/test_open_theme_format.py -v`（6 项）。
- **Kotlin 侧**：Link 仓库 `ThemePackageTest` 17 项 + `ThemeImageCodecTest` 15 项，
  其中 `goldenRepacksByteIdentically` 断言「解析固件 golden → Kotlin `ThemeCodec.pack` 原样重写
  → 与原文件**逐字节一致**」。
- 同一份 golden 包原样拷贝为 Link 测试资源
  `app/src/test/resources/open_theme/demo.xh1theme`。

### Link 导出契约

Link Display Studio 导出的包必须能被固件侧 `lint` 直接接受：

```bash
python tools/compile_open_theme.py lint    --package <link 导出的>.xh1theme
python tools/compile_open_theme.py inspect --package <link 导出的>.xh1theme
```

---

## 10. 版本策略

- v1 冻结：`format` + `version` 双重锁定，任何不匹配直接拒绝，**不做静默降级**。
- 破坏性变更（新增必需字段、改变画布、改变条目顺序）必须升 `version: 2`。
- 兼容性变更（新增**可选**字段）当前**不允许**——v1 对未知字段一律拒绝，
  这是为了让「别的生产者」无法用扩展字段绕过保留区与摘要校验。

---

## 11. 明确不做

- SD 卡动态主题加载（相机不读卡上的 `.xh1theme`）。
- PTP / MTP 主题同步。
- 写机身 Flash。
- 新增第二个机身菜单项或 NVRAM 字节。
- 运行时任意图层合成、彩色肩屏。
- 包内预览图条目。
- 自动上传 / 自动安装 / 自动构建固件。
