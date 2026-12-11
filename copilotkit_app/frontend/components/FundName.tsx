/**
 * Fund names with their scheme code where the name alone is ambiguous.
 *
 * The SIF data source names every share class of a fund the same (Direct /
 * Regular, Growth / IDCW all read "qsif Hybrid Long-Short Fund"), so SIF
 * funds show their code beside the name to tell them apart. Mutual-fund
 * names already carry the plan and option. Stopgap: once the SIF server
 * names its variants, `needsCode` can return false and this disappears.
 */
export function needsCode(code: string | number | null | undefined): boolean {
  return /^SIF-/i.test(String(code ?? ""));
}

/** Plain-text label, for titles, tooltips, chart legends and exports. */
export function fundLabel(name: string | null | undefined, code: string | number): string {
  const n = name ?? String(code);
  return needsCode(code) ? `${n} · ${code}` : n;
}

/** The name, with the code as a quiet tag after it when needed. */
export function FundName({ name, code }: { name: string | null | undefined; code: string | number }) {
  return (
    <>
      {name ?? String(code)}
      {needsCode(code) && name && <span className="fund-code">{code}</span>}
    </>
  );
}
