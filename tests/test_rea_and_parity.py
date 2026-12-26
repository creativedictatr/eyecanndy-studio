"""Tests for offline rea-video bridge, frame motion parity gate, and scene-aware studio moments."""

from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from eyecanndy import atlas_bridge, parity, rea_bridge, studio


def test_rea_bridge_parse_validation_and_atlas_mapping(tmp_path: Path) -> None:
    sample = {
        "schema": "rea_video.breakdown.v1",
        "tool": {"version": "0.1.0"},
        "source": {
            "filename": "clip.mp4",
            "duration": 3.0,
            "fps": 30.0,
            "width": 1080,
            "height": 1920,
            "aspect_ratio": "9:16",
            "has_audio": True,
            "rotation": 0,
            "sha256_head": "abc123",
        },
        "summary": {
            "verdict": "filmed + overlay",
            "confidence": 0.91,
            "production_mix": [{"label": "real_filmed", "seconds": 3.0, "ratio": 1.0}],
        },
        "shots": [
            {
                "id": "shot_001",
                "index": 1,
                "start": 0.0,
                "end": 1.4,
                "duration": 1.4,
                "start_frame": 0,
                "end_frame": 42,
                "transition_in": "whip_pan",
                "base": {"label": "real_filmed", "confidence": 0.92, "decided_by": "deterministic"},
                "aspects": {"camera": {"result": {"move": "whip_pan", "support": "handheld"}}},
                "overlay": {"boxes": [[10, 20, 100, 80]]},
                "faces": 0.8,
            },
            {
                "id": "shot_002",
                "index": 2,
                "start": 1.4,
                "end": 3.0,
                "duration": 1.6,
                "start_frame": 42,
                "end_frame": 90,
                "transition_in": "cut",
                "base": {"label": "coded_motion", "confidence": 0.86, "decided_by": "deterministic"},
                "aspects": {"camera": {"result": {"move": "crash_zoom", "support": "digital"}}},
                "overlay": {"boxes": [[20, 30, 120, 90], [30, 90, 150, 140]]},
                "faces": 0.7,
            },
        ],
    }
    bd_dir = tmp_path / "bd"
    bd_dir.mkdir()
    (bd_dir / "breakdown.json").write_text(json.dumps(sample), encoding="utf-8")
    (bd_dir / "VIDEO.md").write_text("# Breakdown\nShot 1 whip pan\n", encoding="utf-8")

    report = rea_bridge.parse_breakdown(bd_dir)
    assert report["evidence_only"] is True
    assert report["release_ready"] is False
    assert report["shot_count"] == 2
    assert report["local_path_leaks"] == []

    mapped = rea_bridge.map_to_studio(report)
    assert mapped["evidence_only"] is True
    assert mapped["release_ready"] is False
    assert mapped["recommended_format"] == "ad_pro"
    assert mapped["recommended_transition"] == "whip"
    atlas_ids = {t["id"] for t in atlas_bridge.load_atlas()}
    assert mapped["matched_techniques"]
    assert all(m["id"] in atlas_ids for m in mapped["matched_techniques"])

    drafts = rea_bridge.write_drafts(report, mapped, tmp_path / "drafts")
    picks = json.loads(Path(drafts["picks_draft"]).read_text(encoding="utf-8"))
    assert picks["source_video"] is None
    assert picks["evidence_only"] is True
    assert picks["release_ready"] is False

    scrubbed = rea_bridge.scrubbed_env({"GEMINI_API_KEY": "secret", "DOUBAO_KEY": "x", "PATH": "/usr/bin"})
    assert "GEMINI_API_KEY" not in scrubbed
    assert "DOUBAO_KEY" not in scrubbed
    assert "PATH" in scrubbed

    with pytest.raises(rea_bridge.ReaBridgeError, match="URLs"):
        rea_bridge.parse_breakdown("https://example.com/clip.mp4")

    sym = tmp_path / "sym_bd"
    sym.symlink_to(bd_dir)
    with pytest.raises(rea_bridge.ReaBridgeError, match="symlinks"):
        rea_bridge.parse_breakdown(sym)


