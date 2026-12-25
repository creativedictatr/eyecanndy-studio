"""The atlas as other programs and people use it: search, show, plan, the Python API and the public bundle."""

from __future__ import annotations

import importlib.util
import json
import re
from collections import Counter
from pathlib import Path

import pytest

from eyecanndy import __main__ as cli
from eyecanndy import atlas_bridge, flash_screen, rea_bridge, safe_zones
from eyecanndy.errors import UserError

REPO_ROOT = Path(__file__).resolve().parent.parent
ATLAS_README = REPO_ROOT / "atlas" / "README.md"


def _load_exporter():
    p = REPO_ROOT / "scripts" / "export_public_bundle.py"
    spec = importlib.util.spec_from_file_location("export_public_bundle", p)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _ids(query: str | None, **filters) -> list[str]:
    return [t["id"] for t in atlas_bridge.search(query, **filters)]


def _run(capsys, *argv: str) -> tuple[int, dict, str]:
    code = cli.main(["atlas", *argv])
    res = capsys.readouterr()
    return code, json.loads(res.out) if res.out else {}, res.err


def _readme_table(first_cell: str) -> list[list[str]]:
    """The rows of the table in atlas/README.md whose header starts with this cell."""
    lines = ATLAS_README.read_text(encoding="utf-8").splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith(f"| {first_cell} |"))
    rows = []
    for line in lines[start + 2 :]:
        if not line.startswith("|"):
            break
        rows.append([cell.strip().replace("`", "") for cell in line.strip("|").split("|")])
    return rows


def _named(plan: dict) -> list[str]:
    return [t["id"] for t in plan["techniques"] if t["from"] == "sentence"]


def test_python_api_and_bundle_export_contract(tmp_path: Path) -> None:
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


# --- search ---


@pytest.mark.parametrize(
    ("query", "first"),
    [
        ("whip", {"whip-pan", "whip-transition"}),
        ("split", {"split-diopter", "split-screen", "match-split"}),
        ("crash zoom", {"crash-zoom"}),
        ("crashzoom", {"crash-zoom"}),
        ("Crash-Zoom", {"crash-zoom"}),
        ("greenscreen", {"chroma-key"}),
        ("glitch effect", {"glitch"}),
        ("vintage look", {"vintage-found-footage"}),
        ("before after", {"behind-the-scenes"}),
        ("fixed cam", {"rig-mount", "static-shot"}),
    ],
)
def test_search_puts_the_entries_that_carry_the_name_first(query: str, first: set[str]) -> None:
    assert set(_ids(query, limit=len(first))) == first


def test_search_prefers_all_words_and_says_when_it_had_to_settle_for_some(capsys) -> None:
    for t in atlas_bridge.search("film grain"):
        text = json.dumps(t, ensure_ascii=False).lower()
        assert "film" in text and "grain" in text, t["id"]
    assert _run(capsys, "search", "film grain")[1]["warnings"] == []

    code, out, _ = _run(capsys, "search", "light", "leak")
    assert code == 0 and out["count"] > 0
    assert any("some of" in w for w in out["warnings"])


def test_search_reads_every_text_a_person_would_expect() -> None:
    assert "steadicam" in _ids("gimbal", limit=None)  # only in how_to_shoot
    hooks = {t["id"] for t in atlas_bridge.load_atlas() if t["short_form_role"] == "hook"}
    assert hooks <= set(_ids("hook", limit=None))


def test_search_finds_the_middle_of_a_word_in_names_only() -> None:
    assert {"timelapse", "hyperlapse"} == set(_ids("lapse", limit=2))
    for query, trap in (("roll", "scroll"), ("lut", "absolute"), ("rain", "grain")):
        for t in atlas_bridge.search(query, limit=None):
            names = " ".join([t["id"], t["name"], *t["aliases"]]).lower()
            texts = json.dumps({k: v for k, v in t.items() if k not in ("ffmpeg", "sources")}, ensure_ascii=False).lower()
            assert query in names or re.search(rf"\b{query}", texts), f"{query!r} found {t['id']} for a word like {trap!r}"


