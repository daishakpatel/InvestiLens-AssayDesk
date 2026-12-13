import { useState } from "react";
import { useSearchParams } from "react-router-dom";

import { formatValue } from "../../charts/series";
import { useCitations } from "../../components/citations/CitationContext";
import { Badge } from "../../components/ui/Badge";
import { Button } from "../../components/ui/Button";
import { DataTable } from "../../components/ui/DataTable";
import type { Column } from "../../components/ui/DataTable";
import { Input } from "../../components/ui/Input";
import { Section } from "../../components/ui/Section";
import { Stat } from "../../components/ui/Stat";
import { AsyncContent, EmptyState } from "../../components/ui/States";
import { formatDate, formatPercent, formatUsd, toNumber } from "../../lib/format";
import { useDcf } from "../../lib/queries";
import type { DcfAssumptions, DcfGrid, DcfResponse } from "../../types";

type Key = keyof DcfAssumptions;

// The assumptions, with the ranges the API accepts (in percent), so an edit it would refuse
// never leaves the field.
const FIELDS: { key: Key; label: string; min: number; max: number }[] = [
  { key: "growth", label: "Revenue growth, years 1–5", min: -50, max: 100 },
  { key: "fcf_margin", label: "Free cash flow margin", min: -100, max: 100 },
  { key: "discount_rate", label: "Discount rate", min: 1, max: 50 },
  { key: "terminal_growth", label: "Terminal growth", min: -5, max: 10 },
];
const LABELS: Record<string, string> = {
  growth: "Growth",
  fcf_margin: "FCF margin",
  discount_rate: "Discount rate",
  terminal_growth: "Terminal growth",
  revenue: "Revenue (TTM)",
  free_cash_flow: "Free cash flow (TTM)",
  cash_and_equivalents: "Cash",
  short_term_investments: "Short-term investments",
  total_debt: "Debt",
  shares_outstanding: "Shares outstanding",
  price: "Price",
  revenue_cagr_3y: "Revenue 3-year CAGR",
};
const param = (key: Key) => `dcf_${key}`;
// How a sensitivity grid's two assumptions are named in its heading.
const GRID_NAMES: Record<string, string> = {
  discount_rate: "discount rate",
  terminal_growth: "terminal growth",
  growth: "revenue growth",
  fcf_margin: "free cash flow margin",
};

const pct = (ratio: string | null | undefined) => formatPercent(ratio ?? null, 1);
const money = (value: string | null | undefined): string => {
  const n = toNumber(value ?? null);
  return n === null ? "—" : formatValue(n, "money");
};
/** "12.5" (a percentage, as typed) → "0.125000" (the ratio the API takes); null if not a number.
 *  Only the user's own assumption is converted here; no financial figure is computed. */
function toRatio(text: string): string | null {
  const trimmed = text.trim().replace(/%$/, "");
  const n = Number(trimmed);
  return trimmed === "" || !Number.isFinite(n) ? null : (n / 100).toFixed(6);
}
const toPercentText = (ratio: string) => String(Number((Number(ratio) * 100).toFixed(2)));

function Field({
  field,
  value,
  fallback,
  note,
  check,
  onCommit,
}: {
  field: (typeof FIELDS)[number];
  value: string;
  fallback: string;
  note: string | undefined;
  check: (ratio: string) => string | null;
  onCommit: (ratio: string) => void;
}) {
  const [text, setText] = useState<string | null>(null); // null: show the committed value
  const [error, setError] = useState<string | null>(null);
  const id = `dcf-${field.key}`;
  const commit = () => {
    if (text === null) return;
    const ratio = toRatio(text);
    const percent = ratio === null ? Number.NaN : Number(ratio) * 100;
    const problem =
      ratio === null || !(percent >= field.min && percent <= field.max)
        ? `Enter a percentage from ${field.min}% to ${field.max}%.`
        : check(ratio);
    setError(problem);
    if (problem === null && ratio !== null) {
      onCommit(ratio);
      setText(null);
    }
  };
  return (
    <div className="min-w-0">
      <label htmlFor={id} className="text-label font-medium text-muted">
        {field.label}
      </label>
      <div className="relative mt-1.5">
        <Input
          id={id}
          inputMode="decimal"
          value={text ?? toPercentText(value)}
          aria-invalid={error !== null}
          aria-describedby={`${id}-help`}
          onChange={(e) => setText(e.target.value)}
          onBlur={commit}
          onKeyDown={(e) => {
            if (e.key === "Enter") commit();
          }}
          className="pr-8 tabular-nums"
        />
        <span
          aria-hidden
          className="pointer-events-none absolute right-3 top-1/2 -translate-y-1/2 text-sm text-subtle"
        >
          %
        </span>
      </div>
      <p id={`${id}-help`} className={`mt-1.5 text-caption ${error ? "text-negative" : "text-subtle"}`}>
        {error ?? `Default ${pct(fallback)}${note ? `: ${note}` : ""}`}
      </p>
    </div>
  );
}

