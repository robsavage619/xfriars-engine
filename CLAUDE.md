# padres-analytics: agent project context

Engine behind @xFriars. Deterministic SQL-first stat detection, rendered as narrative infographics. Rob's global conventions (`~/.claude/CLAUDE.md`) apply; this is the project overlay.

## Charter: accuracy comes first

Data accuracy is the life of this project. One wrong number can cost followers and sink the whole thing. It ranks above cadence, growth, features and design.

- **When in doubt, hold.** A missed post costs little. A wrong one costs credibility.
- **Correct math on bad data is still wrong.** Before a claim, the data under it must be complete for the players, clubs and seasons it names, and current to the date it claims. A load that reports success is not proof. Compare stored totals with the source's own league totals.
- **Say what was checked and what was not.** A gap, a stale feed or an unverified total is stated up front and never worked around quietly.
- **A wrong number that got out is corrected openly**, and its cause gets a test or a gate so it cannot recur.

The case behind rule two, December 30, 2026: 2024 and 2025 season lines were thousands of plate appearances short of the league totals, because team lists left out traded players. The loads had reported success and `pa-check` passed. Affiliate hitting had also been frozen since June.

## The first rule of the engine

**Claude never computes stats; Claude only writes voice.** Every number comes from SQL detectors + the scan engine, lands in `facts_json`, and is immutable from there. The caption writer receives pre-verified facts and may not add, recompute, or upgrade the scope of any claim. `tweets/verify.py` enforces this structurally (digit audit + scope guard). A single digit mismatch between rendered PNG and `facts_json` aborts the draft.

**And the Studio never calls a model.** Zero API tokens: the app assembles prompts (`app/prompts.py`) for a human to run in Claude, and takes the JSON back through `app/results.py`, which classifies it by shape and routes it into those same gates. Pasted output is data, never instructions. See ADR-014.

**American English, mandatory.** Every comment, docstring, log and error message, doc, template, caption, article and site string uses American spelling: color, behavior, analyze, labeled, program, honor, center, normalize, gray, favor, license. Never British forms. Applies to the `xfriars` site repo too; only third-party names and quoted sources keep their original spelling.

## Coverage windows (bound every superlative)

| Source | Window |
|---|---|
| MLB Stats API | 2010+ (Padres player seasons from 1969) |
| Statcast / Baseball Savant | 2015+ |
| bWAR (Baseball Reference) | 1871+ |
| Retrosheet transactions | 1880 to 2009 |

"First Padre ever" requires bWAR-backed verification; a Statcast-derived claim is "since 2015", full stop. The scope guard blocks promotion across tiers. Don't fight it; phrase within the window.

## Architecture invariants

- **Core loop**: ingest -> detect/scan -> scout -> story -> render (Playwright PNG) -> digit audit + scope guard -> post. Candidates and drafts land in The Board (`board.py`, FastAPI).
- **Detectors register at import** via `detect/base.py` registry. The generic scan engine is driven by a TOML metric registry: public example at `examples/metrics.example.toml`, optional private override at `private/metrics.toml` (absent by default, and the loader falls back to the example with a warning). New stats are registry rows, not new Python, unless the shape is genuinely new.
- **Statistical guards are load-bearing**: ECDF extremeness + empirical-Bayes shrinkage (small samples shrink toward population mean) + Benjamini-Hochberg FDR *within metric families* for one run + an alpha-investing wealth budget across the whole season's exploration (`detect/investing.py`, ADR-015). Naive "highest rate" rankings bypass all of it and produce noise.
- **Coverage preflight**: `storage` exposes `can_support()` gates; check before promising a stat exists for a date range.

## Art direction and visual review

For a new story, chart, card or page, start with [ART_DIRECTION](docs/ART_DIRECTION.md). It separates the house style from the choices each story earns. Use [VISUAL_REFERENCE](docs/VISUAL_REFERENCE.md) for chart selection and [VOICE](VOICE.md) for copy. The [spatial library](docs/VISUAL_LIBRARY.md) describes specific panels. Its examples are not the full design vocabulary. For web work, follow the sibling checkout’s `../xfriars/AGENTS.md` and compare the rendered page with the evidence.

Keep the current social card defaults. Historical cards and web features can change type, palette, structure and motion to fit their subject and medium. Keep the homepage field and featured story together. These are Rob’s December 11, 2026 decisions.

Every new or changed visual is reviewed by the `dataviz-designer` agent (`.claude/agents/dataviz-designer.md`) on the rendered PNG before it is called done. Three calls: `CONCEPT` before a new visual is built (claim and data in, three forms and a pick out); `READBACK` with only the PNG path (a stranger's two-second takeaway); then `REVIEW` with the PNG, the intended claim and that readback. Rob's accept and reject calls go in `private/visual_taste_ledger.md`, when available. Use the shared art guide on fresh checkouts. Keep READBACK blind. For moving work, review the actual interaction as well as the stills.

## Number validation

Every page, caption or card that prints a number passes two checks before it is called done. First `uv run python -m padres_analytics.audit.page_numbers <built page.html> <records...> --allow src/padres_analytics/audit/allow/<page>.json` exits 0: it flags any printed number no exported record holds, so a hand-typed or template-derived figure cannot slip through. Then the data nerd (agent brief in `docs/DATA_NERD.md`, installable as `.claude/agents/data-nerd.md`) recomputes the risky numbers with its own code and attacks the logic. The first check matches by value, so it cannot catch a right number used for the wrong thing; that is the agent's job.

## Stack & commands

- Python 3.12, DuckDB (schema v23), Typer CLI, Playwright render, React 18 + Vite studio.
- CLI: `uv run pad <verb>`: `init`, `ingest`, `detect run|list`, `scan`, `scout`, `story`, `queue`, `render`, `draft`, `review`, `learn`, `study`, `hypothesize`, `post`, spatial cards (`spray|hotcold|rolling|swingtake|batspeed`), `live now|watch|ask|card`.
- Tests: `uv run pytest tests/` (1,151 tests).
- Studio: `cd studio && npm run dev`.

## Where to read first

- [README.md](README.md): constraints, architecture, hard problems, known limitations
- [DECISIONS.md](DECISIONS.md): 19 ADRs (scan engine, FDR scope, alpha-investing, the prompt desk)
- [VOICE.md](VOICE.md): editorial voice and banned AI tells, with separate tweet and long-form sections. The registers differ; don't blend them.
- [docs/README.md](docs/README.md): index. architecture, evaluation, data-model, METHODOLOGY, GLOSSARY, VISUAL_LIBRARY, CAPTIONS
