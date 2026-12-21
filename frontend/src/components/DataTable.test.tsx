import { render, screen, within } from "@testing-library/react";
import { expect, it } from "vitest";
import { setViewport } from "../test/viewport";
import { DataTable, type Column } from "./DataTable";

type Row = { id: number; name: string; amount: number };
const columns: Column<Row>[] = [
  { header: "Name", card: "title", cell: (row) => row.name },
  { header: "Amount", align: "right", cell: (row) => row.amount },
];
const rows = [
  { id: 1, name: "Alpha", amount: 10 },
  { id: 2, name: "Beta", amount: 20 },
];
const table = (
  <DataTable
    caption="Things"
    columns={columns}
    rows={rows}
    rowKey={(row) => row.id}
    actions={(row) => <button>Delete {row.name}</button>}
  />
);

it("is a named table with column headers on wide screens", () => {
  render(table);
  expect(screen.getByRole("table", { name: "Things" })).toBeInTheDocument();
  expect(screen.getByRole("columnheader", { name: "Amount" })).toBeInTheDocument();
  const beta = screen.getByRole("row", { name: /Beta/ });
  expect(within(beta).getByRole("cell", { name: "20" })).toBeInTheDocument();
  expect(within(beta).getByRole("button", { name: "Delete Beta" })).toBeInTheDocument();
});

it("is a list of cards with labelled values on phones", () => {
  setViewport(390);
  render(table);
  expect(screen.queryByRole("table")).not.toBeInTheDocument();
  const cards = within(screen.getByRole("list", { name: "Things" })).getAllByRole("listitem");
  expect(cards).toHaveLength(2);
  const beta = within(cards[1]!);
  expect(beta.getByText("Beta")).toBeInTheDocument();
  expect(beta.getByText("Amount").nextElementSibling).toHaveTextContent("20");
  expect(beta.getByRole("button", { name: "Delete Beta" })).toBeInTheDocument();
});
