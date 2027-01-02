import fs from "node:fs";
import path from "node:path";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { EpochSyncProvider } from "@/components/quant/EpochSyncProvider";
import { AppNav } from "@/components/shell/AppNav";
import { CycleCompareChart, CYCLES_HEADING, buildCyclePathSegments } from "@/components/war-room/CycleCompareChart";
import { LOCAL_ONLY_PICTURE_NOTICE, NotesDrawer, type NotesApiClient } from "@/components/war-room/NotesDrawer";
import { WarRoom, rewriteCatalogQueryForOhlcIndicators } from "@/components/war-room/WarRoom";
import type { DrawingApiClient } from "@/components/war-room/DrawingLayer";
import {
  ObservationsApiError,
  type ObservationMutationResponse,
  type ObservationRecord,
  type ObservationsResponse,
  type StudyResponse,
} from "@/lib/api/observations";
import type {
  WarRoomConfigResponse,
  WarRoomCyclesResponse,
  WarRoomFlowsResponse,
} from "@/lib/api/war-room";
import type { CatalogQuery, CatalogQueryResponse } from "@/lib/quant/catalog-client";

vi.mock("next/navigation", () => ({
  usePathname: () => "/btc-war-room",
}));

const BASE_MS = Date.UTC(2024, 0, 1);
const DAY_MS = 86_400_000;

function makeCyclesResponse(overrides: Partial<WarRoomCyclesResponse> = {}): WarRoomCyclesResponse {
  return {
    generated_at: "2027-01-02T00:00:00Z",
    heading: CYCLES_HEADING,
    price_source: {
      available: true,
      exchange: "Kraken Spot",
      source_id: "kraken-spot-history",
      instrument: "BTCUSD",
      dataset_id: "lake_kraken_history",
      source_kind: "lake",
      ohlc_group_1d: "ohlcv:kraken-spot-history:BTCUSD:1d",
      ohlc_group_1w: "ohlcv:kraken-spot-history:BTCUSD:1w",
      display_from_date: "2015-01-01",
      first_date: "2013-10-06",
      last_date: "2027-01-01",
      is_fallback: false,
      note: null,
      unavailable_reason: null,
      chart_health: { state: "current", reasons: [] },
    },
    cycles: [
      {
        id: "cycle-1",
        label: "Cycle 1 (2015–2017)",
        anchor_date: "2015-01-14",
        start_date: "2015-01-14",
        start_value_usd: 175,
        end_date: "2017-12-17",
        end_value_usd: 19660,
        dates_verified: true,
        open_ended: false,
        available: true,
        unavailable_reason: null,
        start_close: 175,
        observed_days: 3,
        gap_count: 1,
        points: [
          { date: "2015-01-14", day_offset: 0, close: 175, multiple: 1.0 },
          { date: "2015-01-15", day_offset: 1, close: null, multiple: null },
          { date: "2015-01-16", day_offset: 2, close: 210, multiple: 1.2 },
          { date: "2015-01-17", day_offset: 3, close: 350, multiple: 2.0 },
        ],
      },
      {
        id: "since-last-high",
        label: "Since the last high",
        anchor_date: "2025-10-06",
        start_date: "2025-10-07",
        start_value_usd: 126000,
        end_date: null,
        end_value_usd: null,
        dates_verified: true,
        open_ended: true,
        available: false,
        unavailable_reason: "Price series has no bar on 2025-10-06",
        start_close: null,
        observed_days: 0,
        gap_count: 0,
        points: [],
      },
    ],
    chart_health: { state: "current", reasons: [] },
    ...overrides,
  };
}

