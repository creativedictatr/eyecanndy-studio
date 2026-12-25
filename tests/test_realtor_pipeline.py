"""Tests for real-estate (`realtor_3d`) parsing, concurrency, multi-clip assembly, and --broll mode."""

from __future__ import annotations

import builtins
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from PIL import Image, ImageStat

from eyecanndy import __main__ as cli
from eyecanndy import (
    atlas_bridge,
    autoedit,
    autoplan,
    build,
    core,
    media,
    preflight,
    qc,
    realtor,
)
from eyecanndy.errors import UserError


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

    # 3. Without words and without a brief nothing is shown, and the plan says what to add
    plan_empty = autoplan.make_plan([], 90, 30.0, (1080, 1920), person, {"format": "realtor_3d"})
    assert plan_empty["elements"] == []
    assert any("no brief and no speech" in w for w in plan_empty["warnings"])

    # 4. ad_pro respects Target override
    ad_dir = atlas_bridge.parse_direction("Format: ad_pro\nTarget: ₺2.5M\nWidgets: balance\n")
    fact = next(e for e in autoplan.make_plan(spoken, 90, 30.0, (1080, 1920), person, {"format": "ad_pro"}, direction=ad_dir)["elements"] if e["id"] == "fact0")
    assert [ln["text"] for ln in fact["lines"]] == ["Target", "₺2.5M"], "under a face this low the counter has no room, and the figure stands as text"
    higher = {**person, "head_top": 260, "face_rows": [300, 720], "probe": 450}
    ad_plan = autoplan.make_plan(spoken, 90, 30.0, (1080, 1920), higher, {"format": "ad_pro"}, direction=ad_dir)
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
    monkeypatch.setattr(preflight, "require_renderer", lambda: None)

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

    monkeypatch.setattr(preflight, "require_renderer", lambda: None)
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
    raw_manifest = (tmp_path / "mixed_silent_manifest.json").read_text(encoding="utf-8")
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
    assert json.loads((tmp_path / "mixed_studio_fail_manifest.json").read_text(encoding="utf-8"))["exit_code"] == 1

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
    assert json.loads((tmp_path / "mixed_studio_missing_out_manifest.json").read_text(encoding="utf-8"))["status"] == "STUDIO_OUTPUT_MISSING"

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


# A tour from ordinary footage and an ordinary listing


def _ff(*args: str) -> None:
    subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", *args], check=True)


def _flat(path: Path, color: str = "0x506070", dur: float = 0.8, sound: bool = False) -> Path:
    tone = ["-f", "lavfi", "-i", f"sine=f=440:r=48000:d={dur}", "-c:a", "aac", "-shortest"] if sound else []
    _ff("-f", "lavfi", "-i", f"color=c={color}:s=180x320:r=30:d={dur}", *tone, "-pix_fmt", "yuv420p", str(path))
    return path


def _tone(path: Path, level: str = "0dB") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    _ff("-f", "lavfi", "-i", "sine=f=330:r=48000:d=0.5", "-af", f"volume={level}", str(path))
    return path


def _color_at(video: Path, t: float, png: Path) -> list[float]:
    _ff("-ss", str(t), "-i", str(video), "-frames:v", "1", str(png))
    return ImageStat.Stat(Image.open(png).convert("RGB")).mean


def _tour(clips: list[Path], out: Path, **kw) -> dict:
    return realtor.assemble_tour(clips, out, **{"size": "180x320", "clip_dur": 0.8, **kw})


@pytest.fixture
def rooms(tmp_path: Path) -> list[Path]:
    return [_flat(tmp_path / "01_exterior.mp4", "0x903020"), _flat(tmp_path / "02_living, room=2.mp4", "0x203090")]


@pytest.fixture
def studio(monkeypatch) -> list[dict]:
    """Stands in for the version with graphics, which needs a browser. Holds the plan of every call."""
    plans: list[dict] = []

    def frames(work, plan_path, times, out_dir, prefix="still", notes=None):
        plans.append(json.loads(Path(plan_path).read_text(encoding="utf-8")))
        Path(out_dir).mkdir(parents=True, exist_ok=True)
        return [Path(shutil.copy2(Path(work) / "frames" / "00001.png", Path(out_dir) / f"{prefix}_01.png"))]

    def finished(work, plan_path, out, **_kw):
        plans.append(json.loads(Path(plan_path).read_text(encoding="utf-8")))
        shutil.copy2(Path(work) / "base.mp4", out)
        return {"status": "OFFLINE_VERIFIED", "gates": {}, "warnings": []}

    monkeypatch.setattr(preflight, "require_renderer", lambda: None)
    monkeypatch.setattr(autoedit.still, "still_batch", frames)
    monkeypatch.setattr(autoedit, "build", finished)
    monkeypatch.setattr(autoedit, "extras", lambda *a, **k: {})
    return plans


