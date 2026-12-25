"""Subtitle files and word lists that a person has corrected."""

from __future__ import annotations

import itertools
import json
import re
from pathlib import Path

import pytest
from test_autoedit_flow import _clip, _run, no_browser, speech  # noqa: F401

from eyecanndy import autoedit, preflight, subtitles
from eyecanndy.errors import UserError


def _words(text: str, step: float = 0.4) -> list[dict]:
    return [{"w": w, "t0": round(i * step, 3), "t1": round(i * step + step * 0.8, 3)} for i, w in enumerate(text.split())]


def test_a_subtitle_ends_with_the_sentence_and_is_never_too_long() -> None:
    said = "We bake every morning. " + "The flour comes from a small mill in the next village and the salt from the sea. " * 3
    cues = subtitles.cues(_words(said))
    assert " ".join(" ".join(c["lines"]) for c in cues) == said.strip(), "every word appears once and in order"
    assert cues[0]["lines"] == ["We bake every morning."]
    for c in cues:
        assert len(c["lines"]) <= 2 and max(map(len, c["lines"])) <= subtitles.LINE and c["t1"] - c["t0"] <= subtitles.LONGEST_S
    assert all(a["t1"] <= b["t0"] for a, b in itertools.pairwise(cues)), "no two at the same time"


def test_a_pause_starts_a_new_subtitle_and_a_short_one_can_be_read() -> None:
    cues = subtitles.cues([{"w": "Stop", "t0": 1.0, "t1": 1.2}, {"w": "Now", "t0": 4.0, "t1": 4.1}, {"w": "go", "t0": 4.2, "t1": 4.4}])
    assert [(c["lines"], c["t0"]) for c in cues] == [(["Stop"], 1.0), (["Now go"], 4.0)]
    assert cues[0]["t1"] >= 1.8, "one word stays long enough to be read"


def test_the_files_have_the_form_that_players_expect(tmp_path: Path) -> None:
    words = [{"w": "Şimdi", "t0": 0.0, "t1": 0.4}, {"w": "<b>&", "t0": 3661.5, "t1": 3662.0}]
    assert [p.name for p in subtitles.write(words, tmp_path)] == ["captions.srt", "captions.vtt"]
    srt, vtt = ((tmp_path / f"captions.{e}").read_text(encoding="utf-8") for e in ("srt", "vtt"))
    assert srt.startswith("1\n00:00:00,000 --> 00:00:00,800\nŞimdi\n\n2\n01:01:01,500 --> ")
    assert vtt.startswith("WEBVTT\n\n00:00:00.000 --> 00:00:00.800\nŞimdi\n\n01:01:01.500 --> ")
    assert "&lt;b&gt;&amp;" in vtt and "<b>&" in srt
    assert subtitles.write([], tmp_path) == [] and not list(tmp_path.glob("captions.*")), "files of an earlier run do not stay"


def test_a_corrected_word_reaches_the_plan_and_the_subtitles(tmp_path: Path, no_browser, speech, monkeypatch) -> None:  # noqa: F811
    clip, out = _clip(tmp_path / "a.mp4", sound=True), tmp_path / "out"
    _run(clip, out, broll=False, language="en")
    assert "Verified" in (out / "captions.srt").read_text(encoding="utf-8")

    words = json.loads((out / "raw_words.json").read_text(encoding="utf-8"))
    words[1]["w"] = "Vermicelli"
    (out / "raw_words.json").write_text(json.dumps(words), encoding="utf-8")
    monkeypatch.setattr(autoedit, "transcribe", lambda *a, **k: pytest.fail("the words are known, nothing is recognised again"))
    rec = _run(clip, out, broll=False, words_path=out / "raw_words.json", language="en")
    plan, captions = ((out / name).read_text(encoding="utf-8") for name in ("plan_r0.json", "captions.srt"))
    assert re.search("vermicelli", plan, re.IGNORECASE) and "Vermicelli" in captions and "Verified" not in plan + captions
    assert rec["speech"] == {"words_from": "raw_words.json", "language": "en", "words": 2}
    assert speech["prep"] == 1, "the person is not cut out a second time for a changed word"
    assert [w["w"] for w in speech["prep_words"]] == ["Build", "Verified"], "the preparation gets the words instead of listening again"


@pytest.mark.parametrize(
    ("content", "said"),
    [("[]", "no words"), ('[{"w": "late", "t0": 5, "t1": 6}]', "word 1.*only 1 s long"), ("{", "not valid JSON"), (None, "file not found")],
)
def test_a_wrong_word_list_is_one_line(tmp_path: Path, no_browser, speech, content: str | None, said: str) -> None:  # noqa: F811
    clip, words = _clip(tmp_path / "a.mp4", sound=True), tmp_path / "w.json"
    if content is not None:
        words.write_text(content, encoding="utf-8")
    with pytest.raises(UserError, match=said):
        _run(clip, tmp_path / "out", broll=False, words_path=words)
    assert not (tmp_path / "out" / "raw_window.mp4").exists()


def test_words_and_broll_do_not_go_together(tmp_path: Path, capsys) -> None:
    clip = _clip(tmp_path / "a.mp4")
    with pytest.raises(SystemExit):
        autoedit.main([str(clip), str(tmp_path / "o"), "--broll", "--words", "w.json"])
    assert "--words" in capsys.readouterr().err


def test_a_word_list_needs_no_speech_model(monkeypatch) -> None:
    monkeypatch.setattr(preflight, "missing_ml", lambda: ["faster-whisper"])
    preflight.require_ml(speech=False)
    with pytest.raises(UserError, match="faster-whisper"):
        preflight.require_ml()
