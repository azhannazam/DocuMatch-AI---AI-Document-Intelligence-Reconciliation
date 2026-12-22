import type { QueryClient } from "@tanstack/react-query";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { FakeEventSource } from "../test/fakeEventSource";
import { makeBatchDetail } from "../test/server";
import { keys } from "./hooks";
import { connectLiveUpdates } from "./live";
import { createQueryClient } from "./queryClient";

let client: QueryClient;
let close: () => void;
let reloaded: string[];

beforeEach(() => {
  vi.useFakeTimers();
  client = createQueryClient();
  reloaded = [];
  vi.spyOn(client, "invalidateQueries").mockImplementation((filters) => {
    reloaded.push(JSON.stringify(filters?.queryKey) + (filters?.exact ? " only" : ""));
    return Promise.resolve();
  });
  close = connectLiveUpdates(client, 7);
});
afterEach(() => close());

const source = () => FakeEventSource.active[0]!;
const setRunning = (running: number) =>
  client.setQueryData(
    keys.batch(7),
    makeBatchDetail({ documents: { total: 3, by_type: {}, by_status: { QUEUED: running } } }),
  );
const connected = async () => {
  source().open();
  await vi.advanceTimersByTimeAsync(1500);
  reloaded = [];
};

it("turns many changes into one reload a second", async () => {
  await connected();
  for (let id = 1; id <= 200; id += 1) {
    source().change({ document_id: id, status: "OCR_RUNNING", progress: 0.1 });
  }
  await vi.advanceTimersByTimeAsync(100);
  const lists = () => reloaded.filter((key) => key === '["documents",7]').length;
  expect(lists()).toBe(1);
  expect(reloaded).toContain('["document",200] only');
  source().change({ document_id: 1, status: "OCR_RUNNING", progress: 0.2 });
  await vi.advanceTimersByTimeAsync(500);
  expect(lists()).toBe(1);
  await vi.advanceTimersByTimeAsync(600);
  expect(lists()).toBe(2);
});

it("reloads extracted data only when a document is finished", async () => {
  await connected();
  source().change({ document_id: 5, status: "EXTRACTING", progress: 0.5 });
  await vi.advanceTimersByTimeAsync(1100);
  expect(reloaded).not.toContain('["data",7]');
  source().change({ document_id: 5, status: "EXTRACTED", progress: 1 });
  await vi.advanceTimersByTimeAsync(1100);
  expect(reloaded).toContain('["data",7]');
  expect(reloaded).toContain('["document",5]');
});

it("polls only while disconnected and work is running, and reloads after reconnecting", async () => {
  await connected();
  setRunning(1);
  await vi.advanceTimersByTimeAsync(7000);
  expect(reloaded).toEqual([]);

  source().drop();
  await vi.advanceTimersByTimeAsync(3200);
  expect(reloaded).toContain('["document"]');

  setRunning(0);
  await vi.advanceTimersByTimeAsync(3200);
  reloaded = [];
  await vi.advanceTimersByTimeAsync(7000);
  expect(reloaded).toEqual([]);

  source().open();
  await vi.advanceTimersByTimeAsync(100);
  expect(reloaded).toContain('["document"]');
});

it("connects again by itself after an error response", async () => {
  await connected();
  source().drop({ final: true });
  expect(FakeEventSource.active).toHaveLength(0);
  await vi.advanceTimersByTimeAsync(5000);
  expect(FakeEventSource.active).toHaveLength(1);
});

it("stops completely when closed", async () => {
  setRunning(1);
  source().drop({ final: true });
  close();
  await vi.advanceTimersByTimeAsync(20_000);
  expect(FakeEventSource.active).toHaveLength(0);
  expect(reloaded).toEqual([]);
});

const send = (data: Record<string, unknown>) =>
  source().dispatchEvent(new MessageEvent("change", { data: JSON.stringify(data) }));

it("reloads only the exports when an export changes", async () => {
  await connected();
  send({ document_id: null, kind: "export", export_id: 41 });
  await vi.advanceTimersByTimeAsync(1100);
  expect(reloaded).toEqual(['["exports",7]']);
});

it("reloads the evaluation when a run changes", async () => {
  await connected();
  send({ document_id: null, type: "evaluation" });
  await vi.advanceTimersByTimeAsync(1100);
  expect(reloaded).toEqual(['["evaluation"]']);
});

it("also reloads the exports when the whole batch changed", async () => {
  await connected();
  send({ document_id: null });
  await vi.advanceTimersByTimeAsync(1100);
  expect(reloaded).toContain('["exports",7]');
});
