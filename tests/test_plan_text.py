"""Text presets: what a viewer can read, measured on real stills of the graphics page."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from PIL import Image, ImageChops, ImageDraw

from eyecanndy import __main__ as cli
from eyecanndy import autoplan, core, station
from eyecanndy.errors import UserError

HERE = Path(autoplan.__file__).resolve().parent
PROFILE = json.loads((HERE / "styles" / "profile.json").read_text(encoding="utf-8"))
PRESETS = ("fast", "story", "tutorial", "news", "kinetic", "glow", "ring", "luxe")
SIZES = [(1080, 1920), (1080, 1350), (1080, 1080), (1920, 1080)]
SPEECH = {
    "en": (
        "Congratulations, you found the best kitchen in Brooklyn. We never charge extra for installation. "
        "It opens March 10th at 9 AM. Internationalization brought us 1,299 customers. Call us today."
    ),
    "tr": (
        "Merhaba, sürdürülebilirlik bizim için çok önemli. Bu daire gerçekten muhteşem görünüyor bugün. "
        "Fiyatı 4.250.000 TL. Açılış 10 Mart günü. Çekoslovakyalılaştıramadıklarımızdan mısınız?"
    ),
}
MORE_SPEECH = (
    "So, what is it? This is the best kitchen, by far, we have ever built. And it costs $1,299 today. No, no, not that one. Now, call us, okay? We are open.",
    "Evet, hayır, belki, bilmiyorum. Bu, şu, o, hepsi burada. Peki, ne zaman? Yarın, sabah, erken. Fiyatı 4.250.000 TL. Bizi arayın.",
    "We have three bedrooms, two baths, a pool and a garden. The open house is on March 12th at 2 PM. Do not wait. Send me a message.",
)
TIMES = {"t", "t0", "t_in", "t_out", "t_mark", "outline_at", "strike_at", "click_at"}


def said(text: str, start: float = 0.15, pace: float = 1.0) -> list[dict]:
    """The words with natural times: long words take longer, and a pause follows a sentence."""
    out, t = [], start
    for token in text.split():
        length = pace * max(0.14, 0.055 * len(token) + 0.06)
        out.append({"w": token, "t0": round(t, 3), "t1": round(t + length, 3)})
        t += length + 0.02 + (0.28 if token[-1] in ".!?" else 0.12 if token[-1] in ",;:" else 0.0)
    return out


def speaker(size: tuple[int, int]) -> dict:
    w, h = size
    return {"head_top": round(0.18 * h), "bottom": round(0.95 * h), "cx": round(0.5 * w), "face_rows": [round(0.2 * h), round(0.42 * h)], "probe": round(0.28 * h)}


def outline(size: tuple[int, int]) -> Image.Image:
    """A head and shoulders where speaker() says they are, as wide as a head of this height is."""
    who = speaker(size)
    chin, cx = who["face_rows"][1], who["cx"]
    half = max(0.125 * min(size), 0.36 * (chin - who["head_top"]))
    m = Image.new("L", size, 0)
    d = ImageDraw.Draw(m)
    d.ellipse([cx - half, who["head_top"], cx + half, chin], fill=255)
    d.rounded_rectangle([cx - 2.2 * half, chin, cx + 2.2 * half, size[1]], radius=60, fill=255)
    return m


def plan(preset: str, words: list[dict], size: tuple[int, int] = (1080, 1920), fps: float = 30.0, tail: float = 0.4, person: dict | None = None, profile: dict | None = None, **kw) -> dict:
    n = round((words[-1]["t1"] + tail) * fps)
    return autoplan.make_plan(words, n, fps, size, person or speaker(size), {**PROFILE, "format": preset, "year": 2026, **(profile or {})}, **kw)


def rows(e: dict) -> list[tuple[str, float, float]]:
    """(text, type size, time) of everything written in an element."""
    if e["type"] == "lead":
        return [(" ".join(x["w"] for x in e["words"]), e["size"], max(x["t0"] for x in e["words"]))]
    if e["type"] == "ring":
        return [(x["text"], e["size"], x["t"]) for x in e["words"]]
    if e["type"] in ("word", "pill"):
        return [(e["text"], e.get("size", 34), e["t_in"])]
    return [(x["text"], x.get("size", 34), x["t"]) for x in e.get("lines", []) + e.get("items", [])]


def moments(p: dict) -> list[float]:
    """When every large text and the widest caption are fully on screen, and the largest one while it leaves."""
    texts = sorted((e for e in p["elements"] if rows(e)), key=lambda e: -max(len(t) * s for t, s, _ in rows(e)))
    texts = [e for e in texts if e["type"] != "lead"] + [e for e in texts if e["type"] == "lead"][:1]
    at = [min(max(t for _, _, t in rows(e)) + 0.14, e["t_out"] - 0.02) for e in texts if e["type"] != "ring"]
    at += [e["t_out"] - 0.12 for e in texts[:1]]
    at += [e["t_in"] + q * (e["t_out"] - e["t_in"]) for e in texts if e["type"] == "ring" for q in (0.2, 0.4, 0.6, 0.8)]
    return sorted({round(max(0.0, t), 3) for t in at})


def later(node, dt: float):
    """The same element, moved in time."""
    if isinstance(node, list):
        return [later(x, dt) for x in node]
    if isinstance(node, dict):
        return {k: round(v + dt, 4) if k in TIMES and isinstance(v, (int, float)) else later(v, dt) for k, v in node.items()}
    return node


def draw(jobs: list[tuple[dict, list[float]]], out: Path) -> Iterator[tuple[dict, float, Image.Image, Image.Image]]:
    """(plan, time, back layer, front layer) for several plans of one size, drawn in one run of the browser."""
    elements, times, at = [], [], 0.0
    for n, (p, ts) in enumerate(jobs):
        elements += [{**later(e, at), "id": f"p{n}_{e['id']}"} for e in p["elements"]]
        times += [round(at + t, 4) for t in ts]
        at += p["duration"] + 1.0
    first = jobs[0][0]
    out.mkdir(parents=True, exist_ok=True)
    page = {**first, "elements": elements, "duration": at, "n_frames": round(at * first["fps"]), "track": []}
    (out / "plan.json").write_text(json.dumps(page), encoding="utf-8")
    cmd = ["node", str(HERE / "render.js"), str(out / "plan.json"), str(out), "back,front", "--times=" + ",".join(map(str, times))]
    r = subprocess.run(cmd, check=False, capture_output=True, text=True, cwd=HERE, env=station.node_env(HERE))
    assert r.returncode == 0, r.stderr[-1500:]
    for k, (p, t) in enumerate(((p, t) for p, ts in jobs for t in ts), 1):
        yield p, t, Image.open(out / "back" / f"{k:05d}.png").convert("RGBA"), Image.open(out / "front" / f"{k:05d}.png").convert("RGBA")


def ink(alpha: Image.Image) -> int:
    return core._count(core._mask(alpha))


def bands(e: dict) -> Iterator[tuple[str, int, int]]:
    """(text, top, bottom) of every row of an element."""
    if e["type"] == "word":
        yield e["text"], round(e["y"] - e["size"] / 2), round(e["y"] + e["size"] / 2)
        return
    tall = [0.96 * ln["size"] + 4 for ln in e["lines"]]
    y = e["y"] - (sum(tall) + 4 * (len(tall) - 1)) / 2
    for ln, one in zip(e["lines"], tall, strict=True):
        yield ln["text"], round(y), round(y + one)
        y += one + 4


def pink(img: Image.Image) -> Image.Image:
    """The cell of the marked day in the calendar."""
    r, g, b, a = img.split()
    near = [c.point(lambda v, want=want: 255 if abs(v - want) < 12 else 0) for c, want in ((r, 255), (g, 79), (b, 139))]
    return ImageChops.darker(ImageChops.darker(near[0], near[1]), ImageChops.darker(near[2], a))


def measure(size: tuple[int, int], out: Path) -> dict:
    """Everything the tests below ask about one frame size: numbers only, so the pictures need not stay in memory."""
    who = outline(size)
    found: dict = {"outside": [], "hidden": [], "days": []}
    jobs = [(p, moments(p)) for preset in PRESETS for text in SPEECH.values() for p in [plan(preset, said(text), size)]]
    for p, t, back, front in draw(jobs, out):
        if any(e.get("t_mark", t) + 0.2 < t < e["t_out"] - 0.3 for e in p["elements"]):
            day = pink(back)
            found["days"].append((p["format"], t, ink(day), ink(ImageChops.subtract(day, who))))
        back, front = back.getchannel("A"), front.getchannel("A")
        on = [e for e in p["elements"] if e["t_in"] <= t < e["t_out"]]
        px = core.outside_safe(core.camera_alpha(ImageChops.lighter(back, front), p["camera"], t), tuple(p["qa"]["safe"]))
        if px:
            found["outside"].append((p["format"], t, px, [r[0] for e in on for r in rows(e)]))
        seen = ImageChops.subtract(back, who)
        for e in (e for e in on if e["layer"] == "back" and e["type"] in ("word", "combo")):
            for text, top, bottom in bands(e):
                box = (0, max(0, top), size[0], min(size[1], bottom))
                whole = ink(back.crop(box))
                if whole and ink(seen.crop(box)) < 0.4 * whole:
                    found["hidden"].append((p["format"], t, text))
    return found


@pytest.fixture(scope="module")
def shots(tmp_path_factory) -> dict:
    root = tmp_path_factory.mktemp("stills")
    with ThreadPoolExecutor(len(SIZES)) as pool:
        return dict(zip(SIZES, pool.map(lambda s: measure(s, root / f"{s[0]}x{s[1]}"), SIZES), strict=True))


by_size = pytest.mark.parametrize("size", SIZES, ids=lambda s: f"{s[0]}x{s[1]}")


@by_size
def test_no_letter_leaves_the_safe_area(shots, size) -> None:
    assert shots[size]["outside"] == []


@by_size
def test_what_stands_behind_the_speaker_can_still_be_read(shots, size) -> None:
    """Of every line behind the speaker, at least two fifths are seen beside the head."""
    assert shots[size]["hidden"] == []


@by_size
def test_the_marked_day_of_the_calendar_is_seen(shots, size) -> None:
    days = shots[size]["days"]
    assert {fmt for fmt, *_ in days} == {"kinetic", "glow", "ring"}
    assert all(seen >= 0.95 * drawn > 500 for _, _, drawn, seen in days), days


@by_size
def test_the_calendar_stands_left_where_its_month_can_be_read(size) -> None:
    """The name of the month is at the left of the card. Only days at the end of the week need the other side.

    On a tall frame the apps take so much of the sides that a day in the middle of the week would be behind the head.
    The captions say the date there, and no card is shown."""
    for day in range(9, 16):  # Monday to Sunday, 9 to 15 March 2026
        for who in (speaker(size), {**speaker(size), "cx": round(0.6 * size[0])}):
            p = plan("kinetic", said(f"We open the doors on March {day}th and stay open."), size, person=who)
            cal = next((e for e in p["elements"] if e["type"] == "calendar"), None)
            if cal is None:
                assert size == (1080, 1920) and day >= 12, day
                continue
            head = 0.375 * (who["face_rows"][1] - who["head_top"])
            cell = [cal["x"] + 57 * (day - 9 - 3) + dx for dx in (-24, 24)]
            assert cell[1] < who["cx"] - head or cell[0] > who["cx"] + head, (day, cal["x"])
            assert cal["x"] < who["cx"] or day >= 12, (day, cal["x"])


@pytest.mark.parametrize("preset", ["kinetic", "glow", "ring", "luxe"])
def test_every_line_stands_out_from_a_white_wall_or_shirt(preset) -> None:
    for text in (*SPEECH.values(), *MORE_SPEECH):
        for e in plan(preset, said(text))["elements"]:
            if e["type"] == "combo":
                assert all(ln.get("glow") for ln in e["lines"]), rows(e)


def test_the_repair_step_only_makes_things_smaller() -> None:
    """Text that leaves the safe area is not helped by larger type, not even when it is already below the readable size."""
    p = {
        "size": [1080, 1920],
        "elements": [
            {"id": "a", "type": "lead", "size": 28, "y": 900, "words": []},
            {"id": "b", "type": "word", "size": 26, "maxWidth": 400, "y": 400},
            {"id": "c", "type": "combo", "maxWidth": 900, "lines": [{"size": 24}, {"size": 200}]},
            {"id": "d", "type": "ring", "radius": 100},
            {"id": "e", "type": "ad_widget", "w": 200, "h": 100},
        ],
    }
    new = autoplan.repair(p, {"gates": {"inside_safe": "FAIL"}, "text": {"required_px": 30.0}})
    for was, now in zip(p["elements"], new["elements"], strict=True):
        for key in ("size", "maxWidth", "radius", "w", "h"):
            assert now.get(key, 0) <= was.get(key, 0), (was["id"], key)
    assert [ln["size"] for ln in new["elements"][2]["lines"]] == [24, 176]


def letters(text: str) -> str:
    return "".join(c for c in core.fold_key(text) if c.isalnum())


def written(p: dict) -> list[str]:
    """Every word a viewer can read beside the pills. A big word behind the head that the captions repeat does not count."""
    text = [r[0] for e in p["elements"] if e["type"] not in ("word", "pills") for r in rows(e)]
    return [letters(t) for x in text for t in x.split()]


def on_pills(p: dict, w: dict) -> bool:
    """Luxe shows facts on pills in place of captions: "March 12th" and "2 PM", without the "at" between them."""
    for its in (e["items"] for e in p["elements"] if e["type"] == "pills"):
        first, last = its[0]["t"], its[-1]["t"]
        if first <= w["t0"] <= last or (last < w["t0"] < last + 1.5 and letters(w["w"])[:3] in letters(its[-1]["text"])):
            return True
    return False


@pytest.mark.parametrize("pace", [1.0, 0.7, 0.5])
@pytest.mark.parametrize("size", [(1080, 1920), (1080, 1080)], ids=lambda s: f"{s[0]}x{s[1]}")
@pytest.mark.parametrize("preset", PRESETS)
def test_no_spoken_word_is_left_out(preset, size, pace) -> None:
    for text in (*SPEECH.values(), *MORE_SPEECH):
        words = said(text, pace=pace)
        p = plan(preset, words, size)
        there = written(p)
        for w in (w for w in words if not on_pills(p, w)):
            assert letters(w["w"]) in there, f"{w['w']!r} at {w['t0']} s is not shown"
            there.remove(letters(w["w"]))


@pytest.mark.parametrize("pace", [1.0, 0.7, 0.5])
@pytest.mark.parametrize("preset", PRESETS)
def test_captions_stay_long_enough_to_be_read(preset, pace) -> None:
    for text in (*SPEECH.values(), *MORE_SPEECH):
        p = plan(preset, said(text, pace=pace))
        for e in p["elements"]:
            if e["type"] == "lead":
                assert e["t_out"] - e["t_in"] >= 0.45, rows(e)
                # A word rises for 0.12 s after its time, then all of them stand still before the caption fades.
                assert max(x["t0"] for x in e["words"]) + 0.12 + 0.15 <= e["t_out"] - e["dur_out"], rows(e)


@by_size
def test_only_large_type_stands_behind_the_head(size) -> None:
    """The head covers too many letters of small type to guess the word. Where the captions repeat it, large is enough."""
    who = speaker(size)
    head = 0.75 * (who["face_rows"][1] - who["head_top"])
    for preset in PRESETS:
        for text in SPEECH.values():
            for e in plan(preset, said(text), size)["elements"]:
                if e["layer"] == "back" and e["type"] in ("word", "combo") and e["y"] + rows(e)[-1][1] / 2 > who["head_top"]:
                    least = 0.06 * min(size) if e["type"] == "word" else head / 4
                    assert all(px >= least and "…" not in shown for shown, px, _ in rows(e)), (preset, rows(e))


def test_a_word_too_long_to_be_large_is_a_caption_in_luxe() -> None:
    p = plan("luxe", said(SPEECH["tr"]))
    captions = [r[0] for e in p["elements"] if e["type"] == "lead" for r in rows(e)]
    assert any("Çekoslovakyalılaştıramadıklarımızdan" in c for c in captions)
    assert all(px >= 0.069 * 1080 for e in p["elements"] if e["type"] == "combo" for _, px, _ in rows(e))


def test_a_pop_is_heard_only_with_a_word_that_is_seen() -> None:
    for preset in ("story", "fast", "tutorial"):
        for text in SPEECH.values():
            p = plan(preset, said(text))
            assert [s["t"] for s in p["sfx"] if s["kind"] == "pop"] == [e["t_in"] for e in p["elements"] if e["type"] == "word"]


def test_a_preset_named_only_in_the_brief_is_drawn_whole() -> None:
    """The profile says story, the brief says ring: the ring must be there, not only its camera."""
    p = plan("story", said(SPEECH["en"]), direction={"format": "ring"})
    assert p["format"] == "ring" and any(e["type"] == "ring" for e in p["elements"])


def test_an_unknown_niche_is_an_error_that_lists_the_known_ones() -> None:
    assert autoplan.suggest("realtor")[0] == "realtor_3d"
    with pytest.raises(UserError, match="emlakci.*creator, educator, marketer, podcaster, product, realtor"):
        autoplan.suggest("emlakci")


# --- eyecanndy plan ---------------------------------------------------------------------------


@pytest.fixture
def words_file(tmp_path: Path) -> Path:
    path = tmp_path / "words.json"
    path.write_text(json.dumps(said("We built a new kitchen in Brooklyn.", start=0.5)), encoding="utf-8")
    return path


def test_plan_picks_the_size_of_the_preset_that_is_used(tmp_path, words_file) -> None:
    out, brief = tmp_path / "plans" / "plan.json", tmp_path / "brief.md"
    brief.write_text("Format: podcast_16x9\n", encoding="utf-8")

    def made(*more: str) -> tuple[str, list[int]]:
        assert cli.main(["plan", str(words_file), str(out), "--duration", "4", *more]) == 0
        p = json.loads(out.read_text(encoding="utf-8"))
        return p["format"], p["size"]

    assert made() == ("story", [1080, 1920])
    assert made("--yon", str(brief)) == ("podcast_16x9", [1920, 1080])
    assert made("--yon", str(brief), "--format", "news") == ("news", [1080, 1920])
    assert made("--yon", str(brief), "--size", "1280x720") == ("podcast_16x9", [1280, 720])


@pytest.mark.parametrize(
    ("args", "says"),
    [
        (["--size", "abc"], "1080x1920"),
        (["--size", "1080"], "1080x1920"),
        (["--size", "0x0"], "at least 128"),
        (["--size", "271x481"], "even"),
        (["--fps", "0"], "1 to 120"),
        (["--fps", "nan"], "1 to 120"),
        (["--duration", "-3"], "length of the clip"),
        (["--duration", "nan"], "length of the clip"),
        (["--duration", "1"], "the clip is only 1 s long"),
        (["--format", "podcast_16x9", "--size", "1080x1920"], "wide frame"),
        (["--yon", "missing.md"], "missing.md"),
    ],
)
def test_plan_says_what_is_wrong_and_writes_nothing(tmp_path, words_file, capsys, args, says) -> None:
    out = tmp_path / "plan.json"
    assert cli.main(["plan", str(words_file), str(out), "--duration", "4", *args]) == 2
    err = capsys.readouterr().err.strip()
    assert says in err and "\n" not in err and err.startswith("eyecanndy plan: ")
    assert not out.exists()


@pytest.mark.parametrize(
    ("content", "says"),
    [
        ("not json", "not valid JSON"),
        ('{"text": 5}', "a list of words"),
        ('[{"word": "Hello", "start": 0, "end": 1}]', "word 1"),
        ('[{"w": "b", "t0": 2, "t1": 2.4}, {"w": "a", "t0": 1, "t1": 1.4}]', "word 2"),
        ('[{"w": "a", "t0": 1, "t1": 0.4}]', "word 1"),
    ],
)
def test_plan_refuses_a_wrong_words_file(tmp_path, capsys, content, says) -> None:
    words, out = tmp_path / "w.json", tmp_path / "plan.json"
    words.write_text(content, encoding="utf-8")
    assert cli.main(["plan", str(words), str(out), "--duration", "4"]) == 2
    assert says in capsys.readouterr().err and not out.exists()
    assert cli.main(["plan", str(words), str(words), "--duration", "4"]) == 2
    assert words.read_text(encoding="utf-8") == content, "the words are never overwritten"


def test_plan_tells_what_it_left_out(tmp_path, words_file, capsys) -> None:
    out, brief = tmp_path / "plan.json", tmp_path / "brief.md"
    brief.write_text("Headline: A new kitchen\nWidgets: banana\n", encoding="utf-8")
    assert cli.main(["plan", str(words_file), str(out), "--duration", "4", "--format", "story", "--yon", str(brief)]) == 0
    got = capsys.readouterr()
    assert got.out.strip() == str(out) and "Widgets: banana" in got.err and "Headline" in got.err


def test_a_clip_without_words_gets_a_plan_and_a_note_when_it_stays_empty(tmp_path, capsys) -> None:
    words, out = tmp_path / "w.json", tmp_path / "plan.json"
    words.write_text("[]", encoding="utf-8")
    for preset in PRESETS:
        assert cli.main(["plan", str(words), str(out), "--duration", "3", "--format", preset]) == 0
        assert "no words" in capsys.readouterr().err
