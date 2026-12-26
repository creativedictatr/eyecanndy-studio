"""Tests for all 12 autoplan formats, universal face_clear, direction parsing, and autocut."""

from __future__ import annotations

from pathlib import Path

from PIL import ImageFont

from eyecanndy import atlas_bridge, autocut, autoplan, core

POPPINS_BLACK = Path(autoplan.__file__).resolve().parent / "fonts" / "Poppins-Black.ttf"
SAMPLE_WORDS = [
    {"w": "Welcome", "t0": 0.1, "t1": 0.35},
    {"w": "to", "t0": 0.36, "t1": 0.45},
    {"w": "our", "t0": 0.46, "t1": 0.6},
    {"w": "$48,500", "t0": 0.62, "t1": 1.05},
    {"w": "studio", "t0": 1.08, "t1": 1.4},
    {"w": "system.", "t0": 1.42, "t1": 1.85},
    {"w": "December", "t0": 1.9, "t1": 2.3},
    {"w": "12th", "t0": 2.32, "t1": 2.7},
    {"w": "is", "t0": 2.72, "t1": 2.85},
    {"w": "live.", "t0": 2.88, "t1": 3.2},
]


def _person(size: tuple[int, int]) -> dict:
    w, h = size
    return {
        "head_top": round(0.18 * h),
        "bottom": round(0.95 * h),
        "cx": round(0.5 * w),
        "face_rows": [round(0.20 * h), round(0.42 * h)],
        "probe": round(0.27 * h),
    }


def test_all_12_formats_generate_valid_plans() -> None:
    assert len(autoplan.FORMATS) == 12
    for fmt in sorted(autoplan.FORMATS):
        size = (1920, 1080) if fmt == "podcast_16x9" else (1080, 1920)
        fps = 30.0
        n_frames = round(3.4 * fps)
        plan = autoplan.make_plan(
            SAMPLE_WORDS,
            n_frames,
            fps,
            size,
            _person(size),
            {"format": fmt, "year": 2026},
            cuts=[1.85],
        )
        errs = core.validate_plan(plan, n_frames, len(SAMPLE_WORDS))
        assert errs == [], f"{fmt} produced invalid plan: {errs}"
        assert plan["format"] == fmt
        sync_rows = core.sync_table(plan["elements"], SAMPLE_WORDS, fps)
        assert all(r["ok"] for r in sync_rows), f"{fmt} failed sync_table bounds: {sync_rows}"


def test_universal_face_clear_avoids_bystander_faces_across_formats() -> None:
    size = (1080, 1920)
    fps = 30.0
    n_frames = round(3.4 * fps)
    # Put a bystander face directly across the default chest caption band. The two-line phrases of glow need more room.
    tall_box, small_box = [420, 860, 660, 1040], [460, 860, 620, 980]

    glow_words = [
        {"w": "welcome", "t0": 0.1, "t1": 0.4},
        {"w": "to", "t0": 0.42, "t1": 0.6},
        {"w": "Istanbul", "t0": 0.65, "t1": 1.1},
        {"w": "studio.", "t0": 1.15, "t1": 1.6},
        {"w": "See", "t0": 1.7, "t1": 2.1},
        {"w": "more", "t0": 2.15, "t1": 2.6},
        {"w": "today.", "t0": 2.65, "t1": 3.1},
    ]

    for fmt in ("story", "fast", "ad_pro", "realtor_3d", "vox_collage", "luxe", "glow"):
        wds, bystander_box = (glow_words, small_box) if fmt == "glow" else (SAMPLE_WORDS, tall_box)
        faces = [[bystander_box] for _ in range(n_frames)]
        plan = autoplan.make_plan(
            wds,
            n_frames,
            fps,
            size,
            _person(size),
            {"format": fmt, "year": 2026},
            faces=faces,
        )
        front_caps = [
            e for e in plan["elements"]
            if e.get("layer") != "back" and e["type"] in ("lead", "combo")
        ]
        assert front_caps, f"no front captions/combos in {fmt}"
        for el in front_caps:
            half = max(32.0, (el.get("h") or el.get("size") or 48) * 0.65)
            ly0, ly1 = el["y"] - half, el["y"] + half
            overlaps = bystander_box[1] < ly1 and ly0 < bystander_box[3]
            assert not overlaps, f"{fmt} failed to shift {el['id']} off bystander face"
        if fmt == "ad_pro":  # no row is left for the amount, and it must not cover the captions either
            assert not [e for e in front_caps if e["id"].startswith("fact")]
            assert any("$48,500 is not shown as a panel" in note for note in plan["warnings"])
        assert not [note for note in plan.get("warnings", []) if "covers another face" in note]

    plan = autoplan.make_plan(glow_words, n_frames, fps, size, _person(size), {"format": "glow", "year": 2026}, faces=[[tall_box]] * n_frames)
    assert [note for note in plan["warnings"] if "covers another face" in note], "text that must stand on a face is told"


