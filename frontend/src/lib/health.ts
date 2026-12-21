import type { Health } from "../api/types";

export type HealthSummary = { tone: "ok" | "warn" | "bad"; label: string; explanation: string };

export function describeHealth(health: Health | null): HealthSummary {
  if (health === null) {
    return {
      tone: "bad",
      label: "Offline",
      explanation:
        "DocuMatch cannot reach its server. Check that it is running on the host computer. This page keeps trying.",
    };
  }
  if (health.status === "error") {
    return {
      tone: "bad",
      label: "Database error",
      explanation: "The server is running but cannot use its database. Check the server's log.",
    };
  }
  if (health.status === "degraded") {
    const reason =
      health.ollama === "ok"
        ? `The model ${health.model ?? ""} is not installed in Ollama.`
        : "Ollama is not running.";
    return {
      tone: "warn",
      label: "Limited",
      explanation: `Uploads and corrections work normally, but invoices and receipts cannot be read. ${reason}`,
    };
  }
  return { tone: "ok", label: "Ready", explanation: "The server, Ollama and the model are ready." };
}
