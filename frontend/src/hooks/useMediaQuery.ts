import { useSyncExternalStore } from "react";

export function useMediaQuery(query: string): boolean {
  return useSyncExternalStore(
    (onChange) => {
      const list = window.matchMedia(query);
      list.addEventListener("change", onChange);
      return () => list.removeEventListener("change", onChange);
    },
    () => window.matchMedia(query).matches,
  );
}

/** Below this width there is a bottom tab bar, and tables become cards. */
export const useIsPhone = () => !useMediaQuery("(width >= 48rem)");
export const useIsDesktop = () => useMediaQuery("(width >= 64rem)");
