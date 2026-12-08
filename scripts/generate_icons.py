"""Draw the RDK mark: electric green letters on deep navy. No league marks."""

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
ICON_DIR = ROOT / "app" / "static" / "icons"
SPLASH_DIR = ROOT / "app" / "static" / "splash"
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
NAVY = (6, 16, 28, 255)
NAVY_TOP = (12, 34, 64, 255)
GREEN = (61, 255, 143, 255)


def _gradient(size: int) -> Image.Image:
    image = Image.new("RGBA", (size, size), NAVY)
    pixels = image.load()
    for y in range(size):
        mix = y / max(size - 1, 1)
        colour = tuple(int(NAVY_TOP[i] * (1 - mix) + NAVY[i] * mix) for i in range(3)) + (255,)
        for x in range(size):
            pixels[x, y] = colour
    return image


def _draw_mark(image: Image.Image, *, inset: float) -> None:
    size = image.width
    draw = ImageDraw.Draw(image)
    pad = int(size * inset)
    radius = int(size * 0.08)
    draw.rounded_rectangle((pad, pad, size - pad, size - pad), radius=radius, outline=GREEN, width=max(2, size // 48))
    if size < 48:
        font = ImageFont.truetype(FONT, int(size * 0.62))
        letters = "R"
    else:
        font = ImageFont.truetype(FONT, int(size * 0.2))
        letters = "RDK"
    widths = []
    for letter in letters:
        box = draw.textbbox((0, 0), letter, font=font)
        widths.append(box[2] - box[0])
    gap = int(size * 0.02)
    total = sum(widths) + gap * (len(letters) - 1)
    x = (size - total) / 2
    box = draw.textbbox((0, 0), letters, font=font)
    height = box[3] - box[1]
    y = (size - height) / 2 - box[1] * 0.15
    for letter, width in zip(letters, widths):
        draw.text((x, y), letter, font=font, fill=GREEN)
        x += width + gap
    bar_w = int(total * 0.72)
    bar_h = max(2, size // 48)
    draw.rounded_rectangle(
        ((size - bar_w) / 2, y + height + size * 0.03, (size + bar_w) / 2, y + height + size * 0.03 + bar_h),
        radius=bar_h,
        fill=GREEN,
    )


def icon(size: int, path: Path, *, maskable: bool = False) -> None:
    image = _gradient(size)
    _draw_mark(image, inset=0.16 if maskable else 0.08)
    path.parent.mkdir(parents=True, exist_ok=True)
    image.convert("RGB").save(path, "PNG")


def splash(width: int, height: int, path: Path) -> None:
    image = Image.new("RGB", (width, height), (6, 16, 28))
    draw = ImageDraw.Draw(image)
    for y in range(height):
        mix = y / height
        colour = tuple(int(NAVY_TOP[i] * (1 - mix * 0.85) + NAVY[i] * mix * 0.85) for i in range(3))
        draw.line((0, y, width, y), fill=colour)
    mark = _gradient(min(width, height) // 4)
    _draw_mark(mark, inset=0.1)
    mark = mark.convert("RGB")
    x = (width - mark.width) // 2
    y = int(height * 0.36)
    image.paste(mark, (x, y))
    title = ImageFont.truetype(FONT, max(28, width // 16))
    sub = ImageFont.truetype(FONT, max(16, width // 32))
    label = "RDK BETS"
    box = draw.textbbox((0, 0), label, font=title)
    draw.text(((width - (box[2] - box[0])) / 2, y + mark.height + 28), label, font=title, fill=GREEN)
    note = "Probabilities, not guarantees"
    box = draw.textbbox((0, 0), note, font=sub)
    draw.text(((width - (box[2] - box[0])) / 2, y + mark.height + 36 + (title.size)), note, font=sub, fill=(168, 184, 204))
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path, "PNG")


def main() -> None:
    icon(16, ICON_DIR / "icon-16.png")
    icon(32, ICON_DIR / "icon-32.png")
    icon(180, ICON_DIR / "apple-touch-icon.png")
    icon(192, ICON_DIR / "icon-192.png")
    icon(512, ICON_DIR / "icon-512.png")
    icon(192, ICON_DIR / "icon-maskable-192.png", maskable=True)
    icon(512, ICON_DIR / "icon-maskable-512.png", maskable=True)
    for width, height, *_rest in [
        (1170, 2532), (1179, 2556), (1290, 2796), (1284, 2778), (1242, 2688),
        (828, 1792), (1125, 2436), (750, 1334), (1206, 2622), (1320, 2868),
    ]:
        splash(width, height, SPLASH_DIR / f"splash-{width}x{height}.png")
    print("icons written")


if __name__ == "__main__":
    main()
