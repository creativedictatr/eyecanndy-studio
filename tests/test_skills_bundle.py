"""Tests for the bundled skills, 227-entry catalog coverage, Claude plugin manifests, and skills CLI."""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
from pathlib import Path

import pytest

from eyecanndy import __main__ as cli
from eyecanndy import atlas_bridge, effects, skills_cli

REPO_ROOT = Path(__file__).resolve().parent.parent
EXPECTED_SKILLS = ("eyecanndy-studio", "eyecanndy-effects", "eyecanndy-realtor", "eyecanndy-qc")


def _frontmatter(skill_md: Path) -> tuple[dict[str, str], str]:
    txt = skill_md.read_text(encoding="utf-8")
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n(.*)$", txt, re.DOTALL)
    assert m is not None, f"missing YAML frontmatter in {skill_md}"
    meta: dict[str, str] = {}
    for ln in m.group(1).splitlines():
        if ":" in ln:
            k, v = ln.split(":", 1)
            meta[k.strip()] = v.strip().strip('"').strip("'")
    return meta, m.group(2)


def test_every_skill_meets_structure_and_catalog_coverage() -> None:
    listed = skills_cli.list_skills()
    assert tuple(s["dir"] for s in listed) == EXPECTED_SKILLS

    for sk in EXPECTED_SKILLS:
        md = REPO_ROOT / "skills" / sk / "SKILL.md"
        assert md.is_file()
        meta, body = _frontmatter(md)
        assert meta.get("name") == sk
        desc = meta.get("description", "")
        assert 40 <= len(desc) <= 1024
        assert "Do not use" in desc
        assert len(md.read_text(encoding="utf-8").splitlines()) < 300
        assert len(body.encode("utf-8")) <= 12288

    # Verify catalog.md matches all 227 entries on family totals, roles, exec modes, kinetik, and risks
    catalog = REPO_ROOT / "skills" / "eyecanndy-effects" / "references" / "catalog.md"
    assert catalog.is_file()
    cat_txt = catalog.read_text(encoding="utf-8")
    atlas_entries = atlas_bridge.load_atlas()
    assert len(atlas_entries) == 227
    by_id = {t["id"]: t for t in atlas_entries}

    cur_family: str | None = None
    claimed_counts: dict[str, int] = {}
    actual_counts: dict[str, int] = {}
    seen_ids: list[str] = []
    for ln in cat_txt.splitlines():
        sec = re.match(r"^##\s+(.+?)\s+\((\d+)\)\s*$", ln)
        if sec:
            cur_family = sec.group(1)
            claimed_counts[cur_family] = int(sec.group(2))
            actual_counts[cur_family] = 0
            continue
        if not ln.startswith("|") or ln.startswith(("| id ", "|---")):
            continue
        cols = [c.strip() for c in ln.strip().strip("|").split("|")]
        assert len(cols) == 6, f"unexpected row format: {ln}"
        tid, name_cell, role, exec_cell, web_cell, risk_cell = cols
        assert cur_family is not None and tid in by_id
        tech = by_id[tid]
        assert name_cell == tech["name"].replace("|", "/")
        assert tech["family"] == cur_family
        assert role == (tech.get("short_form_role") or "none")
        mode = effects.effect_input_mode(tech)
        expected_exec = f"ffmpeg:{mode}" if mode else "-"
        assert exec_cell == expected_exec
        k_match = re.search(r"\[kinetik:([^\]]+)\]", web_cell)
        assert (k_match.group(1) if k_match else None) == tech.get("kinetik_effect")
        raw_web = (tech.get("web_mechanism") or tech.get("web_null_reason") or "").replace("|", "/").strip()
        short_web = raw_web if len(raw_web) <= 78 else raw_web[:77] + "…"
        expected_web = f"{short_web} [kinetik:{tech['kinetik_effect']}]" if tech.get("kinetik_effect") else short_web
        assert web_cell == expected_web
        assert risk_cell == ("yes" if tech.get("risk_notes") else "-")
        actual_counts[cur_family] += 1
        seen_ids.append(tid)

    assert len(seen_ids) == 227 and set(seen_ids) == set(by_id)
    assert actual_counts == claimed_counts

    playbook = REPO_ROOT / "skills" / "eyecanndy-realtor" / "references" / "property-playbook.md"
    assert playbook.is_file()
    assert "realtor_3d" in playbook.read_text(encoding="utf-8")


