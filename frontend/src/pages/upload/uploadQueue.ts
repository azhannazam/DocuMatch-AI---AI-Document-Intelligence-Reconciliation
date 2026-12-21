import { errorMessage, uploadDocument } from "../../api/client";
import type { UploadDocType } from "../../api/types";

export type UploadItem = {
  id: number;
  file: File;
  docType: UploadDocType;
  /** `invalid` failed the check in the browser and is never sent. */
  state: "ready" | "queued" | "uploading" | "done" | "failed" | "invalid";
  /** 0 to 1. At 1 the server is still checking the file. */
  progress: number;
  message: string | null;
  /** The stored document, once the state is `done`. */
  documentId: number | null;
};

const MAX_PARALLEL = 2;
export const EXTENSIONS = [".pdf", ".png", ".jpg", ".jpeg", ".xlsx", ".csv"];

/**
 * Catches obvious mistakes early. The server checks the real content of every file.
 * Without a known limit, size is left to the server too.
 */
export function precheck(file: File, maxMb?: number): string | null {
  const name = file.name.toLowerCase();
  if (!EXTENSIONS.some((extension) => name.endsWith(extension))) {
    return "Allowed: PDF, PNG, JPG, XLSX, CSV.";
  }
  if (maxMb && file.size > maxMb * 1024 * 1024) return `The file is larger than ${maxMb} MB.`;
  return null;
}

/** Uploads files one request each, a few at a time. Lives outside React and is read as a store. */
export class UploadQueue {
  private items: readonly UploadItem[] = [];
  private readonly listeners = new Set<() => void>();
  private readonly running = new Map<number, AbortController>();
  private nextId = 1;
  private readonly batchId: number;
  private readonly onStored: () => void;

  constructor(batchId: number, onStored: () => void) {
    this.batchId = batchId;
    this.onStored = onStored;
  }

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };
  getItems = (): readonly UploadItem[] => this.items;

  add(files: Iterable<File>, maxMb?: number): void {
    const added = Array.from(files, (file): UploadItem => {
      const problem = precheck(file, maxMb);
      return {
        id: this.nextId++,
        file,
        docType: "AUTO",
        state: problem ? "invalid" : "ready",
        progress: 0,
        message: problem,
        documentId: null,
      };
    });
    this.set([...this.items, ...added]);
  }

  remove(id: number): void {
    this.set(this.items.filter((item) => item.id !== id));
  }

  setDocType(id: number, docType: UploadDocType): void {
    this.patch(id, { docType });
  }

  start(): void {
    this.enqueue("ready");
  }

  retryFailed(): void {
    this.enqueue("failed");
  }

  /** Cancels everything that is running or waiting. */
  stop(): void {
    this.set(this.items.filter((item) => item.state !== "queued"));
    for (const abort of this.running.values()) abort.abort();
  }

  private enqueue(from: "ready" | "failed"): void {
    this.set(
      this.items.map((item) =>
        item.state === from ? { ...item, state: "queued", progress: 0, message: null } : item,
      ),
    );
    this.pump();
  }

  private pump(): void {
    while (this.running.size < MAX_PARALLEL) {
      const next = this.items.find((item) => item.state === "queued");
      if (!next) return;
      void this.upload(next);
    }
  }

  private async upload({ id, file, docType }: UploadItem): Promise<void> {
    const abort = new AbortController();
    this.running.set(id, abort);
    this.patch(id, { state: "uploading" });
    try {
      const { accepted, rejected } = await uploadDocument({
        batchId: this.batchId,
        file,
        docType,
        signal: abort.signal,
        onProgress: (progress) => this.patch(id, { progress }),
      });
      if (accepted[0]) {
        this.patch(id, { state: "done", progress: 1, documentId: accepted[0].document_id });
        this.onStored();
      } else {
        const message = rejected[0]?.message ?? "The server gave no result for this file.";
        this.patch(id, { state: "failed", message });
      }
    } catch (error) {
      this.patch(id, { state: "failed", message: errorMessage(error) });
    } finally {
      this.running.delete(id);
      this.pump();
    }
  }

  private patch(id: number, change: Partial<UploadItem>): void {
    this.set(this.items.map((item) => (item.id === id ? { ...item, ...change } : item)));
  }

  private set(items: readonly UploadItem[]): void {
    this.items = items;
    for (const listener of this.listeners) listener();
  }
}
