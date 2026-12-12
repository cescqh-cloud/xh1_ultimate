"""X-H1 2.15 Classic Shoulder Display 的构建时开放主题资源导入（issue #3 S3T）。

主题包由 tools/open_theme_format.py 严格校验；本模块把主题位图转换为与原厂 DotLCD
管线兼容的 glyph 描述符、独立 LZ77 资源流、MODE 映射与消费者解压桩。设计原则：

- 不新增机身菜单项/NVRAM 字节，复用 S3 原生「复古胶卷肩屏」开关；
- 不修改原厂底层驱动，不改原厂字模表，不写机身 Flash；
- 主题未命中或开关关闭时，完全回退内置 vintage / 原厂肩屏；
- 主题 glyph 与内置 glyph 的解压缓存使用不同 tag 命名空间，避免串图；
- 所有新资源写入已审计的洞区，越界立即失败。
"""
from __future__ import annotations

import hashlib
import struct

import build_fastboot as fb_lz
import patch_xh1_film_suite as arm
import patch_xh1_top_lcd_classic as classic

from tools.open_theme_format import ThemePackage, parse_theme  # noqa: F401

FIRST_OPEN_THEME_GLYPH = classic.FIRST_EXP_GLYPH + len(classic.assets.EXPOSURE_FONT_SPECS)  # 0x212
OPEN_THEME_BUILTIN_TAG = 0x00000000
OPEN_THEME_CUSTOM_TAG = 0x10000000
OPEN_THEME_MODE_MAP_PAD = 3
OPEN_THEME_MAX_RESOURCES = 22


def first_theme_glyph(film_count: int) -> int:
    return FIRST_OPEN_THEME_GLYPH + classic.first_exposure_glyph(film_count) - classic.FIRST_EXP_GLYPH


def active_theme_resources(package: ThemePackage, film_count: int) -> list[tuple[int, bytes]]:
    """按主题文件的档位筛选资源。27/28/29 档沿用 22 档主题，新增模式使用内置封面。"""
    if film_count not in classic.assets.VINTAGE_FILM_COUNTS:
        raise ValueError(f"无法识别的胶片档位: {film_count}")
    selected: list[tuple[int, bytes]] = []
    seen: set[int] = set()
    for resource, bitmap in zip(package.manifest.resources, package.bitmaps):
        profile_bit = 0 if film_count == 20 else 1
        if not resource.film_count_mask & (1 << profile_bit):
            continue
        if resource.mode_id is None:
            continue
        if resource.mode_id in seen:
            raise ValueError(f"主题中 mode_id={resource.mode_id} 在当前档位重复")
        seen.add(resource.mode_id)
        selected.append((resource.mode_id, bitmap))
    return selected


def build_open_theme_bundle(
    buf: bytes | bytearray,
    package: ThemePackage,
    film_count: int,
    *,
    entry2_pack_va: int,
    bitmap_prepare_va: int,
    package_sha256: str,
    builtin_pack_bytes: int,
) -> dict:
    """构建主题描述符、LZ77 包与 MODE->custom slot 映射。"""
    resources = active_theme_resources(package, film_count)
    if not resources:
        raise ValueError("当前档位的主题没有任何可用资源")
    if len(resources) > OPEN_THEME_MAX_RESOURCES:
        raise ValueError(f"主题资源数 {len(resources)} 超过上限 {OPEN_THEME_MAX_RESOURCES}")

    desc_table = bytearray(len(resources) * 8)
    pack = bytearray(len(resources) * 4)
    mode_map = bytearray([0xFF] * 25)
    meta_resources = {}
    first_glyph = first_theme_glyph(film_count)
    for idx, (mode_id, bitmap) in enumerate(resources):
        gid = first_glyph + idx
        struct.pack_into("<BBHI", desc_table, idx * 8, 128, 128, 0, classic.S2_DECOMP_BUF_VA)
        comp = fb_lz.lz_compress(bitmap)
        dec, end_i = fb_lz.lz_decompress(comp, 0)
        if dec != bitmap or end_i != len(comp):
            raise ValueError(f"开放主题资源 mode={mode_id} LZ77 回环校验失败")
        stream_va = entry2_pack_va + builtin_pack_bytes + len(pack)
        struct.pack_into("<I", pack, idx * 4, stream_va)
        pack.extend(comp)
        mode_map[mode_id] = idx
        meta_resources[str(mode_id)] = {
            "glyph_id": hex(gid),
            "slot": idx,
            "mode_id": mode_id,
            "lz_va": hex(stream_va),
            "lz_bytes": len(comp),
            "raw_sha256": hashlib.sha256(bitmap).hexdigest(),
        }
    pad = (-len(pack)) & 3
    if pad:
        pack.extend(b"\x00" * pad)
    mode_map_blob = bytes(mode_map) + b"\xFF" * OPEN_THEME_MODE_MAP_PAD

    meta = {
        "stage": "issue3-s3t-open-theme",
        "theme_name": package.manifest.name,
        "theme_package_sha256": package_sha256,
        "format_version": package.manifest.version if hasattr(package.manifest, "version") else 1,
        "film_count": film_count,
        "resource_count": len(resources),
        "first_glyph": hex(first_glyph),
        "last_glyph": hex(first_glyph + len(resources) - 1),
        "descriptor_bytes": len(desc_table),
        "entry2_pack_va": hex(entry2_pack_va + builtin_pack_bytes),
        "entry2_pack_bytes": len(pack),
        "mode_map_bytes": len(mode_map_blob),
        "bitmap_prepare_va": hex(bitmap_prepare_va),
        "resources": meta_resources,
    }
    return {
        "lookup_code": b"",
        "lookup_patches": [],
        "seg0_tail_blob": bytes(desc_table),
        "entry2_pack_blob": bytes(pack),
        "mode_map_blob": mode_map_blob,
        "meta": meta,
    }


