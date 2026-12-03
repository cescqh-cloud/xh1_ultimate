"""读取 X-H1 2.15 和 GFX 50S 4.52 的静态胶片矩阵和色调曲线。

运行 python extract_film_profiles.py 即可读取脚本所在目录的两份 DAT。
结果以 UTF-8 JSON 输出到标准输出。--output 可以指定 .json 结果文件。
"""

import argparse
import hashlib
import json
import os
import re
import struct
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Layout:
    model: str
    version: str
    filename: str
    sha256: str
    packed_segments: tuple
    calibration_dat: int
    mode_jump: int
    column_jump: int
    matrix_selector: int
    matrix_keys: int
    curve_selectors: tuple
    rgb_selectors: tuple
    curve_remap: int
    curve_bank: int
    columns: int
    key_format: str


# jump / selector / keys / bank 都使用段头声明的加载地址。
# calibration_dat 和 packed_segments 使用原始 DAT 的绝对文件偏移。
LAYOUTS = (
    Layout(
        "GFX 50S", "4.52", "GXUP0001.DAT",
        "6bbc740ec4c6fe410a24a2bba48fe5b1736cc221beb76827b838243b06cfa515",
        (0x23025C, 0x46025C), 0xC025C, 0x15F7E7C, 0xD31240,
        0x19F76FC, 0x19F6504, (0x19F60AC, 0x19F6278),
        (0x19F5FE0, 0x19F76C0), 0x19F6DC4, 0xFE8B54, 17, "I",
    ),
    Layout(
        "X-H1", "2.15", "FWUP0015.DAT",
        "98187635e5b3e8356fbd9ad91d2d9b45863f2b451d8ce04f3a418d06e99646d0",
        (0x230274, 0x4D0274), 0xC0274, 0x176179C, 0xD8E458,
        0x1BA4EF8, 0x1BA4600, (0x1BA4404, 0x1BA44CC),
        (), 0x1BA4A64, 0x10DB5A0, 16, "H",
    ),
)


