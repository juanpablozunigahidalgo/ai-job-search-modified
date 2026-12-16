#!/usr/bin/env python3
"""
Target Company GUI — company-first remote/hybrid search (LinkedIn).

Distinct from Job Battery (role × city):
  - Pick target employers by sector / priority / remote policy
  - Search LinkedIn with company name (+ optional role keywords)
  - Filter results client-side to profile-relevant titles
  - Open careers pages or job tabs in Chrome

  Launcher: tools/RUN_JOB_GUI_TARGET.cmd

Requires: Python 3.10+, bun on PATH.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

from chrome_open import (  # noqa: E402
    BROWSER_LABEL,
    chrome_running,
    estimate_paced_seconds,
    open_file_in_chrome,
    open_urls_in_chrome,
)
from job_links_html import write_checklist  # noqa: E402

RUNS = ROOT / "job_scraper" / "target_company_runs"
CATALOG = ROOT / "job_scraper" / "target_companies.json"
CLI_LINKEDIN = ROOT / ".agents" / "skills" / "linkedin-search" / "cli" / "src" / "cli.ts"

SECTOR_LABELS = {
    "genai": "IA / GenAI",
    "fintech": "Fintech / Banca",
    "cloud": "Cloud / Datos",
    "saas": "SaaS B2B",
    "industrial": "Industrial / Salud / Consultoría",
}
PRIORITY_ORDER = {"high": 0, "medium": 1, "low": 2}
REMOTE_LABELS = {
    "remote-first": "100% remoto",
    "hybrid-eu": "Remote/hybrid EU",
    "onsite-hub": "Hub / híbrido",
}

def _hidden_run_kwargs() -> dict:
    kw: dict = {
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
    }
    if sys.platform == "win32":
        kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = 0
        kw["startupinfo"] = si
    return kw


def normalize_company_token(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", name.lower())


def title_matches_roles(title: str, roles: list[str]) -> bool:
    t = (title or "").lower()
    if not t:
        return False
    for role in roles:
        parts = [p for p in re.split(r"\s+", role.lower()) if len(p) > 2]
        if not parts:
            continue
        if all(p in t for p in parts[:2]) or role.lower() in t:
            return True
    # Broad AI/architect net so company_only mode still surfaces relevant jobs
    needles = (
        "ai ",
        " ai",
        "genai",
        "generative",
        "llm",
        "mlops",
        "machine learning",
        "solutions architect",
        "solution architect",
        "forward deployed",
        "applied ai",
        "agentic",
        "data scientist",
        "ml engineer",
        "platform engineer",
    )
    return any(n in t for n in needles)


class TargetCompanyGUI(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("Target Companies — Remote/Hybrid EU (LinkedIn)")
        self.geometry("1280x820")
        self.minsize(1020, 680)

        self.catalog: dict = {}
        self.company_vars: dict[str, tk.BooleanVar] = {}
        self.loc_vars: dict[str, tk.BooleanVar] = {}
        self.role_vars: dict[str, tk.BooleanVar] = {}
        self.jobs: list[dict] = []
        self.filtered: list[dict] = []
        self._sort_col: str | None = None
        self._sort_desc = False

        self._build()
        self.load_catalog()

    def _build(self) -> None:
        style = ttk.Style(self)
        try:
            style.theme_use("vista" if sys.platform == "win32" else "clam")
        except tk.TclError:
            pass

        top = ttk.Frame(self, padding=8)
        top.pack(fill=tk.X)
        ttk.Label(
            top,
            text="Company-first search · LinkedIn guest CLI · perfil AI Solutions Architect / GenAI / Fintech",
            font=("Segoe UI", 11),
        ).pack(side=tk.LEFT)
        ttk.Button(top, text="↗ Job Battery LinkedIn", command=self._open_battery).pack(side=tk.RIGHT, padx=4)

        self.nb = ttk.Notebook(self)
        self.nb.pack(fill=tk.BOTH, expand=True, padx=8, pady=4)
        self.tab_run = ttk.Frame(self.nb)
        self.tab_results = ttk.Frame(self.nb)
        self.nb.add(self.tab_run, text="1. Empresas & búsqueda")
        self.nb.add(self.tab_results, text="2. Resultados")

        self._build_run_tab()
        self._build_results_tab()

        self.status = ttk.Label(self, text="Listo", anchor=tk.W, padding=(8, 4))
        self.status.pack(fill=tk.X)

    def _build_run_tab(self) -> None:
        filters = ttk.Frame(self.tab_run, padding=8)
        filters.pack(fill=tk.X)
        ttk.Label(filters, text="Sector").pack(side=tk.LEFT)
        self.sector_filter = tk.StringVar(value="all")
        ttk.Combobox(
            filters,
            textvariable=self.sector_filter,
            values=["all", *SECTOR_LABELS.keys()],
            width=14,
            state="readonly",
        ).pack(side=tk.LEFT, padx=4)
        ttk.Label(filters, text="Prioridad").pack(side=tk.LEFT, padx=(10, 0))
        self.priority_filter = tk.StringVar(value="all")
        ttk.Combobox(
            filters,
            textvariable=self.priority_filter,
            values=["all", "high", "medium", "low"],
            width=10,
            state="readonly",
        ).pack(side=tk.LEFT, padx=4)
        ttk.Label(filters, text="Remote").pack(side=tk.LEFT, padx=(10, 0))
        self.remote_filter = tk.StringVar(value="all")
        ttk.Combobox(
            filters,
            textvariable=self.remote_filter,
            values=["all", "remote-first", "hybrid-eu"],
            width=12,
            state="readonly",
        ).pack(side=tk.LEFT, padx=4)
        ttk.Button(filters, text="Aplicar filtros UI", command=self._rebuild_company_list).pack(side=tk.LEFT, padx=8)
        ttk.Button(filters, text="High on", command=lambda: self._set_priority_enabled("high", True)).pack(
            side=tk.LEFT, padx=2
        )
        ttk.Button(filters, text="Todas off", command=lambda: self._set_all_companies(False)).pack(side=tk.LEFT, padx=2)
        ttk.Button(filters, text="Guardar catálogo", command=self.save_catalog).pack(side=tk.RIGHT, padx=2)

        body = ttk.Panedwindow(self.tab_run, orient=tk.HORIZONTAL)
        body.pack(fill=tk.BOTH, expand=True, padx=8, pady=4)

        left = ttk.Frame(body)
        right = ttk.Frame(body)
        body.add(left, weight=3)
        body.add(right, weight=2)

        ttk.Label(left, text="Empresas target", font=("Segoe UI", 10, "bold")).pack(anchor=tk.W)
        self.companies_count_lbl = ttk.Label(left, text="")
        self.companies_count_lbl.pack(anchor=tk.W)
        wrap = ttk.Frame(left)
        wrap.pack(fill=tk.BOTH, expand=True)
        self.companies_canvas, self.companies_inner = self._make_scrollable(wrap)

        ttk.Label(right, text="Roles (filtro de títulos)", font=("Segoe UI", 10, "bold")).pack(anchor=tk.W)
        roles_btns = ttk.Frame(right)
        roles_btns.pack(fill=tk.X)
        ttk.Button(roles_btns, text="Todos on", command=lambda: self._set_all_roles(True)).pack(side=tk.LEFT, padx=2)
        ttk.Button(roles_btns, text="Todos off", command=lambda: self._set_all_roles(False)).pack(side=tk.LEFT, padx=2)
        roles_wrap = ttk.Frame(right)
        roles_wrap.pack(fill=tk.BOTH, expand=True)
        self.roles_canvas, self.roles_inner = self._make_scrollable(roles_wrap)

        ttk.Label(right, text="Ubicaciones LinkedIn", font=("Segoe UI", 10, "bold")).pack(anchor=tk.W, pady=(8, 0))
        locs_wrap = ttk.Frame(right)
        locs_wrap.pack(fill=tk.BOTH, expand=True)
        self.locs_canvas, self.locs_inner = self._make_scrollable(locs_wrap)

        opts = ttk.LabelFrame(self.tab_run, text="Búsqueda LinkedIn", padding=8)
        opts.pack(fill=tk.X, padx=8, pady=4)

        ttk.Label(opts, text="Modo").pack(side=tk.LEFT)
        self.search_mode = tk.StringVar(value="company_only")
        ttk.Combobox(
            opts,
            textvariable=self.search_mode,
            values=["company_only", "company_x_roles"],
            width=16,
            state="readonly",
        ).pack(side=tk.LEFT, padx=4)
        ttk.Label(opts, text="Workplace").pack(side=tk.LEFT, padx=(10, 0))
        self.mode = tk.StringVar(value="remote")
        ttk.Combobox(
            opts,
            textvariable=self.mode,
            values=["remote", "hybrid", "onsite"],
            width=10,
            state="readonly",
        ).pack(side=tk.LEFT, padx=4)
        ttk.Label(opts, text="Días").pack(side=tk.LEFT, padx=(10, 0))
        self.jobage = tk.StringVar(value="14")
        ttk.Combobox(
            opts, textvariable=self.jobage, values=["1", "3", "7", "14", "30"], width=5, state="readonly"
        ).pack(side=tk.LEFT, padx=4)
        ttk.Label(opts, text="Límite").pack(side=tk.LEFT, padx=(10, 0))
        self.limit = tk.StringVar(value="8")
        ttk.Entry(opts, textvariable=self.limit, width=5).pack(side=tk.LEFT, padx=4)
        ttk.Label(opts, text="Delay ms").pack(side=tk.LEFT, padx=(10, 0))
        self.delay_ms = tk.StringVar(value="1200")
        ttk.Entry(opts, textvariable=self.delay_ms, width=6).pack(side=tk.LEFT, padx=4)

        self.run_btn = ttk.Button(opts, text="▶ Buscar en empresas", command=self.start_search)
        self.run_btn.pack(side=tk.LEFT, padx=12)
        ttk.Button(opts, text="Abrir careers (seleccionadas)", command=self.open_careers).pack(side=tk.LEFT, padx=4)

        ttk.Label(
            self.tab_run,
            text="company_only = 1 query/empresa (recomendado). company_x_roles = empresa×rol (más 429 risk).",
            foreground="#555",
        ).pack(anchor=tk.W, padx=8)

        self.log = tk.Text(self.tab_run, height=9, wrap=tk.WORD, state=tk.DISABLED)
        self.log.pack(fill=tk.BOTH, expand=True, padx=8, pady=8)

    def _build_results_tab(self) -> None:
        bar = ttk.Frame(self.tab_results, padding=8)
        bar.pack(fill=tk.X)
        ttk.Label(bar, text="Filtro").pack(side=tk.LEFT)
        self.result_filter = tk.StringVar()
        ent = ttk.Entry(bar, textvariable=self.result_filter, width=40)
        ent.pack(side=tk.LEFT, padx=4)
        ent.bind("<KeyRelease>", lambda _e: self.apply_result_filter())
        ttk.Button(bar, text="⚡ Lista HTML (rápida)", command=self.open_checklist_html).pack(side=tk.LEFT, padx=4)
        ttk.Button(bar, text="1) Login LinkedIn", command=self.open_linkedin_login).pack(side=tk.LEFT, padx=4)
        ttk.Button(bar, text="Chrome lento…", command=self.open_selected).pack(side=tk.LEFT, padx=4)
        ttk.Button(bar, text="■ Parar", command=self.cancel_chrome_open).pack(side=tk.LEFT, padx=2)
        ttk.Button(bar, text="Cargar JSON…", command=self.load_json_dialog).pack(side=tk.LEFT, padx=4)
        ttk.Button(bar, text="Export CSV…", command=self.export_csv).pack(side=tk.LEFT, padx=4)

        pace = ttk.Frame(self.tab_results, padding=(8, 0))
        pace.pack(fill=tk.X)
        ttk.Label(pace, text="Ritmo").pack(side=tk.LEFT)
        self.open_mode = tk.StringVar(value="paced")
        ttk.Combobox(
            pace, textvariable=self.open_mode, values=["paced", "burst"], width=8, state="readonly"
        ).pack(side=tk.LEFT, padx=4)
        ttk.Label(pace, text="Seg. entre tabs").pack(side=tk.LEFT, padx=(8, 0))
        self.tab_delay = tk.StringVar(value="3.0")
        ttk.Entry(pace, textvariable=self.tab_delay, width=5).pack(side=tk.LEFT, padx=4)
        ttk.Label(
            pace,
            text="Lista HTML: ✕ sin abrir · Abrir 10/20 · progreso recordado al reabrir el mismo archivo.",
            foreground="#555",
        ).pack(side=tk.LEFT, padx=8)
        self._chrome_cancel = False
        self._chrome_busy = False

        cols = ("company", "title", "location", "date", "priority", "sector", "query")
        self.tree = ttk.Treeview(self.tab_results, columns=cols, show="headings", selectmode="extended")
        headings = {
            "company": "Empresa",
            "title": "Título",
            "location": "Ubicación",
            "date": "Fecha",
            "priority": "Prio",
            "sector": "Sector",
            "query": "Query",
        }
        widths = {"company": 140, "title": 280, "location": 160, "date": 90, "priority": 60, "sector": 90, "query": 160}
        for c in cols:
            self.tree.heading(c, text=headings[c], command=lambda col=c: self._sort_by(col))
            self.tree.column(c, width=widths[c], stretch=(c in ("title", "query")))
        sb = ttk.Scrollbar(self.tab_results, orient=tk.VERTICAL, command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(8, 0), pady=8)
        sb.pack(side=tk.RIGHT, fill=tk.Y, pady=8, padx=(0, 8))
        self.tree.bind("<Double-1>", lambda _e: self.open_selected())

    def _make_scrollable(self, parent: ttk.Frame) -> tuple[tk.Canvas, ttk.Frame]:
        sb = ttk.Scrollbar(parent, orient=tk.VERTICAL)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        canvas = tk.Canvas(parent, highlightthickness=0, borderwidth=0)
        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        inner = ttk.Frame(canvas)
        win_id = canvas.create_window((0, 0), window=inner, anchor="nw")
        canvas.configure(yscrollcommand=sb.set)
        sb.configure(command=canvas.yview)

        def _sync(_e=None) -> None:
            canvas.configure(scrollregion=canvas.bbox("all") or (0, 0, 0, 0))

        def _width(event) -> None:
            canvas.itemconfigure(win_id, width=max(1, int(event.width)))

        inner.bind("<Configure>", _sync)
        canvas.bind("<Configure>", _width)

        def _wheel(event) -> str:
            delta = int(getattr(event, "delta", 0) or 0)
            if not delta:
                return "break"
            steps = -1 * delta if abs(delta) < 50 else int(-1 * (delta / 120))
            canvas.yview_scroll(steps, "units")
            return "break"

        def _bind(_e=None) -> None:
            canvas.bind_all("<MouseWheel>", _wheel)

        def _unbind(_e=None) -> None:
            canvas.unbind_all("<MouseWheel>")

        for w in (canvas, inner, parent):
            w.bind("<Enter>", _bind)
            w.bind("<Leave>", _unbind)
        return canvas, inner

    def log_line(self, msg: str) -> None:
        def _() -> None:
            self.log.configure(state=tk.NORMAL)
            self.log.insert(tk.END, msg + "\n")
            self.log.see(tk.END)
            self.log.configure(state=tk.DISABLED)

        self.after(0, _)

    def _open_battery(self) -> None:
        script = ROOT / "tools" / "job_battery_gui.py"
        exe = sys.executable
        if sys.platform == "win32":
            pyw = Path(exe).with_name("pythonw.exe")
            if pyw.is_file():
                exe = str(pyw)
        subprocess.Popen([exe, str(script), "--portal", "linkedin"], cwd=str(ROOT))

    def load_catalog(self) -> None:
        if not CATALOG.exists():
            messagebox.showerror("Catálogo", f"No encuentro {CATALOG}")
            return
        self.catalog = json.loads(CATALOG.read_text(encoding="utf-8-sig"))
        defaults = self.catalog.get("defaults") or {}
        if defaults.get("jobage"):
            self.jobage.set(str(defaults["jobage"]))
        if defaults.get("limit"):
            self.limit.set(str(defaults["limit"]))
        if defaults.get("mode"):
            self.mode.set(str(defaults["mode"]))
        if defaults.get("delay_ms"):
            self.delay_ms.set(str(defaults["delay_ms"]))
        if defaults.get("search_mode"):
            self.search_mode.set(str(defaults["search_mode"]))
        self._rebuild_roles()
        self._rebuild_locations()
        self._rebuild_company_list()
        self.status.config(text=f"Catálogo: {len(self.catalog.get('companies') or [])} empresas")

    def save_catalog(self) -> None:
        for c in self.catalog.get("companies") or []:
            cid = str(c.get("id"))
            if cid in self.company_vars:
                c["enabled"] = bool(self.company_vars[cid].get())
        for loc in self.catalog.get("locations") or []:
            lid = str(loc.get("id"))
            if lid in self.loc_vars:
                loc["enabled"] = bool(self.loc_vars[lid].get())
        # Persist which global role keywords are active as defaults note only
        active_roles = [r for r, v in self.role_vars.items() if v.get()]
        self.catalog["role_keywords"] = active_roles or self.catalog.get("role_keywords")
        defaults = self.catalog.setdefault("defaults", {})
        defaults["jobage"] = int(self.jobage.get() or 14)
        defaults["limit"] = int(self.limit.get() or 8)
        defaults["mode"] = self.mode.get()
        defaults["delay_ms"] = int(self.delay_ms.get() or 1200)
        defaults["search_mode"] = self.search_mode.get()
        CATALOG.write_text(json.dumps(self.catalog, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        self.status.config(text=f"Guardado → {CATALOG.name}")
        messagebox.showinfo("Catálogo", f"Guardado en\n{CATALOG}")

    def _rebuild_roles(self) -> None:
        for child in self.roles_inner.winfo_children():
            child.destroy()
        self.role_vars = {}
        for role in self.catalog.get("role_keywords") or []:
            var = tk.BooleanVar(value=True)
            self.role_vars[role] = var
            row = ttk.Frame(self.roles_inner)
            row.pack(fill=tk.X, anchor=tk.W)
            ttk.Checkbutton(row, variable=var, text=role).pack(side=tk.LEFT, anchor=tk.W)

    def _rebuild_locations(self) -> None:
        for child in self.locs_inner.winfo_children():
            child.destroy()
        self.loc_vars = {}
        for loc in self.catalog.get("locations") or []:
            lid = str(loc.get("id") or loc.get("label"))
            var = tk.BooleanVar(value=bool(loc.get("enabled")))
            self.loc_vars[lid] = var
            row = ttk.Frame(self.locs_inner)
            row.pack(fill=tk.X, anchor=tk.W)
            ttk.Checkbutton(row, variable=var, text=str(loc.get("label") or lid)).pack(side=tk.LEFT)

    def _company_passes_filters(self, c: dict) -> bool:
        sector = self.sector_filter.get()
        if sector != "all" and c.get("sector") != sector:
            return False
        pr = self.priority_filter.get()
        if pr != "all" and c.get("priority") != pr:
            return False
        rem = self.remote_filter.get()
        if rem != "all" and c.get("remote") != rem:
            return False
        return True

    def _rebuild_company_list(self) -> None:
        # Preserve enable state across rebuilds
        prev = {cid: v.get() for cid, v in self.company_vars.items()}
        for child in self.companies_inner.winfo_children():
            child.destroy()
        self.company_vars = {}
        companies = list(self.catalog.get("companies") or [])
        companies.sort(
            key=lambda c: (
                PRIORITY_ORDER.get(str(c.get("priority")), 9),
                str(c.get("sector") or ""),
                str(c.get("name") or ""),
            )
        )
        shown = 0
        for c in companies:
            if not self._company_passes_filters(c):
                continue
            cid = str(c.get("id") or c.get("name"))
            enabled_default = bool(c.get("enabled"))
            var = tk.BooleanVar(value=prev.get(cid, enabled_default))
            self.company_vars[cid] = var
            row = ttk.Frame(self.companies_inner)
            row.pack(fill=tk.X, anchor=tk.W, pady=1)
            ttk.Checkbutton(row, variable=var, command=self._update_company_count).pack(side=tk.LEFT)
            sector = SECTOR_LABELS.get(str(c.get("sector")), str(c.get("sector")))
            remote = REMOTE_LABELS.get(str(c.get("remote")), str(c.get("remote")))
            label = f"[{c.get('priority')}] {c.get('name')}  ·  {sector}  ·  {remote}"
            ttk.Label(row, text=label).pack(side=tk.LEFT)
            why = str(c.get("why") or "")
            if why:
                ttk.Label(row, text=f" — {why[:70]}", foreground="#666").pack(side=tk.LEFT)
            shown += 1
        self._update_company_count()
        self.companies_canvas.update_idletasks()
        self.companies_canvas.configure(scrollregion=self.companies_canvas.bbox("all") or (0, 0, 0, 0))
        self.status.config(text=f"Mostrando {shown} empresas (filtros UI)")

    def _update_company_count(self) -> None:
        n = sum(1 for v in self.company_vars.values() if v.get())
        self.companies_count_lbl.config(text=f"{n}/{len(self.company_vars)} seleccionadas en vista")

    def _set_all_companies(self, value: bool) -> None:
        for v in self.company_vars.values():
            v.set(value)
        self._update_company_count()

    def _set_priority_enabled(self, priority: str, value: bool) -> None:
        by_id = {str(c.get("id")): c for c in self.catalog.get("companies") or []}
        for cid, var in self.company_vars.items():
            c = by_id.get(cid) or {}
            if c.get("priority") == priority:
                var.set(value)
        self._update_company_count()

    def _set_all_roles(self, value: bool) -> None:
        for v in self.role_vars.values():
            v.set(value)

    def selected_companies(self) -> list[dict]:
        by_id = {str(c.get("id")): c for c in self.catalog.get("companies") or []}
        out = []
        for cid, var in self.company_vars.items():
            if var.get() and cid in by_id:
                out.append(by_id[cid])
        return out

    def selected_locations(self) -> list[str]:
        labels = []
        for loc in self.catalog.get("locations") or []:
            lid = str(loc.get("id"))
            if self.loc_vars.get(lid) and self.loc_vars[lid].get():
                labels.append(str(loc.get("label")))
        return labels

    def selected_roles(self) -> list[str]:
        return [r for r, v in self.role_vars.items() if v.get()]

    def open_linkedin_login(self) -> None:
        messagebox.showinfo(
            "LinkedIn login",
            "1) Inicia sesión en Chrome\n"
            "2) Deja Chrome abierto\n"
            "3) Usa «Abrir de a poco» (3s entre pestañas)\n\n"
            "Abrir muchas pestañas de golpe = HTTP 429.",
        )
        try:
            open_urls_in_chrome(["https://www.linkedin.com/login"], mode="paced", tab_delay_s=0)
            self.status.config(text="Login LinkedIn → luego abre jobs de a poco")
        except Exception as e:
            messagebox.showerror(BROWSER_LABEL, str(e))

    def cancel_chrome_open(self) -> None:
        self._chrome_cancel = True
        self.status.config(text="Cancelando apertura…")

    def open_careers(self) -> None:
        urls = [str(c.get("careers")) for c in self.selected_companies() if c.get("careers")]
        if not urls:
            messagebox.showinfo("Careers", "No hay empresas seleccionadas con URL de careers.")
            return
        # Careers pages are usually not LinkedIn — still pace a bit
        try:
            delay = float(self.tab_delay.get() or "2")
        except ValueError:
            delay = 2.0
        self._open_urls_background(urls, mode="paced", delay=max(1.0, delay))

    def start_search(self) -> None:
        companies = self.selected_companies()
        locs = self.selected_locations()
        roles = self.selected_roles()
        if not companies:
            messagebox.showwarning("Búsqueda", "Selecciona al menos una empresa.")
            return
        if not locs:
            messagebox.showwarning("Búsqueda", "Selecciona al menos una ubicación.")
            return
        if not roles:
            messagebox.showwarning("Búsqueda", "Activa al menos un rol para filtrar títulos.")
            return

        mode = self.search_mode.get()
        if mode == "company_x_roles":
            n_calls = len(companies) * len(roles) * len(locs)
        else:
            n_calls = len(companies) * len(locs)

        if n_calls > 40:
            ok = messagebox.askyesno(
                "Batería grande",
                f"{n_calls} búsquedas LinkedIn. Riesgo de 429.\n"
                f"Empresas={len(companies)} · locs={len(locs)} · modo={mode}.\n¿Continuar?",
            )
            if not ok:
                return

        self.save_enabled_only_silent()
        self.run_btn.configure(state=tk.DISABLED)
        self.log.configure(state=tk.NORMAL)
        self.log.delete("1.0", tk.END)
        self.log.configure(state=tk.DISABLED)
        self.log_line(f"Start: {n_calls} searches · workplace={self.mode.get()} · delay={self.delay_ms.get()}ms")
        threading.Thread(
            target=self._run_search,
            args=(companies, locs, roles, mode),
            daemon=True,
        ).start()

    def save_enabled_only_silent(self) -> None:
        for c in self.catalog.get("companies") or []:
            cid = str(c.get("id"))
            if cid in self.company_vars:
                c["enabled"] = bool(self.company_vars[cid].get())
        try:
            CATALOG.write_text(json.dumps(self.catalog, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        except OSError:
            pass

    def _bun_env(self) -> dict:
        env = os.environ.copy()
        extras = [
            str(Path.home() / ".bun" / "bin"),
            str(Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Bun"),
        ]
        for extra in extras:
            if extra and Path(extra).exists() and extra not in env.get("PATH", ""):
                env["PATH"] = extra + os.pathsep + env.get("PATH", "")
        return env

    def _run_one(self, bun: str, env: dict, query: str, loc: str, jobage: int, mode: str, limit: int) -> list[dict]:
        cmd = [
            bun,
            "run",
            str(CLI_LINKEDIN),
            "search",
            "-q",
            query,
            "-l",
            loc,
            "--jobage",
            str(jobage),
            "--limit",
            str(limit),
            "--remote",
            mode,
            "--format",
            "json",
        ]
        proc = subprocess.run(cmd, cwd=str(ROOT), env=env, timeout=120, **_hidden_run_kwargs())
        if proc.returncode != 0:
            self.log_line(f"   error: {(proc.stderr or proc.stdout)[:220]}")
            return []
        try:
            payload = json.loads(proc.stdout)
            return payload.get("results") or []
        except json.JSONDecodeError:
            self.log_line("   JSON parse fail")
            return []

    def _run_search(self, companies: list[dict], locs: list[str], roles: list[str], search_mode: str) -> None:
        stamp = datetime.now().strftime("%Y%m%d_%H%M")
        RUNS.mkdir(parents=True, exist_ok=True)
        out_jsonl = RUNS / f"target_{stamp}.jsonl"
        out_unique = RUNS / f"target_{stamp}_unique.json"
        jobage = int(self.jobage.get() or 14)
        limit = int(self.limit.get() or 8)
        mode = self.mode.get()
        delay = max(0, int(self.delay_ms.get() or 0)) / 1000.0
        env = self._bun_env()
        bun = "bun"
        seen: dict[str, dict] = {}
        meta_by_name = {normalize_company_token(str(c.get("name"))): c for c in companies}

        # Build query plan
        plan: list[tuple[dict, str, str]] = []  # company, query, loc
        if search_mode == "company_x_roles":
            for c in companies:
                for role in roles:
                    for loc in locs:
                        plan.append((c, f'{c.get("name")} {role}', loc))
        else:
            for c in companies:
                for loc in locs:
                    plan.append((c, str(c.get("name")), loc))

        total = len(plan)
        try:
            for i, (company, query, loc) in enumerate(plan, start=1):
                self.log_line(f"[{i}/{total}] {query} | {loc}")
                try:
                    rows = self._run_one(bun, env, query, loc, jobage, mode, limit)
                except FileNotFoundError:
                    self.log_line("ERROR: bun no está en PATH.")
                    self.after(0, lambda: self.run_btn.configure(state=tk.NORMAL))
                    return
                except subprocess.TimeoutExpired:
                    self.log_line("   timeout")
                    continue

                company_roles = list(company.get("roles") or []) or roles
                filter_roles = list(dict.fromkeys(roles + company_roles))
                added = 0
                with out_jsonl.open("a", encoding="utf-8") as fh:
                    for r in rows:
                        title = str(r.get("title") or "")
                        company_name = str(r.get("company") or "")
                        # Prefer exact-ish company match; still keep if title is relevant
                        tok = normalize_company_token(company_name)
                        target_tok = normalize_company_token(str(company.get("name")))
                        company_ok = target_tok in tok or tok in target_tok or target_tok[:6] in tok
                        role_ok = title_matches_roles(title, filter_roles)
                        if not role_ok:
                            continue
                        if search_mode == "company_only" and not company_ok:
                            # LinkedIn often returns "similar" — keep only close company matches
                            continue
                        jid = str(r.get("id") or "")
                        if not jid:
                            continue
                        meta = meta_by_name.get(target_tok) or company
                        obj = {
                            "id": f"linkedin:{jid}",
                            "title": title,
                            "company": company_name,
                            "location": r.get("location"),
                            "date": r.get("date"),
                            "url": r.get("url"),
                            "query": query,
                            "searchLocation": loc,
                            "workplace": mode,
                            "source": "linkedin",
                            "target_company": company.get("name"),
                            "priority": meta.get("priority"),
                            "sector": meta.get("sector"),
                            "careers": meta.get("careers"),
                        }
                        fh.write(json.dumps(obj, ensure_ascii=False) + "\n")
                        if obj["id"] not in seen:
                            seen[obj["id"]] = obj
                            added += 1
                self.log_line(f"   raw={len(rows)} kept=+{added} unique={len(seen)}")
                if delay and i < total:
                    time.sleep(delay)
        except Exception as e:
            self.log_line(f"FATAL: {e}")
            self.after(0, lambda: self.run_btn.configure(state=tk.NORMAL))
            return

        unique = list(seen.values())
        unique.sort(
            key=lambda j: (
                PRIORITY_ORDER.get(str(j.get("priority")), 9),
                str(j.get("company") or ""),
                str(j.get("title") or ""),
            )
        )
        out_unique.write_text(json.dumps(unique, ensure_ascii=False, indent=2), encoding="utf-8")
        self.log_line(f"DONE unique={len(unique)} → {out_unique.name}")

        def finish() -> None:
            self.run_btn.configure(state=tk.NORMAL)
            self.jobs = unique
            self.apply_result_filter()
            self.nb.select(self.tab_results)
            messagebox.showinfo("Listo", f"{len(unique)} jobs relevantes.\nCargados en Resultados.")

        self.after(0, finish)

    def apply_result_filter(self) -> None:
        q = (self.result_filter.get() or "").strip().lower()
        if not q:
            self.filtered = list(self.jobs)
        else:
            self.filtered = [
                j
                for j in self.jobs
                if q in str(j.get("title", "")).lower()
                or q in str(j.get("company", "")).lower()
                or q in str(j.get("location", "")).lower()
                or q in str(j.get("sector", "")).lower()
            ]
        self._fill_tree()

    def _fill_tree(self) -> None:
        self.tree.delete(*self.tree.get_children())
        for i, j in enumerate(self.filtered):
            self.tree.insert(
                "",
                tk.END,
                iid=str(i),
                values=(
                    j.get("company") or "",
                    j.get("title") or "",
                    j.get("location") or "",
                    j.get("date") or "",
                    j.get("priority") or "",
                    j.get("sector") or "",
                    j.get("query") or "",
                ),
            )
        self.status.config(text=f"{len(self.filtered)}/{len(self.jobs)} resultados")

    def _sort_by(self, col: str) -> None:
        if self._sort_col == col:
            self._sort_desc = not self._sort_desc
        else:
            self._sort_col = col
            self._sort_desc = False
        key_map = {
            "company": "company",
            "title": "title",
            "location": "location",
            "date": "date",
            "priority": "priority",
            "sector": "sector",
            "query": "query",
        }
        field = key_map[col]

        def sort_key(j: dict):
            if field == "priority":
                return PRIORITY_ORDER.get(str(j.get("priority")), 9)
            return str(j.get(field) or "").lower()

        self.filtered.sort(key=sort_key, reverse=self._sort_desc)
        self._fill_tree()

    def _open_urls_background(self, urls: list[str], mode: str, delay: float) -> None:
        if self._chrome_busy:
            messagebox.showinfo(BROWSER_LABEL, "Ya hay una apertura en curso. Pulsa Parar o espera.")
            return
        if not urls:
            return
        if not chrome_running() and len(urls) > 1:
            messagebox.showinfo(
                "Antes de abrir varios",
                "Chrome no está abierto.\n"
                "Mejor: «1) Login LinkedIn» → inicia sesión → luego abre de a poco.",
            )
        est = estimate_paced_seconds(len(urls), delay) if mode == "paced" else len(urls)
        self._chrome_busy = True
        self._chrome_cancel = False
        self.status.config(text=f"Abriendo {len(urls)} · {mode} · ~{est}s")

        def work() -> None:
            try:

                def prog(msg: str) -> None:
                    self.after(0, lambda m=msg: self.status.config(text=m))

                n = open_urls_in_chrome(
                    urls,
                    mode=mode,
                    tab_delay_s=delay,
                    progress=prog,
                    should_stop=lambda: self._chrome_cancel,
                )

                def done() -> None:
                    self._chrome_busy = False
                    self._chrome_cancel = False
                    self.status.config(text=f"Listo: {len(urls)} URLs · pasos={n}")

                self.after(0, done)
            except Exception as e:
                err = str(e)

                def fail() -> None:
                    self._chrome_busy = False
                    self._chrome_cancel = False
                    messagebox.showerror(BROWSER_LABEL, err)

                self.after(0, fail)

        threading.Thread(target=work, daemon=True).start()

    def open_checklist_html(self) -> None:
        selected = []
        for iid in self.tree.selection():
            try:
                selected.append(self.filtered[int(iid)])
            except (IndexError, ValueError):
                pass
        rows = selected or self.filtered or self.jobs
        jobs = [j for j in rows if str(j.get("url") or "").startswith("http")]
        if not jobs:
            messagebox.showinfo("Vacío", "No hay jobs con URL.")
            return
        path = write_checklist(
            jobs,
            RUNS,
            title="Target companies checklist",
            prefix="checklist_target",
        )
        used_chrome = open_file_in_chrome(path, new_window=True)
        where = "Chrome" if used_chrome else "navegador default"
        self.status.config(text=f"Checklist en {where}: {len(jobs)} → {path.name}")

    def open_selected(self) -> None:
        sel = self.tree.selection()
        if not sel:
            messagebox.showinfo("Abrir", "Selecciona una o más filas.")
            return
        urls = []
        for iid in sel:
            try:
                j = self.filtered[int(iid)]
            except (IndexError, ValueError):
                continue
            if j.get("url"):
                urls.append(str(j["url"]))
        if not urls:
            return
        mode = (self.open_mode.get() or "paced").strip().lower()
        try:
            delay = float(self.tab_delay.get() or "3")
        except ValueError:
            delay = 3.0
        if len(urls) == 1:
            try:
                open_urls_in_chrome(urls, mode="paced", tab_delay_s=0)
                self.status.config(text=f"{BROWSER_LABEL}: 1 tab")
            except Exception as e:
                messagebox.showerror(BROWSER_LABEL, str(e))
            return
        self._open_urls_background(urls, mode=mode, delay=max(0.0, delay))

    def load_json_dialog(self) -> None:
        path = filedialog.askopenfilename(
            title="Cargar resultados",
            initialdir=str(RUNS if RUNS.exists() else ROOT),
            filetypes=[("JSON", "*.json"), ("All", "*.*")],
        )
        if not path:
            return
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
        if isinstance(data, dict) and "results" in data:
            data = data["results"]
        if not isinstance(data, list):
            messagebox.showerror("JSON", "Se esperaba una lista de jobs")
            return
        self.jobs = [j for j in data if isinstance(j, dict)]
        self.apply_result_filter()
        self.nb.select(self.tab_results)

    def export_csv(self) -> None:
        if not self.filtered:
            messagebox.showinfo("CSV", "No hay resultados.")
            return
        path = filedialog.asksaveasfilename(
            defaultextension=".csv",
            initialdir=str(RUNS),
            filetypes=[("CSV", "*.csv")],
        )
        if not path:
            return
        import csv

        fields = ["company", "title", "location", "date", "priority", "sector", "url", "query", "target_company"]
        with open(path, "w", encoding="utf-8", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
            w.writeheader()
            for j in self.filtered:
                w.writerow(j)
        self.status.config(text=f"CSV → {path}")


def main() -> None:
    app = TargetCompanyGUI()
    app.mainloop()


if __name__ == "__main__":
    main()