def _fenced(skill: str) -> list[str]:
    text = (REPO_ROOT / "skills" / skill / "SKILL.md").read_text(encoding="utf-8")
    blocks = re.findall(r"^ *```\w*\n(.*?)^ *```", text, re.DOTALL | re.MULTILINE)
    return [ln.strip() for b in blocks for ln in b.replace("\\\n", " ").splitlines()]


def test_the_skills_never_let_an_agent_approve_for_the_person() -> None:
    for skill in ("eyecanndy-studio", "eyecanndy-realtor"):
        text = " ".join((REPO_ROOT / "skills" / skill / "SKILL.md").read_text(encoding="utf-8").split())
        assert "wait for a clear yes" in text.lower() and "Never approve on your own" in text, skill
    lines = [ln for skill in EXPECTED_SKILLS for ln in _fenced(skill)]
    builds = [ln for ln in lines if re.match(r"eyecanndy build\b", ln)]
    assert builds and all("--require-approval" in ln for ln in builds), "a build without the approval file skips the person"
    assert not [ln for ln in lines if "--allow-silent" in ln], "a silent video is a choice of the person, not an example to copy"


def test_claude_plugin_manifests_valid_and_aligned() -> None:
    mp = REPO_ROOT / ".claude-plugin" / "marketplace.json"
    pj = REPO_ROOT / ".claude-plugin" / "plugin.json"
    assert mp.is_file() and pj.is_file()

    mkt = json.loads(mp.read_text(encoding="utf-8"))
    plg = json.loads(pj.read_text(encoding="utf-8"))
    assert plg["name"] == "eyecanndy-studio"
    assert plg["license"] == "MIT"
    assert plg["version"] == mkt["metadata"]["version"]
    assert sorted(Path(rel).name for rel in plg["skills"]) == sorted(EXPECTED_SKILLS)
    for rel_skill in plg["skills"]:
        assert (REPO_ROOT / rel_skill / "SKILL.md").is_file()


def test_skills_cli_install_copy_and_symlink(tmp_path: Path, capsys) -> None:
    assert cli.main(["skills", "list", "--json"]) == 0
    ls_out = json.loads(capsys.readouterr().out)
    assert ls_out["count"] == len(EXPECTED_SKILLS)

    copy_dir = tmp_path / "copied_skills"
    assert cli.main(["skills", "install", "--target", str(copy_dir), "--copy"]) == 0
    cp_out = json.loads(capsys.readouterr().out)
    assert cp_out["status"] == "INSTALLED" and cp_out["count"] == len(EXPECTED_SKILLS)
    for sk in EXPECTED_SKILLS:
        assert (copy_dir / sk / "SKILL.md").is_file()
    assert (copy_dir / "eyecanndy-effects" / "references" / "catalog.md").is_file()
    assert (copy_dir / "eyecanndy-realtor" / "references" / "property-playbook.md").is_file()

    sym_dir = tmp_path / "linked_skills"
    assert cli.main(["skills", "install", "--target", str(sym_dir)]) == 0
    capsys.readouterr()
    for sk in EXPECTED_SKILLS:
        assert (sym_dir / sk).is_symlink()

    # Reject URLs and unknown skill names cleanly
    assert cli.main(["skills", "install", "--target", "https://example.com/skills"]) == 2
    capsys.readouterr()
    assert cli.main(["skills", "install", "--target", str(tmp_path / "bad"), "--skill", "missing-skill"]) == 2
    capsys.readouterr()


