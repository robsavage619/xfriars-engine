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

## Decide how much motion the story earns

Start with the finished chart. What would the reader miss if the picture never moved? Word count, the age of the subject and the number of charts do not decide the treatment.

1. **A comparison.** Leave it still. If a particular mark is easy to miss, draw one short ink accent as it enters view. Chase circles the final rate. Duran’s pitch-height comparison outlines the middle band. Both periods and all counts remain available.
2. **One transformation.** Play it once in place, then hold the answer. Give the reader replay when the transformation carries the idea. The 1989 shirt becomes a ranking in about a second and a half. Reading the chart costs no extra scrolling.
3. **A sequence.** Pin one chart in a deep dive only when all three tests pass. Can the reader track the same units throughout? Are there two distinct changes that answer different questions? Would seeing the end alone obscure how one group came from another? For Duran, first identify who improved, then separate the recoveries within that group. Keep the non-improvers in place.

At story review, write one sentence explaining why each pin earns the reader’s time. If two consecutive beats simply spotlight different labels, combine them into a single comparison. Never reserve blank scrolling space for a caption. Keep the whole answer in the source markup for print, reduced motion, small screens and script failure.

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
