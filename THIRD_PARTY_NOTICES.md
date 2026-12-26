# Third-party notices

The code of Eyecanndy Studio is under the MIT License ([LICENSE](LICENSE)). This page names everything that comes from someone else.

## Shipped with the package

| What | Files | License |
|---|---|---|
| Poppins | `eyecanndy/fonts/Poppins-*.ttf` | SIL Open Font License 1.1, text in `eyecanndy/fonts/OFL-Poppins.txt` |
| Playfair Display | `eyecanndy/fonts/PlayfairDisplay-Italic.ttf` | SIL Open Font License 1.1, text in `eyecanndy/fonts/OFL-PlayfairDisplay.txt` |

## Sources of the technique atlas

The explanations, the shooting and editing notes and the FFmpeg commands in `atlas/techniques.json` were written for this project. The names of the techniques, the links and the titles of the example films come from public pages. No text, picture or clip was copied from them.

| Source | Links |
|---|---|
| [eyecannndy.com](https://eyecannndy.com), "Eyecandy - Visual Technique Library" | 253 |
| [genery.io](https://genery.io/effects) | 91 |
| [Wikipedia](https://en.wikipedia.org), title and link only | 47 |
| Wellcome Collection, Cooper Hewitt, The Metropolitan Museum of Art, Smithsonian American Art Museum, Art Institute of Chicago: catalogue data of public-domain and CC0 works | 17 |
| instagram.com, one reel | 3 |
| [film-grab.com](https://film-grab.com) | 1 |

Eyecanndy Studio is an independent project. It is not affiliated with, approved by or paid by any of these sites. The MIT License covers what was written here. The names, titles and linked pages belong to their owners and keep their own terms. [atlas/README.md](atlas/README.md) says how the atlas was made and what was checked.

## Fetched only when you ask for it

Nothing in this table is part of the package.

| What | When | License |
|---|---|---|
| YuNet face finder (`face_detection_yunet_2023mar.onnx`, 0.2 MB, OpenCV Zoo) | `eyecanndy fetch-faces` or `scripts/install.sh`. The file is compared with a fixed SHA-256 checksum | MIT |
| Playwright 1.63.0 and Chromium | `scripts/install.sh` | Apache-2.0; Chromium: BSD and others |
| faster-whisper, rembg, onnxruntime | `scripts/install.sh --ml` or the `[ml]` extra | MIT |
| Weights for Whisper and U²-Net | The first run of `autoedit` with speech; the two libraries above download them | MIT; Apache-2.0 |

You install these yourself: FFmpeg (LGPL or GPL, depending on the build), Node.js (MIT) and, only for `eyecanndy analyze run`, [rea-video](https://github.com/JuneYaooo/rea-video) (Apache-2.0).

## Ideas

No code was taken from these projects, but they showed the way. Thank you.

| Project | What it inspired |
|---|---|
| [hyperframes](https://github.com/heygen-com/hyperframes) (Apache-2.0) | The list of the areas that TikTok, Reels and Shorts keep free, used as numbers in `eyecanndy/safe_zones.py` |
| [reanimate](https://github.com/NiazMorshed2007/reanimate) (MIT) | Comparing two renders frame by frame, `eyecanndy compare` |
| [rea-games](https://github.com/erkamyaman/rea-games) (MIT) | Rendering the same plan twice and expecting the same frames |
| [claude-real-video](https://github.com/HUANGCHIHHUNGLeo/claude-real-video) (MIT) | Picking frames where the scene changes |
| [video-remake-kit](https://github.com/TheEvanX/video-remake-kit) (MIT) | Treating a breakdown as evidence and not as a finished plan |
