import { useState } from "react";
import { ApiError, errorMessage } from "../../api/client";
import { useChangeDocument } from "../../api/hooks";
import type { DocType, DocumentDetail } from "../../api/types";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { Select } from "../../components/Field";
import { FormDialog } from "../../components/FormDialog";
import { useToast } from "../../components/toastContext";
import { sentence } from "../../lib/format";
import { typesFor } from "../../lib/labels";

type DialogProps = {
  document: DocumentDetail;
  onClose: () => void;
  /** The document is queued again, so nothing typed applies any more. */
  onDone: () => void;
};

export function ReprocessDialog({ document, onClose, onDone }: DialogProps) {
  const change = useChangeDocument(document.id, document.batch_id);
  const toast = useToast();
  return (
    <ConfirmDialog
      title="Process this document again?"
      confirmLabel="Process again"
      busy={change.isPending}
      error={change.error}
      onClose={onClose}
      onConfirm={() =>
        change.mutate(
          { action: "reprocess", body: { version: document.version } },
          {
            onSuccess: () => {
              toast("The document will be read again");
              onDone();
            },
          },
        )
      }
    >
      <p>
        DocuMatch reads the file from the start. <strong>All corrections are replaced</strong> by
        what is read this time.
        {document.status === "VERIFIED" && " The document will no longer be verified."}
      </p>
    </ConfirmDialog>
  );
}

export function ChangeTypeDialog({ document, onClose, onDone }: DialogProps) {
  const change = useChangeDocument(document.id, document.batch_id);
  const toast = useToast();
  const [type, setType] = useState<DocType | "">(
    document.doc_type === "UNKNOWN" ? "" : document.doc_type,
  );
  const [error, setError] = useState<string>();
  const submit = () => {
    if (!type || type === document.doc_type) {
      setError(type ? "The document has this type already. Choose another one." : "Choose a type.");
      return;
    }
    change.mutate(
      { action: "type", body: { version: document.version, doc_type: type } },
      {
        onSuccess: () => {
          toast("Type changed. The document will be read again");
          onDone();
        },
      },
    );
  };
  return (
    <FormDialog
      title="Change type"
      submitLabel="Change and read again"
      busy={change.isPending}
      error={change.error ? errorMessage(change.error) : null}
      onSubmit={submit}
      onClose={onClose}
    >
      <Select
        label="Document type"
        value={type}
        error={error}
        onChange={(event) => {
          setType(event.target.value as DocType);
          setError(undefined);
        }}
      >
        {!type && <option value="">Choose a type</option>}
        {typesFor(document.mime_type).map(([key, text]) => (
          <option key={key} value={key}>
            {text}
          </option>
        ))}
      </Select>
      <p>
        The file is read again as the new type. <strong>All corrections are replaced.</strong>
      </p>
    </FormDialog>
  );
}

type ManualDialogProps = Omit<DialogProps, "onDone"> & {
  /** The type that is known, or that was already chosen. */
  initialType: DocType;
  onDone: (detail: DocumentDetail) => void;
};

/** Starts an empty form for a document that could not be read. */
export function ManualDialog({ document, initialType, onClose, onDone }: ManualDialogProps) {
  const change = useChangeDocument(document.id, document.batch_id);
  const types = typesFor(document.mime_type);
  const [type, setType] = useState<DocType | "">(
    types.find(([key]) => key === initialType)?.[0] ?? "",
  );
  const [error, setError] = useState<string>();
  const submit = () => {
    if (!type) {
      setError("Choose a type.");
      return;
    }
    change.mutate(
      { action: "manual", body: { version: document.version, doc_type: type } },
      {
        onSuccess: onDone,
        onError: (refusal) => {
          const details = refusal instanceof ApiError ? refusal.details : [];
          const ofType = details.find(({ field }) => field === "doc_type");
          if (ofType) setError(sentence(ofType.issue));
        },
      },
    );
  };
  return (
    <FormDialog
      title="Enter the data by hand"
      submitLabel="Start entering"
      busy={change.isPending}
      error={change.error ? errorMessage(change.error) : null}
      onSubmit={submit}
      onClose={onClose}
    >
      <Select
        label="Document type"
        value={type}
        error={error}
        onChange={(event) => {
          setType(event.target.value as DocType);
          setError(undefined);
        }}
      >
        {!type && <option value="">Choose a type</option>}
        {types.map(([key, text]) => (
          <option key={key} value={key}>
            {text}
          </option>
        ))}
      </Select>
      <p>
        You get an empty form for this type and copy the values from the document.
        {document.job && " DocuMatch will not try to read it again by itself."}
      </p>
    </FormDialog>
  );
}
