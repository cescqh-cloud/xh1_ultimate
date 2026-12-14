"""Fujifilm X-H1 (Ver. 2.15) AF 增能提速与裸机 Boost 保活补丁。

核心特性（纯内存零刷机、0 写机身 EEPROM、0 损伤镜头马达、保留过热/极低电硬保护、零闪屏）：
  在「设置 → 电源管理 (0x00F71F58)」中紧跟原厂「性能」下方注入原生 2 档开关「AF 增能提速」：
  - 0 = 关（ROM 复位默认）：100% 逐指令原厂电源管理与对焦驱动；
  - 1 = 开（裸机全时 BOOST）：
    * 挂钩有效性能总管 0x00C4B90C (0x00C4B954)：在静态拍照 P/S/A/M 下解除单电池/软性省电抑制
      ([0x01300BA8+0x55B]==1 && +0x9E==0)，持续向全机身 9 处 BOOST 消费者返回 MODE_PERFORMANCE_HIGH (2)
      （自动联动驱动等级 0x00C36BAC 4->6、ShootParam+0x6F、AF 驱动加速、短快门时滞、短暗黑时间
      以及原厂硬件协同高速 EVF 刷新）；
    * 严格保留原厂低电/过热硬件告警保护（[0x0137F108+0xF4] == 7 时仍强制降回 0），录像模式 (0x2C) 严格原厂；
    * 不强行篡改 0x01A38D34 传感器帧率表（避免与 0x01A48500 硬件实测模式冲突引发重配闪屏与室内工频 AWB 跳动）。

架构与安全红线：
  - item_id = 0x04C（全固件四重零占用审计通过）、Main NVRAM +0x0F25 (0x012F3F75, ROM 默认 0=关)；
  - seg0 挂钩放于纯可执行 SEG0_CODE_CAVE (flags=R|X, 80 B)，
    严禁向 XN=1 的 SEG0_TAIL_CAVE 放入任何指令，并严守快启 Stage-B 空洞 (0x00E78EC0)；
  - 严格校验开关仅接受 1（拒绝 0 及开机早期未初始化脏值如 0xFF）；
  - 关闭 --experimental-af-boost 时与 v1.1.6 基线逐字节一致。
"""
from __future__ import annotations

import struct

import patch_xh1_film_suite as arm

# ---------------------------------------------------------------------------
# 1. X-H1 2.15 实锤锚点与原生开关配置
# ---------------------------------------------------------------------------
AF_BOOST_ITEM_ID = 0x04C
AF_BOOST_MAIN_OFF = 0x0F25
AF_BOOST_NVRAM_VA = 0x012F3050 + AF_BOOST_MAIN_OFF  # 0x012F3F75 (0=关, 1=开/全时BOOST)
AF_BOOST_NODE_ID = 0x0000038A

# 「设置 → 电源管理」父菜单节点与子表锚点
POWER_MGMT_NODE_VA = 0x00F71F58
POWER_MGMT_OLD_VAL = 0x00F47240
POWER_MGMT_OLD_DISP = 0x00F3E8D8
POWER_MGMT_PERF_KEY = 0x00000003       # 原厂「性能 (0x1DC)」在电源管理菜单中的 key
# 原厂电源管理 (item=0x56) 6 处按键状态机 (0x016422AC/2E3C/44F0/6E48/79D8/9D54) 仅白名单放行 key in {0,1,2,3}；
# 原厂仅使用 0(自动关机) 与 3(性能)，2 为原厂预留且全部 6 处状态机及 0x01747558 均放行的空闲槽
POWER_MGMT_AF_BOOST_KEY = 0x00000002   # 新增「AF 增能提速」的 key（使用原厂白名单预留空闲槽 2）
POWER_MGMT_PERF_NODE_VA = 0x00F4A4D0   # 克隆模板：原厂「性能」子节点

# 全局状态地址
PHOTO_CTX_STATIC_VA = 0x01300BA8       # +0x00: 0x21..0x24 = P/S/A/M 静态拍照, 0x2C = 录像
POWER_WARN_BASE_VA = 0x0137F108        # +0xF4 == 7 表示原厂低电/过热硬件告警保护

