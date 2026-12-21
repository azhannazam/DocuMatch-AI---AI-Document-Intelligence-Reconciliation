import { afterEach, describe, expect, it, vi } from "vitest";
import { failure, fakeServer, signedOut } from "../test/server";
import { api, ApiError, fetchHealth, onUnauthorized } from "./client";

const caught = async (promise: Promise<unknown>) => {
  try {
    await promise;
  } catch (error) {
    if (error instanceof ApiError) return error;
    throw error;
  }
  throw new Error("The request should have failed");
};

afterEach(() => onUnauthorized(() => {}));

describe("api", () => {
  it("sends the CSRF header, JSON and only the filters that are set", async () => {
    const server = fakeServer({
      "POST /batches": { status: 201, body: { id: 1 } },
      "GET /batches": { body: {} },
    });
    await api("/batches", { method: "POST", body: { name: "A" } });
    await api("/batches", { query: { page: 2, q: "", status: undefined } });

    const [post, get] = server.calls;
    expect(post?.headers.get("X-Requested-With")).toBe("documatch");
    expect(post?.body).toEqual({ name: "A" });
    expect(get?.query.toString()).toBe("page=2");
  });

  it("accepts an empty 204", async () => {
    fakeServer({ "DELETE /documents/1": { status: 204 } });
    await expect(api("/documents/1", { method: "DELETE" })).resolves.toBeUndefined();
  });

  it("reads the error envelope and Retry-After", async () => {
    fakeServer({
      "POST /auth/login": failure(429, "RATE_LIMITED", "Too many attempts.", {
        headers: { "Retry-After": "90" },
        details: [{ field: "username", issue: "locked" }],
      }),
    });
    const error = await caught(api("/auth/login", { method: "POST", body: {} }));
    expect(error).toMatchObject({
      status: 429,
      code: "RATE_LIMITED",
      message: "Too many attempts.",
      retryAfter: 90,
      requestId: "r1",
      details: [{ field: "username", issue: "locked" }],
    });
  });

  it("explains a refused connection and a proxy without a backend the same way", async () => {
    vi.stubGlobal("fetch", () => Promise.reject(new TypeError("Failed to fetch")));
    expect((await caught(api("/x"))).code).toBe("NETWORK_ERROR");
    vi.stubGlobal("fetch", () => Promise.resolve(new Response("Bad gateway", { status: 502 })));
    expect((await caught(api("/x"))).code).toBe("NETWORK_ERROR");
  });

  it("survives responses that are not JSON, also with status 200", async () => {
    vi.stubGlobal("fetch", () => Promise.resolve(new Response("<html>", { status: 500 })));
    expect(await caught(api("/x"))).toMatchObject({ code: "UNEXPECTED_RESPONSE", status: 500 });
    vi.stubGlobal("fetch", () => Promise.resolve(new Response("<html>", { status: 200 })));
    expect((await caught(api("/x"))).code).toBe("UNEXPECTED_RESPONSE");
  });

  it("reports an ended session, but not a wrong password", async () => {
    const handler = vi.fn();
    onUnauthorized(handler);
    fakeServer({
      "POST /auth/login": failure(401, "INVALID_CREDENTIALS", "Wrong username or password."),
      "GET /batches": signedOut,
    });
    await caught(api("/auth/login", { method: "POST", body: {} }));
    expect(handler).not.toHaveBeenCalled();
    await caught(api("/batches"));
    expect(handler).toHaveBeenCalledOnce();
  });
});

describe("fetchHealth", () => {
  it("reads the body of a 503 and answers null when nothing usable comes back", async () => {
    fakeServer({ "GET /health": { status: 503, body: { status: "error", db: "error" } } });
    expect(await fetchHealth()).toEqual({ status: "error", db: "error" });
    vi.stubGlobal("fetch", () => Promise.reject(new TypeError("Failed to fetch")));
    expect(await fetchHealth()).toBeNull();
  });
});
