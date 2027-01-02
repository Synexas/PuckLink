// Shows the person's own 3D model in the preview. Loaded only when somebody uses one.
import * as T from "./three.js";

const UP = new T.Vector3(0, 1, 0);
// Unity is left-handed, this library isn't: mirror left and right.
const V = p => new T.Vector3(-p[0], p[1], p[2]);
const Q = e => new T.Quaternion().setFromEuler(new T.Euler(...[e[0], -e[1], -e[2]].map(d => d * Math.PI / 180), "YXZ"));
const at = o => o.getWorldPosition(new T.Vector3());

/* ---------- finding the bones, whatever the program that made the model calls them */
const SKIP = /twist|roll|helper|pole|target|sleeve|skirt|hair|cloth|dynamic|^ik$|^end$|^nub$|^ctrl$/;
function words(o) {
  const n = o.userData.originalName || o.userData.name || o.name;
  return n.replace(/mixamorig\d*/i, "").replace(/([a-z])([A-Z])/g, "$1 $2").toLowerCase().split(/[^a-z]+/).filter(Boolean);
}
function findBones(root) {
  const all = [];
  root.updateWorldMatrix(true, true);
  root.traverse(o => { if (o.isBone) all.push(o) });
  if (!all.length) return null;
  const depth = o => { let n = 0; while ((o = o.parent)) n++; return n };
  const list = all.map(o => ({o, w: words(o), d: depth(o)})).filter(b => !b.w.some(w => SKIP.test(w))).sort((a, b) => a.d - b.d);
  const pick = (re, side, not) => list.filter(b => {
    const t = b.w.join("");
    const s = b.w.some(w => w === "l" || w.startsWith("left")) ? "left" : b.w.some(w => w === "r" || w.startsWith("right")) ? "right" : "";
    return re.test(t) && s === side && !(not && not.test(t));
  }).map(b => b.o);
  const under = (o, top) => { while (o && o !== top) o = o.parent; return !!o };
  const B = {hips: pick(/hips?|pelvis/, "")[0], spine: pick(/spine|chest|torso|waist/, "")[0], neck: pick(/neck/, "")[0], head: pick(/head/, "")[0]};
  for (const s of ["left", "right"]) {
    // The same word means the upper leg in one program and the lower leg in another, so go by which comes first.
    B[s + "_foot"] = pick(/foot|ankle/, s)[0];
    const leg = pick(/leg|thigh|knee|calf|shin/, s).filter(o => B[s + "_foot"] && under(B[s + "_foot"], o));
    B[s + "_hand"] = pick(/hand|wrist/, s)[0];
    const arm = pick(/arm|elbow/, s, /shoulder|clavicle|collar|armor|armpit/).filter(o => B[s + "_hand"] && under(B[s + "_hand"], o));
    [B[s + "_hip"], B[s + "_knee"]] = leg.length > 1 ? [leg[0], leg[leg.length - 1]] : [];
    [B[s + "_sh"], B[s + "_elbow"]] = arm.length > 1 ? [arm[0], arm[arm.length - 1]] : [];
  }
  return B.hips && B.head && B.left_hip && B.right_hip ? B : null;
}

/* ---------- reading the file */
async function read(name, data) {
  const kind = name.toLowerCase().split(".").pop(), calm = new T.LoadingManager();
  // A model file can point at pictures on the internet. Never fetch those.
  calm.setURLModifier(u => /^(blob|data):/.test(u) ? u : "data:,");
  if (kind === "glb" || kind === "vrm") return (await new T.GLTFLoader(calm).parseAsync(data, "")).scene;
  if (kind === "fbx") return new T.FBXLoader(calm).parse(data, "");
  if (kind === "obj") return new T.OBJLoader(calm).parse(new TextDecoder().decode(data));
  throw new Error("Pick a .glb, .vrm, .fbx or .obj file.");
}
function free(o) {
  o.traverse(m => {
    m.geometry?.dispose();
    m.skeleton?.dispose();
    for (const k of [m.material].flat()) if (k) { for (const v of Object.values(k)) if (v?.isTexture) { v.dispose(); v.source?.data?.close?.() } k.dispose() }
  });
}

