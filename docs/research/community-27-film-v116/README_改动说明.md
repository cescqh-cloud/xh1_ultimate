# X-H1 v1.1.6-beta.1 + 27 档理光滤镜 源码说明

基于作者 **v1.1.6-beta.1**（commit `428866bf`，2026-12-10）源码修改：
在 20 档基础（16 原厂 + NC/EB/NN/RA）上加入 **FC/P4 + 理光 5 款（NF/RV/RT/RS/BW）**，共 **27 档**，并保留 v1.1.6 的复古肩屏（数据背）功能。

## 一、改动清单（相对官方 v1.1.6-beta.1）

### 1. `patch_xh1_ultimate.py`
- `EXPERIMENTAL_FILM_KEYS`：`("FC","P4")` → `("FC","P4","NF","RV","RT","RS","BW")`
- `experimental_film_specs()`：改为表驱动，扩展 5 款理光胶片的编号/锚点/字母/标题
  - 编号：slot 5..11，UI 25/26/28/29/30/31/32，MODE 23..29，DevPara 21..27，PTP 0x14..0x1A
  - 菜单顺序：正片(EB) → 负片(NF) → 鲜艳(RV) → 复古(RT) → 标准(RS) → 黑白(BW)，FC/P4 保持原位
- 图标复用压缩（为 27 档腾空洞）：实验胶片每款只生成 1 个图标 payload、主滤镜 3 个，其余尺寸复用同一资源（个别菜单位置字母可能非预期，颜色/菜单项正常）

### 2. `patch_xh1_film_suite.py`
- `_letter_polys` 新增矢量字形：`W H D S V T M`（用于新图标字母 NEG/VIV/RET/STD/B&W 等）

### 3. `tools/classic_lcd_assets.py`
- `VINTAGE_FILM_SPECS` 扩展 22 → 27 款：
  - EB：`PF / POSITIVE FILM / 100 / stripe_diag`
  - NF：`NEG / RICOH NEGATIVE / 400 / step_frame`
  - RV：`VIV / RICOH VIVID / 100 / bold_bars`
  - RT：`RET / RICOH RETRO / 400 / vintage_dbl`
  - RS：`STD / RICOH STANDARD / 100 / grid_fine`
  - BW：`B&W / RICOH MONO / MONO / invert_full`

### 4. `patch_xh1_top_lcd_classic.py`
- `active_vintage_specs()`：支持 27 档（20/22/27）
- `mode_to_slot` 表 25 → 32 字节
- 肩屏 dispatch 的 MODE 上限：`24` → `29`（否则 25..29 的模式会被退回原厂显示）

### 5. `xh1_ultimate_22_experimental.json`
- `extra_films`：FC/P4/NF/RV/RT/RS/BW 共 7 款（理光矩阵为官方 GR III 2.10 look 矩阵）
- `films.EB`：换成理光正片官方矩阵 `[1001,292,-269,-19,1197,-154,-67,380,711]` + PROVIA 标准曲线，标题 `POSITIVE FILM`

## 二、理光矩阵来源

RICOH GR III 官方固件 2.10（`fwdc239b.bin`），经 gr-custom-tool 的 GPL 解码器解包后从 RTOS 段提取 look 矩阵，Q13→Q10 量化，行和 1024（灰场守恒）：
- 正片：`8006,2336,-2150 / -155,9578,-1231 / -533,3040,5685`
- 负片：`8939,-1642,895 / 1247,5915,1030 / 57,2165,5970`
- 鲜艳：`9190,-57,-941 / -18,9296,-1086 / -394,-647,9233`
- 复古：`5064,2744,384 / 1143,6629,420 / 477,2748,4967`
- 标准：`8116,743,-667 / 15,8598,-421 / -244,542,7894`
- 黑白：亮度权重 `Y=(77R+150G+29B)>>8`

## 三、构建方法

1. 需要官方 `FWUP0015.DAT`（X-H1 2.15）、`GXUP0001.DAT`（GFX 50S 4.52）、`stock_sd/`（FujiMod Recovery 生成的原版 ffboot.bin/ffsys.bin）
2. 全镜像：
```sh
python build_sd.py --stock-sd stock_sd --gfx-dat GXUP0001.DAT --out sd_build \
  --experimental-classic-lcd --classic-lcd-mode vintage --distinct-effect-help
```
3. SD 快启 mini（192 KiB LZ77）：
```python
import build_fastboot as fb
fb.build_fastboot_package(stock_sd, FWUP0015.DAT, sd_build/"ffboot.bin", out_dir, use_lz=True)
```
4. 把输出的 `ffboot.bin` + `ffsys.bin` 放 FAT32/MBR 卡根目录，按住后指令拨盘中心 + 机顶副屏 LIGHT 开机

## 四、已验证 / 未验证

**已验证（真机）：**
- 27 档 SD 卡启动正常开机
- 肩屏复古数据背：27 款（含理光 5 款）封面与快门/光圈/ISO 三栏数据显示正常
- 菜单「复古胶卷肩屏」开关正常
- 各款矩阵写入校验通过（快照 SHA 见 `已构建固件/SHA256SUMS.txt`）

**未验证 / 已知取舍：**
- 颜色逐色对比（无同场景样张，未做 ΔE 实测）
- 图标复用压缩导致个别菜单位置字母可能非预期
- 未修改 Flash 写入流程；仅 SD 卡启动测试

## 五、文件说明

```
patch_xh1_*.py            修改后的源码（覆盖官方 v1.1.6-beta.1 同名文件）
build_sd.py / build_fastboot.py   构建脚本（官方原样）
tools/classic_lcd_assets.py       肩屏款式资源（已扩展）
xh1_ultimate_22_experimental.json 配置（27 档 + 理光官方矩阵）
已构建固件/ffboot.bin、ffsys.bin、SHA256SUMS.txt  当前卡上版本（SHA 3b60dc3c…）
```
