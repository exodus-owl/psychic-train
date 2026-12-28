"use client";

import { useState } from "react";
import { useUniverse } from "@/components/pair-trading/coins/UniverseProvider";
import { CoMoveView, notDrawn } from "@/components/pair-trading/co-movement/CoMoveView";
import { useCoMove } from "@/components/pair-trading/co-movement/CoMoveProvider";
import { statePhrase } from "@/lib/pair-trading/co-movement";
import { Group, SegButton } from "@/components/pair-trading/screen/Segmented";
import { ScreenChart } from "@/components/pair-trading/screen/ScreenChart";
import { useScreen } from "@/components/pair-trading/screen/ScreenProvider";
import { ScreenScatter } from "@/components/pair-trading/screen/ScreenScatter";
import { BlockFailed, BlockLoading, BlockRefused, serverWords } from "@/components/pair-trading/shared/BlockState";
import { VALUE_STATE_PHRASE, formatWhen, valueReason } from "@/lib/pair-trading/format-value-state";
import {
  axisGeometry,
  captionFor,
  countsLine,
  fmtAxisPct,
  fmtPct,
  fmtUtc,
  isDrawn,
  lineKey,
  sinceNote,
  sourceStates,
  stateNote,
  toSeries,
  visibleLines,
} from "@/lib/pair-trading/screen-lines";
import { usePairSelection, type Tf } from "@/lib/pair-trading/selection";
import type { ScreenResponse } from "@/lib/types/pair-trading/screen";

const INTERVALS: readonly Tf[] = ["1m", "15m", "1h", "4h", "1d"];
const ANCHORS = [
  { id: "day", label: "Today" },
  { id: "week", label: "This week" },
  { id: "month", label: "This month" },
] as const;
const NO_BARS = new Set(["identity-unverified", "no-market-data-source", "not-collected-yet", "source-not-approved"]);

function labelsOf(data: ScreenResponse): Map<string, string> {
  return new Map(data.sources.map((s) => [s.source_id, s.label]));
}

function joinLabels(ids: (string | null)[], labels: Map<string, string>): string {
  const uniq = [...new Set(ids.filter((x): x is string => !!x))];
  return uniq.map((id) => labels.get(id) ?? id).join(", ");
}

function Header({ data }: { data: ScreenResponse }) {
  const labels = labelsOf(data);
  const withBars = data.lines.filter((l) => !NO_BARS.has(l.state)).length;
  const noSource = data.lines.filter((l) => l.state === "no-market-data-source").length;
  const drawn = data.lines.filter(isDrawn);
  const fx = joinLabels(drawn.map((l) => l.fx_source_id), labels);
  const newest = data.times[data.times.length - 1];
  return (
    <>
      <p data-testid="pt-screen-header" className="pt-screen-title">
        Screen · {data.coverage.total} coins · coin list of {data.universe_as_of ?? "an undated list"}
      </p>
      <p data-testid="pt-screen-sources" className="pt-meta">
        {sourceStates(data) || "No bar source drawn"}
      </p>
      <p data-testid="pt-screen-coverage" className="pt-meta">
        {withBars} coins with collected bars · {noSource} no market data source · conversion {fx || "not used"}
      </p>
      <p data-testid="pt-data-span" className="pt-meta">
        {joinLabels(drawn.map((l) => l.source_id), labels) || "No source"} {data.tf} bars,{" "}
        {fmtUtc(data.anchor_resolved.instant)} → {fmtUtc(newest)}, in US dollars
        {fx ? ` via ${fx}` : ""}
      </p>
    </>
  );
}

