import type { ReactNode } from "react";
import { Navigate } from "react-router";
import { errorMessage } from "../api/client";
import { useMe, useSetupStatus } from "../api/hooks";
import { ErrorBanner } from "./ErrorBanner";
import { Loading } from "./Loading";

type AuthGateProps = {
  page: "login" | "setup";
  /** Where a signed-in user goes instead. */
  signedInTo: string;
  children: ReactNode;
};

/** Shows the login or setup page only when it is the right one to show. */
export function AuthGate({ page, signedInTo, children }: AuthGateProps) {
  const me = useMe();
  const setup = useSetupStatus(me.data === null);

  if (me.data) return <Navigate to={signedInTo} replace />;

  const failed = me.isError ? me : setup.isError ? setup : null;
  if (failed && !setup.data) {
    return (
      <main className="mx-auto max-w-lg px-4 py-16">
        <ErrorBanner message={errorMessage(failed.error)} onRetry={() => void failed.refetch()} />
      </main>
    );
  }
  if (!setup.data) return <Loading />;
  const needed = setup.data.needs_setup ? "setup" : "login";
  if (needed !== page) return <Navigate to={`/${needed}`} replace />;
  return children;
}
