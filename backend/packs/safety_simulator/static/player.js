// VR room player: draws a room.json (see backend/packs/safety_simulator/rooms.py) with three.js, on a desktop
// browser (drag to look, WASD / arrows to walk, click to select) and in a VR headset over WebXR (controller ray or
// hand pinch to select, left thumbstick to walk, right thumbstick to turn).
//
// The player never scores anything. It only reports "the trainee selected object X" through onSelect(); the
// server decides whether that was right (the device does not even know which object a step needs).
//
//   const player = createPlayer(element, room, { onSelect: (objectId) => ..., fileUrl: (path) => url, headers })
//   await player.ready              // 3D model files loaded (or failed: see player.errors)
//   player.flash(objectId, true)    // green (right) / red (wrong) pulse on an object
//   player.setHud(["Step 2 of 8", "Stop the conveyor"])   // text panel in VR (desktop pages show their own)
//   if (await player.vrSupported()) player.enterVR()
//   player.dispose()
import * as THREE from "three";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";

const EYE = 1.6;                    // desktop eye height (m); in VR the headset gives the real height
const MARGIN = 0.35;                // keep the viewer this far from the walls
const WALK = 1.6;                   // m/s
const HOVER = new THREE.Color("#4fc3f7");
const RIGHT = new THREE.Color("#2ecc71");
const WRONG = new THREE.Color("#e74c3c");

