#!/usr/bin/env python3
"""
Open job URLs in Chrome without dumping dozens of LinkedIn tabs at once.

LinkedIn returns HTTP 429 when many /jobs/view/ pages load in parallel.
Default mode is *paced*: one tab, wait, next tab — same Chrome profile/session
so you can log in once and drip-feed openings.

Never reloads tabs (F5). Never types passwords.
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
import webbrowser
from collections.abc import Callable
from pathlib import Path

BROWSER_LABEL = "Chrome"
BROWSER_PROCESS = "chrome.exe"

# LinkedIn-safe defaults
DEFAULT_TAB_DELAY_S = 2.5
DEFAULT_TABS_PER_BURST = 3
WINDOW_GAP_S = 2.0


def find_chrome() -> str | None:
    pf = os.environ.get("PROGRAMFILES", r"C:\Program Files")
    pf86 = os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")
    local = os.environ.get("LOCALAPPDATA", "")
    for c in (
        Path(pf) / "Google/Chrome/Application/chrome.exe",
        Path(pf86) / "Google/Chrome/Application/chrome.exe",
        Path(local) / "Google/Chrome/Application/chrome.exe",
    ):
        if c.is_file():
            return str(c)
    return None


def chrome_running() -> bool:
    if sys.platform != "win32":
        return False
    try:
        out = subprocess.run(
            ["tasklist", "/FI", f"IMAGENAME eq {BROWSER_PROCESS}"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
        )
        return BROWSER_PROCESS.lower() in (out.stdout or "").lower()
    except Exception:
        return False


def _clean_urls(urls: list[str]) -> list[str]:
    return [u.strip() for u in urls if u and str(u).strip().startswith("http")]


def _launch(chrome: str, args: list[str]) -> None:
    subprocess.Popen([chrome, "--profile-directory=Default", *args], close_fds=True)


def open_file_in_chrome(path: str | Path, *, new_window: bool = False) -> bool:
    """Open a local file (e.g. checklist HTML) in Chrome Default profile.

    Returns True if Chrome was used, False if fell back to webbrowser.
    """
    p = Path(path).resolve()
    if not p.is_file():
        raise FileNotFoundError(str(p))
    uri = p.as_uri()
    chrome = find_chrome()
    if not chrome:
        webbrowser.open(uri)
        return False
    args = ["--new-window", uri] if new_window or not chrome_running() else [uri]
    _launch(chrome, args)
    return True


def open_urls_in_chrome(
    urls: list[str],
    *,
    mode: str = "paced",
    tab_delay_s: float = DEFAULT_TAB_DELAY_S,
    tabs_per_burst: int = DEFAULT_TABS_PER_BURST,
    tabs_per_window: int | None = None,
    auto_refresh: bool = False,
    progress: Callable[[str], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
) -> int:
    """Open URLs in Chrome.

    mode:
      - paced: one tab at a time with ``tab_delay_s`` between opens (LinkedIn-safe).
      - burst: open ``tabs_per_burst`` tabs per Chrome launch, pause between bursts.
      - dump: legacy — dump many URLs into one window (bad for LinkedIn).

    ``tabs_per_window`` is an alias for dump chunk size (back-compat).
    ``auto_refresh`` is ignored (reload triggers 429).

    Returns number of Chrome launches (approx. windows/bursts). Does NOT type passwords.
    """
    del auto_refresh
    clean = _clean_urls(urls)
    if not clean:
        raise ValueError("No hay URLs válidas")

    def _prog(msg: str) -> None:
        if progress:
            try:
                progress(msg)
            except Exception:
                pass

    chrome = find_chrome()
    if not chrome:
        for u in clean:
            webbrowser.open(u)
            if mode == "paced" and tab_delay_s > 0:
                time.sleep(tab_delay_s)
        return 1

    mode = (mode or "paced").lower().strip()
    if mode == "dump":
        size = max(1, int(tabs_per_window or 25))
        return _open_dump(chrome, clean, size, _prog, should_stop)
    if mode == "burst":
        size = max(1, int(tabs_per_burst))
        delay = max(0.0, float(tab_delay_s))
        return _open_burst(chrome, clean, size, delay, _prog, should_stop)

    # paced (default)
    delay = max(0.0, float(tab_delay_s))
    return _open_paced(chrome, clean, delay, _prog, should_stop)


def _stopped(should_stop: Callable[[], bool] | None) -> bool:
    if not should_stop:
        return False
    try:
        return bool(should_stop())
    except Exception:
        return False


def _open_paced(
    chrome: str,
    urls: list[str],
    delay_s: float,
    progress: Callable[[str], None],
    should_stop: Callable[[], bool] | None,
) -> int:
    """One URL → one new tab, wait, next. Reuses existing Chrome session."""
    total = len(urls)
    running = chrome_running()
    for i, url in enumerate(urls):
        if _stopped(should_stop):
            progress(f"Cancelado en {i}/{total}")
            return i
        progress(f"Abriendo {i + 1}/{total} (paced, {delay_s:.1f}s)…")
        if i == 0 and not running:
            _launch(chrome, ["--new-window", url])
            running = True
        else:
            # Existing Chrome: new tab in current window (no simultaneous dump).
            _launch(chrome, [url])
        if i + 1 < total and delay_s > 0:
            # Sleep in small slices so Cancel can interrupt sooner.
            end = time.time() + delay_s
            while time.time() < end:
                if _stopped(should_stop):
                    progress(f"Cancelado en {i + 1}/{total}")
                    return i + 1
                time.sleep(min(0.25, end - time.time()))
    progress(f"Listo: {total} pestañas (paced)")
    return total


def _open_burst(
    chrome: str,
    urls: list[str],
    burst: int,
    delay_s: float,
    progress: Callable[[str], None],
    should_stop: Callable[[], bool] | None,
) -> int:
    total = len(urls)
    launches = 0
    running = chrome_running()
    for i in range(0, total, burst):
        if _stopped(should_stop):
            progress(f"Cancelado en {i}/{total}")
            return launches
        chunk = urls[i : i + burst]
        launches += 1
        progress(f"Tanda {launches}: {len(chunk)} pestañas ({i + len(chunk)}/{total})")
        if not running:
            _launch(chrome, ["--new-window", *chunk])
            running = True
        else:
            # Open burst as separate launches one-by-one inside the burst with tiny gap
            # still paced within burst to reduce simultaneous LinkedIn hits.
            for j, url in enumerate(chunk):
                _launch(chrome, [url])
                if j + 1 < len(chunk):
                    time.sleep(0.4)
        if i + burst < total and delay_s > 0:
            end = time.time() + delay_s
            while time.time() < end:
                if _stopped(should_stop):
                    progress(f"Cancelado tras tanda {launches}")
                    return launches
                time.sleep(min(0.25, end - time.time()))
    progress(f"Listo: {total} pestañas en {launches} tanda(s)")
    return launches


def _open_dump(
    chrome: str,
    urls: list[str],
    size: int,
    progress: Callable[[str], None],
    should_stop: Callable[[], bool] | None,
) -> int:
    """Legacy: dump many URLs into one Chrome process (triggers LinkedIn 429)."""
    total = len(urls)
    windows = 0
    nwin = (total + size - 1) // size
    for i in range(0, total, size):
        if _stopped(should_stop):
            progress(f"Cancelado en ventana {windows}/{nwin}")
            return windows
        chunk = urls[i : i + size]
        windows += 1
        progress(f"Ventana {windows}/{nwin}: {len(chunk)} pestañas ({i + len(chunk)}/{total})")
        _launch(chrome, ["--new-window", *chunk])
        if i + size < total:
            time.sleep(WINDOW_GAP_S)
    progress(f"Listo: {total} pestañas en {windows} ventana(s)")
    return windows


def estimate_paced_seconds(n_urls: int, tab_delay_s: float = DEFAULT_TAB_DELAY_S) -> int:
    if n_urls <= 0:
        return 0
    if n_urls == 1:
        return 1
    return int((n_urls - 1) * max(0.0, tab_delay_s)) + 1
