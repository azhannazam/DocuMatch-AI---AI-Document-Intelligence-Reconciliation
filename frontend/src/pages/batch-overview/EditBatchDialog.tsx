import { zodResolver } from "@hookform/resolvers/zod";
import { useState } from "react";
import { useForm } from "react-hook-form";
import type { z } from "zod";
import { useUpdateBatch } from "../../api/hooks";
import type { Batch } from "../../api/types";
import { FormDialog } from "../../components/FormDialog";
import { Input } from "../../components/Field";
import { useToast } from "../../components/toastContext";
import { applyServerError } from "../../lib/forms";
import { editBatchSchema } from "../batches/batchSchema";
import { DateOrderSelect } from "../batches/DateOrderSelect";

type EditBatchForm = z.input<typeof editBatchSchema>;

export function EditBatchDialog({ batch, onClose }: { batch: Batch; onClose: () => void }) {
  const update = useUpdateBatch(batch.id);
  const toast = useToast();
  const [formError, setFormError] = useState<string | null>(null);
  const { register, handleSubmit, setError, formState } = useForm<
    EditBatchForm,
    unknown,
    z.output<typeof editBatchSchema>
  >({
    resolver: zodResolver(editBatchSchema),
    defaultValues: {
      name: batch.name,
      period_start: batch.period_start ?? "",
      period_end: batch.period_end ?? "",
      date_order: batch.date_order ?? "",
    },
  });
  const { errors, isSubmitting } = formState;

  const submit = handleSubmit(async (values) => {
    setFormError(null);
    try {
      await update.mutateAsync(values);
      toast("Batch saved");
      onClose();
    } catch (error) {
      setFormError(
        applyServerError(error, setError, ["name", "period_start", "period_end", "date_order"]),
      );
    }
  });

  return (
    <FormDialog
      title="Edit batch"
      submitLabel="Save changes"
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
        hint="Day first reads it as 3 April, month first as 4 March. A change applies to files that are read from now on."
        error={errors.date_order?.message}
        {...register("date_order")}
      />
    </FormDialog>
  );
}
