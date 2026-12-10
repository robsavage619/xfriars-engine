# Card spatial spec (start card and game card)

Source: designer spatial review, 2026-12-09. Canvas 540 x 675 CSS px, rendered at 2x (1080 x 1350). One layout system for both cards; every number below is CSS px.

## Rules

- Spacing scale: 4 (label to its value), 8 (line to line, row to row inside one group), 16 (band to band), 32 (group break, and above the footer).
- Frame, not part of the scale: sides 30, top 24, bottom 23.
- Never shrink a gap. Slack sits inside a zone, never between zones.
- 12-column grid, 40 px columns, lines at x = 30 + 40k. Header text column x 30 to 398. Badge slot x 414 to 510, y 24 to 120 (game card: W/L stamp 96 x 96; start card: headshot slot 72 x 96 right-aligned). With no photo the slot stays empty and the header text does not reflow.
- Zones have fixed heights. The hero plot has one fixed size on every card.
- Marks never shrink (7 / 10 / 15 CSS px). Imperfection stays decoration only.

## Start card

| Band | y | Height |
|---|---|---|
| Header | 24-120 | 96 |
| Line strip | 136-176 | 40 |
| Hero | 192-440 | 248 |
| Table | 456-600 | 144 |
| Footer | 632-652 | 20 |

- Header: kicker 24-36 (date and decision tag only), name row 40-72 (display 32, logos 28 tall), headline 80-120 (2 lines at 16/20, top-anchored).
- Hero plot block x 30-294: y-tick gutter 30-46, data square 46-294 by 192-440 (248 px, a 4 ft by 4 ft window, x -2..2, y 0.5..4.5, ticks at integers; zone about 88 px wide, plate below the zone). The plot is the same size on every card.
- Right column x 310-510, top and bottom aligned to the plot: pen note 192-212; IN THE ZONE 220-281 (label 12, numeral 28, "swings missed" 13); CHASED 297-358; status/gold line 366-382 (reserved even when empty); legend 390-438 (bottom-aligned to the plot).
- Table: single-line header 456-470; rows from 474 at 20 px (6 rows or fewer) or 18 px (7 rows). Columns: dot x 30, name 46, thrown 150, mph 230, bar zero 278 (bar to 422), misses/swings right-aligned at 510.
- Off-chart note: inside the plot's top-left corner, short form ("N off chart"), never in the gap between bands.
- Cuts: the text subline that repeats the logos; "feet across the plate and up from the ground" (units go on the ticks: 4 ft, -2 ft, 2 ft); "zone height = this game's average batter" becomes the zone label "strike zone · avg batter"; "Baseline: N earlier starts" and "0 = his earlier average" fold into the column header "vs his N earlier starts"; two-line table headers become one line.

## Game card

| Band | y | Height |
|---|---|---|
| Header (result) | 24-120 | 96 |
| Score line | 136-208 | 72 |
| Balls | 224-344 | 120 |
| (32 gap) | | |
| Decision plate | 376-440 | 64 |
| Line label | 456-476 | 20 |
| Tiles | 480-536 | 56 |
| Other plates | 552-600 | 48 |
| (32 gap) | | |
| Footer | 632-652 | 20 |

- Header: kicker 24-36, sub 40-56 (park and date), record label 72-84, record line 88-108 (streak on this line).
- Score line: display 64 sized to fit the width on one line down to a 40 px floor, baseline fixed; stack only when it cannot fit at 40.
- Balls: two rows of 52 (224-276, 292-344), Padres first, logo only in a box x 30-62, balls from x 78, pitch = min(48, floor(432 / max runs), floor(296 / min runs)); "one ball = one run" sits in the tail of the shorter row.
- Tiles: six, each 73.3 wide, 8 px gutters (x = 30, 111.3, 192.7, 274, 355.3, 436.7). Label above value, full-word labels. The line-label row is always present ("His line" or "Started · NAME · no decision").
- Other plates: one full width, or two at 232 each with a 16 gutter.
- Cuts: team names beside the ball-row logos; "vs Tigers" in the sub line; the ER/IP gloss lines (full-word labels replace them); the "extra innings" arrow note becomes "FINAL · EXTRA INNINGS" in the kicker.

## Shrink order (dense cards)

Zones and gaps never move; marks never shrink. In order: table rows 20 to 18; name 32 to 28 to 24; score 64 to 48 to 40; ball pitch by the formula; plate names 32 to 26; count numerals 28 to 24; headline 16 to 15. After that, fail the render loudly (more than 7 pitch types, a headline over 2 lines, text under 12 px).

## Decisions made on top of the designer's text

- Keep the gold decision plate on the game card. Rob chose it over a paper plate with a gold rule after seeing both (2026-12-09).
- Keep the gold-bar swatch in the start card legend (the table highlight alone does not explain it).