def test_skills_cli_idempotent_force_overlap_and_display_paths(tmp_path: Path, capsys, monkeypatch) -> None:
    sym_dir = tmp_path / "sym_upgrade"
    # 1. Re-installing symlinks twice is idempotent, and upgrading symlinks to --copy works cleanly
    assert cli.main(["skills", "install", "--target", str(sym_dir)]) == 0
    capsys.readouterr()
    assert cli.main(["skills", "install", "--target", str(sym_dir)]) == 0
    capsys.readouterr()
    assert cli.main(["skills", "install", "--target", str(sym_dir), "--copy"]) == 0
    capsys.readouterr()
    for sk in EXPECTED_SKILLS:
        assert not (sym_dir / sk).is_symlink()
        assert (sym_dir / sk / "SKILL.md").is_file()

    # 2. Non-empty directory copy requires --force; preserves sentinel without --force and replaces with --force
    sentinel = sym_dir / "eyecanndy-effects" / "keep.txt"
    sentinel.write_text("user note", encoding="utf-8")
    assert cli.main(["skills", "install", "--target", str(sym_dir), "--copy"]) == 2
    capsys.readouterr()
    assert sentinel.read_text(encoding="utf-8") == "user note"

    assert cli.main(["skills", "install", "--target", str(sym_dir), "--copy", "--force"]) == 0
    capsys.readouterr()
    assert not sentinel.exists()
    assert (sym_dir / "eyecanndy-effects" / "SKILL.md").is_file()

    # 3. Existing regular file at dst is rejected without --force and cleanly replaced under --copy --force (no .tmp leftovers)
    file_target = tmp_path / "file_target"
    file_target.mkdir()
    reg_file = file_target / "eyecanndy-effects"
    reg_file.write_text("do not lose", encoding="utf-8")
    assert cli.main(["skills", "install", "--target", str(file_target), "--copy"]) == 2
    capsys.readouterr()
    assert reg_file.is_file() and reg_file.read_text(encoding="utf-8") == "do not lose"

    assert cli.main(["skills", "install", "--target", str(file_target), "--copy", "--force"]) == 0
    capsys.readouterr()
    assert reg_file.is_dir() and (reg_file / "SKILL.md").is_file()
    assert not list(file_target.glob(".tmp_*"))

    # 4. Foreign symlink requires --force and is restored if os.symlink raises OSError
    foreign_src = tmp_path / "external_skill_dir"
    foreign_src.mkdir()
    ext_target = tmp_path / "foreign_links"
    ext_target.mkdir()
    ext_link = ext_target / "eyecanndy-effects"
    os.symlink(foreign_src, ext_link, target_is_directory=True)
    assert cli.main(["skills", "install", "--target", str(ext_target), "--skill", "eyecanndy-effects"]) == 2
    capsys.readouterr()
    assert ext_link.is_symlink() and os.readlink(ext_link) == str(foreign_src)

    real_symlink = os.symlink

    def fail_once(src, dst, target_is_directory=False):
        raise OSError("simulated symlink permission failure")

    monkeypatch.setattr(skills_cli.os, "symlink", fail_once)
    assert cli.main(["skills", "install", "--target", str(ext_target), "--skill", "eyecanndy-effects", "--force"]) == 2
    capsys.readouterr()
    monkeypatch.setattr(skills_cli.os, "symlink", real_symlink)
    assert ext_link.is_symlink() and os.readlink(ext_link) == str(foreign_src)

    assert cli.main(["skills", "install", "--target", str(ext_target), "--skill", "eyecanndy-effects", "--force"]) == 0
    capsys.readouterr()
    assert ext_link.resolve() == (skills_cli.skills_root() / "eyecanndy-effects").resolve()

    # 4b. Atomic Linux RENAME_EXCHANGE swap replaces symlink with dir in one syscall, leaving no .tmp_*
    real_exchange = skills_cli._atomic_exchange_linux
    exchange_calls: list[bool] = []

    def spy_exchange(stage_p: Path, dst_p: Path) -> bool:
        ok = real_exchange(stage_p, dst_p)
        exchange_calls.append(ok)
        return ok

    monkeypatch.setattr(skills_cli, "_atomic_exchange_linux", spy_exchange)
    try:
        assert (
            cli.main(["skills", "install", "--target", str(ext_target), "--skill", "eyecanndy-effects", "--copy", "--force"])
            == 0
        )
    finally:
        monkeypatch.setattr(skills_cli, "_atomic_exchange_linux", real_exchange)
    capsys.readouterr()
    if sys.platform == "linux":
        assert exchange_calls == [True]
    assert not (ext_target / "eyecanndy-effects").is_symlink()
    assert (ext_target / "eyecanndy-effects" / "SKILL.md").is_file()
    assert not list(ext_target.glob(".tmp_*"))

    # 4c. Portable fallback rollback preserves existing symlink if stage.replace(dst) fails
    fallback_target = tmp_path / "fallback_links"
    fallback_target.mkdir()
    fb_link = fallback_target / "eyecanndy-effects"
    os.symlink(skills_cli.skills_root() / "eyecanndy-effects", fb_link, target_is_directory=True)
    orig_replace = Path.replace

    def fail_stage_swap(self: Path, target_p: Path):
        if self.name.startswith(".tmp_stage_"):
            raise OSError("simulated atomic stage swap failure")
        return orig_replace(self, target_p)

    monkeypatch.setattr(skills_cli, "_atomic_exchange_linux", lambda a, b: False)
    monkeypatch.setattr(Path, "replace", fail_stage_swap)
    assert (
        cli.main(["skills", "install", "--target", str(fallback_target), "--skill", "eyecanndy-effects", "--copy", "--force"])
        == 2
    )
    capsys.readouterr()
    monkeypatch.setattr(Path, "replace", orig_replace)
    monkeypatch.undo()
    assert fb_link.is_symlink() and fb_link.resolve() == (skills_cli.skills_root() / "eyecanndy-effects").resolve()
    assert not list(fallback_target.glob(".tmp_*"))

    # 5. Source-target overlap guard rejects bundled skills/ dir and symlink-to-skills/ parents
    bundled_root = skills_cli.skills_root()
    assert cli.main(["skills", "install", "--target", str(bundled_root), "--copy", "--force"]) == 2
    capsys.readouterr()
    link_to_skills = tmp_path / "link_to_skills"
    os.symlink(bundled_root, link_to_skills, target_is_directory=True)
    assert cli.main(["skills", "install", "--target", str(link_to_skills), "--copy", "--force"]) == 2
    capsys.readouterr()
    assert (bundled_root / "eyecanndy-effects" / "SKILL.md").is_file()

    # 6. _display_path and SkillsError collapse Path.home() prefix cleanly
    home_sample = Path.home() / ".agents" / "skills" / "eyecanndy-effects"
    assert skills_cli._display_path(home_sample) == "~/.agents/skills/eyecanndy-effects"
    monkeypatch.setattr(skills_cli.Path, "home", classmethod(lambda cls: tmp_path))
    fake_home_file = tmp_path / "blocked_skill_target"
    fake_home_file.write_text("x", encoding="utf-8")
    assert cli.main(["skills", "install", "--target", str(fake_home_file)]) == 2
    err_payload = json.loads(capsys.readouterr().out)
    assert str(tmp_path) not in err_payload["error"] and "~/blocked_skill_target" in err_payload["error"]


