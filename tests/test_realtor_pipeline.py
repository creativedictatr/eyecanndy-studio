"""Tests for real-estate (`realtor_3d`) parsing, concurrency, multi-clip assembly, and --broll mode."""

from __future__ import annotations

import builtins
import json
import shutil
import subprocess
from pathlib import Path

from eyecanndy import __main__ as cli
from eyecanndy import atlas_bridge, autoedit, autoplan, build, core, qc, realtor


def _make_broll_clip(path: Path, phase: float = 0.0, duration: float = 1.6, size: str = "360x640") -> None:
    w, h = (int(v) for v in size.split("x"))
    sw = max(64, (w // 4) // 2 * 2)
    sh = max(64, (h // 4) // 2 * 2)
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
                f"geq=lum='75+14*sin(2*PI*T*0.5+Y/30+{phase:g})':cb=138:cr=118,scale={w}:{h}"
            ),
            "-pix_fmt",
            "yuv420p",
            str(path),
        ],
        check=True,
    )


def test_parse_direction_bilingual_realtor_fields() -> None:
    brief = """
    Biçim: emlak
    Başlık: Deniz Manzaralı Dubleks
    Fiyat: ₺24.5M
    Alan: 185 m²
    Oda: 4+1
    İlçe: Çeşme
    Kat: 3. Kat
    Özellikler: Akıllı Ev, Teras, Otopark
    Odalar: 0.4=Dış Cephe, 2.5=Salon, 5.0=Teras
    İletişim: Özel Tur Ayırt
    Danışman: Studio Advisors
    Telefon: +90 555 000 0000
    """
    d = atlas_bridge.parse_direction(brief)
    assert d["format"] == "realtor_3d"
    assert d["headline"] == "Deniz Manzaralı Dubleks"
    assert d["price"] == "₺24.5M"
    assert d["area"] == "185 m²"
    assert d["rooms"] == "4+1"
    assert d["location"] == "Çeşme"
    assert d["floor"] == "3. Kat"
    assert d["features"] == ["Akıllı Ev", "Teras", "Otopark"]
    assert d["callouts"] == [
        {"t": 0.4, "label": "Dış Cephe"},
        {"t": 2.5, "label": "Salon"},
        {"t": 5.0, "label": "Teras"},
    ]
    assert d["cta"] == "Özel Tur Ayırt"
    assert d["agent"] == "Studio Advisors"
    assert d["phone"] == "+90 555 000 0000"


def test_realtor_3d_data_driven_cards_no_fabricated_specs_and_bounded_concurrency() -> None:
    person = {"head_top": 346, "bottom": 1824, "cx": 540, "face_rows": [384, 806], "probe": 538}
    # 1. Explicit brief populates real cards & sequenced pills with concurrency <= 4
    brief = """
    Format: realtor_3d
    Headline: Urla Stone Villa
    Price: $650,000
    Area: 210 m²
    Rooms: 4+1
    Callouts: 0.4=Garden, 2.2=Salon, 4.0=Terrace
    CTA: Book Viewing
    """
    direction = atlas_bridge.parse_direction(brief)
    plan = autoplan.make_plan([], 180, 30.0, (1080, 1920), person, {"format": "realtor_3d"}, direction=direction)
    assert core.validate_plan(plan, 180, 0) == []
    peak, _, _ = core.concurrency(plan["elements"], 30.0, 180)
    assert peak <= core.MAX_CONCURRENT
    orb = next(e for e in plan["elements"] if e["type"] == "orbit_cards")
    vals = {c["title"]: c["value"] for c in orb["cards"]}
    assert vals["Price"] == "$650,000"
    assert vals["Area"] == "210 m²"
    assert vals["Layout"] == "4+1"
    assert any(e["id"].startswith("room_") for e in plan["elements"])
    assert any(e["id"] == "cta_pill" for e in plan["elements"])

    # 2. Spoken transcript extraction works without a listing brief
    spoken = [
        {"w": "Modern", "t0": 0.1, "t1": 0.4},
        {"w": "4+1", "t0": 0.45, "t1": 0.8},
        {"w": "residence", "t0": 0.85, "t1": 1.2},
        {"w": "185 m²", "t0": 1.25, "t1": 1.7},
        {"w": "at", "t0": 1.75, "t1": 1.9},
        {"w": "$950,000.", "t0": 1.95, "t1": 2.4},
    ]
    plan_sp = autoplan.make_plan(spoken, 90, 30.0, (1080, 1920), person, {"format": "realtor_3d"})
    orb_sp = next(e for e in plan_sp["elements"] if e["type"] == "orbit_cards")
    vals_sp = {c["title"]: c["value"] for c in orb_sp["cards"]}
    assert vals_sp.get("Layout") == "4+1"
    assert vals_sp.get("Area") == "185 m²"
    assert "$950,000" in vals_sp.get("Price", "")

    # 3. Empty words + empty direction produces neutral labels, never hardcoded 3+1/South/Direct
    plan_empty = autoplan.make_plan([], 90, 30.0, (1080, 1920), person, {"format": "realtor_3d"})
    orb_empty = next(e for e in plan_empty["elements"] if e["type"] == "orbit_cards")
    empty_vals = {c.get("value") for c in orb_empty["cards"]}
    assert "3+1" not in empty_vals and "South" not in empty_vals and "Direct" not in empty_vals

    # 4. ad_pro respects Target override
    ad_dir = atlas_bridge.parse_direction("Format: ad_pro\nTarget: ₺2.5M\nWidgets: balance\n")
    ad_plan = autoplan.make_plan(spoken, 90, 30.0, (1080, 1920), person, {"format": "ad_pro"}, direction=ad_dir)
    bal = next(e for e in ad_plan["elements"] if e.get("widget") == "balance")
    assert f"{bal['prefix']}{round(bal['target'])}{bal['suffix']}" == "₺2.5M", "the counter must end on the figure of the brief, not on a rounded one"


def test_realtor_assemble_tour_and_broll_no_ml(tmp_path: Path, monkeypatch) -> None:
    # Verify --broll workflow never imports faster_whisper or rembg
    real_import = builtins.__import__

    def guarded_import(name, globals=None, locals=None, fromlist=(), level=0):
        if name in ("faster_whisper", "rembg", "onnxruntime"):
            raise AssertionError(f"{name} should not be imported in --broll mode")
        return real_import(name, globals, locals, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", guarded_import)

    c1 = tmp_path / "01_exterior.mp4"
    c2 = tmp_path / "02_living_room.mp4"
    _make_broll_clip(c1, 0.0, duration=1.5)
    _make_broll_clip(c2, 1.5, duration=1.5)

    listing = realtor.init_listing(tmp_path / "listing.md")
    assert "realtor_3d" in listing.read_text(encoding="utf-8")
    # Existing listing.md is protected unless force=True / --force
    listing.write_text("Format: realtor_3d\nHeadline: Owner Verified Villa\n", encoding="utf-8")
    try:
        realtor.init_listing(listing)
        raise AssertionError("expected RealtorError on existing listing.md without force")
    except realtor.RealtorError:
        pass
    assert "Owner Verified Villa" in listing.read_text(encoding="utf-8")
    assert cli.main(["realtor", "init", str(listing), "--force"]) == 0
    assert "Owner Verified Villa" not in listing.read_text(encoding="utf-8")

    parsed_default = atlas_bridge.parse_direction(listing)
    assert parsed_default.get("format") == "realtor_3d"
    assert parsed_default.get("transition") == "whip"
    for unverified_key in (
        "headline", "price", "area", "rooms", "location", "floor",
        "features", "callouts", "cta", "agent", "phone", "music",
    ):
        assert unverified_key not in parsed_default, f"sample key {unverified_key!r} should be commented out"

    out_tour = tmp_path / "tour.mp4"
    res = realtor.assemble_tour(
        [c1, c2],
        out_tour,
        size="360x640",
        clip_dur=1.4,
        transition="whip",
        trans_dur=0.25,
        music="synth",
        yon=listing,
        run_qc=True,
    )
    assert res["status"] == "ASSEMBLED"
    assert res["qc"]["status"] == "PASS"
    assert [row["label"] for row in res["timeline"]] == ["Exterior", "Living Room"]
    assert (tmp_path / "tour_manifest.json").is_file()

    # Overwrite and URL guards
    try:
        realtor.assemble_tour([c1], c1)
        raise AssertionError("expected RealtorError on overwrite")
    except realtor.RealtorError:
        pass
    try:
        realtor.assemble_tour(["https://example.com/a.mp4"], tmp_path / "bad.mp4")
        raise AssertionError("expected RealtorError on URL")
    except realtor.RealtorError:
        pass

    # Exercise autoedit.run(..., broll=True, stills_only=False) bypass checks before Chromium render
    prof_path = Path(autoedit.__file__).resolve().parent / "styles" / "profile.json"
    monkeypatch.setattr(autoedit.still, "still_batch", lambda *a, **k: [])
    # Verify prep + autoedit broll path works when stills_only calls empty stub
    monkeypatch.setattr(autoedit, "build_contact_sheet", lambda imgs, out_p: (out_p.write_bytes(b"png"), out_p)[1])
    stills_res = autoedit.run(
        out_tour,
        tmp_path / "studio_broll",
        0.0,
        None,
        "360x640",
        prof_path,
        1,
        "realtor_3d",
        direction_path=listing,
        stills_only=True,
        broll=True,
    )
    assert stills_res["status"] == "STILLS_READY"
    prep_rec = json.loads((tmp_path / "studio_broll" / "work" / "prep_receipt.json").read_text(encoding="utf-8"))
    assert prep_rec["mode"] == "broll"
    assert prep_rec["faces"]["measured"] is False


def test_realtor_silence_phone_cta_mixed_resolutions_and_manifest_hygiene(tmp_path: Path, monkeypatch) -> None:
    # 1. Mixed landscape + portrait clips normalize cleanly into vertical tour with real silent audio stream
    c_land = tmp_path / "01_exterior.mp4"
    c_port = tmp_path / "02_kitchen.mp4"
    _make_broll_clip(c_land, 0.0, duration=1.5, size="480x270")
    _make_broll_clip(c_port, 1.5, duration=1.5, size="270x480")

    def fake_build_copy_base(work, plan_p, out_p, *args, **kwargs):
        shutil.copy2(Path(work) / "base.mp4", out_p)
        return {"status": "OFFLINE_VERIFIED", "gates": {"no_black_or_freeze": "PASS"}, "warnings": []}

    monkeypatch.setattr(autoedit, "build", fake_build_copy_base)
    monkeypatch.setattr(autoedit, "extras", lambda *a, **k: {})

    silent_studio = tmp_path / "studio_silent"
    res = realtor.assemble_tour(
        [c_land, c_port],
        tmp_path / "mixed_silent.mp4",
        size="360x640",
        clip_dur=1.4,
        transition="whip",
        trans_dur=0.25,
        music="none",
        studio_out=silent_studio,
        stills_only=False,
        run_qc=True,
        allow_silent=True,
    )
    assert res["exit_code"] == 0
    assert res["qc"]["status"] == "PASS_WITH_SKIPS"
    assert res["qc"]["metrics"]["has_audio"] is False
    assert res["qc"]["gates"]["no_black_or_freeze"] == "PASS"
    assert res["qc"]["gates"]["no_flash_hazard"] == "PASS"
    plan_silent = json.loads((silent_studio / "plan_r0.json").read_text(encoding="utf-8"))
    assert "music" not in plan_silent, "--music none must never silently revert to synth"
    assert build.music_track(silent_studio / "work", plan_silent, silent_studio) is None
    raw_manifest = (tmp_path / "tour_manifest.json").read_text(encoding="utf-8")
    manifest = json.loads(raw_manifest)
    assert manifest["music"] == "none"
    assert "/" not in manifest["out_video"] and "/" not in manifest["manifest"]
    assert str(Path.home()) not in raw_manifest

    # 2. Music: none in yon brief with music=None also preserves silence in full studio run
    yon_silent = tmp_path / "yon_silent.md"
    yon_silent.write_text("Format: realtor_3d\nHeadline: Quiet Loft\nMusic: none\n", encoding="utf-8")
    silent_yon_studio = tmp_path / "studio_yon_silent"
    res_yon_silent = realtor.assemble_tour(
        [c_land, c_port],
        tmp_path / "mixed_yon_silent.mp4",
        size="360x640",
        clip_dur=1.4,
        music=None,
        yon=yon_silent,
        studio_out=silent_yon_studio,
        stills_only=False,
        run_qc=True,
        allow_silent=True,
    )
    assert res_yon_silent["music"] == "none"
    assert res_yon_silent["qc"]["metrics"]["has_audio"] is False
    assert "music" not in json.loads((silent_yon_studio / "plan_r0.json").read_text(encoding="utf-8"))

    # 3. Explicit CLI --music synth overrides Music: none in yon brief cleanly
    res_override = realtor.assemble_tour(
        [c_land, c_port],
        tmp_path / "mixed_override_synth.mp4",
        size="360x640",
        clip_dur=1.4,
        music="synth",
        yon=yon_silent,
        run_qc=True,
    )
    assert res_override["music"] == "synth"
    assert res_override["qc"]["metrics"]["has_audio"] is True
    assert res_override["qc"]["metrics"]["true_peak_dbtp"] <= -1.2
    assert res_override["qc"]["status"] == "PASS"

    # 4. Studio failure and missing-output inconsistencies set exit_code=1 cleanly without masking via raw QC
    monkeypatch.setattr(autoedit, "build", lambda work, plan_p, out_p, *args, **kwargs: {"status": "FAIL", "gates": {"inside_safe": "FAIL"}, "warnings": []})
    res_fail = realtor.assemble_tour(
        [c_land, c_port],
        tmp_path / "mixed_studio_fail.mp4",
        size="360x640",
        clip_dur=1.4,
        music="synth",
        studio_out=tmp_path / "studio_fail",
        stills_only=False,
        run_qc=True,
    )
    assert res_fail["exit_code"] == 1
    assert res_fail["status"] == "FAIL"
    assert "qc" not in res_fail
    assert json.loads((tmp_path / "tour_manifest.json").read_text(encoding="utf-8"))["exit_code"] == 1

    monkeypatch.setattr(autoedit, "build", lambda work, plan_p, out_p, *args, **kwargs: {"status": "OFFLINE_VERIFIED", "gates": {}, "warnings": []})
    res_missing_out = realtor.assemble_tour(
        [c_land, c_port],
        tmp_path / "mixed_studio_missing_out.mp4",
        size="360x640",
        clip_dur=1.4,
        music="synth",
        studio_out=tmp_path / "studio_missing_out",
        stills_only=False,
        run_qc=True,
    )
    assert res_missing_out["exit_code"] == 1
    assert res_missing_out["status"] == "STUDIO_OUTPUT_MISSING"
    assert "qc" not in res_missing_out
    assert json.loads((tmp_path / "tour_manifest.json").read_text(encoding="utf-8"))["status"] == "STUDIO_OUTPUT_MISSING"

    # 5. Long CTA + Agent + Phone (>42 chars) preserves complete phone number
    assert qc is not None
    person = {"head_top": 346, "bottom": 1824, "cx": 540, "face_rows": [384, 806], "probe": 538}
    phone = "+90 555 123 4567"
    long_dir = atlas_bridge.parse_direction(
        f"Format: realtor_3d\nHeadline: Loft\nCTA: Book Private Seafront Tour\nAgent: Aegean Estates Group\nPhone: {phone}\n"
    )
    plan_phone = autoplan.make_plan([], 150, 30.0, (1080, 1920), person, {"format": "realtor_3d"}, direction=long_dir)
    cta_pill = next(e for e in plan_phone["elements"] if e["id"] == "cta_pill")
    assert cta_pill["items"][-1]["text"] == phone, "the phone has a row of its own and is never cut"
    assert "Aegean Estates Group" in " ".join(i["text"] for i in cta_pill["items"])
