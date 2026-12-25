"""Deterministic layered motion engine and binary QC gates for Eyecanndy Studio."""

from __future__ import annotations

import functools
import itertools
import json
import math
import random
import re
import statistics
import wave
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw

from eyecanndy.errors import UserError
from eyecanndy.safe_zones import MAX_TRUE_PEAK_DBTP, classify_aspect, safe_rect

EASE = {
    "lin": lambda t: t,
    "outCubic": lambda t: 1 - (1 - t) ** 3,
    "inCubic": lambda t: t**3,
    "inOutCubic": lambda t: 4 * t**3 if t < 0.5 else 1 - (-2 * t + 2) ** 3 / 2,
    "outExpo": lambda t: 1.0 if t >= 1 else 1 - 2 ** (-10 * t),
}
TYPES = {
    "word",
    "lead",
    "card",
    "checklist",
    "bubble",
    "image",
    "trail",
    "phone",
    "combo",
    "calendar",
    "profile",
    "pill",
    "focus",
    "ring",
    "pills",
    "halo",
    # Flagship interactive / 3D / ad / editorial element types
    "text3d",
    "ribbon3d",
    "orbit_cards",
    "ad_widget",
    "collage_scene",
    "podcast_frame",
}
SPLITTABLE_TYPES = {"ring", "text3d", "ribbon3d", "orbit_cards"}
PRESETS = {"blurPop", "popIn", "slideUp", "flip3d", "draw"}
# Each widget with the values it shows. Without them it would stay empty.
AD_WIDGET_KINDS = {"balance": "target", "clock": "value", "searchbar": "query", "chat": "messages", "comments": "items", "bar_chart": "bars"}
REQUIRED = {
    "word": ("text", "size"),
    "lead": ("words", "size"),
    "card": ("title",),
    "checklist": ("title", "items"),
    "bubble": ("text", "t_text"),
    "image": ("src", "w", "h"),
    "trail": ("points",),
    "phone": ("w", "h"),
    "combo": ("lines",),
    "calendar": ("month", "year", "days", "first_weekday"),
    "profile": ("handle",),
    "pill": ("text",),
    "focus": ("w", "h"),
    "ring": ("words", "radius", "size"),
    "pills": ("items",),
    "halo": ("radius",),
    "text3d": ("words", "size"),
    "ribbon3d": ("text",),
    "orbit_cards": ("cards",),
    "ad_widget": ("widget",),
    "collage_scene": ("headline", "strips"),
    "podcast_frame": ("speaker", "quote"),
}
SPEECH_OVER_SFX_MIN_LU = 6.0
SFX_GAIN = 0.45
MAX_CONCURRENT = 4
MIN_TEXT_PX_AT_1080 = 30.0
LAYERS = {"back", "front"}
TRUE_PEAK_MAX = MAX_TRUE_PEAK_DBTP
SFX_KINDS = {"pop", "whoosh", "tick", "click", "ding", "riser", "impact"}
COMBO_FONTS = {"black", "serif", "sans", "light"}
TRANSITIONS = {"zoom_blur", "whip", "flash", "wipe", "spin"}
PILL_ICONS = {
    "speak", "live", "eye", "cart", "home", "spark", "plug",
    "cal", "clock", "link", "chat", "phone", "check",
}
ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")
NUMERIC = (
    "x", "y", "size", "w", "h", "scale", "t_in", "t_out", "dur_in", "dur_out", "float", "phase",
    "rot", "rot0", "fromX", "ry0", "maxWidth", "stagger", "width", "t_text", "t_cta", "angle", "exitY",
    "rotate", "radius", "tilt", "spin", "gap", "click_at", "arrow", "front_below", "pin",
    "extrude", "perspective", "turns", "speed", "fontSize",
)
SR = 48000
LEAD_MAX_S = 0.15
LAG_MAX_FRAMES = 1
SPIN_DEG = 16.0
WIPE_FEATHER = 0.06


def keyed(keys: list | None, t: float, default: float) -> float:
    """Evaluate piecewise-linear/eased keyframes at time t."""
    if not keys:
        return default
    if t <= keys[0][0]:
        return keys[0][1]
    for (t0, v0, *_), (t1, v1, *e) in itertools.pairwise(keys):
        if t <= t1:
            p = (t - t0) / max(t1 - t0, 1e-9)
            return v0 + (v1 - v0) * EASE[(e or ["inOutCubic"])[0]](p)
    return keys[-1][1]


def camera_params(cam: dict, t: float) -> tuple[float, float, float, float]:
    z = keyed(cam.get("zoom"), t, 1.0) * cam.get("overscan", 1.03)
    sx = keyed(cam.get("panx"), t, 0.0)
    sy = keyed(cam.get("pany"), t, 0.0)
    rot = 0.0
    for s in cam.get("shake", []):
        if t >= s["t"]:
            a = s["amp"] * math.exp(-(t - s["t"]) * s.get("decay", 6))
            sx += a * (math.sin(2 * math.pi * 13.1 * t + 1.3) + 0.6 * math.sin(2 * math.pi * 23.7 * t + 0.4))
            sy += a * (math.sin(2 * math.pi * 11.3 * t + 2.1) + 0.5 * math.sin(2 * math.pi * 31.9 * t + 0.9))
            rot += a * 0.045 * math.sin(2 * math.pi * 9.7 * t + 0.7)
    return z, sx, sy, rot


def affine_coeffs(w: int, h: int, z: float, sx: float, sy: float, rot_deg: float) -> tuple:
    c, s = math.cos(math.radians(rot_deg)), math.sin(math.radians(rot_deg))
    a, b, d, e = c / z, -s / z, s / z, c / z
    cx, cy = w / 2 + sx, h / 2 + sy
    return (a, b, cx - (a * w / 2 + b * h / 2), d, e, cy - (d * w / 2 + e * h / 2))


def apply_camera(img: Image.Image, cam: dict, t: float) -> Image.Image:
    w, h = img.size
    return img.transform((w, h), Image.AFFINE, affine_coeffs(w, h, *camera_params(cam, t)), resample=Image.BICUBIC)


