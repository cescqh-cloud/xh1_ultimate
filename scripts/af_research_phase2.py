"""X-H1 2.15 对焦研究第二阶段离线分析与 Unicorn 验证脚本（严格只读，不修改任何固件）。

涵盖三项只读验证：
1. `af_priority_and_consumer`: Unicorn 仿真 `0x01AF1994..0x01AF1A88` 触控/拨杆选点命中人脸历史框
   (`0x02598FA0`, 步长 `0x3C B`) 的优先级写入行为 (`+0x14`)，并静态核验 `0x019518A4` 的全部
   `seg1` 直接调用者与决策分支 (`0x019522A8..0x019522F8`)。
2. `mode0_table_analysis`: 只读校验 `FWUP0015.DAT` SHA-256，提取 `mode 0` 384 KiB 区间
   `[0x01450274, 0x014B0274)` 按 `255 - b` 还原，核验 `0x45288 B` 有效区 / `109,944 B` 全 `0xFF`
   尾区、11 组 `3,880` 条计数与字节分布统计（不输出任何原始模型字节）。
3. `remap_2x_validation`: 完整 2D `(cx, cy, w, h)` `remap_2x_box()` 覆盖 8 组典型及边缘位置，
   验证正逆映射与 Q7 写回误差 `<= 1 px`；并在 Unicorn 中直接运行原厂眼部旋转采样函数
   `0x01AE74C4` (`32×32`)，验证回映前后采样中心对齐效果。
"""
from __future__ import annotations

import hashlib
import json
import struct
from pathlib import Path
from typing import Any

import numpy as np
from capstone import CS_ARCH_ARM, CS_MODE_ARM, Cs
from unicorn import UC_ARCH_ARM, UC_HOOK_CODE, UC_MODE_ARM, UC_PROT_ALL, Uc
from unicorn.arm_const import (
    UC_ARM_REG_LR,
    UC_ARM_REG_PC,
    UC_ARM_REG_R0,
    UC_ARM_REG_R1,
    UC_ARM_REG_R2,
    UC_ARM_REG_R3,
    UC_ARM_REG_SP,
)

# 关键固件与资源常量（X-H1 2.15 原厂）
FWUP_EXPECTED_SHA256 = "98187635e5b3e8356fbd9ad91d2d9b45863f2b451d8ce04f3a418d06e99646d0"
MODE0_DAT_START = 0x01450274
MODE0_DAT_END = 0x014B0274
MODE0_GROUP_COUNTS = (30, 600, 50, 600, 50, 750, 100, 750, 100, 750, 100)
MODE0_EXPECTED_VALID_LEN = 0x45288  # 3,880 * 73 + 32 B 边界对齐/尾块

# AF 选框优先级与消费者地址
AF_PRIORITY_ENTRY = 0x01AF1994
AF_PRIORITY_END = 0x01AF1A88
MUTEX_LOCK_VA = 0x00D37AF4
MUTEX_UNLOCK_VA = 0x00D37B40
FACE_CTRL_VA = 0x01D09B14
FACE_HIST_VA = 0x02598FA0
FACE_STRIDE = 0x3C
AF_READ_FN_VA = 0x019518A4
AF_READ_DISPATCH_START = 0x019522A8
AF_READ_DISPATCH_END = 0x019522FC

# 眼部旋转采样与 2× 裁切基准
EYE_SAMPLE_FN_VA = 0x01AE74C4
FULL_W = 408
FULL_H = 305
CROP_OFF_X_Q7 = 102 * 128        # 13056 (204..306? 中心 2x 左边界 x=102)
CROP_OFF_Y_Q7 = int(76.25 * 128) # 9760  (中心 2x 上边界 y=76.25)

REPO_ROOT = Path(__file__).resolve().parents[1]
WORK_ROOT = REPO_ROOT.parent
DEFAULT_STOCK = WORK_ROOT / "analysis/stock_sd/ffboot.bin"
DEFAULT_DAT = WORK_ROOT / "analysis/FWUP0015.DAT"


def _find_bl_callers(image: bytes, target_va: int, start: int = 0x01800000, end: int = 0x01D00000) -> list[int]:
    """在指定 ARM 代码区间内扫描直接 `bl target_va` 的调用地址。"""
    callers: list[int] = []
    for addr in range(start, end, 4):
        word = struct.unpack_from("<I", image, addr)[0]
        if (word & 0x0F000000) == 0x0B000000:
            imm = word & 0x00FFFFFF
            if imm & 0x00800000:
                imm -= 0x01000000
            if addr + 8 + imm * 4 == target_va:
                callers.append(addr)
    return callers


