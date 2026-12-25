// Il reattore: dieci bobine attorno a un nucleo, dentro una sfera olografica.
//
// Tutto quello che si muove significa qualcosa: le bobine si accendono con il caricamento e si
// rincorrono mentre Jarvis pensa; la corona di barre è il volume della voce, dal più recente in
// alto al più vecchio in basso; la sfera si gonfia quando parla. Il colore è quello di Jarvis a
// riposo, oro quando ascolta e arancio quando parla. Le orbite accelerano mentre pensa, e i punti
// luminosi sulla sfera sono i ricordi: si accendono quelli che c'entrano con la risposta.

const HISTORY = 48;
const COILS = 10;
const ORBITS = 3;
const ORBIT_DOTS = 520;
const MAX_MEMORIES = 64;
const TONES = { listening: "#ffc94d", speaking: "#ff8a2b" };

const QUAD = `#version 300 es
void main() {
  vec2 corner = vec2(gl_VertexID & 1, gl_VertexID >> 1) * 4. - 1.;
  gl_Position = vec4(corner, 0., 1.);
}`;

const CORE = `#version 300 es
precision highp float;
uniform vec2 uCenter;
uniform float uScale, uTime, uLit, uPower, uLevel, uListen, uThink, uSpeak;
uniform float uHistory[${HISTORY}];
uniform vec3 uColor;
out vec4 color;

const float TAU = 6.2831853;
float px;

float band(float distance, float halfWidth) {
  return 1. - smoothstep(halfWidth - px, halfWidth + px, abs(distance));
}

float arc(float angle, float from, float length) {
  return step(fract((angle - from) / TAU), length / TAU);
}

void main() {
  vec2 p = (gl_FragCoord.xy - uCenter) / uScale;
  float r = length(p);
  float angle = atan(p.x, p.y);  // da in alto, in senso orario
  px = 1. / uScale;
  vec3 ice = vec3(.86, .95, 1.);
  vec3 tint = mix(uColor, ice, uListen * .15);

  // Fondo: la luce del reattore si perde nella stanza
  vec3 light = vec3(.008, .043, .09) + uColor * exp(-r * r * .9) * (.05 + .13 * uPower + .1 * uLevel);

  // Bobine
  float sector = angle / TAU * ${COILS}.;
  float index = mod(floor(sector + .5), ${COILS}.);
  float along = (fract(sector + .5) - .5) * TAU / ${COILS}. * r;
  vec2 q = abs(vec2(along, r - .3)) - vec2(.062, .046) + .012;
  float box = length(max(q, 0.)) + min(max(q.x, q.y), 0.) - .012;
  float coil = 1. - smoothstep(-px, px, box);
  float outline = band(box, px);
  float lit = clamp(uLit - index, 0., 1.);
  float chase = pow(.5 + .5 * cos(TAU * (index / ${COILS}. - uTime * .8)), 5.);
  float winding = .72 + .28 * smoothstep(-.3, .3, sin(along * 420.));
  float glow = lit * mix(.42 + .3 * uListen + .8 * uLevel, .12 + 1.1 * chase, uThink);
  light += tint * coil * winding * glow;
  light += tint * outline * (.25 + .6 * lit);
  light += tint * lit * glow * exp(-max(box, 0.) * 26.) * .45 * (1. - coil);

  // Nucleo
  float beat = 1. + .05 * sin(uTime * 1.7) + 1.1 * uLevel;
  light += mix(tint, ice, .75) * uPower * (1. - smoothstep(.085, .125, r)) * .8;
  light += mix(tint, ice, .3) * uPower * exp(-r * r * 38.) * .75 * beat;
  light += tint * band(r - .165, .005) * (.3 + .6 * uPower);
  light += tint * band(r - .195, .0015) * .5;
  light += tint * band(r - .395, .0025) * (.35 + .4 * uPower);

  // Corona di tacche
  float tick = fract(angle / TAU * 120. + .5) - .5;
  float major = step(abs(fract(angle / TAU * 12. + .5) - .5), .05);
  float notch = band(tick * TAU / 120. * r, px * .8) * step(.425, r) * step(r, .44 + .012 * major);
  light += tint * notch * (.35 + .4 * major) * (.3 + .7 * uPower);

  // Voce
  float half_ = abs(angle) / 3.1415927 * ${HISTORY}.;
  float volume = uHistory[int(min(half_, ${HISTORY - 1}.))];
  float bar = band((fract(half_) - .5) * TAU / ${HISTORY * 2}. * r, .0085);
  float reach = .475 + volume * .2;
  float voice = max(uListen, uSpeak);
  light += mix(tint, ice, volume * .5) * bar * step(.47, r) * (1. - smoothstep(reach, reach + px * 2., r)) * voice;

  // Archi esterni
  float turn = uTime * .1;
  float block = step(fract((angle - turn) / TAU * 90.), .72);
  light += tint * band(r - .845, .016) * block * (arc(angle, turn, 1.5) + arc(angle, turn + 3.1, 1.)) * .55 * uPower;
  light += tint * band(r - .885, .007) * (arc(angle, -turn * 1.6, 2.2) + arc(angle, 3.4 - turn * 1.6, .7)) * .65 * uPower;
  light += tint * band(r - .925, .0014) * (.12 + .3 * uPower);
  float degree = band((fract(angle / TAU * 72. + .5) - .5) * TAU / 72. * r, px * .8);
  light += tint * degree * step(.925, r) * step(r, .945) * (.12 + .4 * uPower);

  // Linee verso i riquadri, ai due lati
  float side = abs(p.x);
  float fade = exp(-max(side - .95, 0.) * .9) * (.1 + .45 * uPower);
  for (float i = -1.; i < 2.; i++) {
    float from = sqrt(.945 * .945 - .09 * i * i);
    light += tint * band(p.y - .3 * i, px * .7) * step(from, side) * fade;
    light += tint * (1. - smoothstep(.009, .009 + px * 2., length(vec2(side - from, p.y - .3 * i)))) * fade * 1.6;
  }

  // Un'ombra di rumore evita le bande nelle sfumature
  float noise = fract(sin(dot(gl_FragCoord.xy, vec2(12.9898, 78.233))) * 43758.5453) - .5;
  color = vec4(light + noise / 255., 1.);
}`;

