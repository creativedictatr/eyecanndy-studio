"""What `eyecanndy build` tells the person at the keyboard: why it refused, what failed and what to do."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from PIL import Image

from eyecanndy import __main__ as cli
from eyecanndy import autoplan, build, core

W, H, N, FPS = 320, 180, 6, 30
TEXT = {"id": "w0", "type": "word", "layer": "front", "text": "Hello", "size": 40, "x": W // 2, "y": H // 2, "t_in": 0.0, "t_out": N / FPS, "preset": "popIn"}
PLAN = {"fps": FPS, "duration": N / FPS, "size": [W, H], "camera": {"overscan": 1.0}, "elements": [TEXT], "qa": {"face_rows": [H // 5, H // 2], "safe": [0, 0, W, H]}}


@pytest.fixture
def job(tmp_path: Path) -> Path:
    for i in range(1, N + 1):
        for side, mode, colour in (("frames", "RGB", (20, 60, 140)), ("matte", "L", 0)):
            (tmp_path / "work" / side).mkdir(parents=True, exist_ok=True)
            Image.new(mode, (W, H), colour).save(tmp_path / "work" / side / f"{i:05d}.png")
    (tmp_path / "work" / "words.json").write_text("[]", encoding="utf-8")
    (tmp_path / "work" / "prep_receipt.json").write_text(json.dumps({"fps": FPS}), encoding="utf-8")
    (tmp_path / "plan.json").write_text(json.dumps(PLAN), encoding="utf-8")
    return tmp_path


def _approval(job: Path, **change) -> Path:
    sheet = job / "stills_sheet.png"
    sheet.write_bytes(b"sheet")
    sha = {name: hashlib.sha256((job / name).read_bytes()).hexdigest() for name in ("plan.json", "stills_sheet.png")}
    path = job / "stills_approval.json"
    path.write_text(
        json.dumps({"schema": "eyecanndy-stills-approval.v1", "status": "approved", "plan_sha256": sha["plan.json"], "stills_sheet": sheet.name, "stills_sheet_sha256": sha["stills_sheet.png"], **change}),
        encoding="utf-8",
    )
    return path


def _build(job: Path, capsys, *options: str) -> tuple[int, dict, str]:
    capsys.readouterr()
    code = cli.main(["build", str(job / "work"), str(job / "plan.json"), str(job / "out.mp4"), *options])
    out, err = capsys.readouterr()
    return code, json.loads(out), err


@pytest.mark.parametrize(
    ("change", "options", "reason", "file"),
    [
        ({"status": "pending"}, [], "pending", "stills_approval.json"),
        ({}, ["--require-approval", "nowhere.json"], "not found", "nowhere.json"),
        ({"plan_sha256": "0" * 64}, [], "plan changed", "--stills-only"),
        ({"stills_sheet_sha256": "0" * 64}, [], "stills_sheet changed", "--stills-only"),
        ({"stills_sheet": ""}, [], "incomplete", "stills_approval.json"),
    ],
)
def test_a_refused_build_gives_the_reason_and_the_file(job: Path, capsys, change: dict, options: list[str], reason: str, file: str) -> None:
    _approval(job, **change)
    code, said, err = _build(job, capsys, *options)
    assert code == 1 and list(said)[:3] == ["status", "plan_errors", "approval_verified"]
    assert said["status"] == "FAIL" and said["approval_verified"] is False and said["output"] is None
    assert reason in said["plan_errors"][0] and file in said["plan_errors"][0]
    assert said["plan_errors"][0] in err and "No video was written" in err and said["receipt"] in err
    assert json.loads(Path(said["receipt"]).read_text(encoding="utf-8"))["plan_errors"] == said["plan_errors"]
    assert set(said["gates"].values()) == {"FAIL", "NOT_RUN"} and [k for k, v in said["gates"].items() if v == "FAIL"] == ["plan_valid"]


def test_a_refused_build_says_that_an_older_video_is_older(job: Path, capsys) -> None:
    _approval(job, status="pending")
    (job / "out.mp4").write_bytes(b"from yesterday")
    code, said, err = _build(job, capsys)
    assert code == 1 and said["output"] is None and "earlier build" in err
    assert (job / "out.mp4").read_bytes() == b"from yesterday"


def test_a_failed_check_says_what_was_measured_and_what_to_do(job: Path, capsys) -> None:
    plan = {**PLAN, "elements": [{**TEXT, "size": 3}, {**TEXT, "id": "edge", "size": 60, "x": 0}], "qa": {**PLAN["qa"], "safe": [40, 20, W - 40, H - 20]}}
    (job / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    code, said, err = _build(job, capsys, "--allow-silent")
    assert code == 1 and said["output"] == str(job / "out.mp4") and (job / "out.mp4").is_file()
    text = next(r for r in said["reasons"] if r.startswith("text_readable"))
    assert "w0" in text and "3" in text and "5" in text  # 5 px is the smallest readable size at 180 px
    assert any(r.startswith("inside_safe") for r in said["reasons"])
    failed = {k for k, v in said["gates"].items() if v == "FAIL"}
    assert {r.split(":")[0] for r in said["reasons"]} == failed
    assert all(r in err for r in said["reasons"])


def test_a_passed_build_is_quiet_on_the_error_stream(job: Path, capsys) -> None:
    _approval(job)
    base = [sum(k * i for k, i in zip((40, 25, 10), (x, y, 1))) % 255 for y in range(H) for x in range(W)]
    for i in range(1, N + 1):  # footage that moves, so that nothing counts as frozen
        im = Image.new("L", (W, H))
        im.putdata([(v + 40 * i) % 255 for v in base])
        im.convert("RGB").save(job / "work" / "frames" / f"{i:05d}.png")
    code, said, err = _build(job, capsys, "--allow-silent")
    assert (code, said["status"], said["reasons"], err) == (0, "OFFLINE_VERIFIED_WITH_SKIPS", [], ""), (said, err)
    assert said["approval_verified"] is True and said["output"] == str(job / "out.mp4")


def test_checks_that_did_not_run_count_as_not_passed_and_start_no_repair() -> None:
    res = core.gates({"plan_errors": ["stills approval status is 'pending'"], "frames_expected": 6, "n_words": 0})
    assert res["status"] == "FAIL"
    assert res["gates"].pop("plan_valid") == "FAIL" and set(res["gates"].values()) == {"NOT_RUN"}
    assert {k: v["status"] for k, v in res["gate_details"].items() if k != "plan_valid"} == res["gates"]
    plan = {"size": [W, H], "elements": [{"id": "c", "type": "lead", "size": 30, "y": 90}]}
    assert autoplan.repair(plan, res) is None


@pytest.mark.parametrize("name", ["frames_in_file", "sync", "qa", "loudness_lufs", "black_or_freeze_events", "flash_screen", "speech_minus_sfx_lu", "camera_edge_frames", "max_concurrent_graphics", "text"])
def test_a_missing_measurement_never_passes(name: str) -> None:
    rec = {
        "plan_errors": [], "frames_expected": 6, "frames_in_file": 6, "sync": [], "loudness_lufs": -14.0, "true_peak_dbtp": -1.5, "black_or_freeze_events": 0,
        "qa": {"face_covered_frames_over_2pct": 0, "faces_measured": False, "graphics_px_outside_safe_max": 0}, "flash_screen": {"verdict": "PASS"}, "n_words": 1, "has_speech": True,
        "speech_minus_sfx_lu": 9.0, "camera_edge_frames": 0, "max_concurrent_graphics": 1, "text": {"min_px": 32.0, "required_px": 30.0},
    }
    assert core.gates(rec)["status"] == "OFFLINE_VERIFIED" and core.gates(rec)["reasons"] == []
    del rec[name]
    res = core.gates(rec)
    assert res["status"] == "FAIL" and "NOT_RUN" in res["gates"].values() and "FAIL" not in res["gates"].values()
    assert any("did not run" in r for r in res["reasons"])


def test_a_peak_that_the_stored_sound_lifts_over_the_limit_is_lowered(job: Path, capsys, monkeypatch) -> None:
    plan = {**PLAN, "sfx": [{"kind": "pop", "t": 0.05}]}
    (job / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    monkeypatch.setattr(build, "normalize", lambda *a, **k: ("volume=30dB,alimiter=limit=1:level=false", 2, "linear"))
    _build(job, capsys)
    receipt = json.loads((job / "work" / "build_receipt.json").read_text(encoding="utf-8"))
    assert receipt["sound_lowered_db"] > 0.9 and receipt["true_peak_dbtp"] <= core.TRUE_PEAK_MAX
    assert receipt["true_peak_dbtp"] == build.true_peak_dbtp(["-i", str(job / "out.mp4")])
    assert receipt["frames_in_file"] == N and not list(job.glob(".eyecanndy-*"))