/** A sensitivity table: value per share with two assumptions moved around the chosen case
 *  (the centre cell); values at or above the price are tinted. */
function Sensitivity({ grid, price }: { grid: DcfGrid; price: number | null }) {
  interface Row {
    label: string;
    cells: (string | null)[];
    centre: boolean;
  }
  const rows: Row[] = grid.row_values.map((r, i) => ({ label: pct(r), cells: grid.values[i] ?? [], centre: i === 2 }));
  const cell = (v: string | null, centre: boolean) => {
    const n = toNumber(v);
    if (n === null) return <span className="text-subtle">—</span>;
    const above = price !== null && n >= price;
    return <span className={`${centre ? "font-semibold text-text" : ""} ${above ? "text-positive" : ""}`}>{formatUsd(n)}</span>;
  };
  const columns: Column<Row>[] = [
    { key: "row", header: LABELS[grid.rows], render: (r) => r.label },
    ...grid.col_values.map(
      (c, j): Column<Row> => ({
        key: `c${j}`,
        header: pct(c),
        numeric: true,
        render: (r) => cell(r.cells[j] ?? null, r.centre && j === 2),
      }),
    ),
  ];
  return (
    <DataTable
      density="compact"
      label={`Value per share by ${LABELS[grid.rows]} and ${LABELS[grid.cols]}`}
      columns={columns}
      rows={rows}
      rowKey={(r) => r.label}
    />
  );
}

function inputText(i: DcfResponse["inputs"][number]): string {
  const n = toNumber(i.value);
  if (n === null) return "—";
  if (i.unit === "shares") return n.toLocaleString("en-US", { maximumFractionDigits: 0 });
  if (i.unit === "ratio") return pct(i.value);
  return i.name === "price" ? formatUsd(n) : money(i.value);
}