function makeConfig(overrides: Partial<WarRoomConfigResponse> = {}): WarRoomConfigResponse {
  return {
    generated_at: "2027-01-02T00:00:00Z",
    question: "What did Bitcoin look like at this point in earlier cycles?",
    price_source: {
      available: true,
      exchange: "Kraken Spot",
      source_id: "kraken-spot-history",
      instrument: "BTCUSD",
      dataset_id: "lake_kraken_history",
      source_kind: "lake",
      ohlc_group_1d: "ohlcv:kraken-spot-history:BTCUSD:1d",
      ohlc_group_1w: "ohlcv:kraken-spot-history:BTCUSD:1w",
      display_from_date: "2015-01-01",
      first_date: "2013-10-06",
      last_date: "2027-01-01",
      is_fallback: false,
      note: null,
      unavailable_reason: null,
      chart_health: { state: "current", reasons: [] },
    },
    cycles_meta: { heading: CYCLES_HEADING, cycles: [] },
    context_series: [
      {
        id: "mvrv",
        label: "MVRV",
        data_source: "catalog",
        series_id: "htf:justowling:BTC:1d:mvrv",
        companion_series_id: null,
        companion_transform: "expanding_share_below",
        flow_series: null,
        window_reported_days: null,
        dataset_id: "htf_evidence",
        unit: "multiple",
        available: true,
        mutable_warning: true,
        badge: "changes its history, for the eye only",
        note: null,
        unavailable_reason: null,
        link_path: "/bitcoin-context",
        provisional_days_count: null,
        latest_issuers_reported_count: null,
        latest_is_provisional: null,
        chart_health: { state: "current", reasons: [] },
      },
      {
        id: "etf_flows_5d",
        label: "Spot-BTC ETF net flows (5 reported days sum)",
        data_source: "war_room_flows",
        series_id: "flows:farside:btc_spot:1d:net_flow_usd_m",
        companion_series_id: null,
        companion_transform: null,
        flow_series: "etf_flows",
        window_reported_days: 5,
        dataset_id: "liqtide",
        unit: "USD millions",
        available: true,
        mutable_warning: false,
        badge: "Provisional: newest days have missing issuers",
        note: null,
        unavailable_reason: null,
        link_path: "/regime",
        provisional_days_count: 1,
        latest_issuers_reported_count: 9,
        latest_is_provisional: true,
        chart_health: { state: "current", reasons: [] },
      },
      {
        id: "option_skew_iv",
        label: "Option skew and volatility",
        data_source: "unavailable",
        series_id: null,
        companion_series_id: null,
        companion_transform: null,
        flow_series: null,
        window_reported_days: null,
        dataset_id: "direction_option_marks",
        unit: "percent",
        available: false,
        mutable_warning: false,
        badge: null,
        note: null,
        unavailable_reason: "Option archive summary not wired yet; too short for a comparison between cycles",
        link_path: null,
        provisional_days_count: null,
        latest_issuers_reported_count: null,
        latest_is_provisional: null,
        chart_health: { state: "unavailable", reasons: ["unwired"] },
      },
    ],
    user_markers: [{ id: "m-1", timestamp: "2024-04-20T00:00:00Z", label: "Halving date" }],
    problems: {},
    chart_health: { state: "current", reasons: [] },
    ...overrides,
  };
}

function makeFakeLwc() {
  return {
    createChart: vi.fn(() => {
      const paneEl = document.createElement("tr");
      return {
        addSeries: vi.fn(() => ({
          setData: vi.fn(),
          applyOptions: vi.fn(),
          attachPrimitive: vi.fn(),
          detachPrimitive: vi.fn(),
          priceToCoordinate: vi.fn(() => 100),
          coordinateToPrice: vi.fn(() => 50_000),
          data: vi.fn(() => []),
        })),
        removeSeries: vi.fn(),
        clearCrosshairPosition: vi.fn(),
        subscribeCrosshairMove: vi.fn(),
        timeScale: vi.fn(() => ({
          logicalToCoordinate: vi.fn((i: number) => 40 + i * 10),
          subscribeVisibleLogicalRangeChange: vi.fn(),
          fitContent: vi.fn(),
          getVisibleRange: vi.fn(() => ({ from: BASE_MS / 1000, to: (BASE_MS + 10 * DAY_MS) / 1000 })),
        })),
        priceScale: vi.fn(() => ({ applyOptions: vi.fn() })),
        panes: vi.fn(() => [{ setStretchFactor: vi.fn(), getHTMLElement: vi.fn(() => paneEl) }]),
        applyOptions: vi.fn(),
        remove: vi.fn(),
      };
    }),
    CandlestickSeries: "CandlestickSeries",
    LineSeries: "LineSeries",
    AreaSeries: "AreaSeries",
    ColorType: { Solid: "solid" },
    CrosshairMode: { Normal: 0 },
    LineType: { WithSteps: 1 },
    PriceScaleMode: { Normal: 0, Logarithmic: 1 },
  } as unknown as typeof import("lightweight-charts");
}

function makeDrawingApi(): Partial<DrawingApiClient> {
  const empty: StudyResponse = {
    study: "bullrun-2022-2025",
    revision: 0,
    drawings: [],
    active_count: 0,
    max_active: 500,
    study_bytes: 0,
    max_bytes: 2_097_152,
    near_limit: false,
    integrity_ok: true,
    integrity_errors: [],
  };
  return {
    listStudies: vi.fn(async () => []),
    getStudy: vi.fn(async () => empty),
  };
}

