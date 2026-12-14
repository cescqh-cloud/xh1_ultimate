"""X-H1 2.15 Classic Shoulder Display — Stage S1/S2 复古胶卷与大尺寸图形肩屏补丁。

支持三种模式（通过 --experimental-classic-lcd 启用，默认关闭；--classic-lcd-mode 选择子模式）：
1. vintage（默认，S2 复古胶卷 MVP + 原厂安全动态切换）：
   - 全 22 款（20 档构建为 20 款）128×128 1bpp 原创单色复古胶卷盒标签，严格按实时 MODE ID 映射
     （严格区分 RA=MODE 22 与 ACROS+R=MODE 15 / ACROS+Ye=16 / ACROS+G=17，未知值回退原厂）；
   - 机内无需换卡/无需改 NVRAM 的原厂动态切换：读取原厂「屏幕设置 → 副显示屏设置 → 静态模式」
     底部 4 个自定义图标槽（0x026B2AE0(5..8)），任一槽位开启「胶片模拟 (0x14)」时显示复古胶卷，
     关闭「胶片模拟」则实时无痕切回 100% 原厂专业参数肩屏；
   - 22 款标签采用极简 LZ77 独立压缩（合计 10,108 B）存于 Entry2 尾洞，DotLCD 消费者读取位图时按需
     解压至 SEG2_TAIL_CAVE 唯一一块 2,048 B RW 缓冲区（生产者仅入队，每款拥有唯一 glyph_id 0x1E5..0x1FA，
     原厂双缓冲差分 0x0268F1BC 自动触发无闪烁刷新），100% 兼容 200 KiB 以内秒开机快启。
2. vintage-always：
   - 与 vintage 相同的 22 款复古胶卷标签，但在静态拍照 P/S/A/M 下始终显示复古胶卷，不检查副屏自定义槽位。
3. diag（S1 大尺寸图形绘制可行性四级诊断包，保留供回归）：
   - NC=32×26 / EB=64×64 / NN=96×96 / RA=128×128，其余胶片与模式全部回退原厂。

严格安全边界：
- 仅作用于静态拍照 P/S/A/M 且 ui_state==0；录像、回放、菜单、非 P/S/A/M 及未知值 100% 走原厂路径；
- 不修改原厂字模表 0x0102D724、不修改底层 LCD 驱动、不写入机身 Flash、不污染 NVRAM；
- SEG0_CODE_CAVE 的查找桩占用 S1 180 B / S2 204 B，严格保留快启 Stage-B LZ77 空洞 0x00E78EC0；
- 关闭 --experimental-classic-lcd 时与基线构建逐字节一致。
"""
from __future__ import annotations

import hashlib
import struct

import build_fastboot as fb_lz
import patch_xh1_film_suite as arm
import patch_xh1_top_lcd as top_lcd
import tools.classic_lcd_assets as assets

# 原厂基线锚点与关键地址（仅适用于 X-H1 2.15）
STOCK_SHA256 = top_lcd.STOCK_SHA256
NATIVE_TEMPLATE = 0x02D37A24
TEMPLATE_SIZE = 0x54
DISPATCH_CALL_VA = 0x0271346C       # 0x02713424 内唯一调用静态拍照肩屏布局 0x029CD994 的指令
DISPATCH_ORIG_WORD = 0xEB0AE948     # bl #0x029CD994
NATIVE_PHOTO_DRAW_VA = 0x029CD994
NATIVE_ENQUEUE_VA = 0x0265AFFC
NATIVE_MEMCPY_VA = 0x00D3B3CC
NATIVE_SLOT_GETTER_VA = 0x026B2AE0  # 读取原厂「副显示屏设置」8 个自定义槽位（S2 旧参考）
NATIVE_EXP_FORMAT_VA = 0x026A6BE0   # 原厂实时曝光格式化函数：2=快门, 3=光圈, 4=ISO -> 0x0250CAF8
DOTLCD_DOUBLE_BUF_VA = 0x0251E4B4   # 原厂双缓冲控制块（+1=count, +0xB80=curr[32], stride=0x5C）

# Stage S3 独立菜单开关锚点（四重零占用 item_id + Main NVRAM 零占用字节，不进 C1–C7）
CLASSIC_LCD_ITEM_ID = 0x030
CLASSIC_LCD_MAIN_OFF = 0x0F22       # 0x012F3050 + 0x0F22 (ROM 默认=0=开; 1=关)
CLASSIC_LCD_NVRAM_VA = 0x012F3050 + CLASSIC_LCD_MAIN_OFF

CLASSIC_MODES = ("vintage", "vintage-always", "diag")

# 已完成全固件零引用审计的尾洞边界（保留尾部安全余量）
SEG0_TAIL_START = 0x010EC7B0
SEG0_TAIL_END = 0x010ECFE0          # 距 seg0 len 边界 0x010ED000 留 32 B 余量，总计 2,096 B
SEG2_TAIL_START = 0x030DB280
SEG2_TAIL_END = 0x030DBF80          # 距 seg2 尾界 0x030DC000 留 128 B 余量，总计 3,328 B

# S2/S3 运行时单一 2,048 B RW 解压缓冲区与状态变量（均位于 SEG2_TAIL_CAVE，初始全零不占快启体积）
S2_BASE_TPL_VA = 0x030DB280         # 84 B 基准模板 (w=128, h=128, x=0, y=0)
S2_LAST_TAG_VA = 0x030DB2FC         # 4 B 已解压胶片标记 (slot_idx + 1, 初值 0)
S2_DECOMP_BUF_VA = 0x030DB300       # 2,048 B 运行时 128×128 1bpp 解压缓冲 [0x030DB300..0x030DBB00)

# 与 patch_xh1_top_lcd.py 共享的三个查找位（原指令均为 ldr r4, [fp, #-0x30]）
LOOKUPS = top_lcd.LOOKUPS
FIRST_CLASSIC_GLYPH = 0x1E5         # 严格避开原厂 0x000..0x1DE 与 32×26 胶片扩展 0x1DF..0x1E4
FIRST_EXP_GLYPH = FIRST_CLASSIC_GLYPH + len(assets.VINTAGE_FILM_SPECS)  # 0x1FB..0x211 (23 个 11px 静态曝光字模)

# S1 四级诊断图案规格：(标签, MODE_ID, glyph_id, width, height, x, y, 存放段)
DIAG_SPECS = (
    ("32x26",   19, 0x1E5,  32,  26, 48, 51, "seg0_tail"),
    ("64x64",   20, 0x1E6,  64,  64, 32, 32, "seg0_tail"),
    ("96x96",   21, 0x1E7,  96,  96, 16, 16, "seg2_tail"),
    ("128x128", 22, 0x1E8, 128, 128,  0,  0, "seg2_tail"),
)

DIGIT_FONT = {k: assets.FONT_5X7[k] for k in "01234689"}


