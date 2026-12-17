---
name: eyecanndy-effects
description: "Search, inspect, and execute Eyecanndy Studio's 227-entry audited film-technique atlas across 8 families, 83 runnable FFmpeg recipes, 160 CSS/SVG web mechanisms, 37 Kinetik web transitions, and 59 motion/flash risk warnings. Use when choosing cinematic edits, applying FFmpeg effects or 2-clip transitions with `eyecanndy effect apply`, generating title cards, or mapping film techniques to web motion. Do not use for end-to-end real-estate B-roll tours (use `eyecanndy-realtor`), general non-video coding, or inventing unverified camera telemetry. Turkish cues: sinema efektleri, film teknikleri, kamera efekti ekle, geçiş efekti uygula, eyecanndy efekt."
---

# Eyecanndy Effects Skill

Apply verified film and post-production techniques from Eyecanndy Studio's 227-entry atlas (`atlas/techniques.json`) without inventing ad-hoc FFmpeg flags or unsafe strobes.

## Workflow

1. **Discover before coding (`227` techniques across `8` families)**
   Query the atlas via CLI or inspect `references/catalog.md`:
   ```bash
   eyecanndy atlas search "whip" [--family VFX/compositing] [--role hook|transition|payoff|loop|none] [--ffmpeg]
   eyecanndy atlas show crash-zoom
   eyecanndy effect list [--inputs single|dual|generator]
   ```
   Families: `VFX/compositing` (40), `composition` (36), `edit/transition` (34), `camera move` (33), `grade/texture` (23), `practical/in-camera` (23), `lens/optics` (21), `speed/time` (17).

2. **Execute one of the 83 runnable FFmpeg routes**
   Always inspect the substituted command first with `--dry-run` on real inputs, then run with `--qc`:
   - Single-clip grade/lens/speed/camera route (`71` techniques):
     ```bash
     eyecanndy effect apply vignette clip.mp4 out_vignette.mp4 --qc --allow-silent
     ```
   - Dual-clip transition or composite (`11` techniques: `whip-transition`, `wipe`, `cross-dissolve`, `match-split`, `split-screen`, `screen-in-screen`, `double-exposure`, `masking`, `smash-cut`, `chroma-key`, `creator-cutout-over-broll`):
     ```bash
     eyecanndy effect apply whip-transition clip_a.mp4 out_cut.mp4 --second clip_b.mp4 --offset 1.8 --qc --allow-silent
     ```
     `eyecanndy effect apply` automatically clamps `xfade` offsets shorter than the primary clip length so transitions do not error on short reels.
   - Generator route (`title-card`):
     ```bash
     eyecanndy effect apply title-card out_title.mp4 --text "CHAPTER ONE" --duration 2.5 --qc --allow-silent
     ```

3. **Handle the `144` non-FFmpeg reference entries honestly**
   Only `83` of `227` techniques have automated FFmpeg CLI execution routes; the remaining `144` entries cover physical camera rigging, practical lighting, or editorial composition, alongside `160` web CSS/SVG reference descriptions (`web_mechanism`) and `37` mapped `kinetik_effect` tags. When `ffmpeg` is `null`, `eyecanndy effect apply` returns exit code `2` with `how_to_shoot`, `how_to_edit`, `web_mechanism`, and `kinetik_effect`. Deliver those instructions rather than forcing an inaccurate FFmpeg substitute.

4. **Check safety warnings and run delivery QC**
   Read `risk_notes` (`59` entries flag vestibular motion-sickness triggers, rapid lateral whips, or intense luminance flicker) before stacking intense moves. Always pass `--qc` (or run `eyecanndy qc OUT.mp4`) to screen SDR outputs against ITU-R BT.1702-3 / WCAG 2.2 SC 2.3.1 flash thresholds (`<= 3 flashes/s`), black/freeze frames, and `-16..-12 LUFS` loudness.

## Boundaries

- Never modify `atlas/techniques.json` by hand or overwrite an input clip in place (`--out` overwriting input is blocked).
- Treat atlas `short_form_role` labels (`hook`, `transition`, `payoff`, `loop`) as pacing guidance, not guaranteed view counts.
- See `references/catalog.md` for the full 227-entry index organized by family.
