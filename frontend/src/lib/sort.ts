import { useState } from "react";

// Tables open "problems first" (the "attention" sorter). Clicking a column header sorts by that column;
// clicking it again reverses the order. "Problems first" brings the attention order back.
type Key = string | number;
type SortValue = Key | Key[];
export type Sorters<T> = Record<string, (row: T) => SortValue> & { attention: (row: T) => SortValue };

const cmp = (a: SortValue, b: SortValue): number =>
  Array.isArray(a) && Array.isArray(b)
    ? a.reduce<number>((r, x, i) => r || cmp(x, b[i]), 0)
    : a < b ? -1 : a > b ? 1 : 0;

export const lc = (v: unknown) => String(v ?? "").toLowerCase();

export function useSort<T>(sorters: Sorters<T>) {
  const [state, setState] = useState<{ key: string; dir: 1 | -1 }>({ key: "attention", dir: 1 });
  return {
    key: state.key,
    dir: state.dir,
    sort: (rows: T[]) => [...rows].sort((a, b) => cmp(sorters[state.key](a), sorters[state.key](b)) * state.dir),
    by: (key: string) => setState(s => ({ key, dir: s.key === key ? (s.dir === 1 ? -1 : 1) : 1 })),
    problemsFirst: () => setState({ key: "attention", dir: 1 }),
    ariaSort: (key: string): "ascending" | "descending" | undefined =>
      state.key === key ? (state.dir === 1 ? "ascending" : "descending") : undefined,
  };
}