# --- check first, report each place, take back only our own ---------------------

PLACES = (".agents/skills", ".claude/skills", ".codex/skills", ".gemini/antigravity-cli/skills")


@pytest.fixture
def home(tmp_path: Path, monkeypatch) -> Path:
    folder = tmp_path / "home"
    folder.mkdir()
    monkeypatch.setenv("HOME", str(folder))
    monkeypatch.chdir(folder)
    return folder


def _skills(capsys, *argv: str) -> tuple[int, dict]:
    code = cli.main(["skills", *argv])
    return code, json.loads(capsys.readouterr().out)


def _tree(folder: Path) -> list[str]:
    return sorted(f"{p.relative_to(folder)} -> {os.readlink(p)}" if p.is_symlink() else str(p.relative_to(folder)) for p in folder.rglob("*"))


@pytest.mark.parametrize("dry", [[], ["--dry-run"]])
def test_install_checks_every_place_before_it_writes_anywhere(home: Path, capsys, dry: list[str]) -> None:
    own_folder = home / ".codex/skills/eyecanndy-effects"
    own_folder.mkdir(parents=True)
    (own_folder / "notes.md").write_text("mine", encoding="utf-8")
    elsewhere = home / "fork"
    elsewhere.mkdir()
    (home / ".gemini/antigravity-cli/skills").mkdir(parents=True)
    (home / ".gemini/antigravity-cli/skills/eyecanndy-studio").symlink_to(elsewhere)
    before = _tree(home)

    code, got = _skills(capsys, "install", "--target", "all", *dry)
    assert code == 2 and got["status"] == "ERROR"
    assert _tree(home) == before, "seven links were written before the conflict was seen"
    assert "~/.codex/skills/eyecanndy-effects" in got["error"] and "~/.gemini/antigravity-cli/skills/eyecanndy-studio" in got["error"]
    assert "nothing was changed" in got["error"].lower()
    assert [c["destination"] for c in got["conflicts"]] == ["~/.codex/skills/eyecanndy-effects", "~/.gemini/antigravity-cli/skills/eyecanndy-studio"]


