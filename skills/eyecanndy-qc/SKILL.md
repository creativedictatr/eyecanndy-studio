---
name: eyecanndy-qc
description: "Check a finished video file before it is published or delivered: dangerous flashing, loudness and peaks, missing sound, black or frozen parts, damaged files. Use when someone asks whether a video is ready to upload, why it is too quiet or too loud, whether it flashes too much, to check a folder of renders, or to add a video check to CI. Also right after you rendered a video yourself with any tool. Do not use to edit or repair a video, to judge taste, or as a certificate for broadcast. Turkish cues: video kontrol, yayına hazır mı, ses seviyesi, video çok sessiz, yanıp sönme, epilepsi uyarısı, siyah kare, donan görüntü."
---

# Check a finished video

Needs FFmpeg. `eyecanndy doctor` shows what is missing. If the command `eyecanndy` itself is missing: `pipx install git+https://github.com/creativedictatr/eyecanndy-studio.git`.

```bash
eyecanndy qc VIDEO.mp4 --json
```

Exit code 0: every check passed. 1: a check failed. 2: the check could not run; the message says why.

## Steps

1. Run the command on the final file, not on a preview.
2. Read `gates` for the result of each check and `metrics` for the numbers and times.
3. Tell the user what failed, at which second, and what would fix it. Name the checks that were skipped.
4. Fix it in the tool that made the video, export again, and check the new file.

| Check | Passes when | Usual fix |
|---|---|---|
| `container_valid` | the file can be read to its end | export again |
| `audio_present` | there is a sound track | add the sound; `--allow-silent` only if silence is meant |
| `loudness_in_band` | -16 to -12 LUFS, peak at most -1 dBTP | change the gain by the difference that is printed |
| `no_black_or_freeze` | no black or still part | cut it out; `--allow 0-1.5` if a fade is meant |
| `no_flash_hazard` | at most three flashes in any second | flash more slowly, on a smaller area, or with less contrast |

Broadcast has another loudness target. For -23 LUFS use `--lufs-min -24 --lufs-max -22`.

## Limits to tell the user

- The flash check is a screening aid that uses the published limits. It is not a certificate. For broadcast, use an approved analyser.
- It does not check stripes and other regular patterns, HDR video, or text and faces.
- Never add `--skip-flash`, `--allow` or `--allow-silent` just to get a pass. Use them when the user says that the thing is meant, and say in your answer that you used them.
