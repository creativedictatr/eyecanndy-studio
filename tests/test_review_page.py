"""The offline review page: which video and plan it shows, and that notes can be made and read back."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from eyecanndy import __main__ as cli
from eyecanndy import build, media, preflight, review, station
from eyecanndy.errors import UserError

BROWSER = shutil.which("node") and preflight.renderer_problem() is None


def _plan(path: Path, name: str) -> Path:
    path.write_text(json.dumps({"fps": 25, "elements": [{"id": name, "type": "card", "t_in": 0.0, "t_out": 1.0, "title": f"{name} </script><b>"}]}), encoding="utf-8")
    return path


def _receipt(path: Path, plan: Path, video: Path) -> None:
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps({"plan_sha256": build._sha(plan), "output_sha256": build._sha(video)}), encoding="utf-8")


def _shown(page: Path) -> dict:
    return json.loads(re.search(r"^const REVIEW=(.*);$", page.read_text(encoding="utf-8"), re.MULTILINE)[1])


def _aged(path: Path, seconds: int) -> Path:
    os.utime(path, (1_700_000_000 + seconds,) * 2)
    return path


def test_it_works_after_the_stills_first_flow(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    plan = _plan(tmp_path / "plan_r0.json", "title")
    for name in ("final.mp4", "out_final.mp4"):
        video = tmp_path / name
        video.write_bytes(name.encode())
        _receipt(tmp_path / "work" / "build_receipt.json", plan, video)
        assert cli.main(["review", "page", str(tmp_path)]) == 0
        assert capsys.readouterr().out.strip() == str(tmp_path / "review.html")
        shown = _shown(tmp_path / "review.html")
        assert shown["video"] == name and [e["id"] for e in shown["timeline"]] == ["title"] and shown["plan"] == "plan_r0.json"
        video.unlink()


def test_the_newest_video_is_shown_with_the_plan_it_was_built_from(tmp_path: Path) -> None:
    videos = {}
    for k, name in enumerate(("out_r0.mp4", "out_r1.mp4", "final.mp4")):
        videos[name] = tmp_path / name
        videos[name].write_bytes(name.encode())
        _aged(videos[name], k)
    first, second = _plan(tmp_path / "plan_r0.json", "first"), _plan(tmp_path / "plan_r1.json", "second")
    _receipt(tmp_path / "work" / "build_receipt.json", first, videos["final.mp4"])
    shown = _shown(review.page(tmp_path))
    assert (shown["video"], shown["timeline"][0]["id"]) == ("final.mp4", "first")
    assert _shown(review.page(tmp_path, "out_r1.mp4"))["timeline"][0]["id"] == "second", "without a receipt the numbers belong together"

    (tmp_path / "work" / "build_receipt.json").unlink()
    _aged(first, 1), _aged(second, 2)
    assert _shown(review.page(tmp_path))["plan"] == "plan_r1.json", "otherwise the newest plan"


def test_a_missing_part_is_named(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    def refused(*args: object) -> str:
        assert cli.main(["review", *map(str, args)]) == 2
        out, err = capsys.readouterr()
        assert out == "" and err.count("\n") == 1
        return err

    assert "folder not found" in refused("page", tmp_path / "nowhere")
    assert "approval.html" in refused("page", tmp_path)
    (tmp_path / "final.mp4").write_bytes(b"x")
    assert "no plan" in refused("page", tmp_path)
    plan = _plan(tmp_path / "plan_r0.json", "title")
    assert "other.mp4" in refused("page", tmp_path, "--video", "other.mp4")
    assert "other.json" in refused("page", tmp_path, "--plan", "other.json")
    assert not (tmp_path / "review.html").exists()
    assert "notes.json" in refused("notes", tmp_path / "notes.json", "--plan", plan)
    (tmp_path / "notes.json").write_text('{"notes": [{"t": "soon"}]}', encoding="utf-8")
    assert "notes.json" in refused("notes", tmp_path / "notes.json", "--plan", plan)


def test_names_with_special_signs_stay_links(tmp_path: Path) -> None:
    _plan(tmp_path / "plan_r0.json", "title")
    (tmp_path / "cut #2 100% \"a\".mp4").write_bytes(b"x")
    text = review.page(tmp_path, "cut #2 100% \"a\".mp4").read_text(encoding="utf-8")
    assert 'src="cut%20%232%20100%25%20%22a%22.mp4"' in text
    assert text.count("</script>") == 1

    (tmp_path / "elsewhere").mkdir()
    (tmp_path / "elsewhere" / "other.mp4").write_bytes(b"x")
    assert 'src="elsewhere/other.mp4"' in review.page(tmp_path, str(tmp_path / "elsewhere" / "other.mp4")).read_text(encoding="utf-8")


def test_a_plan_that_is_no_plan_is_a_clear_error(tmp_path: Path) -> None:
    (tmp_path / "final.mp4").write_bytes(b"x")
    (tmp_path / "plan_r0.json").write_text("[]", encoding="utf-8")
    with pytest.raises(UserError, match=r"plan_r0\.json"):
        review.page(tmp_path)


@pytest.mark.skipif(not BROWSER, reason="needs Node.js with Playwright and Chromium")
def test_notes_can_be_made_with_the_keyboard_and_read_back(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=180x320:r=25:d=1", "-pix_fmt", "yuv420p", str(tmp_path / "final.mp4")], check=True)
    plan = _plan(tmp_path / "plan_r0.json", "title")
    page = review.page(tmp_path)
    script = """
const {chromium} = require('playwright');
(async () => {
  const [url, saved] = process.argv.slice(1);
  const browser = await chromium.launch();
  const page = await browser.newPage({viewport: {width: 375, height: 800}, acceptDownloads: true});
  const problems = [];
  page.on('pageerror', e => problems.push(String(e)));
  await page.goto(url);
  const note = page.getByLabel('Note at this second');
  await note.focus();
  await page.keyboard.type('Make <b>it</b> bigger');
  await page.keyboard.press('Enter');
  await page.keyboard.type('Second');
  await page.getByRole('button', {name: 'Add note'}).focus();
  await page.keyboard.press('Enter');
  const before = await page.locator('#list li').count();
  await page.getByRole('button', {name: 'Delete note'}).last().focus();
  await page.keyboard.press('Enter');
  const go = page.getByRole('button', {name: /^Go to/});
  await go.focus();
  await page.keyboard.press('Enter');
  const [file] = await Promise.all([page.waitForEvent('download'), page.getByRole('button', {name: 'Download notes.json'}).click()]);
  await file.saveAs(saved);
  const wide = await page.evaluate(() => document.documentElement.scrollWidth);
  console.log(JSON.stringify({problems, before, after: await page.locator('#list li').count(), html: await page.locator('#list b').count(), wide}));
  await browser.close();
})().catch(e => { console.error(e); process.exit(1); });
"""
    r = media.run(["node", "-e", script, page.as_uri(), tmp_path / "notes.json"], env=station.node_env(), timeout=90)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout) == {"problems": [], "before": 2, "after": 1, "html": 0, "wide": 375}
    assert cli.main(["review", "notes", str(tmp_path / "notes.json"), "--plan", str(plan)]) == 0
    out = capsys.readouterr().out
    assert "0.00 s" in out and "Make <b>it</b> bigger" in out and "title (card" in out
