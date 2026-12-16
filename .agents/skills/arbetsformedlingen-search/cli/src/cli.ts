#!/usr/bin/env bun
/**
 * Arbetsförmedlingen JobSearch CLI — official open-data API (Platsbanken).
 * https://jobsearch.api.jobtechdev.se/search
 *
 * Location is a HARD filter (municipality / region taxonomy IDs).
 * Occupation field/group filters map Platsbanken "Yrke" checkboxes.
 */

const API = "https://jobsearch.api.jobtechdev.se/search"

interface Flags {
  _: string[]
  [k: string]: string | boolean | string[]
}

function parseFlags(argv: string[]): Flags {
  const flags: Flags = { _: [] }
  const alias: Record<string, string> = { q: "query", l: "location", n: "limit" }
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i]
    if (a.startsWith("--") || a.startsWith("-")) {
      const key = alias[a.replace(/^-+/, "")] ?? a.replace(/^-+/, "")
      const next = argv[i + 1]
      if (next === undefined || next.startsWith("-")) {
        flags[key] = true
      } else {
        flags[key] = next
        i++
      }
    } else {
      ;(flags._ as string[]).push(a)
    }
  }
  return flags
}

type GeoFilter =
  | { kind: "municipality"; id: string; label: string }
  | { kind: "region"; id: string; label: string }
  | { kind: "skip"; label: string }
  | null

function resolveGeo(location: string): GeoFilter {
  const raw = location.trim()
  if (!raw) return null
  const lower = raw.toLowerCase().normalize("NFC")

  const municipalities: Record<string, { id: string; label: string }> = {
    göteborg: { id: "PVZL_BQT_XtL", label: "Göteborg" },
    goteborg: { id: "PVZL_BQT_XtL", label: "Göteborg" },
    gothenburg: { id: "PVZL_BQT_XtL", label: "Göteborg" },
    "göteborg, sweden": { id: "PVZL_BQT_XtL", label: "Göteborg" },
    "gothenburg, sweden": { id: "PVZL_BQT_XtL", label: "Göteborg" },
    mölndal: { id: "mc45_ki9_Bv3", label: "Mölndal" },
    molndal: { id: "mc45_ki9_Bv3", label: "Mölndal" },
    stockholm: { id: "AvNB_uwa_6n6", label: "Stockholm" },
    "stockholm, sweden": { id: "AvNB_uwa_6n6", label: "Stockholm" },
    malmö: { id: "oYPt_yRA_Smm", label: "Malmö" },
    malmo: { id: "oYPt_yRA_Smm", label: "Malmö" },
    "malmö, sweden": { id: "oYPt_yRA_Smm", label: "Malmö" },
    "malmo, sweden": { id: "oYPt_yRA_Smm", label: "Malmö" },
  }

  const regions: Record<string, { id: string; label: string }> = {
    "västra götaland": { id: "zdoY_6u5_Krt", label: "Västra Götalands län" },
    "vastra gotaland": { id: "zdoY_6u5_Krt", label: "Västra Götalands län" },
    "västra götalands län": { id: "zdoY_6u5_Krt", label: "Västra Götalands län" },
    "västra götaland, sweden": { id: "zdoY_6u5_Krt", label: "Västra Götalands län" },
    "stockholms län": { id: "CifL_Rzy_Mku", label: "Stockholms län" },
    skåne: { id: "CaRE_1nn_cSU", label: "Skåne län" },
    "skåne län": { id: "CaRE_1nn_cSU", label: "Skåne län" },
  }

  if (/(denmark|germany|united kingdom|finland|norway|spain|poland)/i.test(raw)) {
    return { kind: "skip", label: raw }
  }

  if (lower in municipalities) {
    const m = municipalities[lower]
    return { kind: "municipality", id: m.id, label: m.label }
  }
  if (lower in regions) {
    const r = regions[lower]
    return { kind: "region", id: r.id, label: r.label }
  }

  const beforeComma = (raw.split(",")[0] || raw).trim().toLowerCase()
  if (beforeComma in municipalities) {
    const m = municipalities[beforeComma]
    return { kind: "municipality", id: m.id, label: m.label }
  }
  if (beforeComma in regions) {
    const r = regions[beforeComma]
    return { kind: "region", id: r.id, label: r.label }
  }

  return { kind: "skip", label: raw }
}

