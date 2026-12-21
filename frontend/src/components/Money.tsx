import type { Direction } from "../api/types";
import { formatAmount } from "../lib/format";

type MoneyProps = { value: string | null; currency?: string | null };

export function Money({ value, currency }: MoneyProps) {
  if (value === null) return <span className="text-muted">–</span>;
  return (
    <span className="whitespace-nowrap tabular-nums">
      {formatAmount(value)}
      {currency && <span className="text-sm text-muted"> {currency}</span>}
    </span>
  );
}

/** An amount with the sign of its direction. The words "Debit" and "Credit" belong next to it. */
export function DirectedMoney({
  value,
  direction,
  currency,
}: {
  value: string;
  direction: Direction;
  currency?: string;
}) {
  return (
    <span className="whitespace-nowrap">
      <span aria-hidden>{direction === "DEBIT" ? "−" : "+"}</span>
      <Money value={value} currency={currency} />
    </span>
  );
}
