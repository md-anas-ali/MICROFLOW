// A permissive stand-in for THREE, used ONLY by unit tests and `scene3d_check.mjs --stub` when the real `three` package is not
// installed (e.g. an offline sandbox). It does not render anything; it lets the sandbox/director/lint logic be tested.
class V3 {
  constructor(x = 0, y = 0, z = 0) { this.x = x; this.y = y; this.z = z; }
  set(x, y, z) { this.x = x; this.y = y; this.z = z; return this; }
  setScalar(s) { return this.set(s, s, s); }
  copy(v) { return this.set(v.x, v.y, v.z); }
  clone() { return new V3(this.x, this.y, this.z); }
  project() { this.z = 0.5; return this; }
  multiplyScalar() { return this; }
  isVector3 = true;
}
function loose(name) {
  const C = class { constructor(...a) { this.args = a; return chain(this); } };
  Object.defineProperty(C, "name", { value: name });
  return C;
}
function chain(target) {
  return new Proxy(target, {
    get(t, k) {
      if (k in t) return t[k];
      if (k === "then" || typeof k === "symbol") return undefined;
      const f = function () { return chain({}); };
      f.set = () => f; f.x = 0; f.y = 0; f.z = 0;
      return new Proxy(f, { get: (tt, kk) => (kk in tt ? tt[kk] : kk === "then" || typeof kk === "symbol" ? undefined : chain({})), apply: () => chain({}) });
    },
    set(t, k, v) { t[k] = v; return true; },
  });
}
class Obj3D {
  constructor() { this.children = []; this.position = new V3(); this.rotation = new V3(); this.scale = new V3(1, 1, 1); this.userData = {}; this.isObject3D = true; this.up = new V3(0, 1, 0); }
  add(...o) { this.children.push(...o); return this; }
  traverse(fn) { fn(this); for (const c of this.children) c.traverse ? c.traverse(fn) : fn(c); }
  updateMatrix() {} updateMatrixWorld() {} updateWorldMatrix() {} localToWorld(v) { return v.set(this.position.x + v.x, this.position.y + v.y, this.position.z + v.z); }
  lookAt() {} rotateZ() {} updateProjectionMatrix() {} setScalar() {}
}
class Scene extends Obj3D {}
class Camera extends Obj3D { constructor(fov, aspect, near, far) { super(); Object.assign(this, { fov, aspect, near, far }); } }
class Color { constructor(c) { this.c = c; } multiplyScalar() { return this; } }
const base = { Vector3: V3, Object3D: Obj3D, Scene, PerspectiveCamera: Camera, Color, FogExp2: loose("FogExp2"), Group: class extends Obj3D {} };
const cache = {};
export const THREE = new Proxy(base, {
  get(t, k) {
    if (k in t) return t[k];
    if (typeof k === "symbol") return undefined;
    if (/Light$/.test(String(k))) return (cache[k] ||= class extends Obj3D { constructor() { super(); this.isLight = true; this.shadow = { mapSize: { set() {} }, camera: {} }; } });
    if (/^(Mesh|Points|InstancedMesh|Line|Sprite)$/.test(String(k))) return (cache[k] ||= class extends Obj3D {
      constructor(g, m, count) { super(); this.geometry = g; this.material = m; this.isMesh = k === "Mesh" || k === "InstancedMesh"; this.isInstancedMesh = k === "InstancedMesh"; this.count = count || 0; this.instanceMatrix = { needsUpdate: false }; this.matrix = {}; }
      setMatrixAt() {} setColorAt() {}
    });
    return (cache[k] ||= loose(String(k)));
  },
});
export default THREE;
