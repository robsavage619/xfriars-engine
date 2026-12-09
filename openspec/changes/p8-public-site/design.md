# Design

## Context

Decided 2026-12-08: the portfolio deploys to GitHub Pages and no domain has been bought. Rob plans to buy `robsavage.ai` and wants the site at `robsavage.ai/xfriars`. The engine repo was renamed to `xfriars-engine` so the site's repo can take the `xfriars` name. Headshots and logos stay for now as an accepted risk, decided the same day. None of the marks section is legal advice and a lawyer should review it before launch.

## Goals / Non-Goals

**Goals:**

- One finished story page on a phone.
- Then the home page, player pages and a method page.

**Non-Goals:**

- The per-game archive, which follows phase 6.
- Smooth-scroll libraries, a database in the browser, WebGL and prebuilt animated component packs.
- An email channel or feed.
- Video.

## Decisions

- Astro with React islands, the same pair the Studio and Rob's other site use.
- Astro view transitions for page handoffs, Motion for interface motion, GSAP for scroll stories only, NumberFlow for numbers, D3 modules with hand-written SVG for charts, flubber and `d3-interpolate-path` for chart morphs.
- Motion and GSAP overlap. Measure the first page's bundle and drop one if it is not earning its weight.
- Five interactions set the feel: a headline number rolls from its July 18 value to its final value; a home page card expands into its story page; a chart morphs from first half to second half on scroll; a spray chart is scrubbed by date; focus or hover on any mark shows the play behind it, by keyboard too.
- A separate repo. A takedown aimed at a repo shared with the portfolio could hit both.
- Type, layout and interactions can be designed before the exporter exists, against labelled sample values.
- Fonts are free families with an open licence, such as the ones on Google Fonts. The build downloads the files once, pins the version and serves them from the site's own origin, so no reader's browser calls Google. This costs nothing and keeps the content security policy free of third-party hosts. Two families at most, as compressed web-font files, each with its licence text beside it (task 5.5).
- taste-skill (github.com/Leonxlnx/taste-skill, MIT, read 2026-12-09) is a source of checks and rules, not an installed skill. A global install adds a Stop hook that gates every session once armed. If it is ever used, install it inside the `xfriars` repo only.
- Borrowed from taste-skill: browser checks at 1440, 1024, 820, 768 and 390 pixels plus a walk at 320; a reduced-motion check that nothing stays hidden; 44 pixel tap targets; contrast, heading order, image alt text, skip link and focus ring; a copy linter that bans slop words (it fits `VOICE.md`); equal left and right content edges; a finish gate that stops after three rounds and takes waivers only with a written reason.
- Not borrowed: shader grounds, scroll scenes and WebGL (they break the 150 KB script and 60 frames per second budget, and WebGL is already a non-goal above); random palette and type dealing (the style guide fixes the look); its photo library (the likeness switch decides what shows a face); "one section per screen" (a story page with a chart and its proof scrolls).

## Risks / Trade-offs

- GitHub Pages cannot send custom response headers. A policy written into the page cannot block framing and HSTS cannot be set. Full headers need another host or a proxy, decided when the domain is bought.
- A path shares its browser origin with the portfolio, so a script flaw in either can reach the other. A subdomain would separate them.
- Move to the custom domain before the site has an audience. Whether GitHub redirects the old address has not been checked, and neither has the domain's availability or price.
- The xFriars wordmark is bright gold, louder than the hairline gold the style guide allows. The name and the wordmark go to the lawyer together.
- Font, D3 and Plot license texts are not shipped beside the files, and their licenses ask for that.
- taste-skill's finish gate cannot be adopted whole. `gate.md` says it fails a page that has no `data-enter` hero entrance or no dealt "moment", and it checks that the files it loads from its own `assets/` folder are unedited. An Astro page without that kit would need waivers, and more than five waivers is itself a failure. Individual checks may be portable. Its checker is a single 1 MB script (`consistency.mjs`) that has not been read, so which checks stand alone is unverified.