function Controls() {
  const universe = useUniverse();
  const { selection, update } = usePairSelection(universe.symbols);
  const [bars, setBars] = useState("24");
  const [custom, setCustom] = useState("");
  const tf = selection.tf ?? "1h";
  const anchor = selection.anchor ?? "month";
  return (
    <>
      <Group label="Interval">
        {INTERVALS.map((t) => (
          <SegButton key={t} on={tf === t} testId={`pt-tf-${t}`} onClick={() => update({ tf: t })}>{t}</SegButton>
        ))}
      </Group>
      <Group label="Anchor">
        {ANCHORS.map((a) => (
          <SegButton key={a.id} on={anchor === a.id} testId={`pt-anchor-${a.id}`} onClick={() => update({ anchor: a.id })}>
            {a.label}
          </SegButton>
        ))}
      </Group>
      <Group label="Mode">
        <SegButton on={selection.mode === "usd"} testId="pt-mode-usd" onClick={() => update({ mode: "usd" })}>
          US dollars
        </SegButton>
        <SegButton on={selection.mode === "btc"} testId="pt-mode-btc" onClick={() => update({ mode: "btc" })}>
          Relative to BTC
        </SegButton>
      </Group>
      <details className="pt-more" data-testid="pt-anchor-more" open={anchor.startsWith("bars:") || /T/.test(anchor) || undefined}>
        <summary>More</summary>
        <div className="pt-more__body">
          <Group label="Last">
            <input type="number" min={1} max={2000} value={bars} aria-label="Number of bars" data-testid="pt-anchor-bars-n"
              onChange={(e) => setBars(e.target.value)} />
            <SegButton on={anchor.startsWith("bars:")} testId="pt-anchor-bars"
              onClick={() => { if (/^[1-9]\d{0,5}$/.test(bars)) update({ anchor: `bars:${bars}` }); }}>
              bars
            </SegButton>
          </Group>
          <Group label="Custom date and time (UTC)">
            <input type="datetime-local" value={custom} aria-label="Custom date and time (UTC)"
              data-testid="pt-anchor-custom-input" onChange={(e) => setCustom(e.target.value)} />
            <SegButton on={/T/.test(anchor)} testId="pt-anchor-custom"
              onClick={() => { if (/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(custom)) update({ anchor: `${custom}Z` }); }}>
              Use
            </SegButton>
          </Group>
        </div>
      </details>
    </>
  );
}

function Lists({ data }: { data: ScreenResponse }) {
  const screen = useScreen();
  const unavailable = data.lines.filter((l) => !isDrawn(l));
  const drawn = data.lines.filter(isDrawn);
  return (
    <>
      <p aria-label="Started after anchor" data-testid="pt-own-start-list" className="pt-meta">
        <strong>Started after anchor{data.own_start_list.length ? ` ${data.own_start_list.length}` : ""}:</strong>{" "}
        {data.own_start_list.length === 0 ? "none" : data.own_start_list.map((r, k) => (
          <span key={r.symbol} data-testid={`pt-own-start-${r.symbol}`}>
            {k ? "; " : ""}{r.symbol} {r.change.value !== null ? fmtPct(r.change.value) : VALUE_STATE_PHRASE[r.change.state]} ·
            started after anchor: own start date {r.own_start_date}, not the same period as the other coins
          </span>
        ))}
      </p>
      <p aria-label="Unavailable" data-testid="pt-unavailable-list" className="pt-meta">
        <strong>Unavailable {unavailable.length}{unavailable.length === 0 ? ": none" : ""}</strong>
        {[...new Set(unavailable.map((l) => l.state))].map((st, g) => {
          const group = unavailable.filter((l) => l.state === st);
          return (
            <span key={st}>
              {g ? "; " : " — "}{VALUE_STATE_PHRASE[st]} {group.length}:{" "}
              {group.map((l, k) => (
                <span key={lineKey(l)} data-testid={`pt-unavailable-${l.symbol}`} data-state={l.state}>
                  {k ? ", " : ""}{l.symbol}{l.reason && st !== "no-market-data-source" ? ` (${valueReason(l.reason)})` : ""}
                </span>
              ))}
            </span>
          );
        })}
      </p>
      <details data-testid="pt-line-list" className="pt-lines pt-meta">
        <summary>Lines ({drawn.length}): show or hide each coin</summary>
        {drawn.map((l) => (
          <label key={lineKey(l)}>
            <input type="checkbox" checked={!screen?.hidden.has(lineKey(l))} data-testid={`pt-line-toggle-${l.symbol}`}
              onChange={() => screen?.toggle(lineKey(l))} />
            {l.symbol}
            {(stateNote(l, data) || sinceNote(l, data))
              && ` (${[stateNote(l, data), sinceNote(l, data)].filter(Boolean).join(" ")})`}
          </label>
        ))}
      </details>
    </>
  );
}

