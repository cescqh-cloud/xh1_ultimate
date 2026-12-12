# X-H1 Ultimate v1.1.6-beta.3 影像算法与验证

适用于 X-H1 2.15 的 29 款配置。对照版为 [Beta 2 的 29 款修订](https://github.com/cescqh-cloud/xh1_ultimate/commit/c1a50cf0f8fb4cfdb814b8fc29c20a20569f7040)。两版 EB 和理光正片 PF 各有独立编号，沿用同一套 13 组扩展胶片参数。未合入追焦实验，HN 调色不变。

[下载、使用和实机复测](docs/releases/v1.1.6-beta.3.md) · [离线验证数据](docs/research/v1.1.6-beta.3/checks.json) · [复现命令](BUILD.md#构建-29-款发布包)

## 验证结果

| 项目 | 离线结果 | 范围 |
| --- | --- | --- |
| 29 款 × 3 档色彩效果 × 3 档彩色铬蓝 | 253 组矩阵和曲线相同，8 组变化全部属于理光黑白 | 以 29 款 Beta 2 为对照，比较取景及静态曲线 |
| 理光黑白 | 9 组均保持三通道一致，色彩效果保留 3 种明暗层次 | 另向模拟器注入非零蓝通道曲线，确认理光黑白独立跳过 |
| WA / AA | 576 组数值输入通过 | 包含普通 AUTO 对照、零值、饱和边界、切换曝光与白平衡模式、按住与释放、取景和静态输出 |
| 胶片、肩屏及加载 | 13 组扩展参数、29 张内置肩屏、6 个肩屏错误样例、32 组启动路径检查通过 | 从快启文件还原后逐段比对，排除加载器保留区，并复跑胶片和影像检查 |

原 29 款对照在理光黑白叠加两种强效果时，4,913 个合成 RGB 采样中有 4,891 个出现通道差异。新版本在同一组采样中为 0。这里用恒等矩阵和单通道生成桩替代原厂输入，用分段曲线做数值检查。结果只反映附加处理的行为，无法替代传感器和 JPEG 实测。下方脚本直接校验三行矩阵和三条曲线是否相同，无需假设机内插值方式。

使用 `scripts/verify_imaging29.py` 的 `--baseline` 时，传入完整的 29 款 Beta 2 对照镜像。`checks.json` 中的 `fastboot_reconstructed_sha256` 是模拟还原的内存镜像摘要。实际下载文件请按发布页的校验值核对。

## 构建

在源码根目录按 [构建指南](BUILD.md) 准备 2.15 原版 stock_sd、FWUP0015.DAT 与 GXUP0001.DAT。使用未占用的输出路径，Python 运行时不要禁用断言。

~~~powershell
python build_sd.py --stock-sd stock_sd --gfx-dat GXUP0001.DAT --out imaging_full --all-films --experimental-classic-lcd --distinct-effect-help --imaging-test
python build_fastboot.py --stock-sd stock_sd --fwup-dat FWUP0015.DAT --target-boot imaging_full/ffboot.bin --force-boot-source 1 --out imaging_fast
python scripts/verify_imaging29.py imaging_full/ffboot.bin
python scripts/verify_awb_focus.py imaging_full/ffboot.bin
python scripts/verify_awb_capture_output.py imaging_full/ffboot.bin
python scripts/verify_shooting_standby.py imaging_full/ffboot.bin --seconds 30
python scripts/verify_eb_pf.py imaging_full/ffboot.bin
python scripts/verify_extra_films.py --out imaging_full/ffboot.bin --config xh1_ultimate_29.json
python scripts/verify_ultimate_all.py --orig stock_sd/ffboot.bin --out imaging_full/ffboot.bin --gfx-dat GXUP0001.DAT --config xh1_ultimate_29.json --standby-seconds 30 --experimental-classic-lcd --distinct-effect-help --imaging-test
~~~

## 逻辑与边界

- 理光黑白按自定义槽号判定。保留三行相同的基础矩阵，跳过两种彩色矩阵增量。色彩效果只作用在三条相同的阶调曲线上。独立蓝色曲线即使将来配为非零也不叠加。候选参数检查覆盖自定义槽 11、UI 32、MODE 29，旧版构建不启用这一开关。
- WA 和 AA 使用原厂校准后输出副本。转换到与 G=302 标定等效的权重，t = clamp(floor((256B − R×onset)×slope×302 / (65536G)), 0, 256)。先算 64 位乘积、右移 16 位，之后再除 G。G 为 302 时重现原参数，G 为零时不做新的除法。302 取自项目现有样本与标定。本地十张 X-H1 RAF 的绿色增益均为 302，真机半按时的测量序列未采集。
- 拍照界面的取景输出保存一份带曝光模式、白平衡模式标记的补偿强度。借用项目原有的快门按键状态判断 S1/S2，匹配时只保持这份强度。绿通道、原厂测量缓存、AF、测光和镜头控制保持原有路径。没有可用记录时走当前读数。松开后取景刷新立即使用现时测量，原待机分派器在按键释放与熄屏时清空记录。切换到其它模式的取景也会失效。按住快门横跨不同光源时，额外补偿会保持到松手。
- 只在影像实验开关下使用 seg1 已初始化可写数据段末尾的 4 字节对齐临时字。原机 2.15 初始化映射边界、空区、完整镜像和快启还原后初值均已核对。未新增持久化写入。原生按键时序、机身内存并发和全部取景分支仍需实机验证。如果半按前没有有效记录，或松手后才处理成片，可能使用新的测量。没有对原厂 AUTO 本身的再次测量做锁定。
- 运行测试需要 Unicorn。verify_imaging29.py 覆盖 9 组黑白组合、非零蓝通道负例、主动换档、两条取景路径、静态输出、按下和松开、熄屏、数值边界与 576 组增益计算。合成测试不会模拟光源、镜头或手柄实际电气行为。