def grade(img: Image.Image, g: dict | None) -> Image.Image:
    if not g:
        return img
    from PIL import ImageEnhance

    out = ImageEnhance.Contrast(img).enhance(g.get("contrast", 1.0))
    out = ImageEnhance.Color(out).enhance(g.get("saturation", 1.0))
    warm = g.get("warmth", 0.0)
    if warm:
        r, gch, b = out.split()
        r = r.point(lambda v: min(255, round(v * (1 + warm))))
        b = b.point(lambda v: round(v * (1 - warm)))
        out = Image.merge("RGB", (r, gch, b))
    return out


def transition(img: Image.Image, t: float, transitions: list | None) -> Image.Image:
    for tr in transitions or []:
        half = tr["dur"] / 2
        d = abs(t - tr["t"])
        if d > half:
            continue
        s = 1 - d / half
        w, h = img.size
        acc, n = img, 1
        kind = tr.get("kind")
        if kind == "flash":
            if img.mode != "L":
                img = Image.blend(img, Image.new(img.mode, img.size, "white"), min(1.0, 1.15 * s) ** 0.7)
            continue
        if kind == "wipe":
            img = _wipe(img, t, tr)
            continue
        if kind == "spin":
            img = _spin(img, t, tr, s)
            continue
        if kind == "whip":
            z = 1.2
            cw, ch = w / z, h / z
            m = (w - cw) / 2
            for k in range(-3, 4):
                dx = m * s * k / 3 * (1 if tr.get("dir", 1) >= 0 else -1)
                box = (m + dx, (h - ch) / 2, m + dx + cw, (h + ch) / 2)
                n += 1
                acc = Image.blend(acc, img.resize((w, h), Image.BILINEAR, box=box), 1 / n)
            img = acc
            continue
        for k in range(1, 6):
            z = 1 + 0.03 * k * s
            cw, ch = w / z, h / z
            box = ((w - cw) / 2, (h - ch) / 2, (w + cw) / 2, (h + ch) / 2)
            n += 1
            acc = Image.blend(acc, img.resize((w, h), Image.BILINEAR, box=box), 1 / n)
        img = acc
    return img


def _spin(img: Image.Image, t: float, tr: dict, s: float) -> Image.Image:
    w, h = img.size
    side = (1 if tr.get("dir", 1) >= 0 else -1) * (1 if t < tr["t"] else -1)
    acc = None
    for k in range(5):
        ang = side * SPIN_DEG * s * s * (1 - 0.12 * k)
        rad = math.radians(abs(ang))
        z = (math.cos(rad) + max(w / h, h / w) * math.sin(rad)) * 1.01
        cw, ch = w / z, h / z
        box = ((w - cw) / 2, (h - ch) / 2, (w + cw) / 2, (h + ch) / 2)
        turned = img.rotate(ang, resample=Image.BILINEAR).resize((w, h), Image.BILINEAR, box=box)
        acc = turned if acc is None else Image.blend(acc, turned, 1 / (k + 1))
    return acc


def _wipe(img: Image.Image, t: float, tr: dict) -> Image.Image:
    fr = tr.get("frozen")
    if not fr:
        return img
    matte = img.mode == "L"
    held_p = fr[("matte_in" if matte else "in") if t < tr["t"] else ("matte_out" if matte else "out")]
    held = Image.open(held_p).convert(img.mode)
    if held.size != img.size:
        held = held.resize(img.size, Image.BILINEAR)
    if not matte:
        held = grade(held, fr.get("grade"))
    new, old = (held, img) if t < tr["t"] else (img, held)
    w, h = img.size
    p = min(1.0, max(0.0, (t - (tr["t"] - tr["dur"] / 2)) / tr["dur"]))
    p = p * p * (3 - 2 * p)
    feather = max(2, round(WIPE_FEATHER * w))
    edge = p * (w + feather)
    ramp = Image.linear_gradient("L").rotate(90).resize((feather, h))
    mask = Image.new("L", (w, h), 0)
    mask.paste(255, (0, 0, max(0, min(w, round(edge - feather))), h))
    mask.paste(ramp, (round(edge - feather), 0))
    if tr.get("dir", 1) < 0:
        mask = mask.transpose(Image.FLIP_LEFT_RIGHT)
    return Image.composite(new, old, mask)


def freeze_cuts(transitions: list | None, frames: list, mattes: list, fps: float, grade_spec: dict | None) -> list:
    out = []
    for tr in transitions or []:
        tr = dict(tr)
        if tr.get("kind") == "wipe" and len(frames) >= 2:
            c = min(len(frames) - 1, max(1, round(tr["t"] * fps)))
            tr["frozen"] = {
                "out": str(frames[c - 1]),
                "in": str(frames[c]),
                "matte_out": str(mattes[c - 1]),
                "matte_in": str(mattes[c]),
                "grade": grade_spec,
            }
        out.append(tr)
    return out


def camera_alpha(alpha: Image.Image, cam: dict, t: float) -> Image.Image:
    return apply_camera(alpha, cam, t)


def camera_edge_frames(cam: dict, w: int, h: int, fps: float, n_frames: int) -> int:
    count = 0
    for i in range(n_frames):
        a, b, c, d, e, f = affine_coeffs(w, h, *camera_params(cam, i / fps))
        for x, y in ((0, 0), (w, 0), (0, h), (w, h)):
            sx, sy = a * x + b * y + c, d * x + e * y + f
            if not (-0.5 <= sx <= w + 0.5 and -0.5 <= sy <= h + 0.5):
                count += 1
                break
    return count


def deliver(
    base: Image.Image,
    back: Image.Image,
    front: Image.Image,
    matte: Image.Image,
    cam: dict,
    t: float,
    transitions: list | None,
    flash: list | None = None,
) -> tuple[Image.Image, Image.Image]:
    base = transition(base, t, transitions)
    matte = transition(matte, t, transitions)
    base = silhouette_flash(base, matte, t, flash)
    return apply_camera(composite(base, back, front, matte), cam, t), matte


