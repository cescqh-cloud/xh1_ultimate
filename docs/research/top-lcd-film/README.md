# X-H1 照片肩屏胶片标识实验

**离线通过，真机待测。** 基于本地 `1ca525a` 和 v1.1.3，构建开关默认关闭。完成本地初验后按用户要求纳入 [v1.1.4 测试版](../../releases/v1.1.4.md)，既有 v1.1.3 附件保留。当前实验覆盖 P/S/A/M，C1–C7 编号不加入肩屏。

## 肩屏能自定义什么

原厂可在「屏幕设置 → 副显示屏设置」为静态与动态模式分别选择固定栏位的内容；胶片模拟属于图标项目，也可选黑、白背景。背光开启时背景为白色。这套菜单不提供任意文字或自由布局。本实验沿用胶片模拟图标位、尺寸、区域队列和刷新，不修改原厂布局。[富士中文手册](https://fujifilm-dsc.com/zhs/manual/x-h1/menu_setup/screen_set-up/index.html)

![离线图标资源预览，不是真机照片](offline_preview.png)

## 定位结果

主入口是 `0x029D32A4(x,y)`，由肩屏定制图标项 `0x14` 的八个栏位分派调用。它从设置项 `0x264` 得到实时 **UI ID**，原生 getter 先将拍摄上下文里的 MODE 转成 UI；另外从肩屏专用设置 `0x599` 读取缓存。已识别的缓存生产者 `0x016D5B50/68` 分别把原生 getter 的 UI 直接写入两组缓存。

原厂选择器的一条缓存显示分支却把这个字节当 **BKUP** 逆转换。增强版新增 UI 在该路径被解释为 0，于是显示 PROVIA；实时分支没有新增模板，则不入队。这是实际执行 ARM 得到的离线结果，不是真机观察。原厂 16 款的原有分支保持，包括 ACROS 子项的实时判断和原生未知值回退。

| 标识 | MODE / BKUP | UI | 新 glyph | 构建 |
| --- | ---: | ---: | ---: | --- |
| NC | 19 | 6 | `0x1DF` | 20 / 22 |
| EB | 20 | 2 | `0x1E0` | 20 / 22 |
| NN | 21 | 4 | `0x1E1` | 20 / 22 |
| RA | 22 | 27 | `0x1E2` | 20 / 22 |
| FC | 23 | 25 | `0x1E3` | 22 |
| P4 | 24 | 26 | `0x1E4` | 22 |
| ACROS 红滤镜 | **15** | **18** | 原厂 `0x95` | 原厂 / 20 / 22 |

ACROS 黄滤镜为 MODE 16、UI 19、glyph `0x96`。这里按原厂转换和字模核对，不能沿用旧材料中把 raw 16 称为红滤镜的名称，也不能套用 Q 菜单顺序。

## 局部补丁

- `0x029D33E4`：仅当原生缓存逆转换为 0、P/S/A/M、原生显示状态允许、实时 UI 高字为 0、实时 UI 与缓存完全相等，且属于本次构建新增款，才补显示。其它输入重做原 CMP 并继续原流程。
- `0x029D3AFC`：保留原厂 ETERNA 条件分支；仅来源旗标 0 的实时未匹配路径允许补显示。原有宽高比/特殊显示抑制继续生效。
- 图标是固定 **32×26、1bpp、每行 4 字节、MSB 在前** 的六份位图，不是任意字符串功能。原字模表 `0x0102D724` 和空描述符 `0x1DE` 不动，新增描述符与位图放 seg0 空洞。
- 三个资源查找位 `0x00CE3848/0x00CE38E0/0x00CE3D8C` 只在新增 glyph 范围选择新增资源基址，保留寄存器、LR、SP、CPSR；两个资源上界扩到实际最后一款。原位图合成、反色、硬件提交和驱动消息协议不改。所有这些早期入口只引用 seg0。
- 显示模板沿用原厂 84 字节结构，栈上分配 88 字节保持 8 字节对齐。原生 `0x0265AFFC` 将 glyph 和坐标复制进自己的队列，随后释放栈模板。

没有改 `0x599` 的生产者、全局 getter、胶片转换表的含义、成像、EXIF、WB、配方保存格式或电源管理。22 档当前配置的新增资源占 seg0 852 字节，剩余 184 字节；分配器与原指令强校验继续生效。

## C1–C7 暂不显示

原厂持久槽项 `0x2B`、Q 光标和编辑槽是不同状态。原生离线执行中，载入 C4 后手动改白平衡，持久槽与 Q 光标仍为 C4；启动恢复也可保留这个组合。进入另一组编辑时，工作参数还可能临时换组。因此现有值不足以证明「当前仍在使用 C4 配方」，本阶段仅显示当前胶片。当前二倍字形四个字母至少需46像素宽，超出32像素图标位；缩小字号的可读性尚未真机验证，也不作为绕过身份检查的理由。

## 构建与验证

原始输入与 v1.1.3 [构建指南](../../../BUILD.md) 相同。指定新输出目录：

```sh
python build_sd.py --stock-sd stock_sd --gfx-dat GXUP0001.DAT --out sd_top_lcd_test --experimental-top-lcd-film
```

如要同时测试 FX Blue/色彩效果逐档说明，加 `--distinct-effect-help`。该开关独立，纯肩屏包不启用它。20 档复现使用 `patch_xh1_ultimate.py`、`xh1_ultimate_config.json`，同样支持肩屏开关；不加入 FC/P4。

```sh
python scripts/verify_top_lcd_film.py --stock stock_sd/ffboot.bin --baseline sd_baseline/ffboot.bin --image sd_top_lcd_test/ffboot.bin --film-count 22 --output top_lcd_results.json
python scripts/verify_ultimate_all.py --orig stock_sd/ffboot.bin --out sd_top_lcd_test/ffboot.bin --gfx-dat GXUP0001.DAT --config xh1_ultimate_22_experimental.json --standby-seconds 30 --tone-main-menu-only --experimental-top-lcd-film
```

验证使用现有 Unicorn，基础反汇编检查使用仓库的 `tools/fw_tools.py`。验证执行原生 getter、转换、队列复制与合成器，journal 和内存原语为离线边界模型。包括原厂 16、新增、未知/陈旧缓存、RA/ACROS-R、20/22、录像/非 P/S/A/M、宽高比与状态抑制；原厂 478 个资源加空描述符的像素差分、新字模固定指纹、三个查找点寄存器/旗标以及不同高度的新旧字模混排。合成器测试只映射 seg0，避免漏掉早期跨段依赖。

独立审查发现初版验证器可漏报空位图，现已增加独立字模指纹与混排/最大高度检查。回滚高度上限、高度查找、宽度查找，或清空/对调新增位图的突变均应失败。FX 帮助弱/关互换也应失败。既有启动设置、待机逻辑、C1–C7、色调、白平衡等回归继续执行；AWB 集成脚本的成功仅表示已知条件旁路被复现，**不表示 WA/AA 成像缺陷已修复**。

最终矩阵 20/20 组通过；20 档肩屏检查 10,514 项、22 档 11,246 项通过，六种损坏突变全部拒绝。详细计数与边界见[验证摘要](verification_summary.json)。

关闭所有新开关的 22 档镜像仍为 `0fe72c56d9ea8408ac8fe6d16a29ea395668a81eb697d551c96c8c3ec726a584`；同配置 20 档也与本地旧构建逐字节一致。

| 22 档测试内容 | ffboot.bin SHA-256 |
| --- | --- |
| 仅肩屏 | `8ed54c3e9dba4587ffa6f4cf7076afd60acfd66424f5fff4044f191af6dd8535` |
| 仅逐档帮助 | `e681aae40b4c449888ae6e60d4a22ff1a5800b173e566fac592cc8e611d35e51` |
| 两项组合 | `4ed7b38d49285f6424c006b2be9dd48345116be062d26e906aa12d8814c1e1e9` |

全部 `ffboot.bin` 均为 51,232,768 字节；`ffsys.bin` 沿用原件，SHA-256 `d9fc088f618e529dc8a69417762a9a35b6df3f3d844ef26e3ee01a10287eb693`。实验 ZIP 与局部补丁另附 SHA 清单。未改机身 Flash，未替换 v1.1.3 Release。

真机按[一页清单](HARDWARE_CHECKLIST.md)检查。尚未覆盖物理显示时序、并发切换、背光实测和机身栈余量；启动速度研究见[SD 启动记录](../sd-boot/README.md)。