@pytest.mark.parametrize(
    ("typo", "meant"),
    [("wihp", "whip-pan"), ("dolyy", "dolly"), ("tiltshft", "tilt-shift"), ("steadycam", "steadicam"), ("transtion", "transition")],
)
def test_close_names_are_close(typo: str, meant: str) -> None:
    assert meant in atlas_bridge.close_names(typo)
    assert atlas_bridge.close_names("rain") == atlas_bridge.close_names("countdown") == []


def test_search_reports_how_many_there_are(capsys) -> None:
    _, first, _ = _run(capsys, "search", "blur")
    assert first["count"] == len(first["techniques"]) == 20
    assert first["total"] > 20
    _, few, _ = _run(capsys, "search", "blur", "--limit", "3")
    assert (few["count"], few["total"]) == (3, first["total"])
    assert few["techniques"] == first["techniques"][:3]


def test_search_without_a_result_suggests_names_and_says_the_atlas_is_english(capsys) -> None:
    code, out, _ = _run(capsys, "search", "wihp")
    assert (code, out["count"], out["total"]) == (0, 0, 0)
    assert "whip-pan" in out["close_names"]
    assert "whip-pan" in out["warnings"][0]

    code, out, _ = _run(capsys, "search", "ağır çekim")
    assert (code, out["count"]) == (0, 0)
    assert "English" in out["warnings"][0]

    code, out, _ = _run(capsys, "search", "whip", "--role", "loop")
    assert (code, out["count"]) == (0, 0)
    assert "--role" in out["warnings"][0]


@pytest.mark.parametrize(
    ("argv", "expect"),
    [
        (["search", "--family", "nope"], ["nope", "edit/transition", "speed/time"]),
        (["search", "--role", "nope"], ["nope", "hook", "payoff"]),
        (["search", "--limit", "0"], ["1 or more", "0"]),
        (["search", "blur", "--limit", "-5"], ["1 or more", "-5"]),
    ],
)
def test_search_refuses_filters_that_cannot_work(argv: list[str], expect: list[str], capsys) -> None:
    code, out, err = _run(capsys, *argv)
    assert (code, out) == (2, {})
    assert len(err.strip().splitlines()) == 1
    for word in expect:
        assert word in err


def test_search_help_lists_every_family_and_role_and_the_language(capsys) -> None:
    with pytest.raises(SystemExit):
        cli.main(["atlas", "search", "--help"])
    text = " ".join(capsys.readouterr().out.split())
    for field in ("family", "short_form_role"):
        for value in {t[field] for t in atlas_bridge.load_atlas()}:
            assert value in text
    assert "English" in text


def test_search_filters_ignore_case_and_reach_the_effect_list(capsys) -> None:
    lower = _ids(None, family="vfx/compositing", limit=None)
    assert lower and lower == _ids(None, family="VFX/Compositing", limit=None)
    assert _ids(None, role="HOOK", limit=None) == _ids(None, role="hook", limit=None)
    assert cli.main(["effect", "list", "--family", "nope"]) == 2
    assert "edit/transition" in capsys.readouterr().err


def test_atlas_without_an_action_lists_the_actions(capsys) -> None:
    with pytest.raises(SystemExit) as stop:
        cli.main(["atlas"])
    assert stop.value.code == 2
    assert "required: {search,show,plan}" in capsys.readouterr().err


# --- show ---


def test_show_names_the_nearest_entries_for_an_unknown_name(capsys) -> None:
    for asked, expect in (("crash", "crash-zoom"), ("vignete", "vignette"), ("slowmo", "slow-motion")):
        code, out, err = _run(capsys, "show", asked)
        assert (code, out) == (2, {})
        assert expect in err and "eyecanndy atlas search" in err
    code, _, err = _run(capsys, "show", "shadow box")  # two sites use this name for two techniques
    assert code == 2 and "inset-frame" in err and "diorama" in err


# --- plan ---


