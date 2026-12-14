# 自定义滤镜：从机内配方到修改色彩参数

| 你想做什么 | 用哪个方法 |
| --- | --- |
| 想存一套常用直出设置、分享拍照参数 | [方法一：机内 C1–C7 配方](#方法一机内配方) |
| 想修改 NC、FC、P4 等滤镜的底层颜色 | [方法二：修改 JSON 后重建 SD 包](#方法二修改滤镜本身) |

## 方法一：机内配方

适合第一次玩直出。用现有胶片模拟做底，改白平衡、R/B 微调、高光、阴影、色彩和颗粒。每组配方仍然使用你选的胶片模拟，不会创建一个新滤镜。

1. 打开 **MENU/OK → 图像质量设置 → 编辑／保存自定义设置**，选一个空闲或已备份的 C1–C7 档位。
2. 先选胶片模拟，再填动态范围、白平衡、R/B、高光、阴影、色彩、颗粒等。菜单未纳入配方的设置记在配方旁；这台机身的 **WB R/B 微调是共享设置**，不要假设切换 C 档就会自动切换 R/B。
3. 保存后从 Q 菜单切换回这组，拍一张试片。分享配方时写清胶片模拟、适用固件和所有手动调整的值。遇到半档灰掉，检查「D 范围优先级」是否为关。

如果想试内置配方，可在选定的 C 组里选「重设所有」载入；**会覆盖该组旧参数**，不是使用自定义配方的必经步骤。

<details>
<summary>查看七组内置配方</summary>

| 组别 | 机身名称 | 胶片 / 用途 | 高光 | 阴影 | 锐度 | 颗粒 |
| --- | --- | --- | ---: | ---: | ---: | --- |
| C1 | DAILY PROVIA | PROVIA / 日常自然 | -0.5 | 0 | 0 | 关 |
| C2 | SOFT ASTIA | ASTIA / 人像、宠物 | -1 | -0.5 | -1 | 关 |
| C3 | STREET NC | Classic Neg. / 街拍 | -0.5 | +0.5 | 0 | 弱 |
| C4 | CAFE NN | Nostalgic Neg. / 咖啡店、暖调室内 | -0.5 | -0.5 | -1 | 弱 |
| C5 | CITY CC | Classic Chrome / 城市纪实 | -0.5 | 0 | 0 | 弱 |
| C6 | SOFT PORTRA | PORTRA 400 / 柔和负片 | 0 | +0.5 | -1 | 弱 |
| C7 | MONO ACROS | ACROS / 黑白纪实 | 0 | +1 | 0 | 弱 |

默认使用普通 AUTO、DR100、D 范围优先级关、色彩 0、降噪 −2，色彩效果和彩色铬蓝关。按 R/B 为 0/0 设计，切换后仍应查看机身实际值。

</details>

[富士 X-H1 图像质量菜单](https://fujifilm-dsc.com/zhs/manual/x-h1/menu_shooting/image_quality_setting/index.html)

## 方法二：修改滤镜本身

以下以 **24 款正式配置**为例，只改现有槽位，**不增加档位，也不改编号**。相机不能直接读 JSON、`.cube` LUT 或网上的配方卡；改完要重新生成 SD 启动包。若网上配方需要本机没有的参数，请按方法一手动取舍。

### 1. 准备源码和原厂输入

安装 Python 3.10 或更高版本，从 [GitHub 正式发布页](https://github.com/cescqh-cloud/xh1_ultimate/releases/latest) 取得与正式包相同版本的源码，解压并在仓库根目录打开终端。按[构建指南](../BUILD.md)准备：

- `stock_sd/ffboot.bin`、`stock_sd/ffsys.bin`：用 **X-H1 原厂 2.15 的 `FWUP0015.DAT`** 在 FujiMod Recovery 生成。别用 Ultimate 发布包里的 `ffboot.bin` 当原厂输入。
- `GXUP0001.DAT`：**GFX 50S 4.52** 的文件，只供电脑构建读取，**不要复制到测试卡**。
- 如果还要生成快启包，保留 X-H1 的原厂 `FWUP0015.DAT`。

### 2. 找到真正生效的配置

`--compact-24` 从 [xh1_ultimate_24.json](../xh1_ultimate_24.json) 读取配置；该文件负责组合已有滤镜和附加调整。它并不是放全部滤镜曲线的文件。建议先备份你要改的 JSON。

| 24 档中要改的滤镜 | 编辑位置 |
| --- | --- |
| NC、NN、RA | [xh1_ultimate_27_ricoh.json](../xh1_ultimate_27_ricoh.json) 的 `films` |
| FC、P4、BW | 同一个文件的 `extra_films` |
| EB | [xh1_ultimate_22_experimental.json](../xh1_ultimate_22_experimental.json) 的 `films.EB`；24 档组合还会叠加 EB 暗部调整 |
| HN | [xh1_natural_color_experimental.json](../xh1_natural_color_experimental.json) 的 `extra_films.HN` |

别改错 EB：27 档底层文件里的 `films.EB` 是给该 27 档配置的理光正片，正式 24 档的 EB 从 **22 档**文件取回。若你构建的是不加档位开关的 **22 档基础版**，它直接读取 [22 档配置](../xh1_ultimate_22_experimental.json)，别照搬上表的 24 档路径。

### 3. 做一个能看出差别的小改动

以 NC 为例，在 `films.NC` 里只改 `curves_rgb` **第一组（R 红通道）中原值为 `7564` 的点**，例如改为 `7484`。它在 `5625` 和 `9583` 之间。只在该组内改一个点，别全文件替换。这个数字只演示怎么做 A/B 测试，**不是已验证的 NC 偏品红修正**。

- `curves_rgb` 是 **R／G／B 三组，每组 28 个整数**，建议保持从 0 单调上升，数值在 0–16383 之间、两端不动。曲线可以只影响某一段亮度。
- `matrix_q10` 是按行排列的 **3×3 色彩矩阵**，9 个整数，`1024` 代表 1.0；构建允许的系数范围是 −4096 至 4095。初次试色先不改矩阵。要微调矩阵时尽量保持每行原来的总和，避免矩阵本身给中性输入加色；这不保证最终 JPEG 白点不变。
- 先只动一个字段，保留槽位和菜单名称。BW 要保留三行相同的矩阵和三条相同的曲线；HN 另有矩阵每行和为 1024、曲线从 0 单调上升的检查。不要把重复或不确定的调整一次叠上去。

保存后可先检查 JSON 语法：

```powershell
python -m json.tool xh1_ultimate_27_ricoh.json > $null
```

### 4. 生成自己的包

为便于比较，最好先用未改参数的同一份源码构建一次，把下方 `sd24_nc_test` 换成 `sd24_baseline`；再应用步骤 3 的修改并构建测试包。输出目录必须是新的。

```powershell
python build_sd.py --stock-sd stock_sd --gfx-dat GXUP0001.DAT --out sd24_nc_test --compact-24 --experimental-classic-lcd --distinct-effect-help
```

输出目录有 `ffboot.bin`、`ffsys.bin` 和 `SHA256SUMS.txt`。**先用完整包对照实拍**。如果需要快启，再从这份改过的完整镜像生成另一套文件：

```powershell
python build_fastboot.py --stock-sd stock_sd --fwup-dat FWUP0015.DAT --target-boot sd24_nc_test/ffboot.bin --out fast24_nc_test --force-boot-source 1
```

Windows 可用 `Get-FileHash .\sd24_nc_test\ffboot.bin -Algorithm SHA256` 检查哈希，并对照同目录的清单。快启和完整版只选一套，`ffboot.bin`、`ffsys.bin` 一起换。按[首页的 SD 卡启动和回退步骤](../README.md#从测试卡启动和返回原厂)操作，不进机身升级菜单。需要进一步跑离线检查时，见[构建指南](../BUILD.md#构建-24-款正式版)。

### 5. 确认改动真的生效

固定白平衡、曝光和其他成像设置，关闭色彩效果／彩色铬蓝，用**原参数包的 NC**对比**自定义包的 NC**。可以用同一张 RAF 分别做机内 RAW 转换，优先看灰白物体和肤色；如果关注机内直出或取景，还要用相同条件单独试那条路径。仅看到相机能启动，不能证明颜色正确。

保留原图、修改前后的 JSON 和测试包校验值。结果不好就恢复 JSON、换回备份的启动文件。自定义包不要用正式版的文件名对外分享。