def test_a_tour_follows_the_listing_and_flags_win(tmp_path: Path, rooms, capsys) -> None:
    listing = tmp_path / "home" / "listing.md"
    listing.parent.mkdir()
    listing.write_text("Headline: Sea Villa\nPrice: $420,000\nTransition: fade\nMusic: audio/bed.wav\n", encoding="utf-8")
    _tone(listing.parent / "audio" / "bed.wav")
    argv = ["realtor", "assemble", *map(str, rooms), "--out", str(tmp_path / "a.mp4"), "--size", "180x320", "--clip-dur", "0.8", "--yon", str(listing)]

    assert cli.main(argv) == 0
    shown = capsys.readouterr()
    res = json.loads(shown.out)
    assert (res["transition"], res["music"]) == ("fade", "bed.wav")
    assert res["music_path"] == str(listing.parent / "audio" / "bed.wav")
    assert str(tmp_path) not in (tmp_path / "a_manifest.json").read_text(encoding="utf-8")
    said = [w for w in res["warnings"] if "--studio-out" in w]
    assert len(said) == 1 and "headline" in said[0] and "price" in said[0] and "listing.md" in said[0]
    assert said[0] in shown.err
    assert res["warnings"] == json.loads((tmp_path / "a_manifest.json").read_text(encoding="utf-8"))["warnings"]
    # Half way through a fade both rooms are visible.
    r, _, b = _color_at(tmp_path / "a.mp4", res["timeline"][1]["t_in"] + res["transition_duration_s"] / 2, tmp_path / "a.png")
    assert 60 < r < 120 and 60 < b < 120

    assert cli.main([*argv, "--transition", "cut", "--music", "none"]) == 0
    res = json.loads(capsys.readouterr().out)
    assert (res["transition"], res["transition_duration_s"], res["music"]) == ("cut", 0.0, "none")
    assert not media.probe(tmp_path / "a.mp4").has_audio

    listing.write_text("Transition: spin\nMusic: gone.mp3\n", encoding="utf-8")
    assert cli.main(argv) == 2
    assert "music track not found: gone.mp3" in json.loads(capsys.readouterr().out)["error"]
    assert cli.main([*argv, "--music", "synth"]) == 0
    res = json.loads(capsys.readouterr().out)
    assert res["transition"] == "cut" and [w for w in res["warnings"] if "spin" in w and "--studio-out" in w]


def test_every_clip_keeps_its_length_shape_and_colour(tmp_path: Path) -> None:
    """HDR, rotated and odd-rate clips, a clip with sound, and one whose picture ends early."""
    hdr = tmp_path / "phone.mp4"
    tags = "setparams=range=tv:color_primaries=bt2020:color_trc=arib-std-b67:colorspace=bt2020nc"
    _ff("-f", "lavfi", "-i", f"color=c=gray:s=180x320:r=30:d=0.8,format=yuv420p10le,geq=lum=721:cb=512:cr=512,{tags}", "-c:v", "libx264", str(hdr))
    wide = tmp_path / "wide.mp4"
    _ff("-f", "lavfi", "-i", "color=c=0x20a040:s=320x180:r=30000/1001:d=0.8,scale=out_color_matrix=bt601,format=yuv420p", str(wide))
    turned = tmp_path / "turned.mp4"
    _ff("-display_rotation", "90", "-i", str(wide), "-c", "copy", str(turned))
    talk = _flat(tmp_path / "talk.mp4", "0x903020", sound=True)
    if media.missing_filters(media.HDR_FILTERS):
        with pytest.raises(UserError, match="phone.mp4 is an HDR clip .* cannot convert it"):
            _tour([hdr, turned, talk], tmp_path / "tour.mp4", transition="cut")
        assert not (tmp_path / "tour.mp4").exists()
        hdr = _flat(tmp_path / "phone_sdr.mp4", "0xF0F0F0")  # the other clips are still worth measuring
    res = _tour([hdr, turned, talk], tmp_path / "tour.mp4", transition="cut")

    info = media.probe(tmp_path / "tour.mp4")
    assert (info.color_transfer, info.color_space, info.pix_fmt, info.hdr) == ("bt709", "bt709", "yuv420p", None)
    assert min(_color_at(info.path, 0.4, tmp_path / "1.png")) > 220, "white paper stays white"
    got = _color_at(info.path, 1.2, tmp_path / "2.png")
    assert max(abs(a - b) for a, b in zip(got, (0x20, 0xA0, 0x40), strict=True)) <= 6, got
    got = _color_at(info.path, 2.0, tmp_path / "3.png")
    assert max(abs(a - b) for a, b in zip(got, (0x90, 0x30, 0x20), strict=True)) <= 6, got
    assert info.frames == round(res["duration_s"] * 30) == sum(round(row["clip_duration_s"] * 30) for row in res["timeline"])
    assert hdr.name != "phone.mp4" or [w for w in res["warnings"] if "phone.mp4" in w and "HDR" in w]
    assert [w for w in res["warnings"] if "talk.mp4" in w and "--music" in w]


