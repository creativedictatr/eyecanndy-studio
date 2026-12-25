"""Draw a short sample clip, so that every command can be tried without footage of your own.

    python3 examples/sample_scene.py sample.mp4                       # 5 s, 720x1280, with sound
    python3 examples/sample_scene.py wide.mp4 --size 1920x1080 --seconds 4

The house at the lake is drawn by this file with NumPy and Pillow. Nothing is downloaded, and the
pictures are free to use like the rest of the code.
"""

from __future__ import annotations

import argparse
import subprocess
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

FPS = 30
SKY = [(0.0, (24, 26, 66)), (0.32, (86, 52, 112)), (0.62, (205, 92, 104)), (0.86, (255, 170, 104)), (1.0, (255, 214, 150))]
HILLS = [  # depth 0 is far away: (height above the horizon, roughness, colour, share of the camera movement)
    (0.120, 3.0, (150, 88, 122), 0.25),
    (0.085, 5.0, (104, 62, 104), 0.45),
    (0.050, 9.0, (62, 42, 84), 0.70),
]


def _gradient(stops: list[tuple[float, tuple[int, int, int]]], n: int) -> np.ndarray:
    at = np.linspace(0, 1, n)
    return np.stack([np.interp(at, [s[0] for s in stops], [s[1][c] for s in stops]) for c in range(3)], axis=1)


