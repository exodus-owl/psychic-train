"use client";

import { useEffect, useState } from "react";
import * as api from "@/lib/api/direction";
import type { FastSettings, FastSettingsAnswer } from "@/lib/types/direction";

const DAY_MOVE = "fast.move_24h_vol";

/** The fast lane in words, and the one choice there is before its own editor: the starting settings, or nothing. */
export function FastLane({ calculated, onSaved }: { calculated: string; onSaved: () => void }) {
  const [saved, setSaved] = useState<FastSettingsAnswer | null>(null);
  const [start, setStart] = useState<{ fast: FastSettings; reason: string } | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let alive = true;
    Promise.all([api.fetchFastSettings(), api.fetchDirectionStartModel()])
      .then(([settings, model]) => { if (alive) { setSaved(settings); setStart({ fast: model.fast, reason: model.reasons["start-fast"] ?? "" }); } })
      .catch((cause: unknown) => { if (alive) setError(cause instanceof Error ? cause.message : "Request failed"); });
    return () => { alive = false; };
  }, []);

  async function save(settings: FastSettings) {
    if (!saved) return;
    setBusy(true); setError("");
    try { setSaved(await api.saveFastSettings(saved.version, settings)); onSaved(); }
    catch (cause) { setError(cause instanceof Error ? cause.message : "Request failed"); }
    finally { setBusy(false); }
  }

  const inputs = saved?.settings?.inputs ?? [];
  return <details className="direction-fast" data-testid="direction-fast">
    <summary>Fast lane · the last 24 hours · {calculated}</summary>
    <p>Closed 4-hour bars of BTC. It has no confirmation of its own, does not change the readings above, and has nothing to do with the Perp row.</p>
    {inputs.length > 0 && <ul>{inputs.map((i) => <li key={i.id}>{i.source_id === DAY_MOVE ? "BTC move of 24 hours, in units of its normal move" : i.source_id}: {i.suggestion ? `below ${i.suggestion.lower} or above ${i.suggestion.upper}` : "watched, no limits"}</li>)}</ul>}
    {saved && start && inputs.length === 0 && <p><button type="button" disabled={busy} onClick={() => void save(start.fast)}>Use the starting settings</button> {start.reason} Limits −0.5 and +0.5.</p>}
    {inputs.length > 0 && <p><button type="button" disabled={busy} onClick={() => void save({ inputs: [], boundary: saved?.settings?.boundary ?? 1 })}>Empty the fast lane</button> Earlier versions are kept.</p>}
    {error && <p className="direction-warning" role="alert">Fast lane: {error}</p>}
  </details>;
}
