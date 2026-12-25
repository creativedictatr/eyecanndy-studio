"""Text is never cut, panels that hide each other are named, and the drawing page only sees its own files."""

from __future__ import annotations

import base64
import hashlib
import http.server
import json
import shutil
import subprocess
import threading
from pathlib import Path

import pytest
from PIL import Image, ImageChops

from eyecanndy import __main__ as cli
from eyecanndy import autoplan, build, core, station

PKG = Path(build.__file__).parent
LONG = "Donaudampfschifffahrtsgesellschaft"


def _el(name: str, kind: str, x: float, y: float, /, **more) -> dict:
    return {"id": name, "type": kind, "layer": "front", "preset": "popIn", "t_in": 0.0, "t_out": 4.0, "x": x, "y": y, **more}


def _plan(*elements: dict, size: tuple[int, int] = (1080, 1920)) -> dict:
    return {"fps": 30, "duration": 4.0, "n_frames": 120, "size": list(size), "elements": list(elements)}


def _run(folder: Path, plan: dict, *options: str, layers: str = "front", package: Path = PKG) -> subprocess.CompletedProcess:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    command = ["node", str(package / "render.js"), str(folder / "plan.json"), str(folder / "layers"), layers, *options]
    return subprocess.run(command, check=False, capture_output=True, text=True, env=station.node_env(PKG), cwd=package)


def _draw(folder: Path, plan: dict, *times: float) -> dict:
    r = _run(folder, plan, "--times=" + ",".join(map(str, times or (1.5,))))
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout.strip().splitlines()[-1])["render"]["front"]


def _alpha(folder: Path, number: int = 1) -> Image.Image:
    return Image.open(folder / "layers" / "front" / f"{number:05d}.png").convert("RGBA").getchannel("A").point(lambda v: 255 if v > 200 else 0)


# --- text fits ---------------------------------------------------------------------------------

FITTING = {
    "price on a card": _el("e", "orbit_cards", 540, 900, w=220, h=188, radius=300, cards=[{"badge": "İlan", "title": "Fiyat", "value": "12.500.000 TL"}, {"title": "Konum", "value": "Kadıköy, İstanbul"}]),
    "headline": _el("e", "word", 540, 900, text="Unbelievable-Transformation", size=160),
    "captions": _el("e", "lead", 540, 900, size=60, words=[{"w": w, "t0": 0.0} for w in ["this", "caption", "is", "much", "too", "long", "for", "one", "single", "line"]]),
    "pill": _el("e", "pill", 540, 900, text="Hemen arayın ve bugün yerinizi ayırtın, sınırlı sayıda kontenjan var", icon="phone"),
    "message": _el("e", "bubble", 540, 900, text=f"Merhaba {LONG}{LONG}", t_text=0.0),
    "flying title": _el("e", "text3d", 540, 900, mode="flythrough", size=170, words=[{"text": "Magnificent apartments", "t": 0.0}]),
    "profile": _el("e", "profile", 540, 900, handle="@averylonghandle_here", name="Alexandra Papadopoulou", followers="1,248,200", posts="1,284", click_at=1.0),
    "chat": _el("e", "ad_widget", 540, 900, widget="chat", messages=[{"from": "in", "text": LONG + LONG, "t": 0.0}]),
    "search": _el("e", "ad_widget", 540, 900, widget="searchbar", query="how do I find a house with a garden near the sea in spring"),
    "amount": _el("e", "ad_widget", 540, 900, widget="balance", headline="Yearly", target=123456789012, prefix="$", w=420),
    "chart": _el("e", "ad_widget", 540, 900, widget="bar_chart", bars=[{"label": m, "value": 5} for m in ("September", "October", "November", "December")], w=440),
    "collage": _el("e", "collage_scene", 540, 900, w=640, h=260, headline="WHY THIS HAPPENS SO OFTEN IN VERY BIG CITIES", accent="Evidence first", strips=[{"label": "ACCOUNTABILITY", "caption": "Primary record"}, {"label": "FRAME", "caption": "Verified source"}]),
    "speaker": _el("e", "podcast_frame", 540, 900, w=960, h=152, speaker="Dr. Alexandra Papadopoulou-Montgomery", role="Head of Research", quote="Every claim in this film is tied to evidence that you can check"),
}


