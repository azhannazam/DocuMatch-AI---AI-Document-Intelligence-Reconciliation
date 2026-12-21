import { useEffect, type ReactNode } from "react";
import { useBlocker } from "react-router";
import { ConfirmDialog } from "./ConfirmDialog";

type LeaveGuardProps = {
  active: boolean;
  title: string;
  confirmLabel: string;
  children: ReactNode;
};

/** Asks before leaving a page while that would lose something. `children` says what. */
export function LeaveGuard({ active, title, confirmLabel, children }: LeaveGuardProps) {
  const blocker = useBlocker(
    // An ended session must always reach the login page.
    ({ currentLocation, nextLocation }) =>
      active &&
      nextLocation.pathname !== currentLocation.pathname &&
      nextLocation.pathname !== "/login",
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
      title={title}
      confirmLabel={confirmLabel}
      busy={false}
      error={null}
      onConfirm={() => blocker.proceed()}
      onClose={() => blocker.reset()}
    >
      <p>{children}</p>
    </ConfirmDialog>
  );
}
