#!/usr/bin/env python3
"""
Job Battery GUIs — one window per portal.

  LinkedIn:              tools/RUN_JOB_GUI_LINKEDIN.cmd
  Arbetsförmedlingen:    tools/RUN_JOB_GUI_AF.cmd
  Chooser:               tools/RUN_JOB_GUI.cmd

Why two GUIs: AF can run more titles (official API) and uses Swedish job titles;
LinkedIn stays English-first with workplace mode. Tabs open the job
directly. Nothing sends F5: a reload is what triggers HTTP 429.

Requires: Python 3.10+, bun on PATH (for Run search).
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import threading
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
    find_chrome,
    open_file_in_chrome,
    open_urls_in_chrome,
)
from job_links_html import write_checklist  # noqa: E402

RUNS = ROOT / "job_scraper" / "linkedin_runs"
AF_RUNS = ROOT / "job_scraper" / "af_runs"
CLI_LINKEDIN = ROOT / ".agents" / "skills" / "linkedin-search" / "cli" / "src" / "cli.ts"
CLI_AF = ROOT / ".agents" / "skills" / "arbetsformedlingen-search" / "cli" / "src" / "cli.ts"

PORTAL_LINKEDIN = "linkedin"
PORTAL_AF = "arbetsformedlingen"
PORTAL_LABELS = {
    PORTAL_LINKEDIN: "LinkedIn",
    PORTAL_AF: "Arbetsförmedlingen",
}


def presets_path_for(portal: str) -> Path:
    return ROOT / "job_scraper" / f"role_presets_{portal}.json"


def latest_unique() -> Path | None:
    RUNS.mkdir(parents=True, exist_ok=True)
    files = sorted(RUNS.glob("*_unique.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    return files[0] if files else None


def load_jobs(path: Path) -> list[dict]:
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if isinstance(data, dict) and "results" in data:
        data = data["results"]
    if not isinstance(data, list):
        raise ValueError("JSON must be a list of jobs")
    return [j for j in data if isinstance(j, dict)]


def _hidden_run_kwargs() -> dict:
    """Avoid flashing CMD windows on Windows when spawning bun/tasklist."""
    kw: dict = {
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
    }
    if sys.platform == "win32":
        # CREATE_NO_WINDOW = 0x08000000 — no console popup
        kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = 0  # SW_HIDE
        kw["startupinfo"] = si
    return kw


class App(tk.Tk):
    def __init__(self, portal: str = PORTAL_LINKEDIN) -> None:
        super().__init__()
        if portal not in PORTAL_LABELS:
            raise ValueError(f"Unknown portal: {portal}")
        self.portal = portal
        self.portal_label = PORTAL_LABELS[portal]
        self.presets_path = presets_path_for(portal)
        self.is_linkedin = portal == PORTAL_LINKEDIN
        self.title(f"Job Battery — {self.portal_label}")
        self.geometry("1200x720")
        self.minsize(960, 560)
        self.jobs: list[dict] = []
        self.filtered: list[dict] = []
        self.current_file: Path | None = None
        self._build()
        newest = latest_unique()
        if newest:
            self._load_path(newest)

    def _build(self) -> None:
        nb = ttk.Notebook(self)
        nb.pack(fill=tk.BOTH, expand=True, padx=8, pady=8)

        self.view = ttk.Frame(nb)
        self.run_tab = ttk.Frame(nb)
        nb.add(self.view, text="Resultados")
        nb.add(self.run_tab, text="Correr búsqueda")

        # --- Results tab ---
        top = ttk.Frame(self.view)
        top.pack(fill=tk.X, pady=(0, 4))
        ttk.Button(top, text="Abrir JSON…", command=self.open_file).pack(side=tk.LEFT)
        ttk.Button(top, text="Recargar último", command=self.reload_latest).pack(side=tk.LEFT, padx=4)
        ttk.Button(top, text="Abrir carpeta", command=lambda: os.startfile(RUNS)).pack(side=tk.LEFT, padx=4)
        ttk.Button(top, text="Exportar CSV", command=self.export_csv).pack(side=tk.LEFT, padx=4)

        top2 = ttk.Frame(self.view)
        top2.pack(fill=tk.X, pady=(0, 6))
        ttk.Button(top2, text="⚡ Lista HTML (rápida)", command=self.open_checklist_html).pack(side=tk.LEFT)
        if self.is_linkedin:
            ttk.Button(top2, text="1) Login LinkedIn", command=self.open_linkedin_login).pack(
                side=tk.LEFT, padx=8
            )
        ttk.Button(top2, text="Copiar links", command=self.copy_selected_urls).pack(side=tk.LEFT, padx=4)
        open_chrome_label = "Chrome lento…" if self.is_linkedin else "▶ Abrir en Chrome (todas)"
        ttk.Button(top2, text=open_chrome_label, command=self.open_selected_urls).pack(side=tk.LEFT, padx=8)
        if not self.is_linkedin:
            ttk.Button(top2, text="▶▶ Abrir TODOS (dump)", command=self.open_all_filtered_urls).pack(
                side=tk.LEFT, padx=4
            )
        ttk.Button(top2, text="■ Parar Chrome", command=self.cancel_chrome_open).pack(side=tk.LEFT, padx=2)

        pace = ttk.Frame(self.view)
        pace.pack(fill=tk.X, pady=(0, 4))
        ttk.Label(pace, text="Ritmo Chrome").pack(side=tk.LEFT)
        # LinkedIn: paced by default. AF can use faster burst.
        # LinkedIn: paced (anti-429). AF/Platsbanken: dump — open many tabs at once (no rate wall).
        self.open_mode = tk.StringVar(value="paced" if self.is_linkedin else "dump")
        ttk.Combobox(
            pace,
            textvariable=self.open_mode,
            values=["paced", "burst", "dump"],
            width=8,
            state="readonly",
        ).pack(side=tk.LEFT, padx=4)
        ttk.Label(pace, text="Segundos entre pestañas").pack(side=tk.LEFT, padx=(10, 0))
        self.tab_delay = tk.StringVar(value="3.0" if self.is_linkedin else "0")
        ttk.Entry(pace, textvariable=self.tab_delay, width=5).pack(side=tk.LEFT, padx=4)
        ttk.Label(
            pace,
            text=(
                "LinkedIn: paced (anti-429). AF: dump = abrir muchas pestañas de golpe (OK)."
                if self.is_linkedin
                else "AF/Platsbanken: dump recomendado — no hay freno tipo LinkedIn."
            ),
            foreground="#555",
        ).pack(side=tk.LEFT, padx=8)

        self.file_label = ttk.Label(self.view, text="Sin archivo", foreground="#666")
        self.file_label.pack(anchor=tk.W)
        tip = (
            "Lista HTML: ✕ descarta sin abrir · Abrir 10/20 = tandas · si cierras y reabres, recuerda progreso."
            if self.is_linkedin
            else "AF: geo hard-filter Göteborg/VG · roles AI estratégicos. Lista HTML o dump Chrome (todas las tabs)."
        )
        ttk.Label(self.view, text=tip, foreground="#444").pack(anchor=tk.W)
        self._chrome_cancel = False
        self._chrome_busy = False

        filt = ttk.Frame(self.view)
        filt.pack(fill=tk.X, pady=4)
        ttk.Label(filt, text="Filtro texto").pack(side=tk.LEFT)
        self.q_var = tk.StringVar()
        self.q_var.trace_add("write", lambda *_: self.apply_filter())
        ttk.Entry(filt, textvariable=self.q_var, width=28).pack(side=tk.LEFT, padx=4)

        ttk.Label(filt, text="Ciudad búsqueda").pack(side=tk.LEFT, padx=(12, 0))
        self.loc_var = tk.StringVar(value="(todas)")
        self.loc_combo = ttk.Combobox(filt, textvariable=self.loc_var, width=28, state="readonly")
        self.loc_combo.pack(side=tk.LEFT, padx=4)
        self.loc_combo.bind("<<ComboboxSelected>>", lambda *_: self.apply_filter())

        ttk.Label(filt, text="Query").pack(side=tk.LEFT, padx=(12, 0))
        self.query_var = tk.StringVar(value="(todas)")
        self.query_combo = ttk.Combobox(filt, textvariable=self.query_var, width=28, state="readonly")
        self.query_combo.pack(side=tk.LEFT, padx=4)
        self.query_combo.bind("<<ComboboxSelected>>", lambda *_: self.apply_filter())

        table_frame = ttk.Frame(self.view)
        table_frame.pack(fill=tk.BOTH, expand=True)

        cols = ("title", "company", "location", "date", "query", "source", "url")
        self.tree = ttk.Treeview(table_frame, columns=cols, show="headings", selectmode="extended")
        headings = {
            "title": ("Título", 200),
            "company": ("Empresa", 130),
            "location": ("Ubicación", 130),
            "date": ("Fecha", 80),
            "query": ("Búsqueda", 120),
            "source": ("Fuente", 110),
            "url": ("Link (clic aquí)", 220),
        }
        for c, (text, w) in headings.items():
            self.tree.heading(c, text=text, command=lambda col=c: self.sort_by(col))
            self.tree.column(c, width=w, stretch=True)
        vsb = ttk.Scrollbar(table_frame, orient=tk.VERTICAL, command=self.tree.yview)
        hsb = ttk.Scrollbar(table_frame, orient=tk.HORIZONTAL, command=self.tree.xview)
        self.tree.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")
        table_frame.rowconfigure(0, weight=1)
        table_frame.columnconfigure(0, weight=1)

        # Clic en columna Link (#7) → abrir ese job. Doble clic en cualquier lado → igual.
        self.tree.bind("<ButtonRelease-1>", self._on_tree_click)
        self.tree.bind("<Double-1>", lambda e: self.open_selected_urls())

        self.status = ttk.Label(self.view, text="0 jobs")
        self.status.pack(anchor=tk.W, pady=4)

        # --- Run tab ---
        form = ttk.Frame(self.run_tab, padding=8)
        form.pack(fill=tk.BOTH, expand=True)

        left = ttk.Frame(form)
        right = ttk.Frame(form)
        left.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(0, 8))
        right.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        # --- Roles checklist (persisted per portal) ---
        head_l = ttk.Frame(left)
        head_l.pack(fill=tk.X)
        roles_title = (
            "Roles (inglés — LinkedIn)"
            if self.is_linkedin
            else "Titlar (svenska — Platsbanken; puedes marcar más)"
        )
        ttk.Label(head_l, text=roles_title).pack(side=tk.LEFT)
        ttk.Button(head_l, text="Todos on", command=lambda: self._set_all_roles(True)).pack(side=tk.RIGHT, padx=2)
        ttk.Button(head_l, text="Todos off", command=lambda: self._set_all_roles(False)).pack(side=tk.RIGHT, padx=2)
        ttk.Button(head_l, text="Solo core+growth", command=self._enable_recommended).pack(side=tk.RIGHT, padx=2)

        roles_wrap = ttk.Frame(left)
        roles_wrap.pack(fill=tk.BOTH, expand=True)
        self.roles_canvas, self.roles_inner = self._make_scrollable(roles_wrap)

        add_row = ttk.Frame(left)
        add_row.pack(fill=tk.X, pady=4)
        ttk.Label(add_row, text="Añadir rol").pack(side=tk.LEFT)
        self.new_role_var = tk.StringVar()
        ttk.Entry(add_row, textvariable=self.new_role_var, width=28).pack(side=tk.LEFT, padx=4)
        ttk.Button(add_row, text="+ Añadir", command=self.add_custom_role).pack(side=tk.LEFT)
        ttk.Button(add_row, text="💾 Guardar lista", command=self.save_presets).pack(side=tk.LEFT, padx=8)

        head_r = ttk.Frame(right)
        head_r.pack(fill=tk.X)
        locs_title = "Ciudades (globales)" if self.is_linkedin else "Städer i Sverige"
        ttk.Label(head_r, text=locs_title).pack(side=tk.LEFT)
        if self.is_linkedin:
            ttk.Button(head_r, text="EU", command=lambda: self._set_locs_by_region("EU", True)).pack(
                side=tk.RIGHT, padx=2
            )
            ttk.Button(head_r, text="US", command=lambda: self._set_locs_by_region("US", True)).pack(
                side=tk.RIGHT, padx=2
            )
            ttk.Button(head_r, text="LA", command=lambda: self._set_locs_by_region("LA", True)).pack(
                side=tk.RIGHT, padx=2
            )
        else:
            ttk.Button(head_r, text="SE on", command=lambda: self._set_locs_by_region("SE", True)).pack(
                side=tk.RIGHT, padx=2
            )
        ttk.Button(head_r, text="Todas off", command=lambda: self._set_all_locs(False)).pack(side=tk.RIGHT, padx=2)

        locs_wrap = ttk.Frame(right)
        locs_wrap.pack(fill=tk.BOTH, expand=True)
        self.locs_canvas, self.locs_inner = self._make_scrollable(locs_wrap)
        self.locs_count_lbl = ttk.Label(right, text="")
        self.locs_count_lbl.pack(anchor=tk.W, pady=2)

        src_row = ttk.Frame(self.run_tab, padding=(8, 4))
        src_row.pack(fill=tk.X)
        ttk.Label(
            src_row,
            text=f"Fuente fija: {self.portal_label}  ·  presets → {self.presets_path.name}",
            foreground="#333",
        ).pack(side=tk.LEFT)
        other = PORTAL_LINKEDIN if not self.is_linkedin else PORTAL_AF
        other_label = PORTAL_LABELS[other]
        ttk.Button(
            src_row,
            text=f"↗ Abrir GUI {other_label}",
            command=lambda p=other: self.open_other_portal(p),
        ).pack(side=tk.RIGHT, padx=4)

        opts = ttk.Frame(self.run_tab, padding=8)
        opts.pack(fill=tk.X)
        ttk.Label(opts, text="Días").pack(side=tk.LEFT)
        self.jobage = tk.StringVar(value="14" if not self.is_linkedin else "3")
        ttk.Combobox(
            opts, textvariable=self.jobage, values=["1", "3", "7", "14", "30"], width=5, state="readonly"
        ).pack(side=tk.LEFT, padx=4)
        self.mode = tk.StringVar(value="hybrid")
        if self.is_linkedin:
            ttk.Label(opts, text="Modo (LinkedIn)").pack(side=tk.LEFT, padx=(12, 0))
            ttk.Combobox(
                opts,
                textvariable=self.mode,
                values=["hybrid", "onsite", "remote"],
                width=10,
                state="readonly",
            ).pack(side=tk.LEFT, padx=4)
        ttk.Label(opts, text="Límite / búsqueda").pack(side=tk.LEFT, padx=(12, 0))
        self.limit = tk.StringVar(value="10" if self.is_linkedin else "15")
        ttk.Entry(opts, textvariable=self.limit, width=5).pack(side=tk.LEFT, padx=4)

        self.run_btn = ttk.Button(opts, text="▶ Correr batería", command=self.start_battery)
        self.run_btn.pack(side=tk.LEFT, padx=12)
        self.roles_count_lbl = ttk.Label(opts, text="")
        self.roles_count_lbl.pack(side=tk.LEFT, padx=8)
        hint = (
            "LinkedIn: títulos en inglés, ciudades globales, mode hybrid/onsite/remote."
            if self.is_linkedin
            else "AF: batería por títulos · o usa «Explorar categorías» (Data/IT + maskinteknik) → Lista HTML."
        )
        ttk.Label(self.run_tab, text=hint, foreground="#555").pack(anchor=tk.W, padx=8)

        self.explore_vars: dict[str, tk.BooleanVar] = {}
        if not self.is_linkedin:
            explore = ttk.LabelFrame(
                self.run_tab,
                text="Explorar categorías Platsbanken (Yrke) → HTML checklist",
                padding=8,
            )
            explore.pack(fill=tk.X, padx=8, pady=(4, 0))
            cats = [
                ("data-it", "Data/IT (todo el yrkesområde)"),
                ("civil-maskin", "Civilingenjörsyrken inom maskinteknik"),
                ("ingenjor-maskin", "Ingenjörer och tekniker inom maskinteknik"),
                ("ovriga-civil", "Övriga civilingenjörsyrken"),
                ("ovriga-ingenjor", "Övriga ingenjörer och tekniker"),
            ]
            row1 = ttk.Frame(explore)
            row1.pack(fill=tk.X)
            for key, label in cats:
                var = tk.BooleanVar(value=True)
                self.explore_vars[key] = var
                ttk.Checkbutton(row1, text=label, variable=var).pack(side=tk.LEFT, padx=(0, 10))
            row2 = ttk.Frame(explore)
            row2.pack(fill=tk.X, pady=(6, 0))
            ttk.Label(row2, text="Máx. anuncios").pack(side=tk.LEFT)
            self.explore_limit = tk.StringVar(value="150")
            ttk.Entry(row2, textvariable=self.explore_limit, width=6).pack(side=tk.LEFT, padx=4)
            self.explore_days_lbl = ttk.Label(row2, text="")
            self.explore_days_lbl.pack(side=tk.LEFT, padx=(12, 4))
            self.explore_btn = ttk.Button(
                row2, text="▶ Explorar → Lista HTML + Chrome", command=self.start_af_explore
            )
            self.explore_btn.pack(side=tk.LEFT, padx=12)
            ttk.Label(
                explore,
                text="Fecha = campo Días de arriba (igual que la batería). Ciudades marcadas · HTML: ✕ descarta · Abrir TODOS (dump).",
                foreground="#555",
            ).pack(anchor=tk.W, pady=(4, 0))
            self.jobage.trace_add("write", lambda *_: self._refresh_explore_days_lbl())
            self._refresh_explore_days_lbl()

        self.log = tk.Text(self.run_tab, height=10, wrap=tk.WORD, state=tk.DISABLED)
        self.log.pack(fill=tk.BOTH, expand=True, padx=8, pady=8)

        self._sort_col = None
        self._sort_desc = False
        self.role_vars: dict[str, tk.BooleanVar] = {}
        self.loc_vars: dict[str, tk.BooleanVar] = {}
        self.presets: dict = {"roles": [], "locations": [], "defaults": {}}
        self.load_presets_into_ui()

    def _make_scrollable(self, parent: ttk.Frame) -> tuple[tk.Canvas, ttk.Frame]:
        """Canvas + inner frame with visible scrollbar and mouse-wheel scroll."""
        # Pack scrollbar first so the canvas never steals its strip of width.
        sb = ttk.Scrollbar(parent, orient=tk.VERTICAL)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        canvas = tk.Canvas(parent, highlightthickness=0, borderwidth=0)
        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        inner = ttk.Frame(canvas)
        win_id = canvas.create_window((0, 0), window=inner, anchor="nw")
        canvas.configure(yscrollcommand=sb.set)
        sb.configure(command=canvas.yview)

        def _sync_scrollregion(_event=None) -> None:
            canvas.configure(scrollregion=canvas.bbox("all") or (0, 0, 0, 0))

        def _sync_width(event) -> None:
            canvas.itemconfigure(win_id, width=max(1, int(event.width)))

        inner.bind("<Configure>", _sync_scrollregion)
        canvas.bind("<Configure>", _sync_width)

        def _on_mousewheel(event) -> str:
            # Windows / macOS: event.delta; Linux: Button-4/5 handled below
            delta = int(getattr(event, "delta", 0) or 0)
            if delta == 0:
                return "break"
            # On Windows delta is ±120 per notch; on macOS often small ±1
            steps = -1 * delta if abs(delta) < 50 else int(-1 * (delta / 120))
            canvas.yview_scroll(steps, "units")
            return "break"

        def _on_linux_up(_event) -> str:
            canvas.yview_scroll(-3, "units")
            return "break"

        def _on_linux_down(_event) -> str:
            canvas.yview_scroll(3, "units")
            return "break"

        def _bind_wheel(_event=None) -> None:
            canvas.bind_all("<MouseWheel>", _on_mousewheel)
            canvas.bind_all("<Button-4>", _on_linux_up)
            canvas.bind_all("<Button-5>", _on_linux_down)

        def _unbind_wheel(_event=None) -> None:
            canvas.unbind_all("<MouseWheel>")
            canvas.unbind_all("<Button-4>")
            canvas.unbind_all("<Button-5>")

        for w in (canvas, inner, parent):
            w.bind("<Enter>", _bind_wheel)
            w.bind("<Leave>", _unbind_wheel)

        return canvas, inner

    def open_other_portal(self, portal: str) -> None:
        """Launch the other portal GUI in a separate process (keep this window)."""
        script = Path(__file__).resolve()
        try:
            exe = sys.executable
            if sys.platform == "win32":
                pyw = Path(exe).with_name("pythonw.exe")
                if pyw.is_file():
                    exe = str(pyw)
            subprocess.Popen([exe, str(script), "--portal", portal], cwd=str(ROOT))
            if hasattr(self, "status"):
                self.status.config(text=f"Abierta otra ventana: {PORTAL_LABELS.get(portal, portal)}")
        except Exception as e:
            messagebox.showerror("GUI", f"No pude abrir {portal}:\n{e}")

    def log_line(self, msg: str) -> None:
        def _():
            self.log.configure(state=tk.NORMAL)
            self.log.insert(tk.END, msg + "\n")
            self.log.see(tk.END)
            self.log.configure(state=tk.DISABLED)

        self.after(0, _)

    def load_presets_into_ui(self) -> None:
        path = self.presets_path
        if not path.exists():
            messagebox.showwarning("Presets", f"No encuentro {path}")
            return
        self.presets = json.loads(path.read_text(encoding="utf-8-sig"))
        defaults = self.presets.get("defaults") or {}
        if defaults.get("jobage"):
            self.jobage.set(str(defaults["jobage"]))
        if self.is_linkedin and defaults.get("mode"):
            self.mode.set(str(defaults["mode"]))
        if defaults.get("limit"):
            self.limit.set(str(defaults["limit"]))
        self._normalize_locations_schema()
        self._rebuild_roles_checklist()
        self._rebuild_locs_checklist()

    def _rebuild_roles_checklist(self) -> None:
        for child in self.roles_inner.winfo_children():
            child.destroy()
        self.role_vars = {}
        for role in self.presets.get("roles") or []:
            rid = str(role.get("id") or role.get("title"))
            title = str(role.get("title") or "")
            tier = str(role.get("tier") or "")
            why = str(role.get("why") or "")
            var = tk.BooleanVar(value=bool(role.get("enabled")))
            self.role_vars[rid] = var
            row = ttk.Frame(self.roles_inner)
            row.pack(fill=tk.X, anchor=tk.W, pady=1)
            cb = ttk.Checkbutton(row, variable=var, command=self._update_roles_count)
            cb.pack(side=tk.LEFT)
            label = f"[{tier}] {title}"
            ttk.Label(row, text=label).pack(side=tk.LEFT)
            if why:
                ttk.Label(row, text=f" — {why[:55]}", foreground="#666").pack(side=tk.LEFT)
        self._update_roles_count()
        self.roles_canvas.update_idletasks()
        self.roles_canvas.configure(scrollregion=self.roles_canvas.bbox("all") or (0, 0, 0, 0))
        self.roles_canvas.yview_moveto(0)

    def _update_roles_count(self) -> None:
        n = sum(1 for v in self.role_vars.values() if v.get())
        total = len(self.role_vars)
        if hasattr(self, "roles_count_lbl"):
            self.roles_count_lbl.config(text=f"{n}/{total} roles activos")

    def _normalize_locations_schema(self) -> None:
        """Upgrade legacy string[] locations to {id,label,region,country,enabled}[]."""
        locs = self.presets.get("locations") or []
        if not locs:
            return
        if isinstance(locs[0], dict) and locs[0].get("label"):
            return
        # legacy: list of "City, Country" strings
        upgraded = []
        for i, item in enumerate(locs):
            label = str(item).strip()
            if not label:
                continue
            upgraded.append(
                {
                    "id": f"legacy-{i}",
                    "label": label,
                    "region": "EU",
                    "country": "",
                    "enabled": True,
                }
            )
        self.presets["locations"] = upgraded

    def _rebuild_locs_checklist(self) -> None:
        for child in self.locs_inner.winfo_children():
            child.destroy()
        self.loc_vars = {}
        # Group by region for readability
        by_region: dict[str, list] = {"SE": [], "EU": [], "US": [], "LA": [], "OTHER": []}
        for loc in self.presets.get("locations") or []:
            region = str(loc.get("region") or "OTHER")
            if region not in by_region:
                region = "OTHER"
            by_region[region].append(loc)
        region_order = ("SE",) if not self.is_linkedin else ("EU", "US", "LA", "OTHER")
        for region in region_order:
            items = by_region.get(region) or []
            if not items:
                continue
            ttk.Label(self.locs_inner, text=f"— {region} —", foreground="#444").pack(anchor=tk.W, pady=(6, 2))
            for loc in items:
                lid = str(loc.get("id") or loc.get("label"))
                label = str(loc.get("label") or "")
                country = str(loc.get("country") or "")
                var = tk.BooleanVar(value=bool(loc.get("enabled")))
                self.loc_vars[lid] = var
                row = ttk.Frame(self.locs_inner)
                row.pack(fill=tk.X, anchor=tk.W, pady=1)
                ttk.Checkbutton(row, variable=var, command=self._update_locs_count).pack(side=tk.LEFT)
                tag = f"[{country}] " if country else ""
                ttk.Label(row, text=f"{tag}{label}").pack(side=tk.LEFT)
        self._update_locs_count()
        self.locs_canvas.update_idletasks()
        self.locs_canvas.configure(scrollregion=self.locs_canvas.bbox("all") or (0, 0, 0, 0))
        self.locs_canvas.yview_moveto(0)

    def _update_locs_count(self) -> None:
        n = sum(1 for v in self.loc_vars.values() if v.get())
        total = len(self.loc_vars)
        if hasattr(self, "locs_count_lbl"):
            self.locs_count_lbl.config(text=f"{n}/{total} ciudades activas")

    def _set_all_locs(self, value: bool) -> None:
        for v in self.loc_vars.values():
            v.set(value)
        self._update_locs_count()

    def _set_locs_by_region(self, region: str, value: bool) -> None:
        for loc in self.presets.get("locations") or []:
            lid = str(loc.get("id") or loc.get("label"))
            if str(loc.get("region") or "") == region and lid in self.loc_vars:
                self.loc_vars[lid].set(value)
        self._update_locs_count()

    def selected_location_labels(self) -> list[str]:
        self._sync_enabled_from_ui()
        out = []
        for loc in self.presets.get("locations") or []:
            if loc.get("enabled"):
                label = str(loc.get("label") or "").strip()
                if label:
                    out.append(label)
        return out

    def _sync_enabled_from_ui(self) -> None:
        for role in self.presets.get("roles") or []:
            rid = str(role.get("id") or role.get("title"))
            if rid in self.role_vars:
                role["enabled"] = bool(self.role_vars[rid].get())
        for loc in self.presets.get("locations") or []:
            lid = str(loc.get("id") or loc.get("label"))
            if lid in self.loc_vars:
                loc["enabled"] = bool(self.loc_vars[lid].get())
        defaults: dict = {
            "jobage": int(self.jobage.get() or 14),
            "limit": int(self.limit.get() or 8),
        }
        if self.is_linkedin:
            defaults["mode"] = self.mode.get()
        self.presets["defaults"] = defaults
        self.presets["portal"] = self.portal

    def save_presets(self) -> None:
        self._sync_enabled_from_ui()
        self.presets_path.write_text(
            json.dumps(self.presets, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        self._update_roles_count()
        messagebox.showinfo(
            "Guardado",
            f"Lista guardada en:\n{self.presets_path}\n\nNo se pierde al correr otra batería.",
        )

    def add_custom_role(self) -> None:
        title = self.new_role_var.get().strip()
        if not title:
            return
        rid = "custom-" + "".join(ch.lower() if ch.isalnum() else "-" for ch in title).strip("-")
        existing = {str(r.get("id")) for r in self.presets.get("roles") or []}
        if rid in existing:
            messagebox.showinfo("Ya existe", "Ese rol (o id similar) ya está en la lista.")
            return
        self.presets.setdefault("roles", []).append(
            {
                "id": rid,
                "title": title,
                "tier": "custom",
                "why": "Añadido por ti",
                "horizon": "2026-2027",
                "enabled": True,
            }
        )
        self.new_role_var.set("")
        self._rebuild_roles_checklist()
        self.save_presets()

    def _set_all_roles(self, value: bool) -> None:
        for v in self.role_vars.values():
            v.set(value)
        self._update_roles_count()

    def _enable_recommended(self) -> None:
        recommended = {"core", "growth", "differentiator", "nordic"}
        for role in self.presets.get("roles") or []:
            rid = str(role.get("id") or role.get("title"))
            if rid in self.role_vars:
                tier = str(role.get("tier") or "")
                self.role_vars[rid].set(tier in recommended)
        self._update_roles_count()

    def selected_query_titles(self) -> list[str]:
        self._sync_enabled_from_ui()
        out = []
        for role in self.presets.get("roles") or []:
            if role.get("enabled"):
                t = str(role.get("title") or "").strip()
                if t:
                    out.append(t)
        return out

    def open_file(self) -> None:
        path = filedialog.askopenfilename(
            initialdir=str(RUNS),
            filetypes=[("JSON", "*.json"), ("All", "*.*")],
        )
        if path:
            self._load_path(Path(path))

    def reload_latest(self) -> None:
        p = latest_unique()
        if not p:
            messagebox.showinfo("Sin datos", "No hay *_unique.json en job_scraper/linkedin_runs")
            return
        self._load_path(p)

    def _load_path(self, path: Path) -> None:
        try:
            self.jobs = load_jobs(path)
        except Exception as e:
            messagebox.showerror("Error", str(e))
            return
        self.current_file = path
        self.file_label.config(text=str(path))
        locs = sorted({str(j.get("searchLocation") or "") for j in self.jobs if j.get("searchLocation")})
        qs = sorted({str(j.get("query") or "") for j in self.jobs if j.get("query")})
        self.loc_combo["values"] = ["(todas)"] + locs
        self.query_combo["values"] = ["(todas)"] + qs
        self.loc_var.set("(todas)")
        self.query_var.set("(todas)")
        self.q_var.set("")
        self.apply_filter()

    def apply_filter(self) -> None:
        text = self.q_var.get().strip().lower()
        loc = self.loc_var.get()
        query = self.query_var.get()
        out = []
        for j in self.jobs:
            if loc != "(todas)" and str(j.get("searchLocation") or "") != loc:
                continue
            if query != "(todas)" and str(j.get("query") or "") != query:
                continue
            blob = " ".join(
                str(j.get(k) or "") for k in ("title", "company", "location", "query", "searchLocation")
            ).lower()
            if text and text not in blob:
                continue
            out.append(j)
        self.filtered = out
        self._render_tree()

    def _render_tree(self) -> None:
        self.tree.delete(*self.tree.get_children())
        for i, j in enumerate(self.filtered):
            url = str(j.get("url") or "")
            # Texto corto y claro en la columna Link (el URL real sigue en el job)
            link_label = "▶ ABRIR EN CHROME" if url else "(sin link)"
            self.tree.insert(
                "",
                tk.END,
                iid=str(i),
                values=(
                    j.get("title") or "",
                    j.get("company") or "",
                    j.get("location") or "",
                    j.get("date") or "",
                    j.get("query") or "",
                    j.get("source") or j.get("workplace") or "",
                    link_label,
                ),
            )
        nsel = len(self.tree.selection())
        self.status.config(
            text=f"{len(self.filtered)} / {len(self.jobs)} jobs · seleccionados: {nsel} · {BROWSER_LABEL}: {'OK' if find_chrome() else 'no encontrado (usará navegador default)'}"
        )

    def sort_by(self, col: str) -> None:
        if self._sort_col == col:
            self._sort_desc = not self._sort_desc
        else:
            self._sort_col = col
            self._sort_desc = False
        self.filtered.sort(key=lambda j: str(j.get(col) or "").lower(), reverse=self._sort_desc)
        self._render_tree()

    def _selected_jobs(self) -> list[dict]:
        out = []
        for iid in self.tree.selection():
            try:
                out.append(self.filtered[int(iid)])
            except (ValueError, IndexError):
                continue
        return out

    def _on_tree_click(self, event) -> None:
        # Columna #7 = Link → abrir solo esa fila en Chrome
        if self.tree.identify_region(event.x, event.y) != "cell":
            return
        col = self.tree.identify_column(event.x)  # '#1'..'#7'
        row = self.tree.identify_row(event.y)
        if not row or col != "#7":
            self.status.config(
                text=f"{len(self.filtered)} / {len(self.jobs)} jobs · seleccionados: {len(self.tree.selection())}"
            )
            return
        try:
            job = self.filtered[int(row)]
        except (ValueError, IndexError):
            return
        url = job.get("url")
        if not url:
            return
        try:
            open_urls_in_chrome([str(url)])
            self.status.config(text=f"Abierto: {job.get('title') or url}")
        except Exception as e:
            messagebox.showerror(BROWSER_LABEL, str(e))

    def open_linkedin_login(self) -> None:
        """Open LinkedIn login once — you sign in manually; we never store your password."""
        messagebox.showinfo(
            "LinkedIn login",
            "Se abrirá LinkedIn en Chrome.\n\n"
            "1) Inicia sesión tú (Google o email)\n"
            "2) Deja Chrome abierto (misma ventana/perfil)\n"
            "3) Vuelve aquí y usa «Abrir de a poco»\n\n"
            "No abras 20 jobs de golpe: LinkedIn responde HTTP 429.\n"
            "La app NO guarda ni escribe tu contraseña.",
        )
        try:
            open_urls_in_chrome(["https://www.linkedin.com/login"], mode="paced", tab_delay_s=0)
            self.status.config(text="Login LinkedIn → inicia sesión → deja Chrome abierto → abre de a poco")
        except Exception as e:
            messagebox.showerror(BROWSER_LABEL, str(e))

    def _warn_if_chrome_logged_out_hint(self) -> None:
        if not chrome_running():
            messagebox.showinfo(
                "Chrome / LinkedIn",
                "Chrome no estaba abierto.\n\n"
                "Si ves login o HTTP 429: pulsa «1) Login LinkedIn», "
                "entra una vez, deja Chrome abierto, y abre jobs de a poco "
                "(ritmo paced, ~3s entre pestañas).\n\n"
                "No automatizamos la contraseña.",
            )

    def _ask_yes_no_from_worker(self, title: str, message: str) -> bool:
        """Show askyesno on the UI thread and block the worker until answered."""
        box: dict[str, bool] = {"ok": False}
        done = threading.Event()

        def ask() -> None:
            box["ok"] = bool(messagebox.askyesno(title, message))
            done.set()

        self.after(0, ask)
        done.wait()
        return box["ok"]

    def cancel_chrome_open(self) -> None:
        self._chrome_cancel = True
        self.status.config(text="Cancelando apertura…")

    def _open_pace_settings(self) -> tuple[str, float]:
        mode = (self.open_mode.get() or "paced").strip().lower()
        try:
            delay = float(self.tab_delay.get() or "3")
        except ValueError:
            delay = 3.0
        if self.is_linkedin and mode == "dump":
            # Hard steer away from the 429 pattern
            mode = "paced"
            self.open_mode.set("paced")
        return mode, max(0.0, delay)

    def _open_jobs_background(self, jobs: list[dict], was_running: bool) -> None:
        """Open job URLs paced. Never reloads a tab (F5 triggers HTTP 429)."""
        if getattr(self, "_chrome_busy", False):
            messagebox.showinfo(BROWSER_LABEL, "Ya hay una apertura en curso. Usa «Parar apertura» o espera.")
            return
        clean = [j for j in jobs if str(j.get("url") or "").strip().startswith("http")]
        if not clean:
            messagebox.showwarning("Sin URL", "No hay links válidos.")
            return
        mode, delay = self._open_pace_settings()
        if self.is_linkedin and len(clean) > 12 and mode != "paced":
            ok = messagebox.askyesno(
                "Muchos jobs",
                f"Vas a abrir {len(clean)} jobs en modo «{mode}».\n"
                "En LinkedIn eso suele terminar en HTTP 429.\n\n"
                "¿Cambiar a paced (1 pestaña + espera) y continuar?",
            )
            if ok:
                mode = "paced"
                self.open_mode.set("paced")
            else:
                return
        est = estimate_paced_seconds(len(clean), delay) if mode == "paced" else max(1, len(clean) // 3)
        self._chrome_busy = True
        self._chrome_cancel = False
        label = "LinkedIn" if self.is_linkedin else "AF"
        self.status.config(
            text=f"Abriendo {len(clean)} {label} · modo={mode} · ~{est}s · puedes Parar"
        )

        def work() -> None:
            try:

                def prog(msg: str) -> None:
                    self.after(0, lambda m=msg: self.status.config(text=m))

                urls = [str(j["url"]) for j in clean]
                n = open_urls_in_chrome(
                    urls,
                    mode=mode,
                    tab_delay_s=delay,
                    progress=prog,
                    should_stop=lambda: self._chrome_cancel,
                )
                status = f"Listo: {len(urls)} URLs {label} · modo={mode} · pasos={n}"

                def done() -> None:
                    self._chrome_busy = False
                    self._chrome_cancel = False
                    self.status.config(text=status)
                    if self.is_linkedin and not was_running:
                        self._warn_if_chrome_logged_out_hint()

                self.after(0, done)
            except Exception as e:
                err = str(e)

                def fail() -> None:
                    self._chrome_busy = False
                    self._chrome_cancel = False
                    messagebox.showerror(BROWSER_LABEL, err)

                self.after(0, fail)

        threading.Thread(target=work, daemon=True).start()

    def open_selected_urls(self) -> None:
        jobs = self._selected_jobs()
        if not jobs:
            messagebox.showinfo(
                "Selecciona",
                "Selecciona una o más filas (Ctrl+clic / Shift+clic),\n"
                "o haz un clic en la columna «Link» de una fila.",
            )
            return
        clean = [j for j in jobs if str(j.get("url") or "").strip().startswith("http")]
        if not clean:
            messagebox.showwarning("Sin URL", "Las filas seleccionadas no tienen link.")
            return
        was_running = chrome_running()
        if self.is_linkedin and not was_running and len(clean) > 1:
            messagebox.showinfo(
                "Antes de abrir varios",
                "Chrome no está abierto.\n\n"
                "Mejor: «1) Login LinkedIn» → inicia sesión → "
                "deja Chrome abierto → luego «Abrir de a poco».",
            )
        if len(clean) == 1:
            try:
                open_urls_in_chrome([str(clean[0]["url"])], mode="paced", tab_delay_s=0)
                self.status.config(text=f"{BROWSER_LABEL}: 1 tab")
                if not was_running:
                    self._warn_if_chrome_logged_out_hint()
            except Exception as e:
                messagebox.showerror(BROWSER_LABEL, str(e))
            return
        self._open_jobs_background(clean, was_running)

    def open_all_filtered_urls(self) -> None:
        jobs = [j for j in self.filtered if str(j.get("url") or "").startswith("http")]
        if not jobs:
            messagebox.showinfo("Vacío", "No hay links en la vista filtrada.")
            return
        n = len(jobs)
        mode, delay = self._open_pace_settings()
        est = estimate_paced_seconds(n, delay) if mode == "paced" else n
        where = "LinkedIn" if self.is_linkedin else "Platsbanken"
        ok = messagebox.askyesno(
            "Abrir todas",
            f"Se abren {n} anuncios de {where}.\n"
            f"Modo: {mode} · ~{est}s (puedes Parar).\n\n"
            f"{'LinkedIn: no uses dump; si ves 429, sube el delay a 4–5s.' if self.is_linkedin else ''}\n"
            f"¿Continuar?",
        )
        if not ok:
            return
        self._open_jobs_background(jobs, chrome_running())

    def copy_selected_urls(self) -> None:
        jobs = self._selected_jobs()
        urls = [str(j.get("url") or "") for j in jobs if str(j.get("url") or "").startswith("http")]
        if not urls:
            messagebox.showinfo("Selecciona", "Selecciona filas que tengan link.")
            return
        self.clipboard_clear()
        self.clipboard_append("\n".join(urls))
        self.status.config(text=f"Copiados {len(urls)} links al portapapeles")

    def open_checklist_html(self) -> None:
        """Fast path: local checklist — click opens job and removes row (no mass tab load)."""
        selected = self._selected_jobs()
        rows_src = selected or self.filtered or self.jobs
        jobs = [j for j in rows_src if str(j.get("url") or "").startswith("http")]
        if not jobs:
            messagebox.showinfo("Vacío", "No hay jobs con URL (selección / filtro / lista).")
            return
        path = write_checklist(
            jobs,
            RUNS,
            title=f"{self.portal_label} checklist",
            prefix=f"checklist_{self.portal}",
        )
        used_chrome = open_file_in_chrome(path, new_window=True)
        where = "Chrome" if used_chrome else "navegador default"
        self.status.config(text=f"Checklist en {where}: {len(jobs)} jobs → {path.name}")

    def export_csv(self) -> None:
        if not self.filtered:
            messagebox.showinfo("Vacío", "No hay filas filtradas.")
            return
        path = filedialog.asksaveasfilename(
            defaultextension=".csv",
            initialdir=str(RUNS),
            initialfile=f"filtered_{datetime.now():%Y%m%d_%H%M}.csv",
            filetypes=[("CSV", "*.csv")],
        )
        if not path:
            return
        cols = ["title", "company", "location", "date", "query", "searchLocation", "url", "id"]
        lines = [",".join(cols)]
        for j in self.filtered:
            cells = []
            for c in cols:
                v = str(j.get(c) or "").replace('"', '""')
                cells.append(f'"{v}"')
            lines.append(",".join(cells))
        Path(path).write_text("\n".join(lines), encoding="utf-8-sig")
        messagebox.showinfo("OK", f"Guardado:\n{path}")

    def _refresh_explore_days_lbl(self) -> None:
        if not hasattr(self, "explore_days_lbl"):
            return
        days = self.jobage.get() or "?"
        self.explore_days_lbl.config(text=f"Últimos {days} días (campo Días ↑)")

    def start_af_explore(self) -> None:
        """Category explore (Data/IT + maskinteknik) → checklist HTML in Chrome."""
        if self.is_linkedin:
            return
        if not CLI_AF.exists():
            messagebox.showerror("Falta CLI", f"No encuentro:\n{CLI_AF}")
            return
        presets = [k for k, v in self.explore_vars.items() if v.get()]
        if not presets:
            messagebox.showwarning("Vacío", "Marca al menos una categoría Platsbanken.")
            return
        locs = self.selected_location_labels()
        if not locs:
            locs = ["Göteborg"]
            self.log_line("Sin ciudad marcada → uso Göteborg")
        try:
            jobage = int(self.jobage.get())
            limit = int(self.explore_limit.get() or "150")
        except ValueError:
            messagebox.showerror("Error", "Días / máx. anuncios deben ser números.")
            return
        if jobage <= 0:
            messagebox.showerror("Días", "Elige Días = 1, 3, 7, 14 o 30 (arriba).")
            return
        limit = max(10, min(limit, 400))
        if hasattr(self, "explore_btn"):
            self.explore_btn.configure(state=tk.DISABLED)
        self.run_btn.configure(state=tk.DISABLED)
        self.log.configure(state=tk.NORMAL)
        self.log.delete("1.0", tk.END)
        self.log.configure(state=tk.DISABLED)
        self.log_line(
            f"Explorar AF: presets={','.join(presets)} · locs={locs} · max={limit} · últimos {jobage} días"
        )
        threading.Thread(
            target=self._run_af_explore,
            args=(presets, locs, jobage, limit),
            daemon=True,
        ).start()

    def _run_af_explore(
        self,
        presets: list[str],
        locs: list[str],
        jobage: int,
        limit: int,
    ) -> None:
        env = os.environ.copy()
        extras = [
            str(Path.home() / ".bun" / "bin"),
            str(Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Bun"),
        ]
        for extra in extras:
            if extra and Path(extra).exists() and extra not in env.get("PATH", ""):
                env["PATH"] = extra + os.pathsep + env.get("PATH", "")
        bun = "bun"
        seen: dict[str, dict] = {}
        per_loc = max(20, limit // max(1, len(locs)))
        try:
            for loc in locs:
                self.log_line(f"→ {loc} · {','.join(presets)}")
                cmd = [
                    bun,
                    "run",
                    str(CLI_AF),
                    "search",
                    "--occupation-preset",
                    ",".join(presets),
                    "-l",
                    loc,
                    "--jobage",
                    str(jobage),
                    "--limit",
                    str(per_loc),
                    "--no-strict-headline",
                    "--format",
                    "json",
                ]
                try:
                    proc = subprocess.run(
                        cmd,
                        cwd=str(ROOT),
                        env=env,
                        timeout=180,
                        **_hidden_run_kwargs(),
                    )
                except FileNotFoundError:
                    self.log_line("ERROR: bun no está en PATH.")
                    self.after(0, self._af_explore_unlock)
                    return
                except subprocess.TimeoutExpired:
                    self.log_line(f"   timeout {loc}")
                    continue
                if proc.returncode != 0:
                    self.log_line(f"   error: {(proc.stderr or proc.stdout)[:240]}")
                    continue
                try:
                    payload = json.loads(proc.stdout or "{}")
                    rows = payload.get("results") or []
                except json.JSONDecodeError:
                    self.log_line("   JSON parse fail")
                    continue
                added = 0
                for r in rows:
                    jid = str(r.get("id") or "")
                    if not jid or jid in seen:
                        continue
                    seen[jid] = {
                        "id": f"arbetsformedlingen:{jid}",
                        "title": r.get("title"),
                        "company": r.get("company"),
                        "location": r.get("location"),
                        "date": r.get("date"),
                        "url": r.get("url"),
                        "query": r.get("query") or ",".join(presets),
                        "searchLocation": loc,
                        "source": "arbetsformedlingen",
                        "occupation": r.get("occupation") or "",
                        "workplace": "platsbanken",
                    }
                    added += 1
                    if len(seen) >= limit:
                        break
                self.log_line(f"   +{added} (unique total {len(seen)})")
                if len(seen) >= limit:
                    break
        except Exception as e:
            self.log_line(f"FATAL: {e}")
            self.after(0, self._af_explore_unlock)
            return

        jobs = list(seen.values())
        AF_RUNS.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M")
        out_unique = AF_RUNS / f"explore_{stamp}_unique.json"
        out_unique.write_text(json.dumps(jobs, ensure_ascii=False, indent=2), encoding="utf-8")
        self.log_line(f"DONE unique={len(jobs)} → {out_unique.name}")

        def finish() -> None:
            self._af_explore_unlock()
            self.jobs = jobs
            self.current_file = out_unique
            self.file_label.config(text=str(out_unique))
            self.apply_filter()
            if not jobs:
                messagebox.showinfo("Explorar", "0 anuncios. Prueba más días o otra ciudad.")
                return
            path = write_checklist(
                jobs,
                AF_RUNS,
                title="AF explore Data/IT + maskinteknik",
                prefix="checklist_af_explore",
            )
            open_file_in_chrome(path, new_window=True)
            self.status.config(text=f"Explore: {len(jobs)} → checklist Chrome · {path.name}")
            messagebox.showinfo(
                "Lista HTML lista",
                f"{len(jobs)} anuncios en Chrome.\n\n"
                "1) ✕ = descartar sin abrir\n"
                "2) Abrir 10/20 o vuelve al GUI → Abrir TODOS (dump)\n"
                "3) El progreso se recuerda si reabres la misma lista",
            )

        self.after(0, finish)

    def _af_explore_unlock(self) -> None:
        self.run_btn.configure(state=tk.NORMAL)
        if hasattr(self, "explore_btn"):
            self.explore_btn.configure(state=tk.NORMAL)

    def start_battery(self) -> None:
        sources = [self.portal]
        cli = CLI_LINKEDIN if self.is_linkedin else CLI_AF
        if not cli.exists():
            messagebox.showerror("Falta CLI", f"No encuentro:\n{cli}")
            return
        # Persist selection BEFORE running so a new call never "loses" the list
        self._sync_enabled_from_ui()
        self.presets_path.write_text(
            json.dumps(self.presets, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        queries = self.selected_query_titles()
        locs = self.selected_location_labels()
        if not queries or not locs:
            messagebox.showwarning("Vacío", "Marca al menos 1 rol y 1 ciudad.")
            return
        try:
            jobage = int(self.jobage.get())
            limit = int(self.limit.get())
        except ValueError:
            messagebox.showerror("Error", "Días y límite deben ser números.")
            return
        mode = self.mode.get() if self.is_linkedin else "onsite"
        n_calls = len(queries) * len(locs)
        warn_at = 60 if self.is_linkedin else 120
        if n_calls > warn_at:
            tip = (
                "LinkedIn puede limitar (429). ¿Continuar?"
                if self.is_linkedin
                else "AF aguanta más, pero tardará. ¿Continuar?"
            )
            ok = messagebox.askyesno(
                "Batería grande",
                f"{len(queries)} roles × {len(locs)} ciudades = {n_calls} búsquedas.\n{tip}",
            )
            if not ok:
                return
        self.run_btn.configure(state=tk.DISABLED)
        self.log.configure(state=tk.NORMAL)
        self.log.delete("1.0", tk.END)
        self.log.configure(state=tk.DISABLED)
        self.log_line(f"Saved presets → {self.presets_path.name}")
        self.log_line(f"Fuente: {self.portal_label} · {n_calls} searches…")
        threading.Thread(
            target=self._run_battery,
            args=(queries, locs, jobage, mode, limit, sources),
            daemon=True,
        ).start()

    def _run_one_search(
        self,
        bun: str,
        env: dict,
        cli: Path,
        source: str,
        q: str,
        loc: str,
        jobage: int,
        mode: str,
        limit: int,
    ) -> list[dict]:
        cmd = [
            bun,
            "run",
            str(cli),
            "search",
            "-q",
            q,
            "-l",
            loc,
            "--jobage",
            str(jobage),
            "--limit",
            str(limit),
            "--format",
            "json",
        ]
        if source == "linkedin":
            cmd.extend(["--remote", mode])
        proc = subprocess.run(
            cmd,
            cwd=str(ROOT),
            env=env,
            timeout=120,
            **_hidden_run_kwargs(),
        )
        if proc.returncode != 0:
            self.log_line(f"   [{source}] error: {(proc.stderr or proc.stdout)[:200]}")
            return []
        try:
            payload = json.loads(proc.stdout)
            rows = payload.get("results") or []
        except json.JSONDecodeError:
            self.log_line(f"   [{source}] JSON parse fail")
            return []
        out = []
        for r in rows:
            jid = str(r.get("id") or "")
            if not jid:
                continue
            out.append(
                {
                    "query": q,
                    "searchLocation": loc,
                    "workplace": mode if source == "linkedin" else (r.get("source") or "arbetsformedlingen"),
                    "source": source,
                    "id": f"{source}:{jid}",
                    "title": r.get("title"),
                    "company": r.get("company"),
                    "location": r.get("location"),
                    "date": r.get("date"),
                    "url": r.get("url"),
                }
            )
        return out

    def _run_battery(
        self,
        queries: list[str],
        locs: list[str],
        jobage: int,
        mode: str,
        limit: int,
        sources: list[str],
    ) -> None:
        stamp = datetime.now().strftime("%Y%m%d_%H%M")
        out_jsonl = RUNS / f"battery_{stamp}.jsonl"
        out_unique = RUNS / f"battery_{stamp}_unique.json"
        RUNS.mkdir(parents=True, exist_ok=True)
        seen: dict[str, dict] = {}
        total = len(queries) * len(locs) * len(sources)
        n = 0
        env = os.environ.copy()
        extras = [
            str(Path.home() / ".bun" / "bin"),
            str(Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Bun"),
        ]
        for extra in extras:
            if extra and Path(extra).exists() and extra not in env.get("PATH", ""):
                env["PATH"] = extra + os.pathsep + env.get("PATH", "")

        bun = "bun"
        cli_map = {
            "linkedin": CLI_LINKEDIN,
            "arbetsformedlingen": CLI_AF,
        }
        self.log_line(f"Starting {total} searches → {out_unique.name}")
        try:
            for source in sources:
                cli = cli_map[source]
                for q in queries:
                    for loc in locs:
                        n += 1
                        self.log_line(f"[{n}/{total}] [{source}] {q} | {loc}")
                        try:
                            rows = self._run_one_search(bun, env, cli, source, q, loc, jobage, mode, limit)
                        except FileNotFoundError:
                            self.log_line("ERROR: bun no está en PATH. Abre una terminal nueva o reinstala Bun.")
                            self.after(0, lambda: self.run_btn.configure(state=tk.NORMAL))
                            return
                        except subprocess.TimeoutExpired:
                            self.log_line("   timeout")
                            continue
                        added = 0
                        with out_jsonl.open("a", encoding="utf-8") as fh:
                            for obj in rows:
                                fh.write(json.dumps(obj, ensure_ascii=False) + "\n")
                                jid = obj["id"]
                                if jid not in seen:
                                    seen[jid] = obj
                                    added += 1
                        self.log_line(f"   +{len(rows)} raw, +{added} new unique (total {len(seen)})")
        except Exception as e:
            self.log_line(f"FATAL: {e}")
            self.after(0, lambda: self.run_btn.configure(state=tk.NORMAL))
            return

        unique_list = list(seen.values())
        out_unique.write_text(json.dumps(unique_list, ensure_ascii=False, indent=2), encoding="utf-8")
        self.log_line(f"DONE. Unique={len(unique_list)}")
        self.log_line(str(out_unique))

        def finish():
            self.run_btn.configure(state=tk.NORMAL)
            self._load_path(out_unique)
            messagebox.showinfo("Listo", f"{len(unique_list)} jobs únicos.\nYa cargados en Resultados.")

        self.after(0, finish)


def _choose_portal_dialog() -> str | None:
    """Simple chooser when launched without --portal."""
    root = tk.Tk()
    root.title("Job Battery — elegir portal")
    root.geometry("480x240")
    root.resizable(False, False)
    choice: dict[str, str | None] = {"portal": None}
    ttk.Label(root, text="¿Qué GUI quieres abrir?", font=("Segoe UI", 12)).pack(pady=(20, 8))
    ttk.Label(
        root,
        text="LinkedIn / AF = batería por roles · Target = empresas remotas EU",
        foreground="#555",
    ).pack()
    row = ttk.Frame(root)
    row.pack(pady=16)

    def pick(portal: str) -> None:
        choice["portal"] = portal
        root.destroy()

    def pick_target() -> None:
        # Launch sibling Target Company GUI and close chooser.
        script = Path(__file__).resolve().parent / "target_company_gui.py"
        exe = sys.executable
        if sys.platform == "win32":
            pyw = Path(exe).with_name("pythonw.exe")
            if pyw.is_file():
                exe = str(pyw)
        subprocess.Popen([exe, str(script)], cwd=str(ROOT))
        choice["portal"] = "__target__"
        root.destroy()

    ttk.Button(row, text="LinkedIn", width=14, command=lambda: pick(PORTAL_LINKEDIN)).pack(
        side=tk.LEFT, padx=6
    )
    ttk.Button(row, text="Arbetsförmedlingen", width=18, command=lambda: pick(PORTAL_AF)).pack(
        side=tk.LEFT, padx=6
    )
    ttk.Button(row, text="Target Companies", width=16, command=pick_target).pack(side=tk.LEFT, padx=6)
    root.mainloop()
    return choice["portal"]


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Job Battery GUI (one window per portal)")
    parser.add_argument(
        "--portal",
        choices=[PORTAL_LINKEDIN, PORTAL_AF],
        default=None,
        help="linkedin | arbetsformedlingen (opens chooser if omitted)",
    )
    args = parser.parse_args(argv)
    portal = args.portal
    if not portal:
        portal = _choose_portal_dialog()
        if not portal or portal == "__target__":
            return
    app = App(portal=portal)
    app.mainloop()


if __name__ == "__main__":
    main()
