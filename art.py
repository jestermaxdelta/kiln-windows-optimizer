"""Rebuild the application icon using the Kiln mark."""

from PIL import Image, ImageDraw

im = Image.new("RGBA", (512, 512))
d = ImageDraw.Draw(im)
d.rounded_rectangle((0, 0, 511, 511), 108, fill="#103330")
for i, col in enumerate(("#acfae2", "#67e1ba", "#32bb98")):
    x, y = 152 - 35 * i, 116 + i * 103
    d.polygon([(x, y + 76), (x + 62, y), (x + 286, y), (x + 224, y + 76)], fill=col)
im.save("assets/mark.ico", sizes=[(s, s) for s in (16, 24, 32, 48, 64, 128, 256)])
