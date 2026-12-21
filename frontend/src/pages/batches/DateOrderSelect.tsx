import type { ComponentProps } from "react";
import { Select } from "../../components/Field";

/** Decides what 03/04/2026 means. Without an answer, such dates go to review. */
export function DateOrderSelect(props: Omit<ComponentProps<typeof Select>, "label" | "children">) {
  return (
    <Select label="How are dates like 03/04/2026 written?" {...props}>
      <option value="">Ask me each time</option>
      <option value="DMY">Day first</option>
      <option value="MDY">Month first</option>
    </Select>
  );
}