// Porta un punto della sfera di raggio 1 al suo posto, girando con le altre
const PLACE = `
uniform vec2 uCenter, uSize;
uniform float uScale, uTime, uPower, uLevel, uSpeak, uListen, uDot;
uniform vec3 uColor;
out vec4 vColor;

void show(vec3 p, float size, vec3 color, float alpha) {
  gl_Position = vec4((uCenter + p.xy * uScale) / uSize * 2. - 1., 0., 1.);
  gl_PointSize = uDot * size;
  // Davanti al reattore i punti si diradano, per non sporcarlo
  vColor = vec4(color * uPower * alpha * smoothstep(.38, .62, length(p.xy)), 1.);
}

vec3 onSphere(vec3 at, out float depth) {
  float turn = uTime * .16;
  vec3 p = at;
  p.xz = mat2(cos(turn), -sin(turn), sin(turn), cos(turn)) * p.xz;
  float tilt = .38;
  p.yz = mat2(cos(tilt), -sin(tilt), sin(tilt), cos(tilt)) * p.yz;
  float ripple = sin(at.y * 9. - uTime * 5.) * sin(at.x * 7. + uTime * 3.);
  float radius = .73 * (.86 + .14 * uPower) + .05 * uSpeak - .04 * uListen;
  p *= radius + uLevel * uSpeak * (.07 + .07 * ripple);
  depth = p.z / radius * .5 + .5;
  return p;
}`;

const SPHERE = `#version 300 es
in vec3 aPoint;
${PLACE}
void main() {
  float depth;
  vec3 p = onSphere(aPoint, depth);
  show(p, 1. + depth, uColor * 1.15, .12 + .6 * depth * depth);
}`;

// Tre anelli inclinati, ciascuno con due perle che lo percorrono
const ORBIT = `#version 300 es
uniform float uOrbit;
${PLACE}
void main() {
  int ring = gl_VertexID / ${ORBIT_DOTS};
  int dot_ = gl_VertexID % ${ORBIT_DOTS};
  float k = float(ring);
  bool pearl = dot_ < 2;
  float along = pearl ? uOrbit * (1.1 + .3 * k) + float(dot_) * 3.14159 + k : float(dot_) / ${ORBIT_DOTS}. * 6.2831853;
  float tilt = vec3(1.15, 1.32, .98)[ring];
  float turn = vec3(.5, 2.4, 4.3)[ring] + uOrbit * vec3(.13, -.1, .08)[ring];
  float radius = .8 - .04 * k;
  vec3 p = vec3(cos(along), sin(along), 0.) * radius;
  p.yz = mat2(cos(tilt), sin(tilt), -sin(tilt), cos(tilt)) * p.yz;
  p.xy = mat2(cos(turn), sin(turn), -sin(turn), cos(turn)) * p.xy;
  float depth = p.z / radius * .5 + .5;
  vec3 color = mix(uColor, vec3(1.), pearl ? .7 : .15);
  show(p, (pearl ? 7. : 1.1) * (.7 + .6 * depth), color, pearl ? .35 + .65 * depth : .1 + .4 * depth);
}`;

