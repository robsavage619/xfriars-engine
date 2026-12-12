# Visual reference: chart choice and inspiration

Working notes for the `dataviz-designer` agent, read before every CONCEPT and REVIEW. Summarized on 2026-12-09 from four sources Rob picked. The wording here is ours; follow the links for the originals.

| Source | Used for |
|---|---|
| [FT Visual Vocabulary](https://ft-interactive.github.io/visual-vocabulary/) ([text version](https://github.com/Financial-Times/chart-doctor/tree/main/visual-vocabulary)) | Choosing a chart family from the relationship in the data |
| [From Data to Viz](https://www.data-to-viz.com/) and its [caveats gallery](https://www.data-to-viz.com/caveats.html) | Choosing a form from the shape of the data, and the common mistakes |
| [Information is Beautiful](https://informationisbeautiful.net/visualizations/) | What makes a graphic worth sharing |
| [Arto, dashboard design case study](https://medium.com/design-bootcamp/data-visualization-and-dashboard-design-case-study-c639da21e4c9) | Decluttering and context on a single chart |

## Step 1: name the relationship

The FT sorts charts by what the reader should take away. Name the relationship in the claim first, then pick from that family. If two families fit, the claim is not sharp enough yet.

| Relationship | The claim sounds like | Forms to consider | xFriars examples |
|---|---|---|---|
| Deviation | above or below a reference | diverging bar, surplus/deficit filled line, spine | ERA minus FIP, wOBA minus xwOBA, a hitter against league average |
| Correlation | two measures move together | scatter, bubble, connected scatter, XY heatmap | exit velocity against launch angle, chase rate against whiff rate |
| Ranking | position in a list matters more than the value | ordered bar, lollipop, dot strip, slope, bump | where a Padre sits among qualified hitters |
| Distribution | how values spread, and where one value sits | histogram, dot strip, beeswarm, barcode, violin, cumulative curve | bat speed swings, a percentile against the league |
| Change over time | a trend, a break, a streak | line, column, slope, calendar heatmap, Priestley timeline, circle timeline | rolling xwOBA, a hit streak, deadline hauls by year |
| Magnitude | how big, in counted units | column, bar, paired bar, isotype or unit chart, proportional symbol | players acquired, home runs, saves |
| Part to whole | how one total splits | stacked bar, treemap, gridplot or waffle, waterfall | pitch mix, where a hitter's outs go |
| Spatial | location is the story | dot density, heat map, contour | spray chart, strike zone, pitch movement |
| Flow | movement between states | Sankey, waterfall, chord, network | where a plate appearance goes after each count, trade partners |

Notes the FT attaches that we keep:

- Readers assume a correlation is causal unless told otherwise. Our league-control rule exists for the same reason.
- Counted things (players, home runs) suit magnitude forms. Rates and percentages suit ranking, deviation or distribution forms.
- Isotype and unit charts work only with whole numbers. Never draw part of a unit.
- Columns and bars start at zero. Lollipops and dot plots may start elsewhere, with a labeled scale.
- A map or field diagram is for claims about location. A count by fielder position is a bar chart, even in baseball.

## Step 2: check the shape of the data

From Data to Viz starts from what the columns are. Use it to rule forms in or out after step 1.

| Data shape | Fits | Watch for |
|---|---|---|
| One number per category | sorted bar, lollipop, unit chart | sort by value unless the categories have a natural order such as years |
| One number, many observations | histogram, density, dot strip | bin size changes the story; show the sample size |
| One number per category, many observations each | beeswarm, violin, ridgeline, boxplot with points | a boxplot alone hides the shape |
| Two numbers | scatter, 2D density when points pile up | overplotting; aspect ratio changes the perceived slope |
| A number over ordered time | line, area, column | too many lines turn into spaghetti: highlight one, gray the rest, or use small multiples |
| Two points in time per item | slope, dumbbell | better than paired bars for before and after |
| Nested categories | treemap, grouped bar | small segments vanish |
| Links between things | Sankey, chord, arc diagram | only when the links are the claim |
| Coordinates | scatter on the real geometry, hexbin | normalize counts where exposure differs |

## Step 3: mistakes to refuse

Collected from the data-to-viz caveats gallery and the case study. A REVIEW fails any card that does one of these.

Scale and honesty
- A cut y-axis on bars, or proportions drawn out of proportion.
- Two y-axes on one chart.
- Bubbles sized by radius. Size them by area, and prefer length to area when values are close.
- Uneven time intervals drawn as even ones. Years with no data are shown as gaps.
- A window of years or players chosen so the highlighted value looks more extreme. Show the full range the data supports.
- No sample size on a rate or distribution.
- 3D, radial bars, or any ornament that changes a mark's length.

Reading effort
- Unsorted bars.
- A legend where direct labels would fit.
- Rotated or vertical labels. Flip the chart instead.
- A label on every tick, or labels sitting on top of the data.
- A title that names the topic when it could state the finding.
- A number shown with more precision than a fan can use, or with no unit beside it.
- Jargon with no plain-language gloss.
- Mental arithmetic left to the reader. If the gap is the story, draw the gap.
- Stacked charts where the reader must compare inner segments.

Color and craft
- Color that encodes nothing.
- A gradient for categories, or separate hues for a quantity.
- More than a handful of colors. Group the rest as "other".
- Boxes, borders and gridlines that carry no information.
- More than two type families in the data area.
- Elements that align with nothing.

## Step 4: make it worth sharing

David McCandless of Information is Beautiful describes four things a working graphic needs: sound information, a story, a goal, and visual form. Three out of four fails in a predictable way. Good data in a handsome form with no story is boring, which is Rob's word for our flat box-score cards. A story told handsomely with no thought for what the reader should do with it is useless. Ask of every concept: which of the four is weakest here?

Patterns in their work that travel to a 1080 by 1350 card. Where `private/visual_swipe/` exists, open the images and read `private/visual_swipe/INDEX.md` first; it says what to study in each and what not to copy. That folder is private and study-only.

- One shape repeated at different sizes. The Billion Dollar Gram is a treemap of rounded blocks where area is money and hue is category. Each block is labeled inside, bold number first, and small blocks nest inside large ones to show a part of a bigger figure. The reader compares blocks before reading a word. Baseball version: payroll by player, or a season's plate appearances by outcome.
- A familiar chart bent into a memorable silhouette. Their empires piece fans bars around a half circle so the whole reads as one object. Use this only when exact comparison between bars is not the claim, because radial bars are harder to compare.
- Icons that are the data points. Their misconceptions piece is a grid of circles, each with a pictogram, sized by a value. This is the same idea as our baseballs gap chart and the nameplate board: the mark is a thing the reader recognizes.
- A spine with events hanging off it, and callouts in the margin. Their time-travel piece runs one thick bright timeline through many thin arcs, and explains the four strangest crossings in circled notes with a leader line to the exact point. Baseball version: a season line with streaks, injuries and trades arcing off it, and one pen note on the moment that matters. The full piece is far too dense for a phone, so take the structure and a fraction of the marks.
- A restrained palette on a quiet ground, with one color doing the pointing. We already do this with paper, ink and gold.
- A form that can be refilled. The Billion Dollar Gram has kept the same layout from 2008 to 2026 with new numbers. Prefer card forms we could rerun every season.

Annotation carries the story. The case study's strongest step is the last one: after stripping the chart down, add the one piece of context that says what happened. On our cards that is the Rock Salt pen note and the benchmark beside the hero number.

## How the agent uses this

CONCEPT: name the relationship (step 1), confirm the data shape allows the form (step 2), then draw the baseball-native and surprise options from step 4. State which of the four elements each option is weakest on.

REVIEW: run step 3 as a checklist after the readback comparison. Cite the item by name when failing a card.

These notes inform choices and never override Rob's calls in `private/visual_taste_ledger.md` or the fixed brand constraints.
