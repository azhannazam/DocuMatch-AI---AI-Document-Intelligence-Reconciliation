import type { ErrorDetail, UploadDocType, UploadResult } from "./types";

export const API_BASE = "/api/v1";
const CSRF_HEADERS = { "X-Requested-With": "documatch" };

/** Codes that exist only in the browser, for failures that carry no error envelope. */
export const NETWORK_ERROR = "NETWORK_ERROR";
export const UNEXPECTED_RESPONSE = "UNEXPECTED_RESPONSE";

const UNREACHABLE_MESSAGE =
  "DocuMatch cannot reach its server. Check that it is running on the host computer, then try again.";

type ApiErrorInit = {
  status: number;
  code: string;
  message: string;
  details?: ErrorDetail[];
  requestId?: string;
  retryAfter?: number;
};

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly details: ErrorDetail[];
  readonly requestId: string | undefined;
  /** Seconds to wait, from the Retry-After header. */
  readonly retryAfter: number | undefined;

  constructor(init: ApiErrorInit) {
    super(init.message);
    this.name = "ApiError";
    this.status = init.status;
    this.code = init.code;
    this.details = init.details ?? [];
    this.requestId = init.requestId;
    this.retryAfter = init.retryAfter;
  }
}

function networkError(): ApiError {
  return new ApiError({ status: 0, code: NETWORK_ERROR, message: UNREACHABLE_MESSAGE });
}

export function errorMessage(error: unknown): string {
  return error instanceof ApiError ? error.message : "Something went wrong. Please try again.";
}

/* A 401 on any call means the session is over. The app registers one handler for it. */
let unauthorizedHandler: () => void = () => {};
export function onUnauthorized(handler: () => void): void {
  unauthorizedHandler = handler;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

function parseJson(text: string): unknown {
  try {
    return JSON.parse(text) as unknown;
  } catch {
    return undefined;
  }
}

/** Builds an ApiError from any non-success response, whether or not it has the error envelope. */
export function parseError(status: number, body: string, retryAfter: string | null): ApiError {
  const json = parseJson(body);
  const envelope = isRecord(json) && isRecord(json.error) ? json.error : undefined;
  const seconds = Number(retryAfter);
  const wait = retryAfter && Number.isFinite(seconds) && seconds > 0 ? seconds : undefined;

  if (!envelope || typeof envelope.message !== "string") {
    // The proxy in front of the backend answers with these when the backend is down.
    if (status >= 502 && status <= 504) return networkError();
    return new ApiError({
      status,
      code: UNEXPECTED_RESPONSE,
      message: `The server sent an unexpected response (HTTP ${status}).`,
      retryAfter: wait,
    });
  }
  return new ApiError({
    status,
    code: typeof envelope.code === "string" ? envelope.code : UNEXPECTED_RESPONSE,
    message: envelope.message,
    details: Array.isArray(envelope.details) ? (envelope.details as ErrorDetail[]) : [],
    requestId: typeof envelope.request_id === "string" ? envelope.request_id : undefined,
    retryAfter: wait,
  });
}

function reportIfUnauthorized(error: ApiError): void {
  if (error.status === 401 && error.code !== "INVALID_CREDENTIALS") unauthorizedHandler();
}

type RequestOptions = {
  method?: "GET" | "POST" | "PUT" | "PATCH" | "DELETE";
  body?: unknown;
  /** A list becomes a repeated parameter. */
  query?: Record<string, string | number | boolean | readonly string[] | undefined>;
  signal?: AbortSignal;
};

export async function api<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const { method = "GET", body, query, signal } = options;
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query ?? {})) {
    if (Array.isArray(value)) for (const item of value as string[]) params.append(key, item);
    else if (value !== undefined && value !== "") params.set(key, String(value));
  }
  const search = params.size > 0 ? `?${params}` : "";

  let response: Response;
  let text: string;
  try {
    response = await fetch(`${API_BASE}${path}${search}`, {
      method,
      headers:
        body === undefined ? CSRF_HEADERS : { ...CSRF_HEADERS, "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
      signal,
    });
    text = await response.text();
  } catch (error) {
    if (signal?.aborted) throw error;
    throw networkError();
  }

  if (!response.ok) {
    const error = parseError(response.status, text, response.headers.get("Retry-After"));
    reportIfUnauthorized(error);
    throw error;
  }
  if (response.status === 204) return undefined as T;
  const json = parseJson(text);
  if (json === undefined) throw parseError(response.status, text, null);
  return json as T;
}

export type UploadRequest = {
  batchId: number;
  file: File;
  docType: UploadDocType;
  onProgress: (fraction: number) => void;
  signal: AbortSignal;
};

/** Sends one file. Uses XMLHttpRequest because fetch cannot report upload progress. */
export function uploadDocument(request: UploadRequest): Promise<UploadResult> {
  const { batchId, file, docType, onProgress, signal } = request;
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    const abort = () => xhr.abort();
    const fail = (error: ApiError) => {
      signal.removeEventListener("abort", abort);
      reject(error);
    };

    xhr.upload.addEventListener("progress", (event) => {
      if (event.lengthComputable && event.total > 0) onProgress(event.loaded / event.total);
    });
    xhr.addEventListener("error", () => fail(networkError()));
    xhr.addEventListener("abort", () => fail(networkError()));
    xhr.addEventListener("load", () => {
      if (xhr.status < 200 || xhr.status >= 300) {
        const error = parseError(
          xhr.status,
          xhr.responseText,
          xhr.getResponseHeader("Retry-After"),
        );
        reportIfUnauthorized(error);
        fail(error);
        return;
      }
      const json = parseJson(xhr.responseText);
      if (!isRecord(json) || !Array.isArray(json.accepted) || !Array.isArray(json.rejected)) {
        fail(parseError(xhr.status, "", null));
        return;
      }
      signal.removeEventListener("abort", abort);
      resolve(json as UploadResult);
    });
    signal.addEventListener("abort", abort);

    const form = new FormData();
    form.append("files", file, file.name);
    form.append("doc_type", docType);
    xhr.open("POST", `${API_BASE}/batches/${batchId}/documents`);
    for (const [name, value] of Object.entries(CSRF_HEADERS)) xhr.setRequestHeader(name, value);
    xhr.send(form);
  });
}

/** Status of the server. Never throws: "unreachable" is an answer, not a failure. */
export async function fetchHealth<T>(signal?: AbortSignal): Promise<T | null> {
  try {
    // Without credentials, so that polling does not keep an idle session alive.
    const response = await fetch(`${API_BASE}/health`, { credentials: "omit", signal });
    const json = parseJson(await response.text());
    return isRecord(json) && typeof json.status === "string" ? (json as T) : null;
  } catch {
    return null;
  }
}

export function documentFileUrl(id: number, download = false): string {
  return `${API_BASE}/documents/${id}/file${download ? "?download=1" : ""}`;
}

export function pageImageUrl(id: number, page: number): string {
  return `${API_BASE}/documents/${id}/pages/${page}/image`;
}

export function batchEventsUrl(batchId: number): string {
  return `${API_BASE}/batches/${batchId}/events`;
}
