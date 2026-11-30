// A stationary training wall used by both the desktop preview and immersive WebXR.
const panels = [
  { id: "lock", label: "Virtual lock and tag", x: -.76, y: 1.62 },
  { id: "finish", label: "End simulation", x: 0, y: 1.62 },
  { id: "brief", label: "Virtual assignment", x: .76, y: 1.62 },
  { id: "verify", label: "Simulated energy check", x: -.38, y: 1.19 },
  { id: "stop", label: "Virtual machine stop", x: .38, y: 1.19 },
];
const width = .70, height = .34, wall = -2.4;
const vertex = "attribute vec2 point; uniform mat4 projection, view; uniform vec4 rect; uniform float depth; varying vec2 uv;" +
  "void main(){uv=point+0.5; gl_Position=projection*view*vec4(rect.xy+point*rect.zw,depth,1.);}";
const fragment = "precision mediump float; varying vec2 uv; uniform sampler2D image;" +
  "void main(){gl_FragColor=texture2D(image,uv);}";

function programOf(gl) {
  const program = gl.createProgram();
  for (const [type, source] of [[gl.VERTEX_SHADER, vertex], [gl.FRAGMENT_SHADER, fragment]]) {
    const shader = gl.createShader(type);
    gl.shaderSource(shader, source);
    gl.compileShader(shader);
    if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(shader));
    gl.attachShader(program, shader);
    gl.deleteShader(shader);
  }
  gl.linkProgram(program);
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(program));
  return program;
}

function desktopProjection(aspect) {
  const focal = Math.min(2.38, 1.82 * aspect);
  return new Float32Array([focal / aspect, 0, 0, 0, 0, focal, 0, 0, 0, 0, -1.01, -1, 0, 0, -.2, 0]);
}

function splitLine(text, limit) {
  const lines = [""];
  for (const word of text.split(" ")) {
    if (lines.at(-1).length + word.length > limit && lines.at(-1)) lines.push("");
    lines[lines.length - 1] += (lines.at(-1) ? " " : "") + word;
  }
  return lines;
}