function makeNotesApi(initial: ObservationRecord[] = [], overrides: Partial<ObservationsResponse> = {}): {
  api: NotesApiClient;
  created: any[];
  uploaded: any[];
} {
  let state: ObservationsResponse = {
    revision: 1,
    observations: initial,
    notebook_bytes: 1024,
    max_notebook_bytes: 2_097_152,
    near_limit: false,
    pictures_bytes: 0,
    max_pictures_bytes: 100_000_000,
    pictures_near_limit: false,
    orphan_picture_count: 0,
    integrity_ok: true,
    integrity_errors: [],
    ...overrides,
  };
  const created: any[] = [];
  const uploaded: any[] = [];
  let seq = 0;

  const api: NotesApiClient = {
    listObservations: vi.fn(async () => state),
    createObservation: vi.fn(async (body): Promise<ObservationMutationResponse> => {
      created.push(body);
      const rec: ObservationRecord = {
        observation_id: `obs-${++seq}`,
        rev: 1,
        prev_sha256: null,
        sha256: "h1",
        deleted: false,
        observation_created_utc: "2027-01-02T05:00:00Z",
        version_utc: "2027-01-02T05:00:00Z",
        chart_max_date_seen: body.chart_max_date_seen ?? "2027-01-02",
        human_prior_cutoff: "2027-01-02T05:00:00Z",
        pillar: body.pillar,
        kind: body.kind,
        study: body.study ?? null,
        picture_file: null,
        picture_mime: null,
        picture_width: null,
        picture_height: null,
        picture_bytes: null,
        picture_sha256: null,
        text: body.text ?? "",
        contains_private: body.contains_private ?? true,
      };
      state = { ...state, revision: state.revision + 1, observations: [rec, ...state.observations] };
      return { observation: rec, observations: state };
    }),
    updateObservation: vi.fn(async (id, body): Promise<ObservationMutationResponse> => {
      const existing = state.observations.find((o) => o.observation_id === id)!;
      const updated = { ...existing, text: body.text ?? existing.text, rev: existing.rev + 1 };
      state = {
        ...state,
        revision: state.revision + 1,
        observations: state.observations.map((o) => (o.observation_id === id ? updated : o)),
      };
      return { observation: updated, observations: state };
    }),
    uploadObservationPicture: vi.fn(async (id, revision, bytes, mime): Promise<ObservationMutationResponse> => {
      uploaded.push({ id, revision, bytes, mime });
      const existing = state.observations.find((o) => o.observation_id === id)!;
      const updated = { ...existing, picture_file: `${id}.png`, picture_mime: mime };
      state = {
        ...state,
        revision: state.revision + 1,
        observations: state.observations.map((o) => (o.observation_id === id ? updated : o)),
      };
      return { observation: updated, observations: state };
    }),
    deleteObservation: vi.fn(async (id): Promise<ObservationMutationResponse> => {
      const existing = state.observations.find((o) => o.observation_id === id)!;
      const deleted = { ...existing, deleted: true };
      state = {
        ...state,
        revision: state.revision + 1,
        observations: state.observations.filter((o) => o.observation_id !== id),
      };
      return { observation: deleted, observations: state };
    }),
    observationPictureUrl: (id) => `http://127.0.0.1:8000/api/observations/pictures/${id}`,
  };
  return { api, created, uploaded };
}

const origGetContext = HTMLCanvasElement.prototype.getContext;

beforeEach(() => {
  Object.defineProperty(window, "innerWidth", { writable: true, configurable: true, value: 1280 });
  HTMLCanvasElement.prototype.getContext = vi.fn(() => null) as any;
});

afterEach(() => {
  cleanup();
  HTMLCanvasElement.prototype.getContext = origGetContext;
});

describe("CycleCompareChart", () => {
  it("renders the required heading, ChartStatus, disconnected gap paths, layout toggle, unavailable reason, and zero card buttons", () => {
    const data = makeCyclesResponse();
    const { container } = render(<CycleCompareChart data={data} />);

    expect(screen.getByTestId("wr-cycles-heading").textContent).toBe("3 cycles: context for the eye, cannot be tested");
    expect(screen.getByTestId("wr-cycles-chart-status")).toBeTruthy();

    // Gap breaks SVG path into two M... segments (never zero-filled or bridged)
    const pathEl = screen.getByTestId("wr-cycle-path-cycle-1");
    const d = pathEl.getAttribute("d") ?? "";
    expect(d.match(/M/g)?.length).toBe(2);
    expect(buildCyclePathSegments(data.cycles[0], (x) => x * 10, (y) => 100 - y * 10).match(/M/g)?.length).toBe(2);

    // Toggle to four small charts -> shows exact unavailable reason for Since the last high
    fireEvent.click(screen.getByTestId("wr-cycles-layout-small"));
    expect(screen.getByTestId("wr-cycles-grid")).toBeTruthy();
    expect(screen.getByTestId("wr-cycle-cell-since-last-high").textContent).toContain("Price series has no bar on 2025-10-06");

    // No button creates a card
    const buttonTexts = Array.from(container.querySelectorAll("button")).map((b) => (b.textContent ?? "").toLowerCase());
    expect(buttonTexts.some((t) => t.includes("card"))).toBe(false);
  });
});

