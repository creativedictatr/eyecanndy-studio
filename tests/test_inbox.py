"""The inbox: every recording once, no result lost, and one bad recording stops nothing."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from eyecanndy import __main__ as cli
from eyecanndy import autoedit, inbox, preflight
from eyecanndy.errors import UserError


def _put(folder: Path, name: str, data: bytes = b"a recording", age: float = 3600) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    p = folder / name
    p.write_bytes(data)
    when = p.stat().st_mtime - age
    os.utime(p, (when, when))
    return p


class Runner:
    """Stands in for an edit. `status` decides how the next one ends."""

    def __init__(self, status: str = "OFFLINE_VERIFIED") -> None:
        self.status, self.edited, self.options = status, [], {}

    def __call__(self, raw: Path, out: Path, **options) -> dict:
        self.edited.append(raw.name)
        self.options = options
        if raw.read_bytes().startswith(b"broken"):
            raise subprocess.CalledProcessError(1, ["ffmpeg"])
        if raw.read_bytes().startswith(b"empty"):
            return {"status": "FAIL", "plan_errors": ["headline: image not found: logo.png"], "output": None, "rounds": [{"failing": ["plan_valid"]}]}
        out.mkdir(parents=True, exist_ok=True)
        video = out / "out_r0.mp4"
        video.write_bytes(b"edit of " + raw.read_bytes() + self.status.encode())
        (out / "review.html").write_text('<video id="v" src="out_r0.mp4" controls></video>', encoding="utf-8")
        failing = [] if self.status in autoedit.VERIFIED else ["inside_safe"]
        return {"status": self.status, "output": str(video), "rounds": [{"round": 0, "failing": failing}], "warnings": ["a remark"]}


def _ledger(folder: Path) -> dict:
    return {r["file"]: r for r in json.loads((folder / inbox.LEDGER).read_text(encoding="utf-8"))["files"]}


def test_one_bad_recording_does_not_stop_the_others(tmp_path: Path) -> None:
    _put(tmp_path, "a.mp4", b"broken")
    _put(tmp_path, "b.mp4", b"empty")
    _put(tmp_path, "c.mp4", b"good")
    run = Runner()
    report = inbox.process(tmp_path, run)
    assert [r["file"] for r in report["failed"]] == ["a.mp4", "b.mp4"] and [r["file"] for r in report["done"]] == ["c.mp4"]
    assert "logo.png" in report["failed"][1]["error"]
    assert report["done"][0]["warnings"] == ["a remark"]
    assert _ledger(tmp_path)["a.mp4"]["status"] == "FAILED"

    report = inbox.process(tmp_path, run)
    assert len(run.edited) == 3, "nothing is tried again without --retry"
    assert [r["why"] for r in report["skipped"]] == ["FAILED", "FAILED", "OFFLINE_VERIFIED"] and "logo.png" in report["skipped"][1]["error"]


def test_retry_replaces_what_failed_and_only_that(tmp_path: Path) -> None:
    _put(tmp_path, "a.mp4", b"one")
    _put(tmp_path, "b.mp4", b"two")
    run = Runner("FAIL")
    assert inbox.process(tmp_path, run)["done"][0]["failing"] == ["inside_safe"]
    assert (tmp_path / "a_edit_FAILED-GATES.mp4").is_file()
    mine = tmp_path / "b_edit_FAILED-GATES.mp4"
    mine.write_bytes(b"changed by hand")
    run.status = "OFFLINE_VERIFIED_WITH_SKIPS"
    inbox.process(tmp_path, run, retry=True)
    names = {p.name for p in tmp_path.glob("*_edit*")}
    assert names == {"a_edit.mp4", "a_edit.html", "b_edit.mp4", "b_edit.html", mine.name, "b_edit_FAILED-GATES.html"}
    assert mine.read_bytes() == b"changed by hand"
    inbox.process(tmp_path, run, retry=True)
    assert len(run.edited) == 4


def test_two_recordings_with_one_name_get_two_results(tmp_path: Path) -> None:
    _put(tmp_path, "a.mov", b"first")
    _put(tmp_path, "a.mp4", b"second")
    _put(tmp_path, "z_edit.mp4", b"an older film of mine")
    _put(tmp_path, "z.mov", b"third")
    report = inbox.process(tmp_path, Runner())
    results = {r["file"]: (tmp_path / r["output"]).read_bytes() for r in report["done"]}
    assert {k: v.split(b"OFF")[0] for k, v in results.items()} == {"a.mov": b"edit of first", "a.mp4": b"edit of second", "z.mov": b"edit of third"}
    assert (tmp_path / "z_edit.mp4").read_bytes() == b"an older film of mine"
    page = next(tmp_path.glob("a-*_edit.html"))
    assert f'src="{page.stem}.mp4"' in page.read_text(encoding="utf-8"), "the page plays the video next to it"


def test_results_are_not_recordings_but_similar_names_are(tmp_path: Path) -> None:
    _put(tmp_path, "my_edited_interview.mp4", b"speech")
    _put(tmp_path, "talk_edit.mp4", b"from another program")
    run = Runner()
    report = inbox.process(tmp_path, run)
    assert run.edited == ["my_edited_interview.mp4"]
    assert report["skipped"][0]["file"] == "talk_edit.mp4" and "Rename" in report["skipped"][0]["why"]
    os.rename(tmp_path / "my_edited_interview_edit.mp4", tmp_path / "final.mp4")
    report = inbox.process(tmp_path, run, settle_s=0)
    assert run.edited == ["my_edited_interview.mp4"]
    assert {"file": "final.mp4", "why": "a finished edit from this folder"} in report["skipped"]


def test_only_files_that_are_still_copied_wait(tmp_path: Path) -> None:
    _put(tmp_path, "new.mp4", b"x", age=0)
    _put(tmp_path, "wrong_clock.mp4", b"y", age=-7200)
    report = inbox.process(tmp_path, Runner())
    assert report["waiting"] == ["new.mp4"] and [r["file"] for r in report["done"]] == ["wrong_clock.mp4"]


def test_a_running_inbox_is_left_alone(tmp_path: Path) -> None:
    _put(tmp_path, "a.mp4")
    (tmp_path / inbox.LOCK).write_text(json.dumps({"pid": os.getpid()}), encoding="utf-8")
    run = Runner()
    assert inbox.process(tmp_path, run)["busy"] is True and not run.edited
    gone = subprocess.Popen(["true"])
    gone.wait()
    (tmp_path / inbox.LOCK).write_text(json.dumps({"pid": gone.pid}), encoding="utf-8")
    assert inbox.process(tmp_path, run)["busy"] is False and run.edited


def test_missing_parts_and_wrong_options_stop_before_the_first_recording(tmp_path: Path, monkeypatch, capsys) -> None:
    folder = tmp_path / "in"
    _put(folder, "a.mp4")
    monkeypatch.setattr(preflight, "require_renderer", lambda: None)
    monkeypatch.setattr(preflight, "missing_ml", lambda: ["faster-whisper", "rembg"])
    for argv, says in (
        ([str(folder)], "--broll"),
        ([str(folder), "--broll", "--music", str(tmp_path / "none.mp3")], "music track not found"),
        ([str(folder), "--broll", "--size", "181x320"], "even"),
        ([str(tmp_path / "nowhere")], "not a folder"),
    ):
        assert cli.main(["inbox", *argv]) == 2, argv
        err = capsys.readouterr().err
        assert says in err and err.count("\n") == 1, err
    assert not (folder / inbox.LEDGER).exists()
    (folder / inbox.LEDGER).write_text("{", encoding="utf-8")
    assert cli.main(["inbox", str(folder), "--broll"]) == 2
    assert inbox.LEDGER in capsys.readouterr().err


def test_options_reach_the_edit_and_the_exit_code_tells(tmp_path: Path, monkeypatch, capsys) -> None:
    _put(tmp_path, "a.mp4")
    run = Runner()
    assert inbox.main([str(tmp_path), "--niche", "podcaster", "--language", "TR", "--whisper", "small", "--music", "Synth"], run) == 0
    assert run.options == {"fmt": "podcast_16x9", "music_src": "synth", "language": "tr", "whisper": "small"}
    _put(tmp_path, "b.mp4", b"other")
    run.status = "FAIL"
    assert inbox.main([str(tmp_path)], run) == 1
    capsys.readouterr()

    seen: list = []
    monkeypatch.setattr(autoedit, "run", lambda *a, **k: seen.append((a[4], a[7], k)) or {"status": "OFFLINE_VERIFIED"})
    with pytest.raises(UserError, match="no video was made"):
        inbox._edit(tmp_path, tmp_path / "a.mp4", {"work": "w"}, inbox._autoedit, {"fmt": "podcast_16x9", "music_src": "synth", "broll": True})
    assert seen == [(None, "podcast_16x9", {"music_src": "synth", "broll": True})], "without --size the preset decides"