def test_install_does_not_start_when_a_place_cannot_be_a_folder(home: Path, capsys) -> None:
    (home / ".codex").write_text("a file", encoding="utf-8")
    code, got = _skills(capsys, "install", "--target", "all")
    assert code == 2 and "~/.codex is not a folder" in got["error"]
    assert _tree(home) == [".codex"]


def test_install_reports_each_place(home: Path, capsys) -> None:
    code, got = _skills(capsys, "install", "--target", "all")
    assert code == 0 and got["count"] == 16
    assert [i["result"] for i in got["installations"]] == ["linked"] * 16
    assert {i["destination"] for i in got["installations"]} == {f"~/{place}/{skill}" for place in PLACES for skill in EXPECTED_SKILLS}
    (home / ".codex/skills/eyecanndy-studio").unlink()
    code, got = _skills(capsys, "install", "--target", "all")
    assert code == 0
    assert {i["destination"] for i in got["installations"] if i["result"] == "linked"} == {"~/.codex/skills/eyecanndy-studio"}
    assert sum(i["result"] == "already there" for i in got["installations"]) == 15


def test_a_disk_error_half_way_names_what_is_already_in_place(home: Path, capsys, monkeypatch) -> None:
    real, calls = os.symlink, []

    def third_fails(*args, **kwargs):
        calls.append(args)
        if len(calls) == 3:
            raise OSError(28, "No space left on device")
        real(*args, **kwargs)

    monkeypatch.setattr(skills_cli.os, "symlink", third_fails)
    code, got = _skills(capsys, "install", "--target", "claude")
    assert code == 2 and "No space left on device" in got["error"] and "~/.claude/skills/eyecanndy-realtor" in got["error"]
    assert [i["destination"] for i in got["installations"]] == ["~/.claude/skills/eyecanndy-studio", "~/.claude/skills/eyecanndy-effects"]


@pytest.mark.parametrize("word", ["cursor", "clade", ".claude"])
@pytest.mark.parametrize("action", ["install", "uninstall"])
def test_an_unknown_target_name_lists_the_known_ones(home: Path, capsys, action: str, word: str) -> None:
    code, got = _skills(capsys, action, "--target", word)
    assert code == 2 and _tree(home) == []
    for known in ("agents", "claude", "codex", "antigravity", "all", f"./{word}"):
        assert known in got["error"]


def test_a_folder_of_ones_own_is_written_as_a_path(home: Path, capsys) -> None:
    assert _skills(capsys, "install", "--target", "./cursor")[0] == 0
    assert (home / "cursor/eyecanndy-studio").is_symlink()
    assert _skills(capsys, "install", "--target", "~/.cursor/skills")[0] == 0
    assert (home / ".cursor/skills/eyecanndy-studio").is_symlink()


def test_uninstall_takes_back_links_and_copies_and_nothing_else(home: Path, capsys) -> None:
    _skills(capsys, "install", "--target", "agents")
    _skills(capsys, "install", "--target", "claude", "--copy")
    other = home / ".claude/skills/another-skill"
    other.mkdir()
    changed = home / ".claude/skills/eyecanndy-effects/SKILL.md"
    changed.write_text(changed.read_text(encoding="utf-8") + "\nmy own rule\n", encoding="utf-8")
    mine = home / ".codex/skills/eyecanndy-studio"
    mine.mkdir(parents=True)
    (mine / "SKILL.md").write_text((REPO_ROOT / "skills/eyecanndy-studio/SKILL.md").read_text(encoding="utf-8"), encoding="utf-8")
    fork = home / "fork/skills/eyecanndy-realtor"
    fork.mkdir(parents=True)
    (home / ".codex/skills/eyecanndy-realtor").symlink_to(fork)
    gone = home / ".codex/skills/eyecanndy-effects"
    gone.symlink_to(home / "removed-venv/share/eyecanndy-studio/skills/eyecanndy-effects")

    before = _tree(home)
    code, got = _skills(capsys, "uninstall", "--dry-run")
    assert code == 0 and got["status"] == "DRY_RUN" and got["count"] == 8 and _tree(home) == before

    code, got = _skills(capsys, "uninstall")
    assert code == 0 and got["status"] == "UNINSTALLED" and got["count"] == 8
    by_place = {r["destination"]: r["result"] for r in got["removals"]}
    assert [by_place[f"~/.agents/skills/{s}"] for s in EXPECTED_SKILLS] == ["removed"] * 4
    assert by_place["~/.claude/skills/eyecanndy-studio"] == "removed"
    assert by_place["~/.claude/skills/eyecanndy-effects"] == "left alone"
    assert by_place["~/.codex/skills/eyecanndy-effects"] == "removed", "a link into a removed installation leads nowhere"
    assert by_place["~/.codex/skills/eyecanndy-studio"] == by_place["~/.codex/skills/eyecanndy-realtor"] == "left alone"
    assert by_place["~/.gemini/antigravity-cli/skills/eyecanndy-studio"] == "not installed"
    assert changed.is_file() and other.is_dir() and (mine / "SKILL.md").is_file() and fork.is_dir()
    assert (home / ".codex/skills/eyecanndy-realtor").is_symlink()
    assert not (home / ".agents/skills/eyecanndy-studio").exists() and not gone.is_symlink()
    assert (REPO_ROOT / "skills/eyecanndy-studio/SKILL.md").is_file()
    assert any("~/.claude/skills/eyecanndy-effects" in w and "SKILL.md" in w for w in got["warnings"])
    assert len(got["warnings"]) == 3


