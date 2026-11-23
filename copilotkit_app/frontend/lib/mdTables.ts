// Split an assistant answer into markdown text and GFM tables, so tables can
// be rendered by <DataTable> (sortable, aligned, colored, downloadable) while
// everything else stays plain markdown.

export type Segment =
  | { kind: "md"; text: string }
  | { kind: "table"; header: string[]; rows: string[][] };

const SEPARATOR = /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/;

function splitRow(line: string): string[] {
  let t = line.trim();
  if (t.startsWith("|")) t = t.slice(1);
  if (t.endsWith("|")) t = t.slice(0, -1);
  // Escaped pipes (\|) stay inside a cell.
  return t.split(/(?<!\\)\|/).map((c) => c.replace(/\\\|/g, "|").trim());
}

export function splitMarkdownTables(content: string): Segment[] {
  const lines = content.split("\n");
  const out: Segment[] = [];
  let buf: string[] = [];
  let inFence = false;
  const flush = () => {
    if (buf.length) out.push({ kind: "md", text: buf.join("\n") });
    buf = [];
  };

  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    if (/^\s*```/.test(line)) inFence = !inFence;
    const isTableStart =
      !inFence &&
      line.includes("|") &&
      i + 1 < lines.length &&
      SEPARATOR.test(lines[i + 1]) &&
      lines[i + 1].includes("-");
    if (!isTableStart) {
      buf.push(line);
      continue;
    }
    const header = splitRow(line);
    const rows: string[][] = [];
    let j = i + 2;
    while (j < lines.length && lines[j].includes("|") && lines[j].trim() !== "") {
      const cells = splitRow(lines[j]);
      // Pad / trim to the header width so columns line up.
      rows.push(header.map((_, k) => cells[k] ?? ""));
      j++;
    }
    flush();
    out.push({ kind: "table", header, rows });
    i = j - 1;
  }
  flush();
  return out;
}

// ---------------------------------------------------------------------------
// Cell helpers
// ---------------------------------------------------------------------------

/** Inline markdown -> plain text (bold/italic/code markers, links). */
export function plainCell(cell: string): string {
  return cell
    .replace(/\[([^\]]+)\]\([^)]*\)/g, "$1")
    .replace(/(\*\*|__)(.*?)\1/g, "$2")
    .replace(/(\*|_)(.*?)\1/g, "$2")
    .replace(/`([^`]*)`/g, "$1")
    .trim();
}

export function isBoldCell(cell: string): boolean {
  return /^\s*(\*\*|__).+(\*\*|__)\s*$/.test(cell);
}

const EMPTY = new Set(["", "-", "—", "–", "n/a", "na", "nil", "none"]);

/** "12.4%", "₹1,234.5 Cr", "-0.8", "(3.2)" -> number; anything else -> null. */
export function cellNumber(cell: string): number | null {
  const t = plainCell(cell)
    .toLowerCase()
    // "13.64 (CAGR)", "4.5 (as of Nov)": a trailing note in brackets. Only
    // when it has letters, so "(3.2)" still reads as a negative number.
    .replace(/\s+\([^)]*[a-z][^)]*\)\s*$/i, "")
    .trim();
  if (EMPTY.has(t)) return null;
  const m = t.match(/^\(?\s*([+\-−]?)\s*[₹$]?\s*([\d,]*\.?\d+)\s*(%|cr|crore|lakh|l|k|x|bps)?\s*\)?$/i);
  if (!m) return null;
  const n = Number(m[2].replace(/,/g, ""));
  if (!Number.isFinite(n)) return null;
  const negative = m[1] === "-" || m[1] === "−" || /^\(.*\)$/.test(t);
  return negative ? -n : n;
}

export function isEmptyCell(cell: string): boolean {
  return EMPTY.has(plainCell(cell).toLowerCase());
}

// Filler words dropped when a question becomes a download file name.
const STOPWORDS = new Set(
  ("what whats which who is are was were the of for show me a an please can could would you " +
    "give tell list in and to do does i my our us get find display see let lets on at by with " +
    "about from all any it its this that these those there want need like table tables " +
    "showing shown how also just now again into")
    .split(" ")
);

/** "WHATS THE RETURNS OF THE LARGE CAP FUNDS FOR LAST 6 MONTHS"
 *  -> "returns-large-cap-funds-last-6-months" (empty if nothing usable). */
export function questionSlug(question: string, maxWords = 7): string {
  const words = question
    .toLowerCase()
    .replace(/[’']/g, "")
    .split(/[^a-z0-9]+/)
    .filter((w) => w && !STOPWORDS.has(w));
  return words.slice(0, maxWords).join("-").slice(0, 60).replace(/-+$/, "");
}
