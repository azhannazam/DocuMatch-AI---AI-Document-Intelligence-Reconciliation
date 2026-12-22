import { useId, type ComponentProps, type ReactNode } from "react";
import { cx } from "./cx";

type FieldProps = { label: string; error?: string; hint?: ReactNode; className?: string };

// 1rem on touch devices: iOS zooms the page when a smaller field gets focus.
export const control =
  "min-h-9 w-full min-w-0 rounded-md border bg-surface px-3 text-ink placeholder:text-muted disabled:bg-sunken disabled:text-muted max-md:min-h-11 max-md:text-[1rem] pointer-coarse:min-h-11 pointer-coarse:text-[1rem]";

function fieldProps(id: string, { error, hint }: Pick<FieldProps, "error" | "hint">) {
  return {
    id,
    "aria-describedby": cx(hint ? `${id}-hint` : null, error ? `${id}-error` : null) || undefined,
    "aria-invalid": error ? true : undefined,
    className: cx(control, error ? "border-bad" : "border-line-strong"),
  };
}

function Frame(props: FieldProps & { id: string; children: ReactNode }) {
  const { id, label, error, hint, className, children } = props;
  return (
    <div className={cx("flex min-w-0 flex-col gap-1", className)}>
      <label htmlFor={id} className="font-medium">
        {label}
      </label>
      {children}
      {hint && (
        <p id={`${id}-hint`} className="text-sm text-muted">
          {hint}
        </p>
      )}
      {error && (
        <p id={`${id}-error`} className="text-sm text-bad">
          {error}
        </p>
      )}
    </div>
  );
}

export function Input(props: FieldProps & Omit<ComponentProps<"input">, "id">) {
  const { label, error, hint, className, ...rest } = props;
  const id = useId();
  return (
    <Frame {...{ id, label, error, hint, className }}>
      <input {...rest} {...fieldProps(id, { error, hint })} />
    </Frame>
  );
}

export function Select(props: FieldProps & Omit<ComponentProps<"select">, "id">) {
  const { label, error, hint, className, children, ...rest } = props;
  const id = useId();
  return (
    <Frame {...{ id, label, error, hint, className }}>
      <select {...rest} {...fieldProps(id, { error, hint })}>
        {children}
      </select>
    </Frame>
  );
}

export function TextArea(props: FieldProps & Omit<ComponentProps<"textarea">, "id">) {
  const { label, error, hint, className, ...rest } = props;
  const id = useId();
  const shared = fieldProps(id, { error, hint });
  return (
    <Frame {...{ id, label, error, hint, className }}>
      <textarea rows={3} {...rest} {...shared} className={cx(shared.className, "py-2")} />
    </Frame>
  );
}
