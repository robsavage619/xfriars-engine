# Drawing Padres baseball

An xFriars feature starts with a question a fan might ask on the walk out of Petco. What would count as a comeback for Duran? Where did Gwynn rank on his own team? If the evidence is still coming in, sketch provisional forms around the question. Verify the answer and write it in a sentence before committing to a design. If a still says everything, publish the still.

## What is settled and what is open

Rob’s December 11, 2026 decisions apply across both repos.

- **Current social cards** keep the established static PNG treatment, real logo, warm stock, espresso ink, gold, Big Shoulders Display and Space Grotesk. Match the working card family for pen lettering. Rock Salt is the chosen marker for new notes. Existing Caveat artwork can stay.
- **Historical cards and web features** can take their own direction. Choose the typography, composition, illustration and palette for the evidence and its period. Motion is available on the web. A historical share card must also work as a still.
- **Homepage** keeps the field and the featured story together. The field is evergreen. The lead changes with the reporting. This replaces the earlier player-free opening sheet.

The examples below are starting points. A decade can support many visual languages. A second 1989 piece should have a good reason to use pinstripes again. Retain the source, accessible reading order, truthful scale, unit and scope in every treatment. For a piece about a past season, start with `private/ERA_STYLE.md` when available; it points to the era concept playbooks.

## How to find an original form

Start with the records. Name the unit, the comparison and the surprise in words a fan would use. Identify what the data cannot tell us. Then work through the [chart reference](VISUAL_REFERENCE.md) and sketch three alternatives in the concept review.

1. **Plain.** Draw the clearest conventional chart. This is the comparison every other idea must beat.
2. **Baseball.** Pick an object whose geometry already means something in the game. Say exactly what its length, location, count or interval will encode.
3. **Unexpected.** Borrow a way of organizing information from the subject outside baseball. Try a weather map, a theater seating plan, a timetable or a musical score. Change the way the reader sees the relationship, not just the surface treatment.

For example, suppose the question is how much rest a club gets between road games. A dot plot makes the shortest intervals easy to rank. A scorebook can pair consecutive games. A sleeper-train timetable can show the interval between the final out and the next first pitch on a common time axis. Choose the timetable if the handoff between games is the finding. Use the dot plot if rank is the finding. Without actual travel or sleep records, call the interval time between games. Never draw an invented flight or claim a player slept for that duration.

Cover art can make an association the chart cannot. Pair something from baseball with something specific to the question. For example, a scuffed baseball resting on a hotel wake-up slip could introduce the rest story. The chart still carries the evidence. Use cleared imagery and record the source, license and credit. Keep the visual treatment specific to the story.

**Quick pitch.** “A fan wonders ___. Each ___ represents ___. The reader should notice ___ first. This form beats the plain chart because ___. The evidence stops at ___.” Use this in the concept discussion, without adding a separate deliverable.

## What belongs to the house

Use warm paper, a crisp ink drawing, compact display type and one handwritten observation worth reading. Let the pen point to the surprise. Put definitions and qualifications in the typeset text. Keep numbers out of decorative marks unless they come from the record. Gold leads the reader into a current story. A label, outline or position must still carry the finding without color.

A margin guide answers three questions. What is being measured? Which direction is better? Compared with whom? Give the comparison the same season, minimum playing time and weighting as the export. A rank midpoint and a league average answer different questions. On a phone the guide follows the chart in reading order.

## Date the illustration

Choose the year of the evidence. Sketch from the period's printed programs, uniforms and card layouts. Use the club palette below as working swatches sampled from digital reproductions. These are approximate screen colors. Verify the specific uniform and license any new display type before publication.

| Seasons | Ink and accent | Starting point for an illustration |
|---|---|---|
| 1969–84 | #61371E and #FFCD05 | Pick the exact season first: the uniform lettering changed in 1972, 1974, 1978, 1979 and 1980. Keep a full gold ground for 1972–73, and add orange only from 1980. Outline the yellow in brown. |
| 1985–90 | #462425 and #E35625 | A pinstriped uniform, hard offset type and a baseball card corner. The 1989 feature uses Jost 800. |
| 1991–2003 | #0A2343 and #E35625 | A cable broadcast score strip with compact numerals. Keep silver for the ground. |
| 2004–19 | #0E2346 and #B7A66D | An early ballpark ticket with a sand field and navy rules. Keep light blue away from sand in comparisons. |
| 2020 onward | #1C1714 and #C99A2E | A measured field plan with Big Shoulders Display, Space Grotesk and a Rock Salt note. |