def silhouette_flash(base: Image.Image, matte: Image.Image, t: float, flash: list | None) -> Image.Image:
    for fl in flash or []:
        u = (t - fl["t"]) / fl["dur"]
        if not 0 <= u <= 1:
            continue
        k = min(1.0, u / 0.2) if u < 0.2 else 1 - (u - 0.2) / 0.8
        white = Image.blend(base, Image.new("RGB", base.size, (255, 255, 255)), 0.9 * k)
        base = Image.composite(white, base, matte)
    return base


def composite(base: Image.Image, back: Image.Image, front: Image.Image, matte: Image.Image) -> Image.Image:
    base_rgba = base.convert("RGBA")
    cur = Image.alpha_composite(base_rgba, back.convert("RGBA"))
    cur = Image.composite(base_rgba, cur, matte.convert("L"))
    return Image.alpha_composite(cur, front.convert("RGBA")).convert("RGB")


# FFmpeg's quick colour conversion rounds down, and footage goes through three conversions on its way to the finished
# video: together they darken it by three to four levels. With these flags it stays below one. The quick conversion of
# FFmpeg 8.0 is also broken: at 1080, 854 and 360 px width it leaves 8 black columns at the right edge.
EXACT_COLOURS = "flags=bicubic+accurate_rnd+full_chroma_int+full_chroma_inp"


FRAME_NAME = re.compile(r"\d{5}\.png")


def numbered(folder: Path) -> str:
    """The frames 00001.png, 00002.png ... of a folder, as FFmpeg names them. A percent sign in the folder's own name stays a percent sign."""
    return str(Path(folder).absolute()).replace("%", "%%") + "/%05d.png"


def frame_files(folder: Path) -> list[Path]:
    """The numbered frames of a folder in order. Other pictures there belong to somebody else."""
    return sorted(p for p in Path(folder).glob("*.png") if FRAME_NAME.fullmatch(p.name))


def inside(work: Path, *names: str) -> Path:
    """A place to write to in the work folder. The folder may be a link to another disk; nothing in it may lead out again."""
    p = Path(work, *names)
    if not p.resolve().is_relative_to(Path(work).resolve()):
        raise UserError(f"{p} is a link to a place outside the work folder. Nothing was written there. Remove the link and start again.")
    return p


def empty_frames(work: Path, *names: str) -> Path:
    """A folder in the work folder without old frames. Only files this program names itself are removed."""
    folder = inside(work, *names)
    folder.mkdir(parents=True, exist_ok=True)
    for old in frame_files(folder):
        old.unlink()
    return folder


def _mask(img: Image.Image, thr: int = 127) -> Image.Image:
    return img.convert("L").point(lambda v: 255 if v > thr else 0)


def _count(mask: Image.Image) -> int:
    return mask.histogram()[255]


def face_coverage(front: Image.Image, matte: Image.Image, rows: tuple[int, int]) -> float:
    y0, y1 = rows
    if y1 <= y0:
        return 0.0
    w = matte.size[0]
    face = _mask(matte.crop((0, y0, w, y1)))
    gfx = _mask(front.convert("RGBA").getchannel("A").crop((0, y0, w, y1)))
    n = _count(face)
    return _count(ImageChops.multiply(face, gfx)) / n if n else 0.0


def tr_lower(text: str) -> str:
    return text.replace("I\u0307", "i").replace("I", "ı").replace("İ", "i").lower()


def fold_key(text: str) -> str:
    return text.replace("I\u0307", "i").replace("İ", "i").replace("I", "i").lower().replace("ı", "i").replace("\u0307", "")


def faces_covered(
    front: Image.Image,
    boxes: list,
    back: Image.Image | None = None,
    matte: Image.Image | None = None,
    cam: dict | None = None,
    t: float = 0.0,
) -> float:
    if not boxes:
        return 0.0
    w, h = front.size
    gfx = _mask(front.convert("RGBA").getchannel("A"))
    person = _mask(matte) if back is not None and matte is not None else None
    over = gfx if person is None else ImageChops.lighter(gfx, ImageChops.subtract(_mask(back.convert("RGBA").getchannel("A")), person))
    view = None
    if cam is not None:
        a, b, c, d, e, f = affine_coeffs(w, h, *camera_params(cam, t))
        view = Image.new("L", (w, h), 0)
        corners = ((0, 0), (w, 0), (w, h), (0, h))
        ImageDraw.Draw(view).polygon([(a * x + b * y + c, d * x + e * y + f) for x, y in corners], fill=255)
    worst = 0.0
    for x0, y0, x1, y1 in boxes:
        box = (max(0, math.floor(x0)), max(0, math.floor(y0)), min(w, math.ceil(x1)), min(h, math.ceil(y1)))
        area = max(0, box[2] - box[0]) * max(0, box[3] - box[1])
        if not area:
            continue
        bw, bh = box[2] - box[0], box[3] - box[1]
        hits = over.crop(box)
        shown = view.crop(box) if view is not None else Image.new("L", (bw, bh), 255)
        seen = _count(shown)
        if seen:
            cover = ImageChops.multiply(shown, hits)
            worst = max(worst, _count(cover) / seen)
    return worst


def read_faces(work: Path, n_frames: int) -> list | None:
    p = Path(work) / "faces.json"
    if not p.is_file():
        return None
    try:
        frames = json.loads(p.read_text(encoding="utf-8"))["frames"]
    except (ValueError, KeyError, TypeError) as err:
        raise ValueError(f"faces.json cannot be read: {err!r}") from err

    def box(b: object) -> bool:
        return isinstance(b, list) and len(b) == 4 and all(map(_num, b)) and b[0] <= b[2] and b[1] <= b[3]

    if not isinstance(frames, list) or not all(isinstance(fr, list) and all(map(box, fr)) for fr in frames):
        raise ValueError('faces.json: "frames" must hold per-frame [x0, y0, x1, y1] finite boxes')
    if len(frames) != n_frames:
        raise ValueError(f"faces.json lists {len(frames)} frames, the cut has {n_frames}")
    return frames


def outside_safe(alpha: Image.Image, rect: tuple[int, int, int, int]) -> int:
    m = _mask(alpha)
    inside = Image.new("L", m.size, 0)
    inside.paste(255, rect)
    return _count(ImageChops.subtract(m, inside))


