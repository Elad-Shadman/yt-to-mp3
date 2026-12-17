"""Generate assets/app.ico and assets/app.png (needs Pillow).

The logo is a play button that turns into a sound wave: video in, audio out.
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

SIZE = 1024
SS = 2  # supersampling factor for smooth edges
ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"

TOP_LEFT = (244, 63, 94)  # rose
BOTTOM_RIGHT = (109, 40, 217)  # violet
SHADOW = (40, 0, 60, 90)
WHITE = (255, 255, 255, 255)


def _lerp(a: tuple[int, ...], b: tuple[int, ...], t: float) -> tuple[int, ...]:
    return tuple(int(round(x + (y - x) * t)) for x, y in zip(a, b))


def _diagonal_gradient(size: int) -> Image.Image:
    small = 256
    img = Image.new("RGB", (small, small))
    px = img.load()
    for y in range(small):
        for x in range(small):
            px[x, y] = _lerp(TOP_LEFT, BOTTOM_RIGHT, (x + y) / (2 * (small - 1)))
    return img.resize((size, size), Image.Resampling.BICUBIC)


def _draw_glyph(draw: ImageDraw.ImageDraw, s: float, color: tuple[int, ...]) -> None:
    """Rounded play triangle on the left, waveform bars on the right."""

    def p(v: float) -> int:
        return int(round(v * s))

    # Play triangle, drawn as a thick-outlined polygon for rounded corners.
    tri = [(p(215), p(330)), (p(215), p(694)), (p(500), p(512))]
    draw.polygon(tri, fill=color)
    draw.line(tri + [tri[0]], fill=color, width=p(64), joint="curve")
    for x, y in tri:
        r = p(32)
        draw.ellipse((x - r, y - r, x + r, y + r), fill=color)

    # Sound-wave bars, tallest near the triangle's tip, fading out.
    centre = 512
    bar_w = 58
    gap = 34
    heights = (300, 470, 340, 210)
    x = 560
    for h in heights:
        draw.rounded_rectangle(
            (p(x), p(centre - h / 2), p(x + bar_w), p(centre + h / 2)),
            radius=p(bar_w / 2),
            fill=color,
        )
        x += bar_w + gap


def make_icon() -> Image.Image:
    big = SIZE * SS
    inset, radius = 40 * SS, 230 * SS

    mask = Image.new("L", (big, big), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        (inset, inset, big - inset, big - inset), radius=radius, fill=255
    )
    icon = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    icon.paste(_diagonal_gradient(big), (0, 0), mask)

    # Soft highlight across the top.
    gloss = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    ImageDraw.Draw(gloss).ellipse(
        (-300 * SS, -700 * SS, 1324 * SS, 430 * SS), fill=(255, 255, 255, 34)
    )
    gloss.putalpha(Image.composite(gloss.getchannel("A"), Image.new("L", (big, big), 0), mask))
    icon = Image.alpha_composite(icon, gloss)

    # Drop shadow, then the white glyph.
    shadow = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    _draw_glyph(ImageDraw.Draw(shadow), SS, SHADOW)
    shadow = shadow.transform(
        shadow.size, Image.Transform.AFFINE, (1, 0, 0, 0, 1, -14 * SS)
    ).filter(ImageFilter.GaussianBlur(16 * SS))
    shadow.putalpha(Image.composite(shadow.getchannel("A"), Image.new("L", (big, big), 0), mask))
    icon = Image.alpha_composite(icon, shadow)

    glyph = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    _draw_glyph(ImageDraw.Draw(glyph), SS, WHITE)
    icon = Image.alpha_composite(icon, glyph)

    return icon.resize((SIZE, SIZE), Image.Resampling.LANCZOS)


def main() -> None:
    ASSETS.mkdir(exist_ok=True)
    icon = make_icon()
    icon.resize((256, 256), Image.Resampling.LANCZOS).save(ASSETS / "app.png")
    icon.save(
        ASSETS / "app.ico",
        format="ICO",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )
    print(f"Wrote {ASSETS / 'app.ico'} and {ASSETS / 'app.png'}")


if __name__ == "__main__":
    main()
