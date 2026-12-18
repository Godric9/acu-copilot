"use strict";
// Behind the name on the first page: characters that show only where the mouse has just been.
// The mouse paints a trail that flows and fades; where the trail is, a slow drifting light shows through as text.
// When the mouse is still, or on a touch screen, a slow invisible cursor wanders instead.
// Hidden with reduced motion or without WebGL 2. Paused off screen and once the trail has faded.

const CHARACTERS = " .:-+x*#%@"; // faintest to densest; the first is drawn as empty space
const CELL = 10; // width of one character cell in CSS pixels; cells are 1.6 times as tall
const INTRO = 2.4; // seconds of the opening sweep from left to right
const IDLE_AFTER = 1800; // milliseconds of a still mouse before the wandering cursor comes back

const VERT = `#version 300 es
in vec2 aPos;
out vec2 vUv;
void main() {
  vUv = aPos * 0.5 + 0.5;
  gl_Position = vec4(aPos, 0.0, 1.0);
}
`;

const HEAD = `#version 300 es
precision highp float;
in vec2 vUv;
out vec4 o;
`;

const COPY = `${HEAD}
uniform sampler2D uTexture;
void main() { o = texture(uTexture, vUv); }`;

const BLUR = `${HEAD}
uniform sampler2D uTexture;
uniform vec2 uDelta;
void main() {
  vec4 c = texture(uTexture, vUv) * 0.1633;
  vec2 d = uDelta;
  c += (texture(uTexture, vUv - d) + texture(uTexture, vUv + d)) * 0.1531; d += uDelta;
  c += (texture(uTexture, vUv - d) + texture(uTexture, vUv + d)) * 0.12245; d += uDelta;
  c += (texture(uTexture, vUv - d) + texture(uTexture, vUv + d)) * 0.0918; d += uDelta;
  c += (texture(uTexture, vUv - d) + texture(uTexture, vUv + d)) * 0.051;
  o = c;
}`;

// The trail: velocity in xy, two weights in zw, pushed along its own flow by a blurred copy.
const PAINT = `${HEAD}
uniform sampler2D uLow, uPrev;
uniform vec2 uTexel;
uniform vec4 uFrom, uTo; // xy: pixels, z: radius, w: weight
uniform float uPush;
uniform vec3 uFade; // velocity, weight 1, weight 2
uniform vec2 uVel;
vec2 segment(vec2 p, vec2 a, vec2 b) {
  vec2 pa = p - a, ba = b - a;
  float h = clamp(dot(pa, ba) / max(dot(ba, ba), 1e-6), 0.0, 1.0);
  return vec2(length(pa - ba * h), h);
}
void main() {
  vec2 s = segment(gl_FragCoord.xy, uFrom.xy, uTo.xy);
  vec2 rw = mix(uFrom.zw, uTo.zw, s.y);
  float d = (1.0 - smoothstep(-0.01, max(rw.x, 1e-4), s.x)) * step(1e-4, rw.x);
  vec2 push = (0.5 - texture(uLow, vUv).xy) * uPush;
  vec4 data = texture(uPrev, vUv + push * uTexel);
  data.xy -= 0.5;
  vec4 delta = (uFade.xxyz - 1.0) * data;
  delta += vec4(uVel * d, rw.yy * d);
  delta.zw = sign(delta.zw) * max(vec2(0.004), abs(delta.zw));
  data += delta;
  data.xy += 0.5;
  o = clamp(data, 0.0, 1.0);
}`;