def _validate_flagship_elements(el: dict, i: str, errs: list[str]) -> None:
    tp = el.get("type")
    if tp in ("ring", "text3d"):
        wds = el.get("words")
        if not (isinstance(wds, list) and wds and all(isinstance(wd, dict) and isinstance(wd.get("text"), str) and _num(wd.get("t")) for wd in wds)):
            errs.append(f"{i}: {tp} words need text and t")
    elif tp == "orbit_cards":
        cards = el.get("cards")
        if not (isinstance(cards, list) and cards and all(isinstance(c, dict) and isinstance(c.get("title"), str) for c in cards)):
            errs.append(f"{i}: orbit_cards cards must be a non-empty list with title")
        elif any("t" in c for c in cards):
            times = [c.get("t") for c in cards]
            if not all(_num(t) for t in times) or any(b - a < 0.5 for a, b in itertools.pairwise(times)):
                errs.append(f"{i}: when a card has t, every card needs one, at least 0.5 s after the card before it")
    elif tp == "ad_widget":
        if not _one_of(el.get("widget"), AD_WIDGET_KINDS):
            errs.append(f"{i}: ad_widget.widget must be one of {sorted(AD_WIDGET_KINDS)}")
        else:
            key = AD_WIDGET_KINDS[el["widget"]]
            value = el.get(key)
            rows = key in ("messages", "items", "bars")
            if key == "target" and not _num(value):
                errs.append(f"{i}: the {el['widget']} widget needs a number in target")
            elif rows and not (isinstance(value, list) and value and all(isinstance(v, dict) for v in value)):
                errs.append(f"{i}: the {el['widget']} widget needs a list of objects in {key}")
            elif rows and not all(_num(v.get("value" if key == "bars" else "t")) for v in value):
                errs.append(f"{i}: every entry in {key} needs a number in {'value' if key == 'bars' else 't'}")
            elif not rows and value in (None, ""):
                errs.append(f"{i}: the {el['widget']} widget needs {key}")
    elif tp == "collage_scene":
        strips = el.get("strips")
        if not (isinstance(strips, list) and strips and all(isinstance(s, dict) for s in strips)):
            errs.append(f"{i}: collage_scene strips must be a non-empty list of objects")


def _camera_ok(cam: object) -> bool:
    if not isinstance(cam, dict):
        return False

    def keys(name: str, above: float) -> bool:
        rows = cam.get(name) or []
        return isinstance(rows, list) and all(
            isinstance(k, list) and len(k) in (2, 3) and _num(k[0]) and _num(k[1]) and k[1] > above and (len(k) == 2 or _one_of(k[2], EASE)) for k in rows
        )

    shake, overscan = cam.get("shake", []), cam.get("overscan", 1.0)
    return (
        _num(overscan)
        and overscan > 0
        and keys("zoom", 0)
        and keys("panx", -math.inf)
        and keys("pany", -math.inf)
        and isinstance(shake, list)
        and all(isinstance(s, dict) and _num(s.get("t")) and _num(s.get("amp")) and _num(s.get("decay", 6)) and s.get("decay", 6) >= 0 for s in shake)
    )


