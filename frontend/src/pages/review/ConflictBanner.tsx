import { useEffect, useRef } from "react";
import type { DocumentDetail } from "../../api/types";
import { Button } from "../../components/Button";
import { fieldLabel } from "../../lib/labels";
import { areLinesDirty, conflicts, type Draft } from "./draft";

type ConflictBannerProps = {
  draft: Draft;
  latest: DocumentDetail;
  /** After a refused save, the explanation gets the focus. Never while the user is typing. */
  takeFocus: boolean;
  onKeep: () => void;
  onDiscard: () => void;
};

/** Someone else saved this document while the user was typing. Nothing typed is lost. */
export function ConflictBanner(props: ConflictBannerProps) {
  const { draft, latest, takeFocus, onKeep, onDiscard } = props;
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (takeFocus) ref.current?.focus();
  }, [takeFocus]);

  const both = conflicts(draft, latest);
  const readAgain = latest.fields.length === 0;
  return (
    <div
      ref={ref}
      role="alert"
      tabIndex={-1}
      className="flex scroll-mt-20 flex-col items-start gap-2 rounded-md border-l-4 border-warn-dot bg-warn-soft px-3.5 py-3"
    >
      <p className="font-semibold">Someone else changed this document</p>
      <p>
        {readAgain
          ? "It is being processed again, so your values cannot be saved. They are still shown here; note what you need, then load the latest version."
          : "Your values are still here, but they are not saved. Load the latest version, then check and save again."}
      </p>
      {both.length > 0 && (
        <ul className="flex flex-col gap-0.5">
          {both.map(({ name, typed, saved }) => (
            <li key={name} className="wrap-anywhere">
              <span className="font-medium">{fieldLabel(name).text}</span>: they saved “
              {saved || "empty"}”, you typed “{typed || "empty"}”
            </li>
          ))}
        </ul>
      )}
      {!readAgain && areLinesDirty(draft) && (
        <p>Your line items will replace all line items when you save.</p>
      )}
      <div className="flex flex-wrap gap-2">
        {!readAgain && (
          <Button variant="primary" onClick={onKeep} className="max-sm:whitespace-normal">
            Load the latest and keep my values
          </Button>
        )}
        <Button onClick={onDiscard}>{readAgain ? "Load the latest" : "Discard my values"}</Button>
      </div>
    </div>
  );
}
