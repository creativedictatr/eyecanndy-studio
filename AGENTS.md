# Notes for coding agents

Read [CONTRIBUTING.md](CONTRIBUTING.md) first; its rules hold for you too. [APP-MAP.md](APP-MAP.md) shows which file does what.

## Before you call something done

```bash
ruff check eyecanndy tests scripts examples
pytest -q
python3 scripts/option_tables.py --check
```

Tests that need Chromium look for Playwright in `~/.eyecanndy/node`. Set `EYECANNDY_NODE_PATH` when it is somewhere else. A skipped test is not a passed test: say which ones did not run.

## What must stay as it is

1. **The limits of the checks.** More than 3 flashes in a second fail, HDR is not judged, loudness is -16 to -12 LUFS with peaks up to -1 dBTP unless the user asks for other values, and `build --require-approval` compares the hash of what was approved. Do not change a limit to let a clip pass.
2. **The fence around the renderer.** `render.js` loads only files below the plan's folder and pictures as `data:image/`. It refuses the network, links that lead outside and other `file://` addresses. The pages that the studio writes keep their content security policy and escape every text.
3. **No media and no private paths in git.** `tests/test_public_hygiene.py` checks it. The pictures it lists are the only exceptions.
4. **The atlas is generated.** `atlas/techniques.json` and `skills/eyecanndy-effects/references/catalog.md` come from a private source repository. Change the code that reads them, never the files.
5. **Documents and program agree.** `tests/test_documents.py` compares commands, options, numbers, versions and links. When behaviour changes, change `CHANGELOG.md` in the same commit.
