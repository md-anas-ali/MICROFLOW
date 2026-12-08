// Generates assets/libs/** from pinned packages. Run:  cd tools/asset_builder && npm i --legacy-peer-deps && node build.mjs
// (--legacy-peer-deps: react-open-doodles / react-humaaans declare ancient React peer ranges; they only render static markup here.)
import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import { fetchIlllustrations } from "./fetch_illlustrations.mjs";

globalThis.window = globalThis;                         // react-humaaans is a webpack UMD bundle that touches `window`
const require = createRequire(import.meta.url);
const HERE = path.dirname(fileURLToPath(import.meta.url));
const OUT = path.resolve(HERE, "..", "..", "assets", "libs");
const React = require("react");
const { renderToStaticMarkup } = require("react-dom/server");
const origErr = console.error; console.error = () => {};  // old packages spam deprecation warnings

const w = (rel, text) => { const p = path.join(OUT, rel); fs.mkdirSync(path.dirname(p), { recursive: true }); fs.writeFileSync(p, text); };
const catalog = { generated: new Date().toISOString().slice(0, 10), libs: {}, items: [] };
const words = (s) => s.replace(/([a-z0-9])([A-Z])/g, "$1 $2").toLowerCase();
const strip = (svg) => { const m = svg.match(/<svg[\s\S]*<\/svg>/i); let t = m ? m[0] : svg; if (!/<svg[^>]*xmlns=/i.test(t)) t = t.replace(/^<svg/i, '<svg xmlns="http://www.w3.org/2000/svg"'); return t; };
const noScript = (s) => { if (/<script|on\w+=|javascript:|<image|<foreignObject/i.test(s)) throw new Error("unsafe markup in a vendored asset"); return s; };

// ---------------------------------------------------------------- Open Doodles (CC0) ----------------------------------
{
  const OD = require("react-open-doodles");
  const lib = "open_doodles";
  catalog.libs[lib] = { name: "Open Doodles", author: "Pablo Stanley", license: "CC0 1.0", source: "https://www.opendoodles.com (via react-open-doodles 1.0.5, MIT wrapper)", credit_required: false,
                        recolor: ["ink", "accent"], note: "ink=#111111 and accent=#E05566 are placeholders replaced at render time" };
  for (const k of Object.keys(OD).filter((k) => /Doodle$/.test(k)).sort()) {
    const svg = noScript(strip(renderToStaticMarkup(React.createElement(OD[k], { ink: "#111111", accent: "#e05566" }))));
    const id = words(k).replace(/ doodle$/, "").replace(/ /g, "_");
    w(`${lib}/${id}.svg`, svg);
    const vb = (svg.match(/viewBox="([^"]+)"/) || [])[1] || "0 0 1024 768";
    catalog.items.push({ lib, id, kind: "character", tags: words(k).replace(/ doodle$/, "").split(" "), viewBox: vb, recolor: ["ink", "accent"] });
  }
}

