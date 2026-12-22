import { useLayoutEffect, useRef } from "react";

/**
 * Publishes the height of a bar fixed at the bottom of the page as `--bottom-bar`, so the
 * stylesheet can keep messages and the end of the page clear of it however many buttons it holds.
 */
export function useBottomBar<T extends HTMLElement>() {
  const ref = useRef<T>(null);
  useLayoutEffect(() => {
    const bar = ref.current;
    if (!bar) return;
    const root = document.documentElement;
    const publish = () => root.style.setProperty("--bottom-bar", `${bar.offsetHeight}px`);
    publish();
    if (typeof ResizeObserver === "undefined") {
      return () => root.style.removeProperty("--bottom-bar");
    }
    const observer = new ResizeObserver(publish);
    observer.observe(bar);
    return () => {
      observer.disconnect();
      root.style.removeProperty("--bottom-bar");
    };
  }, []);
  return ref;
}
