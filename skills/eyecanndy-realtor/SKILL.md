---
name: eyecanndy-realtor
description: "Make a property tour from room clips: joins them with transitions and music, and can add price, area, rooms and contact as graphics from a listing file in English or Turkish. Use for homes, holiday lets, hotels and other places that are shown room by room. Do not use for a person who talks to the camera about other topics (eyecanndy-studio), for a single effect (eyecanndy-effects), for web pages, or to make up prices and sizes. Turkish cues: emlak videosu, emlakçı editi, daire tanıtımı, villa tanıtımı, konut turu, otel odası videosu, gayrimenkul."
---

# Property tours

The tour needs FFmpeg only, the graphics also Node.js with Chromium. `eyecanndy doctor` shows what is missing. If the command `eyecanndy` itself is missing: `pipx install git+https://github.com/creativedictatr/eyecanndy-studio.git`.

## Steps

1. **Get the facts.** `eyecanndy realtor init listing.md` writes a template. Fill in only what the user has confirmed: price, area, rooms, location, contact. Leave out what is not known. [references/property-playbook.md](references/property-playbook.md) has every key and what fits into how many seconds.

2. **Name the clips** by room and in order. `02_living_room.mp4` is shown as "Living Room".

3. **Join them.** Look at the tour before you go on.

   ```bash
   eyecanndy realtor assemble 01_exterior.mp4 02_living_room.mp4 03_terrace.mp4 --out tour.mp4 --yon listing.md --music synth --qc
   ```

   This video does not show the text of the listing. The sound of the clips is not used.

4. **Add the graphics.** The same command with a folder makes still pictures first:

   ```bash
   eyecanndy realtor assemble 01_exterior.mp4 02_living_room.mp4 03_terrace.mp4 --out tour.mp4 --yon listing.md --music synth --studio-out ./realtor_out
   ```

5. **Get the approval.** Look at `./realtor_out/stills_sheet.png` yourself first and fix what is wrong. Compare every number with the listing. Then show it to the user and wait for a clear yes. Only after that yes set `"status": "approved"` in `./realtor_out/stills_approval.json`. Never approve on your own.

6. **Render.**

   ```bash
   eyecanndy build ./realtor_out/work ./realtor_out/plan_r0.json ./realtor_out/final.mp4 --require-approval ./realtor_out/stills_approval.json
   ```

7. **Report** every entry in `warnings`. They name facts that found no room, HDR clips that were converted and lines that were not understood. Look yourself whether a wide clip lost something important at its sides.

## Limits

- A wide clip loses its sides in an upright tour. `--size 1920x1080` keeps them.
- Below 720x1280 the facts can come as a plain list and not as cards.
- A filled-in listing needs about 12 seconds. In a shorter tour some facts are left out, and a warning names them.
- One clip in which an agent speaks: `eyecanndy autoedit agent.mp4 ./realtor_out --format realtor_3d --yon listing.md --stills-only`, then from step 5.
- Use only music that the user may use. Never write a price, a size, a yield or a claim about the area that nobody confirmed.