// ---------------------------------------------------------------- Humaaans (CC0 per humaaans.com; CC BY 4.0 in the 2019 GitHub mirror -> credit line is always added) ----
{
  const HU = require("react-humaaans");
  const lib = "humaaans";
  catalog.libs[lib] = { name: "Humaaans", author: "Pablo Stanley", license: "CC0 1.0 (older mirrors state CC BY 4.0)", source: "https://www.humaaans.com (via react-humaaans 1.0.1)", credit_required: true,
                        recolor: ["hair", "skin", "shoe", "pant", "shirt", "coat"], note: "credit line is added to the video description to be safe under either licence" };
  const VARIANTS = {
    a: { hairColor: "#2b1b10", skinColor: "#c68642", shoeColor: "#2a2a2a", pantColor: "#3a5a8c", shirtColor: "#e8b04b", coatColor: "#d9534f", hatColor: "#e8b04b", objectColor: "#6aa84f" },
    b: { hairColor: "#4a312c", skinColor: "#edb98a", shoeColor: "#5b4636", pantColor: "#5b4636", shirtColor: "#6aa84f", coatColor: "#3d6b4f", hatColor: "#6aa84f", objectColor: "#e8b04b" },
    c: { hairColor: "#1a1a1a", skinColor: "#ae5d29", shoeColor: "#1f2933", pantColor: "#2f3e46", shirtColor: "#e07a5f", coatColor: "#81b29a", hatColor: "#e07a5f", objectColor: "#3d405b" },
  };
  catalog.libs[lib].recolor = []; catalog.libs[lib].note = "3 pre-coloured variants (a,b,c) per pose; credit line is added to the video description to be safe under either licence";
  for (const k of Object.keys(HU).filter((k) => /^(Standing|Sitting)\d+$/.test(k)).sort((a, b) => a.localeCompare(b, "en", { numeric: true }))) {
    const id = k.toLowerCase(); let vb = "0 0 380 400";
    for (const [v, S] of Object.entries(VARIANTS)) {
      const svg = noScript(strip(renderToStaticMarkup(React.createElement(HU[k], { height: 400, ...S }))));
      w(`${lib}/${id}_${v}.svg`, svg); vb = (svg.match(/viewBox="([^"]+)"/) || [])[1] || vb;
    }
    catalog.items.push({ lib, id, kind: "character", tags: [/^Sit/.test(k) ? "sitting" : "standing", "person", "modern"], viewBox: vb, variants: Object.keys(VARIANTS), recolor: [] });
  }
}

// ---------------------------------------------------------------- Open Peeps via DiceBear (design CC0, code MIT) -------
{
  const { createAvatar } = require("@dicebear/core");
  const peeps = require("@dicebear/open-peeps");
  const lib = "open_peeps";
  catalog.libs[lib] = { name: "Open Peeps", author: "Pablo Stanley", license: "CC0 1.0", source: "https://www.openpeeps.com (via @dicebear/open-peeps 9.4.2, MIT code)", credit_required: false, recolor: [], note: "pre-generated roster x emotions" };
  const ROSTER = [
    { id: "grandpa", hair: "e8e1e1", head: "grayShort", facialHair: "full2", skin: "ae5d29", cloth: "8fa7df", tags: ["old", "man", "elder", "village", "beard"] },
    { id: "grandma", hair: "e8e1e1", head: "grayBun", skin: "ae5d29", cloth: "e279c7", tags: ["old", "woman", "elder", "village"] },
    { id: "farmer", hair: "2c1b18", head: "short2", facialHair: "moustache3", skin: "d08b5b", cloth: "78e185", tags: ["man", "adult", "village", "farmer"] },
    { id: "mother", hair: "2c1b18", head: "bun", skin: "d08b5b", cloth: "e78276", tags: ["woman", "adult", "village", "mother"] },
    { id: "boy", hair: "2c1b18", head: "short4", skin: "d08b5b", cloth: "ffcf77", tags: ["boy", "child", "young"] },
    { id: "girl", hair: "2c1b18", head: "buns", skin: "edb98a", cloth: "e279c7", tags: ["girl", "child", "young"] },
    { id: "teacher", hair: "4a312c", head: "mediumBangs", skin: "edb98a", cloth: "9ddadb", tags: ["woman", "adult", "teacher", "glasses"], accessories: "glasses2" },
    { id: "young_man", hair: "2c1b18", head: "pomp", skin: "d08b5b", cloth: "fdea6b", tags: ["man", "young", "student"] },
    { id: "young_woman", hair: "4a312c", head: "long", skin: "ae5d29", cloth: "8fa7df", tags: ["woman", "young", "student"] },
    { id: "hijabi", hair: "2c1b18", head: "hijab", skin: "edb98a", cloth: "78e185", tags: ["woman", "adult", "hijab"] },
  ];
  const EMO = { neutral: "calm", happy: "smile", laughing: "smileBig", surprised: "awe", sad: "concerned", scared: "fear", angry: "veryAngry", thinking: "explaining" };
  for (const c of ROSTER) for (const [emo, face] of Object.entries(EMO)) {
    const o = { seed: c.id, size: 512, face: [face], head: [c.head], skinColor: [c.skin], headContrastColor: [c.hair], clothingColor: [c.cloth], backgroundColor: ["transparent"], accessoriesProbability: c.accessories ? 100 : 0, facialHairProbability: c.facialHair ? 100 : 0, maskProbability: 0 };
    if (c.facialHair) o.facialHair = [c.facialHair];
    if (c.accessories) o.accessories = [c.accessories];
    const svg = noScript(strip(createAvatar(peeps, o).toString()).replace(/<metadata[\s\S]*?<\/metadata>/i, ""));
    w(`${lib}/${c.id}__${emo}.svg`, svg);
    catalog.items.push({ lib, id: `${c.id}__${emo}`, kind: "character", tags: [...c.tags, emo], viewBox: "0 0 704 704", recolor: [], character: c.id, emotion: emo });
  }
  catalog.peeps = { roster: ROSTER.map((r) => ({ id: r.id, tags: r.tags })), emotions: Object.keys(EMO) };
}