def test_camera_rates_are_exact(tmp_path: Path, rooms) -> None:
    res = _tour(rooms, tmp_path / "tour.mov", fps=29.97, transition="whip", music="synth")
    info = media.probe(tmp_path / "tour.mov")
    assert info.rate_arg == "30000/1001" and abs(info.duration_s - res["duration_s"]) < 0.002
    assert not res["warnings"]


def test_a_tour_never_overwrites_what_it_was_made_from(tmp_path: Path, rooms) -> None:
    track = tmp_path / "bed.mp4"
    _ff("-i", str(_tone(tmp_path / "bed.wav")), "-c:a", "aac", str(track))
    listing = tmp_path / "listing.mp4"
    listing.write_text("Headline: Sea Villa\n", encoding="utf-8")
    own = tmp_path / "out" / "yon_resolved.md"
    own.parent.mkdir()
    own.write_text("Headline: Sea Villa\n", encoding="utf-8")
    link = tmp_path / "link.mp4"
    link.symlink_to(rooms[0])
    before = {p: p.read_bytes() for p in (*rooms, track, listing, own)}
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(preflight, "require_renderer", lambda: None)
        for out, kw in ((track, {"music": str(track)}), (listing, {"yon": listing}), (link, {}), (tmp_path / "t.mp4", {"yon": own, "studio_out": own.parent})):
            with pytest.raises(realtor.RealtorError, match=r"overwrite|written by this command"):
                _tour(rooms, out, **kw)
    assert {p: p.read_bytes() for p in before} == before

    _tour(rooms[:1], tmp_path / "one.mp4")
    _tour(rooms[1:], tmp_path / "two.mp4")
    names = {json.loads((tmp_path / f"{n}_manifest.json").read_text(encoding="utf-8"))["out_video"] for n in ("one", "two")}
    assert names == {"one.mp4", "two.mp4"}


def test_a_failed_tour_leaves_the_older_one(tmp_path: Path, rooms, monkeypatch) -> None:
    out = tmp_path / "tour.mp4"
    out.write_bytes(b"older tour")
    monkeypatch.setattr(build, "normalize", lambda *a, **k: ("no_such_filter", 1, "x"))
    with pytest.raises(media.UserError, match=r"Writing tour\.mp4 failed"):
        _tour(rooms, out, music="synth")
    assert out.read_bytes() == b"older tour" and not list(tmp_path.glob(".tour*"))


def test_the_built_in_music_stays_below_the_peak_limit(tmp_path: Path) -> None:
    """The usual AAC mode adds noise of its own and lifted this very tour from -3.1 to -0.7 dBTP."""
    clips = [_flat(tmp_path / f"{k}.mp4", dur=1.5) for k in range(2)]
    _tour(clips, tmp_path / "tour.mp4", clip_dur=1.5, trans_dur=0.25, transition="whip", music="synth")
    assert build.true_peak_dbtp(["-i", str(tmp_path / "tour.mp4")]) <= -1.0


def test_quiet_music_gives_a_warning(tmp_path: Path, rooms) -> None:
    for name, level in (("quiet.wav", "-60dB"), ("nothing.wav", "-200dB")):
        res = _tour(rooms[:1], tmp_path / "tour.mp4", music=str(_tone(tmp_path / name, level)))
        assert [w for w in res["warnings"] if name in w and "LUFS" in w]
    assert not _tour(rooms[:1], tmp_path / "tour.mp4", music=str(_tone(tmp_path / "good.wav")))["warnings"]