// The characters: wherever the trail is, the light picks a character of the ramp and one of three colours.
const TEXT = `#version 300 es
precision highp float;
uniform vec2 uRes;
uniform vec2 uCell;
uniform float uTime;
uniform sampler2D uPaint;
uniform sampler2D uLow;
uniform sampler2D uAtlas;
uniform float uCount;
uniform vec3 uC0;
uniform vec3 uC1;
uniform vec3 uC2;
out vec4 outColor;

float hash(vec2 p) {
  vec3 p3 = fract(vec3(p.xyx) * 0.1031);
  p3 += dot(p3, p3.yzx + 33.33);
  return fract((p3.x + p3.y) * p3.z);
}
float noise(vec2 p) {
  vec2 i = floor(p), f = fract(p);
  vec2 u = f * f * (3.0 - 2.0 * f);
  return mix(mix(hash(i), hash(i + vec2(1.0, 0.0)), u.x), mix(hash(i + vec2(0.0, 1.0)), hash(i + vec2(1.0, 1.0)), u.x), u.y);
}
float fbm(vec2 p) {
  float v = 0.0, a = 0.5;
  for (int i = 0; i < 4; i++) { v += a * noise(p); p *= 2.02; a *= 0.5; }
  return v;
}

void main() {
  vec2 fc = vec2(gl_FragCoord.x, uRes.y - gl_FragCoord.y);
  vec2 cell = floor(fc / uCell);
  vec2 local = fract(fc / uCell);
  vec2 centre = (cell + 0.5) * uCell / uRes;
  vec2 uv = vec2(centre.x, 1.0 - centre.y);

  vec4 paint = texture(uPaint, uv);
  float weight = (paint.z + paint.w) * 0.5;
  float reveal = smoothstep(0.003, 0.05, weight);
  if (reveal < 0.02) discard;
  vec4 low = texture(uLow, uv);
  vec2 flow = (0.5 - low.xy) * 2.0 * (low.z + low.w) * 0.5;
  float age = clamp(low.z - low.w, 0.0, 1.0);

  vec2 q = (centre - flow * vec2(0.08, -0.08)) * vec2(uRes.x / uRes.y, 1.0) * 2.6;
  float light = fbm(q + vec2(uTime * 0.04, -uTime * 0.03) + age * 0.8 + fbm(q * 1.4 - uTime * 0.02));
  light = smoothstep(0.2, 0.85, light);

  float tick = floor(uTime * 1.5 + hash(cell) * 7.0);
  float jitter = hash(cell + tick * 17.31) - 0.5;
  float blank = step(hash(cell * 1.7 + tick * 3.13), 0.22);
  float level = clamp(light * 0.8 + reveal * 0.35 + jitter * 0.3, 0.0, 0.999);
  float glyph = texture(uAtlas, vec2((floor(level * uCount) + local.x) / uCount, local.y)).a;

  vec3 ink = mix(uC0, uC1, smoothstep(0.2, 0.6, level));
  ink = mix(ink, uC2, smoothstep(0.65, 0.95, level));
  float a = glyph * (1.0 - blank) * reveal * (0.25 + 0.55 * light);
  outColor = vec4(ink * a, a);
}
`;

function rgb(hex) {
  const h = hex.trim().replace("#", "");
  const n = parseInt(h.length === 3 ? [...h].map((c) => c + c).join("") : h, 16);
  return [((n >> 16) & 255) / 255, ((n >> 8) & 255) / 255, (n & 255) / 255];
}

