import { render, screen } from "@testing-library/react";
import { expect, it } from "vitest";
import { ConfidenceBadge, confidenceLevel, confidencePercent } from "./ConfidenceBadge";

it("uses red below 0.6, amber below 0.8 and green from 0.8", () => {
  expect([0.59, 0.6, 0.799, 0.8].map(confidenceLevel)).toEqual(["low", "fair", "fair", "high"]);
  expect(confidencePercent(0.799)).toBe(79);
  expect(confidencePercent(0.8)).toBe(80);
});

it("always shows the number and says the level in words", () => {
  render(<ConfidenceBadge value={0.55} subject="Confidence of Total" />);
  expect(screen.getByText("55%")).toHaveTextContent("Confidence of Total: 55%, low");
});

it("shows nothing misleading without a value", () => {
  const { container, rerender } = render(<ConfidenceBadge value={null} />);
  expect(container).toBeEmptyDOMElement();
  rerender(<ConfidenceBadge value={null} empty="–" />);
  expect(screen.getByText("Confidence: not measured")).toBeInTheDocument();
});
