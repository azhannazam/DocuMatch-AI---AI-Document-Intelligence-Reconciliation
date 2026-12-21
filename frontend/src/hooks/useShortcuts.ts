import { useEffect, useSyncExternalStore } from "react";

const SETTING = "documatch.shortcuts";
const listeners = new Set<() => void>();

const read = () => localStorage.getItem(SETTING) !== "off";

/**
 * Whether single-key shortcuts work in this browser. People who use speech input need to be able to
 * turn them off (WCAG 2.1.4).
 */
export function useShortcutsEnabled(): [boolean, (enabled: boolean) => void] {
  const enabled = useSyncExternalStore((listener) => {
    listeners.add(listener);
    return () => listeners.delete(listener);
  }, read);
  const setEnabled = (value: boolean) => {
    if (value) localStorage.removeItem(SETTING);
    else localStorage.setItem(SETTING, "off");
    for (const listener of listeners) listener();
  };
  return [enabled, setEnabled];
}

const isTyping = (target: EventTarget | null) =>
  target instanceof HTMLElement &&
  (target.isContentEditable || target.matches("input, textarea, select"));

/** Runs an action when its letter is pressed outside of fields and dialogs. */
export function useShortcuts(actions: Record<string, (() => void) | undefined>): void {
  const [enabled] = useShortcutsEnabled();
  useEffect(() => {
    if (!enabled) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.ctrlKey || event.metaKey || event.altKey || event.shiftKey) return;
      if (event.repeat) return;
      if (isTyping(event.target) || document.querySelector("dialog[open]")) return;
      const action = actions[event.key.toLowerCase()];
      if (!action) return;
      event.preventDefault();
      action();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [enabled, actions]);
}