@pytest.fixture(scope="module")
def fitted(tmp_path_factory) -> dict:
    """All of them in one browser start: each one alone on the screen for its own quarter of a second."""
    folder = tmp_path_factory.mktemp("fitted")
    elements = [{**json.loads(json.dumps(e)), "id": f"e{k}", "t_in": k * 0.25, "t_out": k * 0.25 + 0.25, "dur_in": 0.01, "dur_out": 0.01} for k, e in enumerate(FITTING.values())]
    report = _draw(folder, _plan(*elements), *(k * 0.25 + 0.125 for k in range(len(elements))))
    return {name: {"cut": [c for c in report["cut"] if c["id"] == f"e{k}"], "px": dict(report["text_px"]).get(f"e{k}"), "alpha": _alpha(folder, k + 1)} for k, name in enumerate(FITTING)}


@pytest.mark.parametrize("name", FITTING)
def test_long_text_gets_smaller_or_a_second_line_and_is_never_cut(fitted: dict, name: str) -> None:
    drawn = fitted[name]
    assert drawn["cut"] == []
    assert drawn["px"] >= core.min_text_px(1080, 1920)
    left, _, right, _ = drawn["alpha"].getbbox()
    assert left > 0 and right < 1080


def test_a_text_that_fits_keeps_its_size(tmp_path: Path) -> None:
    report = _draw(tmp_path, _plan(_el("w", "word", 540, 500, text="Hello", size=96), _el("p", "pill", 540, 900, text="Call today")))
    assert dict(report["text_px"]) == {"w": 96, "p": 34}


def test_a_long_ribbon_text_shows_every_letter(tmp_path: Path) -> None:
    """Letters that only appear late in the text change the picture, so they are drawn."""
    text = "SEA VIEW APARTMENT IN KADIKOY FOR"
    base = {"w": 740, "h": 420, "turns": 1.6}
    for name, end in (("a", " I"), ("b", " W")):
        report = _draw(tmp_path / name, _plan(_el("r", "ribbon3d", 540, 900, text=text + end, **base)), 1.0)
        assert report["cut"] == [] and dict(report["text_px"])["r"] >= 30
    same = ImageChops.difference(_alpha(tmp_path / "a"), _alpha(tmp_path / "b")).getbbox()
    colour = ImageChops.difference(*(Image.open(tmp_path / n / "layers" / "front" / "00001.png").convert("RGB") for n in "ab")).getbbox()
    assert same or colour


def test_a_deck_with_stops_shows_the_text_of_one_card_at_a_time(tmp_path: Path) -> None:
    def deck(*titles: str) -> dict:
        cards = [{"title": title, "value": "145 m²", "t": float(k)} for k, title in enumerate(titles)]
        return _plan(_el("d", "orbit_cards", 540, 900, w=300, h=122, radius=100, zoom=1.5, dur_in=0.01, cards=cards))

    for name, titles in (("a", ("Price", "Area", "Rooms", "Place")), ("b", ("Price", "Floor", "Parks", "Lakes")), ("c", ("Prime", "Area", "Rooms", "Place"))):
        _draw(tmp_path / name, deck(*titles), 0.4, 1.4)
    first, second = ([Image.open(tmp_path / n / "layers" / "front" / f"0000{k}.png").convert("RGBA") for n in "abc"] for k in (1, 2))
    assert ImageChops.difference(first[0], first[1]).getbbox(alpha_only=False) is None, "the cards behind have no text that shows through"
    assert ImageChops.difference(first[0], first[2]).getbbox(alpha_only=False), "the card in front can be read"
    assert ImageChops.difference(second[0], second[1]).getbbox(alpha_only=False), "the next card has come to the front"
    assert ImageChops.difference(second[0], second[2]).getbbox(alpha_only=False) is None


# --- what cannot be repaired is reported ---------------------------------------------------------


def test_text_outside_the_frame_is_reported_with_its_name(tmp_path: Path) -> None:
    report = _draw(tmp_path, _plan(_el("title", "word", 60, 900, text="Hello world", size=120), _el("fine", "word", 540, 500, text="Hello", size=96)))
    assert report["cut"] == [{"id": "title", "text": "Hello world", "t": 1.5}]


def test_two_panels_in_one_place_are_reported_and_apart_or_later_are_not(tmp_path: Path) -> None:
    card = {"widget": "clock", "headline": "Time saved", "value": "2 h", "w": 400}
    a, near, far = _el("a", "ad_widget", 300, 600, **card), _el("near", "ad_widget", 400, 640, **card), _el("far", "ad_widget", 760, 1200, **card)
    assert _draw(tmp_path / "1", _plan(a, near, far))["covering"] == [{"ids": ["a", "near"], "t": 1.5}]
    a["t_out"], near["t_in"] = 2.0, 2.0
    assert _draw(tmp_path / "2", _plan(a, near, far), 1.5, 1.95, 2.05, 2.5)["covering"] == []


