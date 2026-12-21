import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { expect, it } from "vitest";
import { accepted, fakeXhr } from "../../test/fakeXhr";
import { renderApp } from "../../test/renderApp";
import { failure, fakeServer, makeBatchDetail, makeUser, pageOf } from "../../test/server";

const file = (name: string) => new File(["content"], name);
const row = (name: string) => within(screen.getByText(name).closest("li")!);

const open = async (change: Parameters<typeof fakeServer>[0] = {}) => {
  const uploads = fakeXhr();
  const server = fakeServer({
    "GET /auth/me": { body: makeUser("reviewer") },
    "GET /batches/7": { body: makeBatchDetail() },
    "GET /batches/7/documents": { body: pageOf([]) },
    ...change,
  });
  const view = renderApp("/batches/7/upload");
  await screen.findByRole("heading", { level: 1, name: "Upload" });
  return { uploads, server, ...view };
};

it("sends each file with its own type, two at a time", async () => {
  const { uploads, user } = await open();
  await user.upload(screen.getByLabelText("Choose files"), [
    file("a.pdf"),
    file("b.csv"),
    file("c.png"),
  ]);
  await user.selectOptions(screen.getByLabelText("Document type for b.csv"), "Bank statement");
  await user.click(screen.getByRole("button", { name: "Upload 3 files" }));

  expect(uploads.map((upload) => [upload.file.name, upload.docType])).toEqual([
    ["a.pdf", "AUTO"],
    ["b.csv", "BANK_STATEMENT"],
  ]);
  expect(uploads[0]?.url).toBe("/api/v1/batches/7/documents");
  expect(uploads[0]?.headers["X-Requested-With"]).toBe("documatch");
  expect(row("c.png").getByText("Waiting")).toBeInTheDocument();

  act(() => uploads[0]?.progress(40, 100));
  expect(row("a.pdf").getByText("40%")).toBeInTheDocument();

  act(() => uploads[0]?.reply(accepted("a.pdf")));
  expect(await row("a.pdf").findByText("Uploaded")).toBeInTheDocument();
  await waitFor(() => expect(uploads).toHaveLength(3));
});

it("shows the server's reason for each failure and retries only the failed files", async () => {
  const { uploads, user } = await open();
  await user.upload(screen.getByLabelText("Choose files"), [file("good.pdf"), file("twin.pdf")]);
  await user.click(screen.getByRole("button", { name: "Upload 2 files" }));
  act(() => {
    uploads[0]?.reply(accepted("good.pdf"));
    uploads[1]?.reply(failure(409, "DUPLICATE_UPLOAD", "Already in this batch.") as never);
  });

  expect(await row("twin.pdf").findByText("Already in this batch.")).toBeInTheDocument();
  expect(row("good.pdf").getByText("Uploaded")).toBeInTheDocument();
  expect(screen.getByText("1 of 2 files stored, 1 failed.")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "View documents" })).toBeInTheDocument();

  await user.selectOptions(screen.getByLabelText("Document type for twin.pdf"), "Receipt");
  await user.click(screen.getByRole("button", { name: "Retry failed" }));
  expect(uploads).toHaveLength(3);
  expect(uploads[2]).toMatchObject({ docType: "RECEIPT", file: { name: "twin.pdf" } });
  act(() => uploads[2]?.reply(accepted("twin.pdf")));
  expect(await row("twin.pdf").findByText("Uploaded")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Retry failed" })).not.toBeInTheDocument();
});

it("explains a dropped connection", async () => {
  const { uploads, user } = await open();
  await user.upload(screen.getByLabelText("Choose files"), file("a.pdf"));
  await user.click(screen.getByRole("button", { name: "Upload 1 file" }));
  act(() => uploads[0]?.reply("network-error"));
  expect(await row("a.pdf").findByText(/cannot reach its server/)).toBeInTheDocument();
});

it("does not send files that cannot be accepted", async () => {
  const health = { status: "ok", db: "ok", ollama: "ok", max_upload_mb: 40 };
  const { uploads, user } = await open({ "GET /health": { body: health } });
  expect(await screen.findByText(/up to 40 MB each/)).toBeInTheDocument();
  const big = file("big.pdf");
  Object.defineProperty(big, "size", { value: 40 * 1024 * 1024 + 1 });
  fireEvent.drop(screen.getByTestId("drop-zone"), {
    dataTransfer: { files: [file("notes.docx"), big, file("ok.PDF")] },
  });
  expect(row("notes.docx").getByText("Allowed: PDF, PNG, JPG, XLSX, CSV.")).toBeInTheDocument();
  expect(row("big.pdf").getByText("The file is larger than 40 MB.")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Upload 1 file" }));
  expect(uploads.map((upload) => upload.file.name)).toEqual(["ok.PDF"]);
});

it("asks before leaving during an upload and cancels it when confirmed", async () => {
  const { uploads, user, address } = await open();
  await user.upload(screen.getByLabelText("Choose files"), file("a.pdf"));
  await user.click(screen.getByRole("button", { name: "Upload 1 file" }));

  const main = within(screen.getByRole("navigation", { name: "Main" }));
  await user.click(main.getByRole("link", { name: "Documents" }));
  await user.click(await screen.findByRole("button", { name: "Cancel" }));
  expect(address()).toBe("/batches/7/upload");
  expect(uploads[0]?.aborted).toBe(false);

  await user.click(main.getByRole("link", { name: "Documents" }));
  await user.click(await screen.findByRole("button", { name: "Stop and leave" }));
  await waitFor(() => expect(address()).toBe("/batches/7/documents"));
  expect(uploads[0]?.aborted).toBe(true);
});

it("offers no upload in a closed batch", async () => {
  await open({ "GET /batches/7": { body: makeBatchDetail({ status: "CLOSED" }) } });
  expect(screen.getByText(/This batch is closed/)).toBeInTheDocument();
  expect(screen.queryByLabelText("Choose files")).not.toBeInTheDocument();
});
