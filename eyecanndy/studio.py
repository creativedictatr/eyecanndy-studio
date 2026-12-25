"""The page to choose a preset and look up film techniques, and the edit that starts from the saved choices."""

from __future__ import annotations

import argparse
import hashlib
import json
import shlex
import shutil
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from eyecanndy import atlas_bridge, autoedit, autoplan, core, media, preflight
from eyecanndy.build import _read_json
from eyecanndy.errors import UserError

FORMAT_CARDS = [
    {"id": "ad_pro", "tag": "Ad", "title": "Ad Pro", "summary": "3D title, then the facts of your brief and the amounts you say, one panel at a time"},
    {"id": "realtor_3d", "tag": "Property", "title": "Realtor 3D", "summary": "Glass ribbon, stat cards that circle, 3D text"},
    {"id": "vox_collage", "tag": "Documentary", "title": "Vox Collage", "summary": "Torn paper strips, yellow highlighter, paper texture behind the person"},
    {"id": "podcast_16x9", "tag": "Landscape", "title": "Podcast 16:9", "summary": "Name bar at the bottom, animated bars (they do not follow the sound), pull quote"},
    {"id": "luxe", "tag": "Property", "title": "Luxe", "summary": "Italic serif words behind the head, captions on the chest, pills for spoken lists"},
    {"id": "glow", "tag": "Ad", "title": "Glow", "summary": "Text with a sky-blue glow, silhouette opening, Speaking badge"},
    {"id": "ring", "tag": "3D text", "title": "Word Ring", "summary": "A ring of words that passes behind the head and over the chest"},
    {"id": "kinetic", "tag": "Talking head", "title": "Kinetic", "summary": "Serif and heavy phrases behind the person, calendar for spoken dates"},
    {"id": "fast", "tag": "Talking head", "title": "Fast", "summary": "At most 2 words at a time, quick push-ins on numbers"},
    {"id": "story", "tag": "Talking head", "title": "Story", "summary": "At most 3 words at a time, one keyword every 2.5 s"},
    {"id": "tutorial", "tag": "Teaching", "title": "Tutorial", "summary": "Slow, small push-ins that leave time to look"},
    {"id": "news", "tag": "Plain", "title": "News", "summary": "Plain captions at the bottom, no zoom"},
]

SIZES = [
    {"id": "1080x1920", "label": "9:16 vertical (1080x1920)"},
    {"id": "1080x1350", "label": "4:5 portrait (1080x1350)"},
    {"id": "1920x1080", "label": "16:9 landscape (1920x1080)"},
]

# An empty id leaves the choice to the brief, then to the preset. Every other choice wins over the brief.
TRANSITIONS_UI = [
    {"id": "", "label": "From the brief or the preset"},
    {"id": "whip", "label": "Whip pan"},
    {"id": "zoom_blur", "label": "Zoom blur"},
    {"id": "flash", "label": "White flash"},
    {"id": "wipe", "label": "Soft wipe"},
    {"id": "spin", "label": "Camera spin"},
    {"id": "mix", "label": "A mix of these"},
    {"id": "none", "label": "Hard cut"},
]

MUSIC_OPTIONS = [
    {"id": "synth", "label": "Built-in synth music"},
    {"id": "none", "label": "No music"},
    {"id": "custom", "label": "Your own track"},
    {"id": "", "label": "From the brief"},
]