function Model({
  data,
  edited,
  onCommit,
  onReset,
}: {
  data: DcfResponse;
  edited: boolean;
  onCommit: (key: Key, ratio: string) => void;
  onReset: () => void;
}) {
  const { open } = useCitations();
  const a = data.assumptions;
  const d = data.defaults;
  if (!a || !d) return null;
  const price = toNumber(data.price ?? null);
  const upside = toNumber(data.upside ?? null);
  const check = (key: Key) => (ratio: string) => {
    const next = { ...a, [key]: ratio };
    return Number(next.discount_rate) > Number(next.terminal_growth)
      ? null
      : "The discount rate must be above terminal growth.";
  };
  const projection: Column<DcfResponse["projection"][number]>[] = [
    { key: "year", header: "Year", render: (y) => `Year ${y.year}` },
    { key: "revenue", header: "Revenue", numeric: true, render: (y) => money(y.revenue) },
    { key: "fcf", header: "Free cash flow", numeric: true, render: (y) => money(y.free_cash_flow) },
    { key: "pv", header: "Present value", numeric: true, render: (y) => money(y.present_value) },
  ];
  return (
    <div className="space-y-10 pt-4">
      <p className="max-w-3xl text-caption text-subtle">
        Five years of revenue growth at a fixed free cash flow margin, then a terminal value, discounted to today and
        divided by the shares outstanding. Starting figures: {data.basis}.
      </p>

      <div>
        <div className="grid gap-x-6 gap-y-5 sm:grid-cols-2 lg:grid-cols-4">
          {FIELDS.map((f) => (
            <Field
              key={f.key}
              field={f}
              value={a[f.key]}
              fallback={d[f.key]}
              note={data.default_notes[f.key]}
              check={check(f.key)}
              onCommit={(ratio) => onCommit(f.key, ratio)}
            />
          ))}
        </div>
        {edited && (
          <Button variant="ghost" size="sm" className="mt-3" onClick={onReset}>
            Reset to defaults
          </Button>
        )}
      </div>

      <div>
        <div className="grid grid-cols-2 gap-x-8 gap-y-5 sm:flex sm:flex-wrap sm:gap-x-12">
          <Stat label="Value per share" value={formatUsd(data.value_per_share)} />
          <Stat label={`Price, ${formatDate(data.price_date)}`} value={formatUsd(data.price)} />
          <Stat
            label={upside !== null && upside < 0 ? "Downside" : "Upside"}
            value={upside === null ? "—" : `${upside < 0 ? "−" : "+"}${pct(String(Math.abs(upside)))}`}
          />
          <Stat
            label="Growth the price implies"
            value={data.implied_growth ? `${pct(data.implied_growth)} a year` : "Not solvable"}
          />
        </div>
        <p className="mt-4 max-w-3xl text-caption text-subtle">
          {data.implied_growth
            ? `With the other assumptions as set, today's price is what the model gives for ${pct(data.implied_growth)} revenue growth a year for five years.`
            : "No growth rate from −50% to +100% a year gives today's price with the other assumptions as set (or the margin is zero or below)."}
        </p>
      </div>

      <div className="space-y-3">
        <DataTable
          density="compact"
          label="Projected free cash flow"
          columns={projection}
          rows={data.projection}
          rowKey={(y) => String(y.year)}
        />
        <p className="text-caption text-subtle">
          Terminal value {money(data.terminal_value)} (present value {money(data.terminal_present_value)}) ·
          Enterprise value {money(data.enterprise_value)} · Net cash {money(data.net_cash)} · Equity value{" "}
          {money(data.equity_value)}
        </p>
      </div>

      <div className="space-y-3">
        <p className="text-caption text-subtle">
          Value per share as two assumptions move around the ones set above (bold). Green: at or above today&apos;s
          price.
        </p>
        <div className="grid gap-8 xl:grid-cols-2">
          {data.sensitivity.map((g) => (
            <div key={`${g.rows}-${g.cols}`} className="min-w-0 space-y-2">
              <h3 className="text-label font-medium text-muted">
                {GRID_NAMES[g.rows]} (down) by {GRID_NAMES[g.cols]} (across)
              </h3>
              <Sensitivity grid={g} price={price} />
            </div>
          ))}
        </div>
      </div>

      <div className="space-y-2">
        <h3 className="text-label font-medium text-muted">Inputs from filings and prices</h3>
        <ul className="flex flex-wrap gap-x-6 gap-y-2 text-sm">
          {data.inputs.map((i) => (
            <li key={i.name}>
              <span className="text-muted">{LABELS[i.name] ?? i.name} </span>
              <button
                type="button"
                onClick={() => open(i.source_id)}
                className="tabular-nums underline decoration-border-strong underline-offset-2 hover:decoration-text pointer-coarse:inline-flex pointer-coarse:min-h-10 pointer-coarse:items-center"
                aria-label={`${LABELS[i.name] ?? i.name}: ${inputText(i)}. Open source`}
              >
                {inputText(i)}
              </button>
            </li>
          ))}
        </ul>
      </div>

      <p role="note" className="max-w-3xl text-caption text-subtle">
        {data.note}
      </p>
    </div>
  );
}

/** A deterministic DCF and reverse DCF (§37.6, ADR-0080). The assumptions live in the URL, so a
 *  scenario can be shared as a link; every figure is computed by the server. */
export function DcfModel({ ticker, className }: { ticker: string; className?: string }) {
  const [params, setParams] = useSearchParams();
  const chosen: Partial<DcfAssumptions> = {};
  for (const f of FIELDS) {
    const v = params.get(param(f.key));
    if (v !== null) chosen[f.key] = v;
  }
  const dcf = useDcf(ticker, chosen);
  const update = (change: (next: URLSearchParams) => void) => {
    setParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        change(next);
        return next;
      },
      { replace: true, preventScrollReset: true },
    );
  };
  return (
    <div id="dcf" className={className}>
      <Section title="DCF model" actions={<Badge>Computed from filed figures</Badge>}>
        <div
          aria-busy={dcf.isPlaceholderData}
          className={`transition-opacity ${dcf.isPlaceholderData ? "opacity-60" : ""}`}
        >
          <AsyncContent query={dcf}>
            {(data) =>
              data.applicable ? (
                <Model
                  data={data}
                  edited={Object.keys(chosen).length > 0}
                  onCommit={(key, ratio) => {
                    update((next) => {
                      next.set(param(key), ratio);
                    });
                  }}
                  onReset={() => {
                    update((next) => {
                      for (const f of FIELDS) next.delete(param(f.key));
                    });
                  }}
                />
              ) : (
                <EmptyState message={data.reason ?? "No DCF can be built for this company."} />
              )
            }
          </AsyncContent>
        </div>
      </Section>
    </div>
  );
}
