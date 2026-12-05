# X-H1 肩屏胶片标识 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [x]`) syntax for tracking.

**Goal:** 在原厂照片肩屏胶片位显示已加入构建的六款胶片缩写。

**Architecture:** 用两个肩屏选择器局部入口补 live/cache 路径，仅接受 P/S/A/M 的已知新增 UI。固定 32×26 单色资源放 seg0，三个资源查找适配器保留原表、原位图合成和硬件提交，避免 seg0 早期依赖 seg1。选图模板在栈上复制，由原厂队列复制字段；不改缓存生产者。

**Tech Stack:** Python、项目现有 ARM 编码辅助、Unicorn、Capstone、Pillow（预览）。无新依赖。

**Spec:** [实验范围](../../research/top-lcd-film/SPEC.md)

## Global Constraints

- 默认关闭；关闭时二进制等于基线；开启时独立目录/包名。
- 原厂 16 款、未知回退、录像、保存与成像逻辑不变；不刷 Flash。
- 20 档只有四款新增，22 档有六款；ACROS-R MODE15/UI18，RA MODE22/UI27。
- 无真机，只能宣称离线结果；不提交、不推送、不发布。

## Review Focus

1. seg0 图形资源不得依赖未加载的 seg1；用仅映射 seg0 的原厂资源路径检查。
2. helper 必须保留输入寄存器、LR、SP 与 CPSR；验证三个资源入口。
3. 缓存与实时不一致时不能猜胶片；比较原厂/未知/录像的完整入队序列。
4. 栈上模板寿命必须足够；实际运行原厂队列复制并检查返回后保存的 glyph/坐标。
5. 正常/反色、边缘位置及长图标不得改变原厂像素；以原厂 ARM 合成器作逐字节差分。

### Task 1: 原生选择器与位图回归探针

**Files:** Create `scripts/verify_top_lcd_film.py`。

**Interfaces:** `verify(stock: bytes, baseline: bytes, image: bytes, film_count: int) -> dict`，CLI 接受 `--stock --baseline --image --film-count --output`。执行真实 ARM，边界只模拟 journal/memory primitive 或捕获入队；合成器运行完整 glyph opcode。

- [x] 写新增胶片应输出唯一 glyph 的断言，以及原厂/未知/录像差分、RA/ACROS-R 和 20/22 边界。
- [x] 在 v1.1.3 上运行，Expected: 新增胶片空白/PROVIA 导致断言失败。
- [x] 增加原生位图合成/资源查找差分及寄存器保护检查。

### Task 2: 默认关闭局部补丁与构建入口

**Files:** Create `patch_xh1_top_lcd.py`；Modify `patch_xh1_ultimate.py`、`build_sd.py`。

**Interfaces:** `build_resources(start: int, films: list[dict]) -> tuple[bytes, list[tuple[int,int,int,str]], dict]`；`build_selectors(start: int, films: list[dict], templates: int) -> tuple[bytes, list[tuple[int,int,int,str]]]`；末尾添加布尔参数 `experimental_top_lcd_film=False`。

- [x] 仅开关开启时分配资源/栈模板与局部守卫；所有改写校验原字。
- [x] 两个 CLI 增加开关，SD 默认输出分实验/常规目录并保留拒绝覆盖。
- [x] 关闭开关重建，Expected: SHA-256 `0fe72c56d9ea8408ac8fe6d16a29ea395668a81eb697d551c96c8c3ec726a584`。
- [x] 开启后运行 Task 1，Expected: 所有离线检查通过；原厂/录像/未知零差异。

### Task 3: 回归、交付和审查

**Files:** Create `docs/research/top-lcd-film/README.md`、`HARDWARE_CHECKLIST.md`；分析输出与 SD 包放仓库之外。

- [x] 构建 20/22 开关对照；覆盖现有 v1.1.3 回归脚本。
- [x] 固定图标预览，核对两个字母完整位于 32×26。
- [x] 独立 FAT32 SD 包仅含 ffboot、原 ffsys、SHA 清单、说明和真机清单；记录 zip SHA。
- [x] 一次新上下文审查整个未提交变更，修正重要问题并重跑相关回归。
- [x] 最终列清修改文件与「离线通过，真机待测」；不 commit/push/Release。

## 执行记录

- 基线工作区干净；隔离分支 `feat/top-lcd-film-local`，起点 `1ca525a`。
- 缓存已知生产者写 UI；不采用 UI→BKUP 生产者修正，因为会影响录像入队。
- C 槽标识暂不实现：原厂 Q/持久槽值在手动改参后仍保留，不能代表配方身份。
- Task 1/2: complete — 原版 60 项新增功能断言失败；实验版通过原生 getter/队列/字模验证；20/22 关闭开关与旧版逐字节相同。
- Final: fixed — 独立审查实证初版验证器可接受回滚高度/宽度查找并清空字模的镜像。已增加逐款冻结指纹、三处描述符同源检查、原生最大高度和新旧混排；五种独立突变均拒绝，实际镜像通过。
- Ruling: 资源扩展只在显示资源查找层进行，早期 helper 与位图均留在 seg0 — 避免增加 seg0→seg1 启动依赖；实际并发切换、背光和栈余量仍由真机清单验证。

- Task 3: complete — 最终20组回归、20/22肩屏验证及六种损坏突变通过；独立测试包逐文件回读、补丁正反向检查完成。G卡组合版SHA与连续簇链校验通过，真机仍待测。

- 后续授权（2026-12-06）：用户要求「上传git 1.1.4 图片这些也传」，允许把完成的本地工作提交、推送并发布 v1.1.4 测试版及图片。初始禁止发布条款用于本地初验阶段，现按该授权交付；旧 v1.1.3 附件保持。
