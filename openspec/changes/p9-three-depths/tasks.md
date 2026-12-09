# Tasks

## 1. 9a Glossary

- [x] 1.1 Add a test that fails when a registry metric has no glossary entry (test_every_registry_metric_has_an_entry in tests/test_glossary.py, added in d51cb37)
- [x] 1.2 Fill the gaps, starting with OPS (registry metrics and OPS already glossed in d51cb37; test passes, no gaps)

## 2. 9b Three depths

- [ ] 2.1 Add verdict, gloss and proof to the exporter's record
- [ ] 2.2 Render the three stacked on the story page

## 3. 9c Cutting room

- [ ] 3.1 Search prior art
- [ ] 3.2 Export rejects with reasons from `pad boring`
- [ ] 3.3 Build the page and regenerate it on each run

## 4. 9d Percentile bars

- [x] 4.1 Finish and commit the card version of the blue to red bars (verified by reading card_poster.html.j2 percentile ramp and poster.py; last commit f79ceaf)
- [ ] 4.2 Build the bars on player pages from `statcast_batter_percentile_ranks`
- [ ] 4.3 Check every 40-man player with data has bars
