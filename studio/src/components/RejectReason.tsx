import { useState } from "react";
import useSWR from "swr";
import { api } from "../api.ts";

/** Reject with a reason: the reason is what the ranking learns from. */
export function RejectReason({ onReject }: { onReject: (reason: string) => Promise<void> }) {
  const reasons = useSWR("reject-reasons", api.rejectReasons);
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState("");

  if (!open) {
    return (
      <button className="link link-mute" onClick={() => setOpen(true)}>
        Reject
      </button>
    );
  }
  return (
    <span className="reject-reason">
      <select value={reason} onChange={(e) => setReason(e.target.value)}>
        <option value="">Why?</option>
        {(reasons.data ?? []).map((r) => (
          <option key={r} value={r}>
            {r.replace(/_/g, " ")}
          </option>
        ))}
      </select>
      <button
        className="link link-strong"
        disabled={!reason}
        onClick={async () => {
          await onReject(reason);
          setOpen(false);
        }}
      >
        Confirm reject
      </button>
      <button className="link link-mute" onClick={() => setOpen(false)}>
        Cancel
      </button>
    </span>
  );
}
