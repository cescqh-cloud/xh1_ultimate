# X-H1 2.15 人脸与人眼检测接口验证

**首轮结论　可以继续验证单窗裁切。现有证据不足以做机内三窗补搜，或宣称对焦准确率有提升。** 保留现有 AF Boost。实验分支 `feat/af-face-enhancement` 只加入电脑回放工具、测试和本记录，未改机身、启动包、帧率或镜头控制。

| 要判断的问题 | 这一轮取得的证据 | 尚缺的证据 |
|---|---|---|
| 能拿到检测帧吗？ | ARM 代码能从两个模拟帧槽取出不同地址，提交给人脸驱动。眼部任务实际读到了带标记的模拟像素。 | 真实取景帧、物理地址、像素排列和有效期。 |
| 能送入放大的局部图吗？ | 单独换掉人脸输入参数，模拟的输入寄存器就指向新缓冲区。 | 硬件 DMA 是否能读取新像素、缓存是否同步、真实候选是否随图像改变。 |
| 能改变真实 AF 目标吗？ | 合成候选能改变发布框、内部读取结果和眼部取样位置。只移动上层框，后两者不动。 | AF 决策实际选择的目标、合焦平面与时间。 |

## 最重要的对照实验

假设在 640×480 原图中裁出居中的 320×240，再放大回 640×480。放大图的横坐标 160 对应原图的 `160 + 160 × 320 / 640 = 240`。如果原图上的眼部搜索直接使用 160，就会向左偏 80 像素。

实验把原帧 B 留在帧槽里，只在虚拟 CPU 传入人脸请求时改用 A。每四字节分别填入 A 的 `37,38,250,251` 和 B 的 `128,129,252,253`。人脸侧写入 A 的地址，随后眼部任务取回 B。两个 32×32 窗口的输出只含 128、129。下表中的候选坐标由实验提供，没有在照片上运行人脸识别。

| 输入条件 | 上层框中心 x | 眼部任务实际取样 x 范围 | 回放记录 |
|---|---:|---:|---|
| 向人脸结果区提供放大图位置 | 160 | 145–173 | `scheduled.split` |
| 手工提供已换算的中心 | 240 | 225–253 | `scheduled.split_x240` |
| 中心人脸基线 | 320 | 306–334 | `frames.center` |
| 只把三份上层框的中心改成 160 | 160 | 306–334 | `frames.public_only` |

后两组的 2,048 次读地址序列逐项对应，摘要相同。另行调用 `0x019518A4` 重新取框，两种视图仍给出 x=320。分别清空当前记录或历史计数，上层框仍在，单独发起的眼部请求都返回 `0x86`，没有进入眼部队列。**回映必须覆盖内部人脸数据、历史和眼部搜索所用坐标。** 此处只对照了中心横坐标，完整的大小、边缘、纵坐标、旋转和跨帧回映仍需验证。

## 可复核的接口位置

以下是两份 Ultimate 完整镜像的虚拟地址。测试固定了 4∶3 几何、设置值、计时与初始状态。Unicorn 执行镜像内 ARM 指令，队列收发、锁、寄存器和完成信号由测试提供。每项独立启动虚拟环境。未模拟真实并发、硬件检测、缓存或传感器。

