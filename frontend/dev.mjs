import { spawn } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const nextDir = path.join(__dirname, ".next");
if (fs.existsSync(path.join(nextDir, "BUILD_ID"))) {
  fs.rmSync(nextDir, { recursive: true, force: true });
}
const preloadPath = path.join(__dirname, "fix-localstorage.cjs");
const nextBin = path.join(__dirname, "node_modules", "next", "dist", "bin", "next");

const existingOpts = process.env.NODE_OPTIONS ? `${process.env.NODE_OPTIONS} ` : "";
const env = {
  ...process.env,
  NODE_OPTIONS: `${existingOpts}--require ${JSON.stringify(preloadPath)}`,
};

const child = spawn(process.execPath, [nextBin, "dev", ...process.argv.slice(2)], {
  stdio: "inherit",
  env,
});

child.on("exit", (code) => process.exit(code ?? 0));