def validate_plan(plan: dict, n_frames: int, n_words: int) -> list[str]:
    if not isinstance(plan, dict):
        return ["plan must be an object"]
    try:
        json.dumps(plan, allow_nan=False)
    except ValueError:
        return ["the plan holds NaN or Infinity where a number belongs"]
    errs: list[str] = []
    fps = plan.get("fps")
    if not _num(fps) or fps <= 0:
        return ["fps missing or not positive"]
    dur = plan.get("duration")
    if not _num(dur) or round(dur * fps) != n_frames:
        errs.append(f"duration {dur!r} s is not {n_frames} source frames at {fps} fps")
    ids: set[str] = set()
    for el in _listed(plan, "elements", errs):
        if not isinstance(el, dict):
            errs.append(f"element {el!r}: must be an object")
            continue
        i = el.get("id", "?")
        if not isinstance(i, str) or not ID_RE.match(i):
            errs.append(f"{i!r}: id must be letters, digits, _ or -")
            i = "?"
        if i in ids and i != "?":
            errs.append(f"{i}: duplicate id")
        ids.add(i)
        if not _one_of(el.get("type"), TYPES):
            errs.append(f"{i}: unknown type {el.get('type')}")
        if not _one_of(el.get("layer"), LAYERS) and not (el.get("type") in SPLITTABLE_TYPES and el.get("layer") == "both"):
            errs.append(f"{i}: layer must be back or front (3D/orbit elements may be both)")
        if not _one_of(el.get("preset"), PRESETS):
            errs.append(f"{i}: unknown preset {el.get('preset')}")
        bad = [k for k in NUMERIC if k in el and not _num(el[k])]
        if el.get("type") == "trail" and "glow" in el and not _num(el["glow"]):
            bad.append("glow")
        for k in bad:
            errs.append(f"{i}: {k} must be a number")
        if "t_in" in bad or "t_out" in bad:
            pass
        elif not el.get("t_out", 0) > el.get("t_in", 0):
            errs.append(f"{i}: t_out must be after t_in")
        if "sync" in el and not (isinstance(el["sync"], int) and 0 <= el["sync"] < n_words):
            errs.append(f"{i}: sync word index out of range (words.json has {n_words} words)")
        missing = [f for f in (REQUIRED[el["type"]] if _one_of(el.get("type"), REQUIRED) else ()) if f not in el]
        if missing:
            errs.append(f"{i}: {el.get('type')} needs {', '.join(missing)}")
        if el.get("type") == "trail" and not (
            isinstance(el.get("points"), list)
            and len(el["points"]) >= 2
            and all(isinstance(p, list) and len(p) == 2 and all(_num(v) for v in p) for p in el["points"])
        ):
            errs.append(f"{i}: trail needs at least two [x, y] points")
        if el.get("type") == "combo":
            lns = el.get("lines")
            if not (isinstance(lns, list) and lns and all(isinstance(ln, dict) and isinstance(ln.get("text"), str) and _one_of(ln.get("font"), COMBO_FONTS) and _num(ln.get("size")) and _num(ln.get("t")) for ln in lns)):
                errs.append(f"{i}: combo lines need text, font (black, serif, sans, light), size and t")
            elif any(isinstance(ln, dict) and "count" in ln and not (isinstance(ln["count"], dict) and _num(ln["count"].get("to"))) for ln in lns):
                errs.append(f"{i}: combo line count needs a number 'to'")
        if el.get("type") == "pills":
            its = el.get("items")
            if not (isinstance(its, list) and its and all(isinstance(it, dict) and isinstance(it.get("text"), str) and _num(it.get("t")) for it in its)):
                errs.append(f"{i}: pills need items with text and t")
            elif any(not _one_of(it.get("icon"), PILL_ICONS | {None}) for it in its):
                errs.append(f"{i}: pills item icon must be one of {sorted(PILL_ICONS)}")
        if el.get("type") == "pill" and not _one_of(el.get("icon"), PILL_ICONS | {None}):
            errs.append(f"{i}: pill icon must be one of {sorted(PILL_ICONS)}")
        if el.get("type") == "calendar" and not (
            _num(el.get("days"))
            and 28 <= el["days"] <= 31
            and _num(el.get("first_weekday"))
            and 0 <= el["first_weekday"] <= 6
            and (el.get("day") is None or (_num(el["day"]) and 1 <= el["day"] <= el["days"]))
        ):
            errs.append(f"{i}: calendar needs days 28-31, first_weekday 0-6 and a day inside the month")
        _validate_flagship_elements(el, i, errs)
        if "follow" in el and not _num(el["follow"]):
            errs.append(f"{i}: follow must be a number")
    for c in _listed(plan, "sfx", errs):
        if not isinstance(c, dict):
            errs.append(f"sfx {c!r}: must be an object with kind and t")
        elif not _one_of(c.get("kind"), SFX_KINDS):
            errs.append(f"sfx at {c.get('t')}: unknown kind {c.get('kind')}")
        elif not (_num(c.get("t")) and c["t"] >= 0 and _num(c.get("gain", 1.0)) and c.get("gain", 1.0) >= 0 and _num(c.get("pan", 0.0)) and -1 <= c.get("pan", 0.0) <= 1):
            errs.append(f"sfx {c}: needs a time t from 0 on; gain from 0 on and pan from -1 to 1 may be added")
    m = plan.get("music")
    if m is not None and not (
        isinstance(m, dict)
        and isinstance(m.get("src"), str)
        and _num(m.get("offset", 0.0))
        and m.get("offset", 0.0) >= 0
        and (m["src"] != "synth" or (_num(m.get("bpm")) and 40 <= m["bpm"] <= 220 and _num(m.get("phase"))))
    ):
        errs.append("music: src ('synth' or a track), offset >= 0; synth bed needs bpm 40-220 and phase")
    for fl in _listed(plan, "flash", errs):
        if not (isinstance(fl, dict) and _num(fl.get("t")) and _num(fl.get("dur")) and 0.05 <= fl["dur"] <= 1.0):
            errs.append(f"flash {fl}: time t and dur 0.05-1.0 s")
    for win in _listed(plan, "black", errs):
        if not (
            isinstance(win, dict)
            and _num(win.get("t"))
            and _num(win.get("dur"))
            and win["t"] >= 0
            and 0.05 <= win["dur"] <= 1.0
            and win["t"] + win["dur"] <= (dur if _num(dur) else 0) + 1e-6
        ):
            errs.append(f"black {win}: time t >= 0 and dur 0.05-1.0 s inside duration")
    for tr in _listed(plan, "transitions", errs):
        if not (isinstance(tr, dict) and _one_of(tr.get("kind"), TRANSITIONS) and _num(tr.get("t")) and _num(tr.get("dur")) and 0.05 <= tr["dur"] <= 1.0 and _num(tr.get("dir", 1))):
            errs.append(f"transition {tr}: kind in {sorted(TRANSITIONS)}, time t and dur 0.05-1.0 s")
    if not _camera_ok(plan.get("camera", {})):
        errs.append(f"camera: overscan and zoom above 0; zoom, panx and pany as [time, value] with an optional easing ({', '.join(EASE)}); shake with t, amp and decay from 0 on")
    look = plan.get("grade") or {}
    if not isinstance(look, dict) or not all(_num(look.get(k, 1.0)) for k in ("contrast", "saturation", "warmth")):
        errs.append("grade: contrast, saturation and warmth must be numbers")
    if not all(isinstance(note, str) for note in _listed(plan, "warnings", errs)):
        errs.append("warnings must be a list of sentences")
    size = plan.get("size")
    if isinstance(size, list) and len(size) == 2 and all(_num(v) and isinstance(v, int) and v > 0 and v % 2 == 0 for v in size):
        w, h = size
    else:
        errs.append("size must be [width, height] in whole, even pixels")
        w = h = 0
    qa = plan.get("qa") if isinstance(plan.get("qa"), dict) else {}
    rows = qa.get("face_rows")
    if not (isinstance(rows, list) and len(rows) == 2 and all(_num(v) for v in rows) and 0 <= rows[0] < rows[1] <= h):
        errs.append("qa.face_rows must be [top, bottom] inside the frame, top < bottom")
    safe = qa.get("safe")
    if not (isinstance(safe, list) and len(safe) == 4 and all(_num(v) for v in safe) and 0 <= safe[0] < safe[2] <= w and 0 <= safe[1] < safe[3] <= h):
        errs.append("qa.safe must be [x0, y0, x1, y1] inside the frame")
    return errs


def _num(v: object) -> bool:
    """A number that can be a time, a size or a place. NaN, infinity and numbers with hundreds of digits are not."""
    return isinstance(v, (int, float)) and not isinstance(v, bool) and -1e9 < v < 1e9


def _one_of(v: object, pool) -> bool:
    try:
        return v in pool
    except TypeError:
        return False


def _listed(plan: dict, key: str, errs: list[str]) -> list:
    v = plan.get(key, [])
    if isinstance(v, list):
        return v
    errs.append(f"{key} must be a list, not {type(v).__name__}")
    return []


