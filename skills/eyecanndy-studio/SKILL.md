---
name: eyecanndy-studio
description: "Cut and caption a recording, or add graphics to footage, with the eyecanndy command: talking-head clips, adverts, tutorials, podcasts, B-roll. Makes still pictures first, waits for the user's approval, then renders and checks the video. Also hands a finished edit to DaVinci Resolve. Use when someone has a recording and wants a short video from it. Do not use to check a finished video (eyecanndy-qc), to put one effect on a clip (eyecanndy-effects), for property tours (eyecanndy-realtor), or for free-hand editing in a video editor. Turkish cues: video kurgula, reklam videosu, altyazı ekle, konuşma videosu, podcast kurgusu, eyecanndy studio."
---

# Edit a recording

Needs FFmpeg, Node.js with Chromium and, for speech, a speech model. `eyecanndy doctor` shows what is missing and the command for it. If the command `eyecanndy` itself is missing: `pipx install git+https://github.com/creativedictatr/eyecanndy-studio.git`.

## Steps

1. **Ask what is not known.** Who is it for, and what should it say? Prices, names, numbers and claims come from the user or from the recording, never from you. Write them into a text file, one `Key: value` per line, for example:

   ```text
   Headline: Three mistakes with sourdough
   Speaker: Ada Yilmaz
   CTA: Book a class
   ```

2. **Choose a preset.** `eyecanndy autoedit --suggest educator` prints the ones for a kind of work: creator, educator, marketer, podcaster, product or realtor.

3. **Make still pictures.** Name the language that is spoken. For footage without speech use `--broll` in its place.

   ```bash
   eyecanndy autoedit clip.mp4 ./out_dir --format story --language en --yon brief.txt --stills-only
   ```

4. **Get the approval.** Look at `./out_dir/stills_sheet.png` yourself first and fix what is wrong. Then show it to the user and wait for a clear yes. Only after that yes set `"status": "approved"` in `./out_dir/stills_approval.json`. Never approve on your own.

5. **Render.** The command refuses a plan that was changed after the approval.

   ```bash
   eyecanndy build ./out_dir/work ./out_dir/plan_r0.json ./out_dir/final.mp4 --require-approval ./out_dir/stills_approval.json
   ```

6. **Report.** Exit code 0 means that all checks passed. With 1, `reasons` names the check, the place and what to change. Tell the user about every entry in `warnings`, also after a pass, and which checks were skipped.

## When a check fails

| Check | What helps |
|---|---|
| `inside_safe`, `face_clear` | move the element, or use another preset |
| `text_readable`, `uncluttered` | shorten the text or remove a line from the brief |
| `loudness_in_band`, `speech_dominant` | other music, or `--music none` |
| `no_flash_hazard` | another transition; never skip this check |

After a change to the plan the approval no longer counts: make new pictures with `eyecanndy stills` or step 3, and ask again.

## More

- Recognised words can be wrong, names most of all. Read `./out_dir/raw_words.json` before you show the pictures. Correct the text of a word there, leave its times alone, and repeat step 3 with `--words ./out_dir/raw_words.json`.
- `./out_dir/captions.srt` and `captions.vtt` are subtitle files for the finished video.
- `eyecanndy resolve ./out_dir` exports layers, sound and timeline files for DaVinci Resolve and other editors.
- `eyecanndy review page ./out_dir` makes a page on which the user can write notes with a time.
- Use only music that the user may use. `--music synth` makes a simple bed without any rights.
