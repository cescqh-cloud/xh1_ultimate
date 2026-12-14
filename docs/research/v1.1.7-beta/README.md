# X-H1 Ultimate v1.1.7-beta 技术研究与回归汇总

本目录记录 **v1.1.7-beta（2026-12-14）** 相比 v1.1.6 正式版新增的全部逆向锚点、真机问题复盘、空间与 MMU 预算以及离线验证结果。更详细的 XPan 与 AF 机制剖析见 [XPAN_AND_AF_BOOST_RESEARCH.md](../../XPAN_AND_AF_BOOST_RESEARCH.md)。

---

## 一、功能模块与逆向锚点总览

| 模块 | 核心实现文件 | 关键固件锚点 | 持久化 / 状态槽 | 执行桩落位（均 `R|X`） |
| :--- | :--- | :--- | :--- | :--- |
| **AF 增能提速（2 档）** | `patch_xh1_af_boost.py` | `0x00C4B954`（BOOST 总管）；菜单 `POWER_MGMT` 预留槽 `key=0x2`；强保持 `0x01A38D78` 原厂未改 | `Main NVRAM +0x0F25` (`0x012F3F75`)，默认 `0` | `SEG0_CODE_CAVE`（80 B） |
| **XPan 65:24 宽画幅（3 档）** | `patch_xh1_xpan.py` | `0x00D50518`（裁剪）、`0x00D52D20`（纵横比）、`0x00D508DC`（静态高度）、`0x00D4F44C`（51 项分辨率表）、`0x02792070`（LiveView OSD）；菜单 `SCREEN_SETUP` 零占用 `key=0x141` | `Main NVRAM +0x0F23` (`0x012F3F73`)，默认 `0` | `SEG0_CODE_CAVE`（4 桩）+ `SEG1_TEXT_TAIL_B`（遮幅桩） |
| **一键快捷录像（双退出）** | `patch_xh1_quick_movie.py` | 7 处挂钩点：含拍照 `AE-L` 拦截、原厂空闲退出节点 `0x016A0F50` & `0x016A1044`（驱动 `0x016C2970 QUEUE_B5_EXIT`）、手动 `cmd 0xB5(0x83)` 分支 | RAM `SEG2` 运行态标志（0 写 NVRAM/Flash） | `SEG1` 可执行尾洞 |
| **复古肩屏电量** | `tools/classic_lcd_assets.py` / `patch_xh1_top_lcd_classic.py` / `build_fastboot.py` | 128×128 复古封面顶栏 16×8 电池框 + 分段电量格；快启混合高度字模连续写出 | 复用「复古胶卷肩屏」开关 | `SEG1` 可执行区 + `Entry2` 静态字模 |
| **关闭态 24 档肩屏小图标** | `patch_xh1_top_lcd.py` | 补齐 `W`/`H` 5×7 字形，支持全部 8 款新胶片（`NC/EB/NN/RA/FC/P4/BW/HN`）；`BW/HN` 字模号 `0x226/0x227`（避开 `0x1E5`） | 复用原厂副显示屏胶片栏位 | selector 放 `SEG1_TEXT_TAIL_A`；模板放 `SEG2_TAIL_CAVE @ 0x030DBB10` |
| **NC 去品红校准** | `xh1_ultimate_config.json` / `xh1_ultimate_27_ricoh.json` | 胶片配置 `films.NC.matrix_q10` 与 `films.NC.curves_rgb` | 构建期编译进配置表 | 只读配置数据 |

---

## 二、真机实测暴露的 5 类根因与修复闭环

1. **首版无法开机（Prefetch Abort / 启动源异常）**
   - 根因：部分新桩误放入 `XN=1` 数据段，且快启未统一强制启动源。
   - 修复：将所有可执行代码迁入 `SEG0_CODE_CAVE` / `SEG1_TEXT_TAIL_A` / `SEG1_TEXT_TAIL_B`；在 `patch_xh1_ultimate.py` 加入 `assert_mmu_exec_range()` 构建期红线；快启固定 `--force-boot-source 1`。