/** Platsbanken Yrke shortcuts used by the AF GUI explore mode. */
const OCCUPATION_PRESETS: Record<string, { kind: "field" | "group"; id: string; label: string }> = {
  "data-it": { kind: "field", id: "apaJ_2ja_LuF", label: "Data/IT" },
  "civil-maskin": {
    kind: "group",
    id: "PRQn_9yw_NJA",
    label: "Civilingenjörsyrken inom maskinteknik",
  },
  "ingenjor-maskin": {
    kind: "group",
    id: "K8yg_U4C_gkY",
    label: "Ingenjörer och tekniker inom maskinteknik",
  },
  "ovriga-civil": { kind: "group", id: "mp2Y_vyC_RFV", label: "Övriga civilingenjörsyrken" },
  "ovriga-ingenjor": { kind: "group", id: "mis4_feV_uex", label: "Övriga ingenjörer och tekniker" },
}

function publishedAfter(days: number): string {
  const d = new Date()
  d.setUTCDate(d.getUTCDate() - days)
  return d.toISOString().slice(0, 19)
}

function headlineRelevant(title: string, query: string): boolean {
  if (!query.trim()) return true
  const t = (title || "").toLowerCase()
  const tokens = query
    .toLowerCase()
    .split(/[\s/|,+]+/)
    .map((w) => w.trim())
    .filter((w) => w.length >= 2)
    .filter((w) => !["och", "and", "the", "till", "med", "for", "von"].includes(w))
  if (!tokens.length) return true
  const hit = tokens.filter((w) => t.includes(w))
  if (tokens.length === 1) return hit.length === 1
  const need = Math.min(tokens.length, tokens.length <= 2 ? tokens.length : 2)
  return hit.length >= need
}

function splitCsv(value: string | boolean | string[] | undefined): string[] {
  if (!value || value === true) return []
  const raw = Array.isArray(value) ? value.join(",") : String(value)
  return raw
    .split(",")
    .map((s) => s.trim())
    .filter(Boolean)
}

type Hit = {
  id?: string
  headline?: string
  webpage_url?: string
  publication_date?: string
  employer?: { name?: string; workplace?: string }
  workplace_address?: { municipality?: string; city?: string; region?: string }
  occupation_field?: { label?: string }
  occupation_group?: { label?: string }
}

type Result = {
  id: string
  title: string
  company: string
  location: string
  date: string
  url: string
  source: string
  query: string
  occupation?: string
}

function mapHit(h: Hit, queryLabel: string): Result {
  return {
    id: h.id || "",
    title: h.headline || "",
    company: h.employer?.name || h.employer?.workplace || "",
    location: [h.workplace_address?.municipality || h.workplace_address?.city, h.workplace_address?.region]
      .filter(Boolean)
      .join(", "),
    date: (h.publication_date || "").slice(0, 10),
    url: h.webpage_url || (h.id ? `https://arbetsformedlingen.se/platsbanken/annonser/${h.id}` : ""),
    source: "arbetsformedlingen",
    query: queryLabel,
    occupation: h.occupation_group?.label || h.occupation_field?.label || "",
  }
}

async function fetchPage(params: URLSearchParams, smart: boolean): Promise<{ total: number; hits: Hit[] }> {
  const url = `${API}?${params.toString()}`
  const headers: Record<string, string> = { Accept: "application/json" }
  if (!smart) headers["x-feature-disable-smart-freetext"] = "true"
  const res = await fetch(url, { headers })
  if (!res.ok) throw new Error(`HTTP ${res.status} ${url}`)
  const data = (await res.json()) as { total?: { value?: number }; hits?: Hit[] }
  return { total: data.total?.value ?? 0, hits: data.hits || [] }
}

