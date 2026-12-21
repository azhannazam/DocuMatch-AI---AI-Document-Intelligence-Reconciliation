import type { Box } from "../../api/types";

/** CSS position of a box. Percentages of the page, so it fits at every zoom. */
export function boxStyle([left, top, right, bottom]: Box) {
  const percent = (value: number) => `${Math.round(value * 1e6) / 1e4}%`;
  return {
    left: percent(left),
    top: percent(top),
    width: percent(Math.max(0, right - left)),
    height: percent(Math.max(0, bottom - top)),
  };
}

export type Size = { width: number; height: number };
export type Position = { left: number; top: number };

const clamp = (value: number, max: number) => Math.min(Math.max(0, value), Math.max(0, max));

/** Where to scroll so that the box is in the middle, or null when all of it is visible already. */
export function scrollToBox(
  [left, top, right, bottom]: Box,
  content: Size,
  view: Size,
  current: Position,
): Position | null {
  const visible =
    left * content.width >= current.left &&
    right * content.width <= current.left + view.width &&
    top * content.height >= current.top &&
    bottom * content.height <= current.top + view.height;
  if (visible) return null;
  return {
    left: clamp(((left + right) / 2) * content.width - view.width / 2, content.width - view.width),
    top: clamp(
      ((top + bottom) / 2) * content.height - view.height / 2,
      content.height - view.height,
    ),
  };
}

/** Keeps the middle of the view in place when the content is scaled by `ratio`. */
export const scrollAfterZoom = (current: Position, view: Size, ratio: number): Position => ({
  left: Math.max(0, (current.left + view.width / 2) * ratio - view.width / 2),
  top: Math.max(0, (current.top + view.height / 2) * ratio - view.height / 2),
});

export const ZOOM_LEVELS = [1, 1.25, 1.5, 2, 3, 4] as const;

export function nextZoom(zoom: number, direction: 1 | -1): number {
  const index = ZOOM_LEVELS.findIndex((level) => level >= zoom);
  return ZOOM_LEVELS[index + direction] ?? zoom;
}