def test_parse_direction_overrides_format_widgets_and_speaker() -> None:
    brief = """
    Format: ad_pro
    Transition: kamçı
    Widgets: balance, searchbar, bar_chart
    Headline: Fast Launch
    Speaker: Deniz
    """
    direction = atlas_bridge.parse_direction(brief)
    assert direction["format"] == "ad_pro"
    assert direction["transition"] == "whip"
    assert {"balance", "searchbar", "bar_chart"}.issubset(direction["widgets"])
    assert direction["headline"] == "Fast Launch"
    assert direction["speaker"] == "Deniz"


def test_parse_direction_handles_uppercase_turkish_dotted_i() -> None:
    upper = "BİÇİM: REKLAM\nGEÇİŞ: KAMÇI\nBAŞLIK: Hızlı Çıkış\nKONUŞMACI: Deniz\nÜNVAN: Kurucu\n"
    d = atlas_bridge.parse_direction(upper)
    assert d["format"] == "ad_pro"
    assert d["transition"] == "whip"
    assert d["headline"] == "Hızlı Çıkış"
    assert d["speaker"] == "Deniz"
    assert d["role"] == "Kurucu"

    decomposed = "BI\u0307ÇI\u0307M: KOLAJ"
    d2 = atlas_bridge.parse_direction(decomposed)
    assert d2["format"] == "vox_collage"


def test_autocut_drops_slate_and_retakes() -> None:
    words = [
        {"w": "3", "t0": 0.0, "t1": 0.2},
        {"w": "2", "t0": 0.25, "t1": 0.45},
        {"w": "1", "t0": 0.5, "t1": 0.7},
        {"w": "Action.", "t0": 0.75, "t1": 1.0},
        {"w": "Hello", "t0": 1.7, "t1": 1.9},
        {"w": "hello", "t0": 1.95, "t1": 2.15},
        {"w": "world", "t0": 2.2, "t1": 2.5},
        {"w": "today.", "t0": 2.55, "t1": 2.9},
    ]
    plan = autocut.cut_plan(words, 3.3, fps=30.0)
    assert any(d["why"] == "slate" for d in plan["dropped"])
    kept_words = [w["w"] for w in plan["words"]]
    assert "Action." not in kept_words
    assert "world" in kept_words


def test_story_long_keyword_fits_safe_width_and_repair_shrinks_word_size() -> None:
    words = [
        {"w": "Havalar", "t0": 0.1, "t1": 0.55},
        {"w": "bugün", "t0": 0.6, "t1": 0.9},
        {"w": "gerçekten", "t0": 0.95, "t1": 1.35},
        {"w": "incredible", "t0": 1.4, "t1": 1.95},
        {"w": "durumda.", "t0": 2.0, "t1": 2.5},
    ]
    size = (1080, 1920)
    fps = 30.0
    n_frames = round(2.8 * fps)
    pip_box = [699, 159, 943, 528]
    faces = [[pip_box] for _ in range(n_frames)]
    person = {"head_top": 163, "bottom": 1600, "cx": 540, "face_rows": [163, 560], "probe": 336}

    plan = autoplan.make_plan(words, n_frames, fps, size, person, {"format": "story", "year": 2026}, faces=faces)
    kws = [e for e in plan["elements"] if e["type"] == "word"]
    assert kws
    for kw in kws:
        assert kw["size"] < round(0.16 * min(size))
        assert ImageFont.truetype(str(POPPINS_BLACK), kw["size"]).getlength(kw["text"]) <= kw["maxWidth"]
        half_h = kw["size"] * 0.62 + 12.0
        assert not (pip_box[1] < kw["y"] + half_h and kw["y"] - half_h < pip_box[3]), f"{kw['id']} overlaps PIP face"

    repaired = autoplan.repair(
        plan,
        {"gates": {"inside_safe": "FAIL"}, "text": {"required_px": 30.0}, "qa": {}},
    )
    assert repaired is not None
    rep_kws = [e for e in repaired["elements"] if e["type"] == "word"]
    assert all(rk["size"] < orig["size"] for rk, orig in zip(rep_kws, kws, strict=True))
    assert all(rk["maxWidth"] < orig["maxWidth"] for rk, orig in zip(rep_kws, kws, strict=True))