function field(canvas) {
  if (matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  const gl = canvas.getContext("webgl2", { premultipliedAlpha: true, antialias: false });
  if (!gl || gl.isContextLost() || !gl.getExtension("EXT_color_buffer_float")) return;
  const look = getComputedStyle(canvas); // the colours and the font come from site.css
  const colors = ["--field-0", "--field-1", "--field-2"].map((name) => rgb(look.getPropertyValue(name)));
  const font = look.getPropertyValue("--mono");

  const compile = (type, source) => {
    const shader = gl.createShader(type);
    gl.shaderSource(shader, source);
    gl.compileShader(shader);
    return shader;
  };
  const vertex = compile(gl.VERTEX_SHADER, VERT);
  const program = (source) => {
    const p = gl.createProgram();
    gl.attachShader(p, vertex);
    gl.attachShader(p, compile(gl.FRAGMENT_SHADER, source));
    gl.bindAttribLocation(p, 0, "aPos");
    gl.linkProgram(p);
    const u = {};
    for (let k = 0; k < gl.getProgramParameter(p, gl.ACTIVE_UNIFORMS); k++) {
      const name = gl.getActiveUniform(p, k).name;
      u[name] = gl.getUniformLocation(p, name);
    }
    return { p, u };
  };
  const P = { copy: program(COPY), blur: program(BLUR), paint: program(PAINT), text: program(TEXT) };
  if (!gl.getProgramParameter(P.text.p, gl.LINK_STATUS)) return; // a driver that refuses the shader: no field, the page stays

  // One triangle that covers the whole canvas.
  gl.bindVertexArray(gl.createVertexArray());
  gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
  gl.enableVertexAttribArray(0);
  gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);
  gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);

  gl.useProgram(P.text.p);
  gl.uniform1f(P.text.u.uCount, CHARACTERS.length);
  gl.uniform3f(P.text.u.uC0, ...colors[0]);
  gl.uniform3f(P.text.u.uC1, ...colors[1]);
  gl.uniform3f(P.text.u.uC2, ...colors[2]);

  // A paint target starts still: velocity 0.5, no weight.
  const made = [];
  const target = (w, h) => {
    const tex = gl.createTexture();
    gl.bindTexture(gl.TEXTURE_2D, tex);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA16F, w, h, 0, gl.RGBA, gl.HALF_FLOAT, null);
    const fbo = gl.createFramebuffer();
    gl.bindFramebuffer(gl.FRAMEBUFFER, fbo);
    gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, tex, 0);
    gl.viewport(0, 0, w, h);
    gl.clearColor(0.5, 0.5, 0, 0);
    gl.clear(gl.COLOR_BUFFER_BIT);
    const t = { tex, fbo, w, h };
    made.push(t);
    return t;
  };
  const draw = (dest) => {
    gl.viewport(0, 0, dest ? dest.w : canvas.width, dest ? dest.h : canvas.height);
    gl.bindFramebuffer(gl.FRAMEBUFFER, dest ? dest.fbo : null);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
  };
  const bind = (unit, tex) => {
    gl.activeTexture(gl.TEXTURE0 + unit);
    gl.bindTexture(gl.TEXTURE_2D, tex);
    return unit;
  };

  const atlas = gl.createTexture();
  let W = 1, H = 1, curr = null, prev = null, low = null, lowTmp = null;
  const brush = { x: 0, y: 0, px: 0, py: 0 };
  const from = [0, 0, 0, 0], to = [0, 0, 0, 0], vel = [0, 0];
  let lifted = true, idle = 0, source = "";

  function resize() {
    W = Math.max(1, canvas.clientWidth);
    H = Math.max(1, canvas.clientHeight);
    const dpr = Math.min(devicePixelRatio || 1, 1.5);
    canvas.width = Math.round(W * dpr);
    canvas.height = Math.round(H * dpr);
    gl.useProgram(P.text.p);
    gl.uniform2f(P.text.u.uRes, canvas.width, canvas.height);
    gl.uniform2f(P.text.u.uCell, CELL * dpr, CELL * 1.6 * dpr);
    // The characters, white on clear, one per cell of a strip: the shader colours them.
    const cw = Math.round(CELL * dpr * 2), ch = Math.round(CELL * 1.6 * dpr * 2);
    const strip = document.createElement("canvas");
    strip.width = cw * CHARACTERS.length;
    strip.height = ch;
    const pen = strip.getContext("2d");
    pen.fillStyle = "#fff";
    pen.font = `500 ${ch * 0.62}px ${font}`;
    pen.textAlign = "center";
    pen.textBaseline = "middle";
    [...CHARACTERS].forEach((c, k) => pen.fillText(c, k * cw + cw / 2, ch / 2));
    gl.bindTexture(gl.TEXTURE_2D, atlas);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, strip);
    // The paint at a quarter of the size, its blurred copy at an eighth.
    for (const t of made.splice(0)) { gl.deleteTexture(t.tex); gl.deleteFramebuffer(t.fbo); }
    curr = target(Math.max(16, Math.round(W / 4)), Math.max(16, Math.round(H / 4)));
    prev = target(curr.w, curr.h);
    low = target(Math.max(8, Math.round(W / 8)), Math.max(8, Math.round(H / 8)));
    lowTmp = target(low.w, low.h);
    vel[0] = vel[1] = 0;
    lifted = true;
  }

  // One step of the paint: the brush grows with speed, the trail fades faster once it rests,
  // and a blurred copy steers the next step. `least` is a smallest radius, `linger` stretches the fades.
  function step(dt, down, least, linger) {
    const f = dt * 60;
    const moved = Math.hypot(brush.x - brush.px, brush.y - brush.py);
    idle = moved > 0.5 ? 0 : idle + dt;
    const radius = ((down ? Math.max(70 * Math.min(moved / 90, 1), least) : 0) / H) * curr.h;
    const fade = Math.min(Math.max((idle - 0.25) * 2, 0), 1);
    const keep = 1 / linger;
    from.splice(0, 4, ...to);
    to.splice(0, 4, (brush.x / W) * curr.w, (1 - brush.y / H) * curr.h, radius, 1);
    if (lifted && down) { from.splice(0, 4, ...to); lifted = false; } // a fresh stroke starts where the brush is
    if (!down) lifted = true;
    const damp = Math.pow(0.8, f);
    vel[0] = vel[0] * damp + (to[0] - from[0]) * dt * 0.8;
    vel[1] = vel[1] * damp + (to[1] - from[1]) * dt * 0.8;
    brush.px = brush.x;
    brush.py = brush.y;

    [curr, prev] = [prev, curr];
    gl.disable(gl.BLEND);
    gl.useProgram(P.paint.p);
    const u = P.paint.u;
    gl.uniform1i(u.uPrev, bind(0, prev.tex));
    gl.uniform1i(u.uLow, bind(1, low.tex));
    gl.uniform2f(u.uTexel, 1 / curr.w, 1 / curr.h);
    gl.uniform4f(u.uFrom, ...from);
    gl.uniform4f(u.uTo, ...to);
    gl.uniform1f(u.uPush, 22);
    gl.uniform3f(u.uFade, Math.pow(0.96 - fade * 0.06, f), Math.pow(0.92 - fade * 0.1, f * keep), Math.pow(0.75 - fade * 0.1, f * keep));
    gl.uniform2f(u.uVel, vel[0], vel[1]);
    draw(curr);
    gl.useProgram(P.copy.p);
    gl.uniform1i(P.copy.u.uTexture, bind(0, curr.tex));
    draw(low);
    gl.useProgram(P.blur.p);
    for (let k = 0; k < 2; k++) {
      gl.uniform1i(P.blur.u.uTexture, bind(0, low.tex));
      gl.uniform2f(P.blur.u.uDelta, 1 / low.w, 0);
      draw(lowTmp);
      gl.uniform1i(P.blur.u.uTexture, bind(0, lowTmp.tex));
      gl.uniform2f(P.blur.u.uDelta, 0, 1 / low.h);
      draw(low);
    }
  }

  function show(t) {
    gl.bindFramebuffer(gl.FRAMEBUFFER, null);
    gl.viewport(0, 0, canvas.width, canvas.height);
    gl.clearColor(0, 0, 0, 0);
    gl.clear(gl.COLOR_BUFFER_BIT);
    gl.enable(gl.BLEND);
    gl.useProgram(P.text.p);
    gl.uniform1f(P.text.u.uTime, t);
    gl.uniform1i(P.text.u.uPaint, bind(0, curr.tex));
    gl.uniform1i(P.text.u.uLow, bind(1, low.tex));
    gl.uniform1i(P.text.u.uAtlas, bind(2, atlas));
    gl.drawArrays(gl.TRIANGLES, 0, 3);
  }

  resize();
  // The canvas draws the characters itself: the font must be loaded first.
  document.fonts.load(`500 16px ${font}`).then(() => resize(), () => {});
  new ResizeObserver(() => { resize(); wake(); }).observe(canvas);

  // The mouse listens on the whole window, so the text on top of the canvas does not block it.
  const pointer = { x: 0, y: 0, on: false, movedAt: -Infinity };
  addEventListener("pointermove", (e) => {
    if (e.pointerType !== "mouse") return;
    const r = canvas.getBoundingClientRect();
    pointer.x = e.clientX - r.left;
    pointer.y = e.clientY - r.top;
    pointer.on = pointer.x >= 0 && pointer.y >= 0 && pointer.x <= r.width && pointer.y <= r.height;
    pointer.movedAt = performance.now();
    if (pointer.on) wake();
  }, { passive: true });
  document.addEventListener("pointerleave", () => { pointer.on = false; }); // coming back elsewhere draws no line across

  let level = 0, raf = 0, running = false, visible = false, busyUntil = 0, last = performance.now(), start = -1;
  function frame(now) {
    const dt = Math.min(1 / 20, Math.max(1 / 240, (now - last) / 1000));
    last = now;
    if (start < 0) start = now;
    const t = (now - start) / 1000;
    // Which brush is down: the real mouse, the opening sweep, or the wandering cursor.
    let down = false, least = 0, linger = 1, next = "";
    const active = pointer.on && now - pointer.movedAt < IDLE_AFTER;
    if (active) {
      [brush.x, brush.y, down, next] = [pointer.x, pointer.y, true, "mouse"];
    } else if (t < INTRO) {
      const k = t / INTRO, e = 1 - (1 - k) ** 2;
      [brush.x, brush.y] = [W * (-0.1 + 1.2 * e), H * (0.42 + 0.1 * Math.sin(k * Math.PI * 2))];
      [down, least, linger, next] = [t > 0.05, 40, 3, "sweep"];
    } else {
      level += ((now - pointer.movedAt > IDLE_AFTER ? 1 : 0) - level) * (1 - Math.exp(-dt * 0.8));
      const tw = t * 2.2;
      [brush.x, brush.y] = [W * (0.5 + 0.42 * Math.sin(tw * 0.21) * Math.cos(tw * 0.07)), H * (0.5 + 0.34 * Math.sin(tw * 0.29 + 1.3))];
      [down, least, linger, next] = [level > 0.05, 34 * level, 3, "wander"];
    }
    if (active) level = 0; // the real mouse takes over at once; the wander eases back in after it rests
    if (next !== source) { lifted = true; brush.px = brush.x; brush.py = brush.y; source = next; }
    if (down) busyUntil = now + 3000;
    if (now < busyUntil) {
      step(dt, down, least, linger);
      show(t);
    } else {
      gl.bindFramebuffer(gl.FRAMEBUFFER, null);
      gl.clearColor(0, 0, 0, 0);
      gl.clear(gl.COLOR_BUFFER_BIT);
    }
    if (visible) raf = requestAnimationFrame(frame);
    else running = false;
  }
  function wake() {
    if (running || !visible) return;
    running = true;
    last = performance.now();
    raf = requestAnimationFrame(frame);
  }
  // Off screen the loop stops; coming back starts it again.
  new IntersectionObserver(([e]) => {
    visible = e.isIntersecting;
    if (visible) wake();
    else { cancelAnimationFrame(raf); running = false; }
  }).observe(canvas);
}

for (const canvas of document.querySelectorAll("canvas.field")) field(canvas);
