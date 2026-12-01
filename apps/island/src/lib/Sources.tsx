/**
 * A web answer's sources: numbered links to the pages the answer came from, and the one quote that was
 * checked to be on its page. In the notch and Settings a click asks the core to open the page (it opens
 * only links it gave itself); on the phone they are ordinary links.
 */
import type { CoreClient, Source } from "./core";
import "../styles/sources.css";

export function Sources({ sources, core, max = 5 }: { sources?: Source[]; core?: CoreClient; max?: number }) {
  if (!sources?.length) return null;
  const shown = sources.slice(0, max);
  return (
    <div className="sources" aria-label="Sources">
      <span className="sources-title">Sources</span>
      <ol className="sources-list">
        {shown.map((s) => (
          <li key={s.url}>
            {core ? (
              <button type="button" className="source-link" title={s.url}
                onClick={(e) => { e.stopPropagation(); core.request("source.open", { url: s.url }).catch(() => undefined); }}>
                <SourceLine s={s} />
              </button>
            ) : (
              <a className="source-link" href={s.url} target="_blank" rel="noopener noreferrer" title={s.url}>
                <SourceLine s={s} />
              </a>
            )}
            {s.quote && <q className="source-quote">{s.quote}</q>}
          </li>
        ))}
      </ol>
    </div>
  );
}

function SourceLine({ s }: { s: Source }) {
  return (
    <>
      <span className="source-n" aria-hidden>{s.n}</span>
      <span className="source-site">{s.site}</span>
      <span className="source-title">{s.title}</span>
    </>
  );
}
