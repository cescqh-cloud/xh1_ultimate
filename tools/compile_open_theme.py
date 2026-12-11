"""把 PNG/PBM 源图编译为 X-H1 Classic Shoulder Display 的 .xh1theme v1 包。"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import classic_lcd_assets as assets
from tools.open_theme_format import (
    CANVAS_BYTES,
    ThemeFormatError,
    crc32,
    load_theme,
    make_manifest,
    pack_theme,
    parse_theme,
)


def _source_manifest(source: dict, source_dir: Path) -> tuple:
    source = dict(source)
    source.pop("format", None)
    source.pop("version", None)
    name = source.pop("name")
    source.pop("firmware", None)
    source.pop("canvas", None)
    source.pop("fallback", None)
    options = source.pop("options", {})
    resources_raw = source.pop("resources")
    if source:
        raise ThemeFormatError(f"源描述含未知字段: {', '.join(sorted(source))}")
    resources = []
    for item in resources_raw:
        item = dict(item)
        src = Path(item.pop("file"))
        image_path = src if src.is_absolute() else source_dir / src
        bitmap = assets.import_image_to_1bpp(
            Path(image_path),
            threshold=int(item.pop("threshold", 128)),
            invert=bool(item.pop("invert", False)),
        )
        if len(bitmap) != CANVAS_BYTES:
            raise ThemeFormatError(f"{src} 转换结果不是 2048 B")
        item["crc32"] = f"{crc32(bitmap):08x}"
        item["sha256"] = hashlib.sha256(bitmap).hexdigest()
        resources.append((item, bitmap))
    manifest = make_manifest(
        name=name,
        resources=[item for item, _ in resources],
        profiles=list(options.get("firmware_profiles", [20, 22])),
        exposure_bar=bool(options.get("exposure_bar", True)),
        exposure_rect=options.get("exposure_rect"),
    )
    return manifest, [bitmap for _, bitmap in resources]


def cmd_build(args: argparse.Namespace) -> int:
    source_path = args.source.resolve()
    source = json.loads(source_path.read_text(encoding="utf-8"))
    manifest, bitmaps = _source_manifest(source, source_path.parent)
    package = pack_theme(manifest, bitmaps)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_bytes(package)
    if args.preview:
        from PIL import Image, ImageDraw

        images = [assets.bitmap_1bpp_to_pil(b, 128, 128, invert=args.invert) for b in bitmaps]
        scale = args.scale
        sheet = Image.new("RGB", (128 * scale * len(images), 128 * scale + 22), (28, 30, 34))
        draw = ImageDraw.Draw(sheet)
        for idx, img in enumerate(images):
            res = manifest.resources[idx]
            ox = idx * 128 * scale
            sheet.paste(img.resize((128 * scale, 128 * scale), Image.NEAREST), (ox, 22))
            draw.text((ox + 4, 4), f"M{res.mode_id:02d} id={res.id}", fill=(230, 235, 240))
        args.preview.parent.mkdir(parents=True, exist_ok=True)
        sheet.save(args.preview)
    if args.manifest:
        args.manifest.parent.mkdir(parents=True, exist_ok=True)
        args.manifest.write_text(json.dumps(manifest.to_dict(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    digest = hashlib.sha256(package).hexdigest()
    print(f"Built {args.out} ({len(package)} B), SHA-256={digest}")
    return 0


def cmd_lint(args: argparse.Namespace) -> int:
    theme = load_theme(args.package)
    print(f"OK {args.package}: {len(theme.manifest.resources)} resources, {len(theme.bitmaps)} bitmaps")
    return 0


def cmd_inspect(args: argparse.Namespace) -> int:
    theme = load_theme(args.package)
    data = {
        "package_sha256": hashlib.sha256(args.package.read_bytes()).hexdigest(),
        "manifest": theme.manifest.to_dict(),
        "resources": [
            {
                "id": r.id,
                "mode_id": r.mode_id,
                "crc32": r.crc32,
                "sha256": r.sha256,
                "bytes": len(b),
                "exposure_nonzero": sum(
                    bin(b[y * 16 + (x >> 3)] >> (7 - (x & 7)) & 1).count("1")
                    for y in range(84, 115)
                    for x in range(128)
                ),
            }
            for r, b in zip(theme.manifest.resources, theme.bitmaps)
        ],
    }
    print(json.dumps(data, indent=2, ensure_ascii=False))
    return 0


def cmd_preview(args: argparse.Namespace) -> int:
    theme = load_theme(args.package)
    from PIL import Image, ImageDraw

    images = [assets.bitmap_1bpp_to_pil(b, 128, 128, invert=args.invert) for b in theme.bitmaps]
    scale = args.scale
    sheet = Image.new("RGB", (128 * scale * len(images), 128 * scale + 22), (28, 30, 34))
    draw = ImageDraw.Draw(sheet)
    for idx, img in enumerate(images):
        res = theme.manifest.resources[idx]
        ox = idx * 128 * scale
        sheet.paste(img.resize((128 * scale, 128 * scale), Image.NEAREST), (ox, 22))
        draw.text((ox + 4, 4), f"M{res.mode_id:02d} id={res.id}", fill=(230, 235, 240))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(args.out)
    print(f"Exported {args.out}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="command", required=True)

    build = sub.add_parser("build", help="从 JSON 源描述 + PNG/PBM 生成 .xh1theme")
    build.add_argument("--source", type=Path, required=True)
    build.add_argument("--out", type=Path, required=True)
    build.add_argument("--preview", type=Path)
    build.add_argument("--manifest", type=Path)
    build.add_argument("--scale", type=int, default=3)
    build.add_argument("--invert", action="store_true")
    build.set_defaults(func=cmd_build)

    lint = sub.add_parser("lint", help="严格校验主题包")
    lint.add_argument("--package", type=Path, required=True)
    lint.set_defaults(func=cmd_lint)

    inspect = sub.add_parser("inspect", help="输出可读元数据")
    inspect.add_argument("--package", type=Path, required=True)
    inspect.set_defaults(func=cmd_inspect)

    preview = sub.add_parser("preview", help="导出预览 PNG")
    preview.add_argument("--package", type=Path, required=True)
    preview.add_argument("--out", type=Path, required=True)
    preview.add_argument("--scale", type=int, default=3)
    preview.add_argument("--invert", action="store_true")
    preview.set_defaults(func=cmd_preview)

    args = ap.parse_args(argv)
    try:
        return args.func(args)
    except ThemeFormatError as exc:
        print(f"主题格式错误: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
