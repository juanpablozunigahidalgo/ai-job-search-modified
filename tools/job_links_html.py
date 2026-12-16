#!/usr/bin/env python3
"""
Fast local HTML checklist for job URLs.

- Stable filename + list_id so closing/reopening remembers discarded/opened jobs.
- Skip (X) dismisses without opening.
- Batch open next 10 / 20 tabs.
"""
from __future__ import annotations

import html as html_lib
import json
from datetime import datetime
from pathlib import Path


def _esc(value: object) -> str:
    return html_lib.escape(str(value or ""), quote=True)


def build_checklist_html(
    jobs: list[dict],
    *,
    title: str = "Job checklist",
    list_id: str | None = None,
) -> str:
    """Return a self-contained HTML checklist page."""
    rows: list[str] = []
    n = 0
    for i, j in enumerate(jobs):
        url = str(j.get("url") or "").strip()
        if not url.startswith("http"):
            continue
        n += 1
        jid = _esc(j.get("id") or f"row-{i}")
        title_t = _esc(j.get("title") or "(sin título)")
        company = _esc(j.get("company") or "")
        loc = _esc(j.get("location") or "")
        date = _esc(j.get("date") or "")
        query = _esc(j.get("query") or j.get("target_company") or "")
        sector = _esc(j.get("sector") or "")
        priority = _esc(j.get("priority") or "")
        meta_bits = [b for b in (company, loc, date, query, sector, priority) if b]
        meta = " · ".join(meta_bits)
        rows.append(
            f'<li class="job" data-id="{jid}" data-url="{_esc(url)}">'
            f'<button type="button" class="open" data-act="open" title="Abrir en pestaña y quitar">Abrir</button>'
            f'<button type="button" class="skip" data-act="skip" title="No me interesa — quitar sin abrir">✕</button>'
            f'<div class="body" data-act="open">'
            f'<div class="t">{title_t}</div>'
            f'<div class="m">{meta}</div></div></li>'
        )

    lid = list_id or f"jobs-{datetime.now():%Y%m%d%H%M%S}"

    return f"""<!DOCTYPE html>
<html lang="es"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{_esc(title)} ({n})</title>
<style>
:root {{
  --bg:#0f1115; --card:#1a1f27; --line:#2a313c; --text:#e8eaed;
  --muted:#9aa3af; --accent:#4ea1ff; --danger:#ff6b6b; --ok:#3dd68c;
}}
* {{ box-sizing:border-box; }}
body {{
  margin:0; font-family:"Segoe UI",system-ui,sans-serif;
  background:var(--bg); color:var(--text);
}}
header {{
  position:sticky; top:0; z-index:5;
  background:rgba(15,17,21,.96); backdrop-filter:blur(8px);
  border-bottom:1px solid var(--line); padding:14px 18px;
}}
h1 {{ margin:0 0 6px; font-size:18px; font-weight:650; }}
.bar {{ display:flex; flex-wrap:wrap; gap:8px; align-items:center; margin-bottom:6px; }}
input[type=search] {{
  flex:1; min-width:200px; padding:10px 12px; border-radius:8px;
  border:1px solid var(--line); background:var(--card); color:var(--text);
}}
button {{
  border:1px solid var(--line); background:var(--card); color:var(--text);
  border-radius:8px; padding:8px 12px; cursor:pointer; font:inherit;
}}
button:hover {{ border-color:var(--accent); }}
button.primary {{ background:var(--accent); color:#041018; border-color:transparent; font-weight:650; }}
button.batch {{ background:#1e3a2f; border-color:#2f6b52; color:#b6f5d0; font-weight:650; }}
button.danger {{ border-color:#5a2a2a; color:#ffb4b4; }}
.stats {{ color:var(--muted); font-size:13px; }}
.stats b {{ color:var(--ok); }}
main {{ padding:12px 18px 40px; max-width:980px; margin:0 auto; }}
ul {{ list-style:none; margin:0; padding:0; display:flex; flex-direction:column; gap:8px; }}
.job {{
  display:flex; gap:8px; align-items:flex-start;
  background:var(--card); border:1px solid var(--line); border-radius:12px;
  padding:10px 12px;
}}
.job:hover {{ border-color:#3d4b5c; }}
.job .open {{
  flex:0 0 auto; background:#12324f; color:#cfe8ff; border-color:#1e4f7a;
  font-weight:650; min-width:64px;
}}
.job .skip {{
  flex:0 0 auto; min-width:40px; color:#ffb4b4; border-color:#5a2a2a;
  font-weight:700; font-size:16px; padding:8px 10px;
}}
.job .skip:hover {{ background:#3a1818; }}
.job .body {{ flex:1; cursor:pointer; min-width:0; }}
.job .t {{ font-size:15px; font-weight:600; margin-bottom:4px; }}
.job .m {{ font-size:12px; color:var(--muted); line-height:1.35; }}
.hint {{ color:var(--muted); font-size:13px; margin:6px 0 0; line-height:1.4; }}
.empty {{ padding:40px 12px; text-align:center; color:var(--muted); }}
.toast {{
  position:fixed; right:16px; bottom:16px; background:#1e3a2f; color:#b6f5d0;
  border:1px solid #2f6b52; padding:10px 14px; border-radius:10px; display:none; z-index:9;
}}
</style>
</head><body>
<header>
  <h1>{_esc(title)}</h1>
  <div class="bar">
    <input id="q" type="search" placeholder="Filtrar título / empresa / ciudad…" autocomplete="off">
    <button type="button" class="primary" id="btnOpen1">Abrir 1</button>
    <button type="button" class="batch" id="btnOpen10">Abrir próximas 10</button>
    <button type="button" class="batch" id="btnOpen20">Abrir próximas 20</button>
    <button type="button" id="btnSkip1" title="Descartar el primero visible sin abrirlo">Descartar 1 (✕)</button>
    <button type="button" id="btnUndo">Deshacer</button>
    <button type="button" class="danger" id="btnClearDone">Reset progreso</button>
    <span class="stats"><b id="left">{n}</b> pendientes · <span id="done">0</span> hechos</span>
  </div>
  <p class="hint">
    <b>Abrir</b> o clic en el título = abre LinkedIn y quita.
    <b>✕</b> = no me gusta el título → quita <u>sin</u> abrir.
    <b>Abrir próximas 10/20</b> = tanda rápida.
    Si cierras esta página y la vuelves a abrir desde el GUI, <b>recuerda el progreso</b> (mismo archivo).
  </p>
</header>
<main>
  <ul id="list">{"".join(rows) or ""}</ul>
  <div id="empty" class="empty" hidden>Lista vacía — buen trabajo. (Reset progreso si quieres ver todo otra vez.)</div>
</main>
<div id="toast" class="toast"></div>
<script>
const LIST_ID = {json.dumps(lid)};
const STORAGE_KEY = "job_checklist_done_v2:" + LIST_ID;
const stack = [];
const BATCH_GAP_MS = 120; // tiny stagger so Chrome/LinkedIn choke less than a dump

function doneSet() {{
  try {{ return new Set(JSON.parse(localStorage.getItem(STORAGE_KEY) || "[]")); }}
  catch {{ return new Set(); }}
}}
function saveDone(set) {{
  localStorage.setItem(STORAGE_KEY, JSON.stringify([...set]));
}}
function toast(msg) {{
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.style.display = "block";
  clearTimeout(window.__toastT);
  window.__toastT = setTimeout(() => {{ el.style.display = "none"; }}, 1800);
}}
function updateStats() {{
  const left = document.querySelectorAll("#list .job").length;
  document.getElementById("left").textContent = left;
  document.getElementById("done").textContent = doneSet().size;
  document.getElementById("empty").hidden = left > 0;
  document.title = {json.dumps(title)} + " (" + left + ")";
}}
function removeJob(li, markDone=true) {{
  if (!li || !li.parentNode) return;
  const id = li.dataset.id;
  stack.push({{ id, html: li.outerHTML }});
  if (stack.length > 80) stack.shift();
  if (markDone) {{
    const s = doneSet(); s.add(id); saveDone(s);
  }}
  li.remove();
  updateStats();
}}
function openJob(li) {{
  if (!li) return;
  const url = li.dataset.url;
  if (url) window.open(url, "_blank", "noopener");
  removeJob(li, true);
}}
function skipJob(li) {{
  if (!li) return;
  removeJob(li, true);
}}
function visibleJobs() {{
  return [...document.querySelectorAll("#list .job")].filter(li => li.style.display !== "none");
}}
function firstVisible() {{
  return visibleJobs()[0] || null;
}}
function applyFilter() {{
  const q = document.getElementById("q").value.toLowerCase().trim();
  for (const li of document.querySelectorAll("#list .job")) {{
    li.style.display = !q || li.innerText.toLowerCase().includes(q) ? "" : "none";
  }}
}}
async function openNext(n) {{
  const items = visibleJobs().slice(0, n);
  if (!items.length) {{ toast("No hay pendientes visibles"); return; }}
  toast("Abriendo " + items.length + "…");
  for (let i = 0; i < items.length; i++) {{
    openJob(items[i]);
    if (i + 1 < items.length) await new Promise(r => setTimeout(r, BATCH_GAP_MS));
  }}
  toast("Listo: " + items.length + " pestañas");
}}

(function init() {{
  const done = doneSet();
  for (const li of [...document.querySelectorAll("#list .job")]) {{
    if (done.has(li.dataset.id)) li.remove();
  }}
  updateStats();
  if (done.size) toast("Progreso restaurado: " + done.size + " ya hechos");
}})();

document.getElementById("list").addEventListener("click", (e) => {{
  const btn = e.target.closest("[data-act]");
  const li = e.target.closest(".job");
  if (!li) return;
  e.preventDefault();
  e.stopPropagation();
  const act = btn ? btn.getAttribute("data-act") : "open";
  if (act === "skip") skipJob(li);
  else openJob(li);
}});
document.getElementById("btnOpen1").addEventListener("click", () => openJob(firstVisible()));
document.getElementById("btnOpen10").addEventListener("click", () => openNext(10));
document.getElementById("btnOpen20").addEventListener("click", () => openNext(20));
document.getElementById("btnSkip1").addEventListener("click", () => {{
  skipJob(firstVisible());
  toast("Descartado sin abrir");
}});
document.getElementById("btnUndo").addEventListener("click", () => {{
  const last = stack.pop();
  if (!last) {{ toast("Nada que deshacer"); return; }}
  const s = doneSet(); s.delete(last.id); saveDone(s);
  document.getElementById("list").insertAdjacentHTML("afterbegin", last.html);
  updateStats();
}});
document.getElementById("btnClearDone").addEventListener("click", () => {{
  if (!confirm("¿Borrar progreso y mostrar TODOS otra vez?")) return;
  localStorage.removeItem(STORAGE_KEY);
  location.reload();
}});
document.getElementById("q").addEventListener("input", applyFilter);
document.addEventListener("keydown", (e) => {{
  if (document.activeElement && document.activeElement.id === "q") return;
  if (e.key === "Enter") {{ e.preventDefault(); openJob(firstVisible()); }}
  if (e.key === "Delete" || e.key === "Backspace") {{
    e.preventDefault();
    skipJob(firstVisible());
  }}
  if (e.key === "1" && e.altKey) {{ e.preventDefault(); openNext(10); }}
  if (e.key === "2" && e.altKey) {{ e.preventDefault(); openNext(20); }}
}});
</script>
</body></html>
"""


def write_checklist(
    jobs: list[dict],
    out_dir: Path,
    *,
    title: str,
    prefix: str = "checklist",
    stable: bool = True,
) -> Path:
    """Write checklist HTML.

    stable=True (default): always the same path ``{prefix}_latest.html`` and the same
    ``list_id`` so Chrome localStorage remembers opened/skipped jobs after close/reopen.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    if stable:
        path = out_dir / f"{prefix}_latest.html"
        list_id = prefix
    else:
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        path = out_dir / f"{prefix}_{stamp}.html"
        list_id = f"{prefix}-{stamp}"
    # Snapshot jobs for debugging / reopen from disk
    snap = out_dir / f"{prefix}_latest_jobs.json"
    snap.write_text(json.dumps(jobs, ensure_ascii=False, indent=2), encoding="utf-8")
    path.write_text(
        build_checklist_html(jobs, title=title, list_id=list_id),
        encoding="utf-8",
    )
    return path
