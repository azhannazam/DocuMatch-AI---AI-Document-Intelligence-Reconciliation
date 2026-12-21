import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { ConfirmDialog } from "./ConfirmDialog";

it("confirms once however fast the button is clicked, and again after a failure", () => {
  const onConfirm = vi.fn();
  const dialog = (busy: boolean, error: unknown = null) => (
    <ConfirmDialog
      title="Delete batch?"
      confirmLabel="Delete"
      busy={busy}
      error={error}
      onConfirm={onConfirm}
      onClose={() => {}}
    >
      Gone for good.
    </ConfirmDialog>
  );
  const { rerender } = render(dialog(false));
  const button = screen.getByRole("button", { name: "Delete" });
  fireEvent.click(button);
  fireEvent.click(button);
  expect(onConfirm).toHaveBeenCalledTimes(1);

  rerender(dialog(true));
  rerender(dialog(false, new Error("failed")));
  fireEvent.click(screen.getByRole("button", { name: "Delete" }));
  expect(onConfirm).toHaveBeenCalledTimes(2);
});
