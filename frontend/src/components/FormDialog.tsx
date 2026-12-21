import type { ReactNode } from "react";
import { Button } from "./Button";
import { Dialog, DialogActions } from "./Dialog";
import { ErrorBanner } from "./ErrorBanner";

type FormDialogProps = {
  title: string;
  submitLabel: string;
  busy: boolean;
  /** Problem that belongs to no single field. */
  error: string | null;
  onSubmit: () => void;
  onClose: () => void;
  children: ReactNode;
};

export function FormDialog(props: FormDialogProps) {
  const { title, submitLabel, busy, error, onSubmit, onClose, children } = props;
  return (
    <Dialog title={title} onClose={onClose} busy={busy}>
      <form
        noValidate
        className="flex flex-col gap-4"
        onSubmit={(event) => {
          event.preventDefault();
          onSubmit();
        }}
      >
        {error && <ErrorBanner message={error} />}
        {children}
        <DialogActions>
          <Button onClick={onClose} disabled={busy}>
            Cancel
          </Button>
          <Button type="submit" variant="primary" busy={busy}>
            {submitLabel}
          </Button>
        </DialogActions>
      </form>
    </Dialog>
  );
}
