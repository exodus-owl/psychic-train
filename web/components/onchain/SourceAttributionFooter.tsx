import { Fragment } from "react";
import { INK } from "@/lib/onchain-view-model";

const URL_RE = /(https?:\/\/[^\s]+?)(\.?)$/;

function Attribution({ attribution }: { attribution: string }) {
  const m = URL_RE.exec(attribution);
  const body = m ? (
    <>
      {attribution.slice(0, m.index)}
      <a href={m[1]} target="_blank" rel="noopener noreferrer">
        {m[1]}
      </a>
      {m[2]}
    </>
  ) : (
    attribution
  );
  return <span data-testid="onchain-attribution-text">{body}</span>;
}

/**
 * The providers' CC BY-NC attributions, rendered once per page (E6). Each text is
 * the API's string verbatim; the URL inside it becomes a link.
 */
export function SourceAttributionFooter({ attributions }: { attributions: string[] }) {
  return (
    <footer data-testid="onchain-attribution" style={{ fontSize: 12, color: INK.secondary, marginTop: 16 }}>
      {attributions.map((a) => (
        <Fragment key={a}>
          <Attribution attribution={a} />{" "}
        </Fragment>
      ))}
      <span>(CC BY-NC 4.0, non-commercial use only). ETHBEAT (formerly L2BEAT) figures are a display-only cross-check.</span>
    </footer>
  );
}
