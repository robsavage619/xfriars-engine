# Phase 8: a public site

Source: `docs/GAP_PLAN.md`. Not sized in the plan. The first page waits for phase 1 and for the exporter.

## Why

The account has cards and no home. A static site gives each card a story page with the proof behind it, and shows the engine as part of Rob's portfolio.

## What Changes

- A JSON exporter in the engine whose output passes the digit audit and the scope guard.
- A static site in its own repo that reads that JSON and never computes a stat.
- A security baseline: static files only, a content security policy, no third-party scripts.
- A flag that turns off headshots and team logos everywhere, built before launch.
- One finished page first, on a phone, under a budget the build can fail.

## Capabilities

### New Capabilities

- `site-export`: The engine hands the site verified JSON, so the rule that numbers come only from the engine holds on the web too.
- `public-site`: A static site that presents the engine's stories and never computes a number of its own.
- `site-security`: The site has nothing to break into, and a flaw in it cannot be used against the portfolio it shares an origin with.
- `likeness-switch`: One flag removes every player headshot and team logo from cards and the site on the same day a takedown arrives.

### Modified Capabilities

None.

## Impact

A new exporter module in the engine. A new `xfriars` repo (Astro). The 11 source files, 3 card templates and 2 tests that use headshots or logos, and `data/mlb_assets`. The engine's `docs/` pages, which load Google Fonts against the rule above.