def sync_table(elements: list[dict], words: list[dict], fps: float) -> list[dict]:
    rows = []
    for el in elements:
        if "sync" not in el:
            continue
        w = words[el["sync"]]
        off = el["t_in"] - w["t0"]
        rows.append(
            {
                "id": el["id"],
                "word": w["w"],
                "word_t0": w["t0"],
                "t_in": el["t_in"],
                "offset_ms": round(off * 1000),
                "ok": -LEAD_MAX_S - 1e-9 <= off <= LAG_MAX_FRAMES / fps + 1e-9,
            }
        )
    return rows


@functools.cache
def sfx_peak_s(kind: str) -> float:
    x, w, hop = synth(kind), int(0.02 * SR), int(0.002 * SR)
    rms = [sum(v * v for v in x[i : i + w]) for i in range(0, len(x) - w, hop)]
    return max(range(len(rms)), key=rms.__getitem__) * hop / SR + 0.01


def synth(kind: str) -> list[float]:
    rng = random.Random({"pop": 1, "whoosh": 2, "tick": 3, "click": 4, "ding": 5, "riser": 6, "impact": 7}[kind])
    out = []
    if kind == "pop":
        ph = 0.0
        for k in range(int(0.09 * SR)):
            t = k / SR
            ph += 2 * math.pi * (300 + 700 * math.exp(-t * 40)) / SR
            v = math.sin(ph) * min(1.0, t / 0.002) * math.exp(-t / 0.03)
            if k < 200:
                v += rng.gauss(0, 0.3) * (1 - k / 200)
            out.append(0.7 * v)
    elif kind == "whoosh":
        n = int(0.5 * SR)
        acc = 0.0
        for k in range(n):
            env = math.sin(math.pi * k / n) ** 2
            acc += (0.02 + 0.25 * env) * (rng.gauss(0, 1) - acc)
            out.append(1.6 * acc * env)
    elif kind == "click":
        for k in range(int(0.06 * SR)):
            t = k / SR
            v = sum(rng.gauss(0, 1) * math.exp(-(t - t0) * 900) for t0 in (0.0, 0.028) if t >= t0)
            out.append(0.35 * v)
    elif kind == "ding":
        for k in range(int(0.7 * SR)):
            t = k / SR
            v = math.sin(2 * math.pi * 1568 * t) + 0.45 * math.sin(2 * math.pi * 2352 * t)
            out.append(0.5 * v * min(1.0, t / 0.003) * math.exp(-t * 5.5))
    elif kind == "riser":
        n = int(0.8 * SR)
        acc, ph = 0.0, 0.0
        for k in range(n):
            u = k / n
            acc += (0.03 + 0.5 * u) * (rng.gauss(0, 1) - acc)
            ph += 2 * math.pi * (180 + 900 * u * u) / SR
            out.append((0.8 * acc + 0.25 * math.sin(ph)) * u**1.5)
    elif kind == "impact":
        ph = 0.0
        for k in range(int(0.45 * SR)):
            t = k / SR
            ph += 2 * math.pi * (45 + 90 * math.exp(-t * 30)) / SR
            v = math.sin(ph) * math.exp(-t * 7) + rng.gauss(0, 1) * 0.6 * math.exp(-t * 60)
            out.append(0.8 * v * min(1.0, t / 0.001))
    else:
        for k in range(int(0.03 * SR)):
            t = k / SR
            out.append(0.45 * math.sin(2 * math.pi * 2400 * t) * math.exp(-t * 180))
    fade = int(0.01 * SR)
    for k in range(min(fade, len(out))):
        out[-1 - k] *= math.sin(0.5 * math.pi * k / fade) ** 2
    peak = max(abs(v) for v in out)
    return [v / peak * 0.9 for v in out] if peak > 0.9 else out


def mix_sfx(cues: list[dict], duration: float) -> tuple[list[float], list[float]]:
    n = int(duration * SR) + SR
    left, right = [0.0] * n, [0.0] * n
    cache = {}
    for c in cues:
        y = cache.setdefault(c["kind"], synth(c["kind"]))
        g, pan = c.get("gain", 1.0), c.get("pan", 0.0)
        gl, gr = g * (1 - max(pan, 0)), g * (1 + min(pan, 0))
        k0 = int(c["t"] * SR)
        for k, v in enumerate(y[: max(0, n - k0)]):
            left[k0 + k] += v * gl
            right[k0 + k] += v * gr
    return left, right


def write_wav(path: Path, left: list[float], right: list[float]) -> None:
    import array

    data = array.array("h")
    for lv, rv in zip(left, right):
        data.append(int(max(-1.0, min(1.0, lv)) * 32767))
        data.append(int(max(-1.0, min(1.0, rv)) * 32767))
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(data.tobytes())


def centroid(mask: Image.Image) -> tuple[float, float] | None:
    m = mask.convert("L")
    w, h = m.size
    cols = list(m.resize((w, 1), Image.BOX).tobytes())
    rows = list(m.resize((1, h), Image.BOX).tobytes())
    sc, sr = sum(cols), sum(rows)
    if sc == 0 or sr == 0:
        return None
    return (sum(i * v for i, v in enumerate(cols)) / sc, sum(i * v for i, v in enumerate(rows)) / sr)


def head_track(mattes: list[Path], rows: tuple[int, int]) -> list[dict]:
    y0, y1 = rows
    track = []
    for p in mattes:
        m = Image.open(p).convert("L")
        c = centroid(m.crop((0, y0, m.size[0], y1))) if y1 > y0 else None
        track.append(
            {"x": round(c[0], 2), "y": round(c[1] + y0, 2), "visibility": True}
            if c is not None
            else {"x": None, "y": None, "visibility": False}
        )
    return track


def face_probe_row(mattes: list[Path]) -> int | None:
    tops, bottoms = [], []
    for p in mattes:
        box = _mask(Image.open(p)).getbbox()
        if box:
            tops.append(box[1])
            bottoms.append(box[3])
    if not tops:
        return None
    top, bottom = statistics.median(tops), statistics.median(bottoms)
    return int(top + 0.1 * (bottom - top))