// ---------------------------------------------------------------- Lucide icons (ISC) -> draw-on-able SVG ----------------
{
  const L = require("lucide-react");
  const lib = "lucide";
  catalog.libs[lib] = { name: "Lucide", author: "Lucide Contributors", license: "ISC", source: "https://lucide.dev (lucide-react 0.460.0)", credit_required: false, recolor: ["color"],
                        note: "stroke-draw animation is frame-driven by the renderer (lucide-animated's framer-motion hover animations are not deterministic for video)" };
  const NAMES = ["Map", "MapPin", "Route", "Compass", "Globe", "Plane", "TrainFront", "Bus", "Car", "Ship", "Home", "School", "Landmark", "Sun", "Moon", "Cloud", "CloudRain", "Wind", "Flame", "Droplets", "Leaf", "Trees", "Mountain", "Waves",
    "Heart", "Brain", "Eye", "Ear", "Smile", "Frown", "Star", "Clock", "Calendar", "BookOpen", "Lightbulb", "Rocket", "Atom", "FlaskConical", "Microscope", "Telescope", "Zap", "Battery", "Wifi", "Smartphone", "Laptop", "Camera", "Music", "Bell", "Mail",
    "MessageCircle", "Users", "User", "Coins", "Wallet", "TrendingUp", "TrendingDown", "BarChart3", "LineChart", "PieChart", "ShieldCheck", "Lock", "Key", "Search", "Check", "X", "AlertTriangle", "Info", "Flag", "Trophy", "Gift", "Utensils", "Coffee",
    "Wheat", "Sprout", "Fish", "Bird", "Bug", "Dog", "Cat", "Hammer", "Wrench", "Factory", "Banknote", "Scale", "Gavel", "Pill", "Stethoscope", "Footprints", "Hourglass", "Thermometer", "Umbrella", "Anchor"];
  const missing = [];
  for (const n of NAMES) {
    if (!L[n]) { missing.push(n); continue; }
    let svg = renderToStaticMarkup(React.createElement(L[n], { size: 96, strokeWidth: 2, color: "#111111" }));
    svg = noScript(strip(svg)).replace(/<(path|circle|line|rect|polyline|polygon|ellipse)\b/g, '<$1 pathLength="1" stroke-dasharray="1" stroke-dashoffset="{{DASH}}"');
    const id = words(n).replace(/ /g, "_");
    w(`${lib}/${id}.svg`, svg);
    catalog.items.push({ lib, id, kind: "icon", tags: words(n).split(" "), viewBox: "0 0 24 24", recolor: ["color"] });
  }
  if (missing.length) origErr("lucide names not found (skipped):", missing.join(","));
}

// ---------------------------------------------------------------- user drop-in packs (Illlustrations.co etc.) ------------
// Illlustrations.co (MIT) is downloaded automatically from github.com/realvjy/illlustrations; a failed download never breaks the build.
try { await fetchIlllustrations(); } catch (e) { origErr("illlustrations download skipped:", String(e.message || e)); }
catalog.dropin_note = "Any *.svg under assets/libs/dropin/<pack>/ is picked up automatically at run time (see assets/libs/dropin/README.md).";
w("catalog.json", JSON.stringify(catalog, null, 1));
console.error = origErr;
const by = {}; for (const i of catalog.items) by[i.lib] = (by[i.lib] || 0) + 1;
console.log("assets written to", OUT, by);