def unpack_segment(data, start):
    size, packed, pages, page_size, method = struct.unpack_from("<5I", data, start)
    if (page_size, method) != (0x4000, 4) or pages != (packed + 0x3FFF) // 0x4000:
        raise ValueError("固件段压缩格式不符")
    if not 20 <= packed <= len(data) - start or size > 15 * (packed - 20):
        raise ValueError("固件段长度越界")
    stream = memoryview(data)[start + 20:start + packed]
    result = bytearray()
    pos = 0
    while pos < len(stream):
        token = stream[pos]
        pos += 1
        if token < 128:
            if token == 0 or pos + token > len(stream):
                raise ValueError("字面值长度越界")
            result.extend(stream[pos:pos + token])
            pos += token
        else:
            if pos == len(stream):
                raise ValueError("截断的重复串")
            tail = stream[pos]
            pos += 1
            distance = ((token & 127) << 4) | (tail >> 4)
            count = tail & 15
            if not 0 < distance <= len(result) or not count:
                raise ValueError("重复串范围错误")
            source = len(result) - distance
            pattern = result[source:source + min(distance, count)]
            result.extend((pattern * ((count + len(pattern) - 1) // len(pattern)))[:count])
        if len(result) > size:
            raise ValueError("解包数据超过声明长度")
    if len(result) != size or struct.unpack_from("<I", result, 28)[0] != 0xAAAAFFFF:
        raise ValueError("解包长度或段头未通过验证")
    return Segment(result)


class Segment:
    def __init__(self, data):
        self.data = data
        self.base = struct.unpack_from("<I", data, 4)[0]

    def values(self, address, fmt):
        offset = address - self.base
        if offset < 0 or offset + struct.calcsize("<" + fmt) > len(self.data):
            raise ValueError(f"地址 {address:#x} 超出解包段")
        return struct.unpack_from("<" + fmt, self.data, offset)

    def value(self, address, fmt="I"):
        return self.values(address, fmt)[0]

    def mode_at_branch(self, table, index):
        target = self.value(table + 4 * index)
        instruction = self.value(target)
        if instruction & 0xFFFFFF00 != 0xE3A03000:  # MOV R3, #imm8
            raise ValueError(f"模式分支 {target:#x} 与已核对的查表代码不符")
        return instruction & 255


def read_curve_bank(seg, address):
    records = {}
    count = seg.value(address - 8)
    for i in range(count):
        entry = address + i * 72
        curve_id = seg.value(entry)
        widths = seg.values(entry + 4, "9B")
        points = seg.values(entry + 14, "28H")
        if curve_id in records or max(points) > 16383 or max(widths) > 7:
            raise ValueError(f"曲线记录 {entry:#x} 格式异常")
        records[curve_id] = {
            "seg0_offset": hex(entry - seg.base),
            "width_exponents": widths,
            "control_points_u14": points,
        }
    return records


def read_body(folder, layout):
    raw = (folder / layout.filename).read_bytes()
    if hashlib.sha256(raw).hexdigest() != layout.sha256:
        raise ValueError(f"{layout.filename} 与已核对的 {layout.version} 镜像不同")
    data = raw.translate(bytes(range(255, -1, -1)))
    seg0, seg1 = (unpack_segment(data, offset) for offset in layout.packed_segments)
    cal = data[layout.calibration_dat:layout.calibration_dat + 0x4A000]
    if cal[0x202:0x204] != b"\x55\xaa" or layout.model.encode() not in cal[:0x200]:
        raise ValueError("调校块标记或机型不符")
    curve_bank = read_curve_bank(seg0, layout.curve_bank)
    key_size = struct.calcsize("<" + layout.key_format)

    def key_at(table, index):
        return seg1.value(table + index * key_size, layout.key_format)

    def curve_pair(column, row, remap_column):
        # SUPERIA 的普通分支按通道查两张表。其他列共用一对源曲线。
        separate_rgb = bool(layout.rgb_selectors) and column == 7
        tables = layout.rgb_selectors if separate_rgb else layout.curve_selectors
        result = []
        for table in tables:
            ids = []
            for channel in range(3):
                index = row * 3 + channel if separate_rgb else row * layout.columns + column
                group = cal[key_at(table, index)]
                curve_id = 0
                if 1 <= group <= 60:
                    curve_id = cal[key_at(layout.curve_remap, (group - 1) * 6 + remap_column)]
                if curve_id not in curve_bank:
                    raise ValueError(f"曲线组 {group} 指向缺失的曲线 {curve_id}")
                ids.append(curve_id)
            result.append(ids)
        return result

    first = seg0.data.index(b"MODE_FSIM_STD\0")
    last = seg0.data.index(b"MODE_FSIM_NUM\0", first)
    names = re.findall(rb"MODE_FSIM_[A-Za-z0-9_]+", seg0.data[first:last])
    if len(names) != layout.columns + 3 or len(set(names)) != len(names):
        raise ValueError("胶片模式名称表不完整")
    profiles = []
    for mode, raw_name in enumerate(names):
        name = raw_name.decode("ascii")
        preset = seg1.mode_at_branch(layout.mode_jump, mode - 1) if mode else 0
        if preset == 2:
            # 单色滤镜的二级分支依次选择无、黄、红、绿。
            filter_index = {"MODE_FSIM_MONO_Y_FILTER": 1, "MODE_FSIM_MONO_R_FILTER": 2,
                            "MODE_FSIM_MONO_G_FILTER": 3}.get(name, 0)
            column = layout.columns - 9 + filter_index
        else:
            column = seg0.mode_at_branch(layout.column_jump, preset)
        selector_keys = [key_at(layout.matrix_selector, row * layout.columns + column)
                         for row in range(4)]
        matrix_id = cal[selector_keys[0]]
        matrix_keys = []
        matrix = [1024, 0, 0, 0, 1024, 0, 0, 0, 1024]
        if 1 <= matrix_id <= 31:
            matrix_keys = [key_at(layout.matrix_keys, (matrix_id - 1) * 9 + i) for i in range(9)]
            matrix = [((struct.unpack_from("<H", cal, k)[0] & 8191) ^ 4096) - 4096
                      for k in matrix_keys]
        pair = curve_pair(column, 0, 0)
        profiles.append({
            "name": name, "mode_id": mode, "isp_preset": preset, "table_column": column,
            "matrix_selector_key_row0": hex(selector_keys[0]),
            "matrix_ids_by_selector_row": [cal[k] for k in selector_keys],
            "matrix_coefficient_keys_row0": [hex(k) for k in matrix_keys],
            "base_matrix_q10_row0": [matrix[i:i + 3] for i in (0, 3, 6)],
            "base_curve_ids_A_RGB": pair[0], "base_curve_ids_B_RGB": pair[1],
            "same_curve_ids_in_all_5_by_6_entries": all(
                curve_pair(column, row, c) == pair for row in range(5) for c in range(6)
            ),
        })
    return {
        "model": layout.model, "version": layout.version, "source_file": layout.filename,
        "source_sha256": layout.sha256, "calibration_dat_offset": hex(layout.calibration_dat),
        "method4_dat_offsets": [hex(o) for o in layout.packed_segments],
        "seg0_base": hex(seg0.base), "seg1_base": hex(seg1.base),
        "profiles": profiles, "curve_bank": curve_bank,
    }


def compare(bodies):
    gfx, xh1 = bodies
    g_modes = {p["name"]: p for p in gfx["profiles"]}
    x_modes = {p["name"]: p for p in xh1["profiles"]}
    g_eterna = g_modes["MODE_FSIM_ETERNA"]
    x_eterna = x_modes["MODE_FSIM_ETERNA"]
    g_superia = g_modes["MODE_FSIM_SUPERIA"]

    def difference(first, second):
        left, right = (p["base_matrix_q10_row0"] for p in (first, second))
        return [[a - b for a, b in zip(row1, row2)] for row1, row2 in zip(left, right)]

    g_curve = gfx["curve_bank"][g_eterna["base_curve_ids_A_RGB"][0]]
    x_curve = xh1["curve_bank"][x_eterna["base_curve_ids_A_RGB"][0]]
    return {
        "gfx_superia_minus_gfx_eterna_matrix_q10": difference(g_superia, g_eterna),
        "gfx_eterna_minus_xh1_eterna_matrix_q10": difference(g_eterna, x_eterna),
        "eterna_curve_points_and_widths_match": all(
            g_curve[k] == x_curve[k] for k in ("width_exponents", "control_points_u14")
        ),
        "still_curve_copy": {
            "GFX 50S": "解包 seg1 的 0x1c5ccc 函数把三组独立的 28 点写入 R/G/B 槽。",
            "X-H1": "解包 seg1 的 0x1ea600 函数把同一组 28 点复制到 R/G/B 槽。",
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", type=Path, default=Path(__file__).resolve().parent)
    parser.add_argument("--output", type=Path, help="保存 UTF-8 JSON")
    args = parser.parse_args()
    if args.output and args.output.suffix.lower() != ".json":
        parser.error("--output 需要 .json 扩展名")
    bodies = [read_body(args.folder, layout) for layout in LAYOUTS]
    result = {
        "scope": [
            "两个指定版本随 DAT 附带的调校块及静态冲图普通查表分支。模式名包括内部别名。",
            "矩阵为主选择表第 0 行的基础系数，Q10 中 1024 代表 1。选择号为 0 时采用单位矩阵。",
            "曲线号取常规 A/B 选择表第 0 行、重映射表第 0 列。分别列出两个混合端点的 R/G/B。",
            "分支内另查 5 行和 6 列是否保持相同。场景覆盖分支、白平衡、后续矩阵运算、亮度、色度和分亮度区间处理均在本数据集范围之外。",
            "每条基础曲线有 28 个控制点和 9 个区间宽度指数。调校键相对各自调校块，seg0_offset 相对解包后的段。",
        ],
        "comparison": compare(bodies),
        "bodies": bodies,
    }
    payload = (json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    if args.output:
        fd, name = tempfile.mkstemp(dir=args.output.parent)
        pending = Path(name)
        try:
            with os.fdopen(fd, "wb") as out:
                out.write(payload)
            os.replace(pending, args.output)
        finally:
            pending.unlink(missing_ok=True)
    else:
        sys.stdout.buffer.write(payload)


if __name__ == "__main__":
    main()