def effective_safe(rect: list, w: int, h: int, zones: dict | None = None) -> tuple[tuple, tuple | None]:
    """Tighten a safe rectangle against aspect-ratio platform safe zones (9:16, 4:5, 1:1, 16:9)."""
    rect_t = tuple(rect)
    if zones is None:
        sr = safe_rect(int(w), int(h))
        floor = (sr.x0, sr.y0, sr.x1, sr.y1)
    else:
        if classify_aspect(int(w), int(h)) != "vertical_9_16":
            return rect_t, None
        side = round(w * zones["side_pct"] / 100)
        floor = (side, round(h * zones["top_pct"] / 100), w - side, h - round(h * zones["bottom_pct"] / 100))
    eff = (max(rect_t[0], floor[0]), max(rect_t[1], floor[1]), min(rect_t[2], floor[2]), min(rect_t[3], floor[3]))
    return eff, floor


def min_text_px(width: int, height: int | None = None) -> float:
    span = min(width, height) if height else width
    return MIN_TEXT_PX_AT_1080 * span / 1080


def concurrency(elements: list[dict], fps: float, n_frames: int) -> tuple[int, float | None, list[str]]:
    best: tuple[int, float | None, list[str]] = (0, None, [])
    for i in range(n_frames):
        t = i / fps
        on = [e["id"] for e in elements if e["t_in"] <= t < e["t_out"]]
        if len(on) > best[0]:
            best = (len(on), round(t, 4), on)
    return best


def why_failed(rec: dict, name: str) -> list[str]:
    """Why a check failed and what to change, in plain sentences."""
    qa, text, flash = rec.get("qa") or {}, rec.get("text") or {}, rec.get("flash_screen") or {}
    if name == "plan_valid":
        return rec.get("plan_errors") or ["the plan was not checked"]
    if name == "frames_match":
        return [f"the video has {rec.get('frames_in_file')} frames instead of {rec.get('frames_expected')}. Build it again and check that the disk is not full"]
    if name == "sync_ok":
        late = [f"{r.get('id')} comes {abs(r.get('offset_ms') or 0)} ms {'after' if (r.get('offset_ms') or 0) > 0 else 'before'} its word" for r in rec["sync"] if not r["ok"]]
        return [f"{'; '.join(late)}. Allowed is {int(LEAD_MAX_S * 1000)} ms before to {LAG_MAX_FRAMES} frame after. Change t_in of these elements"]
    if name == "face_clear":
        return [
            f"graphics cover {'the speaker' if side == '' else 'another face'} in {qa[key]} frames. Move them away from the face or put them on the back layer"
            for side, key in (("", "face_covered_frames_over_2pct"), ("s", "faces_covered_frames_over_2pct"))
            if qa.get(key)
        ] or ["it is not known whether graphics cover a face"]
    if name == "inside_safe":
        return [f"graphics reach out of the safe area in {qa.get('frames_with_graphics_outside_safe', 'some')} frames, where the app or the screen edge can hide them. Move them inwards or make them smaller"]
    if name == "loudness_in_band":
        if rec.get("loudness_lufs") is None:
            return ["the video has no sound that can be measured. If it is meant to be silent, build it with --allow-silent"]
        return [f"the sound has {rec['loudness_lufs']} LUFS and a true peak of {rec.get('true_peak_dbtp')} dBTP. Allowed is -16 to -12 LUFS and at most {TRUE_PEAK_MAX} dBTP. Check the sound of the clip and the gain of the effects"]
    if name == "no_black_or_freeze":
        return [f"the picture is black or frozen {rec['black_or_freeze_events']} times. Cut these parts out of the clip, or list black that is wanted under \"black\" in the plan"]
    if name == "no_flash_hazard":
        if flash.get("verdict") == "FAIL":
            return ["the picture flashes in a way that can cause seizures. Take out or soften flashes and fast cuts between dark and bright"]
        return [f"the flashing check gave no result ({flash.get('error') or flash.get('verdict')}), so the video counts as not safe"]
    if name == "speech_dominant":
        if rec.get("has_speech") is not True:
            return [f"there are {rec.get('n_words')} spoken words but the clip has no sound. Prepare the clip again from a file with sound"]
        if rec.get("speech_minus_sfx_lu") is None:
            return ["the loudness of the speech could not be measured, probably because the clip is too quiet or too short"]
        return [f"speech is {rec['speech_minus_sfx_lu']} LU louder than effects and music, and {SPEECH_OVER_SFX_MIN_LU:g} are needed. Lower the gain of the effects or leave the music out"]
    if name == "no_black_edges":
        return [f"the camera move shows the edge of the picture in {rec['camera_edge_frames']} frames. Raise overscan under \"camera\" in the plan, or move and shake less"]
    if name == "uncluttered":
        out = []
        if (rec.get("max_concurrent_graphics") or 0) > MAX_CONCURRENT:
            busy = rec.get("busiest") or {}
            out.append(f"{rec['max_concurrent_graphics']} graphics are visible at once ({', '.join(busy.get('ids') or []) or 'see the plan'} at {busy.get('t')} s). Allowed are {MAX_CONCURRENT}. Let some of them end earlier")
        return out + [f"{c['ids'][0]} and {c['ids'][1]} cover each other at {c['t']} s. End one before the other starts, or move one" for c in rec.get("covering") or []]
    out = []
    if text.get("min_px") is not None and text["min_px"] < text["required_px"]:
        out.append(f"{text.get('smallest_id', 'a text')} is {text['min_px']:g} px high, at least {text['required_px']:g} px can be read on a phone. Give it a larger size")
    return out + [f"{c['id']}: the text \"{c['text']}\" is cut off at {c['t']} s. Shorten it, or make the element smaller or move it inwards" for c in text.get("clipped") or []]


