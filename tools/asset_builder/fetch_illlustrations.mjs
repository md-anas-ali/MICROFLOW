// Downloads the Illlustrations.co SVG pack (MIT, by Vijay Verma) into assets/libs/dropin/illlustrations/.
// Zero dependencies (Node >= 18). Safe to re-run: skips if the pack is already there (use --force to refresh).
//   node tools/asset_builder/fetch_illlustrations.mjs [--force]
// Official repo: https://github.com/realvjy/illlustrations (branch "master", a built copy of the site; the SVGs sit in the repo root).
import fs from "node:fs";
import path from "node:path";
import zlib from "node:zlib";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const OUT = path.resolve(HERE, "..", "..", "assets", "libs", "dropin", "illlustrations");
const URLS = ["https://codeload.github.com/realvjy/illlustrations/zip/refs/heads/master",
              "https://github.com/realvjy/illlustrations/archive/refs/heads/master.zip"];
const UNSAFE = /<script|\bon\w+\s*=|javascript:|<image|<foreignObject/i;   // same rules as scripts/studio/assetlib.py

export function haveIlllustrations() { try { return fs.readdirSync(OUT).filter((f) => f.endsWith(".svg")).length >= 50; } catch { return false; } }

async function download() {
  let last;
  for (const u of URLS) {
    for (let a = 1; a <= 3; a++) {
      try { const r = await fetch(u, { redirect: "follow" }); if (!r.ok) throw new Error(`HTTP ${r.status}`); return Buffer.from(await r.arrayBuffer()); }
      catch (e) { last = e; await new Promise((r) => setTimeout(r, 1500 * a)); }
    }
  }
  throw new Error("could not download Illlustrations: " + last);
}

// minimal ZIP reader (central directory; methods 0 = stored, 8 = deflate)
function* zipEntries(buf) {
  let e = buf.length - 22; while (e >= 0 && buf.readUInt32LE(e) !== 0x06054b50) e--;
  if (e < 0) throw new Error("not a zip file");
  let n = buf.readUInt16LE(e + 10), p = buf.readUInt32LE(e + 16);
  while (n-- > 0) {
    if (buf.readUInt32LE(p) !== 0x02014b50) throw new Error("bad zip directory");
    const method = buf.readUInt16LE(p + 10), csize = buf.readUInt32LE(p + 20), nlen = buf.readUInt16LE(p + 28), xlen = buf.readUInt16LE(p + 30), clen = buf.readUInt16LE(p + 32), off = buf.readUInt32LE(p + 42);
    const name = buf.toString("utf8", p + 46, p + 46 + nlen); p += 46 + nlen + xlen + clen;
    if (name.endsWith("/")) continue;
    const ds = off + 30 + buf.readUInt16LE(off + 26) + buf.readUInt16LE(off + 28), raw = buf.subarray(ds, ds + csize);
    yield { name, data: () => (method === 0 ? raw : zlib.inflateRawSync(raw)) };
  }
}

export async function fetchIlllustrations({ force = false } = {}) {
  if (!force && haveIlllustrations()) { console.log("illlustrations: already present, skipping (use --force to refresh)"); return 0; }
  const zip = await download();
  const found = new Map();                                   // clean-name -> svg   (the 130 artworks live in <hash>/ and static/<hash>/ folders = duplicates; root-level SVGs are site logos/UI, skipped)
  let skipped = 0; const seen = new Set();
  for (const en of zipEntries(zip)) {
    const parts = en.name.split("/");
    if (parts.length < 3 || !/\.svg$/i.test(parts[parts.length - 1])) continue;
    const m = en.data().toString("utf8").match(/<svg[\s\S]*<\/svg>/i);   // drop <?xml?>, DOCTYPE and comments before <svg> (assetlib needs the file to start with <svg)
    let svg = m ? m[0] : "";
    if (svg && !/<svg[^>]*xmlns=/i.test(svg)) svg = svg.replace(/^<svg/i, '<svg xmlns="http://www.w3.org/2000/svg"');
    if (UNSAFE.test(svg) || !/<svg/i.test(svg)) { skipped++; continue; }
    let id = path.basename(parts[parts.length - 1], ".svg").toLowerCase().replace(/^(day-?)?\d+[-_]/, "").replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "") || "item";
    const key = path.basename(parts[parts.length - 1]).toLowerCase();
    if (seen.has(key)) continue; seen.add(key);                // same file in <hash>/ and static/<hash>/
    for (let i = 2; found.has(id); i++) id = id.replace(/-\d+$/, "") + "-" + i;
    found.set(id, svg);
  }
  if (found.size < 50) throw new Error(`only ${found.size} SVGs found - repo layout changed?`);
  fs.rmSync(OUT, { recursive: true, force: true }); fs.mkdirSync(OUT, { recursive: true });
  for (const [id, svg] of [...found].sort()) fs.writeFileSync(path.join(OUT, id + ".svg"), svg);
  fs.writeFileSync(path.join(OUT, "pack.json"), JSON.stringify({ name: "Illlustrations", author: "Vijay Verma", license: "MIT", source: "https://illlustrations.co (https://github.com/realvjy/illlustrations)", credit_required: true, kind: "scene" }, null, 1));
  fs.writeFileSync(path.join(OUT, "LICENSE.txt"), "The MIT License (MIT)\nCopyright (c) 2019 vijay verma for illlustrations\nhttps://illlustrations.co  |  https://github.com/realvjy/illlustrations\n\nPermission is hereby granted, free of charge, to any person obtaining a copy of this software and associated documentation files (the \"Software\"), to deal in the Software without restriction, including without limitation the rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, subject to the above copyright notice and this permission notice being included in all copies or substantial portions of the Software. THE SOFTWARE IS PROVIDED \"AS IS\", WITHOUT WARRANTY OF ANY KIND.\n");
  console.log(`illlustrations: ${found.size} SVGs -> ${OUT}` + (skipped ? ` (${skipped} unsafe skipped)` : ""));
  return found.size;
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  fetchIlllustrations({ force: process.argv.includes("--force") }).catch((e) => { console.error(String(e.message || e)); process.exit(1); });
}
