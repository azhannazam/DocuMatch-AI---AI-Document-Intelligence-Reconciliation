import { expect, it } from "vitest";
import { describeHealth } from "./health";

it("tells apart the reasons for limited service", () => {
  const degraded = { status: "degraded", db: "ok", model: "qwen2.5:7b" } as const;
  const noOllama = describeHealth({ ...degraded, ollama: "unavailable", model_present: false });
  const noModel = describeHealth({ ...degraded, ollama: "ok", model_present: false });
  expect(noOllama.tone).toBe("warn");
  expect(noOllama.explanation).toContain("Ollama is not running");
  expect(noModel.explanation).toContain("qwen2.5:7b is not installed");
});

it("reports a missing server and a broken database as errors", () => {
  expect(describeHealth(null)).toMatchObject({ tone: "bad", label: "Offline" });
  expect(describeHealth({ status: "error", db: "error" })).toMatchObject({
    tone: "bad",
    label: "Database error",
  });
});
