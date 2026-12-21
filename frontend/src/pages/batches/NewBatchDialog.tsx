import { zodResolver } from "@hookform/resolvers/zod";
import { useState } from "react";
import { useForm } from "react-hook-form";
import type { z } from "zod";
import { useCreateBatch } from "../../api/hooks";
import type { Batch } from "../../api/types";
import { Input } from "../../components/Field";
import { FormDialog } from "../../components/FormDialog";
import { applyServerError } from "../../lib/forms";
import { DateOrderSelect } from "./DateOrderSelect";
import { newBatchSchema } from "./batchSchema";

type NewBatchForm = z.input<typeof newBatchSchema>;
type NewBatchDialogProps = { onClose: () => void; onCreated: (batch: Batch) => void };

export function NewBatchDialog({ onClose, onCreated }: NewBatchDialogProps) {
  const create = useCreateBatch();
  const [formError, setFormError] = useState<string | null>(null);
  const { register, handleSubmit, setError, formState } = useForm<
    NewBatchForm,
    unknown,
    z.output<typeof newBatchSchema>
  >({
    resolver: zodResolver(newBatchSchema),
    defaultValues: { name: "", currency: "", period_start: "", period_end: "", date_order: "" },
  });
  const { errors, isSubmitting } = formState;

  const submit = handleSubmit(async (values) => {
    setFormError(null);
    try {
      const batch = await create.mutateAsync(values);
      onClose();
      onCreated(batch);
    } catch (error) {
      setFormError(
        applyServerError(error, setError, [
          "name",
          "currency",
          "period_start",
          "period_end",
          "date_order",
        ]),
      );
    }
  });

  return (
    <FormDialog
      title="New batch"
      submitLabel="Create batch"
      busy={isSubmitting}
      error={formError}
      onSubmit={() => void submit()}
      onClose={onClose}
    >
      <Input
        label="Batch name"
        autoComplete="off"
        error={errors.name?.message}
        {...register("name")}
      />
      <Input
        label="Currency"
        autoComplete="off"
        autoCapitalize="characters"
        spellCheck={false}
        maxLength={3}
        list="currency-codes"
        hint="Three-letter code such as EUR. It cannot be changed later."
        error={errors.currency?.message}
        {...register("currency")}
      />
      <datalist id="currency-codes">
        {["AUD", "CAD", "CHF", "EUR", "GBP", "INR", "JPY", "SGD", "USD"].map((code) => (
          <option key={code} value={code} />
        ))}
      </datalist>
      <div className="grid gap-4 sm:grid-cols-2">
        <Input
          label="Period start"
          type="date"
          error={errors.period_start?.message}
          {...register("period_start")}
        />
        <Input
          label="Period end"
          type="date"
          error={errors.period_end?.message}
          {...register("period_end")}
        />
      </div>
      <DateOrderSelect
        hint="Day first reads it as 3 April, month first as 4 March. If you are not sure, such dates are left for you to check."
        error={errors.date_order?.message}
        {...register("date_order")}
      />
    </FormDialog>
  );
}
