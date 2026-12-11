"""X-H1 Classic Shoulder Display 开放主题包 v1（.xh1theme）读写与严格校验。

包格式为确定性 ZIP：STORED、固定时间戳、固定条目顺序。固件仓库是格式权威来源，
Link Display Studio 与本模块使用同一套 manifest/摘要规则。
"""
from __future__ import annotations

import hashlib
import io
import json
import re
import struct
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

FORMAT_NAME = "xh1-open-theme"
FORMAT_VERSION = 1
CANVAS_WIDTH = 128
CANVAS_HEIGHT = 128
CANVAS_BYTES = 2048
MAX_RESOURCES = 22
ZIP_TIMESTAMP = (2026, 1, 1, 0, 0, 0)
MANIFEST_NAME = "manifest.json"
CHECKSUM_NAME = "SHA256SUMS.txt"
SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
PROFILE_VALUES = (20, 22)
KIND_VALUES = ("film_bitmap", "logo_baked", "signature_baked", "pixel_art")
FALLBACK_DISABLED = "stock"
FALLBACK_UNMAPPED = "builtin_vintage"


class ThemeFormatError(ValueError):
    """主题包或源描述不合法。"""


def crc32(data: bytes) -> int:
    return zipfile.crc32(data) & 0xFFFFFFFF


