import { useState } from "react";
import { api } from "../api.ts";
import type { BoardCard } from "../types.ts";

const FIELDS = [
  ["impressions", "Views"],
  ["likes", "Likes"],
  ["reposts", "Reposts"],
  ["replies", "Replies"],
  ["bookmarks", "Bookmarks"],
  ["follows", "New follows"],
] as const;

/** One card's post numbers. Angle and subject come from the card, so there is nothing to look up. */
export function MetricsForm({ card }: { card: BoardCard }) {
  const [open, setOpen] = useState(false);
  const [tweet, setTweet] = useState("");
  const [nums, setNums] = useState<Record<string, string>>({});
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);

  const save = async () => {
    setMsg(null);
    try {
      const body: Record<string, string | number> = { tweet };
      for (const [k] of FIELDS) body[k] = Number(nums[k] || 0);
      const r = await api.recordMetrics(card.card_id, body);
      setMsg({
        ok: true,
        text: `Saved. Ranking will count it toward ${r.angle_key || "this card"}.`,
      });
      setTweet("");
      setNums({});
    } catch (e) {
      setMsg({ ok: false, text: (e as Error).message });
    }
  };

  return (
    <li className="metrics-item">
      <button className="metrics-head" onClick={() => setOpen(!open)}>
        <strong>{card.headline || card.title}</strong>
        <span className="metrics-sub">{card.subject}</span>
        <span className="chev">{open ? "▾" : "▸"}</span>
      </button>
      {open && (
        <div className="metrics-body">
          <label className="metrics-field metrics-field--wide">
            Link to the post
            <input
              value={tweet}
              onChange={(e) => setTweet(e.target.value)}
              placeholder="https://x.com/xFriars/status/…"
            />
          </label>
          <div className="metrics-nums">
            {FIELDS.map(([k, label]) => (
              <label key={k} className="metrics-field">
                {label}
                <input
                  type="number"
                  min={0}
                  inputMode="numeric"
                  value={nums[k] ?? ""}
                  onChange={(e) => setNums({ ...nums, [k]: e.target.value })}
                />
              </label>
            ))}
          </div>
          <div className="run-row">
            <button
              className="btn btn-solid"
              onClick={save}
              disabled={!tweet.trim()}
            >
              Save numbers
            </button>
            {msg && (
              <span className={msg.ok ? "action-msg" : "metrics-error"}>
                {msg.text}
              </span>
            )}
          </div>
        </div>
      )}
    </li>
  );
}
