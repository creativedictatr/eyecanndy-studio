"""The documents and the program say the same: commands, options, numbers, versions and links."""

from __future__ import annotations

import argparse
import json
import re
import shlex
from collections import Counter
from pathlib import Path

import pytest

from eyecanndy import __main__ as cli
from eyecanndy import __version__, atlas_bridge, autoplan, effects

ROOT = Path(__file__).resolve().parent.parent
DOCS = sorted(
    p
    for p in [*ROOT.glob("*.md"), *ROOT.glob("docs/*.md"), *ROOT.glob("skills/**/*.md"), ROOT / "atlas/README.md", ROOT / "examples/README.md"]
    if p.name != "CHANGELOG.md"
)
FENCE = re.compile(r"^ *```(\w*)\n(.*?)^ *```", re.MULTILINE | re.DOTALL)


class _Captured(Exception):
    pass


def _parsers() -> dict[str, argparse.ArgumentParser]:
    """Every command and subcommand with its parser: {"qc": ..., "atlas search": ...}."""
    found: dict[str, argparse.ArgumentParser] = {}

    def add(name: str, parser: argparse.ArgumentParser) -> None:
        subs = [a for a in parser._actions if isinstance(a, argparse._SubParsersAction)]
        if not subs:
            found[name] = parser
        for sub in subs:
            for word, child in sub.choices.items():
                add(f"{name} {word}", child)

    def capture(self: argparse.ArgumentParser, args: list[str] | None = None, *_a: object) -> None:
        for word in args or []:  # `doctor` calls a parser that has more subcommands than the program offers
            self = next(a for a in self._actions if isinstance(a, argparse._SubParsersAction)).choices[word]
        found["?"] = self
        raise _Captured

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(argparse.ArgumentParser, "parse_args", capture)
        # `resolve deliver` has a parser of its own that `resolve` does not list.
        for name, command, words in [*((n, c, []) for n, c in cli.COMMANDS.items()), ("resolve deliver", cli.COMMANDS["resolve"], ["deliver"])]:
            with pytest.raises(_Captured):
                command.run(words)
            add(name, found.pop("?"))
    return found


PARSERS = _parsers()


def _shell_lines(text: str) -> list[str]:
    lines: list[str] = []
    for language, body in FENCE.findall(text):
        if language in ("", "bash", "sh", "console", "shell"):
            lines += re.sub(r"\\\n\s*", " ", body).splitlines()
    return lines


def _commands(path: Path) -> list[list[str]]:
    """The `eyecanndy ...` calls in the code blocks of a document, split the way a shell does."""
    calls = []
    for line in _shell_lines(path.read_text(encoding="utf-8")):
        for part in re.split(r"\s(?:&&|\|\|?|;)\s", line):
            try:
                words = shlex.split(part, comments=True)
            except ValueError:
                pytest.fail(f"{path.relative_to(ROOT)}: a shell cannot read this line: {line}")
            while words and re.fullmatch(r"\w+=.*", words[0]):
                words.pop(0)
            if words[:1] == ["eyecanndy"] and words[1:2] != ["--version"]:
                calls.append(words[1:])
    return calls


@pytest.mark.parametrize("path", [p for p in DOCS if "eyecanndy " in p.read_text(encoding="utf-8")], ids=lambda p: str(p.relative_to(ROOT)))
def test_every_command_in_the_documents_is_accepted(path: Path, monkeypatch, capsys) -> None:
    original = argparse.ArgumentParser.parse_args

    def parse_only(self: argparse.ArgumentParser, *args: object, **kwargs: object) -> None:
        original(self, *args, **kwargs)
        raise _Captured

    monkeypatch.setattr(argparse.ArgumentParser, "parse_args", parse_only)
    wrong = []
    for words in _commands(path):
        try:
            cli.COMMANDS[words[0]].run(words[1:]) if words and words[0] in cli.COMMANDS else wrong.append(f"{shlex.join(words)}: no such command")
        except _Captured:
            continue
        except SystemExit:
            wrong.append(f"{shlex.join(words)}: {capsys.readouterr().err.strip().splitlines()[-1]}")
    assert wrong == []


def _sections() -> dict[str, str]:
    text = (ROOT / "docs/API.md").read_text(encoding="utf-8")
    parts = re.split(r"^#{2,4} `eyecanndy ([a-z -]+)`.*$", text, flags=re.MULTILINE)
    return {name: re.split(r"^#{1,3} ", body, flags=re.MULTILINE)[0] for name, body in zip(parts[1::2], parts[2::2], strict=True)}


def test_the_reference_describes_every_command() -> None:
    assert sorted(_sections()) == sorted(PARSERS)


