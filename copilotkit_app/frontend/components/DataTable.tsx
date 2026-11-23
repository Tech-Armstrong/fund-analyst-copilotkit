"use client";

import { useMemo, useState } from "react";
import { cellNumber, isBoldCell, isEmptyCell, plainCell } from "@/lib/mdTables";
import { downloadWorkbook, type Column } from "@/lib/xlsx";

// Columns whose sign means better / worse: colored green / red. Weights,
// expense ratios, AUM etc. are positive by nature, so they stay neutral.
const SIGNED_HEADER =
  /(return|cagr|alpha|excess|change|gain|loss|xirr|performance|outperform|diff|vs\b|delta|growth)/i;

type Sort = { col: number; dir: 1 | -1 } | null;

/**
 * A markdown table from an answer, rendered as a real data table: numbers
 * right-aligned in tabular figures, return-like columns colored by sign,
 * click a header to sort, and download as CSV or Excel.
 */
export function DataTable({
  header,
  rows,
  fileName,
}: {
  header: string[];
  rows: string[][];
  /** Download file name without extension (defaults to the first heading). */
  fileName?: string;
}) {
  const [sort, setSort] = useState<Sort>(null);


  const numeric = useMemo(
    () =>
      header.map((_, c) => {
        const cells = rows.map((r) => r[c]).filter((v) => !isEmptyCell(v ?? ""));
        if (!cells.length) return false;
        const nums = cells.filter((v) => cellNumber(v) !== null).length;
        return nums / cells.length >= 0.6;
      }),
    [header, rows]
  );
  const signed = header.map((h, c) => numeric[c] && SIGNED_HEADER.test(h));

  const sorted = useMemo(() => {
    if (!sort) return rows;
    const { col, dir } = sort;
    const key = (r: string[]) => (numeric[col] ? cellNumber(r[col] ?? "") : plainCell(r[col] ?? ""));
    return [...rows].sort((a, b) => {
      const ka = key(a);
      const kb = key(b);
      // Blanks always last, whichever direction.
      if (ka === null || ka === "") return 1;
      if (kb === null || kb === "") return -1;
      if (typeof ka === "number" && typeof kb === "number") return (ka - kb) * dir;
      return String(ka).localeCompare(String(kb), undefined, { numeric: true }) * dir;
    });
  }, [rows, sort, numeric]);

  const toggleSort = (col: number) =>
    setSort((s) =>
      s?.col !== col
        ? { col, dir: numeric[col] ? -1 : 1 } // numbers: biggest first
        : s.dir === (numeric[col] ? -1 : 1)
          ? { col, dir: (s.dir * -1) as 1 | -1 }
          : null
    );

  const fileBase = fileName || `fund-analyst-${plainCell(header[0] || "table")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .slice(0, 40)}`;

  const downloadCsv = () => {
    const esc = (v: string) => (/[",\n]/.test(v) ? `"${v.replace(/"/g, '""')}"` : v);
    const lines = [header, ...sorted].map((r) => r.map((c) => esc(plainCell(c ?? ""))).join(","));
    const blob = new Blob(["﻿" + lines.join("\n")], { type: "text/csv;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${fileBase}.csv`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 10_000);
  };

  const downloadXlsx = () => {
    const columns: Column[] = header.map((h, c) => ({
      key: `c${c}`,
      label: plainCell(h),
      type: numeric[c] ? "number" : "text",
    }));
    downloadWorkbook({
      sheet: "Data",
      title: plainCell(header[0] || "Fund Analyst export"),
      meta: [["Exported", new Date().toLocaleString()]],
      columns,
      rows: sorted.map((r) =>
        Object.fromEntries(
          header.map((_, c) => [`c${c}`, numeric[c] ? cellNumber(r[c] ?? "") ?? "" : plainCell(r[c] ?? "")])
        )
      ),
      fileName: fileBase,
    });
  };

  return (
    <div className="dtable">
      {rows.length > 0 && (
        // Shown on hover, floating over the table's top-right corner.
        <div className="dtable-fab" role="group" aria-label="Download table">
          <button onClick={downloadCsv} title={`Download as CSV (${rows.length} rows)`}>
            CSV
          </button>
          <button onClick={downloadXlsx} title={`Download as Excel (${rows.length} rows)`}>
            XLS
          </button>

        </div>
      )}
      <div className="dtable-scroll">
        <table>
          <thead>
            <tr>
              {header.map((h, c) => {
                const active = sort?.col === c;
                return (
                  <th
                    key={c}
                    className={numeric[c] ? "num" : undefined}
                    aria-sort={active ? (sort!.dir === 1 ? "ascending" : "descending") : "none"}
                  >
                    <button onClick={() => toggleSort(c)} title="Sort">
                      {plainCell(h)}
                      <span className={`dtable-sort ${active ? "is-active" : ""}`} aria-hidden="true">
                        {active ? (sort!.dir === 1 ? "▲" : "▼") : "↕"}
                      </span>
                    </button>
                  </th>
                );
              })}
            </tr>
          </thead>
          <tbody>
            {sorted.map((r, i) => (
              <tr key={i}>
                {header.map((_, c) => {
                  const raw = r[c] ?? "";
                  const n = numeric[c] ? cellNumber(raw) : null;
                  const tone = signed[c] && n !== null ? (n > 0 ? "pos" : n < 0 ? "neg" : "") : "";
                  const text = plainCell(raw);
                  return (
                    <td key={c} className={[numeric[c] ? "num" : "", tone].filter(Boolean).join(" ") || undefined}>
                      {isBoldCell(raw) ? <strong>{text}</strong> : text}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