The archive should read as the right club era with the date covered. The paper and the analyst's voice should still feel familiar with the logo covered. The 1989 uniform is an illustrative season marker. Its 89 is the year.

## Straight out of the year

Rob, December 29, 2026: "I can't emphasize this enough that the design of the elements has to feel straight out of that year/decade." For a piece about a past season this comes before every other style choice, the house look included. It covers each element: headline, numerals, axis, rules, bars, shading, notes, source line, figures, ground, buttons and motion. The logo, accessibility and honest numbers still apply.

Before the first idea, run the brief from the engine root with the season and the relationship in the claim:

```sh
uv run --no-sync python private/reference_library/concepts.py brief 1987 "change over time"
```

It prints how each part was made that year, the giveaways that expose a fake, how things moved, what has been made lately, the forms that have rested, and one form from another decade. On a checkout without `private/`, find real objects from the season and write down the same facts from sources you opened.

1. **Pick the object, then build all of it.** Choose one thing from that season and make every part the way its makers did. A modern chart in old colors fails.
2. **Use only what they had.** Each part needs a period object behind it. Ideas from other decades belong in the early sketches. They can change the form. They leave no trace on the finished page. Callouts count too: a small white box with a fine arrow over the plot looks recent, so point things out the way that year's pages did. Keep the chart easy to read even where the period was messier.
3. **Dress the controls too.** The replay button, focus ring and mobile layout are where the present leaks in. Give the button the shape of a switch, key or printed box from the object. Keep it a real button that a keyboard can reach.
4. **Set the small type first.** On December 29, 2026 a blind judge dated eight of our historical pieces, some of them approved, to 2021-23. The big names passed. Inter, Space Grotesk and DM Sans in the small type gave them away first, then the phone-column spacing, the thin computer-exact chart and the perfect edges. No house screen font appears on a historical piece. Use the kinds of faces in the brief, and do not carry one headline face across 1972 to 1984.
5. **Print everything with one process.** If a dot-matrix printer made the page, it made the logo, the notes and the source line too. A smooth vector logo or neatly set paragraph on that page gives it away. Where the period really mixed processes, such as a preprinted form, only the parts that never change from page to page belong to the form. Real machines were also a little uneven: vary the ink the way the process did, and never move a data mark to do it.
6. **Pass a blind dating.** Give a fresh agent only the rendered image. Tell it to ignore the subject, written dates and team colors, give the year the elements look made, and name anything that could not have been made then. Mix in two genuine objects from the picture shelf, so you know the judge can tell. The guess must land in the piece's own period. Fix every impossible element it names, or write down the period source that shows it is wrong.

## Decide how much motion the story earns

Start with the finished chart. What would the reader miss if the picture never moved? Word count, the age of the subject and the number of charts do not decide the treatment.

1. **A comparison.** Leave it still. If a particular mark is easy to miss, draw one short ink accent as it enters view. Chase circles the final rate. Duran’s pitch-height comparison outlines the middle band. Both periods and all counts remain available.
2. **One transformation.** Play it once in place, then hold the answer. Give the reader replay when the transformation carries the idea. The 1989 shirt becomes a ranking in about a second and a half. Reading the chart costs no extra scrolling.
3. **A sequence.** Pin one chart in a deep dive only when all three tests pass. Can the reader track the same units throughout? Are there two distinct changes that answer different questions? Would seeing the end alone obscure how one group came from another? For Duran, first identify who improved, then separate the recoveries within that group. Keep the non-improvers in place.

At story review, write one sentence explaining why each pin earns the reader’s time. If two consecutive beats simply spotlight different labels, combine them into a single comparison. Never reserve blank scrolling space for a caption. Keep the whole answer in the source markup for print, reduced motion, small screens and script failure.

## Move the way the year moved

