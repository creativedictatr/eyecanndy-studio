# Technique atlas

One JSON file, atlas/techniques.json: 227 film and video techniques, merged from eyecannndy.com and genery.io, plus Wikipedia gap titles (link only) and one watched Instagram reel (sources and access status in ../SOURCES.md). Definitions are written for this atlas; the sites' own text, clips and stills stay on the sites, reachable through each entry's links.

## Entry shape

| Field | Meaning |
|---|---|
| id | Stable kebab-case key, the thing a plan refers to |
| name, aliases | Display name and every other name an editor might type (other sites' names included) |
| family | One of: camera move, lens/optics, edit/transition, speed/time, grade/texture, composition, VFX/compositing, practical/in-camera |
| kind | technique, style (a look) or subject (a format such as interview) |
| definition | Under 50 words, own words |
| how_to_shoot / how_to_edit | Capture route and post route (NLE terms) |
| ffmpeg | A one-line ffmpeg route when one exists, else null. in.mp4 is the clip, b.mp4 the second clip, out.mp4 the result. Every route was run on test input; tune the numbers to the footage |
| web_mechanism / web_null_reason | Kinetik-style scroll or pointer version, or null with the reason |
| kinetik_effect | Closest existing Kinetik effect name, or null |
| prompt_hint | One line for an image or video model |
| sources | site, url (page or #anchor), label (the site's name for it), example_titles (where to see it) |
| risk_notes | Photosensitivity and motion-sickness notes; read before any flash, strobe, spin or fast move |
| short_form_role, short_form_reason | Where the technique usually sits in a short vertical video: hook, transition, payoff, loop or none, plus a one-line reason. Every reason is marked (inferred): it is an editing judgement, not a measured retention figure, and no retention number is given anywhere |

Sources labelled "historical root" are open-licence museum or archive records (CC0 or public domain) that show where a technique came from, for example Muybridge's motion studies under bullet-time. They were chosen from kaynak-gorsel/sonuc.json (ACCEPT with an open licence only, at most two per entry) and carry maker, date, licence and the scenario id. They are history, not examples of the modern effect.

## Loading it

```python
import json
atlas = json.load(open("atlas/techniques.json"))
by_id = {e["id"]: e for e in atlas}
names = {}
for e in atlas:
    for n in [e["name"], *e["aliases"]]:
        names.setdefault(n.lower(), e["id"])
```

For an LLM: put the whole file in context (about 227 short records) or, if context is tight, send only id, name, aliases and family first, then fetch the chosen entries in full.

## Turning an editor's sentence into a shot plan

1. Split the sentence into technique phrases and joiners ("into", "then", "with", "on the").
2. Resolve each phrase to an id: exact match on name or alias, then the closest name inside the right family. If two ids fit, prefer the one whose family matches the joiner: "into" points at an edit/transition, "on the reveal" at a camera or lens move.
3. For each id read how_to_shoot, how_to_edit, ffmpeg and risk_notes. Say which steps need capture (cannot be faked in post) and which are post only.
4. Order the steps on the timeline, name the frame where each joins the next, and copy every risk note into the plan.
5. Answer with the ids, so the plan can be checked against the atlas.

Two names carry traps: "fixed cam" and "locked-on" mean opposite things on the two source sites (see rig-mount, locked-on, static-shot), and "shadow box" is either inset-frame or diorama. Ask which one, or say which you assumed.

## Worked example 1: "a whip pan into a match cut, then a speed ramp"

Resolved ids: whip-pan, match-cut, speed-ramp.

| Step | id | Shot plan |
|---|---|---|
| 1 | whip-pan | Shot A ends in a fast pan right. Open the shutter angle (180–270°) so the smear reads; handheld or loose head. Capture only: a smear added in post looks thin. |
| 2 | match-cut | Shot B starts on a shape that matches the end of A (same screen position and size). Cut inside the blurriest frames of the whip, so the whip hides the cut and the match carries the eye. Plan A's last frame and B's first frame together. |
| 3 | speed-ramp | Shoot B at a high frame rate (e.g. 120 fps). In post: normal speed out of the cut, ease into slow motion on the action, ease back. Route: the atlas speed-ramp ffmpeg line (trim, setpts, concat) or a retime curve in the NLE. |

Risk notes carried over: rapid lateral motion is a motion-sickness trigger; avoid chaining several whips.

## Worked example 2: "push in on her face with a dolly zoom, freeze, and drop the title"

Resolved ids: dolly-zoom ("push in … dolly zoom"), freeze-frame ("freeze"), title-card ("drop the title"; if the title should sit inside the picture, diegetic-typography instead).

| Step | id | Shot plan |
|---|---|---|
| 1 | dolly-zoom | Zoom lens on a dolly. Dolly in while zooming out so her face stays the same size and the background seems to fall away behind her (dolly out while zooming in gives the opposite: the background looms closer). Capture; the post fake needs a rotoscoped subject and a separate background plate. |
| 2 | freeze-frame | Hold the last frame of the move for 2 s (atlas ffmpeg: tpad stop_mode=clone). |
| 3 | title-card | Either a full-screen card after the freeze, or the title over the held frame. Hold long enough to read twice. |

Risk notes carried over: the warping perspective is disorienting by design; once per scene.

## Worked example 3: "make it look like found VHS tape and crash zoom on the reveal"

Resolved ids: vintage-found-footage ("found VHS tape" matches the aliases VHS look and found footage), crash-zoom ("crash zoom on the reveal").

| Step | id | Shot plan |
|---|---|---|
| 1 | crash-zoom | Shoot the reveal wide on a zoom lens and punch in fast, or scale 100% → 250% over 3–6 frames in post. Add a whoosh or sound hit. |
| 2 | vintage-found-footage | Treat the whole sequence last: downscale and upscale, chroma shift, tape noise, lower saturation (atlas ffmpeg line), plus a dated timestamp font. Handheld camerawork and natural acting sell it more than the filter does. |

Order matters: zoom first, grade second, so the noise and chroma bleed sit on top of the zoom the way a real tape would record it.

## Worked example 4: a 20-second vertical short built from roles

Brief: a 9:16, 20-second product short (a sneaker), one take per beat, sound-led. Roles are the atlas's own short_form_role; timings are a plan, not a measured optimum.

| Time (s) | Role | Atlas id | What happens | Build |
|---|---|---|---|---|
| 0.0-1.5 | hook | crash-zoom | Wide on the shoe, snap in to the logo on a bass hit | Scale 100% to 250% over 4 frames (crash-zoom ffmpeg route), whoosh on frame 1 |
| 1.5-2.0 | transition | whip-transition | Whip right out of the logo | Last 6 frames of A and first 6 of B blurred in the move direction (whip-transition ffmpeg route) |
| 2.0-6.0 | none | close-up | Laces, sole, stitching in three 1.3 s close-ups | 85-100 mm macro, cuts on the beat |
| 6.0-6.5 | transition | match-cut | Sole turns into a skateboard deck of the same shape | Line both shapes up on the same frame position; hard cut |
| 6.5-12.0 | none | tracking | Skater rides, shoe in frame | Gimbal at shoe height, 24-35 mm |
| 12.0-15.0 | payoff | speed-ramp | Kickflip: 100% to 20% at take-off, back to 100% on landing | Shoot 120 fps; time-remap in Resolve (speed-ramp ffmpeg route for a rough cut) |
| 15.0-17.0 | payoff | freeze-frame | Hold on the landing, title fades in | Freeze the landing frame 2 s (freeze-frame ffmpeg route) |
| 17.0-20.0 | loop | infinite-loop | Last 3 s return to the opening wide of the shoe so the replay starts clean | End on a frame matching frame 1; crossfade 4-8 frames if needed |

Check before export: read risk_notes for every id above (crash-zoom and whip-transition carry a motion-sickness note; space the zooms). Keep text inside the middle 4:5 of the frame so app buttons do not cover it.

## Web versions (Kinetik)

web_mechanism describes the scroll or pointer version for pages built with the Kinetik skill. kinetik_effect names the closest effect that already exists; where it is null and web_mechanism is set, the mechanism is new work (see ../ROAST.md, "five additions"). Entries with web_null_reason should not be imitated on a page. Respect prefers-reduced-motion for every mechanism, and never build flashing (strobe, light-flash, flash-cut).

## Rebuilding and checking

```bash
python3 -I tools/build.py                 # validates fields, writes atlas/techniques.json
python3 -I tools/check_slop.py            # every field names something concrete, no filler words
python3 -I tools/check_overlap.py 8       # no 8-word run shared with a cited page (needs .cache/)
python3 -I tools/check_wiki_overlap.py 8  # same for cited Wikipedia articles (needs .cache/wiki/)
python3 -I tools/check_ffmpeg.py          # runs every ffmpeg route on synthetic input (it proves the route runs, not that the look is right)
```
