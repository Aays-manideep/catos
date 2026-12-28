// After `vite build`: write a fingerprint of the page code into dist/build-stamp.json, so the deploy tool
// (backend/tools/make_deploy_zip.py) can tell whether dist was built from the code that's here now.
// File times can't be trusted for that: unzipping an update gives files the zip's times, not today's.
import { createHash } from "node:crypto";
import { readdirSync, readFileSync, statSync, writeFileSync } from "node:fs";
import { join, relative, sep } from "node:path";
import { fileURLToPath } from "node:url";

const root = fileURLToPath(new URL("..", import.meta.url));
const files = [];
const walk = dir => {
  for (const name of readdirSync(dir)) {
    const p = join(dir, name);
    if (statSync(p).isDirectory()) walk(p); else files.push(p);
  }
};
walk(join(root, "src"));
files.push(join(root, "index.html"));
const rel = files.map(f => relative(root, f).split(sep).join("/")).sort();
const hash = createHash("sha256");
for (const r of rel) {
  hash.update(r + "\n");
  // bytes as they are, except Windows line endings (CRLF -> LF), so Windows and Linux agree
  hash.update(Buffer.from(readFileSync(join(root, r)).toString("latin1").replace(/\r\n/g, "\n"), "latin1"));
  hash.update("\n");
}
writeFileSync(join(root, "dist", "build-stamp.json"), JSON.stringify({ src_hash: hash.digest("hex"), files: rel.length, built_at: new Date().toISOString() }, null, 2));
console.log(`Stamped dist/build-stamp.json (${rel.length} page files).`);
