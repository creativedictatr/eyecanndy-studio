"""Tests for executable 83-effect atlas runner (`eyecanndy effect`) and enriched `eyecanndy atlas`."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from eyecanndy import __main__ as cli
from eyecanndy import effects, qc


def _make_video(
    path: Path, freq: int = 440, duration: float = 1.4, phase: float = 0.0, size: tuple[int, int] = (320, 180)
) -> None:
    w, h = size
    sw = max(64, (w // 2) // 2 * 2)
    sh = max(64, (h // 2) // 2 * 2)
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            (
                f"color=c=0x1e293b:s={sw}x{sh}:r=30:d={duration:g},format=yuv420p,"
                f"geq=lum='75+14*sin(2*PI*T*0.5+X/30+{phase:g})':cb=138:cr=118,scale={w}:{h}"
            ),
            "-f",
            "lavfi",
            "-i",
            f"aevalsrc=0.21*sin(2*PI*{freq}*t)|0.21*sin(2*PI*{freq}*t):s=48000:d={duration:g}",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-shortest",
            str(path),
        ],
        check=True,
    )


def test_list_effects_covers_all_83_ffmpeg_routes() -> None:
    all_fx = effects.list_effects()
    assert len(all_fx) == 83
    singles = effects.list_effects(inputs="single")
    duals = effects.list_effects(inputs="dual")
    gens = effects.list_effects(inputs="generator")
    assert len(singles) + len(duals) + len(gens) == 83
    assert len(gens) == 1 and gens[0]["id"] == "title-card"


def test_cli_atlas_show_and_enriched_search(capsys) -> None:
    assert cli.main(["atlas", "show", "crash-zoom"]) == 0
    show_data = json.loads(capsys.readouterr().out)
    assert show_data["id"] == "crash-zoom"
    assert show_data["inputs"] == "single"
    assert show_data["ffmpeg"]

    assert cli.main(["atlas", "show", "nonexistent-tech-xyz"]) == 2
    capsys.readouterr()

    assert cli.main(["atlas", "search", "pedestal", "--limit", "5"]) == 0
    search_data = json.loads(capsys.readouterr().out)
    row = next(r for r in search_data["techniques"] if r["id"] == "pedestal")
    assert row["kinetik_effect"] == "parallax"
    assert row["has_web"] is True
    assert row["inputs"] is None


def test_apply_single_dual_and_generator_with_qc(tmp_path: Path) -> None:
    a = tmp_path / "a.mp4"
    b = tmp_path / "b.mp4"
    _make_video(a, 440, duration=1.4)
    _make_video(b, 550, duration=1.4)

    out_vig = tmp_path / "vignette.mp4"
    rc_vig = cli.main(["effect", "apply", "vignette", str(a), str(out_vig), "--qc"])
    assert rc_vig == 0 and out_vig.is_file()

    # Short 1.4s clips trigger automatic offset adjustment from template offset=2 and audio acrossfade
    out_whip = tmp_path / "whip.mp4"
    res_whip = effects.apply_effect(
        "whip-transition", a, out_whip, second=b, run_qc=True
    )
    assert res_whip["exit_code"] == 0, res_whip
    assert res_whip["adjusted_offset_s"] < 1.2
    assert out_whip.is_file()

    # Title card generator writes a black background text plate; verify geometry + flash safety
    out_title = tmp_path / "title.mp4"
    res_title = effects.apply_effect(
        "title-card", None, out_title, text="Room 1: Patio", duration=1.2, run_qc=False
    )
    assert res_title["exit_code"] == 0 and out_title.is_file()
    qc_title = qc.audit_video(out_title, allow_silent=True)
    assert qc_title["video"]["width"] == 1280 and qc_title["gates"]["no_flash_hazard"] == "PASS"


def test_apply_effect_rejects_bad_inputs_overwrite_and_non_ffmpeg(tmp_path: Path) -> None:
    a = tmp_path / "clip.mp4"
    _make_video(a, 440, duration=1.0)

    # Same-file overwrite guard
    r_same = effects.apply_effect("vignette", a, a)
    assert r_same["exit_code"] == 2

    # URL rejection
    r_url = effects.apply_effect("vignette", Path("https://example.com/a.mp4"), tmp_path / "out.mp4")
    assert r_url["exit_code"] == 2

    # Control characters rejected in title-card text
    r_ctl = effects.apply_effect("title-card", None, tmp_path / "t.mp4", text="bad\nline")
    assert r_ctl["exit_code"] == 2

    # Dual effect requires --second
    r_nodual = effects.apply_effect("whip-transition", a, tmp_path / "d.mp4")
    assert r_nodual["exit_code"] == 2

    # Non-FFmpeg technique returns clear shooting/editing guidance and exit 2
    r_guide = effects.apply_effect("pedestal", a, tmp_path / "p.mp4")
    assert r_guide["exit_code"] == 2
    assert r_guide["status"] == "UNSUPPORTED_FFMPEG"
    assert r_guide["how_to_shoot"] and r_guide["kinetik_effect"] == "parallax"


def test_all_83_ffmpeg_routes_execute_plus_single_sided_audio_and_missing_ffmpeg(tmp_path: Path, monkeypatch) -> None:
    a = tmp_path / "clip_a.mp4"
    b = tmp_path / "clip_b.mp4"
    b_silent = tmp_path / "clip_b_silent.mp4"
    _make_video(a, 440, duration=1.2)
    _make_video(b, 550, duration=1.2, phase=1.5)
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-i", str(b), "-c:v", "copy", "-an", str(b_silent)],
        check=True,
    )

    fxs = effects.list_effects()
    assert len(fxs) == 83
    for idx, fx in enumerate(fxs):
        out = tmp_path / f"fx_{idx:02d}_{fx['id']}.mp4"
        mode = fx["inputs"]
        if mode == "generator":
            res = effects.apply_effect(fx["id"], None, out, text="FX DEMO", duration=1.0, timeout_s=30)
        elif mode == "dual":
            res = effects.apply_effect(fx["id"], a, out, second=b, timeout_s=30)
        else:
            res = effects.apply_effect(fx["id"], a, out, timeout_s=30)
        assert res["exit_code"] == 0, f"{fx['id']} failed: {res}"
        assert out.is_file() and out.stat().st_size > 0

    # Single-sided audio on dual xfade disables mismatched audio stream cleanly instead of failing
    whip_mixed = tmp_path / "whip_single_audio.mp4"
    res_mixed = effects.apply_effect("whip-transition", a, whip_mixed, second=b_silent, run_qc=True, allow_silent=True)
    assert res_mixed["exit_code"] == 0, res_mixed

    # Missing ffmpeg binary returns structured JSON error instead of raising FileNotFoundError
    monkeypatch.setattr(effects.subprocess, "run", lambda *args, **kwargs: (_ for _ in ()).throw(FileNotFoundError("ffmpeg missing")))
    r_missing = effects.apply_effect("vignette", a, tmp_path / "missing_bin.mp4")
    assert r_missing["exit_code"] == 2
    assert "failed to execute ffmpeg" in r_missing["error"]


def test_apply_effect_portrait_aspect_and_mismatched_dual_error(tmp_path: Path, monkeypatch) -> None:
    p1 = tmp_path / "p1.mp4"
    p2 = tmp_path / "p2.mp4"
    land = tmp_path / "land.mp4"
    _make_video(p1, 440, duration=1.2, size=(180, 320))
    _make_video(p2, 550, duration=1.2, phase=1.5, size=(180, 320))
    _make_video(land, 440, duration=1.2, size=(320, 180))

    out_p = tmp_path / "port_vig.mp4"
    r_p = effects.apply_effect("vignette", p1, out_p, run_qc=True)
    assert r_p["exit_code"] == 0 and qc.audit_video(out_p)["video"]["width"] == 180

    out_whip = tmp_path / "port_whip.mp4"
    r_w = effects.apply_effect("whip-transition", p1, out_whip, second=p2, run_qc=True)
    assert r_w["exit_code"] == 0 and qc.audit_video(out_whip)["video"]["height"] == 320

    r_mismatch = effects.apply_effect("whip-transition", p1, tmp_path / "mismatch.mp4", second=land)
    assert r_mismatch["exit_code"] != 0 and r_mismatch["status"] == "ERROR"

    # Non-finite timeout_s and mkdir OSError both return structured exit_code=2 JSON errors without exposing home dir
    for bad_t in (float("nan"), float("inf"), 0, -1):
        r_bad_t = effects.apply_effect("vignette", p1, tmp_path / "bad_t.mp4", timeout_s=bad_t)
        assert r_bad_t["exit_code"] == 2 and r_bad_t["status"] == "ERROR"

    monkeypatch.setattr(effects.Path, "home", classmethod(lambda cls: tmp_path))
    r_dry = effects.apply_effect("vignette", p1, tmp_path / "dry_home.mp4", dry_run=True)
    dry_json = json.dumps(r_dry)
    assert r_dry["exit_code"] == 0 and str(tmp_path) not in dry_json and "~/dry_home.mp4" in dry_json

    r_home_ok = effects.apply_effect("vignette", p1, tmp_path / "ok_home.mp4")
    ok_json = json.dumps(r_home_ok)
    assert r_home_ok["exit_code"] == 0 and str(tmp_path) not in ok_json and "~/ok_home.mp4" in ok_json

    blocked_parent = tmp_path / "regular_file_blocker"
    blocked_parent.write_text("x", encoding="utf-8")
    r_mkdir = effects.apply_effect("vignette", p1, blocked_parent / "out.mp4")
    mkdir_json = json.dumps(r_mkdir)
    assert r_mkdir["exit_code"] == 2 and r_mkdir["status"] == "ERROR"
    assert "failed to execute ffmpeg" in r_mkdir["error"]
    assert str(tmp_path) not in mkdir_json and "~/regular_file_blocker" in mkdir_json