| 环节 | 证据 |
|---|---|
| 注册和选帧 | `0x01AE9658` 注册 face 任务 `0x4B` 与 eye 任务 `0x84`。选帧入口 `0x01A8D5E4` 使用两组不同的帧槽，记录步长 32 字节。无就绪帧时没有提交。 |
| 人脸输入 | `0x0191AC84 → 0x01AE94AC → 0x01AF07BC`。第二个入口的第二参数指向描述块，偏移 0 为帧指针，偏移 8、10 为 16 位宽高。模拟 `0xFFF71048` 收到帧地址，`0xFFF71004` 收到 1。基址加 8 通过，加 4 返回 −255，未启动也未占槽，但驱动状态已变为 2。未证明可立即重试。 |
| 尺寸 | 在每次从 640×480 初始化的测试中，`0xFFF71040` 的宽高由预设控制。请求 320×240 得到 640×240，404×303 和 508×381 均得到 640×480，416×312 得到 416×312。不能靠改宽高完成裁切。 |
| 原始候选 | `0x01AE9114` 读取计数低 5 位，最多取 10 组三个 32 位字。写入计数 0、1、10、16、32，对应读字数 0、3、30、30、0。该上限只适用于所测读取路径。 |
| 坐标与历史 | 合成的第 0 档候选按 408×305 网格和 Q7 定点坐标提供。历史块 `0x02598FA0` 与当前块 `0x0259D160` 进入眼部请求。三个水平位置发布为 (160,240)、(320,240)、(480,240)。`0x0191905C` 生成上层记录，再经 `0x01A8D56C` 复制 884 字节。 |
| 自动调度 | `scheduled` 组让任务循环自己选择处理函数。状态 3、4 均经过 `0x16CE → 0x15E3 → 0x18C5 → 0x1615`，帧槽占用掩码从 `2` 到 `0x100000` 再到 `0`。状态 3 没有调用测试提供的上层通知，状态 4 调用了一次。状态 4 关闭眼部开关时掩码从 2 直接变为 0。 |
| 眼部取样 | `0x01A8D428` 调用 `0x01919B24`，发送 152 字节任务。眼部工作函数 `0x01AE7F34` 调用 `0x01AE74C4`，在 `0x01AE764C` 读取单字节。本例行距 1,280 字节，每四字节取前两个位置。该证据限于眼部 CPU 采样，不能确定人脸硬件格式或色度顺序。 |

