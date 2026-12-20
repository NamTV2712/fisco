import React, { useMemo, useState } from "react";
import {
  useReactTable,
  getCoreRowModel,
  getSortedRowModel,
  getFilteredRowModel,
  flexRender,
  type ColumnDef,
  type SortingState,
} from "@tanstack/react-table";
import { ArrowUpDown, ArrowUp, ArrowDown, Search } from "lucide-react";
import { cn } from "@/lib/utils";

interface FinancialTableProps<T> {
  data: T[];
  columns: ColumnDef<T, any>[];
  caption?: string;
  searchable?: boolean;
  searchPlaceholder?: string;
  emptyMessage?: string;
  className?: string;
}

export function FinancialTable<T>({
  data,
  columns,
  caption,
  searchable = false,
  searchPlaceholder = "Filter rows…",
  emptyMessage = "No matching rows.",
  className,
}: FinancialTableProps<T>) {
  const [sorting, setSorting] = useState<SortingState>([]);
  const [globalFilter, setGlobalFilter] = useState("");

  const table = useReactTable({
    data: useMemo(() => data, [data]),
    columns: useMemo(() => columns, [columns]),
    state: { sorting, globalFilter },
    onSortingChange: setSorting,
    onGlobalFilterChange: setGlobalFilter,
    getCoreRowModel: getCoreRowModel(),
    getSortedRowModel: getSortedRowModel(),
    getFilteredRowModel: getFilteredRowModel(),
  });

  return (
    <div className={cn("flex flex-col gap-2.5", className)}>
      {searchable && (
        <div className="relative max-w-sm">
          <Search className="w-4 h-4 text-[var(--ink-muted)] absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
          <input
            type="search"
            value={globalFilter ?? ""}
            onChange={(e) => setGlobalFilter(e.target.value)}
            placeholder={searchPlaceholder}
            aria-label={searchPlaceholder}
            className="w-full h-9 pl-9 pr-3 rounded-[8px] border border-[var(--border-strong)] bg-[var(--bg-surface)] text-sm text-[var(--ink-primary)] placeholder:text-[var(--ink-muted)] focus:outline-none focus:border-[var(--border-focus)]"
          />
        </div>
      )}
      <div className="w-full overflow-x-auto rounded-[8px] border border-[var(--border-default)] bg-[var(--bg-surface)]">
        <table className="w-full border-collapse text-left text-[13.5px]">
          {caption && (
            <caption className="px-4 py-2.5 text-left text-xs font-semibold text-[var(--ink-muted)] bg-[var(--bg-subtle)] border-b border-[var(--border-default)]">
              {caption}
            </caption>
          )}
          <thead>
            {table.getHeaderGroups().map((hg) => (
              <tr key={hg.id} className="bg-[var(--bg-subtle)] border-b border-[var(--border-strong)]">
                {hg.headers.map((header) => {
                  const meta = header.column.columnDef.meta as { align?: "right" | "left" } | undefined;
                  const canSort = header.column.getCanSort();
                  const sorted = header.column.getIsSorted();
                  return (
                    <th
                      key={header.id}
                      scope="col"
                      className={cn(
                        "sticky top-0 z-10 px-3.5 py-2.5 text-[11px] font-semibold uppercase tracking-wider text-[var(--ink-secondary)] whitespace-nowrap bg-[var(--bg-subtle)]",
                        meta?.align === "right" && "text-right",
                      )}
                    >
                      {canSort ? (
                        <button
                          type="button"
                          onClick={header.column.getToggleSortingHandler()}
                          className={cn(
                            "inline-flex items-center gap-1.5 hover:text-[var(--ink-primary)] cursor-pointer bg-transparent border-0 p-0 font-semibold uppercase tracking-wider text-[11px]",
                            meta?.align === "right" && "flex-row-reverse",
                          )}
                        >
                          {flexRender(header.column.columnDef.header, header.getContext())}
                          {sorted === "asc" ? (
                            <ArrowUp className="w-3.5 h-3.5 text-[var(--brand-accent)]" />
                          ) : sorted === "desc" ? (
                            <ArrowDown className="w-3.5 h-3.5 text-[var(--brand-accent)]" />
                          ) : (
                            <ArrowUpDown className="w-3 h-3 opacity-45" />
                          )}
                        </button>
                      ) : (
                        flexRender(header.column.columnDef.header, header.getContext())
                      )}
                    </th>
                  );
                })}
              </tr>
            ))}
          </thead>
          <tbody>
            {table.getRowModel().rows.length === 0 ? (
              <tr>
                <td colSpan={columns.length} className="px-4 py-8 text-center text-sm text-[var(--ink-muted)]">
                  {emptyMessage}
                </td>
              </tr>
            ) : (
              table.getRowModel().rows.map((row) => (
                <tr
                  key={row.id}
                  className="border-b border-[var(--border-default)] last:border-b-0 hover:bg-[var(--bg-hover)] transition-colors duration-100"
                >
                  {row.getVisibleCells().map((cell) => {
                    const meta = cell.column.columnDef.meta as { align?: "right" | "left"; mono?: boolean } | undefined;
                    return (
                      <td
                        key={cell.id}
                        className={cn(
                          "px-3.5 py-2.5 align-middle",
                          meta?.align === "right" && "text-right tabular-nums whitespace-nowrap",
                          meta?.mono && "font-mono-code text-xs",
                        )}
                      >
                        {flexRender(cell.column.columnDef.cell, cell.getContext())}
                      </td>
                    );
                  })}
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}