export function createPlayer(container, room, options = {}) {
  const { onSelect = () => {}, fileUrl = (p) => p, headers = {}, interactive = true } = options;
  const [W, H, D] = room.scene.environment.size;
  const env = room.scene.environment;

  // ------------------------------------------------------------------ renderer, scene, camera
  const renderer = new THREE.WebGLRenderer({ antialias: true });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  renderer.xr.enabled = true;
  renderer.xr.setReferenceSpaceType("local-floor");
  renderer.domElement.style.display = "block";
  renderer.domElement.style.touchAction = "none";
  renderer.domElement.setAttribute("aria-label", room.title);
  container.appendChild(renderer.domElement);

  const scene = new THREE.Scene();
  scene.background = new THREE.Color(env.walls).multiplyScalar(0.55);
  const rig = new THREE.Group();                         // moves the viewer (desktop walk, VR thumbstick)
  const camera = new THREE.PerspectiveCamera(70, 1, 0.05, 200);
  rig.add(camera);
  scene.add(rig);

  scene.add(new THREE.HemisphereLight(0xffffff, 0x404040, 1.6 * env.light));
  scene.add(new THREE.AmbientLight(0xffffff, 0.45 * env.light));          // ceiling and back faces not black
  const sun = new THREE.DirectionalLight(0xffffff, 1.4 * env.light);
  sun.position.set(W * 0.3, H * 2, D * 0.4);
  scene.add(sun);

  // floor, walls (inside of a box), a faint grid so distances are readable
  const floor = new THREE.Mesh(new THREE.PlaneGeometry(W, D), new THREE.MeshStandardMaterial({ color: env.floor }));
  floor.rotation.x = -Math.PI / 2;
  scene.add(floor);
  const walls = new THREE.Mesh(new THREE.BoxGeometry(W, H, D),
    new THREE.MeshStandardMaterial({ color: env.walls, side: THREE.BackSide }));
  walls.position.y = H / 2 - 0.02;                       // box bottom just below the floor: no flicker ("z-fighting")
  scene.add(walls);
  const grid = new THREE.GridHelper(Math.max(W, D), Math.round(Math.max(W, D)), 0x000000, 0x000000);
  grid.material.opacity = 0.08;
  grid.material.transparent = true;
  grid.position.y = 0.002;
  scene.add(grid);

  // ------------------------------------------------------------------ room objects
  const objects = new Map();                             // id -> { root, materials, def }
  const pickable = [];                                    // meshes the ray may hit
  const errors = [];
  const loader = new GLTFLoader();
  loader.setRequestHeader(headers);
  const pending = [];

  function material(color) {
    return new THREE.MeshStandardMaterial({ color, roughness: 0.65, metalness: 0.1 });
  }

  function panelTexture(def) {
    const [w, h] = def.size;
    const canvas = document.createElement("canvas");
    canvas.width = 512;
    canvas.height = Math.max(64, Math.round(512 * h / w));
    const g = canvas.getContext("2d");
    g.fillStyle = def.color;
    g.fillRect(0, 0, canvas.width, canvas.height);
    g.fillStyle = "#1d2329";
    g.font = "bold 30px system-ui, sans-serif";
    let y = 52;
    for (const para of String(def.text || "").split("\n")) {
      let line = "";
      for (const word of para.split(" ")) {
        const next = line ? line + " " + word : word;
        if (g.measureText(next).width > canvas.width - 48 && line) {
          g.fillText(line, 24, y); y += 38; line = word;
        } else line = next;
      }
      g.fillText(line, 24, y); y += 46;
      g.font = "28px system-ui, sans-serif";
    }
    const texture = new THREE.CanvasTexture(canvas);
    texture.colorSpace = THREE.SRGBColorSpace;
    texture.anisotropy = 4;
    return texture;
  }

  function place(root, def) {
    root.position.set(...def.position);
    root.rotation.y = THREE.MathUtils.degToRad(def.rotation_y || 0);
    root.userData.objectId = def.id;
    scene.add(root);
  }

  function track(def, root) {
    const materials = [];
    root.traverse((node) => {
      if (!node.isMesh) return;
      node.userData.objectId = def.id;
      for (const m of [].concat(node.material)) if (m && m.emissive) materials.push(m);
      if (def.interactive && interactive) pickable.push(node);
    });
    objects.set(def.id, { root, materials, def });
  }

  for (const def of room.scene.objects) {
    const [w, h, d] = def.size;
    let mesh;
    if (def.shape === "box") mesh = new THREE.Mesh(new THREE.BoxGeometry(w, h, d), material(def.color));
    else if (def.shape === "cylinder") mesh = new THREE.Mesh(new THREE.CylinderGeometry(Math.max(w, d) / 2, Math.max(w, d) / 2, h, 32), material(def.color));
    else if (def.shape === "sphere") mesh = new THREE.Mesh(new THREE.SphereGeometry(Math.max(w, h, d) / 2, 32, 16), material(def.color));
    else if (def.shape === "panel") {
      const side = material("#c9ced4");
      const front = new THREE.MeshStandardMaterial({ map: panelTexture(def), roughness: 0.9 });
      mesh = new THREE.Mesh(new THREE.BoxGeometry(w, h, Math.max(d, 0.01)), [side, side, side, side, front, side]);
    } else if (def.shape === "model") {
      const holder = new THREE.Group();                   // placed now, filled when the file arrives
      place(holder, def);
      objects.set(def.id, { root: holder, materials: [], def });
      pending.push(loader.loadAsync(fileUrl(def.model)).then((gltf) => {
        const model = gltf.scene;
        const box = new THREE.Box3().setFromObject(model);
        const size = box.getSize(new THREE.Vector3());
        const scale = Math.min(w / (size.x || 1), h / (size.y || 1), d / (size.z || 1));
        model.scale.setScalar(scale);                       // fit inside the size given in room.json
        const centre = new THREE.Box3().setFromObject(model).getCenter(new THREE.Vector3());
        model.position.sub(centre);
        holder.add(model);
        track(def, holder);
      }).catch((err) => {                                   // keep the room usable: show a grey stand-in box
        errors.push(`${def.id}: ${err.message || err}`);
        holder.add(new THREE.Mesh(new THREE.BoxGeometry(w, h, d), material("#9aa4ae")));
        track(def, holder);
      }));
      continue;
    }
    place(mesh, def);
    track(def, mesh);
  }

  // ------------------------------------------------------------------ labels (hover) and VR text panel
  const label = document.createElement("div");
  Object.assign(label.style, { position: "absolute", pointerEvents: "none", padding: "4px 8px", borderRadius: "6px",
    background: "rgba(20,24,28,.85)", color: "#fff", font: "14px system-ui, sans-serif", display: "none",
    transform: "translate(-50%, -140%)", whiteSpace: "nowrap", zIndex: 2 });
  if (getComputedStyle(container).position === "static") container.style.position = "relative";
  container.appendChild(label);

  function textSprite() {
    const canvas = document.createElement("canvas");
    canvas.width = 1024; canvas.height = 320;
    const texture = new THREE.CanvasTexture(canvas);
    texture.colorSpace = THREE.SRGBColorSpace;
    const mesh = new THREE.Mesh(new THREE.PlaneGeometry(0.75, 0.234),
      new THREE.MeshBasicMaterial({ map: texture, transparent: true, depthTest: false }));
    mesh.renderOrder = 10;
    return { mesh, canvas, texture };
  }
  function drawLines(sprite, lines, small = false) {
    const g = sprite.canvas.getContext("2d");
    g.clearRect(0, 0, sprite.canvas.width, sprite.canvas.height);
    if (!lines.length) { sprite.texture.needsUpdate = true; sprite.mesh.visible = false; return; }
    sprite.mesh.visible = true;
    g.fillStyle = "rgba(18,22,26,.88)";
    g.beginPath(); g.roundRect(8, 8, sprite.canvas.width - 16, sprite.canvas.height - 16, 28); g.fill();
    g.fillStyle = "#fff";
    lines.slice(0, 4).forEach((line, i) => {
      g.font = `${i === 0 && !small ? "bold " : ""}${small ? 54 : 46}px system-ui, sans-serif`;
      g.fillText(String(line).slice(0, 48), 40, 84 + i * 66);
    });
    sprite.texture.needsUpdate = true;
  }
  const hud = textSprite();                               // follows the head in VR
  hud.mesh.visible = false;
  scene.add(hud.mesh);
  const tag = textSprite();                               // object name above the hovered object in VR
  tag.mesh.scale.setScalar(0.5);
  tag.mesh.visible = false;
  scene.add(tag.mesh);
  let hudLines = [];

  // ------------------------------------------------------------------ highlight / flash
  const flashes = new Map();                              // id -> { color, until }
  let hovered = null;

  function tint(id, color, strength) {
    const o = objects.get(id);
    if (!o) return;
    for (const m of o.materials) { m.emissive.copy(color); m.emissiveIntensity = strength; }
  }
  function refreshTints(now) {
    for (const [id] of objects) {
      const f = flashes.get(id);
      if (f && now < f.until) tint(id, f.color, 0.65 * (f.until - now) / 700 + 0.15);
      else {
        if (f) flashes.delete(id);
        tint(id, HOVER, id === hovered ? 0.35 : 0);
      }
    }
  }

  // ------------------------------------------------------------------ picking
  const ray = new THREE.Raycaster();
  function hit() {
    const found = ray.intersectObjects(pickable, false)[0];
    if (!found) return null;
    // something in front of the object (a wall of the room, a non-selectable machine) blocks the ray
    const blocker = ray.intersectObjects([walls, ...nonPickable()], false)[0];
    if (blocker && blocker.distance < found.distance - 1e-3) return null;
    return found;
  }
  let blockers = null;
  function nonPickable() {
    if (!blockers) {
      blockers = [];
      for (const { root, def } of objects.values()) if (!def.interactive) root.traverse((n) => n.isMesh && blockers.push(n));
    }
    return blockers;
  }

  // ------------------------------------------------------------------ desktop controls
  const keys = new Set();
  let yaw = 0, pitch = 0, drag = null;
  const spawn = room.scene.spawn;
  function resetView() {
    rig.position.set(spawn.position[0], 0, spawn.position[2]);
    const dx = spawn.look_at[0] - spawn.position[0], dz = spawn.look_at[2] - spawn.position[2];
    yaw = Math.atan2(-dx, -dz);
    pitch = Math.atan2(spawn.look_at[1] - spawn.position[1], Math.hypot(dx, dz));
    camera.position.set(0, spawn.position[1] || EYE, 0);
  }
  resetView();

  const pointer = new THREE.Vector2();
  function aim(event) {
    const r = renderer.domElement.getBoundingClientRect();
    pointer.set(((event.clientX - r.left) / r.width) * 2 - 1, -((event.clientY - r.top) / r.height) * 2 + 1);
    ray.setFromCamera(pointer, camera);
    const found = hit();
    hovered = found ? found.object.userData.objectId : null;
    if (hovered) {
      label.textContent = objects.get(hovered).def.label;
      label.style.left = (event.clientX - r.left) + "px";
      label.style.top = (event.clientY - r.top) + "px";
      label.style.display = "block";
      renderer.domElement.style.cursor = "pointer";
    } else {
      label.style.display = "none";
      renderer.domElement.style.cursor = drag ? "grabbing" : "grab";
    }
  }
  const el = renderer.domElement;
  const onDown = (e) => { drag = { x: e.clientX, y: e.clientY, moved: 0 }; el.setPointerCapture(e.pointerId); };
  const onMove = (e) => {
    if (drag) {
      const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
      drag.moved += Math.abs(dx) + Math.abs(dy);
      drag.x = e.clientX; drag.y = e.clientY;
      yaw -= dx * 0.005;
      pitch = THREE.MathUtils.clamp(pitch - dy * 0.005, -1.3, 1.3);
    }
    aim(e);
  };
  const onUp = (e) => {
    const click = drag && drag.moved < 6;
    drag = null;
    if (click) { aim(e); if (hovered) select(hovered); }
  };
  const onLeave = () => { hovered = null; label.style.display = "none"; };
  const onKey = (e) => {
    if (e.target && /INPUT|TEXTAREA|SELECT/.test(e.target.tagName)) return;
    const k = e.key.toLowerCase();
    if (["w", "a", "s", "d", "arrowup", "arrowdown", "arrowleft", "arrowright"].includes(k)) {
      e.type === "keydown" ? keys.add(k) : keys.delete(k);
      e.preventDefault();
    }
  };
  el.addEventListener("pointerdown", onDown);
  el.addEventListener("pointermove", onMove);
  el.addEventListener("pointerup", onUp);
  el.addEventListener("pointerleave", onLeave);
  window.addEventListener("keydown", onKey);
  window.addEventListener("keyup", onKey);

  function walk(forward, right, dt, heading) {
    const sin = Math.sin(heading), cos = Math.cos(heading);
    rig.position.x += (-sin * forward + cos * right) * WALK * dt;
    rig.position.z += (-cos * forward - sin * right) * WALK * dt;
    rig.position.x = THREE.MathUtils.clamp(rig.position.x, -W / 2 + MARGIN, W / 2 - MARGIN);
    rig.position.z = THREE.MathUtils.clamp(rig.position.z, -D / 2 + MARGIN, D / 2 - MARGIN);
  }

  // ------------------------------------------------------------------ VR controllers
  const controllers = [0, 1].map((i) => {
    const c = renderer.xr.getController(i);
    const line = new THREE.Line(new THREE.BufferGeometry().setFromPoints([new THREE.Vector3(), new THREE.Vector3(0, 0, -1)]),
      new THREE.LineBasicMaterial({ color: 0xffffff, transparent: true, opacity: 0.8 }));
    line.scale.z = 4;
    line.name = "ray";
    c.add(line);
    c.addEventListener("connected", (e) => { c.userData.source = e.data; line.visible = e.data.targetRayMode !== "gaze"; });
    c.addEventListener("disconnected", () => { c.userData.source = null; });
    c.addEventListener("select", () => { const id = c.userData.hovered; if (id) select(id); });
    rig.add(c);
    return c;
  });
  const tmp = new THREE.Matrix4();
  function aimController(c) {
    tmp.identity().extractRotation(c.matrixWorld);
    ray.ray.origin.setFromMatrixPosition(c.matrixWorld);
    ray.ray.direction.set(0, 0, -1).applyMatrix4(tmp);
    const found = hit();
    c.userData.hovered = found ? found.object.userData.objectId : null;
    c.getObjectByName("ray").scale.z = found ? found.distance : 4;
    return found;
  }
  let turnReady = true;

  // ------------------------------------------------------------------ public actions
  function select(id) {
    if (!interactive) return;
    onSelect(id, objects.get(id)?.def.label || id);
  }

  function setHud(lines) {
    hudLines = (lines || []).filter(Boolean);
    drawLines(hud, renderer.xr.isPresenting ? hudLines : []);
  }

  async function vrSupported() {
    try { return !!(navigator.xr && await navigator.xr.isSessionSupported("immersive-vr")); } catch { return false; }
  }

  let session = null;
  async function enterVR() {
    if (session) return session.end();
    session = await navigator.xr.requestSession("immersive-vr", {
      optionalFeatures: ["local-floor", "bounded-floor", "hand-tracking"],
    });
    session.addEventListener("end", () => {
      session = null;
      camera.position.set(0, spawn.position[1] || EYE, 0);
      drawLines(hud, []);
      tag.mesh.visible = false;
      options.onVRChange?.(false);
    });
    await renderer.xr.setSession(session);
    camera.position.set(0, 0, 0);                         // the headset provides the eye height
    rig.rotation.set(0, yaw, 0);
    drawLines(hud, hudLines);
    options.onVRChange?.(true);
  }

  // ------------------------------------------------------------------ frame loop
  const timer = new THREE.Timer();
  const head = new THREE.Vector3(), ahead = new THREE.Vector3(), target = new THREE.Vector3();
  renderer.setAnimationLoop(() => {
    timer.update();
    const dt = Math.min(timer.getDelta(), 0.1);
    const now = performance.now();
    if (renderer.xr.isPresenting) {
      hovered = null;
      let best = null;
      for (const c of controllers) {
        if (!c.userData.source) continue;
        const found = aimController(c);
        if (found && (!best || found.distance < best.distance)) best = found;
        const pad = c.userData.source.gamepad;
        if (pad && pad.axes.length >= 4) {
          const [x, y] = [pad.axes[2], pad.axes[3]];
          if (c.userData.source.handedness === "left" && Math.hypot(x, y) > 0.2) {
            const dir = new THREE.Vector3(0, 0, -1).transformDirection(renderer.xr.getCamera().matrixWorld);
            walk(-y, x, dt, Math.atan2(-dir.x, -dir.z));
          }
          if (c.userData.source.handedness === "right") {   // snap turn 30 degrees
            if (Math.abs(x) > 0.7 && turnReady) { rig.rotation.y -= Math.sign(x) * Math.PI / 6; turnReady = false; }
            if (Math.abs(x) < 0.3) turnReady = true;
          }
        }
      }
      if (best) {
        hovered = best.object.userData.objectId;
        const box = new THREE.Box3().setFromObject(objects.get(hovered).root);
        tag.mesh.position.set((box.min.x + box.max.x) / 2, box.max.y + 0.12, (box.min.z + box.max.z) / 2);
        if (tag.mesh.userData.id !== hovered) { drawLines(tag, [objects.get(hovered).def.label], true); tag.mesh.userData.id = hovered; }
        tag.mesh.visible = true;
      } else tag.mesh.visible = false;
      // lazy-follow text panel: low, 1.1 m ahead of the eyes. Read matrixWorld directly: three.js computes it with
      // the rig (our position in the room); getWorldPosition() would recompute it without the rig.
      const xrCam = renderer.xr.getCamera();
      head.setFromMatrixPosition(xrCam.matrixWorld);
      ahead.set(0, 0, -1).transformDirection(xrCam.matrixWorld);
      ahead.y = 0; ahead.normalize();
      target.copy(head).addScaledVector(ahead, 1.1); target.y = head.y - 0.38;
      hud.mesh.position.lerp(target, 1 - Math.pow(0.02, dt));
      hud.mesh.lookAt(head);
      tag.mesh.lookAt(head);
    } else {
      const f = (keys.has("w") || keys.has("arrowup") ? 1 : 0) - (keys.has("s") || keys.has("arrowdown") ? 1 : 0);
      const r = (keys.has("d") || keys.has("arrowright") ? 1 : 0) - (keys.has("a") || keys.has("arrowleft") ? 1 : 0);
      if (f || r) walk(f, r, dt, yaw);
      rig.rotation.set(0, yaw, 0);
      camera.rotation.set(pitch, 0, 0);
    }
    refreshTints(now);
    renderer.render(scene, camera);
  });

  function resize() {
    const w = container.clientWidth || 640, h = container.clientHeight || 400;
    camera.aspect = w / h;
    camera.updateProjectionMatrix();
    if (!renderer.xr.isPresenting) renderer.setSize(w, h, false);
    renderer.domElement.style.width = "100%";
    renderer.domElement.style.height = "100%";
  }
  const observer = new ResizeObserver(resize);
  observer.observe(container);
  resize();

  return {
    ready: Promise.allSettled(pending).then(() => { blockers = null; }),
    errors,
    objects,
    flash(id, ok) { flashes.set(id, { color: ok ? RIGHT : WRONG, until: performance.now() + 700 }); },
    setHud,
    vrSupported,
    enterVR,
    resetView,
    select,                                               // keyboard / list alternative to clicking in 3D
    screenPosition(id) {                                  // where an object's centre is on screen (CSS px), for tests
      const o = objects.get(id);
      if (!o) return null;
      const p = new THREE.Box3().setFromObject(o.root).getCenter(new THREE.Vector3()).project(camera);
      const r = renderer.domElement.getBoundingClientRect();
      return { x: r.left + (p.x + 1) / 2 * r.width, y: r.top + (1 - p.y) / 2 * r.height, onScreen: Math.abs(p.x) <= 1 && Math.abs(p.y) <= 1 && p.z < 1 };
    },
    get inVR() { return renderer.xr.isPresenting; },
    dispose() {
      renderer.setAnimationLoop(null);
      observer.disconnect();
      el.removeEventListener("pointerdown", onDown);
      el.removeEventListener("pointermove", onMove);
      el.removeEventListener("pointerup", onUp);
      el.removeEventListener("pointerleave", onLeave);
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("keyup", onKey);
      session?.end();
      scene.traverse((n) => {
        n.geometry?.dispose();
        for (const m of [].concat(n.material || [])) { m.map?.dispose(); m.dispose(); }
      });
      renderer.dispose();
      el.remove();
      label.remove();
    },
  };
}