`frames` 组在状态 12 发布后单独调用眼部接口，便于比较改框、空帧和缺记录情形。状态编号与 AF-S、AF-C 的对应关系未确定。[富士 X-H1 自动对焦手册](https://fujifilm-dsc.com/en/manual/x-h1/taking_photo/autofocus/index.html#focus_mode)明确说明静态拍照 AF-C 不提供眼部检测 AF。本次回放没有解锁该功能。

## XP4 方案怎么取舍

- **三窗与局部放大**　[上游设计](https://github.com/xlxsui/fuji-xp4-face/blob/016c946f4e2a48d867b18e0d7dd4629930e69416/docs/开发与适配.md#L15-L37)将三档裁切都缩放回 640×480。可以沿用这个实验思路。下一步先固定一个居中窗口，核实同一帧全图与局部输入是否产生可回映的真实候选。
- **补搜与重捕获**　[上游候选补救](https://github.com/xlxsui/fuji-xp4-face/blob/016c946f4e2a48d867b18e0d7dd4629930e69416/firmware/native_xp4_empty_rescue.c)依赖特定工作描述。X-H1 路径已见 10 组读取上限，不应照搬 16 槽假设。全图和局部的历史、重新搜索时机和失效条件需要多帧证据。可复用 [xh1_focus 的 F1](https://github.com/cescqh-cloud/xh1_focus/tree/a811d098e1d3fc4dfc78fed219f912aa6e7f9196) 评价遮挡恢复，暂无实拍收益数据。
- **人眼优化**　可用两次取样的输出做等价性基线。[上游眼部重采样](https://github.com/xlxsui/fuji-xp4-face/blob/016c946f4e2a48d867b18e0d7dd4629930e69416/firmware/native_eye_flow.c)与[缺眼补搜](https://github.com/xlxsui/fuji-xp4-face/blob/016c946f4e2a48d867b18e0d7dd4629930e69416/firmware/native_eye_window36.c)使用 XP4 专有地址和结构，尚无 X-H1 眼点精度或耗时数据。
- **内存**　[上游运行结构](https://github.com/xlxsui/fuji-xp4-face/blob/016c946f4e2a48d867b18e0d7dd4629930e69416/firmware/native_xp4_af3_runtime.c#L11-L45)含两张 614,400 字节输入、两份历史及一个初始模板，再加[缩放区](https://github.com/xlxsui/fuji-xp4-face/blob/016c946f4e2a48d867b18e0d7dd4629930e69416/strategies/native_xp4_af3.h#L27)，这些数组共 1,632,264 字节，约 1.56 MiB。X-H1 的可用连续内存未测。

**继续条件**　要先有获授权的真机记录，能按帧号对应原帧地址、行距、释放时刻、缓存交接、真实候选与时延。再用同场景、同焦段、前后两个不同距离的人脸，核对 AF 选择和实际成片焦平面。当前没有设备侧记录，停在离线接口验证，不制作上机包。

## 复现与证据

基线为 [Ultimate 提交 b00358d](https://github.com/cescqh-cloud/xh1_ultimate/commit/b00358d29bc4f523317f77e33a9699c9a849f1de)，与本轮读取的 `feat/af-and-xpan`、`v1.1.7-beta` 一致。使用 [v1.1.7-beta](https://github.com/cescqh-cloud/xh1_ultimate/releases/tag/v1.1.7-beta) 和 [v1.1.6](https://github.com/cescqh-cloud/xh1_ultimate/releases/tag/v1.1.6) 完整 SD 包内的 `ffboot.bin`，各 51,232,768 字节。两包均对照发布清单验证，beta 另核对了解压文件的发布哈希。11 处所选区间逐字节相同。没有对照未修改的原厂镜像。

两版各 23 项测试通过，其中新增 17 项、仓库原有 6 项。去掉版本与哈希，回放 JSON 相同。beta 原有 AF Boost 和 XPan 集成仿真通过，原帧率指令保留。快捷录像独立与组合仿真共 43 项断言通过。没有运行需要原厂输入的完整构建或突变验证。电脑运行耗时不能作为相机延迟。

在仓库根目录或解压后的实验包根目录运行以下命令。实测 Python 3.9.6、Unicorn 2.1.4。仅使用有权分析的本地完整镜像。工具会拒绝快启文件、长度不符及未知哈希。

```sh
python3 -m venv .venv
.venv/bin/python -m pip install unicorn==2.1.4
export XH1_FACE_IMAGE="/path/to/full/ffboot.bin"
.venv/bin/python -m unittest discover -s tools -p 'test_af_face.py' -v
.venv/bin/python tools/af_face_replay.py --fw "$XH1_FACE_IMAGE" > replay.json
```

实验包中的 `evidence/images.json` 列出哈希和对比区间，`beta.json`、`stable.json` 为两次回放，文本文件为测试日志。`published` 依次记录数量、首框左上角 x/y、宽高、中心 x/y。`events` 每行是目标任务、事件号、字节数。`after` 是人脸处理后的驱动状态、管理状态、等待标记、帧槽掩码。眼部轨迹摘要按顺序对相对地址的小端 32 位值计算。

## 许可边界

[上游声明 GPL-2.0-only](https://github.com/xlxsui/fuji-xp4-face/blob/016c946f4e2a48d867b18e0d7dd4629930e69416/Cargo.toml#L6)。Ultimate 基线未见覆盖全仓代码的许可证，Spektrafilm 单独许可仅涉及相关衍生参数。无法确认合并分发的兼容性，详见 [GPLv2 第 2、3 节](https://opensource.org/license/GPL-2.0) 与 [GitHub 对未附许可证的说明](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/customizing-your-repository/licensing-a-repository)。本轮没有复制、链接或打包 XP4 代码和表格。[富士固件下载条款](https://www.fujifilm-x.com/global/support/download/firmware/cameras/x-h1/)列有逆向工程限制，后续设备工作及分发需核实适用授权。交付不含固件、相机照片或可安装补丁。
