// Starts one server for the E2E run: `node serve.mjs backend|frontend`.
// The backend always gets an empty data directory, so first-run setup is really exercised.
import { spawn, spawnSync } from "node:child_process";
import { existsSync, rmSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(here, "../..");
const role = process.argv[2];

function run(command, args, cwd, env = {}) {
  const child = spawn(command, args, { cwd, env: { ...process.env, ...env }, stdio: "inherit" });
  child.on("exit", (code) => process.exit(code ?? 1));
  for (const signal of ["SIGINT", "SIGTERM"]) process.on(signal, () => child.kill());
}

if (role === "backend") {
  const cwd = path.join(root, "backend");
  const dataDir = path.join(here, ".data");
  rmSync(dataDir, { recursive: true, force: true });
  const python =
    [".venv/Scripts/python.exe", ".venv/bin/python"].map((p) => path.join(cwd, p)).find(existsSync) ??
    "python";
  const env = { DATA_DIR: dataDir };
  const migrated = spawnSync(python, ["-m", "alembic", "upgrade", "head"], {
    cwd,
    env: { ...process.env, ...env },
    stdio: "inherit",
  });
  if (migrated.status !== 0) process.exit(migrated.status ?? 1);
  run(python, ["-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", process.env.BACKEND_PORT], cwd, env);
} else {
  const cwd = path.join(root, "frontend");
  const vite = path.join("node_modules", "vite", "bin", "vite.js");
  const built = spawnSync(process.execPath, [vite, "build"], { cwd, stdio: "inherit" });
  if (built.status !== 0) process.exit(built.status ?? 1);
  run(process.execPath, [vite, "preview"], cwd);
}
