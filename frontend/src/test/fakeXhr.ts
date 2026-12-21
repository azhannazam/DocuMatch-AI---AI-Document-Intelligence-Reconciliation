import { vi } from "vitest";

type XhrReply = { status: number; body: unknown } | "network-error";
export type UploadCall = {
  url: string;
  file: File;
  docType: string;
  headers: Record<string, string>;
};

/** Replaces XMLHttpRequest. Each upload waits until the test answers it. */
export function fakeXhr() {
  const calls: (UploadCall & {
    aborted: boolean;
    progress: (loaded: number, total: number) => void;
    reply: (reply: XhrReply) => void;
  })[] = [];

  class FakeXhr extends EventTarget {
    upload = new EventTarget();
    status = 0;
    responseText = "";
    private url = "";
    private headers: Record<string, string> = {};
    private call: (typeof calls)[number] | undefined;

    open(_method: string, url: string) {
      this.url = url;
    }
    setRequestHeader(name: string, value: string) {
      this.headers[name] = value;
    }
    getResponseHeader() {
      return null;
    }
    abort() {
      if (this.call) this.call.aborted = true;
      this.dispatchEvent(new Event("abort"));
    }
    send(form: FormData) {
      this.call = {
        url: this.url,
        headers: this.headers,
        file: form.get("files") as File,
        docType: form.get("doc_type") as string,
        aborted: false,
        progress: (loaded, total) =>
          this.upload.dispatchEvent(
            new ProgressEvent("progress", { lengthComputable: true, loaded, total }),
          ),
        reply: (reply) => {
          if (reply === "network-error") {
            this.dispatchEvent(new Event("error"));
            return;
          }
          this.status = reply.status;
          this.responseText = JSON.stringify(reply.body);
          this.dispatchEvent(new Event("load"));
        },
      };
      calls.push(this.call);
    }
  }
  vi.stubGlobal("XMLHttpRequest", FakeXhr);
  return calls;
}

export const accepted = (filename: string) => ({
  status: 202,
  body: {
    accepted: [{ document_id: 1, filename, status: "UPLOADED", job_id: null }],
    rejected: [],
  },
});
