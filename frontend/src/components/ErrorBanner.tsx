import { CircleAlert } from "lucide-react";
import { Button } from "./Button";

export function ErrorBanner({ message, onRetry }: { message: string; onRetry?: () => void }) {
  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-2 rounded-md border-l-4 border-bad bg-bad-soft px-3 py-2.5">
      <div className="flex min-w-0 flex-1 basis-60 gap-2.5">
        <CircleAlert aria-hidden className="mt-0.5 size-4.5 shrink-0 text-bad" />
        <p role="alert" className="min-w-0 wrap-anywhere">
          {message}
        </p>
      </div>
      {onRetry && <Button onClick={onRetry}>Try again</Button>}
    </div>
  );
}
