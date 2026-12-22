import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { describe, expect, it } from "vitest";
import { makeTransactionRow } from "../test/server";
import { PaymentCard } from "./Records";

const show = (payment = makeTransactionRow()) =>
  render(
    <MemoryRouter>
      <dl>
        <PaymentCard payment={payment} />
      </dl>
    </MemoryRouter>,
  );

describe("PaymentCard", () => {
  it("shows what the AI read in the description, marked as AI", () => {
    show(makeTransactionRow({ ai_hint: { counterparty: "Kedai Lima", references: ["88213"] } }));
    expect(screen.getByText("AI reading")).toBeInTheDocument();
    expect(screen.getByText("Read by AI:")).toBeInTheDocument();
    expect(screen.getByText(/Kedai Lima · 88213/)).toBeInTheDocument();
  });

  it("keeps the AI tag whole beside a long reading, which wraps on its own", () => {
    const references = ["88213", "CARD-PAYMENT-REFERENCE-0001"];
    show(makeTransactionRow({ ai_hint: { counterparty: "Kedai Lima", references } }));
    // Its own element, so a narrow phone wraps the text and never squeezes the tag.
    const reading = screen.getByText(`Kedai Lima · ${references.join(" · ")}`);
    expect(reading).toHaveClass("min-w-0");
    expect(screen.getByTitle("Read by AI")).toHaveClass("shrink-0");
  });

  it("shows nothing of the AI when it read nothing", () => {
    show();
    expect(screen.queryByText("AI reading")).not.toBeInTheDocument();
  });
});
