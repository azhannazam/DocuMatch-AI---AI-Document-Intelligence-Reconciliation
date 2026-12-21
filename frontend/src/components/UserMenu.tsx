import { ChevronDown, LogOut, UserRound } from "lucide-react";
import { errorMessage } from "../api/client";
import { useLogout } from "../api/hooks";
import { roles } from "../lib/labels";
import { useToast } from "./toastContext";
import { usePopover } from "./usePopover";
import { useUser } from "./userContext";

export function UserMenu() {
  const user = useUser();
  const logout = useLogout();
  const toast = useToast();
  const { open, setOpen, rootRef, triggerRef, panelId } = usePopover();

  return (
    <div ref={rootRef} className="relative">
      <button
        ref={triggerRef}
        type="button"
        aria-label={`Account: ${user.display_name}`}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={panelId}
        onClick={() => setOpen(!open)}
        className="flex min-h-9 items-center justify-center gap-2 rounded-md px-2 hover:bg-sunken max-md:size-11 pointer-coarse:min-h-11"
      >
        <UserRound aria-hidden className="size-5 text-muted" />
        <span className="max-w-40 truncate max-md:hidden">{user.display_name}</span>
        <ChevronDown aria-hidden className="size-4 text-muted max-md:hidden" />
      </button>
      {open && (
        <div className="absolute top-full right-0 z-40 mt-1 w-60 rounded-lg border border-line bg-surface shadow-float">
          <div className="border-b border-line px-3.5 py-2.5">
            <p className="font-semibold wrap-anywhere">{user.display_name}</p>
            <p className="text-sm wrap-anywhere text-muted">
              {user.username} · {roles[user.role].text}
            </p>
          </div>
          <div id={panelId} role="menu" aria-label="Account" className="p-1">
            <button
              type="button"
              role="menuitem"
              // Menus move focus to their first item when opened.
              ref={(element) => element?.focus()}
              disabled={logout.isPending}
              onClick={() =>
                logout.mutate(undefined, {
                  onError: (error) => toast(errorMessage(error), "error"),
                })
              }
              className="flex min-h-10 w-full items-center gap-2.5 rounded-md px-2.5 text-left hover:bg-sunken max-md:min-h-11"
            >
              <LogOut aria-hidden className="size-4 text-muted" />
              Log out
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