def _ridge(x: np.ndarray, rough: float, seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    y = sum(np.sin(x * rough * 2**k + rng.uniform(0, 6.28)) / 1.9**k for k in range(5))
    return 0.5 + y / 3.6


class Scene:
    """Everything that does not change from frame to frame is drawn once, twice as wide as the picture."""

    def __init__(self, w: int, h: int) -> None:
        self.w, self.h, self.unit = w, h, min(w, h)
        tall = h > w
        self.horizon = int(h * (0.63 if tall else 0.66))
        self.shore, self.house = (0.30, 1.30) if tall else (0.17, 1.0)   # how far below the horizon the land begins, how big the house is
        self.wide = w + int(0.30 * self.unit)
        self.sky = Image.fromarray(self._sky().astype(np.uint8)).convert("RGBA")
        self.layers = [(self._hill(*spec[:3], seed=11 + i), spec[3]) for i, spec in enumerate(HILLS)]
        self.front = self._front()
        self.grain = np.random.default_rng(5).normal(0, 1.6, (h, w, 1)).astype(np.float32)

    def _sky(self) -> np.ndarray:
        img = np.repeat(_gradient(SKY, self.horizon)[:, None, :], self.w, axis=1)
        yy, xx = np.mgrid[0 : self.horizon, 0 : self.w]
        cx, cy = self.w * 0.64, self.horizon - 0.205 * self.unit
        d = np.hypot(xx - cx, yy - cy) / self.unit
        glow = (np.exp(-((d / 0.32) ** 2)) * 0.42 + np.exp(-((d / 0.11) ** 2)) * 0.45)[..., None]
        img = img * (1 - glow) + np.array([255, 222, 168]) * glow
        disc = np.clip((0.052 - d) * self.unit / 1.5, 0, 1)[..., None]
        img = img * (1 - disc) + np.array([255, 244, 214]) * disc
        clouds = Image.new("L", (self.w, self.horizon), 0)
        draw, rng = ImageDraw.Draw(clouds), np.random.default_rng(3)
        for _ in range(26):
            x, y = rng.uniform(-0.1, 1.0) * self.w, rng.uniform(0.18, 0.80) * self.horizon
            rx, ry = rng.uniform(0.08, 0.32) * self.unit, rng.uniform(0.002, 0.008) * self.unit
            draw.ellipse([x - rx, y - ry, x + rx, y + ry], fill=int(rng.uniform(60, 150)))
        soft = np.asarray(clouds.filter(ImageFilter.GaussianBlur(self.unit * 0.006)), float)[..., None] / 255
        img = img * (1 - soft * 0.65) + np.array([255, 190, 160]) * soft * 0.65
        stars = np.random.default_rng(8).random((self.horizon, self.w)) > 0.99985
        fade = np.clip(1 - np.arange(self.horizon) / (self.horizon * 0.4), 0, 1)[:, None]
        return np.clip(img + (stars * fade)[..., None] * 170, 0, 255)

    def _hill(self, height: float, rough: float, colour: tuple[int, int, int], seed: int) -> Image.Image:
        x = np.linspace(0, self.wide / self.unit, self.wide)
        top = self.horizon - _ridge(x, rough / 1.4, seed) * height * 2 * self.unit
        yy = np.arange(self.horizon)[:, None]
        alpha = np.clip(yy - top[None, :], 0, 1)
        depth = np.clip((yy - top[None, :]) / (0.16 * self.unit), 0, 1)[..., None]
        rgb = np.array(colour) * (1 - depth * 0.45) + np.array([255, 170, 120]) * depth * 0.45
        return Image.fromarray(np.dstack([rgb, alpha * 255]).astype(np.uint8), "RGBA")

    def _front(self) -> Image.Image:
        """The near shore with the house and the trees, drawn at double size for clean edges."""
        k, u = 2, self.unit * 2
        w, h = self.wide * k, self.h * k
        img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        x = np.linspace(0, w / u, 400)
        base = self.horizon * k + self.shore * u
        shore = base - 0.085 * u * np.exp(-(((x - 0.36) / 0.34) ** 2)) - 0.018 * u * (_ridge(x, 7, 21) - 0.5)
        draw.polygon([(0, h), *zip(x * u, shore, strict=True), (w, h)], fill=(27, 23, 44, 255))
        ground = float(np.interp(0.36, x, shore)) + 0.006 * u
        # house: two boxes with flat roofs and a chimney
        m, wall = u * self.house, 0.115 * u * self.house
        left = 0.10 * u

        def box(x0: float, x1: float, top: float, bottom: float, colour: tuple[int, ...]) -> None:
            draw.rectangle([left + x0 * m, ground - wall * top, left + x1 * m, ground - wall * bottom], fill=colour)

        dark, roof, warm = (44, 36, 62, 255), (20, 17, 34, 255), (255, 206, 128, 255)
        box(0.225, 0.250, 2.32, 1.9, (30, 25, 46, 255))
        box(0.0, 0.400, 1.0, -0.3, dark)
        box(0.06, 0.270, 1.95, 1.0, (56, 45, 74, 255))
        box(-0.016, 0.416, 1.06, 0.96, roof)
        box(0.046, 0.284, 2.03, 1.92, roof)
        for x0, x1, top, bottom in ((0.025, 0.125, 0.8, 0.18), (0.14, 0.24, 0.8, 0.18), (0.3, 0.375, 0.8, 0.0), (0.085, 0.165, 1.78, 1.18), (0.18, 0.245, 1.78, 1.18)):
            box(x0, x1, top, bottom, warm)
            middle = (x0 + x1) / 2
            box(middle - 0.0015, middle + 0.0015, top, bottom, dark)
        # path with garden lamps, from the door to the front
        door, lamps = left + 0.3375 * m, []
        for step in range(400):
            t = (step / 399) ** 1.6
            y, half = ground + 0.012 * u + t * (h - ground), (0.02 + 0.16 * t) * u
            mid = door + 0.42 * u * t + 0.05 * u * np.sin(t * 5)
            draw.ellipse([mid - half, y - half * 0.10, mid + half, y + half * 0.10], fill=(40, 34, 58, 255))
            if step in (85, 135, 190, 245, 300, 350):
                lamps.append((mid - half * 1.15, y, 0.004 + 0.012 * t))
        for lx, ly, size in lamps:
            draw.rectangle([lx - size * 0.12 * u, ly - size * 3.4 * u, lx + size * 0.12 * u, ly], fill=(14, 12, 26, 255))
            draw.ellipse([lx - size * 0.5 * u, ly - size * 4.1 * u, lx + size * 0.5 * u, ly - size * 3.1 * u], fill=(255, 224, 160, 255))
        # trees
        rng = np.random.default_rng(17)
        for tx, size in ((0.02, 0.26), (0.075, 0.17), (0.70, 0.21), (0.765, 0.30), (0.84, 0.18), (1.12, 0.17), (1.38, 0.30), (1.45, 0.20), (1.72, 0.22), (1.80, 0.3)):
            foot = float(np.interp(tx, x, shore)) + 0.01 * u
            for step in range(9):
                t = step / 9
                half = (0.02 + 0.25 * t) * size * u * rng.uniform(0.86, 1.08)
                top = foot - size * u * (1 - t)
                draw.polygon([(tx * u, top - 0.03 * u), (tx * u - half, top + size * u * 0.16), (tx * u + half, top + size * u * 0.16)], fill=(17, 15, 31, 255))
        out = img.resize((self.wide, self.h), Image.LANCZOS)
        light = Image.new("RGBA", out.size, (255, 176, 96, 0))
        glow = ImageDraw.Draw(light)
        spots = [(left + 0.18 * m, ground - wall * 0.7, 0.27 * self.house, 70)] + [(lx, ly - size * 3.4 * u, size * 6, 120) for lx, ly, size in lamps]
        for gx, gy, size, strength in spots:
            r = size * self.unit
            glow.ellipse([gx / k - r, gy / k - r * 0.6, gx / k + r, gy / k + r * 0.6], fill=(255, 176, 96, strength))
        soft = light.filter(ImageFilter.GaussianBlur(self.unit * 0.035))
        return Image.alpha_composite(Image.alpha_composite(soft, out), Image.fromarray(np.dstack([np.asarray(soft)[..., :3], np.asarray(soft)[..., 3] // 3])))

    def frame(self, t: float, length: float) -> np.ndarray:
        """The picture at t seconds: the camera glides along the shore to the house while the water moves."""
        move = 0.5 + 0.5 * np.cos(np.pi * min(1.0, t / max(length, 1e-6)))
        travel = self.wide - self.w
        sky = self.sky.copy()
        for layer, share in self.layers:
            left = int(travel * share * move)
            sky.alpha_composite(layer.crop((left, 0, left + self.w, self.horizon)))
        self._birds(sky, t)
        upper = np.asarray(sky.convert("RGB"), np.float32)
        deep = self.h - self.horizon
        rows = np.arange(deep)
        near = rows / max(1, deep - 1)
        wobble = np.sin(rows * 0.9 / (1 + near * 5) * 1080 / self.unit + t * 2.6) * (0.5 + near * 9) * self.unit / 1080
        source = np.clip(self.horizon - 1 - (rows * 0.82 + wobble * 1.4).astype(int), 0, self.horizon - 1)
        shift = (np.sin(rows * 0.33 * 1080 / self.unit + t * 1.7) * (1 + near * 10) * self.unit / 1080).astype(int)
        cols = (np.arange(self.w)[None, :] + shift[:, None]) % self.w
        water = upper[source[:, None], cols] * (0.86 - 0.42 * near)[:, None, None] + np.array([10, 12, 34]) * near[:, None, None]
        water = water.astype(np.float32)
        whole = Image.fromarray(np.clip(np.vstack([upper, water]), 0, 255).astype(np.uint8)).convert("RGBA")
        left = int(travel * move)
        whole.alpha_composite(self.front.crop((left, 0, left + self.w, self.h)))
        rgb = np.asarray(whole.convert("RGB"), np.float32)
        return np.clip(rgb + np.roll(self.grain, int(t * 977) % self.w, axis=1), 0, 255).astype(np.uint8)

    def _birds(self, img: Image.Image, t: float) -> None:
        draw = ImageDraw.Draw(img)
        for i, (dx, dy) in enumerate(((0, 0), (0.035, 0.018), (0.068, 0.006), (0.028, 0.044))):
            x = (0.16 + dx + t * 0.045) * self.w
            y = self.horizon * 0.42 + (dy + 0.006 * np.sin(t * 2 + i)) * self.unit
            s, flap = 0.012 * self.unit, 0.006 * self.unit * np.sin(t * 11 + i * 1.7)
            draw.line([(x - s, y - flap), (x, y), (x + s, y - flap)], fill=(30, 24, 48, 255), width=max(2, int(self.unit * 0.0025)))


def write(path: Path, size: tuple[int, int] = (720, 1280), seconds: float = 5.0) -> Path:
    """Draw the clip and give it a soft chord, loud enough for a social post."""
    w, h = size
    picture = Scene(w, h)
    chord = "+".join(f"0.5*sin(2*PI*{f}*t)*(0.75+0.25*sin(2*PI*{r}*t))" for f, r in ((110, 0.5), (164.81, 0.33), (220, 0.25), (329.63, 0.2)))
    cmd = [
        "ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-r", str(FPS), "-i", "-",
        "-f", "lavfi", "-i", f"aevalsrc='0.34*({chord})':s=48000:d={seconds}", "-t", str(seconds),
        "-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p,setparams=range=tv:color_primaries=bt709:color_trc=bt709:colorspace=bt709",
        "-c:v", "libx264", "-crf", "16", "-preset", "medium", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(path),
    ]  # fmt: skip
    with subprocess.Popen(cmd, stdin=subprocess.PIPE) as ffmpeg:
        for i in range(round(seconds * FPS)):
            ffmpeg.stdin.write(picture.frame(i / FPS, seconds).tobytes())
        ffmpeg.stdin.close()
    if ffmpeg.returncode:
        raise SystemExit(f"ffmpeg could not write {path}")
    return path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("out", type=Path)
    parser.add_argument("--size", default="720x1280", help="WIDTHxHEIGHT, default %(default)s")
    parser.add_argument("--seconds", type=float, default=5.0, help="length, default %(default)s")
    args = parser.parse_args()
    w, h = (int(v) // 2 * 2 for v in args.size.lower().split("x"))
    print(write(args.out, (w, h), args.seconds))


if __name__ == "__main__":
    main()
