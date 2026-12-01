/**
 * A small, safe Markdown renderer for Atlas's answers. It builds React elements only: no innerHTML, no raw HTML
 * (a "<b>" in an answer shows as the characters "<b>"), and links are buttons that open only through a handler
 * (the core's source.open on the laptop), never a plain href the webview would follow.
 *
 * Covers what the brains write: headings, paragraphs, **bold**, *italic*, ~~struck~~, `code`, fenced code, bullet
 * and numbered lists (nested by indent), > quotes, tables, --- rules, [text](https://...) links, bare https links,
 * and [n] citations, which become small chips that open source n.
 */
import { Fragment, type ReactNode } from "react";

export interface MarkdownProps {
  text: string;
  /** Open a link. Called with an http(s) URL only. */
  onLink?: (url: string) => void;
  /** A citation chip [n] was pressed. With no handler, [n] shows as plain text. */
  onCite?: (n: number) => void;
  /** Which citation numbers exist (a chip for any other number stays plain text). */
  cites?: Set<number>;
  className?: string;
}

type Block =
  | { t: "h"; level: number; text: string }
  | { t: "p"; text: string }
  | { t: "code"; lang: string; text: string }
  | { t: "quote"; blocks: Block[] }
  | { t: "list"; ordered: boolean; start: number; items: Block[][] }
  | { t: "table"; head: string[]; align: ("left" | "center" | "right" | null)[]; rows: string[][] }
  | { t: "hr" };

const FENCE = /^ {0,3}(`{3,}|~{3,})\s*([\w+#.-]*)\s*$/;
const HEADING = /^ {0,3}(#{1,6})\s+(.*?)\s*#*\s*$/;
const HR = /^ {0,3}([-*_])(?:\s*\1){2,}\s*$/;
const LIST_ITEM = /^(\s*)([-*+]|\d{1,9}[.)])\s+(.*)$/;
const QUOTE = /^ {0,3}>\s?(.*)$/;
const TABLE_SEP = /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/;

function indentOf(s: string): number {
  let n = 0;
  for (const ch of s) {
    if (ch === " ") n += 1;
    else if (ch === "\t") n += 4;
    else break;
  }
  return n;
}

function splitRow(line: string): string[] {
  let s = line.trim();
  if (s.startsWith("|")) s = s.slice(1);
  if (s.endsWith("|") && !s.endsWith("\\|")) s = s.slice(0, -1);
  // Split on pipes that are not escaped and not inside `code`.
  const cells: string[] = [];
  let cur = "";
  let inCode = false;
  for (let i = 0; i < s.length; i++) {
    const ch = s[i];
    if (ch === "\\" && s[i + 1] === "|") {
      cur += "|";
      i++;
    } else if (ch === "`") {
      inCode = !inCode;
      cur += ch;
    } else if (ch === "|" && !inCode) {
      cells.push(cur.trim());
      cur = "";
    } else cur += ch;
  }
  cells.push(cur.trim());
  return cells;
}

const isTableStart = (lines: string[], i: number) =>
  lines[i].includes("|") && i + 1 < lines.length && TABLE_SEP.test(lines[i + 1]) && lines[i + 1].includes("-");

/** Starts a new block (so a paragraph ends before it). */
function startsBlock(lines: string[], i: number): boolean {
  const l = lines[i];
  return FENCE.test(l) || HEADING.test(l) || HR.test(l) || QUOTE.test(l) || LIST_ITEM.test(l) || isTableStart(lines, i);
}

export function parseBlocks(src: string): Block[] {
  const lines = src.replace(/\r\n?/g, "\n").split("\n");
  return parseLines(lines);
}

