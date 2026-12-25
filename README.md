# Eyecanndy Studio

[![CI](https://github.com/creativedictatr/eyecanndy-studio/actions/workflows/ci.yml/badge.svg)](https://github.com/creativedictatr/eyecanndy-studio/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

Checks a finished video before you publish it: flashing that can trigger seizures, loudness, missing sound, black and frozen parts. It runs on your computer and uploads nothing. It is a screening aid, not a certificate.

```text
$ eyecanndy qc reel.mp4
reel.mp4: 720x1280, 30 frames per second, 5.0 s
PASS        File             Complete, it can be read to the end.
PASS        Sound            1 sound track, 5.0 s long.
FAIL        Loudness         -21.5 LUFS is quieter than the limit of -16. Raise the sound by about 8 dB and export again.
FAIL        Black or frozen  Black from 2.00 to 2.43 s. Cut this out, or allow it if it is meant: --allow 2-2.43
PASS        Flashing         At most 1 flash in one second, the limit is 3.
Not checked: regular patterns such as stripes, flashing that goes on for more than five seconds, text or faces outside the safe area.
Result: FAIL, exit code 1. Use --json for all numbers.
```

It says what is wrong, where, and what to change. The exit code is 0 when everything passed, 1 when a check failed and 2 when the check could not run, so it also works in a script or in [CI](examples/ci_video_qc.yml).

## Install

You need Python 3.11 or newer and [FFmpeg](https://ffmpeg.org/download.html).

```bash
pipx install git+https://github.com/creativedictatr/eyecanndy-studio.git
eyecanndy doctor
```

`eyecanndy doctor` shows what works on your computer and the command for each missing part. On macOS take `brew install ffmpeg-full` if you can: with the plain `ffmpeg`, HDR clips such as recent iPhones record cannot be edited, and three text effects are missing. To remove it: `eyecanndy skills uninstall` if you had linked the skills, then `pipx uninstall eyecanndy-studio`, and delete the folder `~/.eyecanndy`.

With Claude Code:

```text
/plugin marketplace add creativedictatr/eyecanndy-studio
/plugin install eyecanndy-studio@eyecanndy-studio
```

Then ask in your own words, for example "is final.mp4 ready to upload?".

## What it checks

| Check | Passes when |
|---|---|
| File | it can be read to its end |
| Sound | there is a sound track; one that is shorter or longer than the picture gives a warning |
| Loudness | -16 to -12 LUFS and a peak of at most -1 dBTP; change it with `--lufs-min`, `--lufs-max`, `--max-peak` |
| Black or frozen | no black or still part, except where you allow one with `--allow 0-1.5` |
| Flashing | at most three flashes in any second, with the limits of ITU-R BT.1702-3 (Guideline 1) and WCAG 2.2 (2.3.1) |

It does not check stripes and other regular patterns, flashing that goes on for more than five seconds, HDR video, or whether text and faces are covered. For patterns use [EA IRIS](https://github.com/electronicarts/IRIS). For broadcast, use an analyser that your broadcaster accepts.

## Also inside

| Job | Command | Needs |
|---|---|---|
| Put a ready effect on a clip | `eyecanndy effect apply vignette clip.mp4 out.mp4` | FFmpeg |
| Look up a film technique | `eyecanndy atlas search "crash zoom"` | nothing |
| Join room clips into a property tour | `eyecanndy realtor assemble 01_kitchen.mp4 02_bath.mp4 --out tour.mp4` | FFmpeg; graphics also need Node.js |
| Cut and caption a talking-head clip | `eyecanndy autoedit clip.mp4 out --stills-only` | FFmpeg, Node.js, and two models that are downloaded on first use |
| Hand an edit to another program | `eyecanndy resolve out` writes EDL, FCPXML, OTIO and layers for DaVinci Resolve | FFmpeg |

![Three pictures of a property tour: the headline, the price on a card, and the contact line](docs/images/property-tour.webp)

This tour was made from a clip that [examples/sample_scene.py](examples/sample_scene.py) draws, and a text file with the facts.

With `--stills-only` the editor draws a few stills and waits until you approve them. Every word on the screen comes from your recording or your notes. Captions are also written as SRT and WebVTT files, and a word that was heard wrong can be corrected in a file. For free-hand editing, a video editor is the better tool.

## Documents

[All commands and options](docs/API.md) · [Use it from other tools](docs/INTEGRATION.md) · [Examples](examples/README.md) · [Security](SECURITY.md) · [Contributing](CONTRIBUTING.md) · [Changes](CHANGELOG.md)

## Sources and licence

The code is under the [MIT licence](LICENSE). Fonts and models have their own licences, listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

Many technique names, links and example titles in the atlas come from [eyecannndy.com](https://eyecannndy.com) and [genery.io](https://genery.io). The definitions are our own words. This project is not connected to either site.