A moving piece about a past season borrows its motion from something a San Diego fan could have watched that year, such as a bulb scoreboard, a game console or a broadcast score box. Smooth easing on a 1978 piece dates it to now. The brief lists the choices.

1. **Name the machine.** Say what moved, in which years, and what drives each step.
2. **Give the motion a job in the data.** A bulb lights for each run. A card flips for each game. If the motion carries no order, count, duration or before-and-after, leave the chart still.
3. **Keep its steps.** A machine that changed in steps changes in steps here, with no easing between them. Many speeds in the brief are marked inferred. Treat those as a starting point and tune them by eye.
4. **Hold still what the machine held still.** Panels, frames and lettering do not drift in.
5. **Finish on the chart.** The last frame is the full answer and matches the still. A single reveal takes about a second and a half. A piece that counts events one at a time can run to about twelve seconds, as the 1972 draft does, with the headline readable from the start and a replay control.
6. **Leave out fake age.** Scan lines, film scratches, flicker and glow are effects. Use one only when the source shows it and it helps the reader.

Two pieces in a row never share a motion or a kind of machine. In the first test of this guide, two designers working apart both chose a computer printout, so record the pick with `concepts.py used` as soon as the concept is settled, before building. Delete the entry if the piece is dropped. Current stories follow the same steps with something fans see now. Run `concepts.py` with no arguments after Rob accepts a piece: it fails on an accepted card nobody recorded, a season without a parts kit, and any season running short of motions. When the shelf runs short, add a sourced entry before designing.

## Report the movement

For each scene, record the unit, what stays still, what changes, and what would invalidate the comparison. Give the artist the counts and the coverage window with the script.

| Question | First frame | Change | Last frame and check |
|---|---|---|---|
| Can Duran get back? | One ball per season at actual wOBA. | Draw the expected line on the same axis. | Mark the fall from the peak and the current gap separately. Neither is a forecast. |
| Where are the misses? | Two years of four-seam swings, fixed height bands. | Outline the middle band once. | Keep both counts legible. Pitch height is measured in feet because zone boundaries changed. |
| How often did similar hitters recover? | One dot per qualifying hitter-season. | Separate those who improved. Split only that group again. | The open dots stay still. The final groups must sum to the first frame. State the playing-time filter and survivor bias. |
| Who led the 1989 team? | One jersey stripe per player. | Hold the belt at zero and shrink each stripe to signed bWAR. | Label Gwynn and both starters together. Include players below zero and mark exact zeros. |

Never interpolate a made-up statistic between two observations. Move the mark while keeping the displayed value tied to the measured data. The story should survive scrolling backwards, a still image, reduced motion and a reader who skips to the end.

## Pass the work on

Use the [designer brief](../.claude/agents/dataviz-designer.md) for the three visual reviews and the [independent data review](DATA_NERD.md) for reporting. From the engine root, follow `../xfriars/AGENTS.md` and the motion examples in its README. If working from a single repo, use the guidance available locally and flag any cross-repo checks still open.

Keep explicit, reusable decisions here with their date and scope. When a palette changes, update the standalone swatches in the site’s `CLAUDE.md` too. A shipped experiment is evidence of what was tried. Record it as a preference only when Rob says so. Keep private quotes and rejected drafts in the local ledger. An older example never overrides a newer explicit decision. If two current directions conflict, name both and ask.

## Reproduce the example

Run from the engine with the historical database available.

```sh
uv run python -m padres_analytics.export.archive ../xfriars/src/data 1989
uv run pytest tests/test_export_archive.py
```

The archive export groups the Padres rows in hist.bwar_player_seasons by Baseball Reference ID before ranking. It includes batting and pitching, preserves negatives and shares ranks for ties at display precision. The team total uses unrounded rows. The [team page](https://www.baseball-reference.com/teams/SDP/1989.shtml) supplies Gwynn's batting average and the [NL standings](https://www.baseball-reference.com/leagues/NL/1989.shtml) supply the record and division gap. Keep those credits beside the feature.

Before release, compare the export to the source, get a blind read of the final frame, then watch the transitions at phone and desktop widths. Check that a mark can be followed through a split. Use the site's README for the browser check and [VISUAL_LIBRARY.md](VISUAL_LIBRARY.md) for static card specifications.