function parseLines(lines: string[]): Block[] {
  const out: Block[] = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) {
      i++;
      continue;
    }
    const fence = line.match(FENCE);
    if (fence) {
      const mark = fence[1];
      const body: string[] = [];
      i++;
      while (i < lines.length && !(lines[i].trim().startsWith(mark[0].repeat(mark.length)) && lines[i].trim().replace(/[`~]/g, "") === "")) {
        body.push(lines[i]);
        i++;
      }
      i++; // the closing fence (or the end: an unfinished fence while streaming still shows as code)
      out.push({ t: "code", lang: fence[2] || "", text: body.join("\n") });
      continue;
    }
    const h = line.match(HEADING);
    if (h) {
      out.push({ t: "h", level: h[1].length, text: h[2] });
      i++;
      continue;
    }
    if (HR.test(line)) {
      out.push({ t: "hr" });
      i++;
      continue;
    }
    if (QUOTE.test(line)) {
      const body: string[] = [];
      while (i < lines.length && lines[i].trim() && QUOTE.test(lines[i])) {
        body.push(lines[i].match(QUOTE)![1]);
        i++;
      }
      out.push({ t: "quote", blocks: parseLines(body) });
      continue;
    }
    if (isTableStart(lines, i)) {
      const head = splitRow(lines[i]);
      const align = splitRow(lines[i + 1]).map((c) => {
        const l = c.startsWith(":");
        const r = c.endsWith(":");
        return l && r ? "center" as const : r ? "right" as const : l ? "left" as const : null;
      });
      i += 2;
      const rows: string[][] = [];
      while (i < lines.length && lines[i].trim() && lines[i].includes("|")) {
        rows.push(splitRow(lines[i]));
        i++;
      }
      out.push({ t: "table", head, align, rows });
      continue;
    }
    const li = line.match(LIST_ITEM);
    if (li) {
      const base = indentOf(li[1]);
      const ordered = /\d/.test(li[2]);
      const start = ordered ? parseInt(li[2], 10) : 1;
      const items: string[][] = [];
      while (i < lines.length) {
        const l = lines[i];
        const m = l.match(LIST_ITEM);
        if (m && indentOf(m[1]) <= base + 1 && /\d/.test(m[2]) === ordered) {
          items.push([m[3]]);
          i++;
          continue;
        }
        if (m && indentOf(m[1]) <= base + 1) break; // the other kind of list starts
        if (!l.trim()) {
          // A blank line inside a list continues it only when the next line is indented or another item.
          const next = lines[i + 1];
          if (next !== undefined && (indentOf(next) > base || (LIST_ITEM.test(next) && indentOf(next) <= base + 1
            && /\d/.test(next.match(LIST_ITEM)![2]) === ordered))) {
            items[items.length - 1]?.push("");
            i++;
            continue;
          }
          break;
        }
        if (indentOf(l) > base) {
          // A nested list or a continuation line of this item.
          items[items.length - 1]?.push(l.slice(Math.min(indentOf(l), base + 2)));
          i++;
          continue;
        }
        if (startsBlock(lines, i)) break;
        // A lazy continuation of the item's paragraph.
        items[items.length - 1]?.push(l.trim());
        i++;
      }
      out.push({ t: "list", ordered, start, items: items.map((it) => parseLines(it)) });
      continue;
    }
    const para: string[] = [line.trim()];
    i++;
    while (i < lines.length && lines[i].trim() && !startsBlock(lines, i)) {
      para.push(lines[i].trim());
      i++;
    }
    out.push({ t: "p", text: para.join("\n") });
  }
  return out;
}

// ------------------------------------------------------------------ inline

const INLINE = new RegExp(
  [
    "(`+)([\\s\\S]*?[^`])\\1(?!`)", // 1,2 code
    "\\*\\*(?=\\S)([\\s\\S]*?\\S)\\*\\*", // 3 bold
    "__(?=\\S)([\\s\\S]*?\\S)__", // 4 bold
    "~~(?=\\S)([\\s\\S]*?\\S)~~", // 5 struck
    "\\[([^\\]\\n]+)\\]\\((https?:\\/\\/[^\\s)]+)(?:\\s+\"[^\"]*\")?\\)", // 6,7 link
    "\\[(\\d{1,3}(?:\\s*[,;]\\s*\\d{1,3})*)\\]", // 8 citation(s)
    "(https?:\\/\\/[^\\s<>()\\[\\]]*[^\\s<>()\\[\\].,;:!?'\"*_])", // 9 bare link
    "\\*(?=[^\\s*])([^*\\n]*?[^\\s*])\\*", // 10 italic
    "(^|[^\\w])_(?=[^\\s_])([^_\\n]*?[^\\s_])_(?!\\w)", // 11 prefix, 12 italic
  ].join("|"),
  "g",
);

export function renderInline(text: string, p: MarkdownProps, key = "i"): ReactNode[] {
  const out: ReactNode[] = [];
  let last = 0;
  let n = 0;
  INLINE.lastIndex = 0;
  const re = new RegExp(INLINE.source, "g");
  let m: RegExpExecArray | null;
  const pushText = (s: string) => {
    if (!s) return;
    // Single newlines inside a paragraph are line breaks (answers use them for short lines).
    const parts = s.split("\n");
    parts.forEach((part, j) => {
      if (j > 0) out.push(<br key={`${key}-br${n++}`} />);
      if (part) out.push(part);
    });
  };
  while ((m = re.exec(text))) {
    const k = `${key}-${n++}`;
    const start = m.index;
    if (m[2] !== undefined) {
      pushText(text.slice(last, start));
      out.push(<code key={k} className="md-code">{m[2].replace(/^ (.*) $/, "$1")}</code>);
    } else if (m[3] !== undefined || m[4] !== undefined) {
      pushText(text.slice(last, start));
      out.push(<strong key={k}>{renderInline(m[3] ?? m[4], p, k)}</strong>);
    } else if (m[5] !== undefined) {
      pushText(text.slice(last, start));
      out.push(<s key={k}>{renderInline(m[5], p, k)}</s>);
    } else if (m[6] !== undefined) {
      pushText(text.slice(last, start));
      const label = m[6];
      const url = m[7];
      // "[2](https://...)" is how some brains write a citation: a chip when it is one of the answer's sources.
      const asCite = /^\d{1,3}$/.test(label.trim()) ? Number(label.trim()) : 0;
      if (asCite && p.onCite && p.cites?.has(asCite)) out.push(<Cite key={k} n={asCite} p={p} />);
      else out.push(<LinkButton key={k} url={url} p={p}>{renderInline(label, p, k)}</LinkButton>);
    } else if (m[8] !== undefined) {
      const nums = m[8].split(/[,;]/).map((x) => Number(x.trim()));
      if (p.onCite && nums.every((x) => p.cites?.has(x))) {
        pushText(text.slice(last, start));
        nums.forEach((x, j) => out.push(<Cite key={`${k}-${j}`} n={x} p={p} />));
      } else {
        // Not a citation we know (say "[1]" in code-like text): leave it as written.
        continue;
      }
    } else if (m[9] !== undefined) {
      pushText(text.slice(last, start));
      out.push(<LinkButton key={k} url={m[9]} p={p}>{m[9].replace(/^https?:\/\/(www\.)?/, "")}</LinkButton>);
    } else if (m[10] !== undefined) {
      pushText(text.slice(last, start));
      out.push(<em key={k}>{renderInline(m[10], p, k)}</em>);
    } else if (m[12] !== undefined) {
      pushText(text.slice(last, start) + m[11]);
      out.push(<em key={k}>{renderInline(m[12], p, k)}</em>);
    }
    last = re.lastIndex;
  }
  pushText(text.slice(last));
  return out;
}

function LinkButton({ url, p, children }: { url: string; p: MarkdownProps; children: ReactNode }) {
  if (!p.onLink) return <span className="md-link-text">{children}</span>;
  return (
    <button type="button" className="md-link" title={url} onClick={(e) => { e.stopPropagation(); p.onLink!(url); }}>
      {children}
    </button>
  );
}

function Cite({ n, p }: { n: number; p: MarkdownProps }) {
  return (
    <button type="button" className="md-cite" aria-label={`Source ${n}`} title={`Source ${n}`}
      onClick={(e) => { e.stopPropagation(); p.onCite!(n); }}>
      {n}
    </button>
  );
}

function renderBlocks(blocks: Block[], p: MarkdownProps, key: string, tight = false): ReactNode[] {
  return blocks.map((b, i) => {
    const k = `${key}.${i}`;
    switch (b.t) {
      case "h": {
        const Tag = (`h${Math.min(6, b.level + 1)}`) as "h2";
        return <Tag key={k} className={`md-h md-h${b.level}`}>{renderInline(b.text, p, k)}</Tag>;
      }
      case "p":
        return tight ? <Fragment key={k}>{renderInline(b.text, p, k)}</Fragment>
          : <p key={k} className="md-p">{renderInline(b.text, p, k)}</p>;
      case "code":
        return (
          <pre key={k} className="md-pre" tabIndex={0} aria-label={b.lang ? `${b.lang} code` : "Code"}>
            {b.lang && <span className="md-lang" aria-hidden>{b.lang}</span>}
            <code>{b.text}</code>
          </pre>
        );
      case "quote":
        return <blockquote key={k} className="md-quote">{renderBlocks(b.blocks, p, k)}</blockquote>;
      case "hr":
        return <hr key={k} className="md-hr" />;
      case "list": {
        const items = b.items.map((it, j) => {
          // An item that is one short paragraph (the usual case) renders without a <p> around it.
          const single = it.length === 1 && it[0].t === "p";
          return <li key={`${k}-${j}`}>{renderBlocks(it, p, `${k}-${j}`, single)}</li>;
        });
        return b.ordered
          ? <ol key={k} className="md-list" start={b.start !== 1 ? b.start : undefined}>{items}</ol>
          : <ul key={k} className="md-list">{items}</ul>;
      }
      case "table":
        return (
          <div key={k} className="md-table-wrap" tabIndex={0} role="region" aria-label="Table">
            <table className="md-table">
              <thead>
                <tr>{b.head.map((c, j) => <th key={j} style={{ textAlign: b.align[j] ?? undefined }}>{renderInline(c, p, `${k}h${j}`)}</th>)}</tr>
              </thead>
              <tbody>
                {b.rows.map((r, ri) => (
                  <tr key={ri}>
                    {b.head.map((_, j) => (
                      <td key={j} style={{ textAlign: b.align[j] ?? undefined }}>{renderInline(r[j] ?? "", p, `${k}r${ri}c${j}`)}</td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        );
    }
  });
}

/** Markdown text as React elements. Safe for any text: nothing is ever parsed as HTML. */
export function Markdown(props: MarkdownProps) {
  const blocks = parseBlocks(props.text ?? "");
  return <div className={`md ${props.className ?? ""}`}>{renderBlocks(blocks, props, "b")}</div>;
}

/** The text without Markdown marks, for Read aloud and copying as plain text. */
export function plainText(md: string): string {
  return md
    .replace(/```[\s\S]*?```/g, " ")
    .replace(/\[([^\]]+)\]\((https?:\/\/[^)]+)\)/g, "$1")
    .replace(/\[\d{1,3}(?:\s*[,;]\s*\d{1,3})*\]/g, "")
    .replace(/^\s{0,3}#{1,6}\s+/gm, "")
    .replace(/^\s*\|?\s*:?-{2,}.*$/gm, "")
    .replace(/[*_`~>|#]+/g, "")
    .replace(/[ \t]+/g, " ")
    .replace(/\n{3,}/g, "\n\n")
    .trim();
}
