"""Public hygiene tests: ensure zero leaked home paths, internal markers, or tracked media."""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

from eyecanndy import resolve_handoff

REPO_ROOT = Path(__file__).resolve().parent.parent

FORBIDDEN_PATTERNS = (
    ("home-path", re.compile(r"/(?:home|Users)/[A-Za-z0-9._-]+")),
    ("win-path", re.compile(r"C:\\Users\\[A-Za-z0-9._-]+")),
    ("internal-module", re.compile(r"\btools\.revenue\b")),
    ("internal-ledger", re.compile(r"\bS0\d-M\d\b")),
    # Reviewers and private files of the atlas source. Joined from parts, so that this file does not name them.
    ("internal-review", re.compile(r"\b(?:" + "|".join(("j" + "ev", "coun" + "cil", "kon" + "sey", "opus" + "_cc")) + r")\b", re.IGNORECASE)),
    ("internal-file", re.compile("|".join(("kaynak" + "-gorsel", "wiki_" + "bosluk", "tools/" + "src_")), re.IGNORECASE)),
)
# Another product, without the name of the document that still carries it.
INTERNAL_PRODUCT = re.compile("frame" + r"ops(?!_INTEGRATION\.md)", re.IGNORECASE)

SCANNED_ROOTS = (
    "eyecanndy",
    "scripts",
    "skills",
    "docs",
    "examples",
    "tests",
    "atlas",
    ".github",
    ".claude-plugin",
    "AGENTS.md",
    "APP-MAP.md",
    "README.md",
    "CONTRIBUTING.md",
    "SECURITY.md",
    "CHANGELOG.md",
    "THIRD_PARTY_NOTICES.md",
    "pyproject.toml",
    "LICENSE",
)

TEXT_SUFFIXES = {".py", ".js", ".html", ".md", ".toml", ".sh", ".json", ".txt", ".yml", ".yaml", ""}
MEDIA_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".mp4", ".mov", ".mkv", ".wav", ".mp3", ".webm"}


def _iter_public_files() -> list[Path]:
    files: list[Path] = []
    for entry in SCANNED_ROOTS:
        p = REPO_ROOT / entry
        if p.is_file():
            files.append(p)
        elif p.is_dir():
            for child in p.rglob("*"):
                if child.is_file() and "__pycache__" not in child.parts and child.suffix.lower() in TEXT_SUFFIXES:
                    files.append(child)
    return files


def _external_denylist() -> list[str]:
    cfg = os.environ.get("EYECANNDY_PRIVATE_DENYLIST")
    if not cfg:
        return []
    p = Path(cfg)
    if not p.is_file():
        return []
    return [ln.strip() for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.strip().startswith("#")]


def test_no_private_identifiers_in_public_code() -> None:
    hits: list[str] = []
    external = _external_denylist()
    for path in _iter_public_files():
        text = path.read_text(encoding="utf-8", errors="ignore")
        rel = path.relative_to(REPO_ROOT)
        for label, pat in FORBIDDEN_PATTERNS:
            m = pat.search(text)
            if m:
                hits.append(f"{rel} matched {label}: {m.group(0)!r}")
        if external:
            low = text.lower()
            for tok in external:
                if tok.lower() in low:
                    hits.append(f"{rel} contains external denylist token")
    assert hits == [], "\n".join(hits)


def test_the_atlas_and_the_map_name_no_other_product() -> None:
    files = [REPO_ROOT / "APP-MAP.md", *(REPO_ROOT / "atlas").iterdir()]
    assert [p.name for p in files if INTERNAL_PRODUCT.search(p.read_text(encoding="utf-8"))] == []


def test_no_media_or_cache_tracked_in_git() -> None:
    if (REPO_ROOT / ".git").exists():
        r = subprocess.run(["git", "-C", str(REPO_ROOT), "ls-files"], capture_output=True, text=True, check=True)
        paths = r.stdout.splitlines()
    else:
        paths = [
            str(p.relative_to(REPO_ROOT))
            for p in REPO_ROOT.rglob("*")
            if p.is_file() and "__pycache__" not in p.parts and ".pytest_cache" not in p.parts
        ]
    bad = [f for f in paths if f.startswith(".cache/") or Path(f).suffix.lower() in MEDIA_EXTS]
    assert bad == [], f"Media or cache files present: {bad}"


def test_install_sh_pins_playwright_version() -> None:
    txt = (REPO_ROOT / "scripts" / "install.sh").read_text(encoding="utf-8")
    assert "PLAYWRIGHT_VERSION=" in txt
    assert '"playwright@${PLAYWRIGHT_VERSION}"' in txt
    assert "install --no-save playwright\n" not in txt


def test_resolve_handoff_find_run_supports_stills_first_build(tmp_path: Path) -> None:
    run_dir = tmp_path / "run"
    (run_dir / "work").mkdir(parents=True)
    plan_p = run_dir / "plan_r0.json"
    rec_p = run_dir / "work" / "build_receipt.json"
    master_p = run_dir / "final.mp4"
    plan_p.write_text("{}", encoding="utf-8")
    rec_p.write_text("{}", encoding="utf-8")
    master_p.write_bytes(b"mp4")
    (run_dir / "autoedit_receipt.json").write_text(
        json.dumps({"status": "STILLS_READY", "plan": str(plan_p)}),
        encoding="utf-8",
    )
    assert resolve_handoff.find_run(run_dir) == (plan_p, rec_p, master_p)


def test_license_is_canonical_mit() -> None:
    lic = (REPO_ROOT / "LICENSE").read_text(encoding="utf-8")
    assert lic.startswith("MIT License\n")
    assert "Third-party assets" not in lic
    assert (REPO_ROOT / "THIRD_PARTY_NOTICES.md").is_file()
