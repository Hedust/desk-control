"""Draws the app icon (desk/ui/icon.png + icon.ico) using DESIGN.md colours. Run once: python tools/make_icon.py"""

from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parent.parent / "desk" / "ui"
S = 1024  # drawn large, downsampled for crisp edges


def lerp(a, b, t):
    return tuple(round(x + (y - x) * t) for x, y in zip(a, b))


def draw() -> Image.Image:
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    pad, radius = 40, 220

    # canvas tile with hairline border
    d.rounded_rectangle((pad, pad, S - pad, S - pad), radius=radius, fill="#07080a", outline="#242728", width=14)

    # signature red stripe (gradient #ff5757 -> #a1131a), clipped to the tile
    stripe = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    sd = ImageDraw.Draw(stripe)
    x0, x1, y0, y1 = 250, 774, 230, 290
    for x in range(x0, x1):
        sd.line([(x, y0), (x, y1)], fill=lerp((0xFF, 0x57, 0x57), (0xA1, 0x13, 0x1A), (x - x0) / (x1 - x0)))
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle((x0, y0, x1, y1), radius=30, fill=255)
    img.paste(stripe, (0, 0), mask)

    # desk: top + legs + feet
    white = "#ffffff"
    d.rounded_rectangle((200, 430, 824, 510), radius=28, fill=white)
    d.rounded_rectangle((300, 510, 360, 790), radius=12, fill=white)
    d.rounded_rectangle((664, 510, 724, 790), radius=12, fill=white)
    d.rounded_rectangle((240, 770, 420, 810), radius=20, fill=white)
    d.rounded_rectangle((604, 770, 784, 810), radius=20, fill=white)

    # up/down arrows between the legs (accent green / blue)
    d.polygon([(512, 545), (460, 615), (564, 615)], fill="#59d499")
    d.polygon([(512, 760), (460, 690), (564, 690)], fill="#57c1ff")
    return img


if __name__ == "__main__":
    big = draw()
    png = big.resize((256, 256), Image.LANCZOS)
    png.save(OUT / "icon.png")
    big.resize((256, 256), Image.LANCZOS).save(
        OUT / "icon.ico", sizes=[(16, 16), (20, 20), (24, 24), (32, 32), (40, 40), (48, 48), (64, 64), (128, 128), (256, 256)]
    )
    print("written", OUT / "icon.png", OUT / "icon.ico")
