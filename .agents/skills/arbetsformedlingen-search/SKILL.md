---
name: arbetsformedlingen-search
version: 1.1.0
description: >
  Search Swedish job ads on Arbetsförmedlingen Platsbanken via the official
  JobSearch open-data API (jobtechdev). Trigger: platsbanken, arbetsförmedlingen,
  Swedish public jobs, AF jobs.
enabled: true
allowed-tools: Bash(bun run .agents/skills/arbetsformedlingen-search/cli/src/cli.ts *)
---

# Arbetsförmedlingen (Platsbanken) Search

Uses the **official** JobSearch API: `https://jobsearch.api.jobtechdev.se/search`

```bash
bun run .agents/skills/arbetsformedlingen-search/cli/src/cli.ts search -q "AI Engineer" -l "Göteborg" --jobage 14 --limit 10 --format table

# Platsbanken Yrke categories (Data/IT + maskinteknik)
bun run .agents/skills/arbetsformedlingen-search/cli/src/cli.ts search --occupation-preset data-it,civil-maskin,ingenjor-maskin,ovriga-civil,ovriga-ingenjor -l "Göteborg" -n 100 --format json
```

No authentication. Open data (CC0). Sweden-focused.

In the AF Job Battery GUI: **Explorar categorías Platsbanken** → checklist HTML → discard with ✕ → **Abrir TODOS (dump)** in Chrome.

## Location (hard filter)

`-l` / `--location` maps to JobTech **municipality** or **region** concept IDs.
It is **not** appended to free-text `q` (that old behaviour returned wrong cities).

Supported examples: `Göteborg`, `Mölndal`, `Västra Götaland`, `Stockholm`, `Malmö`.

## Query precision

- Smart freetext expansion is **OFF** by default (pass `--smart` to enable).
- Headline relevance filter is **ON** by default (pass `--no-strict-headline` to disable).

## Not this API

The employer “Direct Transferred Job Posting” PDF is for **publishing** ads into Platsbanken.
This skill only **searches** public ads via JobSearch.