describe("NotesDrawer", () => {
  it("escapes owner text, defaults pictures to private with the local-only notice, and handles create/upload/conflict", async () => {
    const { api, created, uploaded } = makeNotesApi([], { near_limit: true });
    render(<NotesDrawer open={true} onClose={vi.fn()} study="bullrun-2022-2025" chartMaxDateSeen="2027-01-01" api={api} />);

    await waitFor(() => expect(screen.getByTestId("wr-notes-near-limit")).toBeTruthy());
    expect(screen.getByTestId("wr-notes-local-only").textContent).toBe(LOCAL_ONLY_PICTURE_NOTICE);
    expect((screen.getByTestId("wr-notes-private-checkbox") as HTMLInputElement).checked).toBe(true);

    // Submit escaped HTML text + private PNG picture
    const xss = '<script>alert("xss")</script> distribution base';
    fireEvent.change(screen.getByTestId("wr-notes-textarea"), { target: { value: xss } });
    const pngFile = new File([new Uint8Array([137, 80, 78, 71])], "chart.png", { type: "image/png" });
    fireEvent.change(screen.getByTestId("wr-notes-file-input"), { target: { files: [pngFile] } });
    fireEvent.click(screen.getByTestId("wr-notes-save"));

    await waitFor(() => expect(screen.getByTestId("wr-note-text-obs-1")).toBeTruthy());
    expect(created[0].contains_private).toBe(true);
    expect(uploaded).toHaveLength(1);
    expect(screen.getByTestId("wr-note-text-obs-1").textContent).toBe(xss);
    expect(screen.getByTestId("wr-note-text-obs-1").getAttribute("data-owner-note")).toBe("true");
    expect(document.querySelector("script")).toBeNull();
    expect(screen.getByTestId("wr-note-privacy-obs-1").textContent).toContain("Private");

    // 409 conflict displays reload banner
    (api.deleteObservation as any).mockRejectedValueOnce(new ObservationsApiError("Conflict", 409, "revision-conflict"));
    fireEvent.click(screen.getByTestId("wr-note-delete-obs-1"));
    await waitFor(() => expect(screen.getByTestId("wr-notes-conflict")).toBeTruthy());
  });
});