def test_uninstall_never_touches_the_bundled_skills_themselves(home: Path, capsys, tmp_path: Path, monkeypatch) -> None:
    bundled = tmp_path / "copy/skills"
    shutil.copytree(REPO_ROOT / "skills", bundled)
    monkeypatch.setattr(skills_cli, "skills_root", lambda: bundled.resolve())
    (home / ".claude").mkdir()
    (home / ".claude/skills").symlink_to(bundled)
    code, got = _skills(capsys, "uninstall", "--target", "claude")
    assert code == 0 and got["count"] == 0
    assert len(got["warnings"]) == len(EXPECTED_SKILLS) and not any("Delete it" in w for w in got["warnings"]), "deleting these would break the program"
    assert sorted(p.name for p in bundled.iterdir()) == sorted(EXPECTED_SKILLS)
    assert all((bundled / s / "SKILL.md").is_file() for s in EXPECTED_SKILLS)


@pytest.mark.parametrize("mark", ["", "[]", '{"files": ["SKILL.md"]}', '{"files": null}'])
def test_a_folder_with_a_broken_mark_is_left_alone(home: Path, capsys, mark: str) -> None:
    folder = home / ".claude/skills/eyecanndy-studio"
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text("mine", encoding="utf-8")
    (folder / skills_cli.MARKER).write_text(mark, encoding="utf-8")
    code, got = _skills(capsys, "uninstall", "--target", "claude")
    assert code == 0 and got["count"] == 0 and len(got["warnings"]) == 1
    assert (folder / "SKILL.md").read_text(encoding="utf-8") == "mine"


def test_an_unknown_skill_name_lists_the_known_ones(home: Path, capsys) -> None:
    code, got = _skills(capsys, "install", "--target", "claude", "--skill", "effects")
    assert code == 2 and all(name in got["error"] for name in EXPECTED_SKILLS) and _tree(home) == []


def test_an_unchanged_copy_is_updated_and_a_changed_one_is_not(home: Path, capsys, tmp_path: Path, monkeypatch) -> None:
    newer = tmp_path / "newer/skills"
    shutil.copytree(REPO_ROOT / "skills", newer)
    assert _skills(capsys, "install", "--target", "claude", "--copy")[0] == 0
    copied = home / ".claude/skills/eyecanndy-studio"
    assert copied.stat().st_mode == (REPO_ROOT / "skills/eyecanndy-studio").stat().st_mode, "other accounts can read it as well"
    (newer / "eyecanndy-studio/SKILL.md").write_text("---\nname: eyecanndy-studio\n---\nnew text\n", encoding="utf-8")
    monkeypatch.setattr(skills_cli, "skills_root", lambda: newer.resolve())

    code, got = _skills(capsys, "install", "--target", "claude", "--copy")
    assert code == 0 and [i["result"] for i in got["installations"]] == ["copied"] * 4
    assert "new text" in (copied / "SKILL.md").read_text(encoding="utf-8")

    (copied / "my-notes.txt").write_text("keep", encoding="utf-8")
    code, got = _skills(capsys, "install", "--target", "claude", "--copy")
    assert code == 2 and "my-notes.txt" in got["error"] and "--force" in got["error"]
    assert (copied / "my-notes.txt").is_file()

    code, got = _skills(capsys, "install", "--target", "claude")
    assert code == 2 and "eyecanndy skills uninstall" in got["error"], "links do not silently replace copies"