async function collectPaginated(
  base: URLSearchParams,
  opts: { smart: boolean; max: number; pageSize?: number },
): Promise<{ total: number; hits: Hit[] }> {
  const pageSize = Math.min(opts.pageSize ?? 100, 100)
  const all: Hit[] = []
  let total = 0
  for (let offset = 0; offset < opts.max; offset += pageSize) {
    const params = new URLSearchParams(base)
    params.set("limit", String(Math.min(pageSize, opts.max - offset)))
    params.set("offset", String(offset))
    const page = await fetchPage(params, opts.smart)
    total = page.total
    all.push(...page.hits)
    if (page.hits.length === 0 || all.length >= opts.max || offset + page.hits.length >= page.total) break
  }
  return { total, hits: all.slice(0, opts.max) }
}

async function runSearch(opts: {
  query: string
  location: string
  jobage?: number
  limit: number
  format: string
  smart: boolean
  strictHeadline: boolean
  occupationFields: string[]
  occupationGroups: string[]
  occupationPresets: string[]
}): Promise<number> {
  const geo = resolveGeo(opts.location)
  if (geo && geo.kind === "skip" && opts.location.trim()) {
    const empty = {
      meta: { count: 0, page: 1, source: "arbetsformedlingen", skippedLocation: opts.location },
      results: [],
    }
    if (opts.format === "table") {
      console.log(`(skip Arbetsförmedlingen — location not mapped / outside Sweden: ${opts.location})`)
    } else {
      console.log(JSON.stringify(empty, null, 2))
    }
    return 0
  }

  const fields = [...opts.occupationFields]
  const groups = [...opts.occupationGroups]
  for (const key of opts.occupationPresets) {
    const p = OCCUPATION_PRESETS[key]
    if (!p) {
      console.error(JSON.stringify({ error: `unknown occupation preset: ${key}`, code: "usage" }))
      return 1
    }
    if (p.kind === "field") fields.push(p.id)
    else groups.push(p.id)
  }

  const hasOcc = fields.length > 0 || groups.length > 0
  if (!opts.query.trim() && !hasOcc) {
    console.error(
      JSON.stringify({
        error: "provide --query and/or --occupation-field/--occupation-group/--occupation-preset",
        code: "usage",
      }),
    )
    return 1
  }

  // JobTech ANDs field+group; run separate queries then merge (OR semantics for explore).
  type QueryPlan = { label: string; params: URLSearchParams }
  const plans: QueryPlan[] = []

  const applyGeoAge = (params: URLSearchParams) => {
    if (opts.jobage && opts.jobage > 0) params.set("published-after", publishedAfter(opts.jobage))
    if (geo?.kind === "municipality") params.set("municipality", geo.id)
    else if (geo?.kind === "region") params.set("region", geo.id)
  }

  if (fields.length || groups.length) {
    for (const id of [...new Set(fields)]) {
      const params = new URLSearchParams()
      if (opts.query.trim()) params.set("q", opts.query.trim())
      params.append("occupation-field", id)
      applyGeoAge(params)
      const label =
        Object.values(OCCUPATION_PRESETS).find((p) => p.id === id)?.label || `field:${id}`
      plans.push({ label: opts.query ? `${opts.query} · ${label}` : label, params })
    }
    if (groups.length) {
      const params = new URLSearchParams()
      if (opts.query.trim()) params.set("q", opts.query.trim())
      for (const id of [...new Set(groups)]) params.append("occupation-group", id)
      applyGeoAge(params)
      const labels = [...new Set(groups)].map(
        (id) => Object.values(OCCUPATION_PRESETS).find((p) => p.id === id)?.label || id,
      )
      plans.push({
        label: opts.query ? `${opts.query} · ${labels.join(" + ")}` : labels.join(" + "),
        params,
      })
    }
  } else {
    const params = new URLSearchParams()
    params.set("q", opts.query.trim())
    applyGeoAge(params)
    plans.push({ label: opts.query.trim(), params })
  }

  const seen = new Map<string, Result>()
  let apiTotal = 0
  try {
    for (const plan of plans) {
      const page = await collectPaginated(plan.params, {
        smart: opts.smart,
        max: Math.min(Math.max(opts.limit, 1), 500),
      })
      apiTotal += page.total
      for (const h of page.hits) {
        if (opts.strictHeadline && opts.query.trim() && !headlineRelevant(h.headline || "", opts.query)) {
          continue
        }
        const mapped = mapHit(h, plan.label)
        if (!mapped.id || seen.has(mapped.id)) continue
        seen.set(mapped.id, mapped)
        if (seen.size >= opts.limit) break
      }
      if (seen.size >= opts.limit) break
    }
  } catch (e) {
    console.error(JSON.stringify({ error: e instanceof Error ? e.message : String(e), code: "http_error" }))
    return 1
  }

  const results = [...seen.values()].slice(0, opts.limit)

  if (opts.format === "table") {
    console.log("ID        TITLE                                      COMPANY                    LOCATION                 DATE")
    console.log("-".repeat(110))
    for (const r of results) {
      const row = [
        (r.id || "").padEnd(9).slice(0, 9),
        (r.title || "").padEnd(42).slice(0, 42),
        (r.company || "").padEnd(26).slice(0, 26),
        (r.location || "").padEnd(24).slice(0, 24),
        r.date || "",
      ].join(" ")
      console.log(row)
    }
  } else {
    console.log(
      JSON.stringify(
        {
          meta: {
            count: results.length,
            total: apiTotal,
            page: 1,
            source: "arbetsformedlingen",
            q: opts.query || null,
            geo: geo ? { kind: geo.kind, label: geo.label } : null,
            occupationFields: fields,
            occupationGroups: groups,
            smartFreetext: opts.smart,
            strictHeadline: opts.strictHeadline && Boolean(opts.query.trim()),
          },
          results,
        },
        null,
        2,
      ),
    )
  }
  return 0
}