def diag_bitmap(width: int, height: int) -> bytes:
    """生成 S1 专用 1bpp MSB-first 诊断位图（外框 + 四角方向标 + 棋盘格 + 尺寸字标）。"""
    stride = (width + 7) // 8
    px = [[0] * width for _ in range(height)]

    for x in range(width):
        px[0][x] = 1
        px[height - 1][x] = 1
    for y in range(height):
        px[y][0] = 1
        px[y][width - 1] = 1

    if width >= 64 and height >= 64:
        for x in range(3, width - 3, 2):
            px[3][x] = 1
            px[height - 4][x] = 1
        for y in range(3, height - 3, 2):
            px[y][3] = 1
            px[y][width - 4] = 1

    blk = 6 if width < 64 else (10 if width < 96 else 14)
    thick = 2 if width < 64 else 4
    margin = 2 if width < 64 else 5
    for y in range(margin, margin + blk):
        for x in range(margin, margin + blk):
            if x < margin + thick or y < margin + thick:
                px[y][x] = 1
    for y in range(margin, margin + blk):
        for x in range(width - margin - blk, width - margin):
            if (x - (width - margin - blk)) >= (y - margin):
                px[y][x] = 1
    sq = max(4, blk // 2 + 2)
    for y in range(height - margin - sq, height - margin):
        for x in range(width - margin - sq, width - margin):
            px[y][x] = 1
    cx, cy = margin + blk // 2, height - margin - blk // 2
    for d in range(-blk // 2, blk // 2 + 1):
        if 1 <= cy + d < height - 1:
            px[cy + d][cx] = 1
        if 1 <= cx + d < width - 1:
            px[cy][cx + d] = 1

    if width >= 64:
        cell = 4 if width == 64 else 8
        pad = margin + blk + 2
        for y in range(pad, height - pad):
            for x in range(pad, width - pad):
                if ((x // cell) + (y // cell)) & 1:
                    px[y][x] = 1

    text = str(width)
    scale = 1 if width < 64 else (2 if width < 128 else 3)
    char_w, char_h, gap = 5 * scale, 7 * scale, scale
    total_w = len(text) * char_w + (len(text) - 1) * gap
    box_pad = 2 if width < 64 else 4
    bx0 = (width - total_w) // 2 - box_pad
    by0 = (height - char_h) // 2 - box_pad
    bx1 = bx0 + total_w + box_pad * 2
    by1 = by0 + char_h + box_pad * 2
    for y in range(max(1, by0), min(height - 1, by1)):
        for x in range(max(1, bx0), min(width - 1, bx1)):
            px[y][x] = 0
    if width >= 64:
        for x in range(max(1, bx0), min(width - 1, bx1)):
            px[by0][x] = 1
            px[by1 - 1][x] = 1
        for y in range(max(1, by0), min(height - 1, by1)):
            px[y][bx0] = 1
            px[y][bx1 - 1] = 1

    tx0 = (width - total_w) // 2
    ty0 = (height - char_h) // 2
    for idx, ch in enumerate(text):
        glyph = DIGIT_FONT[ch]
        ox = tx0 + idx * (char_w + gap)
        for gy, row in enumerate(glyph):
            for gx, bit in enumerate(row):
                if bit == "1":
                    for dy in range(scale):
                        for dx in range(scale):
                            px[ty0 + gy * scale + dy][ox + gx * scale + dx] = 1

    out = bytearray(stride * height)
    for y in range(height):
        for x in range(width):
            if px[y][x]:
                out[y * stride + (x >> 3)] |= 1 << (7 - (x & 7))
    return bytes(out)


def _build_lookup_stubs(
    stub_start: int,
    first_glyph: int,
    last_glyph: int,
    desc_table_va: int,
    *,
    bitmap_prepare_va: int | None = None,
) -> tuple[bytes, list[tuple[int, int, int, str]]]:
    """在 seg0 代码洞构建三个零破坏查找适配器（仅改 r4，完整保留其余寄存器、LR、SP、CPSR）。"""
    blob = bytearray()
    patches: list[tuple[int, int, int, str]] = []
    adjusted_base = (desc_table_va - first_glyph * 8) & 0xFFFFFFFF
    for site, source_reg in LOOKUPS:
        entry = stub_start + len(blob)
        words = [
            0xE92D1000,                              # push {ip}
            0xE10FC000,                              # mrs  ip, cpsr
            arm.enc_movw(4, first_glyph),            # movw r4, #first_glyph
            0xE1500004 | (source_reg << 16),         # cmp  r<src>, r4
            0,                                       # blo  .native
            arm.enc_movw(4, last_glyph),             # movw r4, #last_glyph
            0xE1500004 | (source_reg << 16),         # cmp  r<src>, r4
            0,                                       # bhi  .native
            arm.enc_movw(4, adjusted_base & 0xFFFF), # movw r4, #lo(adjusted_base)
            arm.enc_movt(4, adjusted_base >> 16),    # movt r4, #hi(adjusted_base)
        ]
        if bitmap_prepare_va is not None and site == 0x00CE38E0:
            # 唯一位图消费点：先保存全部活寄存器与 ip 中暂存的 CPSR。
            # 外层 4 B + 此处 52 B 保持调用 helper 时栈 8 B 对齐。
            words.extend((0xE92D5FEF, 0xE1A00000 | source_reg))  # push; mov r0, glyph
            words.extend((arm.enc_movw(12, FIRST_CLASSIC_GLYPH), 0xE150000C))
            words.append(arm.enc_b(entry + len(words) * 4, bitmap_prepare_va, cond=2, link=True))
            words.append(0xE8BD5FEF)
        done_branch = len(words)
        words.append(0)
        native = len(words)
        words.append(0xE51B4030)                         # .native: ldr r4, [fp, #-0x30]
        done = len(words)
        words.extend((0xE128F00C, 0xE8BD1000, 0))        # msr cpsr_f, ip; pop {ip}; b resume
        words[4] = arm.enc_b(entry + 16, entry + native * 4, cond=3)
        words[7] = arm.enc_b(entry + 28, entry + native * 4, cond=8)
        words[done_branch] = arm.enc_b(entry + done_branch * 4, entry + done * 4)
        words[-1] = arm.enc_b(entry + (len(words) - 1) * 4, site + 4)
        blob += struct.pack(f"<{len(words)}I", *words)
        patches.append((site, 0xE51B4030, arm.enc_b(site, entry), "Classic DotLCD glyph lookup"))
    patches.extend((
        (0x00CE3834, arm.enc_movw(12, 0x1DD), arm.enc_movw(12, last_glyph), "Classic DotLCD height bound"),
        (0x00CE38D4, arm.enc_movw(2, 0x1DE), arm.enc_movw(2, last_glyph), "Classic DotLCD bitmap bound"),
    ))
    return bytes(blob), patches


# ===========================================================================
# S1 诊断模式构建函数（保留供回归验证）
# ===========================================================================
def build_s1_resources(
    seg0_code_va: int,
    films_for_32x26: list[dict] | None = None,
) -> dict:
    """构建 S1 诊断图资源（4 级未压缩位图直读）。"""
    film_specs = top_lcd.selected_films(films_for_32x26) if films_for_32x26 else []
    first_glyph = top_lcd.FIRST_GLYPH if film_specs else FIRST_CLASSIC_GLYPH
    last_glyph = DIAG_SPECS[-1][2]
    slot_count = last_glyph - first_glyph + 1

    seg0_tail = bytearray(slot_count * 8)
    seg2_tail = bytearray()
    desc_bytes = bytearray(slot_count * 8)

    def alloc_seg0_tail(data: bytes) -> int:
        pad = (-len(seg0_tail)) & 3
        if pad:
            seg0_tail.extend(b"\x00" * pad)
        va = SEG0_TAIL_START + len(seg0_tail)
        seg0_tail.extend(data)
        if SEG0_TAIL_START + len(seg0_tail) > SEG0_TAIL_END:
            raise ValueError(f"SEG0_TAIL_CAVE 溢出: {SEG0_TAIL_START + len(seg0_tail):#x} > {SEG0_TAIL_END:#x}")
        return va

    def alloc_seg2_tail(data: bytes) -> int:
        pad = (-len(seg2_tail)) & 3
        if pad:
            seg2_tail.extend(b"\x00" * pad)
        va = SEG2_TAIL_START + len(seg2_tail)
        seg2_tail.extend(data)
        if SEG2_TAIL_START + len(seg2_tail) > SEG2_TAIL_END:
            raise ValueError(f"SEG2_TAIL_CAVE 溢出: {SEG2_TAIL_START + len(seg2_tail):#x} > {SEG2_TAIL_END:#x}")
        return va

    film_meta = {}
    for idx, (key, _ui, _mode) in enumerate(film_specs):
        gid = top_lcd.FIRST_GLYPH + idx
        ptr = alloc_seg0_tail(top_lcd.film_bitmap(key))
        struct.pack_into("<BBHI", desc_bytes, (gid - first_glyph) * 8, 32, 26, 0, ptr)
        film_meta[key] = {"glyph_id": hex(gid), "bitmap_va": hex(ptr)}

    diag_meta = {}
    for label, mode_id, gid, w, h, x, y, region in DIAG_SPECS:
        bmp = diag_bitmap(w, h)
        ptr = alloc_seg0_tail(bmp) if region == "seg0_tail" else alloc_seg2_tail(bmp)
        struct.pack_into("<BBHI", desc_bytes, (gid - first_glyph) * 8, w, h, 0, ptr)
        diag_meta[label] = {
            "mode_id": mode_id, "glyph_id": hex(gid), "size": [w, h],
            "pos": [x, y], "bytes": len(bmp), "bitmap_va": hex(ptr), "region": region,
        }

    seg0_tail[: len(desc_bytes)] = desc_bytes
    lookup_code, lookup_patches = _build_lookup_stubs(seg0_code_va, first_glyph, last_glyph, SEG0_TAIL_START)

    return {
        "lookup_code": lookup_code,
        "lookup_patches": lookup_patches,
        "seg0_tail_va": SEG0_TAIL_START,
        "seg0_tail_blob": bytes(seg0_tail),
        "seg2_tail_va": SEG2_TAIL_START,
        "seg2_tail_blob": bytes(seg2_tail),
        "meta": {
            "stage": "S1-diagnostic",
            "mode": "diag",
            "descriptor_va": hex(SEG0_TAIL_START),
            "first_glyph": hex(first_glyph),
            "last_glyph": hex(last_glyph),
            "lookup_code_va": hex(seg0_code_va),
            "lookup_code_bytes": len(lookup_code),
            "seg0_tail_bytes": len(seg0_tail),
            "seg2_tail_bytes": len(seg2_tail),
            "diag_glyphs": diag_meta,
            "merged_32x26_films": film_meta,
        },
    }


def build_s1_templates(buf: bytes | bytearray) -> bytes:
    """基于原厂 84 B 模板 0x02D37A24 生成 4 个 S1 诊断图模板。"""
    native = bytes(buf[NATIVE_TEMPLATE : NATIVE_TEMPLATE + TEMPLATE_SIZE])
    if (
        struct.unpack_from("<I", native, 4)[0] != 0x9F
        or struct.unpack_from("<I", native, 12)[0] != 0x12
        or struct.unpack_from("<2H", native, 24) != (32, 26)
    ):
        raise ValueError("原厂肩屏模板 0x02D37A24 格式校验失败")
    out = bytearray()
    for _label, _mode_id, gid, w, h, x, y, _region in DIAG_SPECS:
        tpl = bytearray(native)
        struct.pack_into("<I", tpl, 0x04, gid)
        struct.pack_into("<2H", tpl, 0x14, x, y)
        struct.pack_into("<2H", tpl, 0x18, w, h)
        out += tpl
    return bytes(out)


def build_s1_dispatch_hook(stub_va: int, templates_va: int) -> tuple[bytes, list[tuple[int, int, int, str]]]:
    """构建 S1 诊断图调度桩（挂 0x0271346C，仅用 r3/ip 保护 r0..r2 回退原厂）。"""
    words: list[int] = []
    labels: dict[str, int] = {}
    fixups: list[tuple[int, str | int, int, bool]] = []
    emit = words.append

    def mark(name: str) -> None:
        labels[name] = stub_va + len(words) * 4

    def branch(target: str | int, cond: int = 14, *, link: bool = False) -> None:
        fixups.append((len(words), target, cond, link))
        emit(0)

    def load_u32(reg: int, val: int) -> None:
        emit(arm.enc_movw(reg, val & 0xFFFF))
        if val > 0xFFFF:
            emit(arm.enc_movt(reg, val >> 16))

    mark("entry")
    load_u32(3, 0x02598054)
    emit(0xE5D33062)
    emit(arm.enc_cmp_imm8(3, 0))
    branch(NATIVE_PHOTO_DRAW_VA, cond=1)

    load_u32(3, 0x012F170C)
    emit(0xE5933000)
    emit(arm.enc_cmp_imm8(3, 0))
    branch(NATIVE_PHOTO_DRAW_VA, cond=0)
    emit(0xE5D3C000)
    emit(arm.enc_sub_imm8(12, 12, 0x21))
    emit(arm.enc_cmp_imm8(12, 3))
    branch(NATIVE_PHOTO_DRAW_VA, cond=8)

    emit(0xE5D3C06F)
    emit(arm.enc_sub_imm8(12, 12, 19))
    emit(arm.enc_cmp_imm8(12, len(DIAG_SPECS) - 1))
    branch(NATIVE_PHOTO_DRAW_VA, cond=8)

    emit(0xE92D4010)
    emit(arm.enc_sub_imm8(13, 13, 88))
    emit(arm.enc_mov_imm(3, TEMPLATE_SIZE))
    emit(0xE001039C)
    load_u32(4, templates_va)
    emit(0xE0841001)
    emit(0xE1A0000D)
    emit(arm.enc_mov_imm(2, TEMPLATE_SIZE))
    branch(NATIVE_MEMCPY_VA, link=True)
    emit(0xE1A0000D)
    branch(NATIVE_ENQUEUE_VA, link=True)
    emit(arm.enc_add_imm8(13, 13, 88))
    emit(0xE8BD8010)

    for idx, target, cond, link in fixups:
        dst = labels[target] if isinstance(target, str) else target
        words[idx] = arm.enc_b(stub_va + idx * 4, dst, cond=cond, link=link)

    return struct.pack(f"<{len(words)}I", *words), [
        (DISPATCH_CALL_VA, DISPATCH_ORIG_WORD, arm.enc_b(DISPATCH_CALL_VA, labels["entry"], link=True),
         "Classic DotLCD S1 photo dispatch hook")
    ]


# ===========================================================================
# S2/S3 复古胶卷 + 实时曝光参数（全 22 款 / 20 档边界 + LZ77 + 原生菜单开关）
# ===========================================================================
active_vintage_specs = assets.active_vintage_specs


def first_exposure_glyph(film_count: int) -> int:
    return max(FIRST_EXP_GLYPH, FIRST_CLASSIC_GLYPH + film_count)


def build_s3_char_tables() -> bytes:
    """构建 256 B 曝光字符查表（前 128 B = glyph 偏移 0..22，后 128 B = 像素宽度）。

    将原厂超长曝光特殊字符直接归一化：'G' -> "'" (分引号)，'Z' -> '0'，未知字符回退空格。
    """
    space_idx, space_w, _ = assets.EXPOSURE_CHAR_MAP[" "]
    gid_off = bytearray([space_idx] * 128)
    char_w = bytearray([space_w] * 128)
    for ch, (idx, w, _bmp) in assets.EXPOSURE_CHAR_MAP.items():
        code = ord(ch)
        if code < 128:
            gid_off[code] = idx
            char_w[code] = w
    # 原厂 0x026A2A88 超长曝光 (>60s) 编码映射：'G' = 分引号 "'", 'Z' = 小零 '0'
    gid_off[ord("G")], char_w[ord("G")] = assets.EXPOSURE_CHAR_MAP["'"][0], assets.EXPOSURE_CHAR_MAP["'"][1]
    gid_off[ord("Z")], char_w[ord("Z")] = assets.EXPOSURE_CHAR_MAP["0"][0], assets.EXPOSURE_CHAR_MAP["0"][1]
    return bytes(gid_off) + bytes(char_w)


def merged_32x26_glyph_ids(
    film_count: int,
    films_for_32x26: list[dict],
    *,
    with_exposure_bar: bool = True,
) -> list[int]:
    """为合并模式下的 32×26 胶片图标分配无冲突字模号：前 6 个占 0x1DF..0x1E4，超出部分顺延至曝光字模之后。"""
    specs = active_vintage_specs(film_count)
    film_specs_32 = top_lcd.selected_films(films_for_32x26)
    base_max_slots = FIRST_CLASSIC_GLYPH - top_lcd.FIRST_GLYPH  # 6 (0x1DF..0x1E4)
    if with_exposure_bar:
        overflow_base = first_exposure_glyph(film_count) + len(assets.EXPOSURE_FONT_SPECS)
    else:
        overflow_base = FIRST_CLASSIC_GLYPH + len(specs)
    gids: list[int] = []
    for idx in range(len(film_specs_32)):
        if idx < base_max_slots:
            gids.append(top_lcd.FIRST_GLYPH + idx)
        else:
            gids.append(overflow_base + (idx - base_max_slots))
    return gids


def build_s2_vintage_bundle(
    buf: bytes | bytearray,
    seg0_code_va: int,
    entry2_pack_va: int,
    film_count: int,
    *,
    bitmap_prepare_va: int,
    films_for_32x26: list[dict] | None = None,
    dynamic_toggle: bool = True,
    with_exposure_bar: bool = True,
    extra_descriptors: list[tuple[int, int, int, int]] | None = None,
) -> dict:
    """构建 S3 全套复古胶卷 + 实时曝光字模资源：
    - SEG0_TAIL_CAVE：扩展描述符表（0x1E5..0x1FA 胶卷底图 + 0x1FB..0x211 23 个静态 11px 曝光字模
      + 可选合入 6 款 32×26 胶片字模 0x1DF..0x1E4）+ 静态 1bpp 位图；
    - Entry2 尾洞 (entry2_pack_va)：u32 指针表 + 各款独立 LZ77 压缩流（22 款合计 ~10 KiB）；
    - SEG2_TAIL_CAVE：仅静态写入 84 B 基准模板 (S2_BASE_TPL_VA)，后续 2,048 B 解压缓冲保持全零；
    - SEG1_RO_CAVE：28 B MODE->slot_idx 查表 + 256 B 曝光字符查表。
    """
    specs = active_vintage_specs(film_count)
    film_specs_32 = top_lcd.selected_films(films_for_32x26) if films_for_32x26 else []
    first_glyph = top_lcd.FIRST_GLYPH if film_specs_32 else FIRST_CLASSIC_GLYPH
    exp_first = first_exposure_glyph(film_count)
    if with_exposure_bar:
        last_glyph = exp_first + len(assets.EXPOSURE_FONT_SPECS) - 1
    else:
        last_glyph = FIRST_CLASSIC_GLYPH + len(specs) - 1
    # 前 6 个 32×26 胶片图标固定落在 0x1DF..0x1E4（绝不与 FIRST_CLASSIC_GLYPH=0x1E5 重叠）；
    # 24 档超出的第 7/8 个（BW/HN）自动分配在曝光字模之后的紧邻空字模号
    film_gids_32 = merged_32x26_glyph_ids(film_count, films_for_32x26, with_exposure_bar=with_exposure_bar) if film_specs_32 else []
    if film_gids_32:
        last_glyph = max(last_glyph, max(film_gids_32))
    extra_descriptors = list(extra_descriptors or [])
    if any(gid <= last_glyph for gid, _w, _h, _ptr in extra_descriptors):
        raise ValueError("开放主题字模与内置封面或曝光字模重叠")
    for gid, w, h, ptr in extra_descriptors:
        if gid > last_glyph:
            last_glyph = gid
    slot_count = last_glyph - first_glyph + 1

    # 1. 构建 SEG0_TAIL_CAVE（描述符表 + 可选 32×26 胶片位图 + 23 个静态曝光字模）
    seg0_tail = bytearray(slot_count * 8)
    desc_bytes = bytearray(slot_count * 8)

    def alloc_seg0_tail(data: bytes) -> int:
        pad = (-len(seg0_tail)) & 3
        if pad:
            seg0_tail.extend(b"\x00" * pad)
        va = SEG0_TAIL_START + len(seg0_tail)
        seg0_tail.extend(data)
        if SEG0_TAIL_START + len(seg0_tail) > SEG0_TAIL_END:
            raise ValueError(f"SEG0_TAIL_CAVE 溢出: {SEG0_TAIL_START + len(seg0_tail):#x} > {SEG0_TAIL_END:#x}")
        return va

    film_meta_32 = {}
    for (key, _ui, _mode), gid in zip(film_specs_32, film_gids_32):
        ptr = alloc_seg0_tail(top_lcd.film_bitmap(key))
        struct.pack_into("<BBHI", desc_bytes, (gid - first_glyph) * 8, 32, 26, 0, ptr)
        film_meta_32[key] = {"glyph_id": hex(gid), "bitmap_va": hex(ptr)}

    exp_glyph_meta = {}
    if with_exposure_bar:
        for idx, (ch, gw, _rows) in enumerate(assets.EXPOSURE_FONT_SPECS):
            gid = exp_first + idx
            _cidx, _cw, gbytes = assets.EXPOSURE_CHAR_MAP[ch]
            gh = assets.EXPOSURE_CHAR_HEIGHT[ch]
            ptr = alloc_seg0_tail(gbytes)
            struct.pack_into("<BBHI", desc_bytes, (gid - first_glyph) * 8, gw, gh, 0, ptr)
            exp_glyph_meta[ch] = {"glyph_id": hex(gid), "w": gw, "h": gh, "bitmap_va": hex(ptr)}

    for gid, w, h, ptr in extra_descriptors:
        if (gid - first_glyph) * 8 + 8 > len(desc_bytes):
            raise ValueError(f"扩展 glyph {gid:#x} 超出描述符表范围")
        struct.pack_into("<BBHI", desc_bytes, (gid - first_glyph) * 8, w, h, 0, ptr)

    # 2. 构建 Entry2 压缩包（ptr_table[N] + N 段独立 LZ77 压缩流）与 MODE->slot 查表
    mode_to_slot = bytearray([0xFF] * (32 if film_count >= 24 else 25))
    ptr_table_size = len(specs) * 4
    compressed_blob = bytearray(ptr_table_size)
    vintage_meta = {}

    for slot_idx, (_orig_slot, mode_id, key, big_code, sub_title, _tag, _style, _in20) in enumerate(specs):
        gid = FIRST_CLASSIC_GLYPH + slot_idx
        struct.pack_into("<BBHI", desc_bytes, (gid - first_glyph) * 8, 128, 128, 0, S2_DECOMP_BUF_VA)
        mode_to_slot[mode_id] = slot_idx

        raw_bmp = assets.render_vintage_film_bitmap(
            mode_id, with_exposure_bar=with_exposure_bar, film_count=film_count,
        )
        comp = fb_lz.lz_compress(raw_bmp)
        # 往返强校验，确保任意一张的压缩流在运行时都 100% 比特级可还原
        dec, end_i = fb_lz.lz_decompress(comp, 0)
        if dec != raw_bmp or end_i != len(comp):
            raise ValueError(f"S3 胶片 {key} (MODE {mode_id}) LZ77 往返校验失败")
        stream_va = entry2_pack_va + len(compressed_blob)
        struct.pack_into("<I", compressed_blob, slot_idx * 4, stream_va)
        compressed_blob.extend(comp)
        vintage_meta[key] = {
            "slot_idx": slot_idx,
            "mode_id": mode_id,
            "glyph_id": hex(gid),
            "code": big_code,
            "subtitle": sub_title,
            "raw_sha256": hashlib.sha256(raw_bmp).hexdigest(),
            "lz_va": hex(stream_va),
            "lz_bytes": len(comp),
        }

    # 4 字节对齐压缩包尾
    pad = (-len(compressed_blob)) & 3
    if pad:
        compressed_blob.extend(b"\x00" * pad)

    seg0_tail[: len(desc_bytes)] = desc_bytes

    # 3. 84 B 基准模板（128×128 @ (0, 0)，放入 SEG2_TAIL_START）
    native_tpl = bytes(buf[NATIVE_TEMPLATE : NATIVE_TEMPLATE + TEMPLATE_SIZE])
    if (
        struct.unpack_from("<I", native_tpl, 4)[0] != 0x9F
        or struct.unpack_from("<I", native_tpl, 12)[0] != 0x12
        or struct.unpack_from("<2H", native_tpl, 24) != (32, 26)
    ):
        raise ValueError("原厂肩屏模板 0x02D37A24 格式校验失败")
    base_tpl = bytearray(native_tpl)
    struct.pack_into("<I", base_tpl, 0x04, FIRST_CLASSIC_GLYPH)
    struct.pack_into("<2H", base_tpl, 0x14, 0, 0)
    struct.pack_into("<2H", base_tpl, 0x18, 128, 128)

    # 4. seg0 代码洞 204 B 三处查找适配器（仅位图读取点调用消费者解压）
    lookup_code, lookup_patches = _build_lookup_stubs(
        seg0_code_va, first_glyph, last_glyph, SEG0_TAIL_START,
        bitmap_prepare_va=bitmap_prepare_va,
    )

    # 25 B 查表补齐至 28 B (4 字节对齐)
    mode_map_blob = bytes(mode_to_slot) + b"\xFF\xFF\xFF"
    char_tables_blob = build_s3_char_tables() if with_exposure_bar else b""

    return {
        "lookup_code": lookup_code,
        "lookup_patches": lookup_patches,
        "seg0_tail_va": SEG0_TAIL_START,
        "seg0_tail_blob": bytes(seg0_tail),
        "seg2_tail_va": S2_BASE_TPL_VA,
        "seg2_tail_blob": bytes(base_tpl),
        "entry2_pack_blob": bytes(compressed_blob),
        "mode_map_blob": mode_map_blob,
        "char_tables_blob": char_tables_blob,
        "meta": {
            "stage": "S3-vintage-exposure" if with_exposure_bar else "S2-vintage-mvp",
            "mode": "vintage" if dynamic_toggle else "vintage-always",
            "menu_switch_item_id": hex(CLASSIC_LCD_ITEM_ID) if dynamic_toggle else None,
            "menu_switch_nvram_va": hex(CLASSIC_LCD_NVRAM_VA) if dynamic_toggle else None,
            "exposure_overlay": with_exposure_bar,
            "film_count": film_count,
            "descriptor_va": hex(SEG0_TAIL_START),
            "first_glyph": hex(first_glyph),
            "last_glyph": hex(last_glyph),
            "first_exp_glyph": hex(exp_first) if with_exposure_bar else None,
            "decomp_buf_va": hex(S2_DECOMP_BUF_VA),
            "last_tag_va": hex(S2_LAST_TAG_VA),
            "base_tpl_va": hex(S2_BASE_TPL_VA),
            "entry2_pack_va": hex(entry2_pack_va),
            "entry2_pack_bytes": len(compressed_blob),
            "lookup_code_va": hex(seg0_code_va),
            "lookup_code_bytes": len(lookup_code),
            "seg0_tail_bytes": len(seg0_tail),
            "vintage_films": vintage_meta,
            "exp_glyphs": exp_glyph_meta,
            "merged_32x26_films": film_meta_32,
        },
    }


def build_s2_bitmap_prepare(stub_va: int, ptr_table_va: int, film_count: int = 22) -> bytes:
    """仅由 DotLCD 位图消费点调用，按 glyph_id 更新单一 2 KiB 缓存。

    严格限定仅对 [FIRST_CLASSIC_GLYPH .. FIRST_CLASSIC_GLYPH + film_count - 1] 执行 LZ77 解压；
    32×26 胶片字模与静态 11px 曝光字模直接返回。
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
    emit(arm.enc_movw(2, FIRST_CLASSIC_GLYPH))
    emit(0xE0504002)                      # subs r4, r0, r2 ; slot_idx
    branch("done", cond=3)                # bcc  done (< 0x1E5: 32×26 字模跳过)
    emit(arm.enc_cmp_imm8(4, film_count)) # cmp  r4, #film_count
    branch("done", cond=2)                # bcs  done（超出内置封面编号）
    load_u32(5, S2_LAST_TAG_VA)
    emit(0xE5956000)                      # ldr r6, [r5]
    emit(arm.enc_add_imm8(7, 4, 1))
    emit(0xE1560007)                      # cmp r6, r7
    branch("done", cond=0)
    load_u32(6, ptr_table_va)
    emit(0xE7960104)                      # ldr r0, [r6, r4, lsl #2]
    load_u32(1, S2_DECOMP_BUF_VA)

    mark("lz_loop")
    emit(0xE4D02001)                      # ldrb r2, [r0], #1
    emit(arm.enc_cmp_imm8(2, 0))
    branch("lz_done", cond=0)
    emit(0xE3120080)                      # tst r2, #0x80
    branch("lz_match", cond=1)
    mark("lz_lit")
    emit(0xE4D03001)                      # ldrb r3, [r0], #1
    emit(0xE4C13001)                      # strb r3, [r1], #1
    emit(0xE2522001)                      # subs r2, r2, #1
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
    emit(0xE5857000)                      # str r7, [r5]
    emit(0xF57FF04F)                      # dsb sy
    mark("done")
    emit(0xE8BD81F0)
    for idx, target, cond in fixups:
        words[idx] = arm.enc_b(stub_va + idx * 4, labels[target], cond=cond)
    return struct.pack(f"<{len(words)}I", *words)


def build_s2_dispatch_hook(
    stub_va: int,
    mode_map_va: int,
    *,
    dynamic_toggle: bool = True,
    char_tables_va: int | None = None,
    nvram_switch_va: int = CLASSIC_LCD_NVRAM_VA,
    theme_map_va: int | None = None,
    theme_first_glyph: int | None = None,
    film_count: int = 22,
) -> tuple[bytes, list[tuple[int, int, int, str]]]:
    """构建 Stage S3 复古胶卷 + 实时快门/光圈/ISO + 独立菜单开关调度汇编桩。

    - 独立菜单开关（dynamic_toggle=True）：读取 Main NVRAM +0xF22 (0=开, 非0=关)，
      关闭时保持 r0/r1/r2 原封不动 O(1) 尾调用原厂 0x029CD994；
    - 开启时依次入队：
      Slot 0: 128×128 复古胶卷底图 (0x1E5 + slot_idx) -> NATIVE_ENQUEUE_VA (0x0265AFFC)
      Slot 1: 实时快门速度 0x026A6BE0(2) -> 规范化 + 水平居中入队 0x0251E4B4 双缓冲
      Slot 2: 实时光圈值   0x026A6BE0(3) -> 加 F 前缀 + 水平居中入队 0x0251E4B4 双缓冲
      Slot 3: 实时 ISO     0x026A6BE0(4) -> 水平居中入队 0x0251E4B4 双缓冲
      每个曝光槽同时写入 +0x40 ASCII 字符串，原厂双缓冲差分 0x0268F1BC 自动实现零闪烁刷新。
    """
    words: list[int] = []
    labels: dict[str, int] = {}
    fixups: list[tuple[int, str | int, int, bool]] = []
    emit = words.append

    def mark(name: str) -> None:
        labels[name] = stub_va + len(words) * 4

    def branch(target: str | int, cond: int = 14, *, link: bool = False) -> None:
        fixups.append((len(words), target, cond, link))
        emit(0)

    def load_u32(reg: int, val: int) -> None:
        emit(arm.enc_movw(reg, val & 0xFFFF))
        if val > 0xFFFF:
            emit(arm.enc_movt(reg, val >> 16))

    mark("entry")
    # --- 快速守卫：仅使用 r3/ip，未命中时保证 r0/r1/r2 原封不动尾调用 0x029CD994 ---
    # 0. 独立菜单开关检查（Main NVRAM +0x0F22: 0=开, 1=关）
    if dynamic_toggle:
        load_u32(3, nvram_switch_va)
        emit(0xE5D3C000)                  # ldrb ip, [r3]
        emit(arm.enc_cmp_imm8(12, 0))     # cmp  ip, #0
        branch(NATIVE_PHOTO_DRAW_VA, cond=1)  # bne  native (开关=关 -> 原厂专业肩屏)

    # 1. ui_state == 0
    load_u32(3, 0x02598054)
    emit(0xE5D33062)                      # ldrb r3, [r3, #0x62]
    emit(arm.enc_cmp_imm8(3, 0))
    branch(NATIVE_PHOTO_DRAW_VA, cond=1)  # bne  native

    # 2. 拍摄上下文非空且处于 P/S/A/M (0x21..0x24)
    load_u32(3, 0x012F170C)
    emit(0xE5933000)                      # ldr  r3, [r3]
    emit(arm.enc_cmp_imm8(3, 0))
    branch(NATIVE_PHOTO_DRAW_VA, cond=0)  # beq  native
    emit(0xE5D3C000)                      # ldrb ip, [r3]
    emit(arm.enc_sub_imm8(12, 12, 0x21))
    emit(arm.enc_cmp_imm8(12, 3))
    branch(NATIVE_PHOTO_DRAW_VA, cond=8)  # bhi  native

    # 3. 实时胶片 MODE 查表映射至 slot_idx (0..N-1)，未知/越界/20档屏蔽项均为 0xFF
    emit(0xE5D3C06F)                      # ldrb ip, [r3, #0x6F]   ; live MODE
    max_mode = max(24, max(s[1] for s in active_vintage_specs(film_count)))
    emit(arm.enc_cmp_imm8(12, max_mode))
    branch(NATIVE_PHOTO_DRAW_VA, cond=8)  # bhi  native
    load_u32(3, mode_map_va)
    emit(0xE7D3C00C)                      # ldrb ip, [r3, ip]      ; slot_idx
    emit(arm.enc_cmp_imm8(12, 0xFF))
    branch(NATIVE_PHOTO_DRAW_VA, cond=0)  # beq  native

    # --- 命中受支持胶片：保存 r4..r8, lr（6 字 = 24 B，保持 8 B 栈对齐）---
    emit(0xE92D41F0)                      # push {r4, r5, r6, r7, r8, lr}
    emit(0xE1A0400C)                      # mov  r4, ip            ; r4 = slot_idx

    # Slot 0：拷贝 84 B 基准模板至栈，提交复古胶卷底图 glyph_id（缓存由 DotLCD 消费者独占）
    emit(arm.enc_sub_imm8(13, 13, 88))    # sub  sp, sp, #88 (8 B 对齐)
    emit(0xE1A0000D)                      # mov  r0, sp
    load_u32(1, S2_BASE_TPL_VA)
    emit(arm.enc_mov_imm(2, TEMPLATE_SIZE))
    branch(NATIVE_MEMCPY_VA, link=True)   # bl   memcpy(sp, S2_BASE_TPL_VA, 84)
    if theme_map_va is not None or theme_first_glyph is not None:
        if theme_map_va is None or theme_first_glyph is None:
            raise ValueError("开放主题 MODE 映射与首 glyph 必须同时提供")
        # 主题命中分支。注意此时 r3 已被内置 mode_map 覆盖，必须重新载入拍摄上下文才能再读 MODE；
        # 且此处已 push {r4..r8,lr} / sub sp,#88，绝不能再尾调用原厂（栈与 r0..r2 均已破坏），
        # 因此越界与未命中一律回退内置 vintage glyph。
        load_u32(3, 0x012F170C)
        emit(0xE5933000)                     # ldr  r3, [r3]         ; ctx
        emit(0xE5D3C06F)                     # ldrb ip, [r3, #0x6F]  ; live MODE
        emit(arm.enc_cmp_imm8(12, 24))
        branch("builtin_glyph", cond=8)      # bhi  builtin_glyph (MODE 越界 -> 内置)
        load_u32(3, theme_map_va)
        emit(0xE7D3C00C)                     # ldrb ip, [r3, ip]      ; custom slot
        emit(arm.enc_cmp_imm8(12, 0xFF))
        branch("builtin_glyph", cond=0)      # beq  builtin_glyph (主题未映射 -> 内置)
        emit(0xE1A0500C)                     # mov  r5, ip            ; r5 = custom slot
        load_u32(3, theme_first_glyph)
        emit(0xE0833005)                     # add  r3, r3, r5        ; glyph_id = 0x212 + custom slot
        branch("glyph_ready")
        mark("builtin_glyph")
        load_u32(3, FIRST_CLASSIC_GLYPH)
        emit(0xE0833004)                     # add  r3, r3, r4        ; glyph_id = 0x1E5 + builtin slot
        mark("glyph_ready")
        emit(0xE58D3004)                     # str  r3, [sp, #4]      ; 提交 glyph_id 到基准模板
    else:
        emit(arm.enc_movw(3, FIRST_CLASSIC_GLYPH))
        emit(0xE0833004)                      # add  r3, r3, r4        ; glyph_id = 0x1E5 + slot_idx
        emit(0xE58D3004)                      # str  r3, [sp, #4]
    emit(0xE1A0000D)                      # mov  r0, sp
    branch(NATIVE_ENQUEUE_VA, link=True)  # bl   0x0265AFFC(sp)

    if char_tables_va is not None:
        # --- Slot 1：实时快门速度 0x026A6BE0(2) -> 规范化 (纯数字补 "1/") -> 入队左栏 ---
        emit(arm.enc_mov_imm(0, 2))
        branch(NATIVE_EXP_FORMAT_VA, link=True)   # r0 = raw shutter str
        emit(arm.enc_mov_imm(1, 0))               # r1 = len
        emit(arm.enc_mov_imm(2, 1))               # r2 = all_num_or_dot (1=true)
        mark("sh_scan")
        emit(0xE7D03001)                          # ldrb r3, [r0, r1]
        emit(arm.enc_cmp_imm8(3, 0))
        branch("sh_scan_done", cond=0)            # beq  sh_scan_done
        emit(arm.enc_cmp_imm8(3, ord(".")))
        branch("sh_scan_next", cond=0)            # beq  sh_scan_next
        emit(arm.enc_sub_imm8(12, 3, ord("0")))   # sub  ip, r3, #'0'
        emit(arm.enc_cmp_imm8(12, 9))
        emit(0x83A02000)                          # movhi r2, #0
        mark("sh_scan_next")
        emit(arm.enc_add_imm8(1, 1, 1))
        emit(arm.enc_cmp_imm8(1, 8))
        branch("sh_scan", cond=3)                 # blo  sh_scan
        mark("sh_scan_done")
        emit(arm.enc_cmp_imm8(1, 0))
        branch("sh_empty", cond=0)                # beq  sh_empty
        emit(0xE1A0500D)                          # mov  r5, sp (dst)
        emit(arm.enc_mov_imm(6, 8))               # r6 = max_copy
        emit(arm.enc_cmp_imm8(2, 0))
        branch("sh_copy", cond=0)                 # beq  sh_copy (非纯数字，不加 "1/")
        emit(arm.enc_mov_imm(3, ord("1")))
        emit(0xE4C53001)                          # strb r3, [r5], #1
        emit(arm.enc_mov_imm(3, ord("/")))
        emit(0xE4C53001)                          # strb r3, [r5], #1
        emit(arm.enc_sub_imm8(6, 6, 2))           # max_copy = 6
        mark("sh_copy")
        emit(0xE1A01005)                          # mov  r1, r5
        emit(0xE1A02006)                          # mov  r2, r6
        branch("copy_trunc", link=True)
        branch("sh_enq")
        mark("sh_empty")
        load_u32(3, 0x2D2D2D2D)                   # "----"
        emit(0xE58D3000)                          # str  r3, [sp, #0]
        emit(arm.enc_mov_imm(3, 0))
        emit(0xE5CD3004)                          # strb r3, [sp, #4]
        mark("sh_enq")
        emit(0xE1A0000D)                          # mov  r0, sp
        emit(arm.enc_mov_imm(1, assets.EXP_BOX_SHUTTER[0]))
        emit(arm.enc_mov_imm(2, assets.EXP_BOX_SHUTTER[1]))
        emit(arm.enc_mov_imm(3, assets.EXP_TEXT_Y))
        branch("enqueue_exp_text", link=True)

        # --- Slot 2：实时光圈值 0x026A6BE0(3) -> 加 'F' 前缀 -> 入队中栏 ---
        emit(arm.enc_mov_imm(0, 3))
        branch(NATIVE_EXP_FORMAT_VA, link=True)   # r0 = raw aperture str
        emit(arm.enc_mov_imm(3, ord("F")))
        emit(0xE5CD3000)                          # strb r3, [sp, #0]
        emit(0xE5D03000)                          # ldrb r3, [r0, #0]
        emit(arm.enc_cmp_imm8(3, 0))
        branch("ap_empty", cond=0)
        emit(arm.enc_add_imm8(1, 13, 1))          # add  r1, sp, #1
        emit(arm.enc_mov_imm(2, 5))               # max 5 chars -> total <= 6
        branch("copy_trunc", link=True)
        branch("ap_enq")
        mark("ap_empty")
        load_u32(3, 0x002D2D2D)                   # "---\0"
        emit(0xE5CD3001)                          # strb '-', [sp, #1]
        emit(0xE5CD3002)                          # strb '-', [sp, #2]
        emit(0xE5CD3003)                          # strb '-', [sp, #3]
        emit(arm.enc_mov_imm(3, 0))
        emit(0xE5CD3004)                          # strb 0,   [sp, #4]
        mark("ap_enq")
        emit(0xE1A0000D)                          # mov  r0, sp
        emit(arm.enc_mov_imm(1, assets.EXP_BOX_APERTURE[0]))
        emit(arm.enc_mov_imm(2, assets.EXP_BOX_APERTURE[1]))
        emit(arm.enc_mov_imm(3, assets.EXP_TEXT_Y))
        branch("enqueue_exp_text", link=True)

        # --- Slot 3：实时 ISO 0x026A6BE0(4) -> 入队右栏 ---
        emit(arm.enc_mov_imm(0, 4))
        branch(NATIVE_EXP_FORMAT_VA, link=True)   # r0 = raw iso str
        emit(0xE5D03000)                          # ldrb r3, [r0, #0]
        emit(arm.enc_cmp_imm8(3, 0))
        branch("iso_empty", cond=0)
        emit(0xE1A0100D)                          # mov  r1, sp
        emit(arm.enc_mov_imm(2, 6))               # max 6 chars
        branch("copy_trunc", link=True)
        branch("iso_enq")
        mark("iso_empty")
        load_u32(3, 0x2D2D2D2D)                   # "----"
        emit(0xE58D3000)
        emit(arm.enc_mov_imm(3, 0))
        emit(0xE5CD3004)
        mark("iso_enq")
        emit(0xE1A0000D)                          # mov  r0, sp
        emit(arm.enc_mov_imm(1, assets.EXP_BOX_ISO[0]))
        emit(arm.enc_mov_imm(2, assets.EXP_BOX_ISO[1]))
        emit(arm.enc_mov_imm(3, assets.EXP_TEXT_Y))
        branch("enqueue_exp_text", link=True)

        # --- Slot 4：实时电池图标 (0..4 格) + 电量百分比 0x026A6BE0(33) -> 底部电量片边窗 ---
        # 原厂 0x026A6BE0(33) 返回如 "100%" / " 85%" / "  9%" / "  0%"（带前导空格）
        # 跳过前导空格，边解析十进制 pct (0..100) 边将 '0'..'9' 映射为 8px 迷你数字 'a'..'j' (+0x31)
        emit(arm.enc_mov_imm(0, 33))
        branch(NATIVE_EXP_FORMAT_VA, link=True)   # r0 = raw battery pct str
        mark("bat_skip_sp")
        emit(0xE5D03000)                          # ldrb r3, [r0]
        emit(arm.enc_cmp_imm8(3, ord(" ")))
        emit(0x02800001)                          # addeq r0, r0, #1
        branch("bat_skip_sp", cond=0)             # beq  bat_skip_sp
        emit(arm.enc_cmp_imm8(3, 0))
        branch("bat_empty", cond=0)               # beq  bat_empty

        # 写 [sp+1]='_' (2px 间隙)，从 [sp+2] 开始写映射后的数字与 '%'，同步累加 r6 = pct
        emit(arm.enc_mov_imm(3, ord("_")))
        emit(0xE5CD3001)                          # strb '_', [sp, #1]
        emit(arm.enc_add_imm8(5, 13, 2))          # r5 = sp + 2 (dst)
        emit(arm.enc_mov_imm(6, 0))               # r6 = pct (0..100)
        emit(arm.enc_mov_imm(7, 4))               # r7 = max_chars (最多 "100%" 4 字符)
        mark("bat_loop")
        emit(0xE4D03001)                          # ldrb r3, [r0], #1
        emit(arm.enc_cmp_imm8(3, 0))
        branch("bat_loop_done", cond=0)
        emit(arm.enc_sub_imm8(12, 3, ord("0")))   # ip = ch - '0'
        emit(arm.enc_cmp_imm8(12, 9))
        branch("bat_not_digit", cond=8)           # bhi  bat_not_digit
        # pct = pct * 10 + digit (r6 = r6*5*2 + ip)
        emit(0xE0866106)                          # add  r6, r6, r6, lsl #2 (r6 *= 5)
        emit(0xE08C6086)                          # add  r6, ip, r6, lsl #1 (r6 = r6*2 + digit)
        emit(arm.enc_add_imm8(3, 12, ord("a")))   # r3 = 'a' + digit (8px 迷你数字)
        mark("bat_store_ch")
        emit(0xE4C53001)                          # strb r3, [r5], #1
        emit(0xE2577001)                          # subs r7, r7, #1
        branch("bat_loop", cond=1)
        branch("bat_loop_done")
        mark("bat_not_digit")
        emit(arm.enc_cmp_imm8(3, ord("%")))
        branch("bat_store_ch", cond=0)            # beq  保留 '%'
        branch("bat_loop_done")
        mark("bat_loop_done")
        emit(arm.enc_mov_imm(3, 0))
        emit(0xE5C53000)                          # strb 0, [r5]

        # 按实时电量 pct 选择 5 档 16×8 电池图标写入 [sp+0]：
        # 0..10 -> 'v'(0格), 11..30 -> 'w'(1格), 31..55 -> 'x'(2格), 56..80 -> 'y'(3格), >80 -> 'z'(4格)
        emit(arm.enc_mov_imm(3, ord("z")))
        emit(arm.enc_cmp_imm8(6, 80))
        emit(0x93A03000 | ord("y"))               # movls r3, #'y'
        emit(arm.enc_cmp_imm8(6, 55))
        emit(0x93A03000 | ord("x"))               # movls r3, #'x'
        emit(arm.enc_cmp_imm8(6, 30))
        emit(0x93A03000 | ord("w"))               # movls r3, #'w'
        emit(arm.enc_cmp_imm8(6, 10))
        emit(0x93A03000 | ord("v"))               # movls r3, #'v'
        emit(0xE5CD3000)                          # strb r3, [sp, #0]
        branch("bat_enq")

        mark("bat_empty")
        # 异常空串回退为 "v_mm%"（0 格电池 + "--%"）
        load_u32(3, (ord("m") << 24) | (ord("m") << 16) | (ord("_") << 8) | ord("v"))
        emit(0xE58D3000)                          # str  "v_mm", [sp, #0]
        emit(arm.enc_mov_imm(3, ord("%")))
        emit(0xE5CD3004)                          # strb '%', [sp, #4]
        emit(arm.enc_mov_imm(3, 0))
        emit(0xE5CD3005)                          # strb 0,   [sp, #5]

        mark("bat_enq")
        emit(0xE1A0000D)                          # mov  r0, sp
        emit(arm.enc_mov_imm(1, assets.BAT_BOX[0]))
        emit(arm.enc_mov_imm(2, assets.BAT_BOX[1]))
        emit(arm.enc_mov_imm(3, assets.BAT_TEXT_Y))
        branch("enqueue_exp_text", link=True)

    emit(arm.enc_add_imm8(13, 13, 88))    # add  sp, sp, #88
    emit(0xE8BD81F0)                      # pop  {r4, r5, r6, r7, r8, pc}

    if char_tables_va is not None:
        # 内部短辅助：copy_trunc(r0=src, r1=dst, r2=max_len) -> 零结尾截断拷贝
        mark("copy_trunc")
        emit(arm.enc_cmp_imm8(2, 0))
        branch("ct_term", cond=0)
        mark("ct_loop")
        emit(0xE4D03001)                  # ldrb r3, [r0], #1
        emit(arm.enc_cmp_imm8(3, 0))
        branch("ct_term", cond=0)
        emit(0xE4C13001)                  # strb r3, [r1], #1
        emit(0xE2522001)                  # subs r2, r2, #1
        branch("ct_loop", cond=1)
        mark("ct_term")
        emit(arm.enc_mov_imm(3, 0))
        emit(0xE5C13000)                  # strb r3, [r1]
        emit(0xE12FFF1E)                  # bx   lr

        # 内部核心子函数：enqueue_exp_text(r0=ascii, r1=box_x, r2=box_w, r3=y)
        # 严格镜像原厂 0x0265BF90 写双缓冲 0x0251E4B4 (curr[count] @ +0xB80, stride 0x5C)
        mark("enqueue_exp_text")
        emit(0xE92D47F0)                  # push {r4, r5, r6, r7, r8, r9, r10, lr} (32 B 对齐)
        emit(0xE1A04000)                  # mov  r4, r0  ; ascii_ptr
        emit(0xE1A05001)                  # mov  r5, r1  ; box_x
        emit(0xE1A06002)                  # mov  r6, r2  ; box_w
        emit(0xE1A07003)                  # mov  r7, r3  ; y
        load_u32(8, DOTLCD_DOUBLE_BUF_VA)
        emit(0xE5D89001)                  # ldrb r9, [r8, #1] ; count
        emit(arm.enc_cmp_imm8(9, 0x1F))
        branch("eq_ret", cond=8)          # bhi  eq_ret (队列已满 32 保护)
        emit(arm.enc_mov_imm(0, 0x5C))
        emit(0xE0010099)                  # mul  r1, r9, r0   ; count * 0x5C
        emit(0xE088A001)                  # add  r10, r8, r1
        emit(arm.enc_movw(0, 0xB80))
        emit(0xE08AA000)                  # add  r10, r10, r0 ; r10 = slot_ptr = 0x0251F034 + count*0x5C

        # 清零整个槽位 [r10+0x04 .. r10+0x5F] (23 x u32 = 92 B)
        emit(arm.enc_add_imm8(0, 10, 4))
        emit(arm.enc_mov_imm(1, 0))
        emit(arm.enc_mov_imm(2, 23))
        mark("eq_clr")
        emit(0xE4801004)                  # str  r1, [r0], #4
        emit(0xE2522001)                  # subs r2, r2, #1
        branch("eq_clr", cond=1)

        # 遍历 ASCII 串（最多 12 字符），映射 glyph_id、累计总宽并同步写入 +0x40 差分串
        load_u32(0, char_tables_va)       # r0 = char_tables (0..127 gid_off, 128..255 width)
        emit(arm.enc_mov_imm(1, 0))       # r1 = total_w
        emit(arm.enc_mov_imm(2, 0))       # r2 = idx
        emit(arm.enc_movw(12, first_exposure_glyph(film_count)))
        mark("eq_loop")
        emit(0xE7D43002)                  # ldrb r3, [r4, r2]
        emit(arm.enc_cmp_imm8(3, 0))
        branch("eq_loop_done", cond=0)
        emit(arm.enc_cmp_imm8(3, 0x7F))
        emit(0x83A03020)                  # movhi r3, #0x20 (非 ASCII 安全回退空格)
        emit(arm.enc_add_imm8(14, 10, 0x40))  # add lr, r10, #0x40
        emit(0xE7CE3002)                  # strb r3, [lr, r2] ; 写差分 ASCII 串
        emit(0xE7D0E003)                  # ldrb lr, [r0, r3] ; gid_off
        emit(0xE08CE00E)                  # add  lr, ip, lr   ; glyph_id = FIRST_EXP_GLYPH + gid_off
        emit(arm.enc_add_imm8(3, 3, 128)) # r3 += 128 -> width 表偏移
        emit(0xE7D03003)                  # ldrb r3, [r0, r3] ; char_w
        emit(0xE0811003)                  # add  r1, r1, r3   ; total_w += char_w
        emit(arm.enc_add_imm8(3, 10, 0x0C))   # add r3, r10, #0x0C
        emit(0xE783E102)                  # str  lr, [r3, r2, lsl #2] ; 写 u32 glyph_id
        emit(arm.enc_add_imm8(2, 2, 1))
        emit(arm.enc_cmp_imm8(2, 12))
        branch("eq_loop", cond=3)         # blo  eq_loop
        mark("eq_loop_done")

        # 水平居中：若 total_w < box_w 则 x = box_x + ((box_w - total_w) >> 1)
        emit(0xE1510006)                  # cmp   r1, r6
        emit(0x30462001)                  # sublo r2, r6, r1
        emit(0x308550A2)                  # addlo r5, r5, r2, lsr #1
        emit(0xE1CA50B8)                  # strh  r5, [r10, #8]  ; x
        emit(0xE1CA70BA)                  # strh  r7, [r10, #10] ; y
        emit(arm.enc_add_imm8(9, 9, 1))
        emit(0xE5C89001)                  # strb  r9, [r8, #1]   ; count++
        mark("eq_ret")
        emit(0xE8BD87F0)                  # pop   {r4, r5, r6, r7, r8, r9, r10, pc}

    for idx, target, cond, link in fixups:
        dst = labels[target] if isinstance(target, str) else target
        words[idx] = arm.enc_b(stub_va + idx * 4, dst, cond=cond, link=link)

    return struct.pack(f"<{len(words)}I", *words), [
        (DISPATCH_CALL_VA, DISPATCH_ORIG_WORD, arm.enc_b(DISPATCH_CALL_VA, labels["entry"], link=True),
         "Classic DotLCD S3 vintage+exposure dispatch hook")
    ]
