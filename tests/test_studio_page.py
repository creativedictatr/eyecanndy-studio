"""The preset library page, used in a real browser with the keyboard, and `eyecanndy studio run` with what it saves."""

from __future__ import annotations

import json
import re
import shlex
import shutil
import subprocess
from pathlib import Path

import pytest

from eyecanndy import __main__ as cli
from eyecanndy import (
    atlas_bridge,
    autoedit,
    autoplan,
    media,
    preflight,
    station,
    studio,
)

BROWSER = shutil.which("node") and preflight.renderer_problem() is None
needs_browser = pytest.mark.skipif(not BROWSER, reason="needs Node.js with Playwright and Chromium")


def _clip(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=25:d=1", "-pix_fmt", "yuv420p", str(path)], check=True)
    return path


def _browse(page: Path, body: str, width: int = 1440) -> dict:
    """Run `body` in Chromium; it fills `out`. A script error or a request to the network fails the test."""
    script = """
const {chromium} = require('playwright');
(async () => {
  const browser = await chromium.launch();
  const page = await browser.newPage({viewport: {width: WIDTH, height: 800}, acceptDownloads: true});
  const problems = [], out = {};
  page.on('pageerror', e => problems.push(String(e)));
  page.on('console', m => m.type() === 'error' && problems.push(m.text()));
  page.on('request', r => /^https?:/.test(r.url()) && problems.push(r.url()));
  await page.goto(process.argv[1]);
  const press = async (name) => { await page.getByRole('button', {name, exact: true}).focus(); await page.keyboard.press('Enter'); };
  const pressed = (name) => page.getByRole('button', {name}).getAttribute('aria-pressed');
  const save = async (path) => { const [f] = await Promise.all([page.waitForEvent('download'), press('Save picks.json')]); await f.saveAs(path); };
  BODY
  console.log(JSON.stringify({problems, ...out}));
  await browser.close();
})().catch(e => { console.error(e); process.exit(1); });
""".replace("WIDTH", str(width)).replace("BODY", body)
    r = media.run(["node", "-e", script, page.as_uri()], env=station.node_env(), timeout=120)
    assert r.returncode == 0, r.stderr
    found = json.loads(r.stdout)
    assert found.pop("problems") == []
    return found


@pytest.fixture(scope="module")
def library(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return studio.library(tmp_path_factory.mktemp("library"))


@needs_browser
def test_every_technique_can_be_found(library: Path) -> None:
    names = {t["name"] for t in atlas_bridge.load_atlas()}
    found = _browse(library, """
  await press(/^Techniques/);
  const cards = page.locator('#atlasGrid button:visible');
  out.all = await cards.locator('.title').allTextContents();
  out.count = await page.locator('#atlasShown').textContent();
  const search = page.getByLabel('Search the techniques');
  await search.focus();
  await page.keyboard.type('crash zoom');
  out.some = await cards.locator('.title').allTextContents();
  out.someCount = await page.locator('#atlasShown').textContent();
  await search.fill('zzzz');
  out.none = await cards.count();
  out.empty = await page.locator('#atlasShown').textContent();
  await press('Show all techniques');
  out.again = await cards.count();
  await press('camera move');
  out.family = await cards.count();
""")  # fmt: skip
    assert len(found["all"]) == 227 and set(found["all"]) == names
    assert "227 of 227" in found["count"]
    assert "Crash Zoom" in " ".join(found["some"]).title() and f"{len(found['some'])} of 227" in found["someCount"]
    assert found["none"] == 0 and "No technique" in found["empty"]
    assert found["again"] == 227 and 0 < found["family"] < 227


@needs_browser
def test_choices_are_made_with_the_keyboard_and_saved(library: Path, tmp_path: Path) -> None:
    saved = tmp_path / "picks.json"
    found = _browse(library, f"""
  out.first = await pressed(/Podcast 16:9/);
  await press(/Podcast 16:9/);
  out.after = await pressed(/Podcast 16:9/);
  out.focus = await page.evaluate(() => document.activeElement.dataset.id);
  out.outline = await page.evaluate(() => getComputedStyle(document.activeElement).outlineStyle);
  out.wide = await pressed(/1920x1080/);
  out.widgets = await page.locator('#widgetPart').isVisible();
  await press(/Ad Pro/);
  out.tall = await pressed(/1080x1920/);
  out.widgetsAd = await page.locator('#widgetPart').isVisible();
  await press(/^balance/);
  out.line = await page.locator('#widgetLines').textContent();
  await press(/^Your own track/);
  await page.getByLabel('Path of the track').fill("/music/it's mine.mp3");
  await page.getByLabel(/^Brief/).fill('Headline: Soft launch');
  await press(/^Techniques/);
  await press(/move Dolly Zoom/);
  await press(/^Choices/);
  await save({json.dumps(str(saved))});
""")  # fmt: skip
    assert (found["first"], found["after"], found["focus"]) == ("false", "true", "podcast_16x9"), "focus stays on the card"
    assert found["outline"] != "none"
    assert (found["wide"], found["tall"]) == ("true", "true"), "the size follows the preset"
    assert (found["widgets"], found["widgetsAd"]) == (False, True)
    assert "Target: $48,500" in found["line"], "it says which line of the brief the widget needs"
    picks = json.loads(saved.read_text(encoding="utf-8"))
    assert picks["schema"] == "eyecanndy-picks.v1" and picks["source_video"] is None
    assert (picks["format"], picks["size"], picks["widgets"]) == ("ad_pro", "1080x1920", ["balance"])
    assert (picks["music"], picks["transition"], picks["notes"]) == ("/music/it's mine.mp3", None, "Headline: Soft launch")
    assert picks["atlas_techniques"] == ["dolly-zoom"]


@needs_browser
@pytest.mark.parametrize("width", [1440, 375])
def test_the_page_fits_and_can_be_read(library: Path, width: int) -> None:
    found = _browse(library, r"""
  const measure = () => page.evaluate(() => {
    const parse = (c) => { const v = c.match(/[\d.]+/g).map(Number); return [v[0], v[1], v[2], v.length > 3 ? v[3] : 1]; };
    const light = ([r, g, b]) => { const f = (x) => { x /= 255; return x <= 0.03928 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4; }; return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b); };
    const over = (top, under) => under.map((u, i) => i < 3 ? top[i] * top[3] + u * (1 - top[3]) : 1);
    const ground = (el) => el ? over(parse(getComputedStyle(el).backgroundColor), ground(el.parentElement)) : [255, 255, 255, 1];
    const low = new Set(), nameless = [];
    for (const el of document.querySelectorAll('body *')) {
      if (!el.offsetParent || ['SCRIPT', 'STYLE'].includes(el.tagName)) continue;
      const own = [...el.childNodes].some(n => n.nodeType === 3 && n.textContent.trim());
      const pairs = own ? [parse(getComputedStyle(el).color)] : [];
      if (el.placeholder) pairs.push(parse(getComputedStyle(el, '::placeholder').color));
      for (const c of pairs) {
        const bg = ground(el), a = light(over(c, bg)), b = light(bg);
        const ratio = (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
        if (ratio < 4.5) low.add(`${el.className || el.id || el.tagName} ${ratio.toFixed(2)}`);
      }
      if (['INPUT', 'TEXTAREA'].includes(el.tagName) && !el.labels.length) nameless.push(el.id);
    }
    return {wide: document.documentElement.scrollWidth, low: [...low], nameless, clickable: document.querySelectorAll('div[onclick], span[onclick]').length};
  });
  await press(/^Your own track/);
  out.choices = await measure();
  await press(/^Techniques/);
  out.techniques = await measure();
""", width)  # fmt: skip
    for part in found.values():
        assert part == {"wide": width, "low": [], "nameless": [], "clickable": 0}


@needs_browser
def test_the_command_of_a_clip_is_quoted(tmp_path: Path) -> None:
    clip = _clip(tmp_path / "my clips" / "it's $HOME.mp4")
    assert cli.main(["studio", "build", str(clip), str(tmp_path / "ui")]) == 0
    found = _browse(tmp_path / "ui" / "index.html", f"""
  out.command = await page.locator('#command').textContent();
  out.pictures = await page.evaluate(() => [...document.images].map(i => i.naturalWidth > 0 && i.alt !== ''));
  await save({json.dumps(str(tmp_path / "picks.json"))});
""")  # fmt: skip
    assert shlex.split(found["command"]) == ["eyecanndy", "studio", "run", "picks.json", str(clip)]
    assert found["pictures"] == [True, True, True]
    assert json.loads((tmp_path / "picks.json").read_text(encoding="utf-8"))["source_video"] == str(clip)


def test_the_page_calls_things_what_they_are(library: Path) -> None:
    text = library.read_text(encoding="utf-8")
    assert "live waveform" not in text and "nimated bars" in text
    assert re.search(r"note[^<]*studio run does not use", text)
    shown = json.loads(re.search(r"^const DATA = (.*);$", text, re.MULTILINE)[1])
    assert {f["id"]: f["size"] for f in shown["formats"]} == {
        k: "x".join(map(str, v.get("default_size", (1080, 1920)))) for k, v in autoplan.FORMATS.items()
    }
    assert text.count("</script>") == 1


def test_the_library_never_replaces_your_web_page(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    (tmp_path / "index.html").write_text("mine", encoding="utf-8")
    assert cli.main(["studio", "library", str(tmp_path)]) == 2
    assert "index.html" in capsys.readouterr().err
    assert (tmp_path / "index.html").read_text(encoding="utf-8") == "mine"
    assert cli.main(["studio", "library", str(tmp_path / "ui")]) == 0
    assert cli.main(["studio", "library", str(tmp_path / "ui")]) == 0, "its own page may be written again"


# ---- studio run ----


@pytest.fixture
def asked(monkeypatch: pytest.MonkeyPatch) -> dict:
    """Stands in for the edit itself and keeps what it was asked to do."""
    seen: dict = {"status": "STILLS_READY"}

    def run(raw: Path, out: Path, start: float, end: float | None, size: str, profile: Path, rounds: int, fmt: str, card: object, music: str | None,
            transition: str | None, brief: Path | None, stills_only: bool = False, **more: object) -> dict:  # fmt: skip
        seen.update(raw=raw, out=out, size=size, fmt=fmt, music=music, transition=transition, stills_only=stills_only, **more)
        seen["brief"] = atlas_bridge.parse_direction(brief) if brief else None
        return {"status": seen["status"], "warnings": ["from the edit"], "output": str(out / "out_r0.mp4")}

    monkeypatch.setattr(autoedit, "run", run)
    monkeypatch.setattr(preflight, "require_ml", lambda *a: None)
    return seen


def _picks(path: Path, **values: object) -> Path:
    base = {"schema": "eyecanndy-picks.v1", "source_video": None, "format": "ad_pro", "transition": None, "music": None, "widgets": [], "notes": ""}
    path.write_text(json.dumps({**base, **values}), encoding="utf-8")
    return path


def test_saved_choices_reach_the_edit(tmp_path: Path, asked: dict, capsys: pytest.CaptureFixture) -> None:
    clip = _clip(tmp_path / "my clip.mp4")
    (tmp_path / "own track.mp3").write_bytes(b"x")
    picks = _picks(tmp_path / "picks.json", music="own track.mp3", widgets=["balance", "clock"], notes="Headline: Soft launch\nTarget: $48,500", size="1080x1350")
    assert cli.main(["studio", "run", str(picks), str(clip)]) == 0
    said = json.loads(capsys.readouterr().out)
    assert said["status"] == "STILLS_READY" and said["warnings"] == ["from the edit"]
    assert (asked["raw"], asked["fmt"], asked["size"], asked["stills_only"]) == (clip, "ad_pro", "1080x1350", True)
    assert asked["music"] == str(tmp_path / "own track.mp3") and asked["transition"] is None
    assert asked["brief"]["widgets"] == ["balance", "clock"] and asked["brief"]["headline"] == "Soft launch"
    assert asked["out"] == tmp_path / "studio_ad_pro"

    asked["status"] = "OFFLINE_VERIFIED_WITH_SKIPS"
    assert cli.main(["studio", "run", str(picks), str(clip), "--full", "--broll", "--allow-silent", "--out", str(tmp_path / "o")]) == 0
    assert (asked["stills_only"], asked["broll"], asked["allow_silent"], asked["out"]) == (False, True, True, tmp_path / "o")
    asked["status"] = "FAIL"
    assert cli.main(["studio", "run", str(picks), str(clip)]) == 1


def test_the_size_follows_the_preset_and_a_brief_can_replace_the_notes(tmp_path: Path, asked: dict) -> None:
    clip = _clip(tmp_path / "clip.mp4")
    (tmp_path / "brief.md").write_text("Headline: Other\nWidgets: chat\n", encoding="utf-8")
    picks = _picks(tmp_path / "picks.json", source_video=str(clip), format="podcast_16x9", music="none", notes="Headline: Page")
    assert cli.main(["studio", "run", str(picks), "--yon", str(tmp_path / "brief.md")]) == 0
    assert (asked["raw"], asked["size"], asked["music"]) == (clip, "1920x1080", "none")
    assert asked["brief"]["headline"] == "Other" and asked["brief"]["widgets"] == ["chat"]


def test_widgets_the_preset_does_not_draw_are_named(tmp_path: Path, asked: dict, capsys: pytest.CaptureFixture) -> None:
    clip = _clip(tmp_path / "clip.mp4")
    assert cli.main(["studio", "run", str(_picks(tmp_path / "picks.json", format="luxe", widgets=["clock", "text3d"])), str(clip)]) == 0
    warnings = json.loads(capsys.readouterr().out)["warnings"]
    assert len(warnings) == 2 and "clock" in warnings[0] and "ad_pro" in warnings[0] and "text3d" not in warnings[0]


def test_wrong_choices_stop_before_any_work(tmp_path: Path, asked: dict, capsys: pytest.CaptureFixture) -> None:
    clip = _clip(tmp_path / "clip.mp4")

    def refused(*args: object) -> str:
        assert cli.main(["studio", *map(str, args)]) == 2
        err = capsys.readouterr().err
        assert err.count("\n") == 1 and "raw" not in asked
        return err

    picks = tmp_path / "picks.json"
    assert "picks.json" in refused("run", picks, clip)
    picks.write_text("[]", encoding="utf-8")
    assert "Save picks.json" in refused("run", picks, clip)
    assert "CLIP" in refused("run", _picks(picks))
    assert "gone.mp4" in refused("run", _picks(picks, source_video="/x/gone.mp4"))
    assert "'swirl'" in refused("run", _picks(picks, format="swirl"), clip)
    assert "missing.mp3" in refused("run", _picks(picks, music="missing.mp3"), clip)
    assert "brief.md" in refused("run", _picks(picks), clip, "--yon", tmp_path / "brief.md")
    assert "gone.mp4" in refused("build", tmp_path / "gone.mp4")