/** The view's facts below the chart (PT-UI-2b2 D-P2b2-5): one muted line (the resolved anchor and the counts) and a
 *  "Details" disclosure with the header, source, coverage and span lines, any clipped coins, and the per-coin lists.
 *  Always rendered from first paint (placeholder while loading/failed) so the coin table below never moves. */
function Below({ data, hidden, legs }: {
  data: ScreenResponse | null; hidden: ReadonlySet<string>; legs: { long: string | null; short: string | null };
}) {
  const cm = useCoMove();
  const cmNotDrawn = cm?.data ? notDrawn(cm.data) : [];
  if (!data && cmNotDrawn.length === 0) {
    return (
      <>
        <p className="pt-meta pt-screen-summary pt-screen-summary--pending" aria-hidden="true">&nbsp;</p>
        <div className="pt-meta pt-screen-details pt-screen-details--pending" aria-hidden="true">Details</div>
      </>
    );
  }
  const clipped = data ? axisGeometry(data.lines, legs, hidden) : null;
  return (
    <>
      <p className={`pt-meta pt-screen-summary${data ? "" : " pt-screen-summary--pending"}`} aria-hidden={data ? undefined : true}>
        {data ? (
          <>
            <span data-testid="pt-anchor-resolved">
              = {fmtUtc(data.anchor_resolved.instant)}
              {data.anchor_resolved.rounded && ` (${data.anchor_resolved.requested} rounded up to the next ${data.tf} bar)`}
            </span>
            {" · "}
            <span data-testid="pt-counts">{countsLine(data, hidden)}</span>
          </>
        ) : "\u00a0"}
      </p>
      <details className="pt-meta pt-screen-details" data-testid="pt-screen-details">
        <summary>Details</summary>
        {data && <Header data={data} />}
        {clipped && clipped.top.length > 0 && (
          <p className="pt-meta">
            <strong>Clipped at top ({fmtAxisPct(clipped.hi)}):</strong>{" "}
            {clipped.top.map((c) => `${c.symbol} peak ${fmtPct(c.extreme)} / end ${fmtPct(c.end)}`).join(" · ")}
          </p>
        )}
        {clipped && clipped.bottom.length > 0 && (
          <p className="pt-meta">
            <strong>Clipped at bottom ({fmtAxisPct(clipped.lo)}):</strong>{" "}
            {clipped.bottom.map((c) => `${c.symbol} low ${fmtPct(c.extreme)} / end ${fmtPct(c.end)}`).join(" · ")}
          </p>
        )}
        {cmNotDrawn.length > 0 && (
          <p aria-label="Not drawn (co-movement)" data-testid="pt-cm-not-drawn-details" className="pt-meta">
            <strong>Co-movement not drawn ({cmNotDrawn.length}):</strong>{" "}
            {cmNotDrawn.map((r, k) => (
              <span key={r.symbol} data-testid={`pt-cm-not-drawn-${r.symbol}`}>
                {k ? "; " : ""}{r.symbol}: {r.is_btc_reference ? "reference series (ratio volatility vs itself is 0)" : statePhrase(r.corr_btc.value === null ? r.corr_btc : r.ratio_vol_per_day)}
              </span>
            ))}
          </p>
        )}
        {data && <Lists data={data} />}
      </details>
    </>
  );
}

/** The Screen view above the coin list (owner mockup 2026-11-21): one deck line (chart tabs, interval, anchor, mode,
 *  "More"), the chart, then the facts below it, so the chart starts within UI-59's budget. Computes nothing. */
