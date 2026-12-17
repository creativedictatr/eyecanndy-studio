"""Interactive Eyecanndy Studio constructor + searchable 227-technique library dashboard."""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from eyecanndy import atlas_bridge, autoedit, autoplan

DEFAULT_DURATION_S = 12.0

FORMAT_CARDS = [
    {"id": "ad_pro", "tag": "Flagship Ad", "title": "Ad Pro", "summary": "3D fly-through title, live balance/search/bar/chat widgets, whip cuts"},
    {"id": "realtor_3d", "tag": "Spatial 3D", "title": "Realtor 3D", "summary": "Frosted helical glass ribbon + orbiting stat cards + extruded 3D text"},
    {"id": "vox_collage", "tag": "Documentary", "title": "Vox Collage", "summary": "Torn-paper strips, yellow highlighter sweep, paper texture behind subject"},
    {"id": "podcast_16x9", "tag": "16:9 Studio", "title": "Podcast 16:9", "summary": "Editorial lower-third bar, live waveform, pull-quote inside 16:9 safe zone"},
    {"id": "luxe", "tag": "Real Estate", "title": "Luxe Editorial", "summary": "Italic serif accent behind head, chest captions, spoken list pills"},
    {"id": "glow", "tag": "Social Ad", "title": "Glow High-Contrast", "summary": "Sky-blue halo typography, silhouette blink open, Speaking badge"},
    {"id": "ring", "tag": "Spatial Text", "title": "3D Word Ring", "summary": "Orbiting word carousel passing seamlessly behind head & over chest"},
    {"id": "kinetic", "tag": "Retention", "title": "Kinetic Talking Head", "summary": "Mixed serif + heavy display phrases behind matte + calendar pops"},
    {"id": "fast", "tag": "High Pace", "title": "Fast Retention", "summary": "2-word max bursts, rapid crash push-ins on emphasized numbers"},
    {"id": "story", "tag": "Creator", "title": "Story Balanced", "summary": "3-word max captions synced to speech with 2.5 s keyword gap"},
    {"id": "tutorial", "tag": "Educator", "title": "Tutorial", "summary": "Gentle 1.04x push-ins, longer hold for technical demonstrations"},
    {"id": "news", "tag": "Clean Brief", "title": "News Anchor", "summary": "Minimal clean lower-third style, zero zoom shifts, clean punch"},
]

TRANSITIONS_UI = [
    {"id": "whip", "label": "Whip Pan"},
    {"id": "zoom_blur", "label": "Zoom Blur"},
    {"id": "flash", "label": "White Flash"},
    {"id": "wipe", "label": "Soft Wipe"},
    {"id": "spin", "label": "Camera Spin"},
    {"id": "mix", "label": "Cycle Mix"},
]

MUSIC_OPTIONS = [
    {"id": "synth", "label": "Built-in Beat-Matched Synth Bed"},
    {"id": "none", "label": "No Music Bed (Voice + SFX)"},
    {"id": "custom", "label": "Custom Licensed Track Path"},
]


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()[:16]


def _probe_duration(video: Path) -> float:
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(video)],
        capture_output=True,
        text=True,
        check=True,
    )
    return float(r.stdout.strip())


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
    dur = max(0.0, _probe_duration(video))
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
            subprocess.run(
                ["ffmpeg", "-v", "error", "-y", "-ss", str(ts), "-i", str(video), "-frames:v", "1", "-q:v", "3", str(img)],
                check=True,
            )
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
            subprocess.run(
                ["ffmpeg", "-v", "error", "-y", "-ss", str(ts), "-i", str(video), "-frames:v", "1", "-q:v", "3", str(tmp_img)],
                check=True,
            )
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
    blob = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; img-src 'self' data: file: blob:;">
