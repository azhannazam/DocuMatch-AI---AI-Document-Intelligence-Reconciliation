import { useEffect, useRef, type RefObject } from "react";
import { useIsDesktop } from "./useMediaQuery";
import { useShortcuts, useShortcutsEnabled } from "./useShortcuts";

/*
 * Keys for reviewing a list: J and K move between items, A and R press the item's Approve and
 * Reject. Items carry `data-review-item`; the element that takes the focus `data-review-focus`, and
 * buttons `data-shortcut="a"` or `"r"`.
 */

const items = (root: HTMLElement | null) => [
  ...(root?.querySelectorAll<HTMLElement>("[data-review-item]") ?? []),
];

const focusItem = (item: HTMLElement | undefined) => {
  const target = item?.querySelector<HTMLElement>("[data-review-focus]") ?? item;
  target?.focus();
  target?.scrollIntoView({ block: "nearest" });
};

/**
 * Returns whether the keys work here, to show the hint. Without buttons in the items, `onKey` gets
 * the pressed letter and the focused item's `data-review-item` value.
 */
export function useReviewKeys(
  root: RefObject<HTMLElement | null>,
  enabled = true,
  onKey?: (key: "a" | "r", item: string | null) => void,
): boolean {
  const [on] = useShortcutsEnabled();
  // Phones rarely have a keyboard.
  const active = useIsDesktop() && on && enabled;
  let actions: Record<string, () => void> = {};
  if (active) {
    const current = () => {
      const list = items(root.current);
      return { list, index: list.findIndex((item) => item.contains(document.activeElement)) };
    };
    const move = (step: number) => () => {
      const { list, index } = current();
      focusItem(list[index < 0 ? 0 : Math.max(0, Math.min(list.length - 1, index + step))]);
    };
    const press = (key: "a" | "r") => () => {
      const { list, index } = current();
      const item = list[index];
      if (onKey) onKey(key, item?.dataset.reviewItem ?? null);
      else item?.querySelector<HTMLButtonElement>(`[data-shortcut="${key}"]`)?.click();
    };
    actions = { j: move(1), k: move(-1), a: press("a"), r: press("r") };
  }
  useShortcuts(actions);
  return active;
}

/**
 * After a decision the decided item leaves the list, and with it the button that had the focus.
 * Call `remember` before; the focus then goes to the item that took its place.
 */
export function useFocusAfterRemoval(root: RefObject<HTMLElement | null>, ids: unknown[]) {
  const pending = useRef<number | null>(null);
  const key = ids.join(",");
  useEffect(() => {
    const index = pending.current;
    if (index === null) return;
    const focused = document.activeElement;
    if (focused && focused !== document.body && root.current?.contains(focused)) return;
    if (focused && focused !== document.body) return;
    pending.current = null;
    const list = items(root.current);
    if (list.length > 0) focusItem(list[Math.min(index, list.length - 1)]);
    else root.current?.focus();
  }, [key, root]);
  return (element: HTMLElement | null) => {
    const list = items(root.current);
    pending.current = Math.max(
      0,
      list.findIndex((item) => item.contains(element)),
    );
  };
}
