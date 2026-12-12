"""对同一完整镜像的原快启和 VPB-XH1 快启做差分与 ARM 离线验证。"""

import argparse
import struct
import sys
from pathlib import Path

from unicorn import UC_ARCH_ARM, UC_HOOK_MEM_WRITE, UC_MODE_ARM, Uc
from unicorn.arm_const import UC_ARM_REG_CPSR, UC_ARM_REG_PC, UC_ARM_REG_R0

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import build_fastboot as fb  # noqa: E402


def check_cpu(image: bytes, enabled: bool, core: int, source: int) -> None:
    cpu = Uc(UC_ARCH_ARM, UC_MODE_ARM)
    cpu.mem_map(0, 0x40000)
    cpu.mem_write(0, image)
    cpu.mem_write(fb.BOOT_SOURCE_VA, struct.pack("<I", source))
    writes = []

    def log_write(_, access, address, size, value, context):
        writes.append((address, size, value))

    cpu.hook_add(UC_HOOK_MEM_WRITE, log_write)
    # 注入 MPIDR 返回值，在电源跳板或原厂从核入口停止，不模拟供电硬件。
    cpu.reg_write(UC_ARM_REG_R0, core)
    stop = 0x100 if core else fb.BOOT0_VA + (36 if enabled else 20)
    cpu.emu_start(fb.BOOT0_VA + 4, stop, count=10)
    assert cpu.reg_read(UC_ARM_REG_PC) == stop
    expected = [(fb.BOOT_SOURCE_VA, 4, 1)] if enabled and core == 0 else []
    assert writes == expected, (core, source, writes)
    if core:
        return

    # 逐一执行 Loader 中的实际取值与比较指令，包括最早的 PC 相对寻址。
    for start, end in ((0x104, 0x110), (0x59C, 0x5AC), (0x5E8, 0x5F8), (0x66C, 0x67C)):
        cpu.emu_start(start, end, count=4)
        assert cpu.reg_read(UC_ARM_REG_PC) == end
        equal = bool(cpu.reg_read(UC_ARM_REG_CPSR) & (1 << 30))
        assert equal == (enabled or source == 1), (hex(start), source, equal)
    assert writes == expected


def verify(control: bytes, grip: bytes) -> None:
    assert len(control) == len(grip) and fb.PATCH_DATA_START < len(grip) <= 0x40000
    assert fb.rd32(grip, 0x20) == fb.BOOT0_VA
    assert fb.rd32(grip, fb.BOOT0_VA) == 0xEE100FB0
    assert grip[:0x24014] == control[:0x24014]
    assert grip[0x24024:0x241FC] == control[0x24014:0x241EC]  # 原 472 字节电源跳板
    assert not any(grip[0x241FC:fb.STAGE_A_VA])
    assert grip[fb.STAGE_A_VA:] == control[fb.STAGE_A_VA:]  # 含全部镜像差分
    for image, enabled in ((control, False), (grip, True)):
        for core in range(4):
            for source in (0, 1, 2, 0xFFFFFFFF):
                check_cpu(image, enabled, core, source)
    print("手柄与原快启对照通过。32 组模拟输入，主核 4 处判断、从核、原电源跳板及后续数据均符合预期。")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("control", type=Path, help="未指定启动源的对照 ffboot.bin")
    parser.add_argument("grip", type=Path, help="--force-boot-source 1 生成的 ffboot.bin")
    args = parser.parse_args()
    verify(args.control.read_bytes(), args.grip.read_bytes())
