#!/usr/bin/env python3
"""Generate the Centor brand mark and every site icon from code.

Produces:
  assets/images/logo.png    transparent round badge (header / footer / og:image)
  icon-96.png, icon-192.png round badge, transparent corners
  apple-touch-icon.png      opaque 180x180 tile for iOS home screen
  favicon.ico               multi-size icon

Run: python3 scripts/make_icons.py
"""
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "assets" / "images"
GREEN = (30, 107, 79, 255)      # --color-primary
GREEN_DARK = (20, 78, 57, 255)  # --color-primary-dark
WHITE = (255, 255, 255, 255)

BASE = 1024                      # draw once at high resolution, then downscale


def draw_badge(size=BASE, background=None):
    """Round green badge with a white paper-cup glyph."""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    if background:
        d.rectangle([0, 0, size, size], fill=background)

    pad = size * 0.03
    d.ellipse([pad, pad, size - pad, size - pad], fill=GREEN)
    # subtle inner ring
    ring = size * 0.055
    d.ellipse([ring, ring, size - ring, size - ring],
              outline=(255, 255, 255, 46), width=max(2, int(size * 0.012)))

    s = size / 1024.0

    # cup body (trapezoid)
    body = [(350 * s, 470 * s), (674 * s, 470 * s),
            (628 * s, 790 * s), (396 * s, 790 * s)]
    d.polygon(body, fill=WHITE)
    # lid
    d.rounded_rectangle([318 * s, 404 * s, 706 * s, 472 * s],
                        radius=22 * s, fill=WHITE)
    # lid rim
    d.rounded_rectangle([300 * s, 386 * s, 724 * s, 420 * s],
                        radius=16 * s, fill=GREEN_DARK)
    # straw
    d.line([(560 * s, 386 * s), (636 * s, 268 * s)],
           fill=WHITE, width=int(24 * s))
    # cup seam
    d.line([(512 * s, 500 * s), (512 * s, 766 * s)],
           fill=(30, 107, 79, 90), width=int(8 * s))
    return img


def main():
    OUT.mkdir(parents=True, exist_ok=True)

    badge = draw_badge()
    logo = badge.resize((512, 512), Image.LANCZOS)
    logo.save(OUT / "logo.png", format="PNG", optimize=True)
    print("logo.png 512x512")

    for size in (96, 192):
        badge.resize((size, size), Image.LANCZOS).save(
            ROOT / f"icon-{size}.png", format="PNG", optimize=True)
        print(f"icon-{size}.png")

    touch = draw_badge(background=GREEN).resize((180, 180), Image.LANCZOS)
    touch.convert("RGB").save(ROOT / "apple-touch-icon.png", format="PNG", optimize=True)
    print("apple-touch-icon.png 180x180")

    ico = badge.resize((256, 256), Image.LANCZOS)
    ico.save(ROOT / "favicon.ico", format="ICO",
             sizes=[(16, 16), (32, 32), (48, 48), (64, 64)])
    print("favicon.ico")


if __name__ == "__main__":
    main()
