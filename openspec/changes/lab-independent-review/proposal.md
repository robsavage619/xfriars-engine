# Independent review

## Why

The lab can register decisions, run seeded comparisons and queue paid work, but nothing yet stops an author from approving their own result, peeking at held-out outcomes twice, or counting an unresolved test as a win. Handoff row 6 of the [research charter](../../../docs/RESEARCH_LAB.md) is this change. It is what makes "supported" mean something.

## What Changes

- **Blind assessment.** A methodologist verdict (approve, revise or reject) recorded against the exact blinded packet the reviewer was shown. The packet is rebuilt by the engine and omits the author's argument and chosen answer.
- **Sealed scoring.** Held-out outcomes are stored behind a read-once scoring call. A second scoring attempt is refused and logged, and returns no data.
- **Agent configuration comparison.** The same frozen packets run through the engine alone, one researcher and the full team, compared on paired counts, cost and review time. Unresolved outcomes are counted as pending, never as wins or losses.
- **Retrieval.** A rejected or retired idea can be found again with its reason, date and source.
- Registry output gains the latest assessment per revision.
- No model call, agent execution, scheduling, publication or promotion. Promotion stays the existing human `Review` event.

## Impact

Touches `learn/lab.py` (one filter), the registry read side, one new module, schema v30 (two tables) and a few `pad review` commands. Existing exams, resolutions, beliefs and reviews are unchanged.
