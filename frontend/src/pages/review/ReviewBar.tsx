import { Button } from "../../components/Button";
import { ErrorBanner } from "../../components/ErrorBanner";
import { useBottomBar } from "../../lib/useBottomBar";

type ReviewBarProps = {
  problem: string | null;
  /** Why the document cannot be verified yet. */
  blocker: string | null;
  dirty: boolean;
  verified: boolean;
  hasFields: boolean;
  busy: "save" | "verify" | "other" | null;
  onSave: () => void;
  onVerify: () => void;
};

/** Stays in view at the bottom, above the tab bar on phones. */
export function ReviewBar(props: ReviewBarProps) {
  const { problem, blocker, dirty, verified, hasFields, busy, onSave, onVerify } = props;
  const ref = useBottomBar<HTMLDivElement>();
  if (verified && !hasFields) return null;
  const reason = verified ? (dirty ? "Saving returns this document to review." : null) : blocker;
  return (
    <div
      ref={ref}
      data-review-bar
      className="z-20 flex flex-col gap-2 border-t border-line bg-surface px-4 py-2.5 max-md:fixed max-md:inset-x-0 max-md:bottom-[calc(var(--tabbar)+var(--safe-bottom))] md:sticky md:bottom-0 md:-mx-8 md:px-8"
    >
      {problem && <ErrorBanner message={problem} />}
      <div className="flex flex-wrap items-center justify-end gap-x-4 gap-y-2">
        {reason && (
          <p
            id="review-reason"
            className="min-w-0 flex-1 basis-64 text-sm text-muted md:text-right"
          >
            {reason}
          </p>
        )}
        <div className="flex gap-2 max-md:w-full max-md:*:flex-1">
          {hasFields && (
            <Button
              variant={dirty ? "primary" : "secondary"}
              disabled={!dirty || busy !== null}
              busy={busy === "save"}
              onClick={onSave}
            >
              Save corrections
            </Button>
          )}
          {!verified && (
            <Button
              variant={dirty ? "secondary" : "primary"}
              disabled={blocker !== null || busy !== null}
              busy={busy === "verify"}
              aria-describedby={blocker ? "review-reason" : undefined}
              onClick={onVerify}
            >
              Mark verified
            </Button>
          )}
        </div>
      </div>
    </div>
  );
}
