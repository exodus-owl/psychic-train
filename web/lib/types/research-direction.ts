import type { ChartHealth } from "@/lib/types/screener";

export type LongRule = "both" | "no_objection";
export interface StateOccurrence { state: string; name: string; share: number; stretches: number; typical_days: number | null; by_year: Record<string, number> }
export interface LaneOccurrence { from: string | null; up: number | null; middle: number | null; down: number | null; missing: number | null }
export interface Occurrence {
  profile_id: string; config_version: string; state_map: string; long_rule: LongRule;
  from: string | null; to: string; evaluations: number; calculated_at_utc: string;
  lanes: Record<string, LaneOccurrence>;
  inputs: { id: string; source_id: string; first: string | null; missing_share: number | null }[];
  rules: Partial<Record<LongRule, { changes_a_year: number; states: StateOccurrence[] }>>;
}
export interface ResearchDirection {
  set_up: boolean; profile_id: string | null; worker_on: boolean;
  job: { status: "queued" | "claimed" | "done" | "failed" | "cancelled"; error_code: string | null } | null;
  result: Occurrence | null;
  live: { shared: number; same: number; different: string[] } | null;
  chart_health: ChartHealth;
}
