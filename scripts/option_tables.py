"""Write the option tables of docs/API.md from the program itself.

    python3 scripts/option_tables.py           rewrite the tables
    python3 scripts/option_tables.py --check   change nothing, exit 1 when a table is out of date

Each table stands between `<!-- options: NAME -->` and `<!-- /options -->`. The text around it is written by hand.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eyecanndy import __main__ as cli

API = ROOT / "docs" / "API.md"
BLOCK = re.compile(r"(<!-- options: ([a-z -]+) -->\n).*?(<!-- /options -->)", re.DOTALL)


class _Captured(Exception):
    pass


def parsers() -> dict[str, argparse.ArgumentParser]:
    """Every command and subcommand with its parser: {"qc": ..., "atlas search": ...}."""
    found: dict[str, argparse.ArgumentParser] = {}

    def children(parser: argparse.ArgumentParser) -> dict[str, argparse.ArgumentParser]:
        return {word: child for a in parser._actions if isinstance(a, argparse._SubParsersAction) for word, child in a.choices.items()}

    def add(name: str, parser: argparse.ArgumentParser) -> None:
        below = children(parser)
        if not below:
            found[name] = parser
        for word, child in below.items():
            add(f"{name} {word}", child)

    def capture(self: argparse.ArgumentParser, args: list[str] | None = None, *_: object) -> None:
        for word in args or []:  # `doctor` calls a parser with more subcommands than the program offers
            self = children(self)[word]
        raise _Captured(self)

    with mock.patch.object(argparse.ArgumentParser, "parse_args", capture):
        # `resolve deliver` has a parser of its own that `resolve` does not list.
        starts = [(name, command, []) for name, command in cli.COMMANDS.items()] + [("resolve deliver", cli.COMMANDS["resolve"], ["deliver"])]
        for name, command, words in starts:
            try:
                command.run(words)
            except _Captured as seen:
                add(name, seen.args[0])
    return found


def _default(action: argparse.Action) -> str:
    if action.required and action.nargs not in ("*", "?"):
        return "required"
    value = action.default
    if isinstance(value, Path):
        return "built in"
    if value in (None, False, True, argparse.SUPPRESS, []) or isinstance(action, argparse._StoreTrueAction):
        return ""
    return f"`{value}`"


def table(parser: argparse.ArgumentParser) -> str:
    rows = ["| Argument | Default | Meaning |", "|---|---|---|"]
    for a in parser._actions:
        if isinstance(a, argparse._HelpAction) or a.help == argparse.SUPPRESS:
            continue
        if not a.help:
            raise SystemExit(f"{parser.prog}: {a.dest} has no help text")
        value = a.metavar or ("|".join(map(str, a.choices)) if a.choices and len(a.choices) <= 6 else a.dest.upper())
        name = " ".join([a.option_strings[-1], *([value] if a.nargs != 0 else [])]) if a.option_strings else str(value)
        text = (a.help % {**vars(a), "prog": parser.prog}).replace("|", "\\|")
        if _default(a):
            text = re.sub(r" ?\(default:? [^)]*\)|[;,] default:? .*$", "", text)
        text = text.replace(str(Path.home()), "~")
        if "|" not in text.partition(" ")[2][:3]:  # a list of words to choose from keeps its small letters
            text = text[:1].upper() + text[1:]
        rows.append(f"| `{name.replace('|', chr(92) + '|')}` | {_default(a)} | {text} |")
    return "\n".join(rows) + "\n"


def render(text: str) -> str:
    known = parsers()
    return BLOCK.sub(lambda m: m[1] + table(known[m[2]]) + m[3], text)


def main() -> int:
    before = API.read_text(encoding="utf-8")
    after = render(before)
    if "--check" in sys.argv[1:]:
        print("docs/API.md is up to date" if after == before else "docs/API.md is out of date. Run: python3 scripts/option_tables.py")
        return int(after != before)
    API.write_text(after, encoding="utf-8")
    print(f"wrote {len(BLOCK.findall(after))} tables")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
