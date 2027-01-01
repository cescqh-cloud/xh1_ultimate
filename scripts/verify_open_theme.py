"""离线验证 X-H1 2.15 Classic Shoulder Display 开放主题（issue #3 S3T）构建。

本脚本复用 scripts/verify_top_lcd_classic.py 的 Unicorn ARMv7 仿真环境，真实执行
补丁后的机器码，覆盖：

1. 布局推导与静态审计：原厂字模表零改动、Entry2 安全尾线、快启 Stage-B LZ77 空洞零占用、
   运行时解压缓冲静态全零、主题压缩包与指针表逐字节匹配主题包、MODE->custom slot 映射与
   manifest 一致、自定义 glyph 描述符为 128×128 -> S2 解压缓冲；
2. 未新增机身菜单项 / NVRAM 字节：与无主题基线逐项比对 ConvTable、NVRAM 读写桩、ROM 默认值、
   「屏幕设置」节点键数；
3. 主题命中：自定义 glyph 入队、消费者 LZ77 解压结果与主题位图比特级一致、
   叠加实时快门/光圈/ISO 后 16,384 像素零偏差、SPI 打包与黑白反色一致；
4. 主题未命中：同一 MODE 回退内置 vintage glyph，像素与内置位图零偏差；
5. 缓存 tag 命名空间：自定义 0x10000000|(slot+1) 与内置 slot+1 互不串图，
   同图二次刷新零解压零邮箱，主题<->内置快速切换每次重解压；
6. 原厂回退：菜单开关关闭 / 录像 / 回放 / 菜单 / 非 P/S/A/M / 空上下文 / 未知 MODE，
   并与无主题基线做逐输入差分；
7. 20 档边界：22 档专属 MODE 在 20 档构建中回退原厂，profile mask 不匹配的资源被排除；
8. 消费者延迟消费：生产者入队不得覆盖消费者缓存；
9. 突变自检：主题 LZ 流损坏、主题 MODE 错映射、tag 命名空间塌缩、描述符宽度损坏、
   回退路径破坏 r2、高度上界回滚、Stage-B 空洞污染，全部必须被拒绝。

注：所有结果均为离线 ARM 仿真证据，不代替真机物理刷新/背光/实拍测试。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
for _p in (REPO_ROOT, REPO_ROOT / "scripts"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import build_fastboot as fb_lz  # noqa: E402
import patch_xh1_film_suite as film_base  # noqa: E402
import patch_xh1_open_theme as open_theme  # noqa: E402
import patch_xh1_top_lcd_classic as classic  # noqa: E402
import patch_xh1_ultimate as ultimate  # noqa: E402
import tools.classic_lcd_assets as assets  # noqa: E402
import verify_top_lcd_classic as base_ver  # noqa: E402
from tools.open_theme_format import load_theme  # noqa: E402

from unicorn.arm_const import (  # noqa: E402
    UC_ARM_REG_CPSR, UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R4, UC_ARM_REG_R11, UC_ARM_REG_SP,
)

ClassicLcdMachine = base_ver.ClassicLcdMachine
unpack_fb_to_logical = base_ver.unpack_fb_to_logical
save_preview_sheet = base_ver.save_preview_sheet
_decode_bl_target = base_ver._decode_bl_target
_find_movw_movt = base_ver._find_movw_movt

TABLE_VA = base_ver.TABLE_VA
CONV_INDEX_VA = base_ver.CONV_INDEX_VA
SEG0_NVRAM_READ_TBL = base_ver.SEG0_NVRAM_READ_TBL
SEG0_NVRAM_WRITE_TBL = base_ver.SEG0_NVRAM_WRITE_TBL
SCREEN_SETUP_NODE_VA = base_ver.SCREEN_SETUP_NODE_VA
STAGE_B_LZ_VA = 0x00E78EC0

DEFAULT_EXP = ("250", "2.8", "400")


# ---------------------------------------------------------------------------
# 布局推导：全部由 (镜像, 主题包) 确定性还原，不依赖构建期元数据
# ---------------------------------------------------------------------------
def _find_unique(image: bytes, blob: bytes, start: int, end: int, *, align: int = 4) -> int:
    hits = []
    pos = start
    while True:
        idx = image.find(blob, pos, end)
        if idx < 0:
            break
        if idx % align == 0:
            hits.append(idx)
        pos = idx + 1
    if len(hits) != 1:
        raise ValueError(f"在 [{start:#x}, {end:#x}) 内定位到 {len(hits)} 处候选（期望唯一）: {[hex(h) for h in hits[:4]]}")
    return hits[0]


def _pack_streams(bitmaps: list[bytes]) -> bytes:
    return b"".join(fb_lz.lz_compress(bmp) for bmp in bitmaps)


def derive_layout(image: bytes, package, extra_keys: tuple[str, ...] | None = None) -> dict:
    """从成品镜像 + 主题包还原本次构建的关键地址。"""
    entry2_lo, entry2_hi = ultimate.ENTRY2_CAVE_START, ultimate.ENTRY2_CAVE_END
    ro_lo, ro_hi = ultimate.SEG1_RO_CAVE_START, ultimate.SEG1_RO_CAVE_END

    # 1. 描述符表基址与内置档位：在 SEG0_TAIL_CAVE 中按 8 B 对齐扫描
    #    (128, 128, 0, S2_DECOMP_BUF_VA) 条目，得到内置 vintage 连续段与自定义主题连续段。
    desc_lo, desc_hi = classic.SEG0_TAIL_START, classic.SEG0_TAIL_END
    hits = [
        va for va in range(desc_lo, desc_hi - 8, 8)
        if struct.unpack_from("<BBHI", image, va) == (128, 128, 0, classic.S2_DECOMP_BUF_VA)
    ]
    runs: list[list[int]] = []
    for va in hits:
        if runs and va == runs[-1][-1] + 8:
            runs[-1].append(va)
        else:
            runs.append([va])
    if len(runs) != 2:
        raise ValueError(f"期望恰好 2 段 128×128 描述符（内置 + 主题），实际 {len(runs)} 段")
    builtin_run, theme_run = runs
    desc_va = builtin_run[0] - classic.FIRST_CLASSIC_GLYPH * 8
    film_count = len(builtin_run)
    if film_count not in assets.VINTAGE_FILM_COUNTS:
        raise ValueError(f"无法识别的内置胶片档位: {film_count}")
    first_theme = open_theme.first_theme_glyph(film_count)
    if theme_run[0] != desc_va + first_theme * 8:
        raise ValueError(
            f"自定义 glyph 段未紧跟曝光字模: {theme_run[0]:#x} != "
            f"{desc_va + first_theme * 8:#x}"
        )

    # 2. 内置 vintage 压缩包
    specs = classic.active_vintage_specs(film_count, extra_keys)
    builtin_streams = [
        fb_lz.lz_compress(assets.render_vintage_film_bitmap(spec[1], film_count=film_count, extra_keys=extra_keys))
        for spec in specs
    ]
    builtin_stream_va = _find_unique(image, b"".join(builtin_streams), entry2_lo, entry2_hi)
    builtin_pack_va = builtin_stream_va - len(specs) * 4
    if builtin_pack_va < entry2_lo:
        raise ValueError("内置压缩包指针表越出 Entry2 空洞")
    builtin_ptrs = []
    cursor = builtin_stream_va
    for comp in builtin_streams:
        builtin_ptrs.append(cursor)
        cursor += len(comp)
    if list(struct.unpack_from(f"<{len(specs)}I", image, builtin_pack_va)) != builtin_ptrs:
        raise ValueError("内置压缩包指针表与 LZ77 流不匹配")
    builtin_pack_bytes = (cursor - builtin_pack_va + 3) & ~3

    # 3. 主题压缩包
    resources = open_theme.active_theme_resources(package, film_count)
    if len(theme_run) != len(resources):
        raise ValueError(f"自定义 glyph 数 {len(theme_run)} 与主题资源数 {len(resources)} 不一致")
    theme_streams = _pack_streams([bmp for _mode, bmp in resources])
    theme_stream_va = _find_unique(image, theme_streams, entry2_lo, entry2_hi)
    theme_pack_va = theme_stream_va - len(resources) * 4
    if theme_pack_va < entry2_lo:
        raise ValueError("主题压缩包指针表越出 Entry2 空洞")
    if theme_pack_va != builtin_pack_va + builtin_pack_bytes:
        raise ValueError(
            f"主题压缩包未紧跟内置压缩包: {theme_pack_va:#x} != {builtin_pack_va + builtin_pack_bytes:#x}"
        )

    # 4. 两张 MODE 映射表（28 B）
    builtin_map = bytearray([0xFF] * (32 if film_count >= 24 else 25))
    for slot_idx, spec in enumerate(specs):
        builtin_map[spec[1]] = slot_idx
    builtin_mode_map_va = _find_unique(image, bytes(builtin_map) + b"\xFF\xFF\xFF", ro_lo, ro_hi)

    theme_map = bytearray([0xFF] * 25)
    for slot_idx, (mode_id, _bmp) in enumerate(resources):
        theme_map[mode_id] = slot_idx
    theme_mode_map_va = _find_unique(
        image, bytes(theme_map) + b"\xFF" * open_theme.OPEN_THEME_MODE_MAP_PAD, ro_lo, ro_hi
    )
    if theme_mode_map_va == builtin_mode_map_va:
        raise ValueError("主题 MODE 映射与内置映射地址重叠")

    # 5. 调度桩与消费者解压桩
    dispatch_hook_va = _decode_bl_target(image, classic.DISPATCH_CALL_VA)
    bitmap_lookup_va = _decode_bl_target(image, 0x00CE38E0)
    prepare_calls = [
        va for va in range(bitmap_lookup_va, bitmap_lookup_va + 80, 4)
        if (struct.unpack_from("<I", image, va)[0] & 0x0F000000) == 0x0B000000
    ]
    if len(prepare_calls) != 1:
        raise ValueError("未定位唯一的消费者解压调用")
    bitmap_prepare_va = _decode_bl_target(image, prepare_calls[0])

    return {
        "film_count": film_count,
        "builtin_pack_va": builtin_pack_va,
        "builtin_pack_bytes": builtin_pack_bytes,
        "theme_pack_va": theme_pack_va,
        "theme_pack_bytes": len(resources) * 4 + len(theme_streams),
        "theme_resources": resources,
        "builtin_mode_map_va": builtin_mode_map_va,
        "theme_mode_map_va": theme_mode_map_va,
        "dispatch_hook_va": dispatch_hook_va,
        "bitmap_prepare_va": bitmap_prepare_va,
        "descriptor_va": desc_va,
    }


# ---------------------------------------------------------------------------
# 验证主体
# ---------------------------------------------------------------------------
def verify(
    stock: bytes,
    baseline: bytes,
    image: bytes,
    package_path: Path,
    *,
    preview_out: Path | None = None,
    run_mutations: bool = True,
    extra_keys: tuple[str, ...] | None = None,
) -> dict:
    package = load_theme(package_path)
    layout = derive_layout(image, package, extra_keys)
    film_count = layout["film_count"]
    resources = layout["theme_resources"]
    theme_slot_by_mode = {mode_id: idx for idx, (mode_id, _bmp) in enumerate(resources)}
    theme_bitmap_by_mode = {mode_id: bmp for mode_id, bmp in resources}
    builtin_specs = classic.active_vintage_specs(film_count, extra_keys)
    builtin_slot_by_mode = {spec[1]: idx for idx, spec in enumerate(builtin_specs)}

    failures: list[str] = []
    counts: dict[str, int] = {}

    def check(group: str, ok: bool, detail: object = "") -> None:
        counts[group] = counts.get(group, 0) + 1
        if not ok:
            failures.append(f"{group}: {detail}")

    # ---- 1. 静态边界与安全红线审计 -------------------------------------
    check("stock_glyph_table_intact",
          baseline[TABLE_VA : TABLE_VA + 0x1DF * 8] == image[TABLE_VA : TABLE_VA + 0x1DF * 8],
          "原厂 0x0102D724 字模表被修改")
    e2_base_end = max((i for i in range(0x00781000, 0x00790000) if baseline[i] != 0), default=0x00780FFF) + 1
    e2_img_end = max((i for i in range(0x00781000, 0x00790000) if image[i] != 0), default=0x00780FFF) + 1
    check("entry2_safe_line", e2_img_end <= 0x0078FFC0,
          f"Entry2 尾址越界: img={e2_img_end:#x}, limit=0x78ffc0")
    check("fastboot_stage_b_lz_clean", not any(image[STAGE_B_LZ_VA:STAGE_B_LZ_VA + 0x120]),
          "SEG0_CODE_CAVE 侵入了快启 Stage-B LZ77 空洞 0x00E78EC0")
    check("runtime_buf_zero_in_image",
          not any(image[classic.S2_LAST_TAG_VA : classic.S2_DECOMP_BUF_VA + 0x800]),
          "运行时解压缓冲与 last_tag 在静态镜像中必须为全零")

    # 主题压缩包指针表与 manifest 一致
    ptr_table = struct.unpack_from(f"<{len(resources)}I", image, layout["theme_pack_va"])
    expected_ptrs = []
    cursor = layout["theme_pack_va"] + len(resources) * 4
    for _mode, bmp in resources:
        expected_ptrs.append(cursor)
        cursor += len(fb_lz.lz_compress(bmp))
    check("theme_ptr_table_matches_manifest", list(ptr_table) == expected_ptrs,
          (list(ptr_table), expected_ptrs))
    for (mode_id, bmp), stream_va in zip(resources, expected_ptrs):
        comp = image[stream_va : stream_va + len(fb_lz.lz_compress(bmp))]
        dec, end_i = fb_lz.lz_decompress(comp, 0)
        check("theme_lz_roundtrip", dec == bmp and end_i == len(comp), (mode_id, end_i))

    # 自定义 glyph 描述符
    first_custom = open_theme.first_theme_glyph(film_count)
    for idx, (mode_id, _bmp) in enumerate(resources):
        gid = first_custom + idx
        w, h, _r, ptr = struct.unpack_from("<BBHI", image, layout["descriptor_va"] + gid * 8)
        check("custom_descriptor_128x128",
              (w, h, ptr) == (128, 128, classic.S2_DECOMP_BUF_VA),
              (mode_id, hex(gid), w, h, hex(ptr)))

    # 主题包曝光区留空（格式红线，patcher 之前也必须成立）
    if package.manifest.exposure_bar:
        rx, ry, rw, rh = package.manifest.exposure_rect
        for mode_id, bmp in resources:
            dirty = sum(
                1 for y in range(ry, ry + rh) for x in range(rx, rx + rw)
                if (bmp[y * 16 + (x >> 3)] >> (7 - (x & 7))) & 1
            )
            check("theme_exposure_rect_blank", dirty == 0, (mode_id, dirty))

    # ---- 2. 未新增菜单项 / NVRAM 字节（与无主题基线逐项比对）----------
    iid = classic.CLASSIC_LCD_ITEM_ID
    for name, va in (
        ("conv_index", CONV_INDEX_VA + iid * 4),
        ("nvram_read_tbl", SEG0_NVRAM_READ_TBL + (iid - 1) * 4),
        ("nvram_write_tbl", SEG0_NVRAM_WRITE_TBL + (iid - 1) * 4),
    ):
        check("no_new_menu_or_nvram", image[va : va + 4] == baseline[va : va + 4], (name, hex(va)))
    check("no_new_menu_or_nvram",
          image[0x010C7000 + classic.CLASSIC_LCD_MAIN_OFF] == baseline[0x010C7000 + classic.CLASSIC_LCD_MAIN_OFF],
          "ROM 默认模板开关字节发生变化")

    def screen_setup_keys(buf: bytes) -> list[tuple[int, int]]:
        val_va = struct.unpack_from("<I", buf, SCREEN_SETUP_NODE_VA + 0x14)[0]
        keys: list[tuple[int, int]] = []
        pos = val_va
        while len(keys) < 64:
            k, sub = struct.unpack_from("<2I", buf, pos)
            if k == 0x7FFFFFFE:
                break
            keys.append((k, sub))
            pos += 8
        return keys

    base_keys, img_keys = screen_setup_keys(baseline), screen_setup_keys(image)
    check("no_new_menu_or_nvram", [k for k, _ in img_keys] == [k for k, _ in base_keys],
          (img_keys[-3:], base_keys[-3:]))

    # ---- 3. 全映射端到端：主题命中 / 未命中 / 原厂回退 ------------------
    m_img = ClassicLcdMachine(image, early_seg0_only=False)
    preview_grids: list[tuple[str, list[list[int]]]] = []

    def expected_glyph(mid: int) -> tuple[int, str] | None:
        if mid in theme_slot_by_mode:
            return first_custom + theme_slot_by_mode[mid], "theme"
        if mid in builtin_slot_by_mode:
            return classic.FIRST_CLASSIC_GLYPH + builtin_slot_by_mode[mid], "builtin"
        return None

    for ctx in range(0x21, 0x25):
        for mid in range(256):
            exp = expected_glyph(mid)
            res = m_img.dispatch_frame(
                mode=mid, context=ctx, ui_state=0, setting_1da=0,
                commit=(ctx == 0x21 and exp is not None),
                nvram_switch=0, exp_values=DEFAULT_EXP,
            )
            if exp is None:
                check("unknown_mode_native_fallback",
                      res["fallbacks"] == [("photo", 0, 0, 0)] and res["enq_cnt"] == 0,
                      (ctx, mid, res))
                continue
            gid, kind = exp
            check("dispatch_glyph_selection",
                  res["fallbacks"] == [] and res["enq_cnt"] == 4
                  and res["item0"] == (gid, 0, 0) and res["exp_queries"] == [2, 3, 4],
                  (ctx, mid, kind, res))
            if ctx != 0x21:
                continue

            msgs = res["msgs"]
            cmds = [m["payload"][4] for m in msgs if m["msg_id"] == 0x18CE]
            draw0 = msgs[1]["payload"] if len(msgs) > 1 else b""
            check("queue_commit_msgs",
                  len(msgs) == 34 and cmds[0] == 3 and cmds[-1] == 4
                  and draw0[4] == 2 and (draw0[6], draw0[7]) == (0, 0)
                  and draw0[0x46] == 1 and struct.unpack_from("<H", draw0, 0x0A)[0] == gid,
                  (mid, kind, len(msgs), cmds[:3], cmds[-1:]))

            base_bmp = (
                theme_bitmap_by_mode[mid] if kind == "theme"
                else assets.render_vintage_film_bitmap(mid, film_count=film_count, extra_keys=extra_keys)
            )
            full_bmp = assets.overlay_exposure_on_bitmap(base_bmp, *DEFAULT_EXP)
            fb, spi_norm, heights = m_img.render_mailbox_frame(msgs, bg_inv=0, bl_inv=0)
            decomp = bytes(m_img.uc.mem_read(classic.S2_DECOMP_BUF_VA, 0x800))
            check("consumer_lz77_exact", decomp == base_bmp, (mid, kind))
            _, spi_bg, _ = m_img.render_mailbox_frame(msgs, bg_inv=1, bl_inv=0)
            _, spi_bl, _ = m_img.render_mailbox_frame(msgs, bg_inv=0, bl_inv=1)
            grid = unpack_fb_to_logical(fb)
            mismatches = sum(
                1 for py in range(128) for px in range(128)
                if grid[py][px] != ((full_bmp[py * 16 + (px >> 3)] >> (7 - (px & 7))) & 1)
            )
            check("pixel_exact", heights == [128, 11, 11, 11] and mismatches == 0,
                  (mid, kind, heights, mismatches))
            check("spi_pack_and_invert",
                  spi_norm == fb
                  and spi_bg == bytes(b ^ 0xFF for b in fb)
                  and spi_bl == bytes(b ^ 0xFF for b in fb),
                  (mid, kind))
            tag = struct.unpack("<I", m_img.uc.mem_read(classic.S2_LAST_TAG_VA, 4))[0]
            exp_tag = (
                open_theme.OPEN_THEME_CUSTOM_TAG | (theme_slot_by_mode[mid] + 1)
                if kind == "theme" else builtin_slot_by_mode[mid] + 1
            )
            check("cache_tag_namespace", tag == exp_tag, (mid, kind, hex(tag), hex(exp_tag)))
            if kind == "theme":
                preview_grids.append((f"THEME M{mid} #{gid:X}", grid))
            else:
                preview_grids.append((f"builtin M{mid} #{gid:X}", grid))

    # 主题位图与内置位图必须互异（否则「命中」无法从像素上证明）
    for mode_id, bmp in resources:
        check("theme_distinct_from_builtin",
              bmp != assets.render_vintage_film_bitmap(mode_id, film_count=film_count, extra_keys=extra_keys),
              mode_id)

    # ---- 4. 缓存 tag 命名空间与快速切换 -------------------------------
    theme_mode = resources[0][0]
    theme_slot = theme_slot_by_mode[theme_mode]
    builtin_only_modes = [m for m in builtin_slot_by_mode if m not in theme_slot_by_mode]
    builtin_zero_slot_mode = next(
        (m for m in builtin_only_modes if builtin_slot_by_mode[m] == 0), builtin_only_modes[0]
    )

    f1 = m_img.dispatch_frame(mode=theme_mode, context=0x21, commit=True, nvram_switch=0,
                              exp_values=DEFAULT_EXP, preserve_state=False)
    m_img.render_mailbox_frame(f1["msgs"])
    check("cache_theme_frame1",
          len(f1["msgs"]) == 34
          and struct.unpack("<I", m_img.uc.mem_read(classic.S2_LAST_TAG_VA, 4))[0]
          == (open_theme.OPEN_THEME_CUSTOM_TAG | (theme_slot + 1)), f1)

    # 同主题同参数第二帧：跳过解压 + 零邮箱
    m_img.uc.mem_write(classic.S2_DECOMP_BUF_VA, b"\xDE\xAD\xBE\xEF")
    f2 = m_img.dispatch_frame(mode=theme_mode, context=0x21, commit=True, nvram_switch=0,
                              exp_values=DEFAULT_EXP, preserve_state=True)
    check("cache_theme_frame2_skip",
          bytes(m_img.uc.mem_read(classic.S2_DECOMP_BUF_VA, 4)) == b"\xDE\xAD\xBE\xEF"
          and len(f2["msgs"]) == 0 and f2["item0"][0] == first_custom + theme_slot,
          (len(f2["msgs"]), f2["item0"]))

    # 主题 -> 内置 slot 0 -> 主题 -> 内置：每次都必须重解压且互不串图
    switch_seq = [builtin_zero_slot_mode, theme_mode, builtin_only_modes[-1], theme_mode]
    for step, mid in enumerate(switch_seq):
        fr = m_img.dispatch_frame(mode=mid, context=0x21, commit=True, nvram_switch=0,
                                  exp_values=DEFAULT_EXP, preserve_state=True)
        fb_s, _spi_s, _h_s = m_img.render_mailbox_frame(fr["msgs"])
        exp = expected_glyph(mid)
        assert exp is not None
        gid, kind = exp
        base_bmp = (
            theme_bitmap_by_mode[mid] if kind == "theme"
            else assets.render_vintage_film_bitmap(mid, film_count=film_count, extra_keys=extra_keys)
        )
        check("fast_switch_no_cross_contamination",
              bytes(m_img.uc.mem_read(classic.S2_DECOMP_BUF_VA, 0x800)) == base_bmp
              and fr["item0"][0] == gid and len(fr["msgs"]) == 34,
              (step, mid, kind, fr["item0"]))
        grid_s = unpack_fb_to_logical(fb_s)
        full_bmp = assets.overlay_exposure_on_bitmap(base_bmp, *DEFAULT_EXP)
        mm = sum(
            1 for py in range(128) for px in range(128)
            if grid_s[py][px] != ((full_bmp[py * 16 + (px >> 3)] >> (7 - (px & 7))) & 1)
        )
        check("fast_switch_pixels", mm == 0, (step, mid, kind, mm))

    # ---- 5. 曝光边界值（主题命中模式下）-------------------------------
    exp_cases = [
        ("4000", "1.4", "160"),
        ("32000", "2.0", "12800"),
        ('30"', "11", "51200"),
        ('2GZZ"', "---", "AUTO"),
        ("BULB", "8.0", "6400"),
        ('1.3"', "16", "----"),
        ("----", "---", "----"),
        ("", "", ""),
    ]
    for raw_ss, raw_ap, raw_iso in exp_cases:
        r_exp = m_img.dispatch_frame(mode=theme_mode, context=0x21, commit=True, nvram_switch=0,
                                     exp_values=(raw_ss, raw_ap, raw_iso), preserve_state=False)
        fb_e, spi_e, h_e = m_img.render_mailbox_frame(r_exp["msgs"])
        grid_e = unpack_fb_to_logical(fb_e)
        ref = assets.overlay_exposure_on_bitmap(theme_bitmap_by_mode[theme_mode], raw_ss, raw_ap, raw_iso)
        mm = sum(
            1 for py in range(128) for px in range(128)
            if grid_e[py][px] != ((ref[py * 16 + (px >> 3)] >> (7 - (px & 7))) & 1)
        )
        check("theme_exposure_edge_cases",
              r_exp["enq_cnt"] == 4 and h_e == [128, 11, 11, 11] and mm == 0 and spi_e == fb_e,
              (raw_ss, raw_ap, raw_iso, h_e, mm))

    # ---- 6. 原厂回退（开关关闭 / 录像 / 回放 / 菜单 / 非 P/S/A/M / 空上下文）
    for sw_val in (1, 2, 0xFF):
        for mid in list(builtin_slot_by_mode)[:6] + list(theme_slot_by_mode):
            r_tog = m_img.dispatch_frame(mode=mid, context=0x21, nvram_switch=sw_val)
            check("menu_switch_off_native",
                  r_tog["fallbacks"] == [("photo", 0, 0, 0)] and r_tog["enq_cnt"] == 0,
                  (mid, sw_val, r_tog))

    sample_modes = sorted(set(list(builtin_slot_by_mode)[:4] + list(theme_slot_by_mode) + [25, 255]))
    for mid in sample_modes:
        r_vid = m_img.dispatch_frame(mode=mid, context=0x21, ui_state=0, setting_1da=0x20)
        check("video_untouched", r_vid["fallbacks"] == [("alt", 0, 0, 0)] and r_vid["enq_cnt"] == 0,
              (mid, r_vid))
        for st in (1, 2, 5, 6):
            r_ui = m_img.dispatch_frame(mode=mid, context=0x21, ui_state=st, setting_1da=0)
            check("ui_state_untouched",
                  r_ui["enq_cnt"] == 0 and all(ev[1:] == (0, 0, 0) for ev in r_ui["fallbacks"]),
                  (mid, st, r_ui))
        for bad_ctx in (0x00, 0x20, 0x25, 0x2C, 0xFF):
            r_ctx = m_img.dispatch_frame(mode=mid, context=bad_ctx, ui_state=0, setting_1da=0)
            check("non_psam_untouched",
                  r_ctx["fallbacks"] == [("photo", 0, 0, 0)] and r_ctx["enq_cnt"] == 0,
                  (mid, bad_ctx, r_ctx))
        r_null = m_img.dispatch_frame(mode=mid, context=0x21, ui_state=0, setting_1da=0, null_ctx=True)
        check("null_ctx_safe", r_null["fallbacks"] == [("photo", 0, 0, 0)] and r_null["enq_cnt"] == 0,
              (mid, r_null))

    # ---- 7. 与无主题基线的逐输入差分（回退路径必须完全一致）------------
    m_base = ClassicLcdMachine(baseline, early_seg0_only=False)
    fallback_inputs = (
        {"nvram_switch": 1},
        {"nvram_switch": 0xFF},
        {"ui_state": 3},
        {"setting_1da": 0x20},
        {"context": 0x20},
        {"context": 0x25},
        {"null_ctx": True},
    )
    for mid in sample_modes:
        for kwargs in fallback_inputs:
            call_kwargs = {"mode": mid, "context": kwargs.get("context", 0x21), **{
                k: v for k, v in kwargs.items() if k != "context"
            }}
            a = m_base.dispatch_frame(**call_kwargs)
            b = m_img.dispatch_frame(**call_kwargs)
            check("baseline_fallback_differential",
                  a["fallbacks"] == b["fallbacks"] and a["enq_cnt"] == b["enq_cnt"],
                  (mid, kwargs, a, b))
        # 主题未映射的 MODE：开关打开时也必须与基线逐项一致
        if mid in builtin_slot_by_mode and mid not in theme_slot_by_mode:
            a = m_base.dispatch_frame(mode=mid, context=0x21, nvram_switch=0, exp_values=DEFAULT_EXP)
            b = m_img.dispatch_frame(mode=mid, context=0x21, nvram_switch=0, exp_values=DEFAULT_EXP)
            check("baseline_builtin_differential",
                  a["item0"] == b["item0"] and a["enq_cnt"] == b["enq_cnt"] and a["fallbacks"] == b["fallbacks"],
                  (mid, a, b))

    # ---- 8. 20 档边界 ---------------------------------------------------
    if film_count == 20:
        for extra_mid in (23, 24):
            r_ex = m_img.dispatch_frame(mode=extra_mid, context=0x21, nvram_switch=0)
            check("film20_boundary_native",
                  r_ex["fallbacks"] == [("photo", 0, 0, 0)] and r_ex["enq_cnt"] == 0,
                  (extra_mid, r_ex))
    for resource in package.manifest.resources:
        profile_bit = 0 if film_count == 20 else 1
        included = resource.mode_id in theme_slot_by_mode
        check("profile_mask_respected",
              included == bool(resource.film_count_mask & (1 << profile_bit)),
              (resource.id, resource.mode_id, resource.film_count_mask, film_count))

    # ---- 9. 消费者延迟消费：生产者不得覆盖缓存 --------------------------
    delayed = ClassicLcdMachine(image, early_seg0_only=False)
    pending = []
    for mid, ev in ((theme_mode, DEFAULT_EXP), (builtin_only_modes[0], ("1000", "1.4", "160"))):
        frame = delayed.dispatch_frame(
            mode=mid, commit=True, nvram_switch=0, exp_values=ev, preserve_state=bool(pending),
        )
        pending.append((mid, ev, frame["msgs"]))
    for mid, ev, msgs_p in pending:
        fb_p, _spi_p, _h_p = delayed.render_mailbox_frame(msgs_p)
        grid_p = unpack_fb_to_logical(fb_p)
        base_bmp = (
            theme_bitmap_by_mode[mid] if mid in theme_slot_by_mode
            else assets.render_vintage_film_bitmap(mid, film_count=film_count, extra_keys=extra_keys)
        )
        expected = assets.overlay_exposure_on_bitmap(base_bmp, *ev)
        check("delayed_consumer_pixels", all(
            grid_p[y][x] == ((expected[y * 16 + (x >> 3)] >> (7 - (x & 7))) & 1)
            for y in range(128) for x in range(128)
        ), (mid, ev))
    before_next = bytes(delayed.uc.mem_read(classic.S2_DECOMP_BUF_VA, 0x800))
    delayed.dispatch_frame(mode=builtin_only_modes[-1], commit=True, nvram_switch=0,
                           exp_values=("60", "5.6", "800"), preserve_state=True)
    check("producer_preserves_active_bitmap",
          bytes(delayed.uc.mem_read(classic.S2_DECOMP_BUF_VA, 0x800)) == before_next,
          "生产者入队时覆盖了消费者缓存")

    # ---- 10. 消费者解压桩的区间守卫 -------------------------------------
    uc = m_img.uc
    for gid in (
        classic.FIRST_CLASSIC_GLYPH - 1,                    # 内置前一位（32×26 字模）
        first_custom - 1,                                   # 内置末位曝光字模
        first_custom + len(resources) - 1,                  # 自定义末位
        first_custom + len(resources),                      # 自定义越界
    ):
        for src_reg in (0, 3):
            for i, reg in enumerate(base_ver.REGS):
                uc.reg_write(reg, 0x33330000 + i * 0x101)
            uc.reg_write(UC_ARM_REG_R11, base_ver.STACK)
            uc.reg_write(base_ver.REGS[src_reg], gid)
            uc.reg_write(UC_ARM_REG_SP, base_ver.STACK - 0x90)
            uc.reg_write(UC_ARM_REG_LR, 0x12345678)
            uc.reg_write(UC_ARM_REG_CPSR, 0xA8000013)
            uc.mem_write(base_ver.STACK - 0x30, struct.pack("<I", TABLE_VA))
            preserved = [
                (reg, uc.reg_read(reg))
                for reg in (*base_ver.REGS, UC_ARM_REG_SP, UC_ARM_REG_LR)
                if reg != UC_ARM_REG_R4
            ]
            m_img.stop_at = 0x00CE38E0 + 4
            uc.emu_start(0x00CE38E0, 0x00CE38E0 + 4, count=5_000_000)
            ok_regs = (uc.reg_read(UC_ARM_REG_PC) == 0x00CE38E0 + 4
                       and all(uc.reg_read(reg) == val for reg, val in preserved)
                       and uc.reg_read(UC_ARM_REG_CPSR) == 0xA8000013)
            check("lookup_reg_cpsr_preserve", ok_regs, (hex(gid), src_reg))

    if preview_out and preview_grids and not failures:
        save_preview_sheet(preview_grids, preview_out, cols=6)

    # ---- 11. 突变自检 ---------------------------------------------------
    mutation_results: dict[str, bool] = {}
    if run_mutations and not failures:
        def expect_fail(name: str, mut_buf: bytearray) -> None:
            try:
                r = verify(stock, baseline, bytes(mut_buf), package_path,
                           preview_out=None, run_mutations=False)
                rejected = not r["checks_passed"]
            except (ValueError, AssertionError, RuntimeError) as exc:
                # 布局推导/仿真自身失败同样属于「突变被拒绝」，但必须留下原因
                rejected = True
                mutation_results[f"{name}_raised"] = type(exc).__name__
            mutation_results[name] = rejected
            check("mutation_rejected", rejected, f"突变 {name} 未被拒绝！")

        # 突变 1: 破坏主题 LZ77 压缩流
        m1 = bytearray(image)
        m1[expected_ptrs[0] + 2] ^= 0x55
        expect_fail("corrupt_theme_lz_stream", m1)

        # 突变 2: 主题 MODE 映射把一个仅内置的 MODE 错指到自定义槽位
        m2 = bytearray(image)
        m2[layout["theme_mode_map_va"] + builtin_only_modes[0]] = 0
        expect_fail("alias_builtin_mode_to_theme", m2)

        # 突变 3: 主题 tag 命名空间塌缩为内置命名空间（必须被快速切换测试捕获）
        w_movw = film_base.enc_movw(7, open_theme.OPEN_THEME_CUSTOM_TAG & 0xFFFF)
        w_movt = film_base.enc_movt(7, open_theme.OPEN_THEME_CUSTOM_TAG >> 16)
        prepare = layout["bitmap_prepare_va"]
        hit = None
        for va in range(prepare, prepare + 240, 4):
            if struct.unpack_from("<2I", image, va) == (w_movw, w_movt):
                hit = va
                break
        if hit is None:
            check("mutation_rejected", False, "未在消费者解压桩中定位到主题 tag 常量")
        else:
            m3 = bytearray(image)
            struct.pack_into("<I", m3, hit + 4, film_base.enc_movt(7, 0))
            expect_fail("theme_tag_namespace_collapse", m3)

        # 突变 4: 自定义 glyph 描述符宽度损坏
        m4 = bytearray(image)
        m4[layout["descriptor_va"] + first_custom * 8] = 127
        expect_fail("corrupt_custom_descriptor_width", m4)

        # 突变 5: 调度桩回退路径破坏 r2
        m5 = bytearray(image)
        struct.pack_into("<I", m5, layout["dispatch_hook_va"], 0xE3A0207F)
        expect_fail("clobber_r2_on_fallback", m5)

        # 突变 6: 高度上界回滚为原厂 0x1DD（自定义 glyph 会被裁掉）
        m6 = bytearray(image)
        struct.pack_into("<I", m6, 0x00CE3834, 0xE300C1DD)
        expect_fail("rollback_height_bound", m6)

        # 突变 7: 污染快启 Stage-B LZ77 空洞
        m7 = bytearray(image)
        m7[STAGE_B_LZ_VA] = 0xFF
        expect_fail("dirty_fastboot_stage_b_cave", m7)

    return {
        "checks_passed": not failures,
        "evidence": "offline-unicorn-armv7-only",
        "theme_package": str(package_path),
        "theme_package_sha256": hashlib.sha256(package_path.read_bytes()).hexdigest(),
        "theme_name": package.manifest.name,
        "image_sha256": hashlib.sha256(image).hexdigest(),
        "baseline_sha256": hashlib.sha256(baseline).hexdigest(),
        "stock_sha256": hashlib.sha256(stock).hexdigest(),
        "film_count": film_count,
        "layout": {
            k: (hex(v) if isinstance(v, int) and k.endswith("_va") else v)
            for k, v in layout.items() if k != "theme_resources"
        },
        "theme_modes": sorted(theme_slot_by_mode),
        "entry2_end_va": hex(e2_img_end),
        "counts": counts,
        "mutations_rejected": mutation_results,
        "failures": failures,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stock", type=Path, required=True, help="原版 X-H1 2.15 ffboot.bin")
    parser.add_argument("--baseline", type=Path, required=True, help="不带开放主题的同配置构建")
    parser.add_argument("--image", type=Path, required=True, help="开放主题构建 ffboot.bin")
    parser.add_argument("--theme-package", type=Path, required=True, help=".xh1theme 包路径")
    parser.add_argument("--extra-keys", type=str, default=None,
                        help="自订组合的扩展胶片 keys（逗号分隔，如 FC,P4,HN,PF）；官方档位省略")
    parser.add_argument("--preview", type=Path, default=None)
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--no-mutations", action="store_true")
    args = parser.parse_args()
    extra_keys = tuple(k.strip().upper() for k in args.extra_keys.split(",")) if args.extra_keys else None

    result = verify(
        args.stock.read_bytes(),
        args.baseline.read_bytes(),
        args.image.read_bytes(),
        args.theme_package,
        preview_out=args.preview,
        run_mutations=not args.no_mutations,
        extra_keys=extra_keys,
    )
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    summary = {k: v for k, v in result.items() if k != "failures"}
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    for f in result["failures"][:12]:
        print("FAIL:", f)
    if result["failures"]:
        raise SystemExit(f"FAIL: {len(result['failures'])} checks failed")


if __name__ == "__main__":
    main()
