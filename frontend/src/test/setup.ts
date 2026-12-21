import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterEach, beforeEach, vi } from "vitest";
import { setViewport } from "./viewport";

// jsdom has the dialog element but not its modal methods.
if (!("showModal" in HTMLDialogElement.prototype)) {
  Object.assign(HTMLDialogElement.prototype, {
    showModal(this: HTMLDialogElement) {
      this.setAttribute("open", "");
      this.querySelector<HTMLElement>("input, select, button")?.focus();
    },
    close(this: HTMLDialogElement) {
      this.removeAttribute("open");
    },
  });
}
window.scrollTo = () => {};

beforeEach(() => setViewport(1440));
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});
