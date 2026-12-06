"""Native C1-C7 defaults and the shared custom-setting copy hooks."""

from __future__ import annotations

import struct
from collections.abc import Mapping

import patch_xh1_film_suite as arm


DEFAULTS_VA = 0x010A2AEC
PROFILE_STRIDE = 0x100
PROFILE_MAIN_OFF = 0xF24
NAME_OFF = 0x79
NAME_BYTES = 26
CCE_OFF = 0x94
CFXB_OFF = 0x95
CURRENT_PROFILE_SIZE_VA = 0x010D1508
COPY_HOOK = 0x00C12DF4
NAME_HOOK = 0x00BCACDC

STOCK_FILM_BACKUP = {
    "PROVIA": 0, "VELVIA": 1, "ASTIA": 3, "SEPIA": 5,
    "MONO": 7, "PRO_NEG_STD": 11, "PRO_NEG_HI": 12,
    "CC": 13, "ACROS": 14, "ETERNA": 18,
}
TONE_IDS = {4: 0, 3.5: 11, 3: 1, 2.5: 12, 2: 2, 1.5: 13, 1: 3,
            0.5: 14, 0: 4, -0.5: 15, -1: 5, -1.5: 16, -2: 6}


def _number(value: object, levels: Mapping[float, int], field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value not in levels:
        raise ValueError(f"C1-C7 {field} 档位不合法: {value!r}")
    return levels[value]


def patch_defaults(
    buf: bytearray, settings: object, film_backup: Mapping[str, int],
    *, half_steps: bool,
) -> list[str]:
    if not isinstance(settings, list) or len(settings) != 7:
        raise ValueError("custom_presets 必须包含 C1-C7 共七组配置")
    allowed = {"name", "comment", "film", "white_balance", "dynamic_range",
               "highlight", "shadow", "noise_reduction", "sharpness", "grain"}
    encoded: list[tuple[bytes, dict[int, int]]] = []
    for index, entry in enumerate(settings, 1):
        if not isinstance(entry, dict) or entry.keys() - allowed:
            raise ValueError(f"C{index} 配置格式或字段不合法")
        name = entry.get("name")
        if not isinstance(name, str) or not 1 <= len(name) <= 25 or not name.strip():
            raise ValueError(f"C{index} 名称须为 1-25 个 ASCII 字符")
        if any(not 32 <= ord(char) <= 126 for char in name):
            raise ValueError(f"C{index} 名称只支持可显示的 ASCII 字符")
        film = entry.get("film")
        if not isinstance(film, str) or film not in film_backup:
            raise ValueError(f"C{index} 胶片未在当前构建中提供: {film!r}")
        wb = entry.get("white_balance", "AUTO")
        grain = entry.get("grain", "off")
        if not isinstance(wb, str) or wb not in {"AUTO", "WA", "AA"}:
            raise ValueError(f"C{index} white_balance 应为 AUTO、WA 或 AA")
        if not isinstance(grain, str) or grain not in {"off", "weak", "strong"}:
            raise ValueError(f"C{index} grain 应为 off、weak 或 strong")
        tones = []
        for key in ("highlight", "shadow"):
            value = entry.get(key, 0)
            tone = _number(value, TONE_IDS, key)
            if not half_steps:
                # Match the existing diagnostic build's truncation to integers.
                tone = {11: 1, 12: 2, 13: 3, 14: 4, 15: 4, 16: 5}.get(tone, tone)
            tones.append(tone)
        fields = {
            0x0C: {"AUTO": 0, "WA": 12, "AA": 13}[wb],
            0x26: _number(entry.get("noise_reduction", -2), {v: 4 - v for v in range(-4, 5)}, "noise_reduction"),
            0x2D: film_backup[film],
            0x30: _number(entry.get("dynamic_range", 100), {100: 1, 200: 2, 400: 3}, "dynamic_range"),
            0x34: 3,  # DR Priority off, so the selected tones remain effective.
            0x35: 0,  # Native neutral colour backup value.
            0x37: _number(entry.get("sharpness", 0), {v: 4 - v for v in range(-4, 5)}, "sharpness"),
            0x38: tones[0], 0x39: tones[1],
            0x3A: {"off": 2, "weak": 1, "strong": 0}[grain],
            CCE_OFF: 0, CFXB_OFF: 0,
        }
        encoded.append((name.encode("ascii").ljust(NAME_BYTES, b"\0"), fields))

    # Validate the entire input before changing any firmware bytes.
    for slot, (name, fields) in enumerate(encoded):
        start = DEFAULTS_VA + slot * PROFILE_STRIDE
        for offset, value in fields.items():
            buf[start + offset] = value
        buf[start + NAME_OFF:start + NAME_OFF + NAME_BYTES] = name
    return [name.rstrip(b"\0").decode("ascii") for name, _ in encoded]


def build_effect_copy_stub(start: int) -> bytes:
    words = [0xE92D408F]  # push {r0-r3, r7, lr}; keep native copy state.
    for item in (0x33, 0x39):
        words.extend([arm.enc_mov_imm(0, item), 0xE3A01000, 0xE1A02006, 0xE1A03005])
        words.append(arm.enc_b(start + len(words) * 4, 0x00C06810, link=True))
        words.extend([0xE1A01000, arm.enc_mov_imm(0, item), 0xE3A02000, 0xE1A03004])
        words.append(arm.enc_b(start + len(words) * 4, 0x00BCB2E8, link=True))
    words.extend([0xE8BD408F, 0xE58D6000])  # restore; displaced str r6, [sp].
    words.append(arm.enc_b(start + len(words) * 4, COPY_HOOK + 4))
    return struct.pack(f"<{len(words)}I", *words)


def build_default_name_stub(start: int) -> bytes:
    words = [
        arm.enc_movw(2, (DEFAULTS_VA + NAME_OFF) & 0xFFFF),
        arm.enc_movt(2, (DEFAULTS_VA + NAME_OFF) >> 16),
        0xE0821401,  # add r1, r2, r1, lsl #8 ; selected ROM name
        0xE3550019, 0x83A05019,  # cap output length at 25
        0xE3A06000, 0xE1A00004,  # terminator = 0; destination = r4
    ]
    words.append(arm.enc_b(start + len(words) * 4, 0x00BCAD10))
    return struct.pack(f"<{len(words)}I", *words)
