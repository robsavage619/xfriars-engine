---
title: The Padres Offense Isn't As Bad As It Looks
subtitle: Seven regulars hitting below their contact quality. The numbers say better days are coming.
dek: Nearly every bat in the Padres lineup is outrunning its luck in the wrong direction. xwOBA says the results will catch up, eventually.
author: Rob Savage
date: 2026-06-21
tags: [Padres, Offense, xwOBA, Cronenworth, Machado, Tatis]
# Prose numbers held by no figure: two checked averages, two old values quoted in the
# correction note, and the speed in an illustrative example.
facts: [".144", ".225", ".198", "21", "105"]
figures:
  - id: luck_gaps
    kind: dumbbell
    title: "Actual and expected wOBA, 2026 Padres regulars (min 80 PA)"
    caption: "Positive = contact quality better than results. Cronenworth's +.072 is well outside the normal range."
    source: "Baseball Savant, through June 18, 2026"
    x: ["Cronenworth", "Tatis", "Machado", "Merrill", "Fermin", "Bogaerts", "Laureano", "France", "Sheets", "Andujar"]
    y: [0.072, 0.037, 0.037, 0.037, 0.032, 0.024, 0.019, -0.007, -0.009, -0.019]
    series:
      - name: "Actual wOBA"
        x: ["Cronenworth", "Tatis", "Machado", "Merrill", "Fermin", "Bogaerts", "Laureano", "France", "Sheets", "Andujar"]
        y: [0.232, 0.314, 0.270, 0.280, 0.234, 0.293, 0.293, 0.315, 0.333, 0.304]
      - name: "What the contact earned (xwOBA)"
        x: ["Cronenworth", "Tatis", "Machado", "Merrill", "Fermin", "Bogaerts", "Laureano", "France", "Sheets", "Andujar"]
        y: [0.304, 0.351, 0.307, 0.317, 0.266, 0.317, 0.312, 0.308, 0.324, 0.285]
    highlight: "Cronenworth"
    y_label: "Earned, not paid"

  - id: full_table
    kind: table
    title: "2026 Padres hitters: contact quality vs. results (min 80 PA)"
    source: "Baseball Savant, through June 18, 2026"
    columns: ["Player", "PA", "wOBA", "xwOBA", "Gap"]
    rows:
      - ["Cronenworth", 114, ".232", ".304", "+.072"]
      - ["Tatis Jr.", 314, ".314", ".351", "+.037"]
      - ["Machado", 296, ".270", ".307", "+.037"]
      - ["Merrill", 294, ".280", ".317", "+.037"]
      - ["Fermin", 142, ".234", ".266", "+.032"]
      - ["Bogaerts", 274, ".293", ".317", "+.024"]
      - ["Laureano", 206, ".293", ".312", "+.019"]
      - ["France", 154, ".315", ".308", "-.007"]
      - ["Sheets", 241, ".333", ".324", "-.009"]
      - ["Andujar", 198, ".304", ".285", "-.019"]
    highlight_row: 0
---

*Correction, December 8, 2026. The first version of this article had these errors, now fixed. Jake Cronenworth was hitting .144, not .198. Seven hitters had positive gaps, not six. It compared Cronenworth's xwOBA with a batting average and presented Manny Machado's .270 wOBA as a team figure. It gave Gavin Sheets a batting average in the .290s; it was .225. The data runs through June 18, not June 21. Two league averages that could not be reproduced have been removed.*

Jake Cronenworth is hitting .144. You probably know this. You've maybe used words like "washed" or "lineup black hole." The hits aren't coming, the line looks ugly, and it's been going on long enough that patience is running thin.

The problem is that Cronenworth's contact doesn't agree.

Strip out where the fielders happened to be, strip out the balls that caught a bad hop or died on the warning track, and look only at the quality of what he's actually hitting (the exit velocity, the launch angle, the physics of the batted ball) and you get a .304 xwOBA, against an actual wOBA of .232. Not great, but far better than what he has to show for it.

That gap is the story of the 2026 Padres offense.

## What xwOBA is and why it matters

Before going further: xwOBA (pronounced "expected woba") measures what a hitter's results *should* look like based purely on contact quality. Every batted ball gets a probability attached to it. A 105 mph line drive to left-center has a high expected value; a 72 mph weak grounder to short has a low one. Add those up across a season and you have a baseline stripped of fielding luck, park effects, and random sequencing.

A player's wOBA and his xwOBA don't have to match. In any given stretch, a ball can find a gap or find a glove regardless of how hard it was hit. But over enough plate appearances, they tend to converge. Large gaps are more likely to close than to persist.

Cronenworth's gap right now, **+.072**, is enormous. The league average gap in 2026 is essentially zero. That puts him in the tail of the distribution, not merely on the wrong side of it.

## The whole lineup is running this way

Cronenworth is the extreme case, not the only one. Seven of the ten Padres regulars with 80 or more plate appearances are running positive gaps, meaning their contact quality is outpacing their results.

[[figure:luck_gaps]]

Tatis, Machado, and Merrill are all sitting at +.037. That's not a rounding error; it's a real, systematic drain on the offense. Machado's wOBA is .270. His contact says .307. The Padres version of Manny Machado has been quietly walking into the box and hitting the ball well; the scoreboard just hasn't been cooperating at the rate the contact deserves.

Fermin (+.032), Bogaerts (+.024) and Laureano (+.019) are running similar quiet deficits. Put it together and you have a lineup where nearly every bat has been a little snakebitten, a little overdue.

[[figure:full_table]]

## The counterpoint: Sheets is on the other side

Gavin Sheets has a .333 wOBA and you feel good about it. His xwOBA says pump the brakes: at -.009, his results have been slightly *better* than his contact warrants. The gap is small enough that you shouldn't panic, but it's a flag. What Sheets has done this year is real, and his contact quality is genuinely above-average. The exact line he's posted has had some favorable sequencing baked in.

Andujar (-.019) is the cleaner case of outrunning contact. The results look serviceable. The underlying contact is shakier.

## What to do with this

None of this guarantees the offense turns a corner. Large positive luck gaps can close in two directions: results come up to meet the contact quality, or the contact quality falls to meet the results. Cronenworth's track record suggests the former is more likely, since he hasn't forgotten how to make contact, but individual streaks are not regressions, and the schedule doesn't care about sample sizes.

What the xwOBA picture does tell you is that this offense has been worse than the contact deserves. When seven regulars are underperforming their batted-ball quality simultaneously, some of it is going to revert. The question is whether it happens in time to matter.

The math says these bats are better than their results. The calendar will eventually catch up with the math.

---

*Data: Baseball Savant, through June 18, 2026. Minimum 80 plate appearances. xwOBA uses Statcast's estimated wOBA from launch speed and angle, independent of fielder positioning.*