const MEMORY = `#version 300 es
uniform float uCount;
uniform float uGlow[${MAX_MEMORIES}];
${PLACE}
void main() {
  float i = float(gl_VertexID);
  float glow = uGlow[gl_VertexID];
  float y = 1. - 2. * (i + .5) / uCount;  // spirale che riempie la sfera in modo uniforme
  float around = i * 2.39996;
  float depth;
  vec3 p = onSphere(vec3(sqrt(1. - y * y) * cos(around), y, sqrt(1. - y * y) * sin(around)), depth);
  show(p, 3.5 + 2. * depth + 11. * glow, mix(uColor, vec3(1.), .55 + .4 * glow), .25 + .55 * depth + glow);
}`;

const DOT = `#version 300 es
precision highp float;
in vec4 vColor;
out vec4 color;
void main() {
  float d = length(gl_PointCoord - .5) * 2.;
  color = vec4(vColor.rgb * (1. - smoothstep(.4, 1., d)), 1.);
}`;

function program(gl, vertex, fragment) {
  const result = gl.createProgram();
  for (const [type, source] of [[gl.VERTEX_SHADER, vertex], [gl.FRAGMENT_SHADER, fragment]]) {
    const shader = gl.createShader(type);
    gl.shaderSource(shader, source);
    gl.compileShader(shader);
    gl.attachShader(result, shader);
    if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) console.error(gl.getShaderInfoLog(shader));
  }
  gl.linkProgram(result);
  const uniforms = {};
  for (let i = 0; i < gl.getProgramParameter(result, gl.ACTIVE_UNIFORMS); i++) {
    const name = gl.getActiveUniform(result, i).name.replace("[0]", "");
    uniforms[name] = gl.getUniformLocation(result, name);
  }
  return { program: result, uniforms };
}

/** Punti lungo meridiani e paralleli di una sfera di raggio 1. */
function spherePoints() {
  const points = [];
  const add = (lat, lon) =>
    points.push(Math.cos(lat) * Math.cos(lon), Math.sin(lat), Math.cos(lat) * Math.sin(lon));
  for (let m = 0; m < 18; m++)
    for (let i = 1; i < 110; i++) add((i / 110 - 0.5) * Math.PI, (m / 18) * 2 * Math.PI);
  for (let k = 1; k < 9; k++) {
    const lat = (k / 9 - 0.5) * Math.PI;
    const count = Math.round(220 * Math.cos(lat));
    for (let i = 0; i < count; i++) add(lat, (i / count) * 2 * Math.PI);
  }
  return new Float32Array(points);
}