@pytest.mark.parametrize(
    ("sentence", "expect"),
    [
        ("a whip pan into a match cut, then a speed ramp", ["whip-pan", "match-cut", "speed-ramp"]),
        ("slow motion replay of the kickflip then freeze frame", ["slow-motion", "freeze-frame"]),
        ("add a glitch effect and vhs look", ["glitch", "vintage-found-footage"]),
        ("dolly zoom, no plain dolly", ["dolly-zoom", "dolly"]),
        ("three jump cuts and two match-cuts", ["jump-cut", "match-cut"]),
        ("Whip pan'le başla, sonra crash zoom'a geç, timelapse ile bitir", ["whip-pan", "crash-zoom", "timelapse"]),
        ("önce whip panla gir, sonra timelapseler", ["whip-pan", "timelapse"]),
    ],
)
def test_plan_finds_the_techniques_a_sentence_names_in_order(sentence: str, expect: list[str]) -> None:
    assert _named(atlas_bridge.shot_plan(sentence)) == expect


def test_plan_does_not_read_names_inside_other_words() -> None:
    plan = atlas_bridge.shot_plan("a panda spans the panel, in a spring collection for a string quartet")
    assert _named(plan) == []
    assert plan["format"] == "story" and plan["format_from"] == "default"
    assert "camera-roll" not in _named(atlas_bridge.shot_plan("a pre-roll ad with b-roll"))
    assert _named(atlas_bridge.shot_plan("- whip-pan\n-crash-zoom")) == ["whip-pan", "crash-zoom"]
    assert _named(atlas_bridge.shot_plan("a quick-whip-pan move")) == ["whip-pan"]


@pytest.mark.parametrize(
    ("sentence", "expect"),
    [
        ("some b roll of the kitchen", []),
        ("the feedback from customers, looking down at the phone", []),
        ("insert our logo and cut out the pauses", []),
        ("a mix of clips from the summer camp", []),
        ("high speed delivery, show the price breakdown", []),
        ("lift the shadows, add floating text", []),
        ("static camera on a tripod", ["static-shot"]),
        ("credits roll at the end", ["title-card"]),
    ],
)
def test_plan_does_not_take_everyday_words_for_techniques(sentence: str, expect: list[str]) -> None:
    assert _named(atlas_bridge.shot_plan(sentence)) == expect


def test_plan_reads_settings_as_settings_and_the_rest_as_the_sentence(tmp_path: Path) -> None:
    brief = "Format: news\nTransition: whip\nHeadline: Freeze frame\n# a remark about the crash zoom\nwhip pan to the door"
    note = tmp_path / "yon.md"
    note.write_text(brief, encoding="utf-8")
    for source in (brief, str(note)):
        plan = atlas_bridge.shot_plan(source)
        assert (plan["format"], plan["format_from"], plan["transition"]) == ("news", "sentence", "whip")
        assert _named(plan) == ["whip-pan"]


def test_plan_mentions_a_setting_it_does_not_know_but_not_an_ordinary_colon() -> None:
    assert any("Format: cinematic" in w for w in atlas_bridge.shot_plan("Format: cinematic\nwhip pan")["warnings"])
    assert atlas_bridge.shot_plan("Opening: a whip pan to the door")["warnings"] == []


def test_plan_tells_found_from_usual_techniques(capsys) -> None:
    code, plan, _ = _run(capsys, "plan", "news intro with a whip pan")
    assert code == 0
    assert (plan["format"], plan["format_from"]) == ("news", "sentence")
    rows = [(t["id"], t["from"], t["words"]) for t in plan["techniques"]]
    assert rows[0] == ("whip-pan", "sentence", "whip pan")
    assert [r[:2] for r in rows[1:]] == [(i, "preset") for i in atlas_bridge.FORMAT_ATLAS_IDS["news"]]
    assert plan["warnings"] == []

    _, plan, _ = _run(capsys, "plan", "make it nice")
    assert _named(plan) == []
    assert any("No technique" in w and "eyecanndy atlas search" in w for w in plan["warnings"])


def test_plan_keeps_every_named_technique_and_warns_about_a_name_with_two_meanings() -> None:
    many = "whip pan, match cut, speed ramp, crash zoom, jump cut, freeze frame, dolly zoom, split screen"
    assert len(_named(atlas_bridge.shot_plan(many))) == 8

    plan = atlas_bridge.shot_plan("fixed cam on the table")
    assert set(_named(plan)) == {"rig-mount", "static-shot"}
    assert any("fixed cam" in w and "rig-mount" in w and "static-shot" in w for w in plan["warnings"])


