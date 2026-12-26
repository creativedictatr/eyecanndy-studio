# All commands

`eyecanndy COMMAND --help` shows the same options at the terminal. `python3 -m eyecanndy` does the same as `eyecanndy`.

**Exit codes.** 0: done. 1: a check failed. 2: could not run, and one sentence says why. `EYECANNDY_DEBUG=1` shows the full error instead.

**Output.** Most commands print JSON. `qc` and `doctor` print a readable table at a terminal and JSON everywhere else, or always with `--json`.

**Contents.** [Check](#check) · [Effects](#effects) · [Film techniques](#film-techniques) · [Property tours](#property-tours) · [Edit a clip](#edit-a-clip) · [Plan and render by hand](#plan-and-render-by-hand) · [Review and hand over](#review-and-hand-over) · [Set up](#set-up) · [The brief file](#the-brief-file) · [Python](#python)

## Check

### `eyecanndy qc`

Checks a finished video. It writes nothing except the report you ask for.

```bash
eyecanndy qc final.mp4
eyecanndy qc final.mp4 --allow 0-1.5
eyecanndy qc final.mp4 --json --out report.json
eyecanndy qc broadcast.mov --lufs-min -24 --lufs-max -22
```

<!-- options: qc -->
| Argument | Default | Meaning |
|---|---|---|
| `VIDEO` | required | The video file |
| `--json` |  | Always print JSON, on one line |
| `--out FILE` |  | Also write the JSON report to this file |
| `--lufs-min LUFS` | `-16.0` | Quietest allowed loudness |
| `--lufs-max LUFS` | `-12.0` | Loudest allowed loudness |
| `--max-peak DBTP` | `-1.0` | Highest allowed peak |
| `--allow START-END` |  | Seconds in which a black or still picture is meant, for example 0-1.5 for a fade in; can be given more than once |
| `--allow-silent` |  | Accept a video without a sound track |
| `--skip-flash` |  | Leave out the check for flashing, which takes most of the time |
<!-- /options -->

| Check in `gates` | Passes when |
|---|---|
| `container_valid` | the file can be read to its end |
| `audio_present` | there is a sound track |
| `loudness_in_band` | the first sound track is inside the limits; mono counts as it is heard on two speakers |
| `no_black_or_freeze` | no black part of 0.05 s or longer and no frozen part of 0.5 s or longer |
| `no_flash_hazard` | the flashing check below passes |

`status` is `PASS`, `PASS_WITH_SKIPS`, `FAIL`, `ERROR` or `UNSUPPORTED` (HDR video, whose flashing cannot be judged). `details` has one sentence per check, `metrics` the numbers and times, `not_checked` what you still have to look at, `warnings` the rest. `video` also shows the area that the buttons of the apps leave free; it never fails the check.

On a machine with 4 cores, a 30-second clip in 1080x1920 took 12 seconds, a 10-second clip 4.5. Grain and high bit rates take longer. `python3 scripts/benchmark.py` measures it on yours.

A `.ts` file does not say how long it is. When it was cut off, `qc` notices that only if FFmpeg reports damage.

### `eyecanndy flash-scan`

Only the flashing check, as one line of JSON with `verdict`. With `--table`, one line of plain text.

```bash
eyecanndy flash-scan final.mp4
```

<!-- options: flash-scan -->
| Argument | Default | Meaning |
|---|---|---|
| `VIDEO` |  | The video file |
| `--video VIDEO` |  | The same, as an option |
| `--table FILE` |  | Read a text file instead: on each line a time in seconds and the average brightness (16 black, 235 white) |
<!-- /options -->

It fails when there are more than three flashes in any second and each covers more than a quarter of the screen (ITU-R BT.1702-3, Guideline 1) or of a 10-degree field of view (WCAG 2.2, 2.3.1). Saturated red is counted by the rules of WCAG. It is a screening aid and not a certificate. Stripes and other regular patterns, and flashing that goes on for more than five seconds, are not checked.

The check looks at every spot of the picture and does not know what is shown. Fine detail that moves fast, such as scrolled text or a fence in a pan, makes the same spots light and dark in turn and can fail too. Look at the time it names: if nothing flashes there, slow the movement down or decide yourself. While the camera moves, the count is less exact than on a still picture: it can fail a harmless pan, and it can miss lights that flash just over the limit or that others balance out at the same moment.

### `eyecanndy compare videos`

Compares two versions of a video picture by picture, for example before and after an update.

```bash
eyecanndy compare videos before.mp4 after.mp4 --out differences
```

<!-- options: compare videos -->
| Argument | Default | Meaning |
|---|---|---|
| `REF_VIDEO` | required | The video as it should be |
| `CAND_VIDEO` | required | The video to check |
| `--fps N` | `4.0` | Pictures compared for each second of video |
| `--max-mae N` | `0.08` | Largest average difference allowed in any frame, 0 to 1 |
| `--out DIR` |  | Keep the compared pictures in DIR (ref_frames, cand_frames) with parity_sheet.png, the 4 worst pairs |
<!-- /options -->

It passes when both have the same size and the same number of pictures, and no pair differs by more than `--max-mae` on average. A small missing part therefore passes with a warning; a lower value makes it fail. Sound is not compared. `differences/parity_sheet.png` shows the four worst pairs.

### `eyecanndy compare dirs`

The same for two folders of pictures. They are paired in the order of their names, and a warning says when the names differ.

<!-- options: compare dirs -->
| Argument | Default | Meaning |
|---|---|---|
| `REF_DIR` | required | Folder with the pictures as they should be |
| `CAND_DIR` | required | Folder with the pictures to check |
| `--max-mae N` | `0.05` | Largest average difference allowed in any frame, 0 to 1 |
| `--sheet FILE` |  | Also write a picture of the 4 worst pairs and their differences |
<!-- /options -->

### `eyecanndy compare determinism`

Draws one frame of a plan twice and expects the same pixels.

<!-- options: compare determinism -->
| Argument | Default | Meaning |
|---|---|---|
| `PLAN` | required | The plan, a JSON file |
| `OUT_DIR` | required | Folder for the drawings, in run_a and run_b |
| `--at SECONDS` | `0.5` | The moment to draw |
| `--layers LIST` | `back,front` | Layers to draw: back (behind the person), front, or both |
<!-- /options -->

## Effects

### `eyecanndy effect list`

Lists the 83 ready effects: 71 for one clip, 11 for two clips and `title-card`, which needs none. `note` says where an effect only imitates its name, `sound` what happens to the sound.

<!-- options: effect list -->
| Argument | Default | Meaning |
|---|---|---|
| `--family FAMILY` |  | Only one family, for example lens/optics; default: all |
| `--role ROLE` |  | Only effects for this place in a short video: hook, transition, payoff, loop or none; default: all |
| `--inputs single\|dual\|generator` |  | Only effects for one clip, for two clips, or without a clip; default: all |
<!-- /options -->

### `eyecanndy effect apply`

Runs an effect. Size, frame rate and speed of the clip stay as they are unless the effect is about them. A failed run leaves an older output file as it was.

```bash
eyecanndy effect apply vignette clip.mp4 out.mp4 --qc
eyecanndy effect apply cross-dissolve first.mp4 out.mp4 --second next.mp4
eyecanndy effect apply title-card out.mp4 --text "Chapter one"
eyecanndy effect apply chroma-key person.mp4 out.mp4 --second street.mp4
```

<!-- options: effect apply -->
| Argument | Default | Meaning |
|---|---|---|
| `EFFECT` | required | Id, name or alias, for example vignette; eyecanndy effect list shows all |
| `PATH` | required | INPUT and OUTPUT; title-card also works with OUTPUT alone. An existing OUTPUT is replaced |
| `--second CLIP` |  | The second clip, for effects that need two; it is matched to the size and frame rate of INPUT |
| `--text TEXT` |  | Up to 80 characters for title-card, label-callout-box and one-word-captions, which need it |
| `--duration SECONDS` |  | Length of a title-card, 0.5 to 30; default 3 |
| `--offset SECONDS` |  | When whip-transition, wipe or cross-dissolve starts, 0.05 or more; default: at the end of INPUT, so all of it is shown |
| `--key-color RRGGBB` |  | Screen colour for chroma-key and creator-cutout-over-broll; default: read from the edge of the picture |
| `--dry-run` |  | Show the FFmpeg command and write nothing |
| `--qc` |  | Check the result with eyecanndy qc; exit 1 when the check fails. Effects do not adjust loudness |
| `--allow-silent` |  | With --qc, accept a result without sound |
| `--timeout SECONDS` | `180` | Stop after this time |
<!-- /options -->

- **Green screen.** `chroma-key` takes the person as INPUT and the new background as `--second`. `creator-cutout-over-broll` is the other way round and uses the sound of the person.
- **Two clips.** The second is scaled and cropped to the first. If it is shorter, its last picture is held and a warning says for how long.
- **Length.** `slow-motion` makes a clip 4 times as long, `step-print` and `boomerang` twice, `jump-cut` half, `fast-motion` a quarter, `hyperlapse` and `timelapse` a tenth.
- **Size.** `rule-of-thirds` and `lead-room` crop to 1080x1920, `tiny-planet` makes a square. `tiny-planet` and `omnidirectional` need 360-degree footage.
- **Text.** `title-card`, `label-callout-box` and `one-word-captions` need an FFmpeg with the filter `drawtext`. On macOS that is `ffmpeg-full`.
- **HDR clips** need the filter `zscale`, in every command that edits. Without it the command stops with exit code 2 and says so. On macOS `ffmpeg-full` has it.
- **Loudness.** Effects never change it. A clip that was too quiet fails `--qc` afterwards as well.

With `--qc`, exit code 1 means that the file was written and the check failed.

## Film techniques

The atlas is a file with 227 techniques. [atlas/README.md](../atlas/README.md) explains its fields, its sources and what nobody checked.

### `eyecanndy atlas search`

```bash
eyecanndy atlas search whip pan --limit 5
eyecanndy atlas search --family lens/optics --ffmpeg
```

<!-- options: atlas search -->
| Argument | Default | Meaning |
|---|---|---|
| `WORDS` |  | English words; without any, every entry is listed |
| `--family FAMILY` |  | "camera move", composition, edit/transition, grade/texture, lens/optics, practical/in-camera, speed/time or VFX/compositing |
| `--role ROLE` |  | Hook, transition, payoff, loop or none |
| `--ffmpeg` |  | Only techniques that eyecanndy effect apply can run |
| `--limit N` | `20` | Show at most N; total says how many there are |
<!-- /options -->

No match is not an error: the answer then suggests close names.

### `eyecanndy atlas show`

Everything the atlas says about one technique.

<!-- options: atlas show -->
| Argument | Default | Meaning |
|---|---|---|
| `NAME` | required | Id, name or alias |
<!-- /options -->

### `eyecanndy atlas plan`

Finds the techniques that a sentence names, in their order, and adds the usual ones of the preset that fits. It knows names, not meaning: "no crash zoom" also finds the crash zoom.

```bash
eyecanndy atlas plan "a whip pan into a match cut, then a speed ramp"
```

<!-- options: atlas plan -->
| Argument | Default | Meaning |
|---|---|---|
| `SENTENCE` | required | What should happen, with English technique names |
<!-- /options -->

## Property tours

[The playbook](../skills/eyecanndy-realtor/references/property-playbook.md) explains the listing file.

### `eyecanndy realtor init`

Writes a listing file to fill in.

<!-- options: realtor init -->
| Argument | Default | Meaning |
|---|---|---|
| `OUT` | required | The listing file to write, for example listing.md |
| `--force` |  | Overwrite an existing file |
<!-- /options -->

### `eyecanndy realtor assemble`

Joins room clips into one tour. Clips are scaled to fill the frame and cropped at the centre. Their own sound is not used.

```bash
eyecanndy realtor assemble 01_kitchen.mp4 02_terrace.mp4 --out tour.mp4 --yon listing.md
eyecanndy realtor assemble 01_kitchen.mp4 02_terrace.mp4 --out tour.mp4 --yon listing.md --studio-out tour_graphics
```

<!-- options: realtor assemble -->
| Argument | Default | Meaning |
|---|---|---|
| `CLIPS` | required | The clips in the order of the tour; their file names become room names |
| `--out OUT` | required | The tour to write (.mp4, .mov, .m4v or .mkv); NAME_manifest.json is written next to it |
| `--size SIZE` | `1080x1920` | WIDTHxHEIGHT; clips are scaled to fill it and cropped at the centre |
| `--fps FPS` | `30.0` | Pictures per second, 1 to 120 |
| `--clip-dur CLIP_DUR` | `2.5` | Use at most this many seconds of each clip, 0 for whole clips |
| `--transition cut\|fade\|whip\|wipe` |  | Between the clips; without it the listing decides, then fade |
| `--trans-dur TRANS_DUR` | `0.3` | Length of a transition in seconds, 0.1 to 1; shorter for short clips |
| `--music MUSIC` |  | 'synth', 'none' or an audio file; without it the listing decides |
| `--yon LISTING` |  | Listing with the facts, the transition and the music (listing.md) |
| `--studio-out FOLDER` |  | Also make the version with graphics in this folder: first pictures and an approval page |
| `--full` |  | With --studio-out: render the video with graphics, not only the pictures |
| `--qc` |  | Check the finished video: size, sound level, flashing, black pictures |
| `--allow-silent` |  | Accept a video without any sound in the checks |
<!-- /options -->

The text of the listing is drawn only with `--studio-out`. That step needs Node.js and Chromium. It makes still pictures first and waits for your approval.

## Edit a clip

### `eyecanndy autoedit`

Cuts a recording, adds captions and graphics, and checks the result.

```bash
eyecanndy autoedit clip.mp4 out --format story --language en --stills-only
eyecanndy autoedit clip.mp4 out --format story --language en
```

<!-- options: autoedit -->
| Argument | Default | Meaning |
|---|---|---|
| `RAW` |  | The recording |
| `OUT` |  | Folder for the results |
| `--suggest creator\|educator\|marketer\|podcaster\|product\|realtor` |  | Print the presets for a kind of work and stop |
| `--niche creator\|educator\|marketer\|podcaster\|product\|realtor` |  | Use the first preset for a kind of work |
| `--format FORMAT` |  | Preset; without it the brief decides, then --niche, then kinetic |
| `--card CARD` |  | JSON file about the speaker, for the name card |
| `--music MUSIC` |  | 'synth', 'none' or an audio file; without it the brief decides |
| `--transition TRANSITION` |  | At cuts; without it the brief decides, then the preset |
| `--yon YON` |  | Brief: a text file with lines such as 'Headline: ...' (yon.md) |
| `--stills-only` |  | Make pictures and an approval page first, no video |
| `--broll` |  | Footage without speech: no speech recognition, no person cut-out |
| `--allow-silent` |  | Accept a video without any sound |
| `--language LANGUAGE` |  | Language that is spoken, for example tr or en; without it the language is detected |
| `--whisper MODEL` |  | Speech model, for example small or large-v3-turbo; default: your saved setting |
| `--words FILE` |  | Use this word list and recognise no speech, for example OUT/raw_words.json after you corrected a word |
| `--start START` |  | Use the recording from this second |
| `--end END` |  | Use the recording up to this second |
| `--size SIZE` |  | WIDTHxHEIGHT; default: the size of the preset, 1080x1920 for most |
| `--profile PROFILE` | built in | JSON file with cut and caption settings |
| `--rounds ROUNDS` | `3` | Most attempts to repair a plan that fails the checks |
<!-- /options -->

1. Run it with `--stills-only`.
2. Look at `out/approval.html`.
3. Write `"status": "approved"` into `out/stills_approval.json`.
4. Run the same command without `--stills-only`. As long as the approval is pending, it stops with exit code 2.

Changing the clip, its start, its end or its size needs new pictures. Speech needs extra parts, and `eyecanndy doctor` shows the command for them. The first run then downloads a speech model and a model that cuts out the person. Footage without speech needs neither: use `--broll`.

**Correct a word.** Names are often heard wrong. `out/raw_words.json` lists every word with its times. Change the text of a word there, save the file and pass it back. Nothing is recognised again, and the person is not cut out again:

```bash
eyecanndy autoedit clip.mp4 out --format story --language en --words out/raw_words.json --stills-only
```

Without `--words`, a run stops when that file holds your corrections, so that they are not lost.

The folder `out` must be new, empty, or from an earlier run. A folder with files of your own that the edit would replace, such as `cut.mp4` or `captions.srt`, is refused.

**Subtitle files.** `out/captions.srt` and `out/captions.vtt` hold what is said, timed for the finished video: at most two lines of 42 letters, for YouTube, a web player or a video editor.

The presets: `ad_pro`, `fast`, `glow`, `kinetic`, `luxe`, `news`, `podcast_16x9`, `realtor_3d`, `ring`, `story`, `tutorial`, `vox_collage`.

A finished build passes 12 checks: `plan_valid`, `frames_match`, `sync_ok`, `inside_safe`, `face_clear`, `text_readable`, `uncluttered`, `no_black_edges`, `no_black_or_freeze`, `no_flash_hazard`, `loudness_in_band` and `speech_dominant`. `SKIPPED` means that a check does not apply, `NOT_RUN` that it could not be measured, which counts as not passed. `face_clear` is about the person who speaks. The faces of other people are measured with the face finder (`eyecanndy fetch-faces`); without it a warning says that they were not.

### `eyecanndy inbox`

Edits every new recording in a folder once and writes `NAME_edit.mp4` next to it. When a check fails, the name is `NAME_edit_FAILED-GATES.mp4`. Here nobody approves pictures first, so watch the results.

<!-- options: inbox -->
| Argument | Default | Meaning |
|---|---|---|
| `FOLDER` | required | Folder with recordings (.mp4, .mov, .mkv, .m4v, .webm); folders inside it are not read |
| `--niche creator\|educator\|marketer\|podcaster\|product\|realtor` |  | Use the first preset for a kind of work (default creator) |
| `--format FORMAT` |  | Preset for every recording; wins over --niche |
| `--music MUSIC` |  | 'synth', 'none' or an audio file you may use (default none) |
| `--transition TRANSITION` |  | At cuts; without it the preset decides |
| `--size SIZE` |  | WIDTHxHEIGHT; default: the size of the preset, 1080x1920 for most |
| `--broll` |  | Footage without speech: no speech recognition, no person cut-out |
| `--allow-silent` |  | Accept videos without any sound |
| `--language LANGUAGE` |  | Language that is spoken, for example tr or en; without it the language is detected |
| `--whisper MODEL` |  | Speech model, for example small or large-v3-turbo; default: your saved setting |
| `--retry` |  | Try the recordings again that failed before, or whose edit failed a check |
| `--watch SECONDS` |  | Keep running and look for new recordings every SECONDS (at least 5) |
<!-- /options -->

### `eyecanndy autocut`

Removes pauses and repeated takes, using the times of the words. `cut_plan.json` lists what was removed and why.

```bash
eyecanndy autocut words.json --out cut --video clip.mp4
```

<!-- options: autocut -->
| Argument | Default | Meaning |
|---|---|---|
| `WORDS.json` | required | A list of words, each with "w" (text), "t0" (start) and "t1" (end) in seconds |
| `--out DIR` | required | Folder for cut_plan.json, words.json and cut.mp4 |
| `--video CLIP` |  | The clip to cut |
| `--duration SECONDS` |  | Length of the clip, when you only want the plan |
| `--profile FILE` |  | JSON file with other values, for example {"max_gap_s": 0.6} |
| `--plan-only` |  | Write the plan and leave the clip as it is |
| `--keep-words` |  | Remove no words, cut only pauses |
<!-- /options -->

`words.json` is a list like `[{"w": "Hello", "t0": 0.2, "t1": 0.5}]`. The profile knows `max_gap_s` 0.6, `target_gap_s` 0.3, `lead_pad_s` 0.08, `tail_pad_s` 0.2, `split_gap_s` 0.5 and `remove_words` true.

## Plan and render by hand

### `eyecanndy plan`

Writes the plan of the graphics from the times of the words. The notes say which lines of the brief the preset does not show.

```bash
eyecanndy plan words.json plan.json --duration 6 --yon brief.md
```

<!-- options: plan -->
| Argument | Default | Meaning |
|---|---|---|
| `WORDS.json` | required | A list of words, each with "w" (text), "t0" (start) and "t1" (end) in seconds; an empty list for a clip without speech |
| `PLAN.json` | required | File to write the plan to |
| `--format PRESET` |  | Preset, one of: ad_pro, fast, glow, kinetic, luxe, news, podcast_16x9, realtor_3d, ring, story, tutorial, vox_collage (default: the one in the brief, otherwise story) |
| `--size WxH` |  | Frame size (default 1920x1080 for podcast_16x9, 1080x1920 for every other preset) |
| `--fps N` | `30.0` | Frames per second, 1 to 120 |
| `--duration SECONDS` | required | Length of the clip; no word may end after it |
| `--yon BRIEF.md` |  | Brief with lines such as "Headline: ..." or "Price: ..." |
<!-- /options -->

A plan is a JSON file with `duration`, `fps`, `size` and a list of `elements`. Each has an `id`, a `type`, a start `t_in`, an end `t_out`, a `layer` (`back` is behind the person, `front` before) and its own values. The quickest way to learn the format is to change a plan that this command wrote. `build` names every value it does not accept.

### `eyecanndy stills`

<!-- options: stills -->
| Argument | Default | Meaning |
|---|---|---|
| `WORK` | required | Folder with the prepared clip, for example OUT/work from autoedit |
| `PLAN` | required | Plan to draw, for example OUT/plan_r0.json |
| `OUT` | required | Folder for the pictures, or a .png file for a single time |
| `--times TIMES` | `0.2` | Seconds in the clip, separated by commas |
<!-- /options -->

A still shows the frame that goes into the video. A note says when text is cut off or panels cover each other.

### `eyecanndy build`

```bash
eyecanndy build out/work out/plan_r0.json out/final.mp4 --require-approval out/stills_approval.json
```

<!-- options: build -->
| Argument | Default | Meaning |
|---|---|---|
| `WORK` | required | Folder with the prepared clip, for example OUT/work from autoedit |
| `PLAN` | required | Plan to build, for example OUT/plan_r0.json |
| `OUT` | required | Video to write, ending in .mp4 (.mov, .m4v and .mkv also work) |
| `--require-approval FILE` |  | Build only when this stills_approval.json approves the plan; one next to the plan is always checked |
| `--allow-silent` |  | Accept a video without any sound; the loudness check is then skipped |
<!-- /options -->

`reasons` says which check failed, where and what to change. `out/work/build_receipt.json` holds every measurement.

## Review and hand over

### `eyecanndy review page`

Writes `review.html` into the output folder: the video, and next to it notes with a time. Press N for a note, comma and full stop to step one picture.

<!-- options: review page -->
| Argument | Default | Meaning |
|---|---|---|
| `DIR` | required | The output folder of the edit |
| `--video NAME` |  | The video to show (default: the newest of out_rN.mp4, out_final.mp4 and final.mp4) |
| `--plan NAME` |  | The plan that names what is on screen (default: the one the video was built from, else the newest) |
<!-- /options -->

### `eyecanndy review notes`

Prints each saved note with what was on screen at that time.

<!-- options: review notes -->
| Argument | Default | Meaning |
|---|---|---|
| `NOTES` | required | The notes.json that the page saved |
| `--plan PLAN` | required | The plan of the video, for example DIR/plan_r0.json |
<!-- /options -->

### `eyecanndy resolve`

Exports a finished edit as layers with sound and timeline files. [What is in the folder](INTEGRATION.md#continue-in-a-video-editor).

<!-- options: resolve -->
| Argument | Default | Meaning |
|---|---|---|
| `RUN` | required | The output folder of eyecanndy autoedit, with a finished video in it |
| `--out DIR` |  | Folder for the export (default RUN/resolve) |
| `--install` |  | Also put the setup script into the menu of DaVinci Resolve |
<!-- /options -->

### `eyecanndy resolve deliver`

Takes the file you rendered in Resolve, brings it to -14 LUFS as H.264 and checks it. Give the size of the edit with `--size`, for example `--size 1920x1080`; without it, 1080x1920 is expected.

<!-- options: resolve deliver -->
| Argument | Default | Meaning |
|---|---|---|
| `RENDER` | required | The video that Resolve rendered |
| `FINAL` | required | The .mp4 file to write; a report goes beside it as .deliver.json |
| `--size WxH` | `1080x1920` | The size the video must have; it is checked, not changed |
<!-- /options -->

### `eyecanndy studio library`

Writes a page with all presets and techniques that works without a network.

<!-- options: studio library -->
| Argument | Default | Meaning |
|---|---|---|
| `DIR` | required | Folder for the page; open index.html in it |
<!-- /options -->

### `eyecanndy studio build`

The same page for one clip, with pictures from it. Choose there and save `picks.json`.

<!-- options: studio build -->
| Argument | Default | Meaning |
|---|---|---|
| `CLIP` | required | The recording |
| `DIR` |  | Folder for the page (default: a .studio_ folder beside the clip) |
<!-- /options -->

### `eyecanndy studio run`

Runs the saved choices.

<!-- options: studio run -->
| Argument | Default | Meaning |
|---|---|---|
| `PICKS` | required | The picks.json saved from the page |
| `CLIP` |  | The recording (default: the clip the page was made for) |
| `--out DIR` |  | Folder for the results (default: studio_PRESET beside picks.json) |
| `--full` |  | Make the whole video at once, without still pictures to approve first |
| `--yon BRIEF` |  | A brief that replaces the brief and widgets of picks.json |
| `--broll` |  | Footage without speech: no speech recognition, no person cut-out |
| `--allow-silent` |  | Accept a video without any sound |
<!-- /options -->

### `eyecanndy analyze run`

Starts [rea-video](https://github.com/JuneYaooo/rea-video), a separate program that you install yourself, and maps its breakdown of a video onto the atlas.

<!-- options: analyze run -->
| Argument | Default | Meaning |
|---|---|---|
| `CLIP` | required | The video to break down |
| `DIR` | required | Folder for the breakdown |
| `--bin BIN` |  | Path of the rea-video program when it is not on PATH |
| `--timeout TIMEOUT` | `180.0` | Seconds before rea-video is stopped |
| `--write-drafts` |  | Also save the drafts yon_draft.md and picks_draft.json in DIR |
<!-- /options -->

### `eyecanndy analyze parse`

The same for a breakdown that you already have. `analyze` writes a readable `VIDEO.md` next to it; without that file add `--allow-missing-videomd`. The breakdown is a JSON file with `"schema": "rea_video.breakdown.v1"` and three parts, all times in seconds:

| Part | Must have | May have |
|---|---|---|
| `source` | `duration`, `fps`, `width`, `height` | `rotation`; `sha256_head` (of the first 64 MB), needed for `--video`, and `sha256`, needed too when the video is larger than that |
| `summary` | an object, it can be empty | |
| `shots`, a list | `start`, `end`, `duration` | `transition_in`, `base.label`, `aspects.camera.result.move` |

The clip itself is only opened when you name it with `--video`.

<!-- options: analyze parse -->
| Argument | Default | Meaning |
|---|---|---|
| `BREAKDOWN` | required | A breakdown.json, or the folder that holds it |
| `--video CLIP` |  | The video the breakdown was made from; checks that it is the same file |
| `--allow-missing-videomd` |  | Accept a breakdown without its VIDEO.md |
| `--write-drafts DIR` |  | Save the drafts yon_draft.md and picks_draft.json in this folder |
<!-- /options -->

## Set up

From a clone of the repository, `bash scripts/install.sh` installs the program with everything it needs into `~/.eyecanndy`: Python packages, Playwright with its browser and the face finder. FFmpeg and Node.js have to be there. `--ml` adds speech recognition and person cut-outs, `--link-skills` the agent skills. Set `EYECANNDY_HOME` to use another folder. Exit code 0 when everything works, 1 when a part is missing (it is named with the command that adds it) and 2 when nothing was installed.

### `eyecanndy doctor`

Shows what works on this computer and the command for each missing part. Exit code 0 when videos can be checked.

<!-- options: doctor -->
| Argument | Default | Meaning |
|---|---|---|
| `--json` |  | Print every detail as JSON (the default when the output is not a terminal) |
| `--write` |  | Save the settings that fit this machine to ~/.eyecanndy/local.json |
<!-- /options -->

### `eyecanndy fetch-faces`

Downloads the face finder (0.2 MB) and compares its checksum. With it, graphics stay clear of faces. It has no options.

### `eyecanndy skills list`

<!-- options: skills list -->
| Argument | Default | Meaning |
|---|---|---|
| `--json` |  | Accepted for compatibility (JSON output is always emitted) |
<!-- /options -->

### `eyecanndy skills path`

<!-- options: skills path -->
| Argument | Default | Meaning |
|---|---|---|
| `NAME` |  | One skill (default: the folder of all of them) |
<!-- /options -->

### `eyecanndy skills install`

Puts the four skills where Claude Code, Codex or another agent looks for them.

```bash
eyecanndy skills install --target claude
```

<!-- options: skills install -->
| Argument | Default | Meaning |
|---|---|---|
| `--target TARGET` | required | agents \| claude \| codex \| antigravity \| all \| a path such as ./skills |
| `--copy` |  | Copy the files instead of linking to them |
| `--force` |  | Replace a foreign link; with --copy also a file or folder that stands there |
| `--dry-run` |  | Check and show what would be done without writing anything |
| `--skill SKILL` |  | Only this skill (can be given several times) |
<!-- /options -->

### `eyecanndy skills uninstall`

Takes links and unchanged copies away again. A copy that you changed stays.

<!-- options: skills uninstall -->
| Argument | Default | Meaning |
|---|---|---|
| `--target TARGET` | `all` | agents \| claude \| codex \| antigravity \| all \| a path such as ./skills |
| `--dry-run` |  | Show what would be removed without removing anything |
| `--skill SKILL` |  | Only this skill (can be given several times) |
<!-- /options -->

## The brief file

`--yon` takes a text file with one `Key: value` per line. English and Turkish keys work. Lines that start with `#` are ignored, and a line with a colon that was not understood is named in a warning. Lines without a colon are your own notes.

Price, size and rooms of a home are shown only when they stand here. `autoedit` names the ones it heard in the recording, but it cannot know whether they belong to this home.

| Purpose | Keys | Example |
|---|---|---|
| Look | `Format`, `Transition`, `Widgets`, `Music`, `Language` | `Format: story` |
| Person | `Speaker`, `Role` | `Speaker: Ada Yilmaz` |
| Text | `Headline`, `CTA`, `Agent`, `Phone` | `Headline: Three mistakes` |
| Numbers | `Target`, `Price`, `Area`, `Rooms`, `Location`, `Floor`, `Features` | `Target: $48,500` |
| Own cards | `Cards` | `Cards: Price = $5 [Reduced] \| Lot = 500 m²` |
| Names at a time | `Callouts` | `Callouts: 0.4=Exterior; 2.5=Kitchen` |
| Widgets of `ad_pro` | `Search`, `Clock`, `Chart`, `Chat`, `Comments` | `Chart: Orders \| Jan=120 \| Feb=240` |

Nothing is added that is neither in the brief nor said in the clip.

## Python

```python
from pathlib import Path

from eyecanndy import atlas_bridge, effects, realtor
from eyecanndy.flash_screen import scan_video
from eyecanndy.parity import compare_videos
from eyecanndy.qc import audit_video

report = audit_video(Path("final.mp4"), allow=[(0, 1.5)])
print(report["status"], report["details"])

print(scan_video("final.mp4")["verdict"])
print(atlas_bridge.search("whip", has_ffmpeg=True, limit=5))
print(effects.apply_effect("vignette", Path("clip.mp4"), Path("out.mp4"))["exit_code"])
```

What a user can get wrong raises `eyecanndy.errors.UserError` with the same sentence that the command prints. Other names inside the package can change between versions.
