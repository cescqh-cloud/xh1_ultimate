# 彩色 FX 蓝与色彩效果的逐档帮助

**离线通过，真机待测。** 独立开关 `--distinct-effect-help` 默认关闭；不修改 v1.1.3 Release。

根因是 `make_3level_disp()` 给强、弱、关的帮助属性写了同一个消息 ID。原厂三档标题 ID 和实际设置值一直分别为强 `2`、弱 `1`、关 `0`；重复的是说明文字。图像质量菜单与 C1–C7 编辑菜单共享各自显示表，因此两处都有此现象。

修复保留强档原有 `stage_c.*.comment`，在全部既有消息之后追加每项弱、关两条帮助。四条共 264 字节，22 档上限从 `0xFA0` 变为 `0xFA4`，不挤占动态资源区。不开启时不分配 ID 或改写显示行，二进制与旧构建相同。

| 效果 | 强（沿用配置） | 弱 | 关 |
| --- | --- | --- | --- |
| 彩色铬蓝 | 增强蓝色深度与立体感 | 略微加深蓝色阶调 | 关闭蓝色增强 |
| 色彩效果 | 加深高饱和色阶调层次 | 略微加深高饱和色阶调 | 关闭色彩效果 |

英文弱/关分别为 `Mild blue enhancement / Disable blue enhancement`、`Mild color gradation / Disable Color Chrome`。传入 JSON 时强档仍以 JSON 的自定义 comment 为准。

英文矩阵使用全部说明不超过 27 字符的英文 JSON，另测中文 JSON 的强档覆盖。原始无配置 `--en` 的既有 CCE 和 WB 长说明超过 MSG_EXT 容量会导致构建失败；该旧问题未在本次修改，不能把有效英文配置的通过称为无配置英文默认构建通过。

```sh
python build_sd.py --stock-sd stock_sd --gfx-dat GXUP0001.DAT --out sd_effect_help_test --distinct-effect-help
python scripts/verify_effect_help.py --stock stock_sd/ffboot.bin --image sd_effect_help_test/ffboot.bin
```

测试执行原生菜单节点、行值、标题、帮助和扩展字符串读取；同时检查三档转换、当前 RAM 和两组七槽读写。既验证三段说明不同，也验证弱/关文案与档位对应。纯帮助包不启用肩屏补丁；组合测试可同时传两个开关。成像参数不变。

## 独立发现：当前效果的重启保留

受测原生提交写入 journal 的 `[0x10,0xE64)` 不覆盖当前效果字节 `+0xF20/+0xF21`。对启动设置函数 `0x00C13330` 预填当前效果与 C1 的 `1/2`，执行后当前 RAM 为 `0/0`、C1 为 `1/2`；原生 C1 保存另写相应预设块并覆盖其效果字段。说明当前设置的受测恢复路径存在独立缺口，不能因为菜单 RAM 读写通过就声称冷启动保存正常。

本补丁不改变存储格式或启动恢复；完整开机链路、机身断电保存以及菜单实际字体呈现仍需真机验证。WA/AA 的已知条件成像旁路也不在本次修复范围。
