import test from "node:test";
import assert from "node:assert/strict";
import { THREE } from "./three_stub.mjs";
import { makeKit } from "../src/three3d/kit.mjs";
import { buildRuntime, lintCode } from "../src/three3d/sandbox.mjs";
import { cameraAt, formatBn, trackValue, windowOpacity } from "../src/three3d/director.mjs";

const K = makeKit(THREE);
const prog = { w: 1080, h: 1920, fps: 30, durationSec: 3, palette: {}, tracks: { explode: [{ t: 0, v: 0 }, { t: 2, v: 1 }] }, camera: [{ t: 0, look: "core", dist: 3, az: 0, el: 10 }] };

test("Bangla number formatting uses Indian grouping", () => {
  assert.equal(formatBn(494513), "৪,৯৪,৫১৩");
  assert.equal(formatBn(1000000), "১০,০০,০০০");
});
test("camera zoom is exponential (log distance) and follows a moving anchor", () => {
  const keys = [{ t: 0, look: "a", dist: 4, az: 0, el: 0 }, { t: 2, look: "a", dist: 0.04, az: 0, el: 0 }];
  const c = cameraAt(keys, 1, () => [1, 0, 0]);
  assert.ok(Math.abs(c.dist - 0.4) < 1e-6);
  assert.deepEqual(c.look, [1, 0, 0]);
});
test("tracks and windows", () => {
  assert.equal(trackValue([{ t: 0, v: 0 }, { t: 1, v: 1, e: "linear" }], 0.5), 0.5);
  assert.equal(windowOpacity(5, 0, 2), 0);
});
test("lint rejects nondeterminism and camera control, comments are ignored", () => {
  assert.equal(lintCode("function build(){} function update(){ // Math.random is bad\n }").length, 0);
  assert.ok(lintCode("function build(){} function update(){ Math.random() }").length >= 1);
  assert.ok(lintCode("function build(ctx){ ctx.camera.position.set(0,0,1) } function update(){}").length >= 1);
});
test("runtime reports the exact line of a runtime error and resolves anchors", () => {
  const ok = "function build(ctx){ const g = new THREE.Group(); ctx.scene.add(g); ctx.anchor('core', g); }\nfunction update(ctx){ ctx.T('explode'); }";
  const rt = buildRuntime({ THREE, K, program: prog, code: ok }); rt.evaluate(10);
  assert.ok(rt.screen.core.visible); assert.ok(rt.tracksRead.has("explode"));
  const bad = "function build(ctx){}\nfunction update(ctx){\n  nope();\n}";
  assert.throws(() => buildRuntime({ THREE, K, program: prog, code: bad }).evaluate(1), /line 3/);
});
