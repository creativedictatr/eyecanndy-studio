"""Tests for standalone ``eyecanndy qc`` video delivery audit."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

from eyecanndy import __main__ as cli
from eyecanndy import qc


def _make_clip(
    dst: Path,
    *,
    video_input: str = "testsrc2=s=640x360:r=30:d=2.0",
    audio_input: str | None = "aevalsrc=0.21*sin(2*PI*440*t)|0.21*sin(2*PI*440*t):s=48000:d=2.0",
    audio_filter: str | None = None,
    extra_video_args: list[str] | None = None,
) -> None:
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", video_input]
    if audio_input is not None:
        cmd.extend(["-f", "lavfi", "-i", audio_input])
    if audio_filter and audio_input is not None:
        cmd.extend(["-af", audio_filter])
    cmd.extend(["-pix_fmt", "yuv420p", *(extra_video_args or [])])
    if audio_input is not None:
        cmd.extend(["-c:a", "aac", "-b:a", "128k", "-shortest"])
    else:
        cmd.append("-an")
    cmd.append(str(dst))
    subprocess.run(cmd, check=True)


def test_qc_passes_clean_clip_and_writes_out(tmp_path: Path, capsys) -> None:
    clip = tmp_path / "clean.mp4"
    out_json = tmp_path / "reports" / "qc.json"
    _make_clip(clip)

    rc = cli.main(["qc", str(clip), "--json", "--out", str(out_json)])
    assert rc == 0
    stdout_report = json.loads(capsys.readouterr().out)
    assert stdout_report["status"] == "PASS"
    assert stdout_report["exit_code"] == 0
    assert all(v == "PASS" for v in stdout_report["gates"].values())
    assert stdout_report["safe_rect"]["aspect_class"] == "landscape_16_9"
    assert out_json.is_file()
    assert json.loads(out_json.read_text(encoding="utf-8")) == stdout_report


def test_qc_fails_loud_audio(tmp_path: Path) -> None:
    loud = tmp_path / "loud.mp4"
    _make_clip(
        loud,
        audio_input="aevalsrc=0.90*sin(2*PI*440*t)|0.90*sin(2*PI*440*t):s=48000:d=2.0",
    )

    rep = qc.audit_video(loud)
    assert rep["status"] == "FAIL"
    assert rep["exit_code"] == 1
    assert rep["gates"]["loudness_in_band"] == "FAIL"
    assert rep["gates"]["no_flash_hazard"] == "PASS"


def test_qc_silent_requires_allow_silent(tmp_path: Path) -> None:
    silent = tmp_path / "silent.mp4"
    _make_clip(silent, audio_input=None)

    rep_fail = qc.audit_video(silent)
    assert rep_fail["status"] == "FAIL"
    assert rep_fail["exit_code"] == 1
    assert rep_fail["gates"]["audio_present"] == "FAIL"
    assert rep_fail["gates"]["loudness_in_band"] == "FAIL"

    rep_ok = qc.audit_video(silent, allow_silent=True)
    assert rep_ok["status"] == "PASS_WITH_SKIPS"
    assert rep_ok["exit_code"] == 0
    assert rep_ok["gates"]["audio_present"] == "SKIPPED"
    assert rep_ok["gates"]["loudness_in_band"] == "SKIPPED"
    assert rep_ok["all_gates_run"] is False


def test_qc_fails_black_clip(tmp_path: Path) -> None:
    black = tmp_path / "black.mp4"
    _make_clip(black, video_input="color=c=black:s=384x216:r=24:d=2.0")

    rep = qc.audit_video(black)
    assert rep["status"] == "FAIL"
    assert rep["exit_code"] == 1
    assert rep["gates"]["no_black_or_freeze"] == "FAIL"


def test_qc_fails_4hz_strobe(tmp_path: Path) -> None:
    strobe = tmp_path / "strobe.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=384x216:r=24:d=0.125",
            "-f",
            "lavfi",
            "-i",
            "color=c=white:s=384x216:r=24:d=0.125",
            "-f",
            "lavfi",
            "-i",
            "aevalsrc=0.21*sin(2*PI*440*t)|0.21*sin(2*PI*440*t):s=48000:d=1.5",
            "-filter_complex",
            "[0:v][1:v]concat=n=2:v=1:a=0,loop=7:6:0[v]",
            "-map",
            "[v]",
            "-map",
            "2:a",
            "-t",
            "1.5",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            str(strobe),
        ],
        check=True,
    )

    rep = qc.audit_video(strobe)
    assert rep["status"] == "FAIL"
    assert rep["exit_code"] == 1
    assert rep["gates"]["no_flash_hazard"] == "FAIL"


def test_qc_missing_and_hdr_return_exit_2(tmp_path: Path, capsys) -> None:
    rc_missing = qc.main([str(tmp_path / "missing.mp4")])
    assert rc_missing == 2
    err = json.loads(capsys.readouterr().out)
    assert err["status"] == "ERROR"
    assert err["gates"]["container_valid"] == "ERROR"  # a file that is not there has not failed a check

    hdr = tmp_path / "hdr.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=384x216:r=24:d=0.45",
            "-f",
            "lavfi",
            "-i",
            "aevalsrc=0.21*sin(2*PI*440*t)|0.21*sin(2*PI*440*t):s=48000:d=0.45",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p10le",
            "-x264-params",
            "colorprim=bt2020:transfer=arib-std-b67:colormatrix=bt2020nc",
            "-c:a",
            "aac",
            str(hdr),
        ],
        check=True,
    )
    rc_hdr = qc.main([str(hdr)])
    rep_hdr_skip = qc.audit_video(hdr, skip_flash=True)
    assert rep_hdr_skip["status"] == "PASS_WITH_SKIPS"
    assert rep_hdr_skip["exit_code"] == 0
    assert rep_hdr_skip["metrics"]["flash"]["verdict"] == "SKIPPED"
    assert rep_hdr_skip["gates"]["no_flash_hazard"] == "SKIPPED"
    assert rep_hdr_skip["all_gates_run"] is False
    assert rc_hdr == 2
    hdr_res = json.loads(capsys.readouterr().out)
    assert hdr_res["status"] == "UNSUPPORTED"
    assert hdr_res["gates"]["no_flash_hazard"] == "UNSUPPORTED"


def test_qc_rejects_same_file_out_nan_and_ffprobe_failure(tmp_path: Path, capsys, monkeypatch) -> None:
    clip = tmp_path / "demo.mp4"
    clip.write_bytes(b"original-video-bytes")

    assert qc.main([str(clip), "--out", str(clip)]) == 2
    capsys.readouterr()
    assert clip.read_bytes() == b"original-video-bytes"

    link = tmp_path / "demo_link.mp4"
    link.symlink_to(clip)
    assert qc.main([str(clip), "--out", str(link)]) == 2
    capsys.readouterr()
    assert clip.read_bytes() == b"original-video-bytes"

    hardlink = tmp_path / "demo_hardlink.mp4"
    os.link(clip, hardlink)
    assert qc.main([str(clip), "--out", str(hardlink)]) == 2
    capsys.readouterr()
    assert clip.read_bytes() == b"original-video-bytes"

    nan_rep = qc.audit_video(clip, lufs_min=float("nan"))
    assert nan_rep["status"] == "ERROR"
    assert nan_rep["exit_code"] == 2

    def _boom(*args, **kwargs):
        raise FileNotFoundError("ffprobe missing")

    monkeypatch.setattr(subprocess, "run", _boom)
    probe_err = qc.audit_video(clip)
    assert probe_err["status"] == "ERROR"
    assert probe_err["exit_code"] == 2

    def _timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd="ffprobe", timeout=60)

    monkeypatch.setattr(subprocess, "run", _timeout)
    timeout_err = qc.audit_video(clip)
    assert timeout_err["status"] == "ERROR"
    assert timeout_err["exit_code"] == 2


def test_qc_handles_nonfinite_audio_metrics_safely(tmp_path: Path, capsys, monkeypatch) -> None:
    clip = tmp_path / "valid_header.mp4"
    _make_clip(clip, video_input="testsrc2=s=384x216:r=24:d=0.45", audio_input="aevalsrc=0.21*sin(2*PI*440*t)|0.21*sin(2*PI*440*t):s=48000:d=0.45")

    monkeypatch.setattr(qc.build, "_integrated_lufs", lambda *a, **kw: float("nan"))
    monkeypatch.setattr(qc.build, "true_peak_dbtp", lambda *a, **kw: float("inf"))
    rc = qc.main([str(clip), "--skip-flash", "--json"])
    assert rc == 1
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "FAIL"
    assert out["gates"]["loudness_in_band"] == "FAIL"
    assert out["metrics"]["integrated_lufs"] is None
    assert out["metrics"]["true_peak_dbtp"] is None
