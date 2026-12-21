import { expect, it } from "vitest";
import { boxStyle, nextZoom, scrollAfterZoom, scrollToBox } from "./viewport";

it("places a box by percentages, so it fits at every zoom", () => {
  expect(boxStyle([0.1, 0.25, 0.3, 0.3])).toEqual({
    left: "10%",
    top: "25%",
    width: "20%",
    height: "5%",
  });
});

const view = { width: 500, height: 500 };
const page = { width: 1000, height: 2000 };

it("scrolls a hidden box to the middle and leaves a visible one alone", () => {
  expect(scrollToBox([0.4, 0.5, 0.6, 0.52], page, view, { left: 0, top: 0 })).toEqual({
    left: 250,
    top: 770,
  });
  expect(scrollToBox([0.1, 0.1, 0.2, 0.2], page, view, { left: 0, top: 0 })).toBeNull();
});

it("never scrolls past the edges", () => {
  expect(scrollToBox([0.9, 0.98, 1, 1], page, view, { left: 0, top: 0 })).toEqual({
    left: 500,
    top: 1500,
  });
  expect(scrollToBox([0, 0, 0.1, 0.01], page, view, { left: 300, top: 900 })).toEqual({
    left: 0,
    top: 0,
  });
});

it("keeps the middle of the view in place when zooming", () => {
  expect(scrollAfterZoom({ left: 0, top: 100 }, view, 2)).toEqual({ left: 250, top: 450 });
  expect(scrollAfterZoom({ left: 0, top: 0 }, view, 0.5)).toEqual({ left: 0, top: 0 });
});

it("steps through the zoom levels and stops at the ends", () => {
  expect([nextZoom(1, 1), nextZoom(1, -1), nextZoom(4, 1), nextZoom(2, -1)]).toEqual([
    1.25, 1, 4, 1.5,
  ]);
});