<title>Eyecanndy Studio — Constructor & Atlas</title>
<style>
:root {{
  --bg:#0b0e14; --panel:#121722; --panel2:#181f2e; --line:#273247;
  --ink:#f1f5f9; --muted:#94a3b8; --cyan:#38bdf8; --coral:#fb7185; --ok:#34d399;
}}
* {{ box-sizing:border-box; }}
body {{
  margin:0; background:var(--bg); color:var(--ink);
  font:15px/1.55 system-ui,-apple-system,Segoe UI,Roboto,sans-serif; padding:24px; max-width:1360px; margin:0 auto;
}}
header {{ display:flex; flex-wrap:wrap; justify-content:space-between; align-items:flex-end; gap:16px; border-bottom:1px solid var(--line); padding-bottom:18px; margin-bottom:24px; }}
h1 {{ margin:0; font-size:26px; letter-spacing:-0.02em; }}
.sub {{ color:var(--muted); margin-top:4px; }}
.tabs {{ display:flex; gap:10px; }}
.tab {{ padding:9px 16px; border-radius:10px; border:1px solid var(--line); background:var(--panel); color:var(--ink); cursor:pointer; font-weight:600; }}
.tab.active {{ background:var(--cyan); color:#061018; border-color:var(--cyan); }}
section {{ display:none; }} section.active {{ display:block; }}
h2 {{ font-size:18px; margin:24px 0 12px; color:#e2e8f0; }}
.grid {{ display:grid; grid-template-columns:repeat(auto-fill,minmax(240px,1fr)); gap:14px; }}
.card {{ background:var(--panel); border:1.5px solid var(--line); border-radius:14px; padding:14px; cursor:pointer; transition:border-color .15s,background .15s; }}
.card:hover {{ border-color:#4b6289; }}
.card.selected {{ border-color:var(--cyan); background:#132135; }}
.tag {{ display:inline-block; font-size:11px; text-transform:uppercase; letter-spacing:.06em; padding:3px 8px; border-radius:999px; background:rgba(56,189,248,.16); color:var(--cyan); margin-bottom:6px; font-weight:700; }}
.title {{ font-weight:700; font-size:16px; margin-bottom:4px; }}
.desc {{ font-size:13px; color:var(--muted); }}
.pills {{ display:flex; flex-wrap:wrap; gap:10px; }}
.pill {{ padding:9px 14px; border-radius:999px; background:var(--panel); border:1.5px solid var(--line); color:var(--ink); cursor:pointer; font-size:13px; font-weight:600; }}
.pill.selected {{ border-color:var(--coral); background:rgba(251,113,133,.14); color:#fecdd3; }}
.frames {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(210px,1fr)); gap:14px; margin-bottom:18px; }}
.frame-card {{ background:var(--panel); border:1px solid var(--line); border-radius:12px; padding:10px; }}
.frame-card img {{ width:100%; border-radius:8px; display:block; }}
.controls {{ display:grid; grid-template-columns:1fr 1fr; gap:16px; margin-top:20px; }}
@media (max-width:860px) {{ .controls {{ grid-template-columns:1fr; }} }}
.box {{ background:var(--panel); border:1px solid var(--line); border-radius:14px; padding:16px; }}
input[type="text"], textarea {{ width:100%; background:#090c12; border:1px solid var(--line); border-radius:10px; color:var(--ink); padding:10px 12px; font:14px/1.45 inherit; }}
textarea {{ min-height:110px; resize:vertical; }}
.btn-row {{ display:flex; flex-wrap:wrap; gap:10px; margin-top:12px; }}
button.primary {{ background:var(--ok); color:#05140e; border:0; border-radius:10px; padding:10px 16px; font-weight:700; cursor:pointer; }}
button.secondary {{ background:var(--panel2); color:var(--ink); border:1px solid var(--line); border-radius:10px; padding:10px 16px; font-weight:600; cursor:pointer; }}
pre {{ background:#090c12; border:1px solid var(--line); border-radius:10px; padding:12px; font-size:13px; overflow:auto; white-space:pre-wrap; }}
.atlas-bar {{ display:flex; flex-wrap:wrap; gap:10px; margin-bottom:16px; align-items:center; }}
.atlas-item {{ background:var(--panel); border:1px solid var(--line); border-radius:12px; padding:14px; display:flex; flex-direction:column; gap:6px; }}
.atlas-meta {{ font-size:12px; color:var(--cyan); }}
</style>
</head>
<body>
<header>
  <div>
    <h1>Eyecanndy Studio</h1>
    <div class="sub" id="subtitle"></div>
  </div>
  <div class="tabs">
    <button class="tab active" data-tab="constructor">Constructor</button>
    <button class="tab" data-tab="library">Atlas Library (<span id="atlasCount">0</span>)</button>
  </div>
</header>

<section id="sec-constructor" class="active">
  <div id="framesWrap" style="display:none">
    <h2>Source Frame Moments</h2>
    <div class="frames" id="framesGrid"></div>
  </div>

  <h2>1. Format (12 Presets)</h2>
  <div class="grid" id="formatGrid"></div>

  <h2>2. Cut Transition</h2>
  <div class="pills" id="transitionPills"></div>

  <h2>3. Audio & Music Bed</h2>
  <div class="pills" id="musicPills"></div>

  <h2>4. Flagship Widgets & Overlays (Multi-Select)</h2>
  <div class="pills" id="widgetPills"></div>

  <h2>5. Aspect Ratio & Notes</h2>
  <div class="controls">
    <div class="box">
      <div class="pills" id="aspectPills" style="margin-bottom:12px"></div>
      <label class="desc">Brief / yon.md instructions (optional)</label>
      <textarea id="notesBox" placeholder="E.g. Fast 9:16 social ad with searchbar and balance counter; keep captions low."></textarea>
    </div>
    <div class="box">
      <div class="title">Agent Prompt & CLI Export</div>
      <pre id="promptPreview"></pre>
      <div class="btn-row">
        <button class="primary" id="dlPicks">Download picks.json</button>
        <button class="secondary" id="copyCmd">Copy CLI Prompt</button>
      </div>
    </div>
  </div>
</section>

<section id="sec-library">
  <div class="atlas-bar">
    <input type="text" id="atlasSearch" placeholder="Search 227 film techniques (e.g. crash zoom, whip pan, 3D ring, collage)..." style="flex:1;min-width:240px">
    <div class="pills" id="familyFilter"></div>
  </div>
  <div class="grid" id="atlasGrid"></div>
</section>

<script>
const DATA = {blob};
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (ch) => ({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}}[ch]));
document.getElementById('atlasCount').textContent = DATA.atlas.length;
document.getElementById('subtitle').textContent = DATA.video ? ('Clip: ' + DATA.video + ' (' + DATA.moments.length + ' frame previews)') : ('Standalone Constructor & ' + DATA.atlas.length + '-Technique Film Atlas');
document.getElementById('atlasSearch').placeholder = 'Search ' + DATA.atlas.length + ' film techniques (e.g. crash zoom, whip pan, 3D ring, collage)...';

const state = {{
  format: DATA.defaults.format || 'ad_pro',
  transition: 'whip',
  music: 'synth',
  size: '1080x1920',
  widgets: ['searchbar', 'balance'],
  selectedTechniques: [],
  notes: ''
}};

if (DATA.moments && DATA.moments.length) {{
  document.getElementById('framesWrap').style.display = 'block';
  document.getElementById('framesGrid').innerHTML = DATA.moments.map(m =>
    `<div class="frame-card"><img src="${{esc(m.src)}}" alt="${{esc(m.label)}}"><div class="desc" style="margin-top:6px">${{esc(m.label)}}</div></div>`
  ).join('');
}}

document.querySelectorAll('.tab').forEach(btn => {{
  btn.onclick = () => {{
    document.querySelectorAll('.tab').forEach(b => b.classList.remove('active'));
    document.querySelectorAll('section').forEach(s => s.classList.remove('active'));
    btn.classList.add('active');
    document.getElementById('sec-' + btn.dataset.tab).classList.add('active');
  }};
}});

function renderControls() {{
  document.getElementById('formatGrid').innerHTML = DATA.formats.map(f => `
    <div class="card ${{state.format === f.id ? 'selected' : ''}}" data-fmt="${{esc(f.id)}}">
      <span class="tag">${{esc(f.tag)}}</span>
      <div class="title">${{esc(f.title)}}</div>
      <div class="desc">${{esc(f.summary)}}</div>
    </div>
  `).join('');
  document.querySelectorAll('[data-fmt]').forEach(el => {{
    el.onclick = () => {{
      state.format = el.dataset.fmt;
      if (state.format === 'podcast_16x9') state.size = '1920x1080';
      renderControls();
    }};
  }});

  document.getElementById('transitionPills').innerHTML = DATA.transitions.map(t =>
    `<button class="pill ${{state.transition === t.id ? 'selected' : ''}}" data-tr="${{esc(t.id)}}">${{esc(t.label)}}</button>`
  ).join('');
  document.querySelectorAll('[data-tr]').forEach(el => {{ el.onclick = () => {{ state.transition = el.dataset.tr; renderControls(); }}; }});

  document.getElementById('musicPills').innerHTML = DATA.music.map(m =>
    `<button class="pill ${{state.music === m.id ? 'selected' : ''}}" data-mus="${{esc(m.id)}}">${{esc(m.label)}}</button>`
  ).join('');
  document.querySelectorAll('[data-mus]').forEach(el => {{ el.onclick = () => {{ state.music = el.dataset.mus; renderControls(); }}; }});

  const wList = ['text3d','ribbon3d','orbit_cards','collage_scene','podcast_frame','balance','searchbar','bar_chart','clock','chat','comments'];
  document.getElementById('widgetPills').innerHTML = wList.map(w =>
    `<button class="pill ${{state.widgets.includes(w) ? 'selected' : ''}}" data-wid="${{esc(w)}}">${{esc(w)}}</button>`
  ).join('');
  document.querySelectorAll('[data-wid]').forEach(el => {{
    el.onclick = () => {{
      const id = el.dataset.wid;
      state.widgets = state.widgets.includes(id) ? state.widgets.filter(x => x !== id) : [...state.widgets, id];
      renderControls();
    }};
  }});

  const aspects = [['1080x1920','9:16 Vertical'],['1080x1350','4:5 Portrait'],['1920x1080','16:9 Landscape']];
  document.getElementById('aspectPills').innerHTML = aspects.map(([sz, lbl]) =>
    `<button class="pill ${{state.size === sz ? 'selected' : ''}}" data-sz="${{esc(sz)}}">${{esc(lbl)}} (${{esc(sz)}})</button>`
  ).join('');
  document.querySelectorAll('[data-sz]').forEach(el => {{ el.onclick = () => {{ state.size = el.dataset.sz; renderControls(); }}; }});

  const clipArg = DATA.video ? DATA.video : '<CLIP.mp4>';
  const cmd = `eyecanndy autoedit ${{clipArg}} ./out_${{state.format}} --format ${{state.format}} --size ${{state.size}} --transition ${{state.transition}}${{state.music === 'synth' ? ' --music synth' : ''}} --stills-only`;
  document.getElementById('promptPreview').textContent =
    cmd + `\\n\\n# Widgets: ${{state.widgets.join(', ') || 'auto'}}\\n# Atlas Techniques: ${{state.selectedTechniques.join(', ') || 'none selected'}}`;
}}

document.getElementById('notesBox').oninput = (e) => {{ state.notes = e.target.value; }};
document.getElementById('dlPicks').onclick = () => {{
  const payload = {{
    schema: 'eyecanndy-picks.v1',
    source_video: DATA.video || null,
    size: state.size,
    format: state.format,
    transition: state.transition,
    music: state.music === 'none' ? null : state.music,
    widgets: state.widgets,
    atlas_techniques: state.selectedTechniques,
    notes: state.notes
  }};
  const blob = new Blob([JSON.stringify(payload, null, 2)], {{type:'application/json'}});
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = 'picks.json';
  a.click();
}};
document.getElementById('copyCmd').onclick = () => {{
  const txt = document.getElementById('promptPreview').textContent;
  navigator.clipboard?.writeText(txt).catch(() => {{}});
}};

let activeFam = 'ALL';
const fams = ['ALL', ...Array.from(new Set(DATA.atlas.map(t => t.family))).sort()];
function renderAtlas() {{
  document.getElementById('familyFilter').innerHTML = fams.map(f =>
    `<button class="pill ${{activeFam === f ? 'selected' : ''}}" data-fam="${{esc(f)}}">${{esc(f)}}</button>`
  ).join('');
  document.querySelectorAll('[data-fam]').forEach(b => {{
    b.onclick = () => {{ activeFam = b.dataset.fam; renderAtlas(); }};
  }});
  const q = document.getElementById('atlasSearch').value.trim().toLowerCase();
  const rows = DATA.atlas.filter(t => {{
    if (activeFam !== 'ALL' && t.family !== activeFam) return false;
    if (!q) return true;
    return (t.id + ' ' + t.name + ' ' + (t.definition||'') + ' ' + (t.web_mechanism||'')).toLowerCase().includes(q);
  }}).slice(0, 60);
  document.getElementById('atlasGrid').innerHTML = rows.map(t => {{
    const picked = state.selectedTechniques.includes(t.id);
    return `<div class="atlas-item card ${{picked ? 'selected' : ''}}" data-tid="${{esc(t.id)}}">
      <div class="atlas-meta">${{esc(t.family)}} · role: ${{esc(t.short_form_role || 'none')}}${{t.ffmpeg ? ' · ffmpeg' : ''}}</div>
      <div class="title">${{esc(t.name)}}</div>
      <div class="desc">${{esc((t.definition || '').slice(0, 140))}}</div>
    </div>`;
  }}).join('');
  document.querySelectorAll('[data-tid]').forEach(el => {{
    el.onclick = () => {{
      const id = el.dataset.tid;
      state.selectedTechniques = state.selectedTechniques.includes(id)
        ? state.selectedTechniques.filter(x => x !== id)
        : [...state.selectedTechniques, id];
      renderAtlas(); renderControls();
    }};
  }});
}}
document.getElementById('atlasSearch').oninput = renderAtlas;
renderControls();
renderAtlas();
</script>
</body>
</html>
"""


def library(out_dir: Path) -> Path:
    """Build standalone Eyecanndy Studio constructor + 227-technique atlas UI without source video."""
    out_dir = Path(out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    atlas = [
        {
            "id": t["id"],
            "name": t["name"],
            "family": t["family"],
            "short_form_role": t.get("short_form_role"),
            "definition": t.get("definition", ""),
            "ffmpeg": bool(t.get("ffmpeg")),
            "web_mechanism": t.get("web_mechanism"),
        }
        for t in atlas_bridge.load_atlas()
    ]
    payload = {
        "video": None,
        "moments": [],
        "formats": FORMAT_CARDS,
        "transitions": TRANSITIONS_UI,
        "music": MUSIC_OPTIONS,
        "atlas": atlas,
        "defaults": {"format": "ad_pro"},
    }
    page = out_dir / "index.html"
    page.write_text(_render_dashboard_html(payload), encoding="utf-8")
    return page


def build_from_video(video: Path, out_dir: Path | None = None, *, count: int = 3) -> Path:
    """Extract frame previews from source video and write full interactive studio dashboard."""
    video = Path(video).resolve()
    out_dir = Path(out_dir).resolve() if out_dir else (video.parent / f".studio_{video.stem}_{_sha(video)}")
    out_dir.mkdir(parents=True, exist_ok=True)
    previews = moments(video, out_dir, count=count)
    atlas = [
        {
            "id": t["id"],
            "name": t["name"],
            "family": t["family"],
            "short_form_role": t.get("short_form_role"),
            "definition": t.get("definition", ""),
            "ffmpeg": bool(t.get("ffmpeg")),
            "web_mechanism": t.get("web_mechanism"),
        }
        for t in atlas_bridge.load_atlas()
    ]
    payload = {
        "video": str(video),
        "moments": previews,
        "formats": FORMAT_CARDS,
        "transitions": TRANSITIONS_UI,
        "music": MUSIC_OPTIONS,
        "atlas": atlas,
        "defaults": {"format": "ad_pro"},
    }
    page = out_dir / "index.html"
    page.write_text(_render_dashboard_html(payload), encoding="utf-8")
    return page


def run_picks(
    picks_path: Path,
    out_dir: Path | None = None,
    *,
    stills_only: bool = True,
    yon_path: Path | None = None,
) -> dict:
    """Execute an edit session from saved `picks.json` (plus optional `yon.md` brief)."""
    picks_path = Path(picks_path).resolve()
    picks = json.loads(picks_path.read_text(encoding="utf-8"))
    src = picks.get("source_video")
    if not src or not Path(src).is_file():
        raise FileNotFoundError(f"picks.json references missing source_video: {src!r}")
    fmt = picks.get("format", "story")
    if fmt not in autoplan.FORMATS:
        fmt = "story"
    size = picks.get("size") or ("1920x1080" if fmt == "podcast_16x9" else "1080x1920")
    out = Path(out_dir).resolve() if out_dir else (picks_path.parent / f"studio_{fmt}")
    profile = Path(autoedit.__file__).resolve().parent / "styles" / "profile.json"
    notes_file = yon_path
    if notes_file is None and picks.get("notes"):
        out.mkdir(parents=True, exist_ok=True)
        notes_file = out / "yon.md"
        notes_file.write_text(str(picks["notes"]), encoding="utf-8")
    return autoedit.run(
        Path(src),
        out,
        0.0,
        None,
        size,
        profile,
        3,
        fmt,
        None,
        picks.get("music"),
        picks.get("transition"),
        notes_file,
        stills_only=stills_only,
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="eyecanndy studio", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    lib = sub.add_parser("library", help="write offline constructor + 227-technique dashboard HTML")
    lib.add_argument("out_dir", type=Path)
    bld = sub.add_parser("build", help="probe source video frames + open constructor HTML")
    bld.add_argument("video", type=Path)
    bld.add_argument("out_dir", type=Path, nargs="?")
    rn = sub.add_parser("run", help="run edit pipeline from exported picks.json")
    rn.add_argument("picks", type=Path)
    rn.add_argument("--out", type=Path)
    rn.add_argument("--full", action="store_true", help="skip stills-first gate and render full MP4")
    rn.add_argument("--yon", type=Path, help="optional direction markdown file")
    a = ap.parse_args(argv)
    if a.cmd == "library":
        print(library(a.out_dir))
        return 0
    if a.cmd == "build":
        print(build_from_video(a.video, a.out_dir))
        return 0
    res = run_picks(a.picks, a.out, stills_only=not a.full, yon_path=a.yon)
    print(json.dumps({k: res[k] for k in ("status", "plan", "output", "stills_sheet", "approval_html") if k in res}, ensure_ascii=False))
    return 0 if res.get("status") in ("OFFLINE_VERIFIED", "STILLS_READY") else 1


if __name__ == "__main__":
    raise SystemExit(main())