@pytest.mark.parametrize("name", sorted(PARSERS))
def test_the_reference_describes_every_option(name: str) -> None:
    section = _sections().get(name, "")
    known = {o for a in PARSERS[name]._actions for o in a.option_strings if o.startswith("--") and a.help != argparse.SUPPRESS} - {"--help"}
    shown = set(re.findall(r"(?<![\w-])--[a-z][a-z-]*", section))
    assert shown == known, f"missing in the document: {sorted(known - shown)}; unknown to the program: {sorted(shown - known)}"


def test_links_lead_somewhere() -> None:
    dead = []
    for path in [*DOCS, ROOT / "CHANGELOG.md"]:
        text = FENCE.sub("", path.read_text(encoding="utf-8"))
        for target in re.findall(r"\]\(([^)\s]+)\)|(?:src|href)=\"([^\"]+)\"", text):
            link = next(t for t in target if t)
            if re.match(r"[a-z]+:", link):
                continue
            file, _, anchor = link.partition("#")
            there = (path.parent / file).resolve() if file else path
            if not there.exists():
                dead.append(f"{path.name}: {link}")
            elif anchor and there.suffix == ".md":
                titles = re.findall(r"^#{1,6} (.+)$", FENCE.sub("", there.read_text(encoding="utf-8")), flags=re.MULTILINE)
                slugs = {re.sub(r"[^\w\- ]", "", t.lower()).replace(" ", "-") for t in titles}
                if anchor not in slugs:
                    dead.append(f"{path.name}: {link}")
    assert dead == []


def test_one_version_everywhere() -> None:
    plugin = json.loads((ROOT / ".claude-plugin/plugin.json").read_text(encoding="utf-8"))
    market = json.loads((ROOT / ".claude-plugin/marketplace.json").read_text(encoding="utf-8"))
    line = ".".join(__version__.split(".")[:2])
    places = {
        "pyproject.toml": re.search(r'^version = "(.+)"', (ROOT / "pyproject.toml").read_text(encoding="utf-8"), re.MULTILINE).group(1),
        "plugin.json": plugin["version"],
        "marketplace.json": market["plugins"][0]["version"],
        "CHANGELOG.md": re.search(r"^## \[(\d.+?)\]", (ROOT / "CHANGELOG.md").read_text(encoding="utf-8"), re.MULTILINE).group(1),
    }
    assert places == dict.fromkeys(places, __version__)
    assert re.search(rf"^\| {re.escape(line)}\.x \| Yes \|", (ROOT / "SECURITY.md").read_text(encoding="utf-8"), re.MULTILINE)


def test_the_numbers_in_the_documents_are_counted() -> None:
    atlas = atlas_bridge.load_atlas()
    recipes = [t for t in atlas if t.get("ffmpeg")]
    modes = Counter(effects.effect_input_mode(t) for t in recipes)
    families = Counter(t["family"] for t in atlas)
    allowed = {
        "entries": {len(atlas), len(recipes)},
        "techniques": {len(atlas)},
        "effects": {len(recipes), modes["dual"], modes["single"]},
        "recipes": {len(recipes)},
        "presets": {len(autoplan.FORMATS)},
        "families": {len(families)},
    }
    wrong = []
    files = [*DOCS, ROOT / "pyproject.toml", ROOT / ".claude-plugin/plugin.json", ROOT / ".claude-plugin/marketplace.json"]
    for path in files:
        for m in re.finditer(r"\b(\d{1,4})[- ](?:(?:ready|runnable|FFmpeg|film|of the|different) ){0,2}(entries|entry|techniques?|effects?|recipes?|presets?|families)\b", path.read_text(encoding="utf-8")):
            word = {"entry": "entries", "technique": "techniques", "effect": "effects", "recipe": "recipes", "preset": "presets"}.get(m[2], m[2])
            if int(m[1]) not in allowed[word]:
                wrong.append(f"{path.relative_to(ROOT)}: {m[0]!r}")
    assert wrong == []


def test_skills_fit_the_format() -> None:
    for path in ROOT.glob("skills/*/SKILL.md"):
        head = re.match(r"---\n(.*?)\n---\n", path.read_text(encoding="utf-8"), re.DOTALL).group(1)
        name = re.search(r"^name: (.+)$", head, re.MULTILINE).group(1)
        description = re.search(r'^description: "?(.+?)"?$', head, re.MULTILINE).group(1)
        assert name == path.parent.name
        assert len(description) <= 1024, f"{name}: {len(description)} characters"
        assert "eyecanndy doctor" in path.read_text(encoding="utf-8"), f"{name} does not say what to do when the program is missing"


def test_the_sources_are_named_and_no_word_promises_too_much() -> None:
    for name in ("README.md", "THIRD_PARTY_NOTICES.md"):
        assert "eyecannndy.com" in (ROOT / name).read_text(encoding="utf-8"), name
    files = [*DOCS, ROOT / "pyproject.toml", *(ROOT / ".claude-plugin").glob("*.json")]
    assert [p.name for p in files if re.search(r"\baudited\b|certified|guarantee", p.read_text(encoding="utf-8"), re.IGNORECASE)] == []
