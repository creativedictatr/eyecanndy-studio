"""Tests for bundled 3-skill suite, 227-entry catalog coverage, Claude plugin manifests, and skills CLI."""

from __future__ import annotations

import json
import re
from pathlib import Path

from eyecanndy import __main__ as cli
from eyecanndy import atlas_bridge, skills_cli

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

    # Verify catalog.md covers every single ID of the 227-technique atlas
    catalog = REPO_ROOT / "skills" / "eyecanndy-effects" / "references" / "catalog.md"
    assert catalog.is_file()
    cat_txt = catalog.read_text(encoding="utf-8")
    atlas_ids = [t["id"] for t in atlas_bridge.load_atlas()]
    assert len(atlas_ids) == 227
    row_ids = [
        r for r in re.findall(r"^\|\s*([a-z0-9-]+)\s*\|", cat_txt, re.MULTILINE)
        if r not in ("id", "---")
    ]
    assert set(row_ids) == set(atlas_ids)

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
