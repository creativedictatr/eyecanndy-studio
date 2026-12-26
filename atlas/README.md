# The technique atlas

`techniques.json` describes 227 film and video techniques: what each one is, how to shoot it, how to do it in the edit and where to see an example. Eyecanndy Studio reads it for its `atlas` and `effect` commands. It is plain JSON, so any other program can read it too. The texts are in English.

| Family | Entries |
|---|---|
| VFX/compositing | 40 |
| composition | 36 |
| edit/transition | 34 |
| camera move | 33 |
| grade/texture | 23 |
| practical/in-camera | 23 |
| lens/optics | 21 |
| speed/time | 17 |

83 entries have an FFmpeg command that you can run, 160 describe a version for a web page and 64 carry a note on a risk.

## On the command line

```bash
eyecanndy atlas search whip
eyecanndy atlas show crash-zoom
eyecanndy atlas plan "a whip pan into a match cut, then a speed ramp"
```

`search` puts entries with a matching name first, then entries whose description matches. `show` prints one entry in full. `plan` finds the names of techniques in a sentence, in the order you wrote them, and adds the usual techniques of the preset after them. For each one it says whether it comes from the sentence or from the preset.

| Sentence | Techniques found |
|---|---|
| a whip pan into a match cut, then a speed ramp | whip-pan, match-cut, speed-ramp |
| push in on her face with a dolly zoom, freeze, and drop the title | dolly, dolly-zoom, freeze-frame, title-card |
| make it look like found VHS tape and crash zoom on the reveal | vintage-found-footage, crash-zoom |
| slow motion replay of the kickflip, then freeze | slow-motion, freeze-frame |
| fixed cam on the car, then a shadow box | rig-mount, static-shot, inset-frame, diorama |

The last sentence shows names that mean two things. A "fixed cam" is bolted to a moving object (rig-mount) or does not move at all (static-shot). A "shadow box" is a small picture inside the frame (inset-frame) or a layered model (diorama). "Locked-on" is locked-on or rig-mount. `plan` lists both and says so. Keep the one you mean.

`plan` knows names, not stories. If it finds none in your sentence, it says so and shows only the usual techniques of the preset.

## In Python

```python
from eyecanndy.atlas_bridge import search, technique_by_id

technique_by_id("crash-zoom")["how_to_edit"]
[t["id"] for t in search("whip", limit=3)]
```

Without the package, load the file as JSON. It is a list of 227 objects and about 370 KB long. If that is too much for a language model, give it `id`, `name`, `aliases` and `family` of all entries first, and then the full entries that it picks.

## Fields

| Field | What it holds |
|---|---|
| `id` | A short fixed name. The commands use it |
| `name`, `aliases` | The usual name and other names for it. A note in brackets says who uses a name in that sense |
| `family` | One of the eight families above |
| `kind` | `technique`, `style` (a look) or `subject` (a format such as an interview) |
| `definition` | What it is, in fewer than 50 words |
| `how_to_shoot`, `how_to_edit` | How to do it with the camera and in the edit. The numbers are starting points |
| `ffmpeg` | One FFmpeg command, or `null`. `in.mp4` is your clip, `b.mp4` a second clip and `out.mp4` the result |
| `web_mechanism`, `web_null_reason` | How a web page can do something similar, or why there is no such version. One of the two is always `null` |
| `kinetik_effect` | The nearest effect of Kinetik, a sister project for moving web pages, or `null` |
| `prompt_hint` | One line for an image or video model |
| `short_form_role`, `short_form_reason` | Where it usually sits in a short vertical video (`hook`, `transition`, `payoff`, `loop` or `none`) and why. "(inferred)" marks an editing judgement, not a measurement |
| `risk_notes` | Warnings for the audience (flashing light, motion sickness) and for the crew (falls, vehicles, drones, water, fire). Read them before you shoot and before you publish |
| `sources` | Links to pages about the technique |

Each source has a `site`, a `url`, a `label` (the name used on that page) and `example_titles` (up to three works that the page names). A `note` says how little was taken from a page, for example "title and link only".

Ten entries also link to an older picture that already shows the idea, for example Muybridge's studies of movement under `bullet-time`. These sources have the label "historical root" and add `licence` and `root_scenario`, which says what the picture shows. `maker` and `date` are `null` where the archive names none. The museums and archives that hold them mark them as CC0 or public domain.

## How it was made

The names, the links and the titles of the examples come from the pages listed under `sources`. The explanations were written for this atlas in its own words. No text, picture or clip was copied from those pages. They stay where they are, one click away.

| Source | Links | Entries |
|---|---|---|
| eyecannndy.com ("Eyecandy - Visual Technique Library") | 253 | 178 |
| genery.io | 91 | 91 |
| Wikipedia (title and link only) | 47 | 43 |
| Museums and archives: Wellcome Collection, Cooper Hewitt, The Metropolitan Museum of Art, Smithsonian American Art Museum, Art Institute of Chicago | 17 | 10 |
| instagram.com (one reel) | 3 | 3 |
| film-grab.com | 1 | 1 |
| All | 412 | 227 |

## What was checked, and what was not

Checked:

- Every entry is complete and has at least one link. No two entries share a name, unless a note in brackets tells them apart.
- When the atlas was written, a script compared its texts with the pages of eyecannndy.com and genery.io and with the Wikipedia articles they link to. No run of eight words was the same. Small corrections made later were not compared again.
- Every FFmpeg command ran on generated test pictures. That shows that the command works, not that it suits your footage, so try it on a short clip first. An older FFmpeg may lack a filter that a command needs.

Not checked:

- The numbers for lenses, shutter, light and timing are common practice. They were not measured.
- The role in a short video is an editing judgement. There are no audience figures behind it.
- The ideas for web pages and the prompt hints were not tried out.
- The titles after "Seen in" are taken from the linked page. The works themselves were not watched to confirm them.
- Pages can move or change after they were linked.

## Found a mistake?

Open an issue at <https://github.com/creativedictatr/eyecanndy-studio/issues> with the `id` of the entry, the field, what is wrong and, if you have one, a link that shows it. Please do not edit `techniques.json` by hand: it is generated, and the next version would overwrite your change.

## An independent project

Eyecanndy Studio is an independent project. It is not affiliated with, approved by or paid by any site, museum, film maker or brand named here. That includes eyecannndy.com, whose name is similar, genery.io, film-grab.com, Wikipedia and Instagram. Names and titles belong to their owners and only say where a technique can be seen. The atlas comes under the MIT licence of Eyecanndy Studio. The linked pages keep their own terms.
