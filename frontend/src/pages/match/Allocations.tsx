import { Input } from "../../components/Field";
import { Money } from "../../components/Money";
import { fromMinor } from "../../lib/money";
import type { Plan } from "./allocation";

type AllocationsProps = {
  plan: Plan;
  currency: string;
  readOnly: boolean;
  onChange: (key: string, text: string) => void;
};

/** How much of each payment goes to each invoice. Filled in; a person can lower the amounts. */
export function Allocations({ plan, currency, readOnly, onChange }: AllocationsProps) {
  const single = plan.rows.length === 1;
  return (
    <div className="flex flex-col gap-3">
      <div className="grid gap-3 sm:grid-cols-2">
        {plan.rows.map((row) => (
          <Input
            key={row.key}
            label={single ? "Amount to match" : `Amount for ${row.label}`}
            inputMode="decimal"
            autoComplete="off"
            value={row.text}
            readOnly={readOnly}
            error={row.error ?? undefined}
            hint={`At most ${fromMinor(row.max)} ${currency}`}
            onChange={(event) => onChange(row.key, event.target.value)}
          />
        ))}
      </div>
      <p className="flex flex-wrap justify-between gap-x-4 font-semibold ledger-rule">
        Matched in total
        <Money value={fromMinor(plan.total)} currency={currency} />
      </p>
      {plan.problem && (
        <p role="alert" className="rounded-md bg-bad-soft px-3 py-2 text-bad">
          {plan.problem}
        </p>
      )}
      {plan.note && <p className="text-muted">{plan.note}</p>}
    </div>
  );
}
