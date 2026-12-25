"""autocut: speech that is meant stays, every removal is listed, and the cut clip matches its plan."""

from __future__ import annotations

import json
import subprocess
from fractions import Fraction
from pathlib import Path

import numpy as np
import pytest

from eyecanndy import __main__ as cli
from eyecanndy import autocut, media

GAP_S = 0.06


def _ff(*args: str) -> None:
    subprocess.run(["ffmpeg", "-v", "error", "-y", *args], check=True, stdin=subprocess.DEVNULL)


def said(text: str, pause: float = 0.9, start: float = 0.2) -> list[dict]:
    """Word timings for a sentence. "|" is a pause; the words around it get no other gap."""
    out: list[dict] = []
    t = start
    for token in text.split():
        if token == "|":
            t += pause - GAP_S
            continue
        t1 = t + 0.06 + 0.04 * len(token)
        out.append({"w": token, "t0": round(t, 3), "t1": round(t1, 3)})
        t = t1 + GAP_S
    return out


def cut(text: str, profile: dict | None = None, pause: float = 0.9) -> dict:
    words = said(text, pause)
    return autocut.cut_plan(words, words[-1]["t1"] + 0.5, profile, 30.0)


def kept(plan: dict) -> str:
    return " ".join(w["w"] for w in plan["words"])


MEANT = [
    # parallel sentences
    "The first house has three bedrooms and a big garden. | The second house has three bedrooms and a big pool.",
    "You can order the red shirt for ten dollars. | The delivery is free. | You can order the blue shirt for ten dollars.",
    "Birinci daire üç oda bir salon ve geniş balkonlu. | İkinci daire üç oda bir salon ve geniş balkonlu.",
    "Bu daireyi bugün alırsanız yüzde on indirim var. | Aidatı çok düşük. | Bu daireyi yarın alırsanız yüzde on indirim yok.",
    # stressed repeats, digits and lists
    "We test it again and again and again until it works.",
    "Never give up, never give up on your dream.",
    "My number is five five five five five five.",
    "Bizi 0 532 12 12 12 12 numaradan arayın.",
    "Adım adım adım adım ilerliyoruz.",
    # openings that sound like a slate
    "Action movies are my favourite kind of film.",
    "One action you can take today is to save.",
    "Two and one action plan is all you need.",
    "Three two one and we go to the next house.",
    # ours: not in the audit
    "This is not a mistake at all my friends. | This is a mistake at all my friends.",
    "I have a dream that one day we will live here. | I have a dream that one day we will be free.",
    "Never give up on your dream. Never give up on your dream.",
    "A rose is a rose is a rose, and a deal is a deal is a deal.",
    "They went from house to house to house and door to door to sell it.",
    "Do you want to? | Do you want to sell your house this year?",
    "Action. | That is the one thing that counts.",
    "One, two, three. | Now look at the kitchen.",
    "Bir oda bir salon, bir oda bir salon daha var.",
    "Burası çok güzel... | Burası çok güzeldi eskiden.",
    "Kural numara bir. | Kural numara bir asla geç kalma.",
    "Yavaş yavaş yavaş yavaş büyüdük, evet evet evet.",
    "Bu evi seveceksiniz, bu evi seveceksiniz çünkü çok aydınlık.",
    "Üç iki bir sıfır artı bir daire seçenekleri var.",
]


@pytest.mark.parametrize("text", MEANT)
def test_speech_that_may_be_meant_stays(text: str) -> None:
    for pause in (0.2, 0.9):
        plan = cut(text, pause=pause)
        assert plan["dropped"] == [], f"pause {pause}: {plan['dropped']}"
        assert kept(plan) == text.replace("| ", "")