# seg0 挂钩点：0x00C4B90C (有效 BOOST 总管) 中段 0x00C4B954
HOOK_PERF_CHECK_VA = 0x00C4B954
HOOK_PERF_CHECK_ORIG = 0xE3003BA8      # movw r3, #0xba8
PERF_CHECK_RESUME_VA = 0x00C4B958      # 继续执行原厂 movt r3, #0x130 ...
PERF_RET_OK_VA = 0x00C4B98C            # pop {fp, pc}（返回 r0）
PERF_RET_ZERO_VA = 0x00C4B990          # mov r0, #0; pop {fp, pc}


def _enc_load_u32(emit, reg: int, val: int) -> None:
    emit(arm.enc_movw(reg, val & 0xFFFF))
    if val > 0xFFFF:
        emit(arm.enc_movt(reg, val >> 16))


def build_seg0_af_boost_stub(
    stub_va: int,
    *,
    nvram_va: int = AF_BOOST_NVRAM_VA,
) -> tuple[bytes, list[tuple[int, int, int, str]]]:
    """构建 seg0 有效 BOOST 保活汇编桩（挂钩 0x00C4B954）。

    入口约束（来自 0x00C4B90C）：
    - r0 为原厂读取 0x1DE/0x1DC 得到的初始性能模式 (0/1/2)；
    - r3/ip 均可自由作为临时寄存器，必须保留栈帧 fp 与 lr，未命中时保持 r0 原值跳回 0x00C4B958。
    """
    words: list[int] = []
    labels: dict[str, int] = {}
    fixups: list[tuple[int, str | int, int, bool]] = []
    emit = words.append

    def mark(name: str) -> None:
        labels[name] = stub_va + len(words) * 4

    def branch(target: str | int, cond: int = 14) -> None:
        fixups.append((len(words), target, cond, False))
        emit(0)

    mark("entry")
    # 1. 严格检查 AF_BOOST 菜单开关（仅允许 1=开；0=关及开机早期未初始化脏值如 0xFF 均 100% 走原厂）
    _enc_load_u32(emit, 3, nvram_va)
    emit(0xE5D33000)                                         # ldrb r3, [r3]
    emit(arm.enc_cmp_imm8(3, 1))                             # cmp  r3, #1
    branch("orig", cond=1)                                   # bne  orig

    # 2. 仅静态拍照 P/S/A/M (0x21..0x24) 生效；录像 (0x2C) / 回放等严格走原厂
    _enc_load_u32(emit, 3, PHOTO_CTX_STATIC_VA)
    emit(0xE5D33000)                                         # ldrb r3, [r3]
    emit(arm.enc_sub_imm8(3, 3, 0x21))
    emit(arm.enc_cmp_imm8(3, 3))
    branch("orig", cond=8)                                   # bhi  orig

    # 3. 硬件安全红线：原厂低电/过热保护 ([0x0137F108 + 0xF4] == 7) 绝不绕过，强制回退 0
    _enc_load_u32(emit, 3, POWER_WARN_BASE_VA)
    emit(0xE5D330F4)                                         # ldrb r3, [r3, #0xF4]
    emit(arm.enc_cmp_imm8(3, 7))
    branch(PERF_RET_ZERO_VA, cond=0)                         # beq  原厂返回 0

    # 4. 命中 AF_BOOST 静态拍照且硬件安全：返回 MODE_PERFORMANCE_HIGH (2)
    emit(arm.enc_mov_imm(0, 2))
    branch(PERF_RET_OK_VA)                                   # b    0x00C4B98C (pop {fp, pc})

    mark("orig")
    emit(HOOK_PERF_CHECK_ORIG)                               # movw r3, #0xba8
    branch(PERF_CHECK_RESUME_VA)                             # b    0x00C4B958

    for idx, target, cond, link in fixups:
        dst = labels[target] if isinstance(target, str) else target
        words[idx] = arm.enc_b(stub_va + idx * 4, dst, cond=cond, link=link)

    patches = [
        (HOOK_PERF_CHECK_VA, HOOK_PERF_CHECK_ORIG,
         arm.enc_b(HOOK_PERF_CHECK_VA, labels["entry"]),
         "AF-Boost seg0 0x00C4B90C persistent BOOST (with thermal/low-bat guard)"),
    ]
    return struct.pack(f"<{len(words)}I", *words), patches
