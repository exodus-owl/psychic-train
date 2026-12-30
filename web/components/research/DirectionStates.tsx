"use client";

import { useEffect, useState } from "react";
import { ChartStatus } from "@/components/chart/ChartStatus";
import * as api from "@/lib/api/research-direction";
import type { LongRule, ResearchDirection } from "@/lib/types/research-direction";
import styles from "./DirectionStates.module.css";

const LANES: [string, string][] = [["cycle", "Cycle"], ["htf", "HTF"], ["mtf", "MTF"], ["ltf", "LTF"], ["fast", "Fast"]];
const RULES: [LongRule, string][] = [["both", "Cycle and HTF agree"], ["no_objection", "One up, the other not down"]];
const ASK_AGAIN_MS = 15_000;

const percent = (share: number | null | undefined) => share == null ? "–" : share > 0 && share < 0.005 ? "< 1 %" : `${Math.round(share * 100)} %`;
const day = (stamp: string | null) => stamp ? stamp.slice(0, 10) : "–";
const length = (days: number | null) => days == null ? "–" : days < 1 ? "< 1 day" : `${Math.round(days)} ${Math.round(days) === 1 ? "day" : "days"}`;

function jobText(data: ResearchDirection): string {
  const waits = data.worker_on ? "" : " The research program is switched off; it starts when that is on.";
  switch (data.job?.status) {
    case "queued": return `Asked. It waits for its turn.${waits}`;
    case "claimed": return "It is being calculated now. That takes about ten minutes.";
    case "failed": return `The last calculation failed (${data.job.error_code ?? "no reason given"}).`;
    default: return "";
  }
}

export function DirectionStates() {
  const [data, setData] = useState<ResearchDirection | null>(null);
  const [error, setError] = useState("");
  const [asking, setAsking] = useState(false);
  const [rule, setRule] = useState<LongRule | null>(null);
  const waiting = data?.job?.status === "queued" || data?.job?.status === "claimed";

  useEffect(() => {
    let alive = true;
    const load = () => api.fetchResearchDirection()
      .then((got) => { if (alive) { setData(got); setError(""); } })
      .catch((cause: unknown) => { if (alive) setError(cause instanceof Error ? cause.message : "Request failed"); });
    void load();
    const timer = waiting ? setInterval(() => void load(), ASK_AGAIN_MS) : undefined;
    return () => { alive = false; clearInterval(timer); };
  }, [waiting]);

  async function ask() {
    setAsking(true); setError("");
    try { setData(await api.askForReplay()); }
    catch (cause) { setError(cause instanceof Error ? cause.message : "Request failed"); }
    finally { setAsking(false); }
  }

  const result = data?.result ?? null;
  const shown = rule ?? result?.long_rule ?? "both";
  const occurrence = result?.rules[shown];
  const years = occurrence ? Object.keys(occurrence.states[0]?.by_year ?? {}).sort() : [];
  const withoutPast = result?.inputs.filter((i) => i.first === null) ?? [];
  const job = data ? jobText(data) : "";

  return <div className={styles.body} data-testid="research-direction">
    <section className={styles.block} aria-labelledby="states-title">
      <div className={styles.head}>
        <h2 id="states-title">How often each state occurred</h2>
        <ChartStatus testId="research-direction-status" health={data?.chart_health ?? null} source="direction_replay" asOf={result?.to ?? null} fetchedAt={result?.calculated_at_utc ?? null} />
      </div>
      <p className={styles.note}>Calculated afterwards from your saved rules, every four hours. A description of the past: it says nothing about what the price did next.</p>
      {error && <p role="alert" className={styles.alert}>{error}</p>}
      {!data && !error && <p>Loading…</p>}
      {data && !data.set_up && <p>There is no saved direction model yet. Save one on the home page first.</p>}
      {data?.set_up && !result && !waiting && <p>Not calculated for your present rules yet.</p>}
      {result && !occurrence && <p>There is no moment on which all five lanes had data. Below you see which one is missing.</p>}
      {occurrence && <>
        <div role="radiogroup" aria-label="When the long direction counts as up" className={styles.choice}>
          {RULES.map(([id, name]) => <button key={id} type="button" role="radio" aria-checked={shown === id} onClick={() => setRule(id)}>{name}</button>)}
        </div>
        <div className={styles.scroll} tabIndex={0} role="region" aria-label="States, table">
          <table>
            <thead><tr><th scope="col">State</th><th scope="col">Share of time</th><th scope="col">Separate stretches</th><th scope="col">Typical length</th>{years.map((y) => <th scope="col" key={y}>{y}</th>)}</tr></thead>
            <tbody>{occurrence.states.map((s) => <tr key={s.state} data-testid={`state-${s.state}`}>
              <th scope="row"><span className={styles.code}>{s.state}</span> {s.name}</th>
              <td className={styles.main}>{percent(s.share)}</td><td>{s.stretches}</td><td>{length(s.typical_days)}</td>
              {years.map((y) => <td key={y}>{percent(s.by_year[y])}</td>)}
            </tr>)}</tbody>
          </table>
        </div>
        <p className={styles.note}>{day(result!.from)} to {day(result!.to)} · {result!.evaluations.toLocaleString("en-GB")} moments · the state changed {Math.round(occurrence.changes_a_year)} times a year</p>
      </>}
      {data?.set_up && <p className={styles.actions}>
        <button type="button" disabled={asking || waiting} onClick={() => void ask()}>{result ? "Calculate again" : "Calculate the past"}</button> <span role="status">{job}</span>
      </p>}
    </section>

    {result && <section className={styles.block} aria-labelledby="lanes-title">
      <h2 id="lanes-title">What keeps the compass from a clear answer</h2>
      <p className={styles.note}>Share of time per lane. A lane in the middle gives no direction; one missing lane makes the state unknown.</p>
      <div className={styles.scroll} tabIndex={0} role="region" aria-label="Lanes, table">
        <table>
          <thead><tr><th scope="col">Lane</th><th scope="col">Up</th><th scope="col">Middle</th><th scope="col">Down</th><th scope="col">Missing</th><th scope="col">Data from</th></tr></thead>
          <tbody>{LANES.map(([id, name]) => { const lane = result.lanes[id]; return <tr key={id}><th scope="row">{name}</th><td>{percent(lane?.up)}</td><td>{percent(lane?.middle)}</td><td>{percent(lane?.down)}</td><td>{percent(lane?.missing)}</td><td>{day(lane?.from ?? null)}</td></tr>; })}</tbody>
        </table>
      </div>
      {withoutPast.length > 0 && <p className={styles.note}>No past: {withoutPast.map((i) => i.source_id).join(", ")}. The lane that needs it stays empty here.</p>}
      {data?.live && <p className={styles.note} data-testid="live-check">{data.live.shared === 0
        ? "The live calculation has no moments in common with this table yet."
        : `Same answer as the live calculation at ${data.live.same} of ${data.live.shared} moments.${data.live.different.length ? ` Different, for example: ${data.live.different.map((at) => at.slice(0, 16).replace("T", " ")).join(", ")} UTC.` : ""}`}</p>}
    </section>}
  </div>;
}
