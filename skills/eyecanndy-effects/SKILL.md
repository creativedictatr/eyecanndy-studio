---
name: eyecanndy-effects
description: "Put one of 83 ready FFmpeg effects on a clip, join two clips with a transition, make a title card, replace a green screen, or look up any of 227 film techniques: what it is, how to shoot it, how to edit it and what to be careful with. Use when someone names a look or a camera move, asks how a shot was made, or wants an effect without a video editor. Do not use for whole edits with captions (eyecanndy-studio), for property tours (eyecanndy-realtor), or to check a finished video (eyecanndy-qc). Turkish cues: sinema efektleri, film teknikleri, kamera efekti ekle, geçiş efekti, yeşil perde, bu çekim nasıl yapılır."
---

# Effects and film techniques

Needs FFmpeg. `eyecanndy doctor` shows what is missing. If the command `eyecanndy` itself is missing: `pipx install git+https://github.com/creativedictatr/eyecanndy-studio.git`.

## Look something up

```bash
eyecanndy atlas search "whip" --limit 5
eyecanndy atlas show crash-zoom
```

The atlas is in English, so search with English words. [references/catalog.md](references/catalog.md) lists all entries by family. The advice in it is common practice and not measured; the web ideas and prompt hints were never tried.

Most of the 227 entries need a camera, a light or a decision in the edit. For these, `eyecanndy effect apply` ends with exit code 2 and prints how to shoot and how to edit it. Give the user that advice instead of forcing a filter that looks different.

## Run an effect

```bash
eyecanndy effect list --inputs single
eyecanndy effect apply vignette clip.mp4 out.mp4 --qc
eyecanndy effect apply cross-dissolve first.mp4 out.mp4 --second next.mp4 --qc
eyecanndy effect apply title-card title.mp4 --text "Chapter one" --duration 2.5
eyecanndy effect apply chroma-key person.mp4 out.mp4 --second street.mp4
```

1. Read `risk_notes`, `note` and `needs` in the list first. `note` says where an effect only imitates its name: tell the user, because the result can disappoint.
2. Write to a new file. An existing output is replaced.
3. Look at the result: take a picture from the middle with `ffmpeg -ss 1 -i out.mp4 -frames:v 1 look.png`.
4. Read `warnings` and `audio`. They say when sound was dropped or a second clip was too short.

With `--qc`, exit code 1 means that the file was made and did not pass. Effects never change the loudness, so a quiet clip stays too quiet. A result without a sound track, such as a title card, passes only with `--allow-silent`; use it when silence is meant, and say so.

## Limits

- Flashing and fast sideways movement can make people ill. Run `--qc` on everything that will be published, and never skip the flashing check.
- `title-card`, `label-callout-box` and `one-word-captions` need an FFmpeg with `drawtext`. On macOS that is `brew install ffmpeg-full`.
- `short_form_role` (hook, transition, payoff, loop) is an editor's judgement and no promise about views.
