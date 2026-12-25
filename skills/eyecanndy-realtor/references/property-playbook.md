# Real-Estate Edit Playbook (`eyecanndy-realtor`)

What a `listing.md` may say, and what `eyecanndy realtor` and the `realtor_3d` preset make of it.

## 1. The listing

`eyecanndy realtor init listing.md` writes a template. Each line is `Key: value`. English and Turkish keys work, in capitals or not, with or without Turkish letters. Lines that start with `#` are ignored. A line that was not understood has no effect and is named in `warnings`.

| Purpose | Accepted keys | Example | Where it appears |
|---|---|---|---|
| Preset | `Format`, `Biçim`, `Template` | `Format: realtor_3d` | The 3D property look |
| Title | `Headline`, `Başlık` | `Headline: Bosphorus Duplex` | Glass ribbon, and the ring of letters at the start |
| Price | `Price`, `Fiyat` | `Price: $420,000` | Card |
| Area | `Area`, `Metrekare`, `m2`, `Alan`, `sqft` | `Area: 145 m²` | Card |
| Layout | `Rooms`, `Oda`, `Layout`, `Plan` | `Rooms: 3+1` | Card |
| Location | `Location`, `Konum`, `District`, `Semt`, `İlçe` | `Location: Urla` | Card |
| Floor | `Floor`, `Kat` | `Floor: 4th Floor` | Card, when one of the four places is free |
| Features | `Features`, `Özellikler`, `Highlights` | `Features: Smart Home, Sea View` | Cards, when places are free |
| Own cards | `Cards`, `Kartlar` | `Cards: Lot: 500 m² [Land] \| Price: 18M TL [Ask]` | Replace the cards above, at most four |
| Room names | `Callouts`, `Odalar`, `Rooms Timeline` | `Callouts: 0.3=Exterior, 2.5=Living Room, 5.0=Terrace` | One label at a time at the top, from the second given |
| Contact | `CTA`, `İletişim`, `Agent`, `Danışman`, `Phone`, `Telefon` | `CTA: Book Viewing`, `Phone: +90 555 000 0000` | Closing line at the end, in a video of at least 2.2 seconds |
| Transition | `Transition`, `Geçiş` | `Transition: whip` | Between the rooms: `whip`, `wipe`, `fade` or `cut` |
| Music | `Music`, `Müzik` | `Music: synth` or `Music: music/ambient.mp3` | Under the whole video, at -14 LUFS |

**Four cards.** There is room for four facts. They are taken in this order: Price, Area, Rooms, Location, Floor, Features. With the first four filled in, Floor and Features are not shown. To choose other facts, write a `Cards:` line.

**Flags win.** `--transition` and `--music` win over the listing, and the listing wins over the defaults (`whip`, no music).

**Music files.** A relative path is looked up next to the listing first, then in the current folder. `Music: none` means no music.

**Other transitions.** `flash`, `spin`, `zoom_blur` and `mix` are drawn by the graphics step only. The tour itself then has hard cuts.

## 2. What `eyecanndy realtor assemble` does

1. It reads every clip as a player shows it: turned as the camera was held, with square pixels. HDR recordings (HLG or PQ, common on phones) are converted to normal video, and a warning names them.
2. It scales each clip until it fills `--size` and crops the rest at the centre. A landscape clip in a portrait tour loses its left and right side.
3. It uses at most `--clip-dur` seconds of each clip (default 2.5; `0` uses whole clips) and joins them with the transition. Short clips get a shorter transition.
4. It does not use the sound of the clips. Without music the tour is silent, and a warning says so when a clip had sound. Music that is shorter than the tour starts again.
5. It takes room names from the file names (`01_exterior.mp4` becomes `Exterior`, `02_living_room.mp4` becomes `Living Room`) unless the listing has a `Callouts:` line.
6. It writes the tour and `NAME_manifest.json` next to it (`tour.mp4` gives `tour_manifest.json`) with the time of every clip and all warnings. It never overwrites a clip, the music or the listing.

**The text of the listing is drawn only with `--studio-out FOLDER`.** Without it the tour has the clips, the transition and the music, and a warning lists the text that is not shown. With it, a second video with graphics is made in that folder: first pictures and `approval.html`, and with `--full` the video itself. When no music was chosen, this second video gets the built-in music.

After the pictures are approved (`"status": "approved"` in `stills_approval.json`), run the same command with `--full`. Changing a clip or an option after that needs new pictures.

## 3. Quality and honesty

- **Never more than four graphics at once:** the ring of letters, then the cards, and one label at a time at the top.
- **Safe zones:** in 9:16 the upper 14 % and the lower 20 % stay free for the buttons of the apps. Keep the headline under 36 characters and room names under 28.
- **Sound:** speech stays at least 6 LU above the music. The finished video measures between -16 and -12 LUFS with peaks up to -1 dBTP. Pass `--allow-silent` for a video that is meant to be silent.
- **Flashing:** the check covers brightness and red flashes in normal video. It does not replace a certified flash test for broadcast.
- **No invented facts:** write only sizes, prices, energy ratings, yields and claims about the area that the owner confirmed.