PAGE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src 'self' data: file:">
<title>Eyecanndy Studio</title>
<style>
:root {
  --bg:#0b0e14; --panel:#121722; --field:#090c12; --line:#273247;
  --ink:#f1f5f9; --muted:#94a3b8; --cyan:#38bdf8; --on:#132135; --ok:#34d399;
}
* { box-sizing:border-box; }
[hidden] { display:none !important; }
body { background:var(--bg); color:var(--ink); font:15px/1.55 system-ui,-apple-system,Segoe UI,Roboto,sans-serif; padding:24px; max-width:1360px; margin:0 auto; }
@media (max-width:600px) { body { padding:16px; } }
header { display:flex; flex-wrap:wrap; justify-content:space-between; align-items:flex-end; gap:16px; border-bottom:1px solid var(--line); padding-bottom:18px; }
h1 { margin:0; font-size:26px; }
h2 { font-size:18px; margin:28px 0 12px; }
p { margin:8px 0; overflow-wrap:anywhere; }
.muted { color:var(--muted); font-size:13px; }
button { font:inherit; color:var(--ink); background:var(--panel); border:2px solid var(--line); cursor:pointer; text-align:left; }
button:hover { border-color:#4b6289; }
button[aria-pressed="true"] { border-color:var(--cyan); background:var(--on); }
button[aria-pressed="true"] .title::after, .pill[aria-pressed="true"]::after { content:" \2713"; color:var(--cyan); }
:focus-visible { outline:3px solid #fff; outline-offset:2px; }
.pills { display:flex; flex-wrap:wrap; gap:10px; }
.pill { padding:8px 14px; border-radius:999px; font-size:14px; font-weight:600; }
.grid { display:grid; grid-template-columns:repeat(auto-fill,minmax(min(240px,100%),1fr)); gap:14px; }
.card { border-radius:14px; padding:14px; display:flex; flex-direction:column; justify-content:flex-start; }
.card span { display:block; overflow-wrap:anywhere; }
.card .tag { color:var(--cyan); font-size:12px; font-weight:600; }
.card .title { font-weight:700; font-size:16px; margin:2px 0 4px; }
figure { margin:0; background:var(--panel); border:1px solid var(--line); border-radius:12px; padding:10px; }
figure img { width:100%; border-radius:8px; display:block; }
label { display:block; margin:14px 0 6px; }
input, textarea { width:100%; background:var(--field); border:1px solid #64748b; border-radius:10px; color:var(--ink); padding:10px 12px; font:inherit; }
textarea { min-height:130px; resize:vertical; }
::placeholder { color:var(--muted); opacity:1; }
.two { display:grid; grid-template-columns:repeat(auto-fit,minmax(min(380px,100%),1fr)); gap:24px; }
.main { background:var(--ok); border-color:var(--ok); color:#05140e; font-weight:700; border-radius:10px; padding:9px 16px; }
pre { background:var(--field); border:1px solid var(--line); border-radius:10px; padding:12px; font-size:13px; white-space:pre-wrap; overflow-wrap:anywhere; }
</style>
</head>
<body>
<header>
  <div>
    <h1>Eyecanndy Studio</h1>
    <p class="muted" id="subtitle"></p>
  </div>
  <div class="pills" id="tabs"></div>
</header>

<main id="choices">
  <div id="framesWrap" hidden>
    <h2>Your clip</h2>
    <div class="grid" id="framesGrid"></div>
  </div>

  <h2>1. Preset</h2>
  <div class="grid" id="formats"></div>

  <h2>2. Size</h2>
  <div class="pills" id="sizes"></div>

  <h2>3. Transition at cuts</h2>
  <div class="pills" id="transitions"></div>

  <h2>4. Music</h2>
  <div class="pills" id="music"></div>
  <div id="trackPart" hidden>
    <label for="track">Path of the track. Use only music you have the rights to.</label>
    <input type="text" id="track" placeholder="Music/track.mp3">
  </div>

  <div id="widgetPart">
    <h2>5. Widgets</h2>
    <p class="muted">Panels of the preset Ad Pro. Each one needs a line with its data in the brief.</p>
    <div class="pills" id="widgets"></div>
    <pre id="widgetLines" hidden></pre>
  </div>

  <h2>Brief and start</h2>
  <div class="two">
    <div>
      <label for="notes">Brief (optional). One "Key: value" per line. Other text is saved as a note and changes nothing in the video.</label>
      <textarea id="notes" placeholder="Headline: Quiet home&#10;Price: $1,250,000&#10;CTA: Book a visit"></textarea>
      <p class="muted" id="techniqueNote"></p>
    </div>
    <div>
      <p>1. Save your choices.</p>
      <button class="main" id="save" type="button">Save picks.json</button>
      <p>2. Run this in a terminal, in the folder with picks.json. It makes still pictures first. Look at them, then go on.</p>
      <pre id="command"></pre>
      <button class="pill" id="copy" type="button">Copy the command</button>
      <span class="muted" id="copied" role="status"></span>
    </div>
  </div>
</main>

<main id="techniques" hidden>
  <h2>Film techniques</h2>
  <p class="muted">For reading and planning. A technique you choose is saved in picks.json as a note for you or your assistant; studio run does not use it.</p>
  <label for="search">Search the techniques</label>
  <input type="search" id="search" placeholder="crash zoom, whip pan, collage">
  <div class="pills" id="families" style="margin-top:12px"></div>
  <p id="atlasShown" role="status"></p>
  <button class="pill" id="showAll" type="button" hidden>Show all techniques</button>
  <div class="grid" id="atlasGrid" style="margin-top:12px"></div>
</main>

<script>
const DATA = __DATA__;
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (ch) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]));
const $ = (id) => document.getElementById(id);
const total = DATA.atlas.length;
const state = {tab: 'choices', format: DATA.formats[0].id, size: DATA.formats[0].size, transition: '', music: 'synth', widgets: [], techniques: [], family: ''};
const groups = [];

// The buttons are drawn once. A choice only changes their state, so the keyboard focus stays where it is.
function buttons(box, items, look, isOn, choose) {
  $(box).innerHTML = items.map((it) => `<button type="button" class="${look ? 'card' : 'pill'}" data-id="${esc(it.id)}">${look ? look(it) : esc(it.label)}</button>`).join('');
  const all = [...$(box).children];
  all.forEach((b) => b.addEventListener('click', () => { choose(b.dataset.id); sync(); }));
  groups.push(() => all.forEach((b) => b.setAttribute('aria-pressed', isOn(b.dataset.id))));
}
const one = (key) => [(id) => state[key] === id, (id) => { state[key] = id; }];
const many = (key) => [(id) => state[key].includes(id), (id) => { state[key] = state[key].includes(id) ? state[key].filter((x) => x !== id) : [...state[key], id]; }];
const card = (tag, title, text) => `<span class="tag">${esc(tag)}</span><span class="title">${esc(title)}</span><span class="muted">${esc(text)}</span>`;

buttons('tabs', [{id: 'choices', label: 'Choices'}, {id: 'techniques', label: `Techniques (${total})`}], null, ...one('tab'));
buttons('formats', DATA.formats, (f) => card(f.tag, f.title, f.summary), one('format')[0], (id) => {
  state.format = id;
  state.size = DATA.formats.find((f) => f.id === id).size;
});
buttons('sizes', DATA.sizes, null, ...one('size'));
buttons('transitions', DATA.transitions, null, ...one('transition'));
buttons('music', DATA.music, null, ...one('music'));
buttons('widgets', DATA.widgets, null, ...many('widgets'));
buttons('families', [{id: '', label: 'All'}, ...[...new Set(DATA.atlas.map((t) => t.family))].sort().map((f) => ({id: f, label: f}))], null, ...one('family'));
buttons('atlasGrid', DATA.atlas, (t) => card(t.family + (t.ffmpeg ? ' \u00b7 ready effect' : ''), t.name, t.definition), ...many('techniques'));

const words = new Map(DATA.atlas.map((t) => [t.id, [t.id, t.name, ...t.aliases, t.definition, t.web_mechanism].join(' ').toLowerCase()]));
const family = new Map(DATA.atlas.map((t) => [t.id, t.family]));

function sync() {
  groups.forEach((set) => set());
  $('choices').hidden = state.tab !== 'choices';
  $('techniques').hidden = state.tab !== 'techniques';
  $('trackPart').hidden = state.music !== 'custom';
  $('widgetPart').hidden = state.format !== 'ad_pro';
  const lines = DATA.widgets.filter((w) => state.widgets.includes(w.id)).map((w) => w.example);
  $('widgetLines').hidden = !lines.length;
  $('widgetLines').textContent = 'Put lines like these into the brief, with your own data:\n' + lines.join('\n');
  $('techniqueNote').textContent = state.techniques.length ? `Techniques saved as a note: ${state.techniques.join(', ')}` : '';
  const asked = $('search').value.toLowerCase().split(/\s+/).filter(Boolean);
  let shown = 0;
  for (const b of $('atlasGrid').children) {
    const id = b.dataset.id;
    b.hidden = !((!state.family || family.get(id) === state.family) && asked.every((w) => words.get(id).includes(w)));
    shown += !b.hidden;
  }
  $('atlasShown').textContent = shown ? `${shown} of ${total} techniques shown` : `No technique fits. Try another word, or show all ${total}.`;
  $('showAll').hidden = shown === total;
}

$('subtitle').textContent = DATA.video ? `Clip: ${DATA.video}` : `${DATA.formats.length} presets and ${total} film techniques`;
$('command').textContent = DATA.command;
if (DATA.moments.length) {
  $('framesWrap').hidden = false;
  $('framesGrid').innerHTML = DATA.moments.map((m) => `<figure><img src="${esc(m.src)}" alt="${esc(m.label)}"><figcaption class="muted">${esc(m.label)}</figcaption></figure>`).join('');
}
$('search').addEventListener('input', sync);
$('showAll').addEventListener('click', () => { $('search').value = ''; state.family = ''; sync(); $('search').focus(); });
$('save').addEventListener('click', () => {
  const track = $('track').value.trim();
  if (state.music === 'custom' && !track) { $('track').focus(); return; }
  const picks = {
    schema: 'eyecanndy-picks.v1',
    source_video: DATA.video,
    size: state.size,
    format: state.format,
    transition: state.transition || null,
    music: state.music === 'custom' ? track : state.music || null,
    widgets: state.format === 'ad_pro' ? state.widgets : [],
    atlas_techniques: state.techniques,
    notes: $('notes').value,
  };
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob([JSON.stringify(picks, null, 2)], {type: 'application/json'}));
  a.download = 'picks.json';
  a.click();
});
$('copy').addEventListener('click', async () => {
  try {
    await navigator.clipboard.writeText(DATA.command);
    $('copied').textContent = 'Copied.';
  } catch {
    getSelection().selectAllChildren($('command'));
    $('copied').textContent = 'The browser does not allow this. The command is selected: copy it with the keyboard.';
  }
});
sync();
</script>
</body>
</html>
"""


def _sha(p: Path) -> str:
    with p.open("rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()[:16]


def _still(info: media.VideoInfo, at: float, dst: Path) -> None:
    shown = media.sdr_filter(info) or f"scale={core.EXACT_COLOURS}"
    media.run_ok(
        ["ffmpeg", "-v", "error", "-y", "-ss", str(at), "-i", media.arg(info.path), "-vf", shown, "-frames:v", "1", "-q:v", "3", media.arg(dst)],
        f"taking a picture from {info.path.name}",
    )


def _luma_thumb(path: Path) -> np.ndarray:
    with Image.open(path) as im:
        return np.asarray(im.convert("L").resize((96, 54), Image.BILINEAR), dtype=np.float32) / 255.0


def _write_moments_sheet(paths: list[Path], labels: list[str], sheet_path: Path) -> None:
    if not paths:
        return
    tile_w = 320
    with Image.open(paths[0]) as probe:
        pw, ph = probe.size
    tile_h = max(140, round(tile_w * ph / max(1, pw)))
    pad, hdr = 12, 26
    canvas = Image.new("RGB", (pad + len(paths) * (tile_w + pad), pad * 2 + hdr + tile_h), (12, 16, 24))
    draw = ImageDraw.Draw(canvas)
    for idx, (img_p, label) in enumerate(zip(paths, labels, strict=True)):
        x0 = pad + idx * (tile_w + pad)
        draw.text((x0, pad), label, fill=(226, 232, 240))
        with Image.open(img_p) as im:
            canvas.paste(im.convert("RGB").resize((tile_w, tile_h), Image.BILINEAR), (x0, pad + hdr))
    canvas.save(sheet_path)


def moments(
    video: Path,
    out_dir: Path,
    count: int = 3,
    *,
    dedupe: bool = True,
    max_candidates: int = 18,
    min_diff: float = 0.035,
    contact_sheet: bool = True,
) -> list[dict]:
    """Extract scene-aware deduplicated preview stills and optional contact sheet for constructor view."""
    info = media.probe(video)
    dur = info.duration_s or 0.0
    frames_dir = out_dir / "frames"
    frames_dir.mkdir(parents=True, exist_ok=True)
    if count <= 0:
        return []
    if not dedupe or dur <= 0.15:
        times = [round(dur * (k + 1) / (count + 1), 2) for k in range(count)]
        out: list[dict] = []
        chosen_paths: list[Path] = []
        for k, ts in enumerate(times, start=1):
            img = frames_dir / f"preview_{k:02d}.jpg"
            _still(info, ts, img)
            chosen_paths.append(img)
            out.append({"time": ts, "src": f"frames/{img.name}", "label": f"Moment {k} ({ts:.1f} s)"})
        if contact_sheet and chosen_paths:
            _write_moments_sheet(chosen_paths, [item["label"] for item in out], frames_dir / "moments_sheet.png")
        return out

    n_cand = max(count, min(max_candidates, max(count * 3, count + 4)))
    cand_times = [round(dur * (k + 0.5) / n_cand, 2) for k in range(n_cand)]
    with tempfile.TemporaryDirectory(prefix="eyecanndy_moments_") as tmp:
        tmp_dir = Path(tmp)
        cands: list[tuple[float, Path, np.ndarray]] = []
        for idx, ts in enumerate(cand_times, start=1):
            tmp_img = tmp_dir / f"cand_{idx:02d}.jpg"
            _still(info, ts, tmp_img)
            cands.append((ts, tmp_img, _luma_thumb(tmp_img)))

        kept: list[int] = [0]
        for idx in range(1, len(cands)):
            prev_vec = cands[kept[-1]][2]
            diff = float(np.abs(cands[idx][2] - prev_vec).mean())
            if diff >= min_diff:
                kept.append(idx)

        if len(kept) < count:
            for idx in range(len(cands)):
                if idx not in kept:
                    kept.append(idx)
                    if len(kept) == count:
                        break
            kept.sort()

        if len(kept) > count:
            picks = [kept[round(i * (len(kept) - 1) / (count - 1))] for i in range(count)] if count > 1 else [kept[0]]
        else:
            picks = kept[:count]

        out = []
        chosen_paths = []
        for k, cand_idx in enumerate(picks, start=1):
            ts, src_p, _ = cands[cand_idx]
            dst_p = frames_dir / f"preview_{k:02d}.jpg"
            shutil.copyfile(src_p, dst_p)
            chosen_paths.append(dst_p)
            out.append({"time": ts, "src": f"frames/{dst_p.name}", "label": f"Moment {k} ({ts:.1f} s)"})

    if contact_sheet and chosen_paths:
        _write_moments_sheet(chosen_paths, [item["label"] for item in out], frames_dir / "moments_sheet.png")
    return out


def _render_dashboard_html(payload: dict) -> str:
    return PAGE.replace("__DATA__", json.dumps(payload, ensure_ascii=False).replace("<", "\\u003c"))


def _write_page(out_dir: Path, video: Path | None, previews: list[dict]) -> Path:
    fields = ("id", "name", "aliases", "family", "definition", "web_mechanism")
    payload = {
        "video": str(video) if video else None,
        "command": shlex.join(["eyecanndy", "studio", "run", "picks.json", str(video or "CLIP.mp4")]),
        "moments": previews,
        "formats": [{**card, "size": _preset_size(card["id"])} for card in FORMAT_CARDS],
        "sizes": SIZES,
        "transitions": TRANSITIONS_UI,
        "music": MUSIC_OPTIONS,
        "widgets": [{"id": kind, "label": kind.replace("_", " "), "example": example} for kind, (_, example) in autoplan._WIDGETS.items()],
        "atlas": [{**{k: t.get(k) for k in fields}, "ffmpeg": bool(t.get("ffmpeg"))} for t in atlas_bridge.load_atlas()],
    }
    page = out_dir / "index.html"
    page.write_text(_render_dashboard_html(payload), encoding="utf-8")
    return page


def _page_folder(out_dir: Path) -> Path:
    page = out_dir / "index.html"
    if page.exists() and "Eyecanndy Studio" not in page.read_text(encoding="utf-8", errors="replace"):
        raise UserError(f"{page} is a page of your own and would be replaced. Choose another folder")
    out_dir.mkdir(parents=True, exist_ok=True)
    return out_dir


def library(out_dir: Path) -> Path:
    """Write the page with the presets and techniques, without a clip."""
    return _write_page(_page_folder(Path(out_dir).resolve()), None, [])


def build_from_video(video: Path, out_dir: Path | None = None, *, count: int = 3) -> Path:
    """Write the page for one clip, with pictures from it."""
    video = Path(video).resolve()
    media.probe(video)
    out_dir = _page_folder(Path(out_dir).resolve() if out_dir else video.parent / f".studio_{video.stem}_{_sha(video)}")
    return _write_page(out_dir, video, moments(video, out_dir, count=count))


def _preset_size(fmt: str) -> str:
    w, h = autoplan.FORMATS[fmt].get("default_size", (1080, 1920))
    return f"{w}x{h}"


def _track(music: object, *folders: Path) -> str | None:
    """None leaves the music to the brief. A path in picks.json counts from the folder of picks.json, then from the current one."""
    if music in (None, "", "synth", "none"):
        return music or None
    found = next((p for p in (folder / Path(str(music)).expanduser() for folder in folders) if p.is_file()), None)
    if found is None:
        raise UserError(f"music track not found: {music}")
    return str(found.resolve())


def run_picks(
    picks_path: Path,
    out_dir: Path | None = None,
    *,
    clip: Path | None = None,
    stills_only: bool = True,
    yon_path: Path | None = None,
    broll: bool = False,
    allow_silent: bool = False,
) -> dict:
    """Start an edit with the choices saved from the page."""
    picks_path = Path(picks_path).resolve()
    how = "Save picks.json on the page of: eyecanndy studio library DIR"
    picks, _ = _read_json(picks_path, how)
    if not isinstance(picks, dict):
        raise UserError(f"{picks_path} holds no choices. {how}")
    fmt = picks.get("format") or "story"
    if fmt not in autoplan.FORMATS:
        raise UserError(f"unknown preset {fmt!r} in {picks_path.name}. Presets: {', '.join(sorted(autoplan.FORMATS))}")
    src = clip or picks.get("source_video")
    if not src:
        raise UserError(f"{picks_path.name} names no clip. Give it after the file: eyecanndy studio run {shlex.quote(picks_path.name)} CLIP")
    src = Path(src)
    media.probe(src)
    if yon_path and not yon_path.is_file():
        raise UserError(f"brief not found: {yon_path}")
    track = _track(picks.get("music"), picks_path.parent, Path.cwd())
    if not broll:
        preflight.require_ml()

    widgets = [str(w) for w in picks.get("widgets") or []]
    unused = [w for w in widgets if w in autoplan._WIDGETS] if fmt != "ad_pro" and not yon_path else []
    out = Path(out_dir).resolve() if out_dir else picks_path.parent / f"studio_{fmt}"
    with tempfile.TemporaryDirectory(prefix="eyecanndy_picks_") as tmp:
        brief = yon_path
        text = "\n".join([str(picks.get("notes") or ""), *([f"Widgets: {', '.join(widgets)}"] if widgets else [])]).strip()
        if brief is None and text:
            brief = Path(tmp) / "yon.md"  # the edit keeps a copy in its own folder
            brief.write_text(text + "\n", encoding="utf-8")
        profile = Path(autoedit.__file__).resolve().parent / "styles" / "profile.json"
        size = picks.get("size") or _preset_size(fmt)
        res = autoedit.run(
            src, out, 0.0, None, size, profile, 3, fmt, None, track, picks.get("transition"), brief, stills_only=stills_only, broll=broll, allow_silent=allow_silent
        )
    if unused:
        note = f"The preset {fmt} does not draw the widgets {', '.join(unused)}. Choose the preset ad_pro for them."
        res = {**res, "warnings": [note, *(res.get("warnings") or [])]}
    return res


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="eyecanndy studio", description="Choose a preset on a page in your browser, then start the edit with the saved choices.")
    sub = ap.add_subparsers(dest="cmd", required=True, metavar="{library,build,run}")
    lib = sub.add_parser("library", help="write the page with all presets and film techniques")
    lib.add_argument("out_dir", type=Path, metavar="DIR", help="folder for the page; open index.html in it")
    bld = sub.add_parser("build", help="write the page for one clip, with pictures from it")
    bld.add_argument("video", type=Path, metavar="CLIP", help="the recording")
    bld.add_argument("out_dir", type=Path, nargs="?", metavar="DIR", help="folder for the page (default: a .studio_ folder beside the clip)")
    rn = sub.add_parser("run", help="start the edit with the choices saved from the page")
    rn.add_argument("picks", type=Path, metavar="PICKS", help="the picks.json saved from the page")
    rn.add_argument("clip", type=Path, nargs="?", metavar="CLIP", help="the recording (default: the clip the page was made for)")
    rn.add_argument("--out", type=Path, metavar="DIR", help="folder for the results (default: studio_PRESET beside picks.json)")
    rn.add_argument("--full", action="store_true", help="make the whole video at once, without still pictures to approve first")
    rn.add_argument("--yon", type=Path, metavar="BRIEF", help="a brief that replaces the brief and widgets of picks.json")
    rn.add_argument("--broll", action="store_true", help="footage without speech: no speech recognition, no person cut-out")
    rn.add_argument("--allow-silent", action="store_true", help="accept a video without any sound")
    a = ap.parse_args(argv)
    if a.cmd == "library":
        print(library(a.out_dir))
        return 0
    if a.cmd == "build":
        print(build_from_video(a.video, a.out_dir))
        return 0
    res = run_picks(a.picks, a.out, clip=a.clip, stills_only=not a.full, yon_path=a.yon, broll=a.broll, allow_silent=a.allow_silent)
    keys = ("status", "plan_errors", "warnings", "plan", "output", "stills_sheet", "approval_html")
    print(json.dumps({k: res[k] for k in keys if k in res}, ensure_ascii=False))
    return 0 if res.get("status") in ("OFFLINE_VERIFIED", "OFFLINE_VERIFIED_WITH_SKIPS", "STILLS_READY") else 1


if __name__ == "__main__":
    raise SystemExit(main())
