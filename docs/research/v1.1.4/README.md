# v1.1.4 研究、图片与验证索引

2026-12-06。**离线通过，真机待测。** 肩屏与帮助实现基于 `1ca525a` 本地基线；本次按用户要求上传 v1.1.4。原始照片、RAF 和 SD 卡私人文件备份不随发布提供。

## 肩屏

![肩屏原始/反色位图资源，非真机照片](../top-lcd-film/offline_preview.png)

- [UI / MODE / BKUP、专用缓存与局部显示补丁](../top-lcd-film/README.md)
- [实验范围和后续发布授权](../top-lcd-film/SPEC.md)
- [一页真机清单](../top-lcd-film/HARDWARE_CHECKLIST.md)
- [20 组回归与损坏突变摘要](../top-lcd-film/verification_summary.json)
- [原生肩屏验证器](../../../scripts/verify_top_lcd_film.py)

核对 ACROS 红 MODE15/UI18 与 RA MODE22/UI27。C 槽编辑光标、持久槽值不能证明当前配方身份，暂不显示 C 编号。

## 菜单说明与启动

- [彩色 FX 蓝、色彩效果三档说明](../effect-help.md) · [原生菜单验证器](../../../scripts/verify_effect_help.py)
- [富士 SD 快启公开案例、X-H1 加载阶段及卡读取数据](../sd-boot/README.md)
- [20 组电脑未缓存读取数据](../sd-boot/card_read_benchmark.csv)

当前效果字节的完整重启恢复与 WA/AA 条件成像旁路仍未修复。当前卡上两份启动文件都连续，电脑读取粒度对吞吐的影响不能直接换算为相机启动提速。

## 胶片曲线与已有图标

![沿用参数的六款胶片 RGB 控制点中文概览](../v1.1.3/curve_profiles.jpg)

v1.1.4 未改变这些矩阵、曲线或配方。以下图片随 Release 单独提供，也保留在仓库和研究包内：

- [曲线中文概览 JPG](../v1.1.3/curve_profiles.jpg)
- [控制点 PNG](../v1.1.3/curve_control_points.png) · [控制点 SVG](../v1.1.3/curve_control_points.svg)
- [原有 GVFF 图标预览](../../icons_preview.png)
- [本次肩屏预览 PNG](../top-lcd-film/offline_preview.png)

控制点图是参数可视化，不是真机曲线标定。旧版 [110 对 RAW/JPEG 观察、AA 和保存研究](../v1.1.3/README.md) 继续保留；不提供私人原片。
