import { useQueryClient } from "@tanstack/react-query";
import { Navigate, Outlet, useLocation } from "react-router";
import { errorMessage } from "../api/client";
import { keys, useMe, type SessionEnd } from "../api/hooks";
import { loginPath } from "../lib/redirect";
import { ErrorBanner } from "./ErrorBanner";
import { Loading } from "./Loading";
import { UserContext } from "./userContext";

/** Lets signed-in users through and sends everyone else to the login page. */
export function RequireAuth() {
  const me = useMe();
  const location = useLocation();
  const client = useQueryClient();

  if (me.isPending) return <Loading />;
  if (me.data === undefined) {
    return (
      <main className="mx-auto max-w-lg px-4 py-16">
        <ErrorBanner message={errorMessage(me.error)} onRetry={() => void me.refetch()} />
      </main>
    );
  }
  if (me.data === null) {
    // After logging out, the next person should not land on the last person's page.
    const loggedOut = client.getQueryData<SessionEnd>(keys.sessionEnd) === "logout";
    return <Navigate to={loggedOut ? "/login" : loginPath(location)} replace />;
  }
  return (
    <UserContext value={me.data}>
      <Outlet />
    </UserContext>
  );
}