def test_mistakes_in_a_tour_are_one_line(tmp_path: Path, rooms, capsys, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "text.mp4").write_text("no video", encoding="utf-8")
    (tmp_path / "file").write_text("x", encoding="utf-8")
    (tmp_path / "latin.md").write_bytes("Headline: Çeşme\n".encode("iso-8859-9"))
    room = str(rooms[0])
    cases = [
        (["none.mp4", "--out", "t.mp4"], "file not found: none.mp4"),
        (["text.mp4", "--out", "t.mp4"], "not a readable video: text.mp4"),
        (["https://example.com/a.mp4", "--out", "t.mp4"], "web address"),
        ([room, "--out", "tour"], "--out"),
        ([room, "--out", "tour.gif"], ".mp4"),
        ([room, "--out", "file/t.mp4"], "file"),
        ([room, "--out", "t.mp4", "--size", "181x320"], "even"),
        ([room, "--out", "t.mp4", "--fps", "nan"], "--fps"),
        ([room, "--out", "t.mp4", "--clip-dur", "-1"], "--clip-dur"),
        ([room, "--out", "t.mp4", "--trans-dur", "3"], "--trans-dur"),
        ([room, "--out", "t.mp4", "--yon", "none.md"], "not found: none.md"),
        ([room, "--out", "t.mp4", "--yon", "latin.md"], "UTF-8"),
        ([room, "--out", "t.mp4", "--music", "none.mp3"], "music track not found: none.mp3"),
    ]
    for argv, says in cases:
        assert cli.main(["realtor", "assemble", *argv]) == 2, argv
        shown = capsys.readouterr()
        assert says in json.loads(shown.out)["error"] and "\n" not in json.loads(shown.out)["error"], (argv, shown.out)
    assert cli.main(["realtor", "assemble", room, "--out", "t.mp4", "--full"]) == 2
    assert "--studio-out" in capsys.readouterr().err
    assert not (tmp_path / "t.mp4").exists()
    assert cli.main(["realtor", "init", "file/listing.md"]) == 2
    assert "file" in json.loads(capsys.readouterr().err)["error"]


def test_missing_parts_stop_a_tour_before_the_first_clip(tmp_path: Path, rooms, monkeypatch) -> None:
    def no_browser() -> None:
        raise media.UserError("Playwright is not installed")

    monkeypatch.setattr(preflight, "require_renderer", no_browser)
    with pytest.raises(media.UserError, match="Playwright"):
        _tour(rooms, tmp_path / "tour.mp4", studio_out=tmp_path / "out")
    assert not (tmp_path / "tour.mp4").exists()


def test_the_graphics_step_adds_no_second_transition(tmp_path: Path, rooms, studio) -> None:
    listing = tmp_path / "listing.md"
    listing.write_text("Transition: whip\nHeadline: Sea Villa\n", encoding="utf-8")

    def kinds(**kw) -> list[tuple[str, float]]:
        _tour(rooms, tmp_path / "tour.mp4", studio_out=tmp_path / "out", music="none", yon=listing, trans_dur=0.2, **kw)
        return [(t["kind"], t["t"]) for t in studio[-1]["transitions"]]

    assert kinds(transition="cut") == kinds(transition="fade") == kinds(transition="wipe") == []
    assert kinds() == [("whip", 0.7)], "the blur sits in the middle of the slide, from 0.6 to 0.8 s"
    listing.write_text("Transition: zoom_blur\n", encoding="utf-8")
    assert kinds() == [("zoom_blur", 0.8)], "what only the graphics can draw sits on a hard cut"


def test_the_graphics_step_reads_the_whole_listing(tmp_path: Path, rooms, studio) -> None:
    listing = tmp_path / "home" / "listing.md"
    listing.parent.mkdir()
    listing.write_text("Headline: Sea Villa\nPhone: +90 555 000 0000\nMusic: bed.wav\nGarden: 200 m²\n", encoding="utf-8")
    _tone(listing.parent / "bed.wav")
    res = _tour(rooms, tmp_path / "tour.mp4", studio_out=tmp_path / "out", yon=listing)
    assert res["status"] == "STILLS_READY" and res["studio"]["approval"] == "approval.html"
    assert "music" not in studio[-1], "the music is in the tour already"
    assert media.probe(tmp_path / "tour.mp4").has_audio
    assert not [w for w in res["warnings"] if "--studio-out" in w]
    assert len([w for w in res["warnings"] if "Garden: 200 m²" in w]) == 1, "a line that was not understood is said once"
    brief = (tmp_path / "out" / "yon_resolved.md").read_text(encoding="utf-8")
    assert "Phone: +90 555 000 0000" in brief and "Callouts: 0.0=Exterior, 0.5=Living Room 2" in brief


def test_a_tour_can_be_approved_and_rendered(tmp_path: Path, rooms, studio) -> None:
    out = tmp_path / "out"
    first = _tour(rooms, tmp_path / "tour.mp4", studio_out=out)
    assert [w for w in first["warnings"] if "built-in music" in w]
    (tmp_path / "tour.mp4").write_bytes(b"untouched")
    with pytest.raises(media.UserError, match=r"approval\.html"):
        _tour(rooms, tmp_path / "tour.mp4", studio_out=out, stills_only=False)
    assert (tmp_path / "tour.mp4").read_bytes() == b"untouched"
    approval = out / "stills_approval.json"
    approval.write_text(approval.read_text(encoding="utf-8").replace('"pending"', '"approved"'), encoding="utf-8")
    res = _tour(rooms, tmp_path / "tour.mp4", studio_out=out, stills_only=False)
    assert res["status"] == "OFFLINE_VERIFIED" and studio[-1] == studio[0]
