"""Tests for atlas_bridge (227 techniques), studio constructor UI, and CLI."""

from __future__ import annotations

import json
from pathlib import Path

from eyecanndy import __main__ as cli
from eyecanndy import atlas_bridge, autoedit, autoplan, rea_bridge, review, studio


def test_atlas_bridge_loads_227_and_plans() -> None:
    atlas = atlas_bridge.load_atlas()
    assert len(atlas) == 227

    hits = atlas_bridge.search("crash zoom")
    assert any(t["id"] == "crash-zoom" for t in hits)

    hooks = atlas_bridge.search(role="hook", has_ffmpeg=True, limit=10)
    assert hooks and all(t["short_form_role"] == "hook" and t.get("ffmpeg") for t in hooks)

    sp = atlas_bridge.shot_plan("editorial paper collage documentary explainer on archival timelines")
    assert sp["format"] == "vox_collage"
    assert sp["techniques"]


def test_studio_library_builds_standalone_dashboard(tmp_path: Path) -> None:
    html_path = studio.library(tmp_path / "ui")
    assert html_path.is_file()
    content = html_path.read_text(encoding="utf-8")
    assert "Eyecanndy Studio" in content
    assert "Content-Security-Policy" in content
    assert "const esc =" in content
    assert '"ad_pro"' in content
    assert '"realtor_3d"' in content
    assert '"vox_collage"' in content
    assert '"podcast_16x9"' in content
    assert 'src=""' not in content
    assert '"id": "crash-zoom"' in content

    pkg_dir = Path(studio.__file__).resolve().parent
    comp_html = (pkg_dir / "comp.html").read_text(encoding="utf-8")
    render_js = (pkg_dir / "render.js").read_text(encoding="utf-8")
    assert "Content-Security-Policy" in comp_html
    assert "const esc =" in comp_html
    assert "page.route(" in render_js
    assert "blockedbyclient" in render_js


def test_cli_help_and_atlas_search(capsys) -> None:
    assert cli.main(["--help"]) == 0
    capsys.readouterr()
    assert cli.main(["atlas", "search", "whip", "--limit", "5"]) == 0
    out = capsys.readouterr().out
    data = json.loads(out)
    assert data["count"] >= 1


def test_format_atlas_ids_all_exist_in_atlas() -> None:
    atlas_ids = {t["id"] for t in atlas_bridge.load_atlas()}
    for fmt, ids in atlas_bridge.FORMAT_ATLAS_IDS.items():
        missing = [tid for tid in ids if tid not in atlas_ids]
        assert not missing, f"{fmt} references missing atlas IDs: {missing}"
    for cue, aid in rea_bridge._CAMERA_ATLAS_MAP:
        assert aid in atlas_ids, f"camera cue {cue!r} points to missing atlas id {aid!r}"
    for cue, aid in rea_bridge._TRANSITION_ATLAS_MAP:
        assert aid in atlas_ids, f"transition cue {cue!r} points to missing atlas id {aid!r}"


def test_vox_collage_uses_back_layer_and_html_pages_escape_and_set_csp(tmp_path: Path) -> None:
    person = {"head_top": 340, "bottom": 1820, "cx": 540, "face_rows": [380, 800], "probe": 520}
    words = [
        {"w": "Why", "t0": 0.1, "t1": 0.3},
        {"w": "this", "t0": 0.35, "t1": 0.6},
        {"w": "works", "t0": 0.65, "t1": 0.9},
        {"w": "today.", "t0": 0.95, "t1": 1.3},
    ]
    plan = autoplan.make_plan(words, 45, 30.0, (1080, 1920), person, {"format": "vox_collage"})
    col = next(e for e in plan["elements"] if e["type"] == "collage_scene")
    assert col["layer"] == "back"

    out = tmp_path / "run_x<script>"
    out.mkdir()
    sheet = out / "stills_sheet.png"
    sheet.write_bytes(b"png")
    st1 = out / "still_01.png"
    st1.write_bytes(b"png")
    plan_p = out / "plan_r0.json"
    plan_p.write_text('{"fps": 30, "elements": []}', encoding="utf-8")
    app_html = autoedit.write_stills_approval(out, sheet, [st1], plan_p, "ad_<script>")
    app_txt = app_html.read_text(encoding="utf-8")
    assert "Content-Security-Policy" in app_txt
    assert "ad_<script>" not in app_txt
    assert "&lt;script&gt;" in app_txt

    mp4 = out / "out_r0.mp4"
    mp4.write_bytes(b"fake_mp4")
    rev_html = review.page(out, "out_r0.mp4", "plan_r0.json")
    rev_txt = rev_html.read_text(encoding="utf-8")
    assert "Content-Security-Policy" in rev_txt
    assert "run_x<script>" not in rev_txt
