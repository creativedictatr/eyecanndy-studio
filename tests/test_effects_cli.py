"""Tests for executable 83-effect atlas runner (`eyecanndy effect`) and enriched `eyecanndy atlas`."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from eyecanndy import __main__ as cli
from eyecanndy import effects, qc


def _make_video(path: Path, freq: int = 440, duration: float = 1.4, phase: float = 0.0) -> None:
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
                f"color=c=0x1e293b:s=160x90:r=30:d={duration:g},format=yuv420p,"
                f"geq=lum='75+14*sin(2*PI*T*0.5+X/30+{phase:g})':cb=138:cr=118,scale=320:180"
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
