import { useState } from "react";
import type { Referee } from "../types.ts";

/** The panel's standing verdict on a draft or a story card, and the way to run it. */
export function RefereePanel({ referee, onReview }: { referee: Referee | null; onReview: () => void }) {
  const [open, setOpen] = useState(false);

  if (!referee) {
    return (
      <div className="referee referee--none">
        <span>Not reviewed — the panel has to run before this can be approved.</span>
        <button className="link link-strong" onClick={onReview}>
          Open review prompt
        </button>
      </div>
    );
  }

  const cls = referee.stale
    ? "referee--stale"
    : referee.outcome === "cleared"
      ? "referee--cleared"
      : "referee--blocked";

  return (
    <div className={`referee ${cls}`}>
      <div className="referee-head">
        <span className="referee-outcome">
          {referee.stale ? "clearance stale" : referee.outcome}
        </span>
        {referee.stale && (
          <span className="referee-why">
            the caption changed after the panel ran — re-review before approving
          </span>
        )}
        {referee.failure_modes.length > 0 && (
          <span className="referee-modes">{referee.failure_modes.join(", ")}</span>
        )}
        <button className="link link-mute" onClick={() => setOpen(!open)}>
          {open ? "Hide lenses" : "Lenses"}
        </button>
        <button className="link" onClick={onReview}>
          Re-review
        </button>
      </div>
      {open && (
        <ul className="lens-list">
          {referee.lenses.map((l) => (
            <li key={l.lens} className={`lens lens--${l.verdict.toLowerCase()}`}>
              <span className="lens-name">{l.lens}</span>
              <span className="lens-verdict">{l.verdict}</span>
              <span className="lens-evidence">
                {l.failure_mode ? `${l.failure_mode} — ` : ""}
                {l.evidence}
              </span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
