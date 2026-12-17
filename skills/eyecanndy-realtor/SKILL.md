---
name: eyecanndy-realtor
description: "Turn multi-room real-estate walkthrough clips or talking-head broker tours into verified 3D spatial reels (`realtor_3d`) with bilingual EN/TR property briefs, frosted helical glass ribbons, data-driven orbiting stat cards, room-by-room callout pills, `-14 LUFS` music/VO balance, and 12 binary QC gates. Use for property tours, listing reels, architecture showcases, or broker walk-through edits. Do not use for non-video landing pages, standalone single-filter FX (use `eyecanndy-effects`), or fabricating unverified prices/dimensions. Turkish cues: emlakçı editi, emlak videosu, daire tanıtımı, konut turu, gayrimenkul kurgusu, villa tanıtımı."
---

# Eyecanndy Realtor Skill (`emlakçı editi`)

Produce clean, verified real-estate (`emlakçı`) vertical or landscape property tours from either multi-room B-roll clips (no ML dependencies required) or talking-head agent footage.

## Workflow

1. **Create and populate a real property brief (`listing.md`)**
   Never guess property price, m² area, room count, or location. Generate a template first:
   ```bash
   eyecanndy realtor init listing.md
   ```
   Fill only owner-verified EN or TR keys (`Headline`, `Price`/`Fiyat`, `Area`/`Metrekare`, `Rooms`/`Oda`, `Location`/`Konum`, `Floor`/`Kat`, `Features`/`Özellikler`, `Callouts`/`Odalar`, `CTA`, `Agent`/`Danışman`, `Phone`/`Telefon`). If keys are omitted, `realtor_3d` uses neutral overview labels instead of inventing fake metrics. See `references/property-playbook.md` for full syntax.

2. **Choose the right execution lane**
   - **Lane A — Multi-room B-roll tour (no Whisper/rembg needed):**
     Normalize clips (`9:16` `1080x1920` default, whip/wipe/fade transitions), derive room labels from clip filenames unless overridden by `Callouts:`, mix `-14 LUFS` audio, and render spatial `realtor_3d` overlays via `--broll`:
     ```bash
     eyecanndy realtor assemble 01_exterior.mp4 02_living_room.mp4 03_terrace.mp4 \
       --out tour_base.mp4 --transition whip --music synth --yon listing.md \
       --studio-out ./realtor_out --qc
     ```
     Pass `--full` only after reviewing `./realtor_out/stills_sheet.png` (or run `eyecanndy build` after approving `stills_approval.json`).
   - **Lane B — Talking-head broker walkthrough (requires `[ml]`):**
     ```bash
     eyecanndy autoedit agent_walkthrough.mp4 ./realtor_out --format realtor_3d --yon listing.md --stills-only
     ```
   - **Lane C — Single B-roll showcase clip (no ML extras needed):**
     ```bash
     eyecanndy autoedit loft_broll.mp4 ./realtor_out --format realtor_3d --broll --yon listing.md --stills-only
     ```

3. **Stills-first inspection before full MP4**
   Open `./realtor_out/approval.html` and `./realtor_out/stills_sheet.png`. Verify:
   - Property numbers (`Price`, `Area`, `Rooms`) inside `orb0` (`orbit_cards`) match `listing.md`.
   - `ribbon3d` headline, room `pill` callouts, and `cta_pill` stay inside safe margins (`inside_safe`).
   - Concurrent graphics stay `<= 4` (`uncluttered`) and avoid covering faces (`face_clear`).
   Set `"status": "approved"` in `./realtor_out/stills_approval.json`, then run `eyecanndy build ./realtor_out/work ./realtor_out/plan_r0.json ./realtor_out/final.mp4`.

4. **Verify delivery gates & optional DaVinci Resolve handoff**
   Confirm `build_receipt.json` reports `status: "OFFLINE_VERIFIED"` (all 12 gates `PASS`, including `-16..-12 LUFS` and SDR ITU-R BT.1702-3 / WCAG 2.2 flash safety). Export NLE layers (`ProRes 4444` alpha + `WAV` stems + `EDL`/`FCPXML`/`OTIO`) with:
   ```bash
   eyecanndy resolve ./realtor_out
   ```

## Boundaries

- Never invent unstated listing prices, square meters, or zoning claims.
- Require owner confirmation before adding any commercial music track; default to `--music synth` or verified licensed audio provided by the user.
- For camera/lens effects inside B-roll prep (for example `stabilize` / `tilt-shift` / `halation`), use `eyecanndy-effects` before stitching.