export function ScreenView() {
  const universe = useUniverse();
  const { selection, update } = usePairSelection(universe.symbols);
  const screen = useScreen();
  const [scatter, setScatter] = useState(false);                 // closed by default (D-P2b2-6)
  if (!screen) return null;
  const { data, error, failedAt, loading, hidden, reload } = screen;
  const legs = { long: selection.long, short: selection.short };
  const returns = selection.chart !== "co-movement";
  const deck = (
    <div data-testid="pt-screen-controls" className="pt-controls pt-deck">
      <div role="tablist" aria-label="Chart" data-testid="pt-chart-tabs" className="pt-tabs">
        <SegButton role="tab" on={selection.chart === "returns"} testId="pt-chart-tab-returns" onClick={() => update({ chart: "returns" })}>
          Returns since anchor
        </SegButton>
        <SegButton role="tab" on={selection.chart === "co-movement"} testId="pt-chart-tab-co-movement"
          onClick={() => update({ chart: "co-movement" })}>
          Co-movement with BTC
        </SegButton>
      </div>
      {returns && <Controls />}
      <button type="button" className="pt-scatter-toggle" data-testid="pt-scatter-toggle" aria-expanded={scatter}
              aria-controls="pt-scatter-panel" onClick={() => setScatter((v) => !v)}>
        Scatter
      </button>
    </div>
  );
  const panel = scatter && <div id="pt-scatter-panel"><ScreenScatter /></div>;
  if (!returns) {
    return (
      <section aria-label="Screen" data-testid="pt-screen" className="pt-screen-view">
        {deck}
        {panel}
        <CoMoveView />
        <Below data={data} hidden={hidden} legs={legs} />
      </section>
    );
  }
  const errorBox = error && (serverWords(error) ? (
    <BlockRefused words={serverWords(error)!} at={failedAt ?? Date.now()} shownLoadedAt={data?.generated_at ?? null}
                  testId="pt-screen-error" />
  ) : (
    <BlockFailed block="The chart" error={error} at={failedAt ?? Date.now()} onRetry={reload}
                 shownLoadedAt={data?.generated_at ?? null} testId="pt-screen-error" />
  ));
  return (
    <section aria-label="Screen" data-testid="pt-screen" className="pt-screen-view">
      {deck}
      {panel}
      <div className="analytic-plot pt-plot" data-board-surface="comparison">
        {data ? (
          <>
            {errorBox && <div className="pt-plot-inline-error">{errorBox}</div>}
            <ScreenChart data={data} series={toSeries(data, legs, hidden)} legs={legs} hidden={hidden} />
          </>
        ) : (
          <div style={{ width: "100%" }}>
            <div className="pt-chart-head">
              <span className="pt-chart-head__title">Returns since anchor ({selection.tf ?? "1h"})</span>
            </div>
            <div className="pt-plot-stage pt-plot-stage--screen pt-plot-stage--empty" data-board-surface="comparison">
              {errorBox ?? (loading ? <BlockLoading block="The chart" testId="pt-screen-loading" /> : <p className="pt-meta">No chart.</p>)}
            </div>
          </div>
        )}
        <p data-testid={data ? "pt-legend" : undefined} className="pt-meta pt-screen-legend">
          {data ? (
            <>
              BTC (reference): dashed, the darkest ink · long leg and short leg: leg colours, named at the line end · Other coins:
              faint, one line each ({visibleLines(data, hidden).filter((l) => !l.is_btc_reference &&
                l.symbol !== legs.long && l.symbol !== legs.short).length}) · started after anchor: dotted
            </>
          ) : "\u00a0"}
        </p>
        <p data-testid={data ? "pt-caption" : undefined} className="pt-meta pt-screen-caption">
          {data ? captionFor(data.mode, data.tf) : "\u00a0"}
        </p>
      </div>
      <Below data={data} hidden={hidden} legs={legs} />
    </section>
  );
}