def build_open_theme_bitmap_prepare(
    stub_va: int,
    ptr_table_va: int,
    *,
    builtin_film_count: int,
    theme_resource_count: int,
    theme_ptr_table_va: int | None = None,
) -> bytes:
    """扩展消费者解压桩，支持内置 0x1E5.. 与自定义 0x212.. 两个区间。

    与 build_s2_bitmap_prepare 等价的 LZ77 解码内核，tag 命名空间区分内置/主题。
    """
    words: list[int] = []
    labels: dict[str, int] = {}
    fixups: list[tuple[int, str, int]] = []
    emit = words.append

    def mark(name: str) -> None:
        labels[name] = stub_va + len(words) * 4

    def branch(target: str, cond: int = 14) -> None:
        fixups.append((len(words), target, cond))
        emit(0)

    def load_u32(reg: int, val: int) -> None:
        emit(arm.enc_movw(reg, val & 0xFFFF))
        if val > 0xFFFF:
            emit(arm.enc_movt(reg, val >> 16))

    emit(0xE92D41F0)                      # push {r4, r5, r6, r7, r8, lr}
    load_u32(2, classic.FIRST_CLASSIC_GLYPH)
    emit(0xE0504002)                      # subs r4, r0, r2
    branch("done", cond=3)                # < 0x1E5
    emit(arm.enc_cmp_imm8(4, builtin_film_count))
    branch("custom", cond=2)              # >= 0x1E5+builtin_count
    load_u32(5, classic.S2_LAST_TAG_VA)
    emit(0xE5956000)                      # ldr r6, [r5]
    emit(arm.enc_add_imm8(7, 4, 1))       # builtin tag = slot+1
    emit(0xE1560007)
    branch("done", cond=0)
    load_u32(6, ptr_table_va)
    emit(0xE7960104)                      # ldr r0, [r6, r4, lsl #2]
    branch("decompress", cond=14)
    mark("custom")
    load_u32(2, first_theme_glyph(builtin_film_count))
    emit(0xE0504002)                      # subs r4, r0, r2
    branch("done", cond=3)
    emit(arm.enc_cmp_imm8(4, theme_resource_count))
    branch("done", cond=2)
    load_u32(5, classic.S2_LAST_TAG_VA)
    emit(0xE5956000)                      # ldr r6, [r5]
    load_u32(7, OPEN_THEME_CUSTOM_TAG)    # 0x10000000 | (slot + 1)
    emit(0xE0877004)                      # add r7, r7, r4
    emit(0xE2877001)                      # add r7, r7, #1
    emit(0xE1560007)
    branch("done", cond=0)
    load_u32(6, theme_ptr_table_va if theme_ptr_table_va is not None else ptr_table_va)
    emit(0xE7960104)
    mark("decompress")
    load_u32(1, classic.S2_DECOMP_BUF_VA)
    mark("lz_loop")
    emit(0xE4D02001)
    emit(arm.enc_cmp_imm8(2, 0))
    branch("lz_done", cond=0)
    emit(0xE3120080)
    branch("lz_match", cond=1)
    mark("lz_lit")
    emit(0xE4D03001)
    emit(0xE4C13001)
    emit(0xE2522001)
    branch("lz_lit", cond=1)
    branch("lz_loop")
    mark("lz_match")
    emit(0xE4D03001)
    emit(0xE202207F)
    emit(0xE1A02202)
    emit(0xE1822223)
    emit(0xE203300F)
    emit(0xE2833003)
    emit(0xE0416002)
    mark("lz_mloop")
    emit(0xE4D68001)
    emit(0xE4C18001)
    emit(0xE2533001)
    branch("lz_mloop", cond=1)
    branch("lz_loop")
    mark("lz_done")
    emit(0xE5857000)
    emit(0xF57FF04F)
    mark("done")
    emit(0xE8BD81F0)
    for idx, target, cond in fixups:
        words[idx] = arm.enc_b(stub_va + idx * 4, labels[target], cond=cond)
    return struct.pack(f"<{len(words)}I", *words)
