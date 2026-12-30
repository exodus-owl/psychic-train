import type { ResearchDirection } from "@/lib/types/research-direction";

const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://127.0.0.1:8000";

async function request(path: string, method: "GET" | "POST"): Promise<ResearchDirection> {
  const response = await fetch(`${API_BASE_URL}/api/research/direction${path}`, { method, cache: "no-store", signal: AbortSignal.timeout(30_000) });
  if (!response.ok) throw new Error(`The answer could not be read (${response.status})`);
  return response.json() as Promise<ResearchDirection>;
}
export const fetchResearchDirection = () => request("", "GET");
export const askForReplay = () => request("/replay", "POST");
