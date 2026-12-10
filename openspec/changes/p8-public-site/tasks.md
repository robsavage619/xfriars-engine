# Tasks

## 1. Exporter

- [x] 1.1 Define the allow-listed record shape (`export.SiteRecord`, `extra=forbid`)
- [x] 1.2 Build the exporter and run the digit audit and scope guard on its output (`export.export_story`; gates headline, caption and alt)
- [x] 1.3 Fail the build on a field outside the allow-list (`python -m padres_analytics.export check <dir>`)
- [x] 1.4 Export the story's rendered card as a PNG for the share image, only after the card has passed the digit audit, scope guard and layout gates, and name it with alt text in the record (`card.file`, `card.alt`) (reuses the draft's rendered PNG; flag set re-renders the dataset)

## 2. Likeness switch

- [x] 2.1 Add one flag for headshots and logos across the 11 source files and 3 templates (`PADRES_NO_LIKENESS`, one gate in `render/mlb_assets.py`)
- [x] 2.2 Test: every card renders and passes its gate with the flag on (`tests/test_likeness_off.py`)

## 3. Accounts and hosting

- [ ] 3.1 Passkeys or hardware keys on GitHub, the registrar and any new host
- [ ] 3.2 Check `robsavage.ai` availability and price; buy it and set a transfer lock
- [ ] 3.3 Decide path or subdomain, and host or proxy for full headers
- [ ] 3.4 Locked dependency versions, vulnerability alerts, deploy permissions limited to this site

## 4. First page

- [x] 4.1 Create the `xfriars` repo with Astro
- [x] 4.2 Design type, layout and the four interactions against labeled sample values
- [x] 4.3 Content security policy with no third-party scripts; download the chosen free font files at build time, pin them and serve them from the site's own origin; test the animation libraries under it
- [ ] 4.4 Build one story page on a phone under the 150 KB and 60 fps budget, with reduced motion honored (2026-12-09 pane check at 375 wide: script 1.9 KB, no long tasks, no frame over 34 ms while scrolling the page; the pane renders at 30 Hz, so 60 fps still needs a real phone. 2026-12-10 headless Chromium at 375x812, 2x, touch, chase-rate story page, after the player-page changes: 7 requests, 172.2 KB total with fonts and images, script 1.9 KB of the 150 KB limit; 120 scroll frames, slowest 17.7 ms, none over 34 ms, no long tasks; no CSS or JS animations exist on the page, so reduced motion has nothing to turn off and gave the same numbers (slowest frame 17.2 ms). Headless is not a phone: the check stays open until it runs on a real device)
- [x] 4.5 Measure the bundle and drop Motion or GSAP if one is not earning its weight
- [x] 4.6 Read taste-skill's `consistency.mjs` and list which checks run on an Astro page without its kit; keep those, skip the rest
- [x] 4.7 The story page's `og:image` is the card the engine already rendered for it, so a shared link shows the picture (card prototype in `render/chase_card.py`; stays unaccepted until Rob signs off)

## 5. Rest of the site

- [x] 5.1 Home page (2026-12-10: logo header, the story card, links to players, the cutting room and the method page, shared footer; still `noindex` while the sample flag is set on it)
- [x] 5.2 Player pages (2026-12-10: `/players/` index and one page per 40-man position player in the `xfriars` repo, fed by `export/players.py`; phone and desktop renders reviewed by dataviz-designer, two rounds. 19 of 19 position players have a page; pitchers have none, the ranks table is batters only)
- [x] 5.3 Method page (2026-12-10: `/method/`, where a number comes from, what checks it, how far back each source reaches as a timeline, why a big number can be noise; designer readback and review, fixes applied)
- [x] 5.4 Source credits, Retrosheet notice and non-affiliation statement on every page (2026-12-10: all pages use `src/components/Footer.astro`; `scripts/check-budget.mjs` fails the build when a page lacks any of the three, red-green checked on a page without them; 23 pages pass)
- [x] 5.5 Ship font and library license texts beside the files (2026-12-10: Big Shoulders Display, Space Grotesk, Caveat and Rock Salt license texts copied to `public/licenses/` at build and linked from every footer; the build fails on a broken license link. No D3, Plot or animation library is installed, so none needs a text)

## 6. Launch

- [ ] 6.1 Lawyer review of the marks section, the brand name and the wordmark
- [x] 6.2 Move the engine `docs/` pages off Google Fonts
- [ ] 6.3 Deploy only when phase 1, the exporter gates and the likeness switch are all done