def gates(rec: dict, *, allow_silent: bool | None = None) -> dict:
    """The twelve checks. A check without a measurement is NOT_RUN and counts as not passed."""
    qa = rec.get("qa") or {}
    fl = rec.get("flash_screen") or {}
    txt = rec.get("text") or {}
    sync = rec.get("sync")
    speech_applicable = rec.get("has_speech") is not False
    eff_allow_silent = bool(rec.get("allow_silent")) if allow_silent is None else bool(allow_silent)
    silent_allowed = eff_allow_silent and rec.get("loudness_mode") == "silent_no_audio"

    def known(where: dict, *names: str) -> bool:
        return all(where.get(n) is not None for n in names)

    # name: (was it measured, is it good, what was measured, what is allowed)
    checks: dict[str, tuple[bool, bool, object, str]] = {
        "plan_valid": (True, rec.get("plan_errors") == [], len(rec.get("plan_errors") or []), "0 plan/approval/asset errors"),
        "frames_match": (
            known(rec, "frames_in_file"),
            isinstance(rec.get("frames_expected"), int) and rec["frames_expected"] > 0 and rec.get("frames_in_file") == rec["frames_expected"],
            {"expected": rec.get("frames_expected"), "actual": rec.get("frames_in_file")},
            "frames_in_file == frames_expected > 0",
        ),
        "sync_ok": (
            isinstance(sync, list),
            all(r["ok"] for r in sync or []),
            [r.get("offset_ms") for r in sync] if isinstance(sync, list) else None,
            f"-{int(LEAD_MAX_S * 1000)}ms .. +{LAG_MAX_FRAMES} frame",
        ),
        "face_clear": (
            known(qa, "face_covered_frames_over_2pct"),
            qa.get("face_covered_frames_over_2pct") == 0 and (not qa.get("faces_measured") or qa.get("faces_covered_frames_over_2pct", 1) == 0),
            {
                "speaker_over_2pct": qa.get("face_covered_frames_over_2pct"),
                "faces_measured": qa.get("faces_measured"),
                "bystander_over_2pct": qa.get("faces_covered_frames_over_2pct"),
            },
            "<= 2% overlap across all face frames",
        ),
        "inside_safe": (
            known(qa, "graphics_px_outside_safe_max"),
            qa.get("graphics_px_outside_safe_max") == 0,
            qa.get("graphics_px_outside_safe_max"),
            "0 opaque pixels outside aspect safe rect",
        ),
        "loudness_in_band": (
            "loudness_lufs" in rec,  # None is a result: there is no sound
            silent_allowed or (known(rec, "loudness_lufs", "true_peak_dbtp") and -16.0 <= rec["loudness_lufs"] <= -12.0 and rec["true_peak_dbtp"] <= TRUE_PEAK_MAX),
            {"lufs": rec.get("loudness_lufs"), "true_peak_dbtp": rec.get("true_peak_dbtp")},
            "skipped (--allow-silent)" if silent_allowed else f"-16.0..-12.0 LUFS and <= {TRUE_PEAK_MAX} dBTP",
        ),
        "no_black_or_freeze": (known(rec, "black_or_freeze_events"), rec.get("black_or_freeze_events") == 0, rec.get("black_or_freeze_events"), "0 unplanned black or freeze events"),
        "no_flash_hazard": (known(fl, "verdict"), fl.get("verdict") == "PASS", fl.get("verdict"), "BT.1702-3 / WCAG 2.2 SC 2.3.1 screening PASS"),
        "speech_dominant": (
            known(rec, "has_speech") and (not speech_applicable or "speech_minus_sfx_lu" in rec),
            (rec.get("speech_minus_sfx_lu") or -99.0) >= SPEECH_OVER_SFX_MIN_LU if speech_applicable else rec.get("n_words") == 0,
            rec.get("speech_minus_sfx_lu") if speech_applicable else rec.get("n_words"),
            f">= +{SPEECH_OVER_SFX_MIN_LU} LU over SFX+music (or n_words==0 when silent)",
        ),
        "no_black_edges": (known(rec, "camera_edge_frames"), rec.get("camera_edge_frames") == 0, rec.get("camera_edge_frames"), "0 frames showing affine overscan border"),
        "uncluttered": (
            known(rec, "max_concurrent_graphics"),
            (rec.get("max_concurrent_graphics") or 0) <= MAX_CONCURRENT and not rec.get("covering"),
            rec.get("max_concurrent_graphics"),
            f"<= {MAX_CONCURRENT} concurrent overlays, no two panels over each other",
        ),
        "text_readable": (
            bool(txt),
            (txt.get("min_px") is None or txt["min_px"] >= txt["required_px"]) and not txt.get("clipped"),
            txt.get("min_px"),
            f">= {txt.get('required_px')} px on short edge and no text cut off" if txt else ">= 30 px at 1080p",
        ),
    }
    gate_map = {name: ("PASS" if good else "FAIL") if measured else "NOT_RUN" for name, (measured, good, _, _) in checks.items()}
    if silent_allowed:
        gate_map["loudness_in_band"] = "SKIPPED"
    applicable = {"speech_dominant": speech_applicable, "loudness_in_band": not silent_allowed}
    details = {
        name: {"status": gate_map[name], "applicable": applicable.get(name, True), "measured": measured, "threshold": allowed}
        for name, (_, _, measured, allowed) in checks.items()
    }

    reasons = [f"{name}: {why}" for name, status in gate_map.items() if status == "FAIL" for why in why_failed(rec, name)]
    not_run = [name for name, status in gate_map.items() if status == "NOT_RUN"]
    if not_run and gate_map["plan_valid"] == "FAIL":
        reasons.append("The other checks did not run, because no video was made.")
    else:
        reasons += [f"{name}: this check did not run, so it does not count as passed. Build the video again" for name in not_run]

    warnings = [w for w in (rec.get("warnings") or []) if not w.startswith(("face_clear:", "loudness_in_band:"))]
    if gate_map["face_clear"] != "NOT_RUN":
        if not qa.get("faces_measured"):
            warnings.append("face_clear: faces not measured; passer-by check did not run")
        elif qa.get("faces_found") == 0:
            warnings.append("face_clear: face detector found no face; treat as unmeasured")
    if silent_allowed:
        warnings.append("loudness_in_band: skipped under allow_silent (no audio stream)")
    passed = set(gate_map.values()) <= {"PASS", "SKIPPED"}
    return {
        "gates": gate_map,
        "gate_details": details,
        "verification_scope": "offline_automated",
        "status": ("OFFLINE_VERIFIED_WITH_SKIPS" if silent_allowed else "OFFLINE_VERIFIED") if passed else "FAIL",
        "reasons": reasons,
        "warnings": warnings,
    }
