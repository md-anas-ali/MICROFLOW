"""2D and 2.5D helpers (Pillow). Layers are RGBA images; depth 0 = far, 1 = main, >1 = foreground."""
import math
import subprocess
from PIL import Image, ImageDraw, ImageFilter, ImageFont

W, H, FPS = 1080, 1920, 30
FONT = "/usr/share/fonts/truetype/noto/NotoSansBengali-Bold.ttf"


def ease(t):
    t = max(0.0, min(1.0, t))
    return t * t * (3 - 2 * t)


def pop(t):
    t = max(0.0, min(1.0, t)) - 1
    return 1 + 2.7 * t ** 3 + 1.7 * t ** 2


def layer(margin=200):
    img = Image.new("RGBA", (W + 2 * margin, H + 2 * margin))
    return img, ImageDraw.Draw(img)


def compose(layers, cam_x=0, cam_y=0, zoom=1.0, blur=0):
    """2.5D camera. layers = [(image, depth), ...] far to near. cam_x/y within +-150."""
    out = Image.new("RGBA", (W, H), (0, 0, 0, 255))
    for img, depth in layers:
        z = 1 + (zoom - 1) * depth
        cx = img.width / 2 + cam_x * depth
        cy = img.height / 2 + cam_y * depth
        view = img.transform((W, H), Image.AFFINE, (1 / z, 0, cx - W / 2 / z, 0, 1 / z, cy - H / 2 / z), Image.BICUBIC)
        if blur and abs(depth - 1) > 0.4:
            view = view.filter(ImageFilter.GaussianBlur(blur * abs(depth - 1)))
        out.alpha_composite(view)
    return out


def caption(img, text, size=64, y=1420):
    d = ImageDraw.Draw(img)
    font = ImageFont.truetype(FONT, size, layout_engine=ImageFont.Layout.RAQM)
    lines, cur = [], ""
    for word in text.split():
        nxt = (cur + " " + word).strip()
        if d.textlength(nxt, font=font) > 860 and cur:
            lines.append(cur)
            cur = word
        else:
            cur = nxt
    lines.append(cur)
    for i, line in enumerate(lines[:2]):
        d.text((W / 2, y + i * size * 1.45), line, font=font, anchor="mm", fill="white", stroke_width=6, stroke_fill="#14101c")


class Video:
    """v = Video('work/silent.mp4'); v.add(img) for every frame; v.close()."""

    def __init__(self, path):
        self.p = subprocess.Popen(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "%dx%d" % (W, H),
                                   "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "20", path],
                                  stdin=subprocess.PIPE)

    def add(self, img):
        self.p.stdin.write(img.convert("RGB").tobytes())

    def close(self):
        self.p.stdin.close()
        if self.p.wait():
            raise RuntimeError("ffmpeg failed")