def _canonical_json(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _read_json(raw: bytes) -> dict:
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ThemeFormatError(f"manifest 不是合法 UTF-8 JSON: {exc}") from exc
    if not isinstance(value, dict):
        raise ThemeFormatError("manifest 顶层必须是对象")
    return value


def _expect_keys(obj: dict, required: set[str], optional: set[str] | None = None, where: str = "对象") -> None:
    optional = optional or set()
    missing = required - set(obj)
    unknown = set(obj) - required - optional
    if missing:
        raise ThemeFormatError(f"{where} 缺少字段: {', '.join(sorted(missing))}")
    if unknown:
        raise ThemeFormatError(f"{where} 含未知字段: {', '.join(sorted(unknown))}")


def _validate_profile_mask(value: Any, where: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 1 or value > 3:
        raise ThemeFormatError(f"{where} 必须是 1..3 的 profile mask")
    return value


def _validate_exposure_rect(value: Any) -> tuple[int, int, int, int]:
    if not isinstance(value, list) or len(value) != 4:
        raise ThemeFormatError("options.exposure_rect 必须是 [x, y, w, h]")
    if not all(isinstance(v, int) and not isinstance(v, bool) for v in value):
        raise ThemeFormatError("options.exposure_rect 必须为整数")
    x, y, w, h = value
    if x < 0 or y < 0 or w < 0 or h < 0 or x + w > CANVAS_WIDTH or y + h > CANVAS_HEIGHT:
        raise ThemeFormatError("options.exposure_rect 越出 128×128 画布")
    return x, y, w, h


def _exposure_bits(bitmap: bytes, rect: tuple[int, int, int, int]) -> bool:
    x, y, w, h = rect
    for py in range(y, y + h):
        row = py * (CANVAS_WIDTH // 8)
        for px in range(x, x + w):
            if (bitmap[row + (px >> 3)] >> (7 - (px & 7))) & 1:
                return True
    return False


@dataclass(frozen=True)
class ThemeResource:
    id: int
    kind: str
    mode_id: int | None
    film_count_mask: int
    file: str
    raw_size: int
    crc32: str
    sha256: str

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "kind": self.kind,
            "mode_id": self.mode_id,
            "film_count_mask": self.film_count_mask,
            "file": self.file,
            "raw_size": self.raw_size,
            "crc32": self.crc32,
            "sha256": self.sha256,
        }


@dataclass(frozen=True)
class ThemeManifest:
    name: str
    firmware_model: str
    firmware_version: str
    profiles: tuple[int, ...]
    width: int
    height: int
    bit_depth: int
    msb_first: bool
    exposure_bar: bool
    exposure_rect: tuple[int, int, int, int]
    resources: tuple[ThemeResource, ...]

    @property
    def checksum_names(self) -> list[str]:
        return [r.file for r in self.resources]

    def to_dict(self) -> dict:
        return {
            "format": FORMAT_NAME,
            "version": FORMAT_VERSION,
            "name": self.name,
            "firmware": {
                "model": self.firmware_model,
                "version": self.firmware_version,
                "profiles": list(self.profiles),
            },
            "canvas": {
                "width": self.width,
                "height": self.height,
                "bit_depth": self.bit_depth,
                "msb_first": self.msb_first,
            },
            "options": {
                "exposure_bar": self.exposure_bar,
                "exposure_rect": list(self.exposure_rect),
            },
            "fallback": {
                "disabled": FALLBACK_DISABLED,
                "unmapped_mode": FALLBACK_UNMAPPED,
            },
            "resources": [r.to_dict() for r in self.resources],
        }


@dataclass(frozen=True)
class ThemePackage:
    manifest: ThemeManifest
    bitmaps: tuple[bytes, ...]
    raw_manifest: bytes


def validate_manifest_dict(value: dict) -> ThemeManifest:
    _expect_keys(value, {"format", "version", "name", "firmware", "canvas", "options", "fallback", "resources"}, where="manifest")
    if value["format"] != FORMAT_NAME or value["version"] != FORMAT_VERSION:
        raise ThemeFormatError(f"仅支持 {FORMAT_NAME} v{FORMAT_VERSION}")
    name = value["name"]
    if not isinstance(name, str) or not SAFE_NAME_RE.fullmatch(name):
        raise ThemeFormatError("name 必须使用安全文件名字符，长度 1..64")

    fw = value["firmware"]
    if not isinstance(fw, dict):
        raise ThemeFormatError("firmware 必须是对象")
    _expect_keys(fw, {"model", "version", "profiles"}, where="firmware")
    if fw["model"] != "X-H1" or fw["version"] != "2.15":
        raise ThemeFormatError("主题仅适用于 X-H1 固件 2.15")
    profiles = fw["profiles"]
    if not isinstance(profiles, list) or not profiles or any(p not in PROFILE_VALUES for p in profiles):
        raise ThemeFormatError("firmware.profiles 必须是 [20, 22] 的非空子集")
    if len(set(profiles)) != len(profiles):
        raise ThemeFormatError("firmware.profiles 含重复值")

    canvas = value["canvas"]
    if not isinstance(canvas, dict):
        raise ThemeFormatError("canvas 必须是对象")
    _expect_keys(canvas, {"width", "height", "bit_depth", "msb_first"}, where="canvas")
    if (
        canvas["width"] != CANVAS_WIDTH
        or canvas["height"] != CANVAS_HEIGHT
        or canvas["bit_depth"] != 1
        or canvas["msb_first"] is not True
    ):
        raise ThemeFormatError("v1 画布必须为 128×128、1bpp、MSB-first")

    options = value["options"]
    if not isinstance(options, dict):
        raise ThemeFormatError("options 必须是对象")
    _expect_keys(options, {"exposure_bar", "exposure_rect"}, where="options")
    if not isinstance(options["exposure_bar"], bool):
        raise ThemeFormatError("options.exposure_bar 必须为布尔值")
    exposure_rect = _validate_exposure_rect(value["options"]["exposure_rect"])

    fallback = value["fallback"]
    if not isinstance(fallback, dict):
        raise ThemeFormatError("fallback 必须是对象")
    _expect_keys(fallback, {"disabled", "unmapped_mode"}, where="fallback")
    if fallback["disabled"] != FALLBACK_DISABLED or fallback["unmapped_mode"] != FALLBACK_UNMAPPED:
        raise ThemeFormatError("fallback 仅支持 disabled=stock / unmapped_mode=builtin_vintage")

    resources_raw = value["resources"]
    if not isinstance(resources_raw, list) or not (1 <= len(resources_raw) <= MAX_RESOURCES):
        raise ThemeFormatError(f"resources 数量必须在 1..{MAX_RESOURCES}")
    ids: set[int] = set()
    mode_profiles: set[tuple[int, int]] = set()
    resources: list[ThemeResource] = []
    for idx, item in enumerate(resources_raw):
        where = f"resources[{idx}]"
        if not isinstance(item, dict):
            raise ThemeFormatError(f"{where} 必须是对象")
        _expect_keys(item, {"id", "kind", "mode_id", "film_count_mask", "file", "raw_size", "crc32", "sha256"}, where=where)
        rid = item["id"]
        if not isinstance(rid, int) or isinstance(rid, bool) or not 1 <= rid <= MAX_RESOURCES:
            raise ThemeFormatError(f"{where}.id 必须是 1..{MAX_RESOURCES}")
        if rid in ids:
            raise ThemeFormatError(f"重复 resource id={rid}")
        ids.add(rid)
        kind = item["kind"]
        if kind not in KIND_VALUES:
            raise ThemeFormatError(f"{where}.kind 非法: {kind!r}")
        mode_id = item["mode_id"]
        if mode_id is not None and (not isinstance(mode_id, int) or isinstance(mode_id, bool) or not 0 <= mode_id <= 24):
            raise ThemeFormatError(f"{where}.mode_id 必须是 0..24 或 null")
        mask = _validate_profile_mask(item["film_count_mask"], f"{where}.film_count_mask")
        if mask & ~0b11:
            raise ThemeFormatError(f"{where}.film_count_mask 只支持 bit0/bit1")
        file_name = item["file"]
        expected = f"resources/{rid}.bin"
        if file_name != expected:
            raise ThemeFormatError(f"{where}.file 必须为 {expected}")
        if item["raw_size"] != CANVAS_BYTES:
            raise ThemeFormatError(f"{where}.raw_size 必须为 {CANVAS_BYTES}")
        for digest_key in ("crc32", "sha256"):
            digest = item[digest_key]
            length = 8 if digest_key == "crc32" else 64
            if not isinstance(digest, str) or len(digest) != length or any(c not in "0123456789abcdef" for c in digest):
                raise ThemeFormatError(f"{where}.{digest_key} 格式错误")
        for profile_bit, profile in enumerate(PROFILE_VALUES):
            if mask & (1 << profile_bit) and (mode_id is None or profile not in profiles):
                raise ThemeFormatError(f"{where} 指向未声明的 {profile} 档固件")
        key = (mode_id, mask)
        if mode_id is not None and key in mode_profiles:
            raise ThemeFormatError(f"mode_id={mode_id} 在同一 profile 组合中重复")
        if mode_id is not None:
            mode_profiles.add(key)
        resources.append(ThemeResource(
            id=rid,
            kind=kind,
            mode_id=mode_id,
            film_count_mask=mask,
            file=file_name,
            raw_size=item["raw_size"],
            crc32=item["crc32"],
            sha256=item["sha256"],
        ))

    return ThemeManifest(
        name=name,
        firmware_model=fw["model"],
        firmware_version=fw["version"],
        profiles=tuple(profiles),
        width=canvas["width"],
        height=canvas["height"],
        bit_depth=canvas["bit_depth"],
        msb_first=canvas["msb_first"],
        exposure_bar=options["exposure_bar"],
        exposure_rect=exposure_rect,
        resources=tuple(resources),
    )


def make_manifest(
    *,
    name: str,
    resources: list[dict],
    profiles: list[int] | None = None,
    exposure_bar: bool = True,
    exposure_rect: list[int] | None = None,
) -> ThemeManifest:
    """构造并校验源描述 manifest；resources 中 file 字段可省略，由 resource id 推导。"""
    profiles = profiles or [20, 22]
    exposure_rect = exposure_rect or [0, 84, 128, 31]
    prepared = []
    for item in resources:
        item = dict(item)
        item.setdefault("file", f"resources/{item['id']}.bin")
        item.setdefault("kind", "film_bitmap")
        item.setdefault("film_count_mask", 3)
        item.setdefault("raw_size", CANVAS_BYTES)
        prepared.append(item)
    raw = {
        "format": FORMAT_NAME,
        "version": FORMAT_VERSION,
        "name": name,
        "firmware": {"model": "X-H1", "version": "2.15", "profiles": profiles},
        "canvas": {"width": CANVAS_WIDTH, "height": CANVAS_HEIGHT, "bit_depth": 1, "msb_first": True},
        "options": {"exposure_bar": exposure_bar, "exposure_rect": exposure_rect},
        "fallback": {"disabled": FALLBACK_DISABLED, "unmapped_mode": FALLBACK_UNMAPPED},
        "resources": prepared,
    }
    return validate_manifest_dict(raw)


def pack_theme(manifest: ThemeManifest, bitmaps: list[bytes]) -> bytes:
    if len(bitmaps) != len(manifest.resources):
        raise ThemeFormatError("位图数量与 resources 数量不一致")
    checksums: dict[str, str] = {}
    manifest_bytes = _canonical_json(manifest.to_dict())
    if manifest.width != CANVAS_WIDTH or manifest.height != CANVAS_HEIGHT:
        raise ThemeFormatError(f"v1 画布必须为 {CANVAS_WIDTH}×{CANVAS_HEIGHT}")
    checksums[MANIFEST_NAME] = hashlib.sha256(manifest_bytes).hexdigest()
    for resource, bitmap in zip(manifest.resources, bitmaps):
        if len(bitmap) != CANVAS_BYTES:
            raise ThemeFormatError(f"resource {resource.id} 位图大小必须为 {CANVAS_BYTES} B")
        if f"{crc32(bitmap):08x}" != resource.crc32:
            raise ThemeFormatError(f"resource {resource.id} CRC32 与 manifest 不一致")
        digest = hashlib.sha256(bitmap).hexdigest()
        if digest != resource.sha256:
            raise ThemeFormatError(f"resource {resource.id} SHA-256 与 manifest 不一致")
        if manifest.exposure_bar and _exposure_bits(bitmap, manifest.exposure_rect):
            raise ThemeFormatError(f"resource {resource.id} 在曝光叠层保留区内含前景像素")
        checksums[resource.file] = digest

    sums = "".join(f"{digest}  {name}\n" for name, digest in checksums.items()).encode("ascii")
    entries: list[tuple[str, bytes]] = [(MANIFEST_NAME, manifest_bytes)]
    entries.extend((r.file, bmp) for r, bmp in zip(manifest.resources, bitmaps))
    entries.append((CHECKSUM_NAME, sums))

    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_STORED) as zf:
        for name, payload in entries:
            info = zipfile.ZipInfo(name, date_time=ZIP_TIMESTAMP)
            info.compress_type = zipfile.ZIP_STORED
            info.external_attr = 0o644 << 16
            zf.writestr(info, payload)
    return out.getvalue()


def parse_theme(data: bytes) -> ThemePackage:
    try:
        with zipfile.ZipFile(io.BytesIO(data), "r") as zf:
            infos = zf.infolist()
            names = [info.filename for info in infos]
            if not names or names[0] != MANIFEST_NAME or names[-1] != CHECKSUM_NAME:
                raise ThemeFormatError("ZIP 条目顺序必须为 manifest.json ... SHA256SUMS.txt")
            if len(names) != len(set(names)):
                raise ThemeFormatError("ZIP 含重复文件名")
            for info in infos:
                if info.compress_type != zipfile.ZIP_STORED:
                    raise ThemeFormatError("ZIP 条目必须为 STORED")
                name = info.filename
                if name.startswith("/") or "\\" in name or ".." in name.split("/") or name not in (MANIFEST_NAME, CHECKSUM_NAME) and not re.fullmatch(r"resources/\d+\.bin", name):
                    raise ThemeFormatError(f"非法 ZIP 条目名: {name}")
            manifest_raw = zf.read(MANIFEST_NAME)
            manifest = validate_manifest_dict(_read_json(manifest_raw))
            expected_names = [MANIFEST_NAME] + [r.file for r in manifest.resources]
            if names[:1 + len(manifest.resources)] != expected_names:
                raise ThemeFormatError("ZIP 条目列表与 manifest.resources 不一致")
            sums_raw = zf.read(CHECKSUM_NAME)
            try:
                lines = sums_raw.decode("ascii").splitlines()
            except UnicodeDecodeError as exc:
                raise ThemeFormatError("SHA256SUMS.txt 不是 ASCII") from exc
            sums: dict[str, str] = {}
            for line in lines:
                digest, sep, name = line.partition("  ")
                if not sep or not re.fullmatch(r"[0-9a-f]{64}", digest):
                    raise ThemeFormatError("SHA256SUMS.txt 行格式错误")
                sums[name] = digest
            expected_sums = set(expected_names)
            if set(sums) != expected_sums:
                raise ThemeFormatError("SHA256SUMS.txt 条目集合不匹配")
            if sums[MANIFEST_NAME] != hashlib.sha256(manifest_raw).hexdigest():
                raise ThemeFormatError("manifest.json SHA-256 不匹配")
            bitmaps = []
            for resource in manifest.resources:
                bitmap = zf.read(resource.file)
                if len(bitmap) != CANVAS_BYTES:
                    raise ThemeFormatError(f"resource {resource.id} 位图大小错误")
                if f"{crc32(bitmap):08x}" != resource.crc32:
                    raise ThemeFormatError(f"resource {resource.id} ZIP CRC32 不匹配")
                digest = hashlib.sha256(bitmap).hexdigest()
                if digest != resource.sha256 or sums[resource.file] != digest:
                    raise ThemeFormatError(f"resource {resource.id} SHA-256 不匹配")
                if manifest.exposure_bar and _exposure_bits(bitmap, manifest.exposure_rect):
                    raise ThemeFormatError(f"resource {resource.id} 在曝光保留区内含前景像素")
                bitmaps.append(bitmap)
    except (zipfile.BadZipFile, KeyError) as exc:
        raise ThemeFormatError(f"非法 .xh1theme ZIP: {exc}") from exc
    return ThemePackage(manifest=manifest, bitmaps=tuple(bitmaps), raw_manifest=manifest_raw)


def load_theme(path: str | Path) -> ThemePackage:
    return parse_theme(Path(path).read_bytes())