@pytest.mark.parametrize(
    ("text", "why", "gone", "left"),
    [
        (
            "Welcome to our new house in Ankara. | Welcome to our new house in Ankara. | It has a garden.",
            ["earlier take"],
            ["Welcome to our new house in Ankara."],
            "Welcome to our new house in Ankara. It has a garden.",
        ),
        (
            "Um welcome to our new house in Ankara. | So welcome to our new house in Ankara.",
            ["earlier take"],
            ["Um welcome to our new house in Ankara."],
            "So welcome to our new house in Ankara.",
        ),
        (
            "Welcome to our new hou- | Welcome to our new house in Ankara.",
            ["earlier take"],
            ["Welcome to our new hou-"],
            "Welcome to our new house in Ankara.",
        ),
        (
            "Look at the. | Look at the garden behind you.",
            ["earlier take"],
            ["Look at the."],
            "Look at the garden behind you.",
        ),
        (
            "Merhaba arkadaşlar bugün size yeni dairemizi göstereceğim. | Pardon, tekrar. | Merhaba arkadaşlar bugün size yeni dairemizi göstereceğim.",
            ["earlier take", "between takes"],
            ["Merhaba arkadaşlar bugün size yeni dairemizi göstereceğim.", "Pardon, tekrar."],
            "Merhaba arkadaşlar bugün size yeni dairemizi göstereceğim.",
        ),
        (
            "Hi I am Sam. Today we see a new- | Hi I am- | Hi I am Sam. Today we see a new house. It is big.",
            ["earlier take", "earlier take"],
            ["Hi I am Sam. Today we see a new-", "Hi I am-"],
            "Hi I am Sam. Today we see a new house. It is big.",
        ),
        ("Today I want to I want to show you this place.", ["false start"], ["I want to"], "Today I want to show you this place."),
        ("Here in the in the in the kitchen you cook.", ["false start"], ["in the in the"], "Here in the kitchen you cook."),
        ("Burada geniş bir mut- geniş bir mutfak var.", ["false start"], ["geniş bir mut-"], "Burada geniş bir mutfak var."),
        ("3 2 1 Action. | Hello everyone and welcome.", ["slate"], ["3 2 1 Action."], "Hello everyone and welcome."),
        ("Three, two, one. | Hello everyone and welcome.", ["slate"], ["Three, two, one."], "Hello everyone and welcome."),
        ("3 | 2 | 1 | Action! | Hello everyone and welcome.", ["slate"], ["3 2 1 Action!"], "Hello everyone and welcome."),
    ],
)
def test_real_retakes_and_slates_are_cut_and_listed(text: str, why: list[str], gone: list[str], left: str) -> None:
    plan = cut(text)
    assert [d["why"] for d in plan["dropped"]] == why
    assert [d["text"] for d in plan["dropped"]] == gone
    assert kept(plan) == left
    assert len(plan["warnings"]) == len(plan["dropped"])
    for d, line in zip(plan["dropped"], plan["warnings"], strict=True):
        assert f"{d['t0']:.1f} to {d['t1']:.1f} s" in line
        assert d["text"] in line


def test_a_switch_keeps_every_word_and_still_cuts_pauses() -> None:
    text = "3 2 1 Action. | Welcome to our new house in Ankara. | Welcome to our new house in Ankara."
    plan = cut(text, {"remove_words": False})
    assert plan["dropped"] == [] and plan["warnings"] == []
    assert kept(plan) == text.replace("| ", "")
    assert len(plan["keep"]) == 3
    assert plan["duration"] < said(text)[-1]["t1"]


@pytest.mark.parametrize("text", ["3 2 1 Action. | Hello there.", "So we built a kit- we built a kitchen here. Good."])
def test_no_sound_of_a_removed_word_is_left(text: str) -> None:
    words = said(text, pause=0.5)
    for k, w in enumerate(words[1:], 1):  # the shortest gaps a recogniser gives
        w["t0"] = words[k - 1]["t1"] if w["t0"] - words[k - 1]["t1"] < 0.2 else w["t0"]
    plan = autocut.cut_plan(words, words[-1]["t1"] + 0.5, None, 30.0)
    assert plan["dropped"]
    frame = 1 / 30
    for d in plan["dropped"]:
        for a, b in plan["keep"]:
            overlap = min(b, d["t1"]) - max(a, d["t0"])
            assert overlap <= frame + 1e-3, f"{overlap:.3f} s of {d['text']!r} is still heard"


def _count(path: Path) -> tuple[int, float, float]:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-count_packets", "-show_entries", "stream=codec_type,nb_read_packets,duration", "-of", "json", str(path)],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    by = {s["codec_type"]: s for s in json.loads(out)["streams"]}
    return int(by["video"]["nb_read_packets"]), float(by["video"]["duration"]), float(by["audio"]["duration"])


@pytest.mark.parametrize("rate", ["30", "30000/1001", "24000/1001"])
def test_the_cut_clip_has_exactly_the_planned_frames(tmp_path: Path, rate: str) -> None:
    words = said(" | ".join(f"word{k}" for k in range(12)))
    length = words[-1]["t1"] + 0.6
    src = tmp_path / "talk.mp4"
    _ff("-f", "lavfi", "-i", f"testsrc2=s=160x90:r={rate}:d={length}", "-f", "lavfi", "-i", f"sine=d={length}", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(src))
    fps = float(Fraction(rate))
    plan = autocut.cut_plan(words, length, None, fps)
    assert len(plan["keep"]) == 12
    autocut.render_cut(src, plan["keep"], tmp_path / "cut.mp4", fps)
    frames, video_s, audio_s = _count(tmp_path / "cut.mp4")
    assert frames == round(plan["duration"] * fps)
    assert video_s == pytest.approx(plan["duration"], abs=0.003)
    assert audio_s == pytest.approx(plan["duration"], abs=0.03)


