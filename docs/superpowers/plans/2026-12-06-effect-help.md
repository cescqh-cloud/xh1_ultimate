# 色彩效果逐档帮助 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [x]`) syntax for tracking.

**Goal:** 修复图像质量与 C1–C7 编辑菜单的 FX Blue/色彩效果三档说明重复。

**Architecture:** 保留强档原说明，追加每项弱、关两条 MSG_EXT 文案，只替换显示表的帮助 ID。独立开关 `--distinct-effect-help` 默认关闭，肩屏纯对照包不启用它。

**Tech Stack:** Python 与现有 MSG_EXT 编码、Unicorn 原生 ARM 菜单读取。

**Spec:** 用户报告「彩色 fx 蓝菜单里面都是一个描述」；独立于肩屏范围 [SPEC](../../research/top-lcd-film/SPEC.md)。

## Global Constraints

- 不改变标题、三档值、保存格式、成像参数和白平衡。
- 关闭开关与旧版逐字节相同，不覆盖 v1.1.3，不 commit/push/Release。
- 当前设置效果字段未被受测原生启动函数恢复，作为独立问题记录；菜单修复不宣称修复持久化。

## Review Focus

- 中英文、自定义强档 comment、20/22 档和整数色调构建都可容纳追加的四条资源。
- 弱/关帮助只改变属性 2；值属性与标题属性保持。
- IQ/C1 两处继续共享帮助；不得变成只修主菜单。
- 关闭时不提前占用消息 ID；肩屏开关和帮助开关可以独立组合。
- 文字渲染与完整菜单按键退出仍需真机确认。

### Task 1: 原生读取复现及局部修复

**Files:** Create `scripts/verify_effect_help.py`；Modify `patch_xh1_ultimate.py`、`build_sd.py`。

- [x] 从分析脚本整理成只读验证器，原版 v1.1.3 运行 Expected: 四处重复说明失败，档位读写通过。
- [x] 末尾新增布尔参数 `distinct_effect_help=False`，两 CLI 各加开关；四条新文案在既有 MSG_EXT 最后追加。
- [x] 主构建器保持强档 comment，弱/关按当前语言生成；显示表按行引用。
- [x] 运行验证器 Expected: IQ/C1 两项的三档说明均不重复；标题/值及 RAM/预设组读写不变。

### Task 2: 对照与交付

**Files:** Create `docs/research/effect-help.md`；Modify `scripts/verify_ultimate_all.py` 的回环构建参数。

- [x] 所有新开关关闭时重建 Expected: `0fe72c56d9ea8408ac8fe6d16a29ea395668a81eb697d551c96c8c3ec726a584`。
- [x] 帮助单独开启和与肩屏组合均检查；复用现有菜单/预设回归。
- [x] 输出独立帮助测试包与 SHA，标记离线/真机边界，并记录当前效果持久化发现。
- [x] 与肩屏变更一并进行一次完整审查；不发布 Release。

## 执行记录

- Task 1: complete — 原版四处重复说明失败；修复镜像四处逐档文字、标题、参数和预设 RAM 读写通过。
- Final: fixed — 原验证器会接受弱/关互换，现已逐行核对独立中英文预期，互换突变被拒绝。
- Ruling: 将弱/关互换测试列为本次必修 — 帮助应与实际档位对应，仅仅文字互异不足以验收；不改变实际档位值。
- Ruling: 无配置英文默认长说明是旧问题，不为测试新帮助改写 WB 等无关文案 — 使用显式英文短说明 JSON 做完整英文测试，另测中文 JSON 的强档覆盖；无配置英文构建缺陷在研究中明确保留。

- Task 2: complete — 纯帮助与组合版本、显式有效英文配置/自定义强档覆盖回归通过；所有新开关关闭仍与旧版逐字节相同。独立审查与说明交付完成。

- 后续授权（2026-12-06）：用户要求「上传git 1.1.4 图片这些也传」，允许把完成的本地工作提交、推送并发布 v1.1.4 测试版及图片。初始禁止发布条款用于本地初验阶段，现按该授权交付；旧 v1.1.3 附件保持。
