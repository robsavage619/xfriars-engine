# Design for absence history

## Classification

`classify(leg)` reads the lowercased description and returns one of `placed`, `activated`, `transferred`, `rehab`, or None:
- **placed**: `placed .* on the [full-season] [N[- ]day] (injured|disabled) list`, or the same with `bereavement`, `paternity`, `restricted`, `family medical emergency` or `suspended`. A recall leg that ends "Placed on the 60-day injured list" matches the same way.
- **activated**: `activated|reinstated|returned .* from the ... list`.
- **transferred**: `transferred .* from the A list to the B list`, giving the new list.
- **rehab**: `rehab assignment`. It is recorded on the open episode and never ends it.

Fields returned: `kind`, `reason` (`injury` for injured or disabled lists, otherwise the special list's name), `list` (days or `full-season`), `onset_date` (parsed from "retroactive to Month D, YYYY", else the leg's effective date, else its transaction date), `level` (`mlb` when the leg's club is one of the 30 MLB club IDs, else `minor`), and `injury_text` (the text after the list phrase's sentence).

## Episodes

Legs with a player and a classification are ordered by (event date, transaction ID, leg index). Pairing key is (player, reason).
- `placed` opens an episode. If one is already open for the key, the earlier one closes as `superseded` at the new placement date and is counted.
- `transferred` appends to the open episode's list history. With none open it is counted as an orphan and ignored.
- `activated` closes the open episode at the event date. With none open it is counted as an orphan.
- `rehab` is counted on the open episode. With none open it is counted and ignored.
- A bare `activated X.` (no list named) closes every open episode of that player.
- A second placement on the same date as the open one is a duplicate leg and is ignored, counted.
- An episode never closed stays `open`. No return date is guessed. Instead each unclosed episode records `next_move_date` and `next_move_kind`: the player's first later non-list move (optioned, designated, released, retired, elected free agency, traded, selected, outright, recalled, assigned, claimed, signed). Reading the iMac data showed most spells end that way, and a trade can carry an injury to the new club, so the lab records the move and leaves the call to the consumer.

Each episode keeps `start_date` (onset), `placed_date`, `end_date`, `start_observed_at` and `end_observed_at` (the legs' first-observed times), `level`, `reason`, `list_history`, `rehab_count`, `injury_text` and `status` (`closed`, `open`, `superseded`).

`basis = "dated"` reads `dated_by(as_of)`, `basis = "known"` reads `known_by(as_of)`. On `known`, an absence whose return the lab had not yet observed is open as of that date, which is the replay-safe answer. Backfilled legs have large lags, so `known` before the live capture window is mostly empty by design.

## Check

`pad lab absence-check` reports: legs matching list wording that are neither classified nor ignored by an explicit rule (the check fails if any exist), legs with no player, orphan activations, transfers and rehab entries, superseded placements, MLB episodes open longer than 365 days, and episode counts by year and level. The explicit ignore list starts empty.

## Out of scope

D7's availability freeze, injury-type normalization from the free text, a stored episode table (add it when a consumer needs SQL joins), and pre-2010 history.
