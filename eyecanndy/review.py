"""Offline HTML review page: pin timestamped notes against active plan elements."""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
from pathlib import Path
from urllib.parse import quote

from eyecanndy import core
from eyecanndy.build import _read_json, _sha
from eyecanndy.errors import UserError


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
 button{{background:var(--acc);color:#061018;border:0;border-radius:8px;padding:8px 12px;font:inherit;font-weight:700;cursor:pointer}}
 :focus-visible{{outline:3px solid #fff;outline-offset:2px}}
 button.ghost{{background:#252b3b;color:var(--ink)}}
 label,small{{font-size:13px;color:var(--mute)}}
 ol{{padding:4px 4px 4px 22px;margin:0;overflow:auto}} li{{margin:6px 0;overflow-wrap:anywhere}}
 li button{{background:none;color:var(--acc);padding:2px 6px;font-weight:400;font-variant-numeric:tabular-nums}} li button.x{{color:var(--mute)}}
</style></head><body>
<video id="v" src="{video}" controls preload="auto" aria-label="The finished video"></video>
<div id="side">
 <div><b>{title}</b> <span id="now">0.00 s</span></div>
 <div id="onscreen"></div>
 <label for="txt">Note at this second. Enter adds it, Shift+Enter starts a new line. Outside this field: N to write, comma and full stop to step one picture.</label>
 <textarea id="txt"></textarea>
 <div><button id="add">Add note (N)</button> <button class="ghost" id="dl">Download notes.json</button></div>
 <ol id="list"></ol>
 <small>What was on screen comes from {plan}.</small>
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
function draw(){{list.innerHTML=notes.map((n,k)=>`<li><button data-t="${{esc(n.t)}}" aria-label="Go to ${{fmt(n.t)}} seconds">${{fmt(n.t)}} s</button> ${{esc(n.text)}}`+
  (n.on_screen.length?` <small>(${{n.on_screen.map(esc).join(', ')}})</small>`:'')+`<button class="x" data-k="${{k}}" aria-label="Delete note ${{k+1}}">x</button></li>`).join('');}}
function addNote(){{const text=txt.value.trim(); if(!text)return; const t=Math.round(v.currentTime*100)/100;
  notes.push({{t,text,on_screen:shown(t).map(e=>e.id)}}); notes.sort((a,b)=>a.t-b.t); txt.value=''; save();}}
document.getElementById('add').onclick=addNote;
document.getElementById('dl').onclick=()=>{{const blob=new Blob([JSON.stringify({{video:REVIEW.video,video_sha256:REVIEW.video_sha256,notes}},null,1)],{{type:'application/json'}});
  const a=document.createElement('a'); a.href=URL.createObjectURL(blob); a.download='notes.json'; a.click();}};
list.onclick=e=>{{if(e.target.dataset.t){{v.currentTime=+e.target.dataset.t;v.pause();}} if(e.target.dataset.k){{notes.splice(+e.target.dataset.k,1);save();txt.focus();}}}};
document.addEventListener('keydown',e=>{{if(e.target===txt&&e.key!=='Enter')return;
  if(e.key==='n'||e.key==='N'||(e.key==='Enter'&&e.target===txt&&!e.shiftKey)){{e.preventDefault();if(document.activeElement!==txt){{v.pause();txt.focus();}}else addNote();}}
  if(e.key===','){{v.pause();v.currentTime=Math.max(0,v.currentTime-1/REVIEW.fps);}} if(e.key==='.'){{v.pause();v.currentTime+=1/REVIEW.fps;}}}});
v.ontimeupdate=()=>{{document.getElementById('now').textContent=fmt(v.currentTime)+' s';
  document.getElementById('onscreen').textContent='On screen: '+(shown(v.currentTime).map(e=>e.id+' '+e.text).join(' | ')||'none');}};
draw();
</script></body></html>
"""


def _video(out_dir: Path, name: str | None) -> Path:
    if name:
        found = next((p for p in (out_dir / name, Path(name)) if p.is_file()), None)
        if found is None:
            raise UserError(f"no video {name} in {out_dir}")
        return found
    names = [*out_dir.glob("out_r*.mp4"), out_dir / "out_final.mp4", out_dir / "final.mp4"]
    made = [p for p in names if p.is_file()]
    if not made:
        raise UserError(
            f"no finished video in {out_dir.resolve()}. If the pictures of this edit wait for your approval, open approval.html there first. A video with another name: --video NAME"
        )
    return max(made, key=lambda p: p.stat().st_mtime_ns)


def _plan(out_dir: Path, name: str | None, video: Path, video_sha256: str) -> Path:
    """The plan this video was built from: the receipts know it, else the numbers in the names, else the newest one."""
    if name:
        return out_dir / name
    plans = sorted(out_dir.glob("plan*.json"), key=lambda p: p.stat().st_mtime_ns, reverse=True)
    if not plans:
        raise UserError(f"no plan (plan_r0.json) in {out_dir}, so the page could not say what is on screen. Name one with --plan")
    for receipt in [*out_dir.glob("receipt*.json"), out_dir / "work" / "build_receipt.json"]:
        try:
            data = json.loads(receipt.read_text(encoding="utf-8"))
            if data["output_sha256"] == video_sha256:
                return next(p for p in plans if _sha(p) == data["plan_sha256"])
        except (OSError, ValueError, KeyError, TypeError, StopIteration):
            continue
    twin = out_dir / f"{video.stem.replace('out_', 'plan_')}.json"
    return twin if twin in plans else plans[0]


def _read_plan(path: Path) -> dict:
    plan, _ = _read_json(path, "Name the plan with --plan")
    if not isinstance(plan, dict) or not isinstance(plan.get("elements", []), list):
        raise UserError(f"{path} is not a plan of eyecanndy")
    return plan


def page(out_dir: Path, video: str | None = None, plan_name: str | None = None) -> Path:
    out_dir = Path(out_dir)
    if not out_dir.is_dir():
        raise UserError(f"folder not found: {out_dir}")
    shown = _video(out_dir, video)
    with shown.open("rb") as fh:
        sha = hashlib.file_digest(fh, "sha256").hexdigest()
    plan_path = _plan(out_dir, plan_name, shown, sha)
    plan = _read_plan(plan_path)
    rel = Path(os.path.relpath(shown, out_dir)).as_posix()
    data = {"video": rel, "video_sha256": sha, "plan": plan_path.name, "fps": plan.get("fps", 30), "timeline": timeline(plan)}
    blob = json.dumps(data, ensure_ascii=False).replace("<", "\\u003c")
    out = out_dir / "review.html"
    out.write_text(
        PAGE.format(title=html.escape(out_dir.resolve().name), video=quote(rel), plan=html.escape(plan_path.name), data=blob), encoding="utf-8"
    )
    return out


def notes(notes_path: Path, plan_path: Path) -> list[dict]:
    data, _ = _read_json(Path(notes_path), "Save it with the button Download notes.json on the review page")
    plan = _read_plan(Path(plan_path))
    rows = data.get("notes") if isinstance(data, dict) else None
    if not isinstance(rows, list) or not all(isinstance(n, dict) and core._num(n.get("t")) and isinstance(n.get("text"), str) for n in rows):
        raise UserError(f"{notes_path} is not a notes.json from the review page")
    return [{"t": n["t"], "note": n["text"], "on_screen": on_screen(plan, float(n["t"]))} for n in sorted(rows, key=lambda n: n["t"])]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="eyecanndy review", description="Watch a finished edit in the browser, note what to change, and list the notes with what was on screen.")
    sub = ap.add_subparsers(dest="cmd", required=True, metavar="{page,notes}")
    p = sub.add_parser("page", help="write review.html into the folder of an edit")
    p.add_argument("out_dir", type=Path, metavar="DIR", help="the output folder of the edit")
    p.add_argument("--video", metavar="NAME", help="the video to show (default: the newest of out_rN.mp4, out_final.mp4 and final.mp4)")
    p.add_argument("--plan", metavar="NAME", help="the plan that names what is on screen (default: the one the video was built from, else the newest)")
    n = sub.add_parser("notes", help="print the notes of the page, each with what was on screen")
    n.add_argument("notes", type=Path, metavar="NOTES", help="the notes.json that the page saved")
    n.add_argument("--plan", type=Path, required=True, metavar="PLAN", help="the plan of the video, for example DIR/plan_r0.json")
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
