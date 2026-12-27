import { INK } from "@/lib/onchain-view-model";

/** Source, counting method and what makes it different, as visible text on the panel (AC-2, not hover-only). */
export function SourceMethodBadge({
  chainId,
  source,
  method,
  note,
}: {
  chainId: string;
  source: string;
  method: string;
  note: string | null;
}) {
  return (
    <div data-testid={`onchain-panel-${chainId}-source`} style={{ fontSize: 12, color: INK.secondary }}>
      Source: {source} · Method: {method}
      {note ? `. ${note}` : ""}
    </div>
  );
}