const HELP = `arbetsformedlingen-cli — search Platsbanken via official JobSearch API

USAGE
  bun run src/cli.ts search [-q "<keywords>"] [-l "<city>"] [--jobage 14] [-n 10] [--format json|table]
                           [--occupation-preset data-it,civil-maskin,...]
                           [--occupation-field <id>] [--occupation-group <id,id>]
                           [--smart] [--no-strict-headline]

OCCUPATION PRESETS (Platsbanken Yrke)
  data-it           Data/IT (whole yrkesområde)
  civil-maskin      Civilingenjörsyrken inom maskinteknik
  ingenjor-maskin   Ingenjörer och tekniker inom maskinteknik
  ovriga-civil      Övriga civilingenjörsyrken
  ovriga-ingenjor   Övriga ingenjörer och tekniker

EXAMPLES
  bun run src/cli.ts search -q "AI Engineer" -l "Göteborg" --jobage 14 --format table
  bun run src/cli.ts search --occupation-preset data-it,civil-maskin,ingenjor-maskin -l "Göteborg" -n 100 --format json
`

async function main(): Promise<number> {
  const argv = process.argv.slice(2)
  const flags = parseFlags(argv)
  const cmd = (flags._ as string[])[0]
  if (!cmd || cmd === "help" || flags.help || flags.h) {
    console.log(HELP)
    return 0
  }
  if (cmd !== "search") {
    console.error(JSON.stringify({ error: `unknown command: ${cmd}`, code: "usage" }))
    return 1
  }
  const query = String(flags.query || "").trim()
  const location = String(flags.location || "").trim()
  const jobage = flags.jobage ? Number(flags.jobage) : undefined
  const limit = flags.limit ? Number(flags.limit) : 10
  const format = String(flags.format || "json")
  const smart = Boolean(flags.smart)
  const strictHeadline = !Boolean(flags["no-strict-headline"])
  return runSearch({
    query,
    location,
    jobage,
    limit,
    format,
    smart,
    strictHeadline,
    occupationFields: splitCsv(flags["occupation-field"]),
    occupationGroups: splitCsv(flags["occupation-group"]),
    occupationPresets: splitCsv(flags["occupation-preset"]),
  })
}

main().then((code) => process.exit(code))