export function setupRoom(canvas, perform, report) {
  const gl = canvas.getContext("webgl", { alpha: false, antialias: true, xrCompatible: true });
  if (!gl) return null;
  const program = programOf(gl);
  const projection = gl.getUniformLocation(program, "projection");
  const view = gl.getUniformLocation(program, "view");
  const rect = gl.getUniformLocation(program, "rect");
  const depth = gl.getUniformLocation(program, "depth");
  const point = gl.getAttribLocation(program, "point");
  const buffer = gl.createBuffer();
  gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-.5,-.5,.5,-.5,-.5,.5,.5,.5]), gl.STATIC_DRAW);
  const desktopView = new Float32Array([1,0,0,0, 0,1,0,0, 0,0,1,0, 0,-1.52,0,1]);
  let session, space, closed = false, complete = new Set(), message = "Select an action to start", finished = false;
  let tiles = [];
  const art = document.createElement("canvas");
  art.width = 512;
  art.height = 256;
  const ink = art.getContext("2d");
  const colors = { wall: "#273845", status: "#111c28", ready: "#235572", done: "#24634b", locked: "#334351" };

  function texture(text, base, font, limit) {
    const image = gl.createTexture();
    ink.fillStyle = base;
    ink.fillRect(0, 0, 512, 256);
    ink.strokeStyle = "#7d9caf";
    ink.lineWidth = 4;
    ink.strokeRect(4, 4, 504, 248);
    ink.font = "700 " + font + "px system-ui";
    ink.fillStyle = "#fff";
    ink.textAlign = "center";
    ink.textBaseline = "middle";
    const lines = splitLine(text, limit).slice(0, 5);
    lines.forEach((line, index) => ink.fillText(line, 256, 128 + (index - (lines.length - 1) / 2) * (font + 9), 470));
    gl.bindTexture(gl.TEXTURE_2D, image);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, true);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, art);
    return image;
  }

  function refreshTextures() {
    tiles.forEach((tile) => gl.deleteTexture(tile.image));
    tiles = [
      { x: 0, y: 1.55, w: 2.9, h: 1.85, z: wall - .05, image: texture("", colors.wall, 42, 32) },
      { x: 0, y: 2.12, w: 2.24, h: .43, z: wall, image: texture(message, colors.status, 34, 32) },
      ...panels.map((panel) => ({ ...panel, w: width, h: height, z: wall, image: texture(
        panel.label, complete.has(panel.id) ? colors.done : finished ? colors.locked : colors.ready, 42, 19,
      ) })),
    ];
  }

  const pointer = texture("+", "#1d3f38", 155, 5);

  function draw(proj, camera, pointers = []) {
    gl.useProgram(program);
    gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
    gl.enableVertexAttribArray(point);
    gl.vertexAttribPointer(point, 2, gl.FLOAT, false, 0, 0);
    gl.uniformMatrix4fv(projection, false, proj);
    gl.uniformMatrix4fv(view, false, camera);
    for (const tile of [...tiles, ...pointers]) {
      gl.uniform4f(rect, tile.x, tile.y, tile.w, tile.h);
      gl.uniform1f(depth, tile.z);
      gl.bindTexture(gl.TEXTURE_2D, tile.image);
      gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
    }
  }

  function clearFrame() {
    gl.clearColor(.045, .075, .105, 1);
    gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
  }

  function desktop() {
    if (session || closed) return;
    gl.bindFramebuffer(gl.FRAMEBUFFER, null);
    gl.viewport(0, 0, canvas.width, canvas.height);
    clearFrame();
    draw(desktopProjection(canvas.width / canvas.height), desktopView);
  }

  function frame(time, xrFrame) {
    const running = xrFrame.session;
    if (session !== running || closed) return;
    running.requestAnimationFrame(frame);
    const pose = xrFrame.getViewerPose(space);
    if (!pose) return;
    const layer = running.renderState.baseLayer;
    const pointers = [];
    if (!finished) for (const source of running.inputSources) {
      const point = pointOnWall(xrFrame, source);
      if (point && Math.abs(point.x) <= 1.45 && point.y >= .62 && point.y <= 2.48) {
        pointers.push({ ...point, w: .055, h: .055, z: wall + .01, image: pointer });
      }
    }
    gl.bindFramebuffer(gl.FRAMEBUFFER, layer.framebuffer);
    clearFrame();
    for (const eye of pose.views) {
      const box = layer.getViewport(eye);
      gl.viewport(box.x, box.y, box.width, box.height);
      draw(eye.projectionMatrix, eye.transform.inverse.matrix, pointers);
    }
  }

  function pointOnWall(frame, source) {
    const pose = frame.getPose(source.targetRaySpace, space);
    if (!pose) return null;
    const ray = pose.transform.matrix;
    if (ray[10] <= 0.001) return null;
    const distance = (ray[14] - wall) / ray[10];
    if (distance < 0) return null;
    return { x: ray[12] - ray[8] * distance, y: ray[13] - ray[9] * distance };
  }

  function select(event) {
    const point = pointOnWall(event.frame, event.inputSource);
    if (finished || !point) return;
    const { x, y } = point;
    const target = panels.find((panel) => Math.abs(panel.x - x) <= width / 2 && Math.abs(panel.y - y) <= height / 2);
    if (target) perform(target.id);
  }

  async function enter() {
    if (session || closed) return;
    const running = await navigator.xr.requestSession("immersive-vr", { requiredFeatures: ["local-floor"] });
    session = running;
    running.addEventListener("end", () => {
      session = undefined;
      if (!closed) desktop();
    }, { once: true });
    try {
      if (closed) return await running.end();
      await gl.makeXRCompatible();
      running.updateRenderState({ baseLayer: new XRWebGLLayer(running, gl) });
      space = await running.requestReferenceSpace("local-floor");
      running.addEventListener("select", select);
      running.requestAnimationFrame(frame);
      report("Point a controller at a virtual panel and select.");
    } catch (error) {
      await running.end().catch(() => {});
      throw error;
    }
  }

  refreshTextures();
  desktop();
  return {
    enter,
    update(steps, text, ended) {
      complete = new Set(steps);
      message = text;
      finished = ended;
      refreshTextures();
      desktop();
    },
    close() {
      closed = true;
      session?.end().catch(() => {});
      tiles.forEach((tile) => gl.deleteTexture(tile.image));
      gl.deleteTexture(pointer);
      gl.deleteBuffer(buffer);
      gl.deleteProgram(program);
    },
  };
}