def af_priority_and_consumer(stock_path: Path = DEFAULT_STOCK) -> dict[str, Any]:
    """方向 A1：仿真 `0x01AF1994..0x01AF1A88` 选框优先级写入，并静态核验 `0x019518A4` 调用链。"""
    stock = stock_path.read_bytes()

    # 3 个人脸历史框（Q7 单位：1 px = 128），分别为左上、居中、右下
    boxes = [
        (40 * 128, 30 * 128, 60 * 128, 60 * 128),    # 框 0: x∈(40,100), y∈(30,90)
        (160 * 128, 110 * 128, 80 * 128, 80 * 128),  # 框 1: x∈(160,240), y∈(110,190)
        (300 * 128, 200 * 128, 50 * 128, 50 * 128),  # 框 2: x∈(300,350), y∈(200,250)
    ]
    priority_val = 0x55
    cases = [
        ("hit_box_0", 70, 60, 0),
        ("hit_box_1", 200, 150, 1),
        ("hit_box_2", 325, 225, 2),
        ("outside_all", 10, 10, None),
        ("edge_exclusive_box_0", 40, 60, None),  # 汇编使用 ble/bge，严格开区间不含边界
    ]

    sim_results: list[dict[str, Any]] = []
    for name, tx, ty, expected_idx in cases:
        uc = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        uc.mem_map(0x01AF0000, 0x00010000, UC_PROT_ALL)
        uc.mem_write(0x01AF0000, stock[0x01AF0000:0x01B00000])
        uc.mem_map(0x01D09000, 0x00002000, UC_PROT_ALL)
        uc.mem_map(0x02598000, 0x00002000, UC_PROT_ALL)
        uc.mem_map(0x00D37000, 0x00002000, UC_PROT_ALL)

        mutex_events: list[str] = []

        def stub_mutex(mu: Uc, addr: int, _sz: int, _data: Any) -> None:
            if addr == MUTEX_LOCK_VA:
                mutex_events.append("lock")
                mu.reg_write(UC_ARM_REG_R0, 0)
            elif addr == MUTEX_UNLOCK_VA:
                mutex_events.append("unlock")
            mu.reg_write(UC_ARM_REG_PC, mu.reg_read(UC_ARM_REG_LR))

        uc.hook_add(UC_HOOK_CODE, stub_mutex, begin=MUTEX_LOCK_VA, end=MUTEX_LOCK_VA)
        uc.hook_add(UC_HOOK_CODE, stub_mutex, begin=MUTEX_UNLOCK_VA, end=MUTEX_UNLOCK_VA)

        # 初始化控制块与触控/拨杆点（代码将 +0x274 / +0x276 左移 7 位转为 Q7）
        uc.mem_write(FACE_CTRL_VA + 0x06, bytes([priority_val]))
        uc.mem_write(FACE_CTRL_VA + 0x270, bytes([1]))
        uc.mem_write(FACE_CTRL_VA + 0x274, struct.pack("<HH", tx, ty))

        # 写入 3 个人脸历史框：计数在 +0，每框步长 0x3C，+0x06/+0x08 左上，+0x10/+0x12 宽高，+0x14 优先级
        uc.mem_write(FACE_HIST_VA, bytes([len(boxes)]))
        for i, (bx, by, bw, bh) in enumerate(boxes):
            base = FACE_HIST_VA + i * FACE_STRIDE
            uc.mem_write(base + 0x06, struct.pack("<HH", bx, by))
            uc.mem_write(base + 0x10, struct.pack("<HH", bw, bh))
            uc.mem_write(base + 0x14, struct.pack("<H", 0))

        uc.emu_start(AF_PRIORITY_ENTRY, AF_PRIORITY_END, count=10000)
        pc = uc.reg_read(UC_ARM_REG_PC)
        prios = [
            struct.unpack("<H", uc.mem_read(FACE_HIST_VA + i * FACE_STRIDE + 0x14, 2))[0]
            for i in range(len(boxes))
        ]
        hit_indices = [i for i, v in enumerate(prios) if v == priority_val]
        assert pc == AF_PRIORITY_END, f"{name}: stopped at {pc:#x}"
        assert mutex_events == ["lock"], f"{name}: unexpected mutex events {mutex_events}"
        assert hit_indices == ([] if expected_idx is None else [expected_idx]), (name, prios)
        sim_results.append({
            "case": name,
            "touch_px": [tx, ty],
            "expected_box": expected_idx,
            "priorities_hex": [hex(v) for v in prios],
            "hit_indices": hit_indices,
        })

    # 静态核验 0x019518A4 的全部 seg1 调用者与决策分支
    callers = _find_bl_callers(stock, AF_READ_FN_VA)
    cs = Cs(CS_ARCH_ARM, CS_MODE_ARM)
    dispatch_insns = [
        f"{ins.address:#010x}: {ins.mnemonic} {ins.op_str}"
        for ins in cs.disasm(stock[AF_READ_DISPATCH_START:AF_READ_DISPATCH_END], AF_READ_DISPATCH_START)
    ]
    return {
        "priority_simulation": sim_results,
        "af_read_fn": hex(AF_READ_FN_VA),
        "af_read_callers": [hex(c) for c in callers],
        "decision_block_base_state": "0x020532f0",
        "decision_block_disasm": dispatch_insns,
    }


