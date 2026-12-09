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
- Measured on the first story page (2026-12-09): all three interactions, the rolling number, the scroll morph and the date-scrubbed spray chart, run on plain script at 2.5 KB raw (1.2 KB gzip) against the 150 KB limit. Motion, GSAP, NumberFlow and flubber are not installed. Add one only when an interaction needs what plain script cannot do. The page also builds without React.
- Fonts for the site are Big Shoulders Display and Space Grotesk, the faces the shipped poster cards use. The engine's `tokens.py` still names Barlow Condensed and Inter, so the two disagree until one is changed.
- Five interactions set the feel: a headline number rolls from its July 18 value to its final value; a home page card expands into its story page; a chart morphs from first half to second half on scroll; a spray chart is scrubbed by date; focus or hover on any mark shows the play behind it, by keyboard too.
- A separate repo. A takedown aimed at a repo shared with the portfolio could hit both.
- Type, layout and interactions can be designed before the exporter exists, against labelled sample values.
- Fonts are free families with an open licence, such as the ones on Google Fonts. The build downloads the files once, pins the version and serves them from the site's own origin, so no reader's browser calls Google. This costs nothing and keeps the content security policy free of third-party hosts. Three families at most, as compressed web-font files, each with its licence text beside it (task 5.5): Big Shoulders Display and Space Grotesk for type, and Caveat for hand-drawn chart annotations only, as on the cards. The site carries the cards' identity of handwritten marks on modern data graphics, so each chart gets at least one hand-drawn note and stroke, with its words read from the data file.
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
- taste-skill's finish gate cannot be adopted whole. `gate.md` says it fails a page that has no `data-enter` hero entrance or no dealt "moment", and it checks that the files it loads from its own `assets/` folder are unedited. An Astro page without that kit would need waivers, and more than five waivers is itself a failure. Its checker, `consistency.mjs` (11,485 lines, Node 22, no dependencies), opens its own headless Chrome. Run on 2026-12-09 against two sample pages (a clean story page and one with seven seeded faults, at 1440 and 390 pixels, quick mode), it caught all seven faults: low contrast, small tap targets, a box wider than the phone, clipped text, a skipped heading level, a missing alt and dead anchors. The clean page still failed 27 findings across 12 checks. Eight are the kit's page rules (a nav bar, a hero button, a product-category headline, one screen per section, every section inside a `.wrap`), and one, a figure larger than the h1, conflicts with the big-number cards. The other three were real or near-real: a gold focus ring at 2.93:1 on paper (3:1 needed; the colour was my sample's, so test the real tokens), a nav 12 pixels off the page margin at 390, and a false positive on a visually hidden skip link at 320. Keep: off-viewport, cut-text, text-contrast, tap-size, img-alt, heading-order, links, focus-visible, skip-link, off-grid, reduced-motion, loop-pause, hidden-content, page-meta and share-meta. Skip: nav, cta, copy-headline, copy-fact, copy-headings, nav-labels, moment-none, hero-screen, section-height, section-air, one-section, container-edges, heading-scale, scroll-reveal and section-tile. A full run (no `--quick`) on two motion pages confirmed the motion checks: a pulse that never stops, ignores reduced motion and hides text until a script runs failed loop-pause, reduced-motion and hidden-content, and the same page with a three-pulse loop and a reduced-motion rule passed the first two. `--no-rhythm` skipped all the section rules (hero-screen, section-height, section-air, one-section, container-edges). `--no-tiles` skipped section-tile. With both flags every seeded fault was still caught on all four pages, and the clean page fell from 27 failures to 9. What still fails has no flag: nav, cta, copy-headline, copy-fact, heading-scale and scroll-reveal. Those stay waived or ignored, which is another reason the finish gate stays out. Two motion results need a decision. hidden-content also failed the good page, because the reveal stayed hidden when the observer callback never fired, so every reveal needs a timed fallback. scroll-reveal fails any fade-in on scroll. The story page's scroll chart morph passed scroll-reveal, scroll-linked and pinned, so it does not collide. Chromium cannot launch inside the sandbox, so every run goes through a terminal outside it.