def test_a_breakdown_of_another_clip_and_changed_drafts_are_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    clip, other = tmp_path / "clip.mp4", tmp_path / "other.mp4"
    clip.write_bytes(b"one")
    other.write_bytes(b"two")
    whole = hashlib.sha256(b"one").hexdigest()
    source = {"duration": 1.0, "fps": 30, "width": 1080, "height": 1920, "sha256_head": whole, "sha256": whole}
    shot = {"start": 0.0, "end": 1.0, "duration": 1.0}
    found = tmp_path / "breakdown.json"
    found.write_text(json.dumps({"schema": "rea_video.breakdown.v1", "source": source, "summary": {}, "shots": [shot]}), encoding="utf-8")
    report = rea_bridge.parse_breakdown(found, clip)
    assert report["source_sha256"] == whole
    with pytest.raises(rea_bridge.ReaBridgeError, match="does not match"):
        rea_bridge.parse_breakdown(found, other)

    # Two long recordings can start alike, so the sum of the beginning alone proves nothing there.
    monkeypatch.setattr(rea_bridge, "SHA256_HEAD_LIMIT", 2)
    source |= {"sha256_head": hashlib.sha256(b"on").hexdigest()}
    for whole_file, answer in ({}, "sha256 is missing"), ({"sha256": hashlib.sha256(b"onto").hexdigest()}, "does not match"):
        part = {k: v for k, v in source.items() if k != "sha256"} | whole_file
        found.write_text(json.dumps({"schema": "rea_video.breakdown.v1", "source": part, "summary": {}, "shots": [shot]}), encoding="utf-8")
        with pytest.raises(rea_bridge.ReaBridgeError, match=answer):
            rea_bridge.parse_breakdown(found, clip)

    mapped, drafts = rea_bridge.map_to_studio(report), tmp_path / "drafts"
    first = rea_bridge.write_drafts(report, mapped, drafts)
    rea_bridge.write_drafts(report, mapped, drafts)
    Path(first["yon_draft"]).write_text("my own words", encoding="utf-8")
    with pytest.raises(ValueError, match="yon_draft.md"):
        rea_bridge.write_drafts(report, mapped, drafts)
    assert Path(first["yon_draft"]).read_text(encoding="utf-8") == "my own words"


def test_parity_identical_and_drifted_frames(tmp_path: Path) -> None:
    ref_dir = tmp_path / "ref"
    same_dir = tmp_path / "same"
    diff_dir = tmp_path / "diff"
    for d in (ref_dir, same_dir, diff_dir):
        d.mkdir()

    im1 = Image.new("RGB", (160, 280), (18, 28, 46))
    ImageDraw.Draw(im1).rectangle((20, 40, 140, 220), fill=(56, 189, 248))
    im1.save(ref_dir / "00001.png")
    im1.save(same_dir / "00001.png")

    im2 = Image.new("RGB", (160, 280), (18, 28, 46))
    ImageDraw.Draw(im2).rectangle((10, 10, 150, 270), fill=(251, 113, 133))
    im2.save(diff_dir / "00001.png")

    ok = parity.compare_frame_dirs(ref_dir, same_dir, max_mae=0.01)
    assert ok["verdict"] == "PASS"
    assert ok["all_exact_match"] is True
    assert ok["max_mae"] == 0.0

    sheet = tmp_path / "parity_sheet.png"
    bad = parity.compare_frame_dirs(ref_dir, diff_dir, max_mae=0.02, out_sheet=sheet)
    assert bad["verdict"] == "FAIL"
    assert bad["all_exact_match"] is False
    assert bad["max_mae"] > 0.02
    assert sheet.is_file() and sheet.stat().st_size > 1000


def test_studio_moments_dedupe_and_contact_sheet(tmp_path: Path) -> None:
    clip = tmp_path / "scenes.mp4"
    r = subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=navy:s=320x180:d=1.2:r=15",
            "-f",
            "lavfi",
            "-i",
            "color=c=crimson:s=320x180:d=1.2:r=15",
            "-filter_complex",
            "[0:v][1:v]concat=n=2:v=1:a=0[v]",
            "-map",
            "[v]",
            str(clip),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert r.returncode == 0, r.stderr

    out_dir = tmp_path / "studio_ui"
    items = studio.moments(clip, out_dir, count=3, dedupe=True, max_candidates=8, contact_sheet=True)
    assert len(items) == 3
    for item in items:
        assert (out_dir / item["src"]).is_file()
    assert (out_dir / "frames" / "moments_sheet.png").is_file()