/** Disegna su canvas (grande quanto la finestra) il reattore, centrato sull'elemento place. */
export function createReactor(canvas, place) {
  const glow = new Float32Array(MAX_MEMORIES);
  const target = {
    state: "offline",
    loaded: 0,
    level: 0,
    memories: 0, // quanti sono
    /** Accende un ricordo, che poi si spegne piano. */
    recall: (i) => i < MAX_MEMORIES && (glow[i] = 1),
  };
  const gl = canvas.getContext("webgl2", { alpha: false, antialias: false });
  if (!gl) return target; // senza WebGL il pannello funziona, solo senza reattore

  const core = program(gl, QUAD, CORE);
  const sphere = program(gl, SPHERE, DOT);
  const orbit = program(gl, ORBIT, DOT);
  const memory = program(gl, MEMORY, DOT);
  const points = spherePoints();
  gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
  gl.bufferData(gl.ARRAY_BUFFER, points, gl.STATIC_DRAW);
  const location = gl.getAttribLocation(sphere.program, "aPoint");
  gl.enableVertexAttribArray(location);
  gl.vertexAttribPointer(location, 3, gl.FLOAT, false, 0, 0);

  const own = () => getComputedStyle(document.documentElement).getPropertyValue("--arc").trim();
  const rgb = (hex) => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255);
  const color = rgb(own());
  const calm = matchMedia("(prefers-reduced-motion: reduce)");
  const history = new Float32Array(HISTORY);
  const now = { time: 0, lit: 0, power: 0, level: 0, listen: 0, think: 0, speak: 0, orbit: 0 };
  let last = performance.now();
  let sinceHistory = 0;

  function draw(at) {
    requestAnimationFrame(draw);
    if (at - last < 1000 / 65) return; // 60 al secondo bastano anche su schermi più veloci
    const elapsed = Math.min((at - last) / 1000, 0.1);
    last = at;
    const ease = (name, goal, speed) => (now[name] += (goal - now[name]) * (1 - Math.exp(-elapsed * speed)));
    const off = target.state === "offline" || target.state === "off";
    const on = !off && target.state !== "starting";
    now.time += elapsed * (calm.matches ? 0.1 : 1);
    ease("lit", off ? 0 : target.loaded * COILS, 3);
    ease("power", on ? 1 : target.state === "starting" ? 0.12 + 0.3 * target.loaded : 0, 2.5);
    ease("listen", +(target.state === "listening"), 9);
    ease("think", +(target.state === "thinking"), 6);
    ease("speak", +(target.state === "speaking"), 6);
    now.orbit += elapsed * (0.35 + 2.6 * now.think + 0.5 * now.speak) * (calm.matches ? 0.1 : 1);
    rgb(TONES[target.state] ?? own()).forEach((goal, i) => {
      color[i] += (goal - color[i]) * (1 - Math.exp(-elapsed * 5));
    });
    for (let i = 0; i < glow.length; i++) glow[i] *= Math.exp(-elapsed / 5);
    // Il volume percepito cresce come la radice: così si vede anche una voce bassa
    ease("level", Math.min(1, Math.sqrt(target.level) * 1.9), 22);
    for (sinceHistory += elapsed; sinceHistory > 1 / 30; sinceHistory -= 1 / 30) {
      history.copyWithin(1, 0);
      history[0] = now.level;
    }

    const box = place.getBoundingClientRect();
    if (box.bottom < 0) return; // lo copre il resto della pagina

    const ratio = Math.min(devicePixelRatio, 1.5);
    const width = Math.round(innerWidth * ratio);
    const height = Math.round(innerHeight * ratio);
    if (canvas.width !== width || canvas.height !== height) {
      canvas.width = width;
      canvas.height = height;
      gl.viewport(0, 0, width, height);
    }
    const center = [(box.left + box.width / 2) * ratio, height - (box.top + box.height / 2) * ratio];
    const scale = (Math.min(box.width, box.height) / 2) * ratio * 1.04;

    gl.disable(gl.BLEND);
    gl.useProgram(core.program);
    common(core.uniforms);
    gl.uniform1f(core.uniforms.uLit, now.lit);
    gl.uniform1f(core.uniforms.uThink, now.think);
    gl.uniform1fv(core.uniforms.uHistory, history);
    gl.drawArrays(gl.TRIANGLES, 0, 3);

    gl.enable(gl.BLEND);
    gl.blendFunc(gl.ONE, gl.ONE);
    dots(sphere, points.length / 3);
    dots(orbit, ORBITS * ORBIT_DOTS, (u) => gl.uniform1f(u.uOrbit, now.orbit));
    const memories = Math.min(target.memories, MAX_MEMORIES);
    if (memories)
      dots(memory, memories, (u) => {
        gl.uniform1f(u.uCount, memories);
        gl.uniform1fv(u.uGlow, glow);
      });

    function dots({ program, uniforms }, count, set = () => {}) {
      gl.useProgram(program);
      common(uniforms);
      gl.uniform2f(uniforms.uSize, width, height);
      gl.uniform1f(uniforms.uDot, Math.max(1.1, scale / 260));
      set(uniforms);
      gl.drawArrays(gl.POINTS, 0, count);
    }

    function common(u) {
      gl.uniform2fv(u.uCenter, center);
      gl.uniform1f(u.uScale, scale);
      gl.uniform3fv(u.uColor, color);
      gl.uniform1f(u.uTime, now.time);
      gl.uniform1f(u.uPower, now.power);
      gl.uniform1f(u.uLevel, now.level);
      gl.uniform1f(u.uListen, now.listen);
      gl.uniform1f(u.uSpeak, now.speak);
    }
  }
  requestAnimationFrame(draw);
  return target;
}
