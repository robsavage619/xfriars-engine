# Tasks

## 1. 9a Glossary

- [x] 1.1 Add a test that fails when a registry metric has no glossary entry (test_every_registry_metric_has_an_entry in tests/test_glossary.py, added in d51cb37)
- [x] 1.2 Fill the gaps, starting with OPS (registry metrics and OPS already glossed in d51cb37; test passes, no gaps)

## 2. 9b Three depths

- [x] 2.1 Add verdict, gloss and proof to the exporter's record (`export.build_depths`, gated by the digit audit)
- [x] 2.2 Render the three stacked on the story page (xfriars repo 405dfe9; the chase exporter now on main emits `depths`, fda9c97, and the site data is regenerated from it)

## 3. 9c Cutting room

- [x] 3.1 Search prior art (`prior-art.md`: no page like it found)
- [x] 3.2 Export rejects with reasons from `pad boring` (`export/cutting_room.py`, `python -m padres_analytics.export cutting-room <dir>`)
- [x] 3.3 Build the page and regenerate it on each run (xfriars `cutting-room.astro`; `pad daily` rewrites the page data on each run via `run_briefing(site_dir=SITE_DATA_DIR)`; Studio's discover and daily chains pass it too)

## 4. 9d Percentile bars

- [x] 4.1 Finish and commit the card version of the blue to red bars (verified by reading card_poster.html.j2 percentile ramp and poster.py; last commit f79ceaf)
- [x] 4.2 Build the bars on player pages from `statcast_batter_percentile_ranks` (engine half: `export/players.py` writes one allow-listed `<player_id>.json` per 40-man position player, stored percentiles as-is, sorted high to low with the weakest kept; `python -m padres_analytics.export.players <dir> [db]`; tests/test_export_players.py. The page that draws them is p8 5.2 in the `xfriars` repo, built 2026-12-10, with glosses on jargon rows and stored results beside expected figures)
- [x] 4.3 Check every 40-man player with data has bars (2026-12-10, 2027 40-man, 40 players, 21 pitchers out of scope because the table ranks batters: 19 of 19 position players have bars, 19 files pass the allow-list; row but no bars: none; no rows at all: none; Mason McCoy's bars are from 2025, since the table has no 2026 row for him and the record carries its season)
