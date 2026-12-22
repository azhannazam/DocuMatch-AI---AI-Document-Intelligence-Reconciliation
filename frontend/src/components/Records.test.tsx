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

  it("shows nothing of the AI when it read nothing", () => {
    show();
    expect(screen.queryByText("AI reading")).not.toBeInTheDocument();
  });
});
