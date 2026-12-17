"""Offline HTML review page: pin timestamped notes against active plan elements."""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import re
from pathlib import Path


def _short(el: dict) -> str:
    if el.get("type") == "combo":
        return " ".join(ln.get("text", "") for ln in el.get("lines", []))
    if el.get("type") == "lead":
        return " ".join(w.get("w", "") for w in el.get("words", []))
    if el.get("type") == "pills":
        return ", ".join(it.get("text", "") for it in el.get("items", []))
    if el.get("type") in ("ring", "text3d"):
        return " ".join(w.get("text", "") for w in el.get("words", [])) or str(el.get("text", ""))
    return str(el.get("text") or el.get("title") or el.get("month") or el.get("handle") or el.get("headline") or "")


def timeline(plan: dict) -> list[dict]:
    return [
        {"id": e["id"], "type": e["type"], "t_in": e["t_in"], "t_out": e["t_out"], "text": _short(e)[:80]}
        for e in plan.get("elements", [])
    ]


def on_screen(plan: dict, t: float) -> list[dict]:
    return [x for x in timeline(plan) if x["t_in"] <= t < x["t_out"]]


PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; media-src 'self' file: blob:;">
<title>Review: {title}</title>
<style>
 :root{{--bg:#0e1015;--panel:#181b23;--ink:#f3f4f8;--mute:#98a0b3;--acc:#67e8f9}}
 body{{margin:0;background:var(--bg);color:var(--ink);font:15px/1.45 system-ui,sans-serif;display:flex;gap:16px;padding:16px;flex-wrap:wrap}}
 video{{height:86vh;max-width:100%;background:#000;border-radius:12px}}
 #side{{flex:1;min-width:300px;background:var(--panel);border-radius:12px;padding:14px;display:flex;flex-direction:column;gap:10px}}
 #now{{font-variant-numeric:tabular-nums;color:var(--mute)}}
 #onscreen{{font-size:13px;color:var(--mute);min-height:2.6em}}
 textarea{{width:100%;box-sizing:border-box;min-height:70px;background:#0a0c10;color:var(--ink);border:1px solid #2b3142;border-radius:8px;padding:8px}}
 button{{background:var(--acc);color:#061018;border:0;border-radius:8px;padding:8px 12px;font-weight:700;cursor:pointer}}
 button.ghost{{background:#252b3b;color:var(--ink)}}
 ol{{padding-left:18px;margin:0;overflow:auto}} li{{margin:6px 0}} li a{{color:var(--acc);cursor:pointer;font-variant-numeric:tabular-nums}}
 .x{{color:var(--mute);cursor:pointer;margin-left:6px}}
</style></head><body>
<video id="v" src="{video}" controls preload="auto"></video>
<div id="side">
 <div><b>{title}</b> <span id="now">0.00 s</span></div>
 <div id="onscreen"></div>
 <textarea id="txt" placeholder="Note at this second (N: add note, , / .: step frame)"></textarea>
 <div><button id="add">Add note (N)</button> <button class="ghost" id="dl">Download notes.json</button></div>
 <ol id="list"></ol>
</div>
<script>
const REVIEW={data};
const v=document.getElementById('v'), list=document.getElementById('list'), txt=document.getElementById('txt');
const KEY='eyecanndy-review-'+REVIEW.video_sha256;
let notes=[];
try{{notes=JSON.parse(localStorage.getItem(KEY)||'[]');}}catch(e){{notes=[];}}
const fmt=t=>t.toFixed(2);
const esc=s=>String(s).replace(/[&<>"]/g,c=>({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}}[c]));
function shown(t){{return REVIEW.timeline.filter(e=>e.t_in<=t&&t<e.t_out);}}
function save(){{try{{localStorage.setItem(KEY,JSON.stringify(notes));}}catch(e){{}}draw();}}
function draw(){{list.innerHTML=notes.map((n,k)=>`<li><a data-t="${{n.t}}">${{fmt(n.t)}} s</a> ${{esc(n.text)}}`+
  (n.on_screen.length?` <small>(${{n.on_screen.map(esc).join(', ')}})</small>`:'')+`<span class="x" data-k="${{k}}">x</span></li>`).join('');}}
function addNote(){{const text=txt.value.trim(); if(!text)return; const t=Math.round(v.currentTime*100)/100;
  notes.push({{t,text,on_screen:shown(t).map(e=>e.id)}}); notes.sort((a,b)=>a.t-b.t); txt.value=''; save();}}
document.getElementById('add').onclick=addNote;
document.getElementById('dl').onclick=()=>{{const blob=new Blob([JSON.stringify({{video:REVIEW.video,video_sha256:REVIEW.video_sha256,notes}},null,1)],{{type:'application/json'}});
  const a=document.createElement('a'); a.href=URL.createObjectURL(blob); a.download='notes.json'; a.click();}};
list.onclick=e=>{{if(e.target.dataset.t){{v.currentTime=+e.target.dataset.t;v.pause();}} if(e.target.dataset.k){{notes.splice(+e.target.dataset.k,1);save();}}}};
document.addEventListener('keydown',e=>{{if(e.target===txt&&e.key!=='Enter')return;
  if(e.key==='n'||e.key==='N'||(e.key==='Enter'&&e.target===txt&&!e.shiftKey)){{e.preventDefault();if(document.activeElement!==txt){{v.pause();txt.focus();}}else addNote();}}
  if(e.key===','){{v.pause();v.currentTime=Math.max(0,v.currentTime-1/REVIEW.fps);}} if(e.key==='.'){{v.pause();v.currentTime+=1/REVIEW.fps;}}}});
v.ontimeupdate=()=>{{document.getElementById('now').textContent=fmt(v.currentTime)+' s';
  document.getElementById('onscreen').textContent='On screen: '+(shown(v.currentTime).map(e=>e.id+' '+e.text).join(' | ')||'none');}};
draw();
</script></body></html>
"""


def page(out_dir: Path, video: str | None = None, plan_name: str | None = None) -> Path:
    out_dir = Path(out_dir)
    if video is None:
        outs = sorted(out_dir.glob("out_r*.mp4"), key=lambda q: int(re.search(r"\d+", q.stem).group()))
        if not outs:
            raise FileNotFoundError(f"no out_r*.mp4 in {out_dir}")
        video = outs[-1].name
    plan_path = out_dir / (plan_name or video.replace("out_", "plan_").replace(".mp4", ".json"))
    plan = json.loads(plan_path.read_text(encoding="utf-8")) if plan_path.exists() else {"elements": []}
    sha = hashlib.sha256((out_dir / video).read_bytes()).hexdigest()
    data = {"video": video, "video_sha256": sha, "fps": plan.get("fps", 30), "timeline": timeline(plan)}
    blob = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    out = out_dir / "review.html"
    out.write_text(PAGE.format(title=html.escape(out_dir.name), video=html.escape(video), data=blob), encoding="utf-8")
    return out


def notes(notes_path: Path, plan_path: Path) -> list[dict]:
    data = json.loads(Path(notes_path).read_text(encoding="utf-8"))
    plan = json.loads(Path(plan_path).read_text(encoding="utf-8"))
    return [
        {"t": n["t"], "note": n["text"], "on_screen": on_screen(plan, float(n["t"]))}
        for n in sorted(data.get("notes", []), key=lambda n: n["t"])
    ]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="review", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("page")
    p.add_argument("out_dir", type=Path)
    p.add_argument("--video")
    p.add_argument("--plan")
    n = sub.add_parser("notes")
    n.add_argument("notes", type=Path)
    n.add_argument("--plan", type=Path, required=True)
    a = ap.parse_args(argv)
    if a.cmd == "page":
        print(page(a.out_dir, a.video, a.plan))
    else:
        for row in notes(a.notes, a.plan):
            shown = "; ".join(f"{e['id']} ({e['type']}: {e['text']})" for e in row["on_screen"]) or "none"
            print(f"{row['t']:7.2f} s  {row['note']}  [on screen: {shown}]")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
