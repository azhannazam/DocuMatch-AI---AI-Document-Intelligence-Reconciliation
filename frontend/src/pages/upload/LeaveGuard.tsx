import { useEffect } from "react";
import { useBlocker } from "react-router";
import { ConfirmDialog } from "../../components/ConfirmDialog";

/** Asks before leaving while files are being sent, because leaving cancels them. */
export function LeaveGuard({ active }: { active: boolean }) {
  const blocker = useBlocker(
    // An ended session must always reach the login page.
    ({ nextLocation }) => active && nextLocation.pathname !== "/login",
  );

  useEffect(() => {
    if (!active) return;
    const warn = (event: BeforeUnloadEvent) => event.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [active]);

  if (blocker.state !== "blocked") return null;
  return (
    <ConfirmDialog
      title="Stop the upload?"
      confirmLabel="Stop and leave"
      busy={false}
      error={null}
      onConfirm={() => blocker.proceed()}
      onClose={() => blocker.reset()}
    >
      <p>Files that are not finished will not be stored.</p>
    </ConfirmDialog>
  );
}
