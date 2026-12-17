"""Fixture-based contract tests for FrameOps integration and clean public bundle export."""

from __future__ import annotations

import importlib.util
from pathlib import Path

from eyecanndy import atlas_bridge, flash_screen, rea_bridge, safe_zones

REPO_ROOT = Path(__file__).resolve().parent.parent


def _load_exporter():
    p = REPO_ROOT / "scripts" / "export_public_bundle.py"
    spec = importlib.util.spec_from_file_location("export_public_bundle", p)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_frameops_api_and_bundle_export_contract(tmp_path: Path) -> None:
    techniques = atlas_bridge.load_atlas()
    assert len(techniques) == 227

    hooks = atlas_bridge.search(role="hook", has_ffmpeg=True, limit=10)
    assert hooks and all(t["short_form_role"] == "hook" and t.get("ffmpeg") for t in hooks)

    plan = atlas_bridge.shot_plan("editorial paper collage documentary explainer on archival timelines")
    assert plan["format"] == "vox_collage"
    assert plan["techniques"]
    assert atlas_bridge.technique_by_id("crash-zoom") is not None

    rect_16x9 = safe_zones.safe_rect(1920, 1080)
    rect_9x16 = safe_zones.safe_rect(1080, 1920)
    assert (rect_16x9.x0, rect_16x9.y0, rect_16x9.x1, rect_16x9.y1) == (96, 65, 1824, 950)
    assert (rect_9x16.x0, rect_9x16.y0, rect_9x16.x1, rect_9x16.y1) == (65, 269, 1015, 1536)

    missing_scan = flash_screen.scan_video(str(tmp_path / "does_not_exist.mp4"))
    assert missing_scan["verdict"] == "ERROR"
    assert hasattr(rea_bridge, "parse_breakdown") and hasattr(rea_bridge, "map_to_studio")

    exporter = _load_exporter()
    bundle_dir = tmp_path / "public_bundle"
    res = exporter.export_bundle(REPO_ROOT, bundle_dir, overwrite=True)
    assert res["status"] == "CLEAN"
    assert res["atlas_entries"] == 227
    assert res["forbidden_hits"] == []
    assert res["media_or_cache_hits"] == []
    assert (bundle_dir / "atlas" / "techniques.json").is_file()
    assert (bundle_dir / "scripts" / "install.sh").is_file()