2. **AF 菜单项看得见但点不动**
   - 根因：`POWER_MGMT` 菜单 6 处状态机仅放行 `key ∈ {0, 1, 2, 3}`。
   - 修复：选用预留空槽 `key = 0x2`，真机实测可正常切换保存。
3. **XPan 菜单只能左右切、按确认卡死**
   - 根因：`SCREEN_SETUP` 中 `key = 0x115` 被 `0x01641E24 / 0x016469C0` 劫持进入 `state = 0x5C`。
   - 修复：更换为全固件零占用 `key = 0x141`，配合设置菜单全列对称 3 档 `ConvTable`。
4. **开启 AF 极速 100fps 后屏幕闪烁且白平衡乱跳**
   - 根因：`0x01A38D78` 强改 `NORMAL -> HIGH` 后，`0x01A48500` 每帧检测到传感器模式失配并循环重配 LiveView 与重置 AWB。
   - 修复：彻底移除 `0x01A38D78` 钩子并加断言守卫，AF 增能收口为 `关 / 开(全时BOOST)` 2 档。
5. **一键录像无退出机制 + 关闭复古肩屏丢失新滤镜图标 + AE-L 强制绑 Wi-Fi**
   - 修复：自动退出迁至 `0x016A0F50 / 0x016A1044` 并加待机态组合键手动发 `B5(0x83)` 兜底；24 档关闭态 32×26 图标补齐 `BW/HN`；发布构建默认关闭 `--ael-wlan`。

---

## 三、NC（CLASSIC Neg.）去品红校准参数

- **Q10 3×3 色彩矩阵**（每行和精确等于 `1024`，确保中性灰白点 0 漂移）：
  ```text
  R' = ( 1084*R -  124*G +   64*B) / 1024   (sum = 1024)
  G' = (  -72*R + 1048*G +   48*B) / 1024   (sum = 1024)
  B' = (   40*R -  144*G + 1128*B) / 1024   (sum = 1024)
  ```
- **28 点 RGB 曲线策略**：
  - 暗部 `idx 0..12`：保持经典负片的冷青暗调比例；
  - 中亮调至高光 `idx 14..26`：修正此前 `B > G` 带来的品红偏色，使三通道维持 `R >= G >= B`（例如 `idx 16`：`R=12131, G=11615, B=11301`；`idx 22`：`R=15262, G=15038, B=14791`），保留暖白高光与自然肤色。

---

## 四、离线回归与构建校验矩阵

以下验证全部针对 `v1.1.7-beta` 最终构建产物运行通过：

| 测试脚本 / 工具 | 覆盖范围 | 结果 |
| :--- | :--- | :--- |
| `scripts/verify_af_boost.py` | 2 档 BOOST 钩子、`warn==7` 红线、脏值拒绝、录像隔离、`0x01A38D78` 原厂守卫、2 项突变拒绝 | **PASS** |
| `scripts/verify_xpan.py` | 4 个 `seg0` 画幅钩子 + `seg2` OSD 遮幅（`evf_bar_h=191, lcd_bar_h=108`）+ 2 项突变拒绝 | **PASS** |
| `scripts/verify_quick_movie.py` | 7 处挂钩点强校验 + 独立 38 项 + `--ael-wlan` 链式共存 5 项（含自动/手动退出、拨盘退让） | **PASS (43/43)** |
| `scripts/verify_lcd_decimal.py` | 复古肩屏电量字模与曝光小数点在 `0x00 / 0xFF / 0xA5` 脏缓存预填下的快启写出验证 | **PASS** |
| `scripts/verify_ael_wlan.py` | 可选 `--ael-wlan` 模块自身完整性（发布包未启用） | **PASS (24/24)** |
| `scripts/verify_round2_all.py` | 24 款胶片、AA/WA 白平衡、0.5 档高光/阴影、C1–C7、30 秒待机与菜单全量回归 | **PASS** |
| `build_fastboot.py` | 200 KiB 快启包 5 段 LZ77 内存热补丁回环校验（含 `--force-boot-source 1`） | **PASS** |
