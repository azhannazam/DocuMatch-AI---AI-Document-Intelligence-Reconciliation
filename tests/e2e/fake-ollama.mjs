// Stands in for Ollama so the E2E tests need no model. It "reads" lines such as "Total: 10.00"
// and, like a real model sometimes does, invents a supplier when the text asks for it.
import { createServer } from "node:http";

const MODEL = process.env.OLLAMA_MODEL;

function answer(text) {
  const find = (label) => new RegExp(`^${label}: (.+)$`, "m").exec(text)?.[1].trim() ?? null;
  const evidence = {};
  const copy = (name, label) => {
    const value = find(label);
    if (value) evidence[name] = `${label}: ${value}`;
    return value;
  };
  const supplier = copy("supplier_name", "Supplier");
  return {
    evidence,
    invoice_number: copy("invoice_number", "Invoice number"),
    supplier_name: supplier === "illegible" ? "Imaginary Traders Ltd" : supplier,
    supplier_tax_id: null,
    supplier_address: null,
    invoice_date_raw: find("Invoice date"),
    invoice_date: copy("invoice_date", "Invoice date"),
    due_date_raw: find("Due date"),
    due_date: copy("due_date", "Due date"),
    po_number: null,
    currency: "USD",
    line_items: [],
    subtotal: copy("subtotal", "Subtotal"),
    tax: copy("tax", "Tax"),
    total: copy("total", "Total"),
  };
}

createServer(async (request, response) => {
  const chunks = [];
  for await (const chunk of request) chunks.push(chunk);
  response.setHeader("Content-Type", "application/json");
  if (request.url === "/api/tags") {
    response.end(JSON.stringify({ models: [{ name: MODEL, model: MODEL }] }));
  } else if (request.url === "/api/chat") {
    const { messages } = JSON.parse(Buffer.concat(chunks).toString());
    const isBroken = messages.some((message) => message.content.includes("BROKEN MODEL"));
    const text = messages.at(-1).content.replace(/<\/?document_text>/g, "\n");
    const content = isBroken ? "Sorry, I cannot read this." : JSON.stringify(answer(text));
    response.end(
      JSON.stringify({ model: MODEL, message: { role: "assistant", content }, done: true, done_reason: "stop" }),
    );
  } else {
    response.statusCode = 404;
    response.end("{}");
  }
}).listen(Number(process.env.FAKE_OLLAMA_PORT), "127.0.0.1");
