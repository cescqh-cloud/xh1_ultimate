# X-H1 v1.1.3 研究与验证

2026-12-05。本次针对 X-H1 2.15 的 v1.1.2 启动、30 秒待机和 C1–C7 保存问题核查原厂调用链，并分析 110 对 RAW/JPEG。结果支持恢复原厂设置 getter、补齐拍摄状态迁移计时和修正 C1–C7 布局；AA 在受控暖光输入下有增益变化，实拍的滤镜风格方向与当前参数基本相容。真机冷启动、LCD/EVF 与省电表现、AA 对照和物理闪存写入仍需复测。

发布镜像 `ffboot.bin` 为 51,232,768 字节，SHA-256：

```text
0fe72c56d9ea8408ac8fe6d16a29ea395668a81eb697d551c96c8c3ec726a584
```

原版输入 SHA-256 为 `fb00fe1ad3b76ed228fe949d2cf4479a9b6307ca7cbfd8829c6179cb28f063c0`。本版沿用胶片矩阵、曲线及 AA 参数，新增 C1–C7 默认配方和运行路径修复。[构建方法](../../../BUILD.md) · [发布说明](../../releases/v1.1.3.md)

## RA 与开机设置读取

v1.1.2 在 seg0 的公共读取入口 `0x00C06810` 放置无条件分支，目标为 seg1 的 `0x01B21ED0`。因此读取任何设置都会先依赖 seg1，不只读取 RA。v1.1.3 恢复原厂首指令 `0xE92D4818`，并用仅映射 seg0 的执行环境覆盖普通设置及胶片读写，消除该跨段依赖；这项检查不能代替整机冷启动验收。

进一步执行真实主菜单片段 `0x0173818C..0x017381AC` 后确认：原始设置存的是 BKUP，不是 UI 行号。旧 RA 在 v1.1.1 已保存为 BKUP 22，改变菜单位置不要求改写保存字节。

| 保存字节 | 含义 | v1.1.2 getter / 菜单 UI / MODE | v1.1.3 getter / 菜单 UI / MODE |
| ---: | --- | --- | --- |
| 16 | ACROS 红滤镜 | 27 / 0 / 0，转换报错 | 16 / 19 / 16 |
| 22 | REALA ACE | 22 / 27 / 22 | 22 / 27 / 22 |

错误的 getter 还会把 ACROS R 的 27 写入 C1 配方。新回归不再断言“保存值 16 应变成 27”，而是执行 **UI → BKUP → 原厂 setter → 原始存储 → getter → UI**。两 bank、当前设置、C1–C7 和六个包围位置，覆盖四种 ACROS 与 RA，共 140 组往返通过。