@pytest.mark.parametrize("sentence", ["", "   ", "\n"])
def test_plan_refuses_an_empty_sentence(sentence: str, capsys) -> None:
    code, out, err = _run(capsys, "plan", sentence)
    assert (code, out) == (2, {})
    assert "for example" in err


def test_turkish_endings_choose_the_preset() -> None:
    for sentence, fmt in (("emlakçı için reels", "realtor_3d"), ("yeni reklamı hazırla", "ad_pro"), ("reklam filmi", "ad_pro")):
        assert atlas_bridge.guess_direction(sentence).get("format") == fmt


# --- the file itself ---


def test_a_missing_or_broken_atlas_file_is_one_clear_sentence(tmp_path: Path) -> None:
    with pytest.raises(UserError, match="atlas"):
        atlas_bridge.load_atlas(tmp_path / "techniques.json")
    broken = tmp_path / "broken.json"
    broken.write_text("{", encoding="utf-8")
    with pytest.raises(UserError, match="atlas"):
        atlas_bridge.load_atlas(broken)


def test_the_example_sentences_in_the_atlas_readme_give_what_it_shows() -> None:
    rows = _readme_table("Sentence")
    assert len(rows) >= 4
    for sentence, expect in rows:
        assert _named(atlas_bridge.shot_plan(sentence)) == expect.split(", "), sentence


def test_the_numbers_in_the_atlas_readme_are_those_of_the_atlas() -> None:
    atlas = atlas_bridge.load_atlas()
    text = ATLAS_README.read_text(encoding="utf-8")
    assert {family: int(n) for family, n in _readme_table("Family")} == Counter(t["family"] for t in atlas)
    links = [(s["site"], t["id"]) for t in atlas for s in t["sources"]]
    museums = {"wellcomecollection.org", "collection.cooperhewitt.org", "www.metmuseum.org", "americanart.si.edu", "www.artic.edu"}
    for source, n_links, n_entries in _readme_table("Source"):
        sites = museums if source.startswith("Museums") else {source.split()[0]} | {f"en.{source.split()[0].lower()}.org"}
        mine = [(site, tech_id) for site, tech_id in links if site in sites or source == "All"]
        assert (int(n_links), int(n_entries)) == (len(mine), len({tech_id for _, tech_id in mine})), source
    for n, words in (
        (len(atlas), "film and video techniques"),
        (sum(bool(t["ffmpeg"]) for t in atlas), "entries have an FFmpeg command"),
        (sum(bool(t["web_mechanism"]) for t in atlas), "describe a version for a web page"),
        (sum(bool(t["risk_notes"]) for t in atlas), "carry a safety note"),
    ):
        assert f"{n} {words}" in text
    size = round(atlas_bridge.DEFAULT_ATLAS.stat().st_size / 1000, -1)
    stated = re.search(r"list of (\d+) objects and about (\d+) KB", text)
    assert stated and int(stated[1]) == len(atlas) and abs(int(stated[2]) - size) <= 20
    old_pictures = sum(any("root_scenario" in s for s in t["sources"]) for t in atlas)
    assert old_pictures == 10 and "Ten entries also link to an older picture" in text
    assert f"{len(atlas)} film techniques" in cli.COMMANDS["atlas"].help


def test_the_atlas_readme_explains_every_field_and_names_only_files_that_exist() -> None:
    atlas = atlas_bridge.load_atlas()
    text = ATLAS_README.read_text(encoding="utf-8")
    fields = {k for t in atlas for k in t} | {k for t in atlas for s in t["sources"] for k in s}
    assert sorted(f for f in fields if f"`{f}`" not in text) == []
    clips = {"in.mp4", "b.mp4", "out.mp4"}
    files = set(re.findall(r"[\w./-]+\.(?:json|md|py|sh|mp4)\b", text)) - clips
    assert sorted(f for f in files if not (REPO_ROOT / f).exists() and not (REPO_ROOT / "atlas" / f).exists()) == []