export async function open(canvas, name, data) {
  let thing;
  try { thing = await read(name, data) } catch (e) {
    console.warn(e);
    throw new Error(/^Pick /.test(e.message) ? e.message : /draco|ktx2|meshopt/i.test(e.message) ? "It's compressed in a way PuckLink can't open. Export it without compression." : "The file looks damaged, or isn't really that kind of model.");
  }
  let seen = false;
  thing.traverse(o => { if (o.isLight || o.isCamera) o.visible = false; if (o.isMesh) { seen = true; o.frustumCulled = false } });
  if (!seen) throw new Error("There is no 3D shape in that file.");

  const root = new T.Group(), inner = new T.Group();
  root.add(inner); inner.add(thing);
  let B = findBones(thing);
  const box = () => { root.updateMatrixWorld(true); return new T.Box3().setFromObject(thing, true) };
  if (B) { // turn it to face forward, going by which side its left leg is on
    const d = at(B.left_hip).sub(at(B.right_hip));
    inner.rotation.y = Math.atan2(d.z, d.x);
  }
  let b = box();
  if (!(b.max.y - b.min.y > 1e-6)) throw new Error("That model is empty or flat.");
  const ankles = () => B.left_foot && B.right_foot ? (at(B.left_foot).y + at(B.right_foot).y) / 2 : b.min.y;
  // By bones where there are some, so ears and hats don't make the body small.
  const tall = B ? (at(B.head).y - ankles()) / .84 : b.max.y - b.min.y;
  if (!(tall > 0)) throw new Error("That model's skeleton is upside down or lying down.");
  inner.scale.setScalar(1 / tall); b = box();
  const c = B ? at(B.hips) : b.getCenter(new T.Vector3());
  inner.position.set(-c.x, -b.min.y, -c.z); root.updateMatrixWorld(true);

  const rest = {}; // everything below is for a 1 metre tall model standing at the origin
  if (B) for (const k in B) if (B[k]) rest[k] = {p: at(B[k]), q: B[k].getWorldQuaternion(new T.Quaternion())};
  const ankle = B ? ankles() : 0;

  let gl;
  try { gl = new T.WebGLRenderer({canvas, alpha: true, antialias: true, powerPreference: "low-power"}) }
  catch { free(thing); throw new Error("This computer can't show 3D models here.") }
  const scene = new T.Scene(), cam = new T.PerspectiveCamera(28, 1, .05, 50), sun = new T.DirectionalLight(0xffffff, 1.8);
  sun.position.set(1, 2, 2);
  const grid = [];
  for (let i = -3; i <= 3; i++) grid.push(i * .25, 0, -.75, i * .25, 0, .75, -.75, 0, i * .25, .75, 0, i * .25);
  const floor = new T.LineSegments(new T.BufferGeometry().setAttribute("position", new T.Float32BufferAttribute(grid, 3)), new T.LineBasicMaterial({color: 0x463d66}));
  const ball = new T.SphereGeometry(.018, 12, 8), dots = {};
  const inks = [0xf3c05f, 0xf2effa].map(color => new T.MeshBasicMaterial({color, depthTest: false, transparent: true}));
  scene.add(root, floor, new T.HemisphereLight(0xffffff, 0x8070a0, 2), sun);

  /** Turns a bone so that, in the world, it is its resting self turned by q. */
  function turnTo(k, q) {
    const o = B[k];
    if (!o) return;
    o.parent.updateWorldMatrix(true, false);
    o.quaternion.copy(o.parent.getWorldQuaternion(new T.Quaternion()).invert().multiply(q).multiply(rest[k].q));
    o.updateWorldMatrix(false, true);
  }
  /** Points a bone at the next joint. `base` is how the body is turned there, so the bone doesn't roll. */
  function aim(k, next, way, base) {
    if (!B[k] || !B[next] || way.lengthSq() < 1e-8) return;
    const from = rest[next].p.clone().sub(rest[k].p).applyQuaternion(base).normalize();
    turnTo(k, new T.Quaternion().setFromUnitVectors(from, way.clone().normalize()).multiply(base));
  }
  function pose(J, turns, h) {
    const yaw = Q(turns.hip || [0, turns.yaw || 0, 0]), hips = V(J.hip);
    if (!B) { root.scale.setScalar(h); root.position.set(hips.x, hips.y - .53 * h, hips.z); root.quaternion.copy(yaw); return }
    root.scale.setScalar(h);
    // A model's legs may be longer or shorter than yours: squats and steps are scaled to fit them.
    const fit = (rest.hips.p.y - ankle) / (.53 - .039), foot = s => { const p = V(J[s + "_foot"]); p.y = ankle * h + (p.y - .039 * h) * fit; return p };
    turnTo("hips", yaw);
    const want = new T.Vector3(hips.x, ankle * h + (hips.y - .039 * h) * fit, hips.z);
    B.hips.position.copy(B.hips.parent.worldToLocal(want)); B.hips.updateWorldMatrix(false, true);
    const chest = turns.chest ? Q(turns.chest) : yaw;
    aim("spine", B.neck ? "neck" : "head", V(J.neck).sub(hips), chest);
    turnTo(B.neck ? "neck" : "head", turns.head ? Q(turns.head) : chest);
    const ahead = new T.Vector3(0, 0, 1).applyQuaternion(yaw);
    for (const s of ["left", "right"]) {
      if (B[s + "_hip"] && B[s + "_foot"]) {
        const a = at(B[s + "_hip"]), end = foot(s), l1 = rest[s + "_knee"].p.distanceTo(rest[s + "_hip"].p) * h, l2 = rest[s + "_foot"].p.distanceTo(rest[s + "_knee"].p) * h;
        const line = end.clone().sub(a), d = Math.min(Math.max(line.length(), Math.abs(l1 - l2) + 1e-4), (l1 + l2) * .9999);
        line.normalize(); end.copy(a).addScaledVector(line, d);
        // the knee bends toward where your knee is, or straight ahead
        const hint = V(J[s + "_knee"]).sub(V(J[s + "_hip"]).lerp(V(J[s + "_foot"]), .5)); hint.addScaledVector(ahead, .05 * h);
        hint.addScaledVector(line, -hint.dot(line)).normalize();
        const along = (l1 * l1 - l2 * l2 + d * d) / (2 * d), out = Math.sqrt(Math.max(0, l1 * l1 - along * along));
        const knee = a.clone().addScaledVector(line, along).addScaledVector(hint, out);
        aim(s + "_hip", s + "_knee", knee.clone().sub(a), yaw);
        aim(s + "_knee", s + "_foot", end.sub(knee), yaw);
        turnTo(s + "_foot", turns[s + "_foot"] ? Q(turns[s + "_foot"]) : yaw);
      }
      if (B[s + "_sh"]) {
        aim(s + "_sh", s + "_elbow", V(J[s + "_elbow"]).sub(V(J[s + "_sh"])), chest);
        aim(s + "_elbow", s + "_hand", V(J[s + "_hand"]).sub(V(J[s + "_elbow"])), chest);
      }
    }
  }
  let closed = false;
  return {
    moves: !!B,
    draw(J, turns, S, turn, W, H, ratio) {
      if (closed) return;
      const h = S.config.height;
      pose(J, turns, h);
      const mid = V(J.hip); mid.y = 0; floor.position.copy(mid);
      for (const k in dots) dots[k].visible = false;
      for (const k in S.output) {
        const d = dots[k] ||= (() => { const m = new T.Mesh(ball, inks[0]); m.renderOrder = 9; scene.add(m); return m })();
        d.visible = true; d.material = inks[+S.estimated.includes(k)]; d.position.copy(V(S.output[k]));
      }
      gl.setPixelRatio(ratio); gl.setSize(W, H, false);
      cam.aspect = W / H;
      const half = Math.tan(cam.fov * Math.PI / 360), far = Math.max(h * 1.3 / 2 / half, h * 1.25 / 2 / half / cam.aspect);
      cam.position.set(mid.x - Math.sin(turn) * far, h * .5 + far * .17, mid.z + Math.cos(turn) * far);
      cam.lookAt(mid.addScaledVector(UP, h * .5)); cam.updateProjectionMatrix();
      gl.render(scene, cam);
    },
    bones: () => B && Object.fromEntries(Object.entries(B).filter(e => e[1]).map(([k, o]) => [k, at(o).toArray()])),
    close() { closed = true; free(thing); ball.dispose(); inks.forEach(i => i.dispose()); floor.geometry.dispose(); floor.material.dispose(); gl.dispose(); gl.forceContextLoss() },
  };
}
