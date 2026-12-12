# X-H1 Ultimate v1.1.6 影像与显示验证

[使用和回退](COMPACT24.md) · [构建与复现](BUILD.md) · [实拍依据](docs/research/v1.1.6/README.md) · [离线检查数据](docs/research/v1.1.6/checks.json)

## 离线结果

| 范围 | 结果 |
| --- | --- |
| 24 款 × 3 档色彩效果 × 3 档彩色铬蓝 | 与开启影像增强的 29 款对照构建比，216 组矩阵均相同。198 组曲线不变，另 18 组只改理光黑白和 EB 暗部。取景与静态曲线逐字节相同 |
| 理光黑白 | 9 种组合中三行矩阵相同，RGB 曲线一致。色彩效果仍有 3 种明暗，注入非零蓝色曲线的负例通过 |
| 白平衡 | 取景、静态输出、快门状态切换、松手、熄屏、增益归一化和 AUTO 回退通过 |
| 胶片资源 | 40 个扩展矢量资源，照片 Q 菜单及 3 组包围各 24 项，已移除的 5 个理光模式按默认项回退 |
| 肩屏 | 24 张 128×128 封面逐像素验证，928 组未知模式回退，6 处人为破坏均被测试捕获 |
| 快启 | 五段还原、32 组手柄启动输入检查。字模区域分别预填 00、FF、A5，每种跑 8 帧，核对 ARM 输出、SPI 与参考图 |

完整镜像与快启还原镜像均检查了胶片、图标和白平衡。软件测试不能替代实机 LCD、按键时序、电源及照片复拍。下方参数是模拟输入。

## 复现

先按 [构建指南](BUILD.md) 生成 sd24、fast24、sd29、sd22，使用 Python 3.10+ 和 Unicorn，保持断言开启。肩屏预览另需 Pillow。

```sh
python scripts/verify_imaging29.py sd24/ffboot.bin --baseline sd29/ffboot.bin --json comparison.json
python scripts/verify_compact24.py sd24/ffboot.bin sd29/ffboot.bin sd22/ffboot.bin
python scripts/verify_lcd_decimal.py sd24/ffboot.bin fast24/ffboot.bin FWUP0015.DAT
python build_sd.py --stock-sd stock_sd --gfx-dat GXUP0001.DAT --out plain24 --compact-24 --distinct-effect-help
python scripts/verify_top_lcd_classic.py --stock stock_sd/ffboot.bin --baseline plain24/ffboot.bin --image sd24/ffboot.bin --film-count 24 --output lcd.json --preview lcd.png
python scripts/verify_ultimate_all.py --orig stock_sd/ffboot.bin --out sd24/ffboot.bin --gfx-dat GXUP0001.DAT --config xh1_ultimate_24.json --standby-seconds 30 --experimental-classic-lcd --distinct-effect-help --imaging-test
```

## 逻辑与边界

- 理光黑白按自定义槽号判定。保留三行相同的基础矩阵，跳过两种彩色矩阵增量。色彩效果只作用在三条相同的阶调曲线上。独立蓝色曲线即使将来配为非零也不叠加。候选参数检查覆盖自定义槽 7、UI 32、MODE 29，旧版构建不启用这一开关。
- WA 和 AA 使用原厂校准后输出副本。转换到与 G=302 标定等效的权重，t = clamp(floor((256B − R×onset)×slope×302 / (65536G)), 0, 256)。先算 64 位乘积、右移 16 位，之后再除 G。G 为 302 时重现原参数，G 为零时不做新的除法。302 取自项目现有样本与标定。本地十张 X-H1 RAF 的绿色增益均为 302，真机半按时的测量序列未采集。
- 拍照界面的取景输出保存一份带曝光模式、白平衡模式标记的补偿强度。借用项目原有的快门按键状态判断 S1/S2，匹配时只保持这份强度。绿通道、原厂测量缓存、AF、测光和镜头控制保持原有路径。没有可用记录时走当前读数。松开后取景刷新立即使用现时测量，原待机分派器在按键释放与熄屏时清空记录。切换到其它模式的取景也会失效。按住快门横跨不同光源时，额外补偿会保持到松手。
- 在 24 款配置自动启用的影像增强路径下使用 seg1 已初始化可写数据段末尾的 4 字节对齐临时字。原机 2.15 初始化映射边界、空区、完整镜像和快启还原后初值均已核对。未新增持久化写入。原生按键时序、机身内存并发和全部取景分支仍需实机验证。如果半按前没有有效记录，或松手后才处理成片，可能使用新的测量。没有对原厂 AUTO 本身的再次测量做锁定。
- 运行测试需要 Unicorn。verify_imaging29.py 覆盖 9 组黑白组合、非零蓝通道负例、主动换档、两条取景路径、静态输出、按下和松开、熄屏、数值边界与 576 组增益计算。合成测试不会模拟光源、镜头或手柄实际电气行为。
