# Job Battery Lab

**Local, privacy-respecting job-search toolkit** — multi-portal search batteries, strategic role presets, category explore (Sweden), company-first target lists, and desktop GUIs that open results in Chrome without burning LLM tokens on the search itself.

Built and extended by **[Juan Pablo Zúñiga Hidalgo](https://github.com/juanpablozunigahidalgo)** · AI Engineer & Senior Solutions Architect · Gothenburg, Sweden  
Portfolio: [zunigajp.com](https://zunigajp.com/) · LinkedIn: [jpzuniga](https://linkedin.com/in/jpzuniga)

> **Fork lineage:** started from [MadsLorentzen/ai-job-search](https://github.com/MadsLorentzen/ai-job-search). Upstream credit stays with Mads. The **Job Battery** layer (GUIs, Platsbanken CLI, HTML checklist, target companies) is what this fork adds for daily use.

---

## What this repo is (and is not)

| This repo **is** | This repo **is not** |
|------------------|----------------------|
| A local search cockpit for LinkedIn guest search + Arbetsförmedlingen open data | A hosted SaaS or cloud scraper |
| Editable role/company taxonomies you adapt to *your* career | A magic “apply everywhere” bot |
| HTML checklists + paced/dump Chrome openers | Credential stuffing or password automation |
| Compatible with the upstream Claude `/setup` · `/apply` pipeline | A replacement for reading the employer’s careers page |

**No API keys are required** for the default Job Battery flows:
- Arbetsförmedlingen → official JobTech JobSearch API (open data, CC0)
- LinkedIn → public guest job pages (personal use only; keep volume low — ToS)

Secrets (`.env`, trackers, run JSON dumps, CVs) stay **gitignored**. Do not commit them.

---

## Quick start (Windows)

### Prerequisites

1. **Python 3.10+** on `PATH`
2. **[Bun](https://bun.sh)** on `PATH` (`bun --version`)
3. **Google Chrome** (recommended for opening jobs with your logged-in profile)

### Launchers

```bat
tools\RUN_JOB_GUI.cmd              REM chooser: LinkedIn | AF | Target Companies
tools\RUN_JOB_GUI_LINKEDIN.cmd     REM LinkedIn role × city battery
tools\RUN_JOB_GUI_AF.cmd           REM Arbetsförmedlingen (Sweden)
tools\RUN_JOB_GUI_TARGET.cmd       REM Company-first remote/hybrid EU list
```

Or:

```powershell
python tools\job_battery_gui.py --portal linkedin
python tools\job_battery_gui.py --portal arbetsformedlingen
python tools\target_company_gui.py
```

---

## How to work with each GUI

### 1) LinkedIn Job Battery (`RUN_JOB_GUI_LINKEDIN`)

**Best for:** English titles, hybrid/remote filters, multi-country cities.

1. Tab **Correr búsqueda** — enable roles + cities.
2. Set **Días** (recency), workplace mode (`remote` / `hybrid` / `onsite`), limit.
3. **▶ Correr batería**.
4. Tab **Resultados**:
   - Prefer **⚡ Lista HTML (rápida)** — click opens one job and removes it; ✕ discards without opening; **Abrir 10/20** for batches.
   - Or **Chrome lento…** (paced tabs) after **1) Login LinkedIn** once.
5. Avoid dumping dozens of LinkedIn tabs at once → HTTP **429**.

Presets: `job_scraper/role_presets_linkedin.json`

### 2) Arbetsförmedlingen Job Battery (`RUN_JOB_GUI_AF`)

**Best for:** Sweden / Göteborg, official API (no LinkedIn-style rate wall), Swedish + English titles.

#### A) Role battery (same idea as LinkedIn)

1. Enable strategic roles (AI SA / GenAI / LLMOps / industrial AI…).
2. Cities: prefer **Göteborg**, **Mölndal**, **Västra Götaland**.
3. **Días** = last N days (shared with explore).
4. **▶ Correr batería**.

#### B) Explore Platsbanken categories (Yrke)

In **Correr búsqueda**, section **Explorar categorías Platsbanken**:

- Data/IT (whole field)
- Civilingenjörsyrken inom maskinteknik
- Ingenjörer och tekniker inom maskinteknik
- Övriga civilingenjörsyrken
- Övriga ingenjörer och tekniker

Then **▶ Explorar → Lista HTML + Chrome**.

Uses the same **Días** field for `published-after`. Geography is a **hard** municipality/region filter (not free-text glued onto the query).

After the checklist opens:

1. **✕** = discard by title (no open).
2. Back in the GUI → **▶▶ Abrir TODOS (dump)** — AF can open many Chrome tabs at once.

Presets: `job_scraper/role_presets_arbetsformedlingen.json`

### 3) Target Companies (`RUN_JOB_GUI_TARGET`)

**Best for:** company-first search against a curated remote/hybrid EU employer list.

1. Filter by sector / priority / remote policy.
2. Enable companies + role keywords + locations.
3. Prefer search mode `company_only` + LinkedIn workplace `remote`/`hybrid`.
4. Results → **Lista HTML** or paced Chrome open.

Catalog: `job_scraper/target_companies.json` (edit freely; no secrets).

---

## CLI examples (no GUI)

```powershell
# Arbetsförmedlingen — keyword + hard geo
bun run .agents\skills\arbetsformedlingen-search\cli\src\cli.ts search -q "AI Engineer" -l "Göteborg" --jobage 14 --format table

# Arbetsförmedlingen — Platsbanken Yrke presets
bun run .agents\skills\arbetsformedlingen-search\cli\src\cli.ts search --occupation-preset data-it,civil-maskin,ingenjor-maskin -l "Göteborg" -n 100 --format json

# LinkedIn guest search
bun run .agents\skills\linkedin-search\cli\src\cli.ts search -q "AI Solutions Architect" -l "Stockholm, Sweden" --jobage 7 --remote hybrid --format table
```

---

## Architecture

```
┌─────────────────────┐   ┌──────────────────────────┐   ┌─────────────────────────┐
│ GUI LinkedIn        │   │ GUI Arbetsförmedlingen   │   │ GUI Target Companies    │
│ roles × cities      │   │ roles + Yrke explore     │   │ employers × roles       │
└──────────┬──────────┘   └────────────┬─────────────┘   └────────────┬────────────┘
           │ bun                       │ bun                          │ bun
           ▼                           ▼                              ▼
 LinkedIn guest CLI          JobTech JobSearch API           LinkedIn (company-first)
           │                           │                              │
           └─────────────┬─────────────┴──────────────────────────────┘
                         ▼
         deduped JSON → Results / HTML checklist → Chrome
```

Supporting tools:

| Path | Role |
|------|------|
| `tools/job_battery_gui.py` | LinkedIn + AF desktop UI |
| `tools/target_company_gui.py` | Company-first UI |
| `tools/job_links_html.py` | Local HTML checklist (skip / open 10–20 / remember progress) |
| `tools/chrome_open.py` | Paced / burst / dump Chrome openers |
| `.agents/skills/*/cli` | Portal CLIs (Bun) |

---

## Adapt this repo to your profile

1. **Fork / clone** this repository.
2. Edit role presets:
   - `job_scraper/role_presets_linkedin.json`
   - `job_scraper/role_presets_arbetsformedlingen.json`
3. Edit target employers: `job_scraper/target_companies.json`.
4. (Optional) Run upstream `/setup` for CV/cover templates — see [`SETUP.md`](SETUP.md).
5. Keep personal artifacts local (already ignored):
   - `job_scraper/linkedin_runs/`, `af_runs/`, `target_company_runs/`
   - `job_search_tracker.csv`, `documents/applications/`, `.env`

### Security checklist before pushing your fork

- [ ] No `.env` / API tokens / passwords
- [ ] No personal CV PDFs or tracker CSVs
- [ ] No `*_runs/` JSON dumps of live searches
- [ ] LinkedIn: personal use only, low volume
- [ ] Prefer Arbetsförmedlingen JobSearch for Sweden (official open data)

---

## HTML checklist tips (speed workflow)

1. Generate list from GUI (**Lista HTML** or AF **Explorar**).
2. **✕** discards without opening; click title / **Abrir** opens + removes.
3. **Abrir próximas 10 / 20** for batches.
4. Progress is stored in browser `localStorage` for the stable `*_latest.html` file — closing and reopening from the GUI remembers done items.
5. LinkedIn: keep batches small. AF: dump many tabs is usually fine.

---

## Upstream agentic workflow (optional)

Original framework commands (`/setup`, `/scrape`, `/rank`, `/apply`, `/interview`) still live under `.claude/`. Use them when you want LaTeX CV/cover generation and fit scoring. This fork’s daily driver is the **Job Battery GUIs** above.

---

## About the author (humans & screening systems)

- **Focus:** generative AI / LLM agents, cloud architecture (AWS Bedrock, OCI), full-stack TypeScript/Python, industrial ↔ digital crossover.
- **Education:** MSc Mechanical Engineering · MSc Management and Economics of Innovation (Chalmers).
- **This project shows:** API integration, CLI design, power-user UX, pragmatism about ToS/rate limits, and shipping tools run weekly.

---

## License & contact

Follow the upstream license for inherited code. Issues welcome on this repo · [zunigajp.com](https://zunigajp.com/).

Not affiliated with Anthropic, LinkedIn, or Arbetsförmedlingen beyond using documented public / open-data interfaces.
