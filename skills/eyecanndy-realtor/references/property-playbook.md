# Real-Estate Edit Playbook (`eyecanndy-realtor`)

Detailed schema, layout invariants, and bilingual EN/TR directives for `eyecanndy realtor` and the `realtor_3d` compositor preset.

## 1. Bilingual `listing.md` Directive Keys

`atlas_bridge.parse_direction` accepts both English and Turkish keys (case-insensitive, Turkish dotted/dotless `İ`/`ı` normalized):

| Purpose | Accepted Keys | Example | Visual Target |
|---|---|---|---|
| Preset | `Format`, `Biçim`, `Template` | `Format: realtor_3d` | Spatial 3D showcase |
| Title | `Headline`, `Başlık` | `Headline: Bosphorus Duplex` | `ribbon3d` + opening `text3d` ring |
| Price | `Price`, `Fiyat` | `Price: $420,000` | `orbit_cards` card (`Listing`) |
| Area | `Area`, `Metrekare`, `m2`, `Alan`, `sqft` | `Area: 145 m²` | `orbit_cards` card (`Space`) |
| Layout | `Rooms`, `Oda`, `Layout`, `Plan` | `Rooms: 3+1` | `orbit_cards` card (`Plan`) |
| Location | `Location`, `Konum`, `District`, `Semt`, `İlçe` | `Location: Urla` | `orbit_cards` card (`District`) |
| Floor | `Floor`, `Kat` | `Floor: 4th Floor` | `orbit_cards` card (`Level`) |
| Features | `Features`, `Özellikler`, `Highlights` | `Features: Smart Home, Sea View` | Additional `orbit_cards` badges |
| Custom Cards | `Cards`, `Kartlar` | `Cards: Lot: 500 m² [Land] \| Price: 18M TL [Ask]` | Replaces auto-built `orbit_cards` (max 4) |
| Room Callouts | `Callouts`, `Odalar`, `Rooms Timeline` | `Callouts: 0.3=Exterior, 2.5=Living Room, 5.0=Terrace` | Top safe-band timed `pill` sequence |
| Closing CTA | `CTA`, `İletişim`, `Agent`, `Danışman`, `Phone`, `Telefon` | `CTA: Book Viewing`, `Phone: +90 555 000 0000` | Closing `cta_pill` in final 1.6s |
| Cut Transition | `Transition`, `Geçiş` | `Transition: whip` (`whip`, `wipe`, `fade`, `zoom_blur`) | Between stitched room cuts |
| Audio Bed | `Music`, `Müzik` | `Music: synth` or `music/ambient.mp3` | EBU R128 `-14 LUFS` bed |

## 2. How Multi-Clip `eyecanndy realtor assemble` Works

1. Normalizes all input room clips (`scale=...:force_original_aspect_ratio=increase,crop=W:H,fps=FPS,setsar=1,format=yuv420p`) so mixed phone orientations stitch cleanly without black pillarboxes.
2. Trims each clip to `--clip-dur` (default `2.5s`, `0` keeps full duration) and connects cuts via `xfade` (`whip` -> `slideleft`, `wipe` -> `wipeleft`, `fade` -> `fade`, `cut` -> hard `concat`). Transition duration automatically scales down cleanly if short clips are supplied.
3. Derives clean room names from filenames (`01_exterior.mp4` -> `Exterior`, `02_living_room.mp4` -> `Living Room`) unless `Callouts:` is already written in `listing.md`.
4. Writes `tour_manifest.json` alongside the output MP4 and merges auto-derived `Callouts:` into `yon_resolved.md` when `--studio-out` is specified.
5. Uses `--broll` automatically inside `--studio-out` so architectural B-roll clips never fail on missing `faster-whisper` or missing person matte frames.

## 3. Quality, Safe Zone & Ethical Guardrails

- **Max 4 concurrent graphics (`uncluttered`):** `_realtor_3d` sequences opening `t3d_ring` -> `orb0` (`orbit_cards`) and renders one `pill` at a time (`room_*`, then `cta_pill`) so concurrent elements never exceed `4`.
- **Safe zones (`inside_safe`):** For `9:16` reels (`1080x1920`), safe margins protect the top 14% and bottom 20% platform UI overlays; keep `Headline` under ~36 chars and `Callouts` labels concise (`<= 28` chars recommended).
- **Audio:** Speaking tours keep voice `>= +6.0 LU` over bed/SFX; silent B-roll tours with `--music synth` normalize to `-14.0 LUFS` target within the `-16.0` to `-12.0 LUFS` acceptance band and `<= -1.0 dBTP`. Pass `--allow-silent` when inspecting intentionally silent raw exports with `eyecanndy qc`.
- **Flash screening scope:** Automated QC checks SDR ITU-R BT.1702-3 / WCAG 2.2 SC 2.3.1 luminance and saturated-red flash thresholds only; this does not certify broader web/document WCAG compliance or replace Harding FPA review.
- **No false claims:** Never fabricate property dimensions, energy ratings, yields, or neighborhood claims not present in `listing.md` or spoken narration.