def mode0_table_analysis(dat_path: Path = DEFAULT_DAT) -> dict[str, Any]:
    """方向 A2：只读校验 `FWUP0015.DAT` 并统计 `mode 0` 384 KiB 人脸特征块分布（不输出原始字节）。"""
    raw = dat_path.read_bytes()
    sha256 = hashlib.sha256(raw).hexdigest()
    assert sha256 == FWUP_EXPECTED_SHA256, f"FWUP0015.DAT SHA-256 mismatch: {sha256}"

    section = raw[MODE0_DAT_START:MODE0_DAT_END]
    assert len(section) == 384 * 1024
    # 按 255 - b 还原（与 AF-01 已证实的取反存储格式一致）
    decoded = np.bitwise_xor(np.frombuffer(section, dtype=np.uint8), 0xFF)
    non_ff_idx = np.flatnonzero(decoded != 0xFF)
    last_non_ff = int(non_ff_idx[-1])
    valid_len = last_non_ff + 1
    tail_len = len(decoded) - valid_len
    tail_all_ff = bool(np.all(decoded[valid_len:] == 0xFF))

    total_entries = sum(MODE0_GROUP_COUNTS)
    expected_entry_bytes = total_entries * 73  # 8 B 坐标 + 64 B (128×4-bit) 评分 + 1 B 阈值
    valid = decoded[:valid_len]

    # 按 32 KiB 窗口统计宏观分布（不泄露原始特征字节）
    chunks: list[dict[str, Any]] = []
    for off in range(0, valid_len, 0x8000):
        seg = valid[off : min(off + 0x8000, valid_len)]
        chunks.append({
            "offset": hex(off),
            "size": int(len(seg)),
            "mean": round(float(seg.mean()), 2),
            "std": round(float(seg.std()), 2),
            "zero_ratio": round(float(np.mean(seg == 0)), 4),
            "ff_ratio": round(float(np.mean(seg == 0xFF)), 4),
        })

    # 统计 4-bit 半字节对称性（参考 AF-01：评分表为 [-7,+7]，0x8 应仅在非评分字节出现）
    lo = valid & 0x0F
    hi = (valid >> 4) & 0x0F
    nibble_8_ratio = float((np.sum(lo == 8) + np.sum(hi == 8)) / (2 * len(valid)))

    return {
        "fwup_sha256": sha256,
        "mode0_range": [hex(MODE0_DAT_START), hex(MODE0_DAT_END)],
        "total_bytes": int(len(decoded)),
        "valid_bytes": valid_len,
        "expected_valid_bytes": MODE0_EXPECTED_VALID_LEN,
        "tail_ff_bytes": tail_len,
        "tail_all_ff": tail_all_ff,
        "group_counts": list(MODE0_GROUP_COUNTS),
        "total_entries": total_entries,
        "entries_x_73_bytes": expected_entry_bytes,
        "alignment_remainder_bytes": valid_len - expected_entry_bytes,
        "valid_mean": round(float(valid.mean()), 2),
        "valid_std": round(float(valid.std()), 2),
        "raw_nibble_0x8_ratio": round(nibble_8_ratio, 4),
        "chunks": chunks,
        "note": "仅统计结构与宏分布，不输出原始模型字节；硬件 7-bit 索引量化函数与多窗口融合逻辑仍属真机待证。",
    }