describe("WarRoom & AppNav wiring", () => {
  it("places BTC War Room directly below Bitcoin Context in the sidebar", () => {
    render(<AppNav />);
    const links = Array.from(screen.getAllByRole("link")).map((a) => a.getAttribute("href"));
    const btcCtxIdx = links.indexOf("/bitcoin-context");
    const warRoomIdx = links.indexOf("/btc-war-room");
    expect(btcCtxIdx).toBeGreaterThan(-1);
    expect(warRoomIdx).toBe(btcCtxIdx + 1);
  });

  it("uses scope='monitoring' for catalog series, /api/war-room/flows for flows, keeps FreshnessStrip below the stack, and shows API unavailable reasons", async () => {
    const cfg = makeConfig();
    const seenCatalogQueries: CatalogQuery[] = [];
    const seenFlowCalls: Array<[string, number]> = [];

    const catalogFetcher = vi.fn(async (q: CatalogQuery): Promise<CatalogQueryResponse> => {
      seenCatalogQueries.push(q);
      const isWeekly = q.panes[0]?.series[0]?.ohlc_group?.includes(":1w");
      // Make trailing 1w bar today so unfinished week triggers
      const ts = isWeekly ? [Date.now() - 2 * DAY_MS] : [BASE_MS, BASE_MS + DAY_MS];
      return {
        generated_at: "2027-01-02T00:00:00Z",
        request_sha256: "0".repeat(64),
        as_of_mode: "latest",
        as_of_ms: null,
        ingest_cutoff: null,
        panes: q.panes.map((p) => ({
          pane_id: p.pane_id,
          series: p.series.map((s) => ({
            ref_id: s.ref_id,
            series_id: s.series_id ?? null,
            ohlc_group: s.ohlc_group ?? null,
            kind: s.kind === "ohlc" && (s.transforms?.length ?? 0) === 0 ? "ohlc" : "line",
            state: "ok",
            job_id: null,
            cadence: isWeekly ? "1w" : "1d",
            native_step_ms: isWeekly ? 7 * DAY_MS : DAY_MS,
            timestamps_ms: ts,
            values: s.kind === "ohlc" && (s.transforms?.length ?? 0) === 0 ? null : ts.map(() => 50),
            ohlc:
              s.kind === "ohlc" && (s.transforms?.length ?? 0) === 0
                ? {
                    open: ts.map(() => 30_000),
                    high: ts.map(() => 32_000),
                    low: ts.map(() => 29_000),
                    close: ts.map(() => 31_000),
                    volume: ts.map(() => 100),
                  }
                : null,
            gap_flags: ts.map(() => false),
            as_of_dates: ts.map(() => "2027-01-01"),
            transform_chain: [],
            causal: true,
            badge: null,
            decimation: null,
            extras: null,
            anchor_ms: null,
            chart_health: { state: "current", reasons: [] },
          })),
        })),
        markers: [],
        problems: {},
      };
    });

    const fetchFlows = vi.fn(async (series: any, win: number): Promise<WarRoomFlowsResponse> => {
      seenFlowCalls.push([series, win]);
      return {
        generated_at: "2027-01-02T00:00:00Z",
        series,
        series_id: "flows:farside:btc_spot:1d:net_flow_usd_m",
        dataset_id: "liqtide",
        label: "Spot-BTC ETF net flows (5 reported days sum)",
        unit: "USD millions",
        window_reported_days: win,
        available: true,
        unavailable_reason: null,
        badge: "Provisional: newest days have missing issuers",
        note: null,
        provisional_days_count: 1,
        has_backfill: false,
        points: [
          {
            date: "2024-01-01",
            timestamp_ms: BASE_MS,
            daily_value: 100,
            sum_value: 450,
            reported_days: 5,
            gap: false,
            issuers_reported_count: 9,
            is_provisional: true,
            window_has_provisional: true,
            quality_flag: null,
          },
        ],
        chart_health: { state: "current", reasons: [] },
      };
    });

    const { container } = render(
      <EpochSyncProvider>
        <WarRoom
          fetchConfig={async () => cfg}
          fetchCycles={async () => makeCyclesResponse()}
          fetchFlows={fetchFlows}
          catalogQueryFetcher={catalogFetcher}
          drawingApi={makeDrawingApi()}
          notesApi={makeNotesApi().api}
          loadCharts={async () => makeFakeLwc()}
        />
      </EpochSyncProvider>,
    );

    await waitFor(() => expect(seenCatalogQueries.length).toBeGreaterThanOrEqual(1));

    // Initial catalog query uses scope="monitoring" and includes Price + RSI 14 + MVRV
    expect(seenCatalogQueries[0].scope).toBe("monitoring");
    expect(seenCatalogQueries[0].panes.map((p) => p.pane_id)).toEqual(["price", "rsi14", "context"]);
    expect(screen.getByTestId("wr-bitview-badge").textContent).toBe("changes its history, for the eye only");

    // FreshnessStrip stands BELOW the chart stack in DOM order
    const stackEl = screen.getByTestId("war-room-stack-shell");
    const stripEl = screen.getByTestId("freshness-strip");
    expect(Boolean(stackEl.compareDocumentPosition(stripEl) & Node.DOCUMENT_POSITION_FOLLOWING)).toBe(true);

    // Switch Pane 3 to ETF flows -> fetches /api/war-room/flows (NOT catalog for Pane 3)
    fireEvent.change(screen.getByTestId("wr-context-select"), { target: { value: "etf_flows_5d" } });
    await waitFor(() => expect(seenFlowCalls).toEqual([["etf_flows", 5]]));
    expect(screen.getByTestId("wr-flow-provisional-badge").textContent).toContain("Provisional");
    expect(screen.getByTestId("wr-flow-provisional-badge").textContent).toContain("9 issuers");

    // Switch Pane 3 to unavailable option -> shows exact API unavailable_reason
    fireEvent.change(screen.getByTestId("wr-context-select"), { target: { value: "option_skew_iv" } });
    await waitFor(() => expect(screen.getByTestId("wr-context-unavailable")).toBeTruthy());
    expect(screen.getByTestId("wr-context-unavailable").textContent).toContain(
      "Option archive summary not wired yet; too short for a comparison between cycles",
    );

    // Press `l` to toggle log -> linear
    expect(screen.getByTestId("wr-scale-toggle").textContent).toContain("Log");
    fireEvent.keyDown(window, { key: "l" });
    expect(screen.getByTestId("wr-scale-toggle").textContent).toContain("Linear");

    // Switch to Weekly -> shows unfinished week badge
    fireEvent.click(screen.getByTestId("wr-tf-1w"));
    await waitFor(() => expect(screen.getByTestId("wr-unfinished-week")).toBeTruthy());

    // Toggle channel_mid overlay -> rewriteCatalogQueryForOhlcIndicators converts it to kind="ohlc"
    const rewritten = rewriteCatalogQueryForOhlcIndicators({
      from_ms: BASE_MS,
      to_ms: BASE_MS + 10 * DAY_MS,
      viewport_px: 800,
      scope: "monitoring",
      panes: [
        {
          pane_id: "price",
          series: [
            {
              ref_id: "ch_mid_20",
              kind: "line",
              series_id: "ohlcv:kraken-spot-history:BTCUSD:1d:close",
              transforms: [{ op: "channel_mid", w: 20 }],
            },
          ],
        },
      ],
    });
    expect(rewritten.panes[0].series[0]).toMatchObject({
      kind: "ohlc",
      ohlc_group: "ohlcv:kraken-spot-history:BTCUSD:1d",
      series_id: null,
    });

    // Switch to Cycles view -> heading shown, no card button
    fireEvent.click(screen.getByTestId("wr-view-cycles"));
    await waitFor(() => expect(screen.getByTestId("wr-cycles-heading")).toBeTruthy());
    expect(screen.getByTestId("wr-cycles-heading").textContent).toBe("3 cycles: context for the eye, cannot be tested");

    // No forbidden lexical / verdict words outside data-owner-note="true"
    const labelRe = new RegExp(
      `\\b(?:${"aggres" + "sive"}|${"delta"}(?:[ \\t\\r\\n]+|-)${"neutral"}|${"pas" + "sive"}|${"bul" + "lish"}|${"bea" + "rish"})\\b`,
      "i",
    );
    const webRoot = path.resolve(__dirname, "../../..");
    for (const rel of [
      "components/war-room/CycleCompareChart.tsx",
      "components/war-room/NotesDrawer.tsx",
      "components/war-room/WarRoom.tsx",
      "app/btc-war-room/page.tsx",
      "app/btc-war-room/war-room.css",
    ]) {
      const src = fs.readFileSync(path.join(webRoot, rel), "utf8");
      expect(src, `${rel} contains forbidden label token`).not.toMatch(labelRe);
      expect(src, `${rel} uses dangerouslySetInnerHTML`).not.toContain("dangerouslySetInnerHTML");
      expect(src, `${rel} uses crypto.subtle`).not.toContain("crypto.subtle");
      expect(src, `${rel} uses navigator.clipboard`).not.toContain("navigator.clipboard");
    }

    // Collect visible DOM text outside [data-owner-note="true"]
    const chunks: string[] = [];
    const walk = (node: Node) => {
      if (node.nodeType === Node.ELEMENT_NODE) {
        if ((node as Element).getAttribute("data-owner-note") === "true") return;
        for (const child of Array.from(node.childNodes)) walk(child);
      } else if (node.nodeType === Node.TEXT_NODE && node.textContent) {
        chunks.push(node.textContent);
      }
    };
    walk(container);
    const domText = chunks.join(" ").toLowerCase();
    for (const bad of ["sentiment", "score", "rank", "signal", "verdict", "rating", "confidence", "recommend", "suggest"]) {
      expect(domText, `DOM contains forbidden word ${bad}`).not.toContain(bad);
    }
  });

  it("on a phone (< 640 px), hides context behind one tap and keeps drawings read-only", async () => {
    Object.defineProperty(window, "innerWidth", { writable: true, configurable: true, value: 375 });
    const cfg = makeConfig();
    const seenQueries: CatalogQuery[] = [];
    const catalogFetcher = vi.fn(async (q: CatalogQuery): Promise<CatalogQueryResponse> => {
      seenQueries.push(q);
      return {
        generated_at: "2027-01-02T00:00:00Z",
        request_sha256: "0".repeat(64),
        as_of_mode: "latest",
        as_of_ms: null,
        ingest_cutoff: null,
        panes: q.panes.map((p) => ({
          pane_id: p.pane_id,
          series: p.series.map((s) => ({
            ref_id: s.ref_id,
            series_id: s.series_id ?? null,
            ohlc_group: s.ohlc_group ?? null,
            kind: s.kind,
            state: "ok",
            job_id: null,
            cadence: "1d",
            native_step_ms: DAY_MS,
            timestamps_ms: [BASE_MS],
            values: s.kind === "line" ? [50] : null,
            ohlc: s.kind === "ohlc" ? { open: [30_000], high: [31_000], low: [29_000], close: [30_500], volume: [10] } : null,
            gap_flags: [false],
            as_of_dates: ["2024-01-01"],
            transform_chain: [],
            causal: true,
            badge: null,
            decimation: null,
            extras: null,
            anchor_ms: null,
            chart_health: { state: "current", reasons: [] },
          })),
        })),
        markers: [],
        problems: {},
      };
    });

    render(
      <EpochSyncProvider>
        <WarRoom
          fetchConfig={async () => cfg}
          fetchCycles={async () => makeCyclesResponse()}
          fetchFlows={vi.fn()}
          catalogQueryFetcher={catalogFetcher}
          drawingApi={makeDrawingApi()}
          notesApi={makeNotesApi().api}
          loadCharts={async () => makeFakeLwc()}
        />
      </EpochSyncProvider>,
    );

    await waitFor(() => expect(seenQueries.length).toBeGreaterThanOrEqual(1));
    // Only price + rsi14 initially on phone; context is behind one tap; drawing toolbar absent
    expect(seenQueries[0].panes.map((p) => p.pane_id)).toEqual(["price", "rsi14"]);
    expect(screen.queryByTestId("wr-drawing-toolbar")).toBeNull();
    expect(screen.getByTestId("wr-phone-show-context")).toBeTruthy();

    fireEvent.click(screen.getByTestId("wr-phone-show-context"));
    await waitFor(() => expect(seenQueries.some((q) => q.panes.some((p) => p.pane_id === "context"))).toBe(true));
  });

  it("Review #2 & #7: failed drawing save and undo history survive switching to Cycles and back, and beforeunload fires only while unsaved", async () => {
    const cfg = makeConfig();
    const tr = document.createElement("tr");
    const leftTd = document.createElement("td");
    const midTd = document.createElement("td");
    const rightTd = document.createElement("td");
    const plotDiv = document.createElement("div");
    plotDiv.style.position = "relative";
    plotDiv.getBoundingClientRect = () =>
      ({ left: 0, top: 0, right: 800, bottom: 300, width: 800, height: 300, x: 0, y: 0, toJSON: () => ({}) }) as DOMRect;
    Object.defineProperty(plotDiv, "clientWidth", { value: 800, configurable: true });
    Object.defineProperty(plotDiv, "clientHeight", { value: 300, configurable: true });
    midTd.appendChild(plotDiv);
    tr.append(leftTd, midTd, rightTd);
    document.body.appendChild(tr);

    const lwc = {
      createChart: vi.fn(() => ({
        addSeries: vi.fn(() => ({
          setData: vi.fn(),
          applyOptions: vi.fn(),
          attachPrimitive: vi.fn((p: any) => p.attached?.({ requestUpdate: vi.fn() })),
          detachPrimitive: vi.fn(),
          priceToCoordinate: vi.fn(() => 100),
          coordinateToPrice: vi.fn(() => 50_000),
          data: vi.fn(() => []),
        })),
        removeSeries: vi.fn(),
        clearCrosshairPosition: vi.fn(),
        subscribeCrosshairMove: vi.fn(),
        timeScale: vi.fn(() => ({
          logicalToCoordinate: vi.fn((i: number) => 40 + i * 10),
          subscribeVisibleLogicalRangeChange: vi.fn(),
          fitContent: vi.fn(),
          getVisibleRange: vi.fn(() => ({ from: BASE_MS / 1000, to: (BASE_MS + 10 * DAY_MS) / 1000 })),
        })),
        priceScale: vi.fn(() => ({ applyOptions: vi.fn() })),
        panes: vi.fn(() => [{ setStretchFactor: vi.fn(), getHTMLElement: vi.fn(() => tr) }]),
        applyOptions: vi.fn(),
        remove: vi.fn(),
      })),
      CandlestickSeries: "CandlestickSeries",
      LineSeries: "LineSeries",
      AreaSeries: "AreaSeries",
      ColorType: { Solid: "solid" },
      CrosshairMode: { Normal: 0 },
      LineType: { WithSteps: 1 },
      PriceScaleMode: { Normal: 0, Logarithmic: 1 },
    } as unknown as typeof import("lightweight-charts");

    const catalogFetcher = vi.fn(async (q: CatalogQuery): Promise<CatalogQueryResponse> => ({
      generated_at: "2027-01-02T00:00:00Z",
      request_sha256: "0".repeat(64),
      as_of_mode: "latest",
      as_of_ms: null,
      ingest_cutoff: null,
      panes: q.panes.map((p) => ({
        pane_id: p.pane_id,
        series: p.series.map((s) => ({
          ref_id: s.ref_id,
          series_id: s.series_id ?? null,
          ohlc_group: s.ohlc_group ?? null,
          kind: s.kind,
          state: "ok",
          job_id: null,
          cadence: "1d",
          native_step_ms: DAY_MS,
          timestamps_ms: [BASE_MS, BASE_MS + DAY_MS],
          values: s.kind === "line" ? [50, 52] : null,
          ohlc: s.kind === "ohlc" ? { open: [30_000, 31_000], high: [32_000, 33_000], low: [29_000, 30_000], close: [31_000, 32_000], volume: [10, 12] } : null,
          gap_flags: [false, false],
          as_of_dates: ["2024-01-01", "2024-01-02"],
          transform_chain: [],
          causal: true,
          badge: null,
          decimation: null,
          extras: null,
          anchor_ms: null,
          chart_health: { state: "current", reasons: [] },
        })),
      })),
      markers: [],
      problems: {},
    }));

    const drawingApi: Partial<DrawingApiClient> = {
      ...makeDrawingApi(),
      createDrawing: vi.fn(async () => {
        throw new ObservationsApiError("Disk busy", 503, "busy");
      }),
    };

    try {
      render(
        <EpochSyncProvider>
          <WarRoom
            fetchConfig={async () => cfg}
            fetchCycles={async () => makeCyclesResponse()}
            fetchFlows={vi.fn()}
            catalogQueryFetcher={catalogFetcher}
            drawingApi={drawingApi}
            notesApi={makeNotesApi().api}
            loadCharts={async () => lwc}
          />
        </EpochSyncProvider>,
      );

      await waitFor(() => expect(tr.querySelector("canvas.wr-drawing-overlay")).toBeTruthy());

      // Clean state -> beforeunload MUST NOT prevent closing
      const cleanEv = new Event("beforeunload", { cancelable: true });
      window.dispatchEvent(cleanEv);
      expect(cleanEv.defaultPrevented).toBe(false);

      // Draw a vline whose save fails -> marked Not saved, undo enabled, beforeunload active
      fireEvent.click(screen.getByTestId("wr-tool-vline"));
      fireEvent(plotDiv, new MouseEvent("pointerdown", { bubbles: true, cancelable: true, clientX: 120, clientY: 100, button: 0 }));
      fireEvent(window, new MouseEvent("pointerup", { bubbles: true, cancelable: true, clientX: 120, clientY: 100, button: 0 }));

      await waitFor(() => expect(screen.getByTestId("wr-toolbar-unsaved-count").textContent).toContain("Not saved: 1"));
      expect((screen.getByTestId("wr-action-undo") as HTMLButtonElement).disabled).toBe(false);

      const dirtyEv = new Event("beforeunload", { cancelable: true });
      window.dispatchEvent(dirtyEv);
      expect(dirtyEv.defaultPrevented).toBe(true);

      // Switch to Cycles beside each other -> timeline stays mounted (hidden), then switch back
      fireEvent.click(screen.getByTestId("wr-view-cycles"));
      await waitFor(() => expect(screen.getByTestId("wr-cycles-heading")).toBeTruthy());
      expect(screen.getByTestId("wr-timeline-panel").hasAttribute("hidden")).toBe(true);

      fireEvent.click(screen.getByTestId("wr-view-timeline"));
      expect(screen.getByTestId("wr-timeline-panel").hasAttribute("hidden")).toBe(false);
      expect(screen.getByTestId("wr-toolbar-unsaved-count").textContent).toContain("Not saved: 1");
      expect((screen.getByTestId("wr-action-undo") as HTMLButtonElement).disabled).toBe(false);

      // Discard unsaved drawing -> beforeunload stops preventing closing
      fireEvent.click(screen.getByTestId("wr-inspector-discard"));
      await waitFor(() => expect(screen.queryByTestId("wr-toolbar-unsaved-count")).toBeNull());
      const afterDiscardEv = new Event("beforeunload", { cancelable: true });
      window.dispatchEvent(afterDiscardEv);
      expect(afterDiscardEv.defaultPrevented).toBe(false);
    } finally {
      tr.remove();
    }
  });

  it("Review #4 & #5: NotesDrawer keeps revision & clears text when picture fails (retries picture only), and keeps cleared seenDate blank", async () => {
    const { api, created, uploaded } = makeNotesApi([]);
    const realUpload = api.uploadObservationPicture;
    let uploadAttempt = 0;
    api.uploadObservationPicture = vi.fn(async (id, rev, bytes, mime) => {
      uploadAttempt += 1;
      if (uploadAttempt === 1) throw new ObservationsApiError("Storage full", 503, "busy");
      return realUpload(id, rev, bytes, mime);
    });

    const onDirtyChange = vi.fn();
    render(
      <NotesDrawer
        open={true}
        onClose={vi.fn()}
        study="bullrun-2022-2025"
        chartMaxDateSeen="2027-01-01"
        onDirtyChange={onDirtyChange}
        api={api}
      />,
    );
    await waitFor(() => expect(api.listObservations).toHaveBeenCalledTimes(1));

    // Review #5: seenDate starts filled, and emptying it stays blank (never refilled immediately)
    const dateInput = screen.getByTestId("wr-notes-date-input") as HTMLInputElement;
    expect(dateInput.value).toBe("2027-01-01");
    fireEvent.change(dateInput, { target: { value: "" } });
    expect(dateInput.value).toBe("");

    // Review #4: submit note + picture where note saves (rev 1 -> 2) and picture fails
    fireEvent.change(screen.getByTestId("wr-notes-textarea"), { target: { value: "First half saved" } });
    const pngFile = new File([new Uint8Array([137, 80, 78, 71])], "shot.png", { type: "image/png" });
    fireEvent.change(screen.getByTestId("wr-notes-file-input"), { target: { files: [pngFile] } });
    fireEvent.click(screen.getByTestId("wr-notes-save"));

    await waitFor(() => expect(screen.getByTestId("wr-notes-picture-retry-banner")).toBeTruthy());
    // Text cleared, saved note visible, NO second create, NO conflict banner
    expect((screen.getByTestId("wr-notes-textarea") as HTMLTextAreaElement).value).toBe("");
    expect(screen.getByTestId("wr-note-text-obs-1").textContent).toBe("First half saved");
    expect(screen.queryByTestId("wr-notes-conflict")).toBeNull();
    expect(created).toHaveLength(1);
    expect(created[0].chart_max_date_seen).toBeNull();

    // Retry ONLY the picture for that note using the new revision (2)
    fireEvent.click(screen.getByTestId("wr-notes-picture-retry"));
    await waitFor(() => expect(screen.queryByTestId("wr-notes-picture-retry-banner")).toBeNull());
    expect(created).toHaveLength(1);
    expect(uploaded).toHaveLength(1);
    expect(uploaded[0]).toMatchObject({ id: "obs-1", revision: 2 });
  });

  it("Review #6: shows API unavailable reason instead of 'Exchange: loading...' when no price source is available", async () => {
    const cfg = makeConfig({
      price_source: {
        available: false,
        exchange: null,
        source_id: null,
        instrument: "BTCUSD",
        dataset_id: "lake_kraken_history",
        source_kind: null,
        ohlc_group_1d: null,
        ohlc_group_1w: null,
        display_from_date: null,
        first_date: null,
        last_date: null,
        is_fallback: false,
        note: null,
        unavailable_reason: "No Bitcoin price archive found on disk",
        chart_health: { state: "unavailable", reasons: ["missing"] },
      },
    });

    render(
      <EpochSyncProvider>
        <WarRoom
          fetchConfig={async () => cfg}
          fetchCycles={async () => makeCyclesResponse()}
          fetchFlows={vi.fn()}
          catalogQueryFetcher={vi.fn()}
          drawingApi={makeDrawingApi()}
          notesApi={makeNotesApi().api}
          loadCharts={async () => makeFakeLwc()}
        />
      </EpochSyncProvider>,
    );

    await waitFor(() => expect(screen.getByTestId("wr-exchange-unavailable")).toBeTruthy());
    expect(screen.getByTestId("wr-exchange-unavailable").textContent).toBe("No Bitcoin price archive found on disk");
    expect(screen.queryByTestId("wr-exchange-loading")).toBeNull();
    expect(screen.getByTestId("wr-source-meta").textContent).not.toContain("loading");
  });
});
