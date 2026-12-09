# Turning point rule (task 3.1)

## What the data can support

Checked against padres.db on 2026-12-09:

- `game_box`: 162 Padres games for 2026, final score, innings, and winning, losing and save pitcher ids. All 162 have a W and an L pitcher.
- `player_game_logs` (pitching): Padres pitchers only, one line per appearance (innings, hits, runs, earned runs, walks, strikeouts, pitches, started or not). No opponent lines.
- `statcast_pitches`: no inning, outs, score or event columns, and Padres pitchers only for these games.
- `live_pitches`: has inning and half, but covers one game (126 rows). Unusable.
- No play-by-play, no run-by-inning table, and no win-probability table. A real win-probability swing cannot be computed.

## The rule

The turning point is the pitcher charged with the loss. Under official scoring (rule 9.17) the loss goes to the pitcher responsible for the run that gave the winning team the lead it never gave up. So the decisive run is, by definition, on that pitcher's ledger.

`build_game_facts` returns `turning_point` with the losing pitcher's id, which side he pitched for, the final margin, and his line when he is a Padre. Role (starter or reliever) is set only for Padres pitchers. Fully deterministic: it reads `game_box` and `player_game_logs`.

## Ceiling

It says who was on the mound for the run that decided the game. It cannot say when (inning, score, outs), how large the swing was, or whether the batter, a defensive play or the bullpen's entry caused it. It is not leverage and not win probability, and the card must not call it a swing or a probability. Copy should read "the loss went to X", not "the game turned in the Nth".

## Known holes

- When the Padres win, the loser is an opposing pitcher: no name (not in `statcast_pitches`), no line, no role. The fact carries the id and `name: None`; the card must show the id's absence honestly or look the name up in a later ingest. 91 of 162 games are in this case.
- A game with no decisive margin or no losing pitcher returns `turning_point: None` plus `turning_point_none_reason`. None occurred in 2026.

## Upgrade path

Ingest play-by-play (or GUMBO run scoring plays) for every final. Then the rule becomes the largest change in win expectancy from a run-expectancy table, with inning and batter. Until then this is the honest ceiling.