def remap_2x_box(box_q7: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    """完整 2D `(x, y, w, h)` 中心 2× 裁切图 Q7 坐标回映至原图 `408×305` Q7 坐标系。

    与前序 `AF-02` 保持精确一致：
    - `x' = (x >> 1) + 102 * 128` (`13056`)
    - `y' = (y >> 1) + 76.25 * 128` (`9760`)
    - `w' = w >> 1`, `h' = h >> 1`
    """
    x, y, w, h = box_q7
    return (
        (x >> 1) + CROP_OFF_X_Q7,
        (y >> 1) + CROP_OFF_Y_Q7,
        w >> 1,
        h >> 1,
    )


def inverse_crop_2x_box(full_box_q7: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    """原图 `408×305` Q7 框投影至中心 2× 裁切坐标系（用于闭环精度检验）。"""
    x, y, w, h = full_box_q7
    return (
        (x - CROP_OFF_X_Q7) << 1,
        (y - CROP_OFF_Y_Q7) << 1,
        w << 1,
        h << 1,
    )


def _run_eye_sample_arm(stock: bytes, src_bytes: bytes, cx: int, cy: int, angle: int = 0) -> np.ndarray:
    """在 Unicorn ARMv7 中直接运行原厂 `0x01AE74C4` (`32×32` 眼部旋转采样)。"""
    uc = Uc(UC_ARCH_ARM, UC_MODE_ARM)
    uc.mem_map(0x01800000, 0x00600000, UC_PROT_ALL)
    uc.mem_write(0x01800000, stock[0x01800000:0x01E00000])
    base = 0x10000000
    uc.mem_map(base, 0x00100000, UC_PROT_ALL)

    src_buf = base + 0x10000
    dst_buf = base + 0x60000
    ctr_ptr = base + 0x70000
    sp = base + 0x90000
    stop = base + 0x0010

    uc.mem_write(src_buf, src_bytes)
    uc.mem_write(ctr_ptr, struct.pack("<HH", cx, cy))
    uc.mem_write(sp, struct.pack("<5I", 1024, angle, src_buf, FULL_W, FULL_H))
    uc.reg_write(UC_ARM_REG_R0, dst_buf)
    uc.reg_write(UC_ARM_REG_R1, 32)
    uc.reg_write(UC_ARM_REG_R2, 32)
    uc.reg_write(UC_ARM_REG_R3, ctr_ptr)
    uc.reg_write(UC_ARM_REG_SP, sp)
    uc.reg_write(UC_ARM_REG_LR, stop)
    uc.emu_start(EYE_SAMPLE_FN_VA, stop, count=500000)
    assert uc.reg_read(UC_ARM_REG_PC) == stop
    return np.frombuffer(bytes(uc.mem_read(dst_buf, 32 * 32)), dtype=np.uint8).reshape(32, 32).copy()


def remap_2x_validation(stock_path: Path = DEFAULT_STOCK) -> dict[str, Any]:
    """方向 B：完整 2D `(cx, cy, w, h)` 回映 8 组位置闭环精度 + `0x01AE74C4` 32×32 眼部采样对齐。"""
    stock = stock_path.read_bytes()

    # 8 组覆盖全图中心 2× 区域内的典型与边缘框（原图 px: x, y, w, h）
    test_boxes_px = [
        ("center", 184, 132, 40, 40),
        ("top_left", 106, 80, 28, 28),
        ("top_right", 270, 80, 32, 32),
        ("bottom_left", 106, 194, 30, 30),
        ("bottom_right", 272, 196, 30, 30),
        ("mid_left_small", 120, 140, 18, 20),
        ("mid_right_tall", 250, 128, 24, 38),
        ("extreme_corner", 103, 77, 16, 16),
    ]

    box_results: list[dict[str, Any]] = []
    max_err_px = 0.0
    for label, x, y, w, h in test_boxes_px:
        full_q7 = (x * 128, y * 128, w * 128, h * 128)
        crop_q7 = inverse_crop_2x_box(full_q7)
        recovered_q7 = remap_2x_box(crop_q7)
        errs_px = [abs(a - b) / 128.0 for a, b in zip(full_q7, recovered_q7)]
        max_case_err = max(errs_px)
        max_err_px = max(max_err_px, max_case_err)
        # 中心坐标检验
        orig_cx, orig_cy = x + w / 2.0, y + h / 2.0
        rec_cx = (recovered_q7[0] + recovered_q7[2] / 2.0) / 128.0
        rec_cy = (recovered_q7[1] + recovered_q7[3] / 2.0) / 128.0
        assert max_case_err <= 1.0, (label, errs_px)
        box_results.append({
            "case": label,
            "full_xywh_px": [x, y, w, h],
            "crop_center_px": [
                round((crop_q7[0] + crop_q7[2] / 2.0) / 128.0, 2),
                round((crop_q7[1] + crop_q7[3] / 2.0) / 128.0, 2),
            ],
            "recovered_center_px": [round(rec_cx, 2), round(rec_cy, 2)],
            "orig_center_px": [round(orig_cx, 2), round(orig_cy, 2)],
            "max_err_px": round(max_case_err, 4),
        })

    # Unicorn 实跑原厂 0x01AE74C4 32×32 眼部采样对齐对比
    # YCbCr 4:2:2（注意固件内部按 row + (x>>1)*4 + (x&1) 读 Y0/Y1）
    rng = np.random.default_rng(2026)
    eye_y = rng.integers(20, 235, size=(FULL_H, FULL_W), dtype=np.uint8)
    src = np.full((FULL_H, FULL_W // 2, 4), 128, dtype=np.uint8)
    src[:, :, 0] = eye_y[:, 0::2]
    src[:, :, 1] = eye_y[:, 1::2]
    src_bytes = src.tobytes()

    # 选原图人脸左眼位置 (cx=200, cy=140)，对应 2× 裁切坐标系 (cx=196, cy=127.5→128)
    target_cx, target_cy = 200, 140
    crop_box = inverse_crop_2x_box(((target_cx - 16) * 128, (target_cy - 16) * 128, 32 * 128, 32 * 128))
    unremapped_cx = int(round((crop_box[0] + crop_box[2] / 2.0) / 128.0))
    unremapped_cy = int(round((crop_box[1] + crop_box[3] / 2.0) / 128.0))
    rec_box = remap_2x_box(crop_box)
    remapped_cx = int(round((rec_box[0] + rec_box[2] / 2.0) / 128.0))
    remapped_cy = int(round((rec_box[1] + rec_box[3] / 2.0) / 128.0))

    # 同时测试正视角 (0°) 与微倾 (15°) 采样一致性
    angle_checks: list[dict[str, Any]] = []
    for angle in (0, 15):
        ref_patch = _run_eye_sample_arm(stock, src_bytes, target_cx, target_cy, angle=angle)
        bad_patch = _run_eye_sample_arm(stock, src_bytes, unremapped_cx, unremapped_cy, angle=angle)
        fix_patch = _run_eye_sample_arm(stock, src_bytes, remapped_cx, remapped_cy, angle=angle)
        bad_mad = float(np.mean(np.abs(ref_patch.astype(np.float32) - bad_patch.astype(np.float32))))
        fix_mad = float(np.mean(np.abs(ref_patch.astype(np.float32) - fix_patch.astype(np.float32))))
        angle_checks.append({
            "angle_deg": angle,
            "target_center": [target_cx, target_cy],
            "unremapped_center": [unremapped_cx, unremapped_cy],
            "remapped_center": [remapped_cx, remapped_cy],
            "unremapped_mad": round(bad_mad, 3),
            "remapped_mad": round(fix_mad, 3),
            "exact_match": bool(np.array_equal(ref_patch, fix_patch)),
        })

    return {
        "box_cases": box_results,
        "max_box_err_px": round(max_err_px, 4),
        "eye_sample_fn": hex(EYE_SAMPLE_FN_VA),
        "angle_checks": angle_checks,
        "switch_preconditions": [
            "严禁触碰 0x00D52CD0 (AF 坐标系)",
            "默认关闭 RAM 开关 CROP2X_FLAG_VA=0x01D09B1F=0，全图 100% 透传原厂",
            "与 AF-02 单点 0x01AF1994 回映桩及 AF 异步抢占收尾桩 (0x017F6C1C) 独立验证后再评估开关包",
            "须补充真机同镜头/曝光/距离 ≥20 组/场景对照实拍成片率验收",
        ],
    }


def run_all(stock_path: Path = DEFAULT_STOCK, dat_path: Path = DEFAULT_DAT) -> dict[str, Any]:
    """执行全部三项第二阶段只读研究与仿真校验。"""
    return {
        "af_priority_and_consumer": af_priority_and_consumer(stock_path),
        "mode0_table_analysis": mode0_table_analysis(dat_path),
        "remap_2x_validation": remap_2x_validation(stock_path),
    }


if __name__ == "__main__":
    print(json.dumps(run_all(), ensure_ascii=False, indent=2))