已有损坏值不能可靠地自动还原；需重新选择胶片并保存，或载入本版默认配方。[回归脚本](../../../scripts/verify_extra_films.py) · [seg0 检查](../../../scripts/verify_boot_settings.py) · [错误钩子历史实现](https://github.com/cescqh-cloud/xh1_ultimate/blob/97eb6a7a8a25bbeeedfec5ef93adcb8f1beeb0ba/patch_xh1_film_suite.py#L678)

## 30 秒待机

原厂状态动作存在如下顺序：

1. `0x015B7984 → 0x016ACE30 → 0x016ACA50` 先重置活动计时器。
2. 补丁此时仍看到旧 `MAIN_STATE=4`，取消 timer4 后拒绝重建。
3. 原厂随后在 `0x015B79CC` 写入拍摄状态 3。旧补丁只在快门 S1/S2 后补救，非快门返回路径可一直没有待机计时器。

启动状态 0 进入拍摄状态也有同类漏登记。旧测试直接从计时函数起跑，预先设置状态 3，并将整个原厂 dispatcher 替换成固定返回值，因此没有覆盖状态动作的先后顺序。

修复在原厂分发前保存 `photo_permitted()`，分发后只在“不允许 → 允许”的迁移中补齐缺失计时器；已熄屏或已有 timer4 时返回。不能把任意后台事件都视为补计时机会：到期回调先清槽再发送 `0xA0AF`，若后台事件抢先重建 timer4，后续熄屏事件会被当作过期而丢弃。

独立生命周期检查中，旧版 6 项为 2 失败、4 通过，修复版 6 项通过。覆盖启动、回放返回、S1 恢复、NOOPERATION_FPS 后台事件、到期事件竞态，以及熄屏后后台不重登记。新生产回归执行原厂事件选择、actor 表、活动筛选和状态切换，下级照片系统仍使用受控完成结果；尚未模拟全部菜单状态或真实显示硬件。[生产回归](../../../scripts/verify_shooting_standby.py)

机身复测：普通 P/S/A/M、自动关机为关、断开 USB/HDMI。分别在开机、回放返回和菜单退出后不碰快门等待 35 秒；半按唤醒后再闲置一轮。若仍无效，应核对真实状态、timer4、屏幕和许可标志，不能将该已证明的软件缺陷当作所有实机失败的唯一原因。

## C1–C7 存储与默认配方

每组 RAM 为 `0x012F3050 + 0xF24 + slot × 0x100`，ROM 默认模板为 `0x010A2AEC + slot × 0x100`，`slot=0..6`。

| 内容 | 组内偏移 | 本次处理 |
| --- | --- | --- |
| 自定义名称 | `+0x79..+0x92`，26 字节 | ASCII 最多 25 字符加 NUL |
| 旧 CCE / FXB | `+0x80/+0x81` | 位于名称内部，停止使用 |
| 新 CCE / FXB | `+0x94/+0x95` | 与名称分离，Main 仍为 `+0xF20/+0xF21` |
| 版本长度表 | `0x010D14FC` 起四项 | 前三项保留 `0x94`，当前项 `0x010D1508` 改为 `0x96` |
| journal 读写 | 每组 `0x100` 字节 | 保持记录边界不变 |

原厂名称 setter 写入 `CLASSIC NEG` 时，旧效果 getter 会读出 32/78；反向写效果 1/2 又会把名称改成 `CLASSIC\x01\x02EG`。这说明“ROM 全零且无直接字段引用”不足以证明空闲，名称是批量字符串访问。

原厂核心复制函数 `0x00C12B68` 固定处理 13 个 scalar 再复制名字，并不遍历扩展菜单白名单。本版在 `0x00C12DF4` 追加 CCE/FXB 的原厂 getter→setter，使保存、载入和重设都覆盖两效果。普通启动按完整 `0x100` 字节恢复 journal；当前结构长度扩展使旧 version 2 迁移时能初始化新增两字节，version 3 保留已保存效果。

七组配方只改 ROM 默认模板，机内逐组选「重设所有」载入。名称默认路径在 `0x00BCACDC` 接入模板读取；正常开机仍恢复用户保存的配方。WB R/B 微调不在这套原厂核心复制列表中，继续共用机身网格，不能宣传为每个 C 独立偏移。七组按共享显示值 0/0 设计。[七组参数及载入操作](../../../README.md#载入七组-c1c7-默认配方) · [实现](../../../patch_xh1_presets.py) · [回归](../../../scripts/verify_custom_presets.py)

离线检查覆盖名称/效果互不覆盖、两 bank、保存/载入、七组重设、名称长度边界、用户修改跨重启保留和旧版迁移。journal 接口使用内存模型，不证明真实闪存掉电或写入失败恢复。

## AA 氛围优先白平衡

用户明确补充：刚给的修复测试包中，WA/AA 选中后退出白平衡菜单立即显示 AUTO。本次查出并修正微调节点错误及普通 P/S/A/M 的显示身份丢失；另复现原厂缓存增益后处理绕过旧增益钩子的路径，**成像覆盖仍有未修复缺口**。用户的菜单反馈不能直接解释为像素增益没有变化，直接 wrapper 检查也不能替代真机效果验收。

### 菜单与设置提交

| 菜单 | 原错误 child | 原厂 AUTO / 修复后 WA、AA child | 原厂解析结果 |
| --- | --- | --- | --- |
| IQ / MyMenu | `0x00F43450`，全零 | `0x00F435F0` | type 7、item `0x288` |
| Fn | `0x00F53768`，实际是显示行 | `0x00F53928` | type 7、item `0x288` |
| C1–C7 / Q | 0，原本就是 leaf | 继续为 0 | 原厂无子节点 sentinel |

执行原厂 child 读取 `0x0157BD48/0x0157BE54`，修复前六个 WA/AA 节点失败，修复后全部通过；基础检查也改为从原版 AUTO 行推导预期，避免测试重复错误常量。真正设置提交 `0x0172C4DC` 执行至 `0x0172E454`，经过原厂转换、MODE 更新、public setter 和 journal 读写，三模式的 MAIN 与模拟 journal 分别保留 BKUP 0/12/13，MODE 均为 0；在这一提交段没有折回 AUTO。

测试在显示/ISP 通知前停止，未覆盖全部按键、微调退出、半按或实际闪存。Q 的原节点没有该错误，菜单修复也不能单独解释所有成像无效。[菜单回归](../../../scripts/verify_wb_menu.py) · [菜单结果](wb_menu_results.json)

### 退出菜单显示 AUTO：MODE 逆向转换丢失身份

原来的提交回归只运行到持久化完成，遗漏了紧接着的菜单刷新。原厂 `0x01734E7C` 的 WB 分支 `0x0173644C..0x017364F8` 在普通拍照状态读取 `PHOTO_CONTEXT+0x56` 的 MODE，再反查 UI。AUTO、WA、AA 都有 MODE=0，反查优先得到第一项 AUTO；MAIN 和模拟 journal 中的 12/13 仍保留，不能称为已经证明设置被清零。

P/S/A/M 四种上下文 `0x21..0x24`、WA/AA 共八例在旧镜像均刷新成 UI 0。原生 Fn 菜单 actor `0x0157FA30 → 0x01580174 → 0x0173A758 → 0x01734E7C` 会据此把当前行更新到 AUTO；这一步未发生新的 WB setter 或保存值改写。

本版在 `0x0173644C` 接入 76 字节桩，仅当 `item=0x204`、上下文为 `0x21..0x24`、原厂 MODE=0 且 MAIN 保存值为 12/13 时，返回对应 UI 并回到原厂结果保存/退出段 `0x01736488`。它不改 MODE 或存储值。`item=0x205`、强制 AUTO 场景 `0x1D/0x1F/0x20`、手动 WB 和既有 `0x2C` 特殊分支仍走原路径；不能把全局 MODE 逆向转换改成“0 总是 WA/AA”。

修复前八例失败、修复后通过；P/S/A/M × 全部 14 个 WB 选项的 56 例真实 Fn 菜单 actor 检查中，WA/AA 保持行 1/2，原厂选项保持对应行，刷新不改写 WB 保存字节。[身份回归](../../../scripts/verify_wb_identity.py) · [56 例结果](wb_identity_results.json)

另有 37 例检查覆盖普通菜单显示、特殊上下文/手动 MODE/视频项隔离，以及两模式各七个 C 槽的原厂保存、载回与 `0x00C3F97C` 模型重建。旧版 C 槽保存字节本身保留 12/13，但模型重建后显示为 AUTO；修复后显示恢复 12/13，全局 MODE 逆向转换仍返回原厂 AUTO。[保存与模型回归](../../../scripts/verify_wb_persistence.py) · [结果](wb_persistence_results.json)。机身实际退出显示仍需按原复现操作复测，不能把函数或 actor 边界测试写成完整按键到拍摄验收。

### 缓存增益旁路与未修复范围

旧 wrapper 的一条上层链为 `0x018A9064 → 0x01866490 → 0x01763A88 → 0x01762F88`。记录的 `+0x2E4A/+0x2E4B` 都为 0 时，上层重算段可被跳过；另一条后处理链 `0x018A9264 → 0x01866824 → 0x0192450C` 仍能使用记录中的主增益 `+0x2960/62/64` 和 AUTO 缓存 `+0xCAE/CB0/CB2`。

上层原生边界实验以两种 variant、三个菜单值共六例执行到 `0x0192450C` 校准入口：均传入 `(G,R,B)=(302,380,877)`，既未读取 MAIN 的 `+0x243`，也未进入旧 wrapper 或新增增益桩。设置转换、MODE 与 DevPara 的原厂路径保留；线程/锁及调度依赖边界采用模型。实验截停在校准前，未执行依赖机身 LUT 的最终计算，不能将输入相同扩展为全部真机状态或最终 JPEG 已实测相同。

不能直接将缩放搬到局部副本或全局校准入口：后处理在 `0x01866B8C..0x01866BB4`、`0x01866BF8..0x01866C18`、`0x018670DC..0x018670FC` 等处还会回写缓存或主增益，可能形成重复缩放；`0x0192450C` 另有其他调用者，其记录不一定对应当前 MAIN 设置。稳定输出边界、缓存反馈及 Liveview 共用范围仍未闭合，本版未新增该钩子。[集成研究脚本](../../../scripts/verify_awb_integration.py) · [旁路复现结果](awb_integration_results.json)

### 直接 wrapper 的受控计算

发布配置保留 WA=12、AA=13 的独立 BKUP，MODE 为原厂 AUTO 的 0，DevPara 为原厂 AUTO 的 2。真实转换、设置 setter/getter、AWB wrapper、缩放桩和 EXIF selector 均在 Unicorn 中执行；原厂 AWB 测量输出和内存原语采用受控输入。

| 模式 | 暖光输入 `(G,R,B)` | 实际指令输出 `(G,R,B)` | 合适拍摄状态下 EXIF |
| --- | --- | --- | ---: |
| AUTO | `(302,380,877)` | `(302,380,877)` | 0 |
| WA | `(302,380,877)` | `(302,338,991)` | 1 |
| AA | `(302,380,877)` | `(302,441,755)` | 2 |

日光输入 `(302,642,512)` 在三模式下均保持不变；室内输入 `(302,439,753)` 经 AA 输出 `(302,483,688)`。原厂 AWB 返回非零时走旧增益回退，跳过新增缩放。部分 EXIF 拍摄状态也会在钩子前返回 AUTO，所以单看某张 EXIF=0 不足以普遍证明 AA 未执行。

暖光介入依据 `(B << 8) - 269R > 0`，再经过斜率、整数舍入和限幅，固件没有直接比较“4600K”。这些结果证明本组受控输入下的计算路径有效，尚不能证明真机暖光测量结果和最终 JPEG 差异。

```sh
python -m pip install unicorn
python scripts/verify_awb_pipeline.py sd_build/ffboot.bin --output awb_results.json
python scripts/verify_wb_menu.py sd_build/ffboot.bin --output wb_menu_results.json
python scripts/verify_wb_identity.py sd_build/ffboot.bin --output wb_identity_results.json
python scripts/verify_wb_persistence.py sd_build/ffboot.bin --output wb_persistence_results.json
python scripts/verify_awb_integration.py sd_build/ffboot.bin --output awb_integration_results.json
```

直接 wrapper 脚本针对本版默认 22 档参数；更改 AA 参数或构建布局后应重新核对预期值。[脚本](../../../scripts/verify_awb_pipeline.py) · [受控计算结果](awb_arm_results.json)。集成研究脚本退出 0 表示已知旁路被成功复现，不表示 WA/AA 已修复。

真机复测应固定暖光、曝光、胶片和 WB 偏移，AUTO/WA/AA 各拍 RAW+JPEG，比较 RAF 增益与中性参考物；另拍日光对照，并检查保存 C 组和重启后的选择值。

## 照片与曲线

本次固定样本为 110 JPEG 与对应 110 RAF。MakerNote 均记录普通 AUTO、WB 微调 0/0、高光和阴影 0、色彩 0、CCE 关、DR100；FX Blue 标签缺失，不能当成关。不同照片的曝光、构图和光线有变化，不能直接用 JPEG 直方图恢复曲线。

| 模式 | 样本数 | 观察 |
| --- | ---: | --- |
| ASTIA | 57 | 原厂对照；部分负曝光补偿较多，暗部浓重不能统一归咎新增曲线 |
| NN | 25 | 墙面、花和犬毛较暖，符合暖中高调方向 |
| FC | 7 | 白墙、白花及灰物体有明显粉紫倾向，需受控复核目标色 |
| NC | 6 | 部分绿暗部、粉暖中高调与 RGB 分离方向相容 |
| Classic Chrome | 5 | 用于室内近似同场景对照 |
| Pro Neg. Hi | 4 | 原厂样本 |
| P4 | 3 | 冷蓝暗部、抬黑及较灰高光，与当前参数方向相容 |
| PROVIA / Pro Neg. Std / EB | 各 1 | EB 去饱和方向相容，但样本少 |
| RA | 0 | 无法评价实拍 |

同一书法墙的 FC / P4 / NN / EB 四张采用相同的 1/110 秒、ISO800、F1.2、曝光补偿 0。FC 与 NN 的 RAF 白平衡增益相同，为 `(R,G,B)=(538,302,679)`；近似墙面区域扣黑电平后的原始 RGB 中位数分别为 `(1288,2306,1101)`、`(1280,2291,1095)`。输入接近而 JPEG 分别粉紫与暖米色，不能用明显 AWB 漂移解释这组差异；构图和取样区域仍不构成严格色度标定。

P4 三通道黑端为 `[857,987,1558]`，白端为 `[13754,13456,13503]`；FC 黑端为 `[795,614,7]`。它们是固件内部 14 位参数，不能直接换算为最终 JPEG 黑白码值。

![六种新增胶片的 RGB 控制点](curve_control_points.svg)

[中文概览（JPG）](curve_profiles.jpg) · [控制点图（PNG）](curve_control_points.png) · [矢量原图（SVG）](curve_control_points.svg)

图的横轴为控制点序号，不是等距输入亮度轴；纵轴为固件存储值。本图展示配置，不能作为实测响应或曝光曲线。原始照片、RAF 和完整 EXIF 未附入公开资料；此汇总不能替代可公开复现的标定数据集。

P4 衍生参数的来源与许可沿用 [Spektrafilm 署名、许可及变更记录](../../spektrafilm/CHANGELOG.txt)，相关材料随研究包提供。

最小后续测试：使用同一 RAF、固定冲图参数，分别导出 PROVIA 和六种新增胶片，共七张；核对 RA 的 FilmMode 为 `0x0B00`。要验证逐点响应，还需灰阶或曝光阶梯、明确输入坐标及管线顺序。[ExifTool FujiFilm 标签定义](https://raw.githubusercontent.com/exiftool/exiftool/master/lib/Image/ExifTool/FujiFilm.pm)

## 发布前验证

已列出的基础检查、扩展胶片、seg0 启动读取、主菜单半档、30 秒待机、C1–C7 配方及保存迁移、WB 菜单节点和设置提交均通过。另构建并检查 20 档、全整数色调、60 秒待机、不含预设的 22 档及独立 Base 套件；发布默认配置可重建出相同镜像。直接 wrapper 的受控 AA 检查通过，集成研究则复现未修复的缓存旁路。[汇总数据](summary.json)

复现命令见 [README](../../../README.md#运行离线验收)。这些离线结果的硬件边界已分别写在对应章节；后续真机反馈应同时记录固件校验值、进入取景的路径和复现操作。