def test_words_stay_on_their_sound_when_the_sound_starts_late(tmp_path: Path) -> None:
    """Some recorders start the sound a moment after the picture."""
    src = tmp_path / "late.mp4"
    beep = "aevalsrc='0.8*sin(2*PI*1000*t)*between(t,1.5,1.6)':d=2.5:s=48000"
    _ff("-f", "lavfi", "-i", "color=s=160x90:r=30:d=3", "-itsoffset", "0.5", "-f", "lavfi", "-i", beep, "-c:v", "libx264", "-pix_fmt", "yuv420p", str(src))
    autocut.render_cut(src, [[0.2, 2.8]], tmp_path / "cut.mp4", 30.0)
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(tmp_path / "cut.mp4"), "-f", "f32le", "-ac", "1", "-ar", "16000", "-"], capture_output=True, check=True).stdout
    loud = np.flatnonzero(np.abs(np.frombuffer(raw, np.float32)) > 0.2)
    assert loud[0] / 16000 == pytest.approx(2.0 - 0.2, abs=0.04)


def test_a_clip_with_an_odd_frame_size_is_cut(tmp_path: Path) -> None:
    src = tmp_path / "odd.mkv"
    _ff("-f", "lavfi", "-i", "testsrc2=s=160x90:r=30:d=1", "-vf", "format=yuv444p,scale=161:91,setsar=1", "-c:v", "ffv1", str(src))
    autocut.render_cut(src, [[0.0, 0.5]], tmp_path / "cut.mp4", 30.0)
    info = media.probe(tmp_path / "cut.mp4")
    assert (info.width, info.height, info.frames) == (160, 90, 15)


def _words_file(folder: Path, text: str = "Hello everyone and welcome.") -> Path:
    folder.mkdir(exist_ok=True)
    f = folder / "words.json"
    f.write_text(json.dumps(said(text), ensure_ascii=False), encoding="utf-8")
    return f


def _run(capsys: pytest.CaptureFixture[str], *args: object) -> tuple[int, str, str]:
    code = cli.main(["autocut", *map(str, args)])
    out, err = capsys.readouterr()
    return code, out, err


