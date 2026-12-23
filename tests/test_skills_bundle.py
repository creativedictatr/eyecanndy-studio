"""Tests for bundled 3-skill suite, 227-entry catalog coverage, Claude plugin manifests, and skills CLI."""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

from eyecanndy import __main__ as cli
from eyecanndy import atlas_bridge, effects, skills_cli

REPO_ROOT = Path(__file__).resolve().parent.parent
EXPECTED_SKILLS = ("eyecanndy-studio", "eyecanndy-effects", "eyecanndy-realtor")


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


def test_all_three_skills_meet_structure_and_catalog_coverage() -> None:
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


def test_claude_plugin_manifests_valid_and_aligned() -> None:
    mp = REPO_ROOT / ".claude-plugin" / "marketplace.json"
    pj = REPO_ROOT / ".claude-plugin" / "plugin.json"
    assert mp.is_file() and pj.is_file()

    mkt = json.loads(mp.read_text(encoding="utf-8"))
    plg = json.loads(pj.read_text(encoding="utf-8"))
    assert plg["name"] == "eyecanndy-studio"
    assert plg["license"] == "MIT"
    assert plg["version"] == mkt["metadata"]["version"]
    for rel_skill in plg["skills"]:
        assert (REPO_ROOT / rel_skill / "SKILL.md").is_file()


def test_skills_cli_install_copy_and_symlink(tmp_path: Path, capsys) -> None:
    assert cli.main(["skills", "list", "--json"]) == 0
    ls_out = json.loads(capsys.readouterr().out)
    assert ls_out["count"] == 3

    copy_dir = tmp_path / "copied_skills"
    assert cli.main(["skills", "install", "--target", str(copy_dir), "--copy"]) == 0
    cp_out = json.loads(capsys.readouterr().out)
    assert cp_out["status"] == "INSTALLED" and cp_out["count"] == 3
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
