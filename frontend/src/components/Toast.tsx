import { CircleAlert, CircleCheck, X } from "lucide-react";
import { useCallback, useRef, useState, type ReactNode } from "react";
import { ToastContext, type ShowToast, type ToastKind } from "./toastContext";

type ToastItem = { id: number; kind: ToastKind; message: string };

export function ToastProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<ToastItem[]>([]);
  const nextId = useRef(1);

  const dismiss = useCallback((id: number) => {
    setToasts((current) => current.filter((toast) => toast.id !== id));
  }, []);

  const show = useCallback<ShowToast>(
    (message, kind = "success") => {
      const id = nextId.current++;
      setToasts((current) => [...current.slice(-2), { id, kind, message }]);
      setTimeout(() => dismiss(id), kind === "error" ? 12_000 : 6_000);
    },
    [dismiss],
  );

  return (
    <ToastContext value={show}>
      {children}
      {/* On phones at the top, under the header: buttons at the bottom of a page stay free. */}
      <div
        aria-live="polite"
        className="pointer-events-none fixed inset-x-4 bottom-[calc(var(--tabbar)+var(--safe-bottom)+var(--toast-gap))] z-50 flex flex-col items-center gap-2 max-md:top-[calc(env(safe-area-inset-top,0px)+3.75rem)] max-md:bottom-auto md:right-6 md:left-auto md:items-end"
      >
        {toasts.map(({ id, kind, message }) => {
          const Icon = kind === "error" ? CircleAlert : CircleCheck;
          return (
            <div
              key={id}
              className="pointer-events-auto flex w-full max-w-sm items-center gap-2.5 rounded-md bg-ink py-1 pl-3.5 text-white shadow-float"
            >
              <Icon aria-hidden className="size-4.5 shrink-0" />
              <p className="min-w-0 flex-1 py-1.5 wrap-anywhere">{message}</p>
              <button
                type="button"
                aria-label="Dismiss message"
                onClick={() => dismiss(id)}
                className="inline-flex size-11 shrink-0 items-center justify-center rounded-md hover:bg-white/15 focus-visible:-outline-offset-4 focus-visible:outline-white"
              >
                <X aria-hidden className="size-4" />
              </button>
            </div>
          );
        })}
      </div>
    </ToastContext>
  );
}