@pytest.mark.skipif(bool(media.missing_filters(["zscale", "tonemap"])), reason="this FFmpeg has no zscale")
def test_an_hdr_clip_becomes_sdr_and_the_user_is_told(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    src = tmp_path / "phone.mp4"
    colours = "setparams=range=tv:color_primaries=bt2020:color_trc=arib-std-b67:colorspace=bt2020nc"
    _ff("-f", "lavfi", "-i", f"testsrc2=s=160x90:r=30:d=2.5,format=yuv420p10le,{colours}", "-c:v", "libx265", "-x265-params", "log-level=error", str(src))
    code, out, _ = _run(capsys, _words_file(tmp_path / "in"), "--out", tmp_path / "out", "--video", src)
    assert code == 0
    info = media.probe(tmp_path / "out" / "cut.mp4")
    assert (info.hdr, info.color_transfer, info.pix_fmt) == (None, "bt709", "yuv420p")
    assert any("HDR" in line for line in json.loads(out)["warnings"])


def test_the_command_lists_time_words_and_reason_of_every_removal(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    words = _words_file(tmp_path / "in", "3 2 1 Action. | Welcome to our new hou- | Welcome to our new house.")
    code, out, _ = _run(capsys, words, "--out", tmp_path / "out", "--duration", "9")
    told = json.loads(out)
    assert code == 0
    assert told["dropped"] == [["slate", "3 2 1 Action."], ["earlier take", "Welcome to our new hou-"]]
    assert any('"3 2 1 Action."' in line and "0.2 to" in line for line in told["warnings"])
    assert "--keep-words" in told["warnings"][-1]
    listed = json.loads((tmp_path / "out" / "cut_plan.json").read_text(encoding="utf-8"))["dropped"]
    assert [sorted(d) for d in listed] == [["t0", "t1", "text", "why"]] * 2

    code, out, _ = _run(capsys, words, "--out", tmp_path / "out", "--duration", "9", "--keep-words")
    assert code == 0 and json.loads(out)["dropped"] == [] and json.loads(out)["warnings"] == []


def test_the_users_own_files_are_never_overwritten(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    words = _words_file(tmp_path)
    before = words.read_bytes()
    code, out, err = _run(capsys, words, "--out", tmp_path, "--duration", "5")
    assert (code, out) == (2, "")
    assert "words.json" in err and "another folder" in err
    assert words.read_bytes() == before

    clip = tmp_path / "out" / "cut.mp4"
    clip.parent.mkdir()
    _ff("-f", "lavfi", "-i", "color=s=160x90:r=30:d=2", "-pix_fmt", "yuv420p", str(clip))
    before = clip.read_bytes()
    code, _, err = _run(capsys, words, "--out", clip.parent, "--video", clip)
    assert code == 2 and "another folder" in err
    assert clip.read_bytes() == before

    # A cut of somebody else in the folder, and then one of an earlier run.
    other = tmp_path / "other" / "cut.mp4"
    other.parent.mkdir()
    other.write_bytes(b"mine")
    code, _, err = _run(capsys, words, "--out", other.parent, "--duration", "5")
    assert code == 2 and "already holds cut.mp4, and no earlier run made it" in err and other.read_bytes() == b"mine"
    assert [_run(capsys, words, "--out", tmp_path / "again", "--duration", "5")[0] for _ in range(2)] == [0, 0]


def test_a_line_break_in_a_word_does_not_reach_the_subtitles(tmp_path: Path) -> None:
    path = tmp_path / "words.json"
    path.write_text('[{"w": "New\\nYork ", "t0": 0.1, "t1": 0.4}]', encoding="utf-8")
    assert [w["w"] for w in autocut.read_words(path, 1.0)] == ["New York"]


GOOD = [{"w": "Hello", "t0": 0.1, "t1": 0.4}, {"w": "there.", "t0": 0.5, "t1": 0.9}]


@pytest.mark.parametrize(
    ("content", "says"),
    [
        ("not json", "not valid JSON"),
        ("[]", "no words"),
        ('"text"', "list of words"),
        ('{"text": "hello"}', "list of words"),
        ("[1, 2]", "word 1"),
        ('[{"word": "Hello", "start": 0.1, "end": 0.4}]', '"w"'),
        ('[{"w": "Hello", "t0": "0.1", "t1": 0.4}]', "number"),
        ('[{"w": "Hello", "t0": NaN, "t1": 0.4}]', "number"),
        ('[{"w": "Hello", "t0": true, "t1": 0.4}]', "number"),
        ('[{"w": "Hello", "t0": -0.5, "t1": 0.4}]', "before the clip"),
        ('[{"w": "  ", "t0": 0.1, "t1": 0.4}]', "no text"),
        ('[{"w": "Hello", "t0": 0.4, "t1": 0.1}]', "ends before it starts"),
        ('[{"w": "there", "t0": 0.6, "t1": 0.9}, {"w": "Hello", "t0": 0.1, "t1": 0.4}]', "sorted by time"),
        ('[{"w": "Hello", "t0": 0.1, "t1": 0.4}, {"w": "there", "t0": 7.0, "t1": 7.5}]', "clip is only 2 s"),
    ],
)
def test_a_wrong_words_file_is_named_in_one_line(tmp_path: Path, capsys: pytest.CaptureFixture[str], content: str, says: str) -> None:
    f = tmp_path / "w.json"
    f.write_text(content, encoding="utf-8")
    code, out, err = _run(capsys, f, "--out", tmp_path / "out", "--duration", "2")
    assert (code, out) == (2, "")
    assert says in err and "w.json" in err
    assert err.count("\n") == 1 and "Traceback" not in err and "Error" not in err
    assert not (tmp_path / "out").exists()


def test_other_wrong_input_is_named_in_one_line(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    good = tmp_path / "w.json"
    good.write_text(json.dumps(GOOD), encoding="utf-8")
    text = tmp_path / "notes.json"
    text.write_text('{"cut": {"max_gap_s": "long"}}', encoding="utf-8")
    out = tmp_path / "out"
    for args, says in [
        ([tmp_path / "none.json", "--duration", "2"], "file not found"),
        ([tmp_path, "--duration", "2"], "folder"),
        ([good, "--video", tmp_path / "none.mp4"], "file not found"),
        ([good, "--video", good], "video"),
        ([good, "--duration", "2", "--profile", tmp_path / "none.json"], "file not found"),
        ([good, "--duration", "2", "--profile", text], "max_gap_s"),
        ([good, "--duration", "0"], "--duration"),
        ([good, "--duration", "-3"], "--duration"),
        ([good, "--duration", "nan"], "--duration"),
    ]:
        code, _, err = _run(capsys, *args, "--out", out)
        assert code == 2, args
        assert says in err and err.count("\n") == 1, err
        assert not out.exists()
    code, _, err = _run(capsys, good, "--out", good, "--duration", "2")
    assert code == 2 and "folder" in err


def test_a_words_file_may_hold_a_list_or_an_object(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    f = tmp_path / "w.json"
    for text in (json.dumps(GOOD), json.dumps({"words": GOOD}), "\ufeff" + json.dumps(GOOD)):
        f.write_text(text, encoding="utf-8")
        code, out, _ = _run(capsys, f, "--out", tmp_path / "out", "--duration", "2")
        assert code == 0 and json.loads(out)["segments"] == 1


def test_help_names_the_command(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as stop:
        cli.main(["autocut", "--help"])
    assert stop.value.code == 0
    assert capsys.readouterr().out.startswith("usage: eyecanndy autocut ")