@pytest.fixture
def job(tmp_path: Path) -> Path:
    w, h, n = 360, 640, 6
    for i in range(1, n + 1):
        for side, mode, colour in (("frames", "RGB", (20, 60, 140)), ("matte", "L", 0)):
            (tmp_path / "work" / side).mkdir(parents=True, exist_ok=True)
            Image.new(mode, (w, h), colour).save(tmp_path / "work" / side / f"{i:05d}.png")
    (tmp_path / "work" / "words.json").write_text("[]", encoding="utf-8")
    card = {"widget": "clock", "headline": "Time", "value": "2 h", "w": 280, "dur_in": 0.01, "dur_out": 0.01, "t_out": n / 30}
    elements = [_el("one", "ad_widget", 180, 300, **card), _el("two", "ad_widget", 180, 320, **card), _el("late", "word", 4, 560, text="Hello", size=60, dur_in=0.01, dur_out=0.01, t_out=n / 30)]
    plan = {"fps": 30, "duration": n / 30, "size": [w, h], "camera": {"overscan": 1.0}, "elements": elements, "qa": {"face_rows": [60, 200], "safe": [0, 0, w, h]}}
    (tmp_path / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    return tmp_path


def test_the_build_fails_and_names_the_cut_text_and_the_two_panels(job: Path, capsys) -> None:
    assert cli.main(["build", str(job / "work"), str(job / "plan.json"), str(job / "out.mp4"), "--allow-silent"]) == 1
    out, err = capsys.readouterr()
    rec = json.loads(out)
    assert rec["gates"]["uncluttered"] == rec["gates"]["text_readable"] == "FAIL"
    assert "one and two cover each other" in err and 'late: the text "Hello" is cut off' in err


def test_stills_say_the_same_before_the_build(job: Path, capsys) -> None:
    assert cli.main(["stills", str(job / "work"), str(job / "plan.json"), str(job / "s"), "--times=0.05,0.1"]) == 0
    out, err = capsys.readouterr()
    assert len(json.loads(out)) == 2
    assert "one and two cover each other" in err and 'late: the text "Hello" is cut off' in err


# --- nothing is invented -------------------------------------------------------------------------


@pytest.mark.parametrize(("widget", "key"), [("balance", "target"), ("clock", "value"), ("searchbar", "query"), ("chat", "messages"), ("comments", "items"), ("bar_chart", "bars")])
def test_a_widget_without_its_values_is_refused(widget: str, key: str) -> None:
    plan = {"fps": 30, "duration": 4.0, "size": [1080, 1920], "elements": [_el("w", "ad_widget", 540, 900, widget=widget)], "qa": {"face_rows": [300, 700], "safe": [60, 60, 1020, 1800]}}
    assert [e for e in core.validate_plan(plan, 120, 0) if e.startswith("w: ") and key in e]


def test_the_page_holds_no_sample_numbers() -> None:
    page = (PKG / "comp.html").read_text(encoding="utf-8")
    assert not [s for s in ("48.2K", "48200", "4.2h", "Monthly Revenue", "Retention Lift", "high-ticket", "STUDIO FLOW", "@viewer") if s in page]


# --- the page only sees its own files --------------------------------------------------------------


@pytest.mark.parametrize("change", [{"radius": "9'><img src=x>"}, {"x": "10px"}, {"words": [{"text": "A", "t": "0;"}]}])
def test_text_in_the_place_of_a_number_never_reaches_the_page(tmp_path: Path, change: dict) -> None:
    r = _run(tmp_path, _plan(_el("h", "text3d", 540, 900, mode="ring", **{"words": [{"text": "A", "t": 0.0}], **change})), "--at=1")
    key = "t" if "words" in change else next(iter(change))
    assert r.returncode == 1 and r.stderr.strip() == f"h: {key} must be a number"


@pytest.mark.parametrize("change", [{"size": [1080, "1920"]}, {"fps": 0}])
def test_a_plan_without_a_usable_size_or_rate_gets_one_line(tmp_path: Path, change: dict) -> None:
    r = _run(tmp_path, {**_plan(), **change}, "--at=1")
    assert r.returncode == 1 and len(r.stderr.strip().splitlines()) == 1 and "the plan needs a" in r.stderr


def test_a_missing_font_is_explained(tmp_path: Path) -> None:
    package = tmp_path / "package"
    shutil.copytree(PKG, package, ignore=shutil.ignore_patterns("__pycache__", "*.py"))
    fonts = [p for p in package.rglob("*") if p.suffix in (".ttf", ".otf", ".woff2")]
    assert fonts
    for font in fonts:
        font.unlink()
    r = _run(tmp_path / "job", _plan(), "--at=1", package=package)
    assert r.returncode == 1 and "font" in r.stderr and len(r.stderr.strip().splitlines()) == 1


def test_a_page_that_tries_to_leave_the_machine_reaches_nobody(tmp_path: Path) -> None:
    """The page is ours, so this changes a copy of it: windows, requests, sockets and workers must all be stopped."""
    asked: list[str] = []

    class Listener(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            asked.append(self.path)
            self.send_response(200)
            self.end_headers()

        def log_message(self, *args) -> None:
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Listener)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    package = tmp_path / "package"
    shutil.copytree(PKG, package, ignore=shutil.ignore_patterns("__pycache__", "*.py"))
    page = package / "comp.html"
    host = f"127.0.0.1:{server.server_port}"
    attack = f"""<script>
      window.open('http://{host}/popup'); new Image().src = 'http://{host}/image'; fetch('http://{host}/fetch').catch(() => 0);
      try {{ new WebSocket('ws://{host}/socket'); }} catch (e) {{}}
      const a = document.createElement('a'); a.href = 'http://{host}/download'; a.download = 'x'; a.click();
    </script></body>"""
    # Without the page's own rules, so that the browser settings are what is tested.
    text = page.read_text(encoding="utf-8")
    start = text.index("<meta http-equiv=\"Content-Security-Policy\"")
    page.write_text((text[:start] + text[text.index(">", start) + 1 :]).replace("</body>", attack), encoding="utf-8")
    try:
        _run(tmp_path / "job", _plan(_el("w", "word", 540, 900, text="Hello", size=96)), "--times=0.5,1,1.5", package=package)
    finally:
        server.shutdown()
    assert asked == []


def test_the_page_runs_only_its_own_script(tmp_path: Path) -> None:
    """After a change to the script, put the value from this message into script-src of comp.html."""
    page = (PKG / "comp.html").read_text(encoding="utf-8")
    script = page[page.index("<script>") + len("<script>") : page.index("</script>")]
    value = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
    policy = page[page.index("script-src") :].split(";")[0]
    assert policy == f"script-src 'sha256-{value}'"

    package = tmp_path / "package"
    shutil.copytree(PKG, package, ignore=shutil.ignore_patterns("__pycache__", "*.py"))
    foreign = "<script>document.body.style.background = 'red'</script><img src=x onerror=\"document.body.style.background = 'red'\"></body>"
    (package / "comp.html").write_text(page.replace("</body>", foreign), encoding="utf-8")
    assert _run(tmp_path / "job", _plan(), "--at=1", package=package).returncode == 0
    assert Image.open(tmp_path / "job" / "layers" / "front" / "00001.png").convert("RGBA").getpixel((540, 960)) == (0, 0, 0, 0)


# --- stills are frames of the video ------------------------------------------------------------------


def test_a_single_still_looks_like_the_same_frame_of_the_video(tmp_path: Path) -> None:
    spoken = ["Our", "price", "is", "420", "and", "the", "view", "is", "amazing"]
    words = [{"w": w, "t0": 0.05 + 0.2 * i, "t1": 0.2 + 0.2 * i} for i, w in enumerate(spoken)]
    person = {"head_top": 97, "bottom": 529, "cx": 480, "face_rows": [108, 227], "probe": 135}
    plan = autoplan.make_plan(words, 60, 30.0, (960, 540), person, {"format": "podcast_16x9", "year": 2026})
    plan["n_frames"] = 60
    assert _run(tmp_path / "all", plan, layers="back,front").returncode == 0
    assert _run(tmp_path / "one", plan, f"--at={45 / 30:.6f}", layers="back,front").returncode == 0
    for side in ("back", "front"):
        seen = []
        for name, number in (("all", 46), ("one", 1)):
            picture = Image.new("RGBA", (960, 540), (90, 90, 90, 255))
            picture.alpha_composite(Image.open(tmp_path / name / "layers" / side / f"{number:05d}.png").convert("RGBA"))
            seen.append(picture.convert("RGB"))
        far = max(sum(band.histogram()[11:]) for band in ImageChops.difference(*seen).split())
        assert far <= 10, f"{far} pixels of the {side} layer differ by more than 10 levels"
