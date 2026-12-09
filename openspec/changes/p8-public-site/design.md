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

## Risks / Trade-offs

- GitHub Pages cannot send custom response headers. A policy written into the page cannot block framing and HSTS cannot be set. Full headers need another host or a proxy, decided when the domain is bought.
- A path shares its browser origin with the portfolio, so a script flaw in either can reach the other. A subdomain would separate them.
- Move to the custom domain before the site has an audience. Whether GitHub redirects the old address has not been checked, and neither has the domain's availability or price.
- The xFriars wordmark is bright gold, louder than the hairline gold the style guide allows. The name and the wordmark go to the lawyer together.
- Font, D3 and Plot license texts are not shipped beside the files, and their licenses ask for that.
