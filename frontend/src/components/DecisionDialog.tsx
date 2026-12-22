import { useEffect, useRef, useState, type ReactNode } from "react";
import { errorMessage } from "../api/client";
import { isConflict } from "../api/review";
import { Button } from "./Button";
import { Dialog, DialogActions } from "./Dialog";
import { ErrorBanner } from "./ErrorBanner";
import { TextArea } from "./Field";

export const NOTE_MAX = 2000;

type DecisionDialogProps = {
  title: string;
  confirmLabel: string;
  danger?: boolean;
  /** "Note" or "Justification". */
  noteLabel?: string;
  noteRequired: boolean;
  noteHint?: string;
  /** False for decisions that take no note. */
  withNote?: boolean;
  busy: boolean;
  error: unknown;
  onConfirm: (note: string) => void;
  onClose: () => void;
  /** What the decision means. */
  children: ReactNode;
};

/**
 * Confirms a decision with a note. Waits for the server. When someone else decided first (404, 409),
 * it says so and offers only to close, because the page behind it now shows the latest state.
 */
export function DecisionDialog(props: DecisionDialogProps) {
  const { title, confirmLabel, danger, noteLabel = "Note", noteRequired, noteHint } = props;
  const { busy, error, onConfirm, onClose, children, withNote = true } = props;
  const [note, setNote] = useState("");
  const [problem, setProblem] = useState<string>();
  const sent = useRef(false);
  const noteRef = useRef<HTMLTextAreaElement>(null);
  useEffect(() => {
    if (!busy) sent.current = false;
  }, [busy]);
  // When the server asks for a justification, the field for it gets the focus.
  const wasRequired = useRef(noteRequired);
  useEffect(() => {
    if (noteRequired && !wasRequired.current) noteRef.current?.focus();
    wasRequired.current = noteRequired;
  }, [noteRequired]);
  const conflict = isConflict(error);

  const confirm = () => {
    const text = note.trim();
    if (noteRequired && !text) {
      setProblem(`Write a short ${noteLabel.toLowerCase()}. It is kept with the decision.`);
      return;
    }
    if (text.length > NOTE_MAX) {
      setProblem(`Use at most ${NOTE_MAX.toLocaleString("en-GB")} characters.`);
      return;
    }
    if (sent.current) return;
    sent.current = true;
    onConfirm(text);
  };

  return (
    <Dialog title={title} onClose={onClose} busy={busy}>
      <form
        noValidate
        className="flex flex-col gap-3 wrap-anywhere"
        onSubmit={(event) => {
          event.preventDefault();
          if (!conflict) confirm();
        }}
      >
        {conflict ? (
          <>
            <ErrorBanner message={errorMessage(error)} />
            <p>Someone else may have decided first. The page now shows the latest state.</p>
          </>
        ) : (
          <>
            {children}
            {withNote && (
              <TextArea
                ref={noteRef}
                label={noteRequired ? noteLabel : `${noteLabel} (optional)`}
                value={note}
                maxLength={NOTE_MAX}
                required={noteRequired}
                hint={noteHint}
                error={problem}
                onChange={(event) => {
                  setNote(event.target.value);
                  setProblem(undefined);
                }}
              />
            )}
            {error ? <ErrorBanner message={errorMessage(error)} /> : null}
          </>
        )}
        <DialogActions>
          <Button onClick={onClose} disabled={busy}>
            {conflict ? "Close" : "Cancel"}
          </Button>
          {!conflict && (
            <Button type="submit" variant={danger ? "danger" : "primary"} busy={busy}>
              {confirmLabel}
            </Button>
          )}
        </DialogActions>
      </form>
    </Dialog>
  );
}
