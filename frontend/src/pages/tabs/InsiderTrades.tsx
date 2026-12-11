import { formatValue } from "../../charts/series";
import { Badge } from "../../components/ui/Badge";
import { DataTable } from "../../components/ui/DataTable";
import type { Column } from "../../components/ui/DataTable";
import { Section } from "../../components/ui/Section";
import { AsyncContent, EmptyState } from "../../components/ui/States";
import { formatDate, formatUsd, toNumber } from "../../lib/format";
import { useInsiders } from "../../lib/queries";
import type { InsiderActivity, InsiderTransaction } from "../../types";

// SEC transaction codes, in words. Anything else is shown as its code.
const CODES: Record<string, string> = {
  P: "Buy",
  S: "Sale",
  A: "Grant",
  F: "Tax withholding",
  G: "Gift",
  M: "Option exercise",
  C: "Conversion",
  J: "Other",
};

const money = (value: string | null | undefined): string => {
  const n = toNumber(value ?? null);
  return n === null ? "—" : formatValue(n, "money");
};
const count = (value: string | null | undefined): string => {
  const n = toNumber(value ?? null);
  return n === null ? "—" : n.toLocaleString("en-US", { maximumFractionDigits: 2 });
};

/** One sentence on the 12 months to the newest trade: what insiders sold and bought on the open
 *  market, and how much of the selling was pre-arranged. */
function summary(data: InsiderActivity): string {
  const { sales, purchases } = data;
  const sold =
    sales.count === 0
      ? "no open-market sales"
      : `${sales.insiders} ${sales.insiders === 1 ? "insider" : "insiders"} sold ${count(sales.shares)} shares for ${money(sales.value)} in ${sales.count} open-market ${sales.count === 1 ? "sale" : "sales"}, ${money(sales.planned_value)} of it under a Rule 10b5-1 plan`;
  const bought =
    purchases.count === 0
      ? "no open-market purchases"
      : `${purchases.count} open-market ${purchases.count === 1 ? "purchase" : "purchases"} for ${money(purchases.value)}`;
  return `In the 12 months to ${formatDate(data.window_end)}: ${sold}; ${bought}.`;
}

const columns: Column<InsiderTransaction>[] = [
  { key: "date", header: "Date", render: (t) => formatDate(t.transaction_date) },
  {
    key: "who",
    header: "Insider",
    render: (t) => (
      <span className="flex flex-col">
        <span>{t.insider_name}</span>
        {t.role && <span className="text-caption text-subtle">{t.role}</span>}
      </span>
    ),
  },
  {
    key: "type",
    header: "Type",
    render: (t) => (
      <span className="flex flex-col">
        <span>
          {CODES[t.code ?? ""] ?? t.code ?? "—"}
          {t.ownership === "I" && <span className="text-subtle"> · indirect</span>}
        </span>
        {t.is_10b5_1 && <Badge>10b5-1 plan</Badge>}
      </span>
    ),
  },
  { key: "shares", header: "Shares", numeric: true, render: (t) => count(t.shares) },
  {
    key: "price",
    header: "Price",
    numeric: true,
    render: (t) => (toNumber(t.price ?? null) ? formatUsd(t.price) : "—"),
  },
  { key: "value", header: "Value", numeric: true, render: (t) => money(t.value) },
  {
    key: "filing",
    header: "Filing",
    render: (t) =>
      t.source_url?.startsWith("https://www.sec.gov/") ? (
        <a
          href={t.source_url}
          target="_blank"
          rel="noopener noreferrer"
          className="text-primary underline underline-offset-2"
          aria-label={`Form 4 filed ${formatDate(t.filing_date)} by ${t.insider_name}, on EDGAR`}
        >
          Form 4
        </a>
      ) : (
        "—"
      ),
  },
];

const rowKey = (t: InsiderTransaction): string =>
  [t.accession_number, t.transaction_date, t.code, t.shares, t.price].join("|");

/** Insider trades from Form 4 filings (§10.15, ADR-0079): data only, with the required note that
 *  sales may be pre-scheduled. Totals come from the server; nothing is recomputed here. */
export function InsiderTrades({ ticker }: { ticker: string }) {
  const insiders = useInsiders(ticker);
  return (
    <Section title="Insider trades" actions={<Badge>From Form 4 filings</Badge>}>
      <div className="space-y-4 pt-4">
        <AsyncContent query={insiders}>
          {(data) => (
            <>
              {data.transactions.length === 0 ? (
                <EmptyState message={`No Form 4 filings have been read for ${data.ticker} yet.`} />
              ) : (
                <>
                  <p className="max-w-3xl text-sm">{summary(data)}</p>
                  <DataTable
                    density="compact"
                    label={`${data.ticker} insider transactions`}
                    columns={columns}
                    rows={data.transactions}
                    rowKey={rowKey}
                  />
                </>
              )}
              <p role="note" className="max-w-3xl text-caption text-subtle">
                {data.note} Buys and sales count open-market trades only; grants, tax withholding and gifts are
                listed but not totalled.
                {data.amendments_skipped > 0 &&
                  ` ${data.amendments_skipped} amended Form 4 (4/A) ${data.amendments_skipped === 1 ? "is" : "are"} not read.`}
              </p>
            </>
          )}
        </AsyncContent>
      </div>
    </Section>
  );
}
