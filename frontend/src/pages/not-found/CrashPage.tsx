import { useRouteError } from "react-router";
import { buttonClass } from "../../components/buttonStyles";

/** Shown when rendering fails. A full reload starts from a clean state. */
export function CrashPage() {
  const error = useRouteError();
  return (
    <main className="mx-auto flex max-w-lg flex-col items-start gap-4 px-4 py-16">
      <h1 className="text-xl font-semibold">This page stopped working</h1>
      <p>Your files and batches on the server are not affected. Reload to continue.</p>
      {error instanceof Error && <p className="text-sm break-all text-muted">{error.message}</p>}
      <a href="/batches" className={buttonClass("primary")}>
        Reload DocuMatch
      </a>
    </main>
  );
}
