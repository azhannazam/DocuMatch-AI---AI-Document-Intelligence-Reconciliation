import { useEffect, useRef, type ReactNode } from "react";
import { errorMessage } from "../api/client";
import { Button } from "./Button";
import { Dialog, DialogActions } from "./Dialog";
import { ErrorBanner } from "./ErrorBanner";

type ConfirmDialogProps = {
  title: string;
  confirmLabel: string;
  danger?: boolean;
  busy: boolean;
  error: unknown;
  onConfirm: () => void;
  onClose: () => void;
  children: ReactNode;
};

export function ConfirmDialog(props: ConfirmDialogProps) {
  const { title, confirmLabel, danger, busy, error, onConfirm, onClose, children } = props;
  // Stops a second click that arrives before `busy` has disabled the button.
  const sent = useRef(false);
  useEffect(() => {
    if (!busy) sent.current = false;
  }, [busy]);
  const confirm = () => {
    if (sent.current) return;
    sent.current = true;
    onConfirm();
  };
  return (
    <Dialog title={title} onClose={onClose} busy={busy}>
      <div className="flex flex-col gap-3 wrap-anywhere">
        {children}
        {error ? <ErrorBanner message={errorMessage(error)} /> : null}
      </div>
      <DialogActions>
        <Button onClick={onClose} disabled={busy}>
          Cancel
        </Button>
        <Button variant={danger ? "danger" : "primary"} onClick={confirm} busy={busy}>
          {confirmLabel}
        </Button>
      </DialogActions>
    </Dialog>
  );
}
