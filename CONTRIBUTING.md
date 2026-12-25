# Contributing

Bug reports with a small example are the most useful thing you can send. For a larger change, open an issue first, so that nobody writes code that does not fit.

## Set up

You need Python 3.11 or newer and FFmpeg. The tests of the compositor also need Node.js 20 or newer and Chromium.

```bash
git clone https://github.com/creativedictatr/eyecanndy-studio.git
cd eyecanndy-studio
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

`bash scripts/install.sh` adds Playwright with Chromium in `~/.eyecanndy`.

## Check your change

```bash
ruff check eyecanndy tests scripts examples
pytest -q
python3 examples/quickstart_qc.py
```

The whole test run takes a few minutes. Tests that need Chromium or a filter that your FFmpeg lacks are skipped and say why. On GitHub the same tests run on Ubuntu 24.04, the newest Ubuntu and macOS, so nothing stays skipped there.

When you add or change an option, give it a help text and run `python3 scripts/option_tables.py`. It writes the tables in `docs/API.md` from the program.

## Rules

1. **Write the failing test first.** Never make a test pass by loosening it, skipping it or raising a limit. This holds most of all for the checks that protect viewers: `flash_screen.py`, `safe_zones.py`, `qc.py` and the gates in `core.py`.
2. **One mistake, one sentence.** What a user can get wrong ends with exit code 2 and one line that says what to do. No traceback, and no result that is silently wrong.
3. **No media in git.** Tests and examples draw their own clips. The only pictures allowed are the few listed in `tests/test_public_hygiene.py`.
4. **No private data.** No path of your computer, no key, no footage of real people.
5. **Do not edit `atlas/techniques.json` by hand.** It is generated from a private source, and the next build would overwrite your change. Open an issue with the `id` of the entry and what is wrong.
6. **Say when an AI wrote the code.** That is welcome. Read every line, run the tests and say so in the pull request.
