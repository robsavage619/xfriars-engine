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
- ui-ux-pro-max-skill (github.com/nextlevelbuilder/ui-ux-pro-max-skill, MIT, read 2026-12-09) is a reference, not an install. Borrow its Astro stack rules (zero JS by default, `client:visible` for islands below the fold, content collections with a Zod schema, which fits the exporter's JSON as a second check on every field), its motion timings (150 to 200 ms for hover feedback, one or two animated elements per view), and its UX rows on accessibility. Skip its design system generator, which picks styles and palettes from product types such as SaaS and spa and would overrule the xFriars style guide, its default blue chart colour, and its Tailwind default. Its CLI is a global npm install that writes skill files into every project, so do not run it.
- Two borrowed rules need a scope so they do not fight the five interactions. The limit of one or two animated elements per view means at most two of those interactions animate at once; each starts only when the reader triggers or reaches it. The 44 pixel tap size applies to controls: links, buttons and the date scrubber. Chart marks keep their size and get a larger invisible hit area plus a keyboard path, which the focus interaction already requires.
- Not borrowed from taste-skill: shader grounds, its scroll scenes (the chart morph on scroll stays) and WebGL (they break the 150 KB script and 60 frames per second budget, and WebGL is already a non-goal above); random palette and type dealing (the style guide fixes the look); its photo library (the likeness switch decides what shows a face); "one section per screen" (a story page with a chart and its proof scrolls).

## Risks / Trade-offs

- GitHub Pages cannot send custom response headers. A policy written into the page cannot block framing and HSTS cannot be set. Full headers need another host or a proxy, decided when the domain is bought.
- A path shares its browser origin with the portfolio, so a script flaw in either can reach the other. A subdomain would separate them.
- Move to the custom domain before the site has an audience. Whether GitHub redirects the old address has not been checked, and neither has the domain's availability or price.
- The xFriars wordmark is bright gold, louder than the hairline gold the style guide allows. The name and the wordmark go to the lawyer together.
- Font, D3 and Plot license texts are not shipped beside the files, and their licenses ask for that.
- taste-skill's finish gate cannot be adopted whole. `gate.md` says it fails a page that has no `data-enter` hero entrance or no dealt "moment", and it checks that the files it loads from its own `assets/` folder are unedited. An Astro page without that kit would need waivers, and more than five waivers is itself a failure. Its checker, `consistency.mjs` (11,485 lines, Node 22, no dependencies), opens its own headless Chrome. Its header says the layout, containment, text, nav, button and wiring checks (off-viewport, spill, cut-text, overlap-text, contrast, tap-size, heading-order, collide) measure the rendered page, so they should run on an Astro build. The hero-enter, moment-none, effect-repeat and card-layout checks, and the copy checks that need a product category, belong to its kit. I read the header and the check list, not every line, and have not run it. A run on a built sample page is the proof. Chromium cannot launch inside the sandbox, so that run goes through the Terminal tab.
