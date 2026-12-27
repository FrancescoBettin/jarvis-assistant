// Il reattore: una sfera di energia fatta di puntini, sospesa sopra un pavimento olografico.
//
// Tutto quello che si muove significa qualcosa: i puntini si radunano con il caricamento; a riposo la
// sfera respira; quando ascolta si raccoglie e diventa oro; mentre pensa si attorciglia, viola; quando
// parla è arancio. La voce la deforma con onde che scendono dall'alto. I punti più luminosi sono i
// ricordi: si accendono quelli che c'entrano con la risposta.
//
// È tutto nello spazio: la vista segue tilt e ondeggia piano da sé.

const HISTORY = 48;
const DOTS = 12_000;
const MAX_MEMORIES = 64;
const EYE = 3.2; // distanza di chi guarda, in raggi del reattore
const TONES = { listening: "#ffc94d", thinking: "#9d6bff", speaking: "#ff8a2b" };

const QUAD = `#version 300 es
void main() {
  vec2 corner = vec2(gl_VertexID & 1, gl_VertexID >> 1) * 4. - 1.;
  gl_Position = vec4(corner, 0., 1.);
}`;

const ROOM = `#version 300 es
precision highp float;
uniform vec2 uCenter;
uniform float uScale, uTime, uPower, uLevel;
uniform vec3 uColor;
uniform mat3 uView;
out vec4 color;

const float EYE = ${EYE.toFixed(1)};

void main() {
  vec2 p = (gl_FragCoord.xy - uCenter) / uScale;
  float r = length(p);
  float px = 1. / uScale;

  // La luce della sfera si perde nella stanza, e al centro si addensa
  vec3 light = vec3(.008, .043, .09) + uColor * exp(-r * r * .9) * (.04 + .1 * uPower + .1 * uLevel);
  float beat = 1. + .12 * sin(uTime * 1.7) + 1.4 * uLevel;
  light += mix(uColor, vec3(1.), .25) * uPower * beat * (.2 * exp(-r * r * 9.) + .22 * exp(-r * r * 60.));

  // Pavimento: una griglia che scorre piano verso chi guarda
  if (p.y < -.02) {
    float t = -1.25 / p.y;
    vec2 ground = vec2(p.x * t, EYE - EYE * t);
    float faint = exp(min(ground.y, 0.) * .28) * (.05 + .12 * uPower) * smoothstep(.02, .3, -p.y);
    ground.x += uView[2].x * ground.y;
    vec2 cells = (ground + vec2(0., uTime * .12)) * 1.6;
    vec2 thin = vec2(1.6 * t * px, 1.6 * EYE * 1.25 * px / (p.y * p.y));  // un pixel, in caselle
    vec2 lines = smoothstep(.5 - 1.5 * thin, vec2(.5), abs(fract(cells) - .5)) * clamp(1.2 - thin * 3., 0., 1.);
    light += uColor * max(lines.x, lines.y) * faint;
  }

  // Un'ombra di rumore evita le bande nelle sfumature
  float noise = fract(sin(dot(gl_FragCoord.xy, vec2(12.9898, 78.233))) * 43758.5453) - .5;
  color = vec4(light + noise / 255., 1.);
}`;

// La forma dell'energia, uguale per i puntini e per i ricordi
const SHAPE = `#version 300 es
uniform vec2 uCenter, uSize;
uniform float uScale, uTime, uSpin, uPower, uGather, uSpeak, uListen, uThink, uDot;
uniform float uHistory[${HISTORY}];
uniform vec3 uColor;
uniform mat3 uView;
out vec4 vColor;

const float RADIUS = .72;

/** Il punto i di n, distribuiti in modo uniforme su una sfera. */
vec3 spread(float i, float n) {
  float y = 1. - 2. * (i + .5) / n;
  float around = i * 2.39996323;
  return vec3(sqrt(1. - y * y) * vec2(cos(around), sin(around)), y).xzy;
}

/** Un movimento morbido e mai uguale, tra -1 e 1. */
float flow(vec3 p) {
  return (sin(p.x * 1.7 + 1.6 * sin(p.y * 1.3 + p.z)) + sin(p.y * 1.9 + 1.6 * sin(p.z * 1.1 + p.x))
    + sin(p.z * 1.6 + 1.6 * sin(p.x * 1.7 + p.y))) / 3.;
}

/** La voce a una certa altezza: la più recente in alto. */
float heard(float y) {
  float at = (.5 - .5 * y) * ${HISTORY - 1}.;
  int i = int(at);
  return mix(uHistory[i], uHistory[min(i + 1, ${HISTORY - 1})], fract(at));
}

/** Di quanto la superficie si solleva in una direzione. */
float lift(vec3 d) {
  float slow = flow(d * 1.5 + uTime * .35);
  float quick = flow(d * 4.2 - uTime * 1.1);
  float voice = heard(d.y);
  return .055 * slow
    + uThink * (.09 * quick + .05 * slow)
    + uListen * (voice * (.08 + .13 * quick) - .1)
    + uSpeak * voice * (.08 + .19 * quick);
}

/** Gira su sé stessa; mentre pensa, ogni fascia a modo suo. */
vec3 swirl(vec3 p, float y) {
  float a = uSpin + uThink * 1.3 * sin(y * 3.2 + uTime * .9);
  p.xz = mat2(cos(a), -sin(a), sin(a), cos(a)) * p.xz;
  float tilt = .32;
  p.yz = mat2(cos(tilt), -sin(tilt), sin(tilt), cos(tilt)) * p.yz;
  return p;
}

void show(vec3 p, float size, vec3 color, float alpha) {
  p = uView * p;
  float close = ${EYE.toFixed(1)} / (${EYE.toFixed(1)} - p.z);
  gl_Position = vec4((uCenter + p.xy * close * uScale) / uSize * 2. - 1., 0., 1.);
  gl_PointSize = uDot * size * close * close;
  // Quelli dietro sono più fiochi: è questo a dare il volume
  float front = smoothstep(-.85, .85, p.z);
  vColor = vec4(color * alpha * (.18 + .82 * front) * (.1 + .9 * uPower), 1.);
}`;

const ENERGY = `${SHAPE}
void main() {
  float i = float(gl_VertexID);
  vec3 d = spread(i, ${DOTS}.);
  float chance = fract(sin(i * 12.9898) * 43758.5453);
  float other = fract(sin(i * 78.233) * 12543.123);
  float up = lift(d);
  float radius = RADIUS + up;
  float alpha = .95, size = 1.75;
  if (chance > .94) {  // qualcuno si stacca e sale via
    float gone = fract(other + uTime * (.05 + .07 * chance));
    radius += .3 * gone * (1. + uSpeak);
    alpha *= 1.3 * (1. - gone) * smoothstep(0., .15, gone);
  } else if (chance > .8) {  // altri si agitano dentro
    radius *= .25 + .7 * other + .06 * sin(uTime * (.7 + other) + i);
    alpha *= .75;
  } else {
    radius += (other - .5) * .022;  // la superficie ha un po' di spessore
  }
  // Prima del caricamento sono sparsi
  radius *= mix(1.25 + 1.1 * other, 1., uGather);
  float peak = smoothstep(-.03, .16, up);
  vec3 color = mix(uColor, mix(uColor, vec3(1.), .4), peak);
  size *= 1. + .7 * peak + .8 * step(.985, other);
  show(swirl(d * radius, d.y), size, color, alpha * (.7 + .7 * peak) * (.35 + .65 * uGather));
}`;

const MEMORY = `${SHAPE}
uniform float uCount;
uniform float uGlow[${MAX_MEMORIES}];
void main() {
  float glow = uGlow[gl_VertexID];
  vec3 d = spread(float(gl_VertexID), uCount);
  vec3 p = swirl(d * (RADIUS + lift(d) + .02 + .08 * glow), d.y);
  show(p, 4.5 + 12. * glow, mix(uColor, vec3(1.), .6 + .4 * glow), .8 + glow);
}`;

const DOT = `#version 300 es
precision highp float;
in vec4 vColor;
out vec4 color;
void main() {
  float d = length(gl_PointCoord - .5) * 2.;
  color = vec4(vColor.rgb * (1. - smoothstep(.3, 1., d)), 1.);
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

/** La rotazione della scena, per colonne: l'ultima è dove guarda il reattore. */
function lookAt([x, y], time) {
  const yaw = 0.42 * x + 0.14 * Math.sin(time * 0.4);
  const pitch = 0.32 * y + 0.08 * Math.cos(time * 0.31);
  const [c, s, C, S] = [Math.cos(yaw), Math.sin(yaw), Math.cos(pitch), Math.sin(pitch)];
  return [c, 0, -s, s * S, C, c * S, s * C, -S, c * C];
}

/** Disegna su canvas (grande quanto la finestra) il reattore, centrato sull'elemento place. */
export function createReactor(canvas, place) {
  const glow = new Float32Array(MAX_MEMORIES);
  const target = {
    state: "offline",
    loaded: 0,
    level: 0,
    memories: 0, // quanti sono
    tilt: [0, 0], // dove guarda, da -1 a 1: verso destra e verso il basso
    /** Accende un ricordo, che poi si spegne piano. */
    recall: (i) => i < MAX_MEMORIES && (glow[i] = 1),
  };
  const gl = canvas.getContext("webgl2", { alpha: false, antialias: false });
  if (!gl) return target; // senza WebGL il pannello funziona, solo senza reattore

  const room = program(gl, QUAD, ROOM);
  const energy = program(gl, ENERGY, DOT);
  const memory = program(gl, MEMORY, DOT);

  const own = () => getComputedStyle(document.documentElement).getPropertyValue("--arc").trim();
  const rgb = (hex) => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255);
  const color = rgb(own());
  const calm = matchMedia("(prefers-reduced-motion: reduce)");
  const history = new Float32Array(HISTORY);
  const now = { time: 0, spin: 0, gather: 0, power: 0, level: 0, listen: 0, think: 0, speak: 0 };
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
    const pace = calm.matches ? 0.1 : 1;
    now.time += elapsed * pace;
    ease("gather", on ? 1 : off ? 0.7 : target.loaded, 1.8);
    ease("power", on ? 1 : target.state === "starting" ? 0.25 + 0.5 * target.loaded : 0.12, 2.5);
    ease("listen", +(target.state === "listening"), 6);
    ease("think", +(target.state === "thinking"), 3);
    ease("speak", +(target.state === "speaking"), 6);
    now.spin += elapsed * pace * (0.14 + 0.9 * now.think + 0.15 * now.speak);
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

    const view = lookAt(target.tilt, calm.matches ? 0 : now.time);
    const ratio = Math.min(devicePixelRatio, 1.5);
    const width = Math.round(innerWidth * ratio);
    const height = Math.round(innerHeight * ratio);
    if (canvas.width !== width || canvas.height !== height) {
      canvas.width = width;
      canvas.height = height;
      gl.viewport(0, 0, width, height);
    }
    const box = place.getBoundingClientRect();
    const center = [(box.left + box.width / 2) * ratio, height - (box.top + box.height / 2) * ratio];
    const scale = (Math.min(box.width, box.height) / 2) * ratio * 1.04;

    gl.disable(gl.BLEND);
    use(room);
    gl.drawArrays(gl.TRIANGLES, 0, 3);

    gl.enable(gl.BLEND);
    gl.blendFunc(gl.ONE, gl.ONE);
    dots(energy, DOTS);
    const memories = Math.min(target.memories, MAX_MEMORIES);
    if (memories)
      dots(memory, memories, (u) => {
        gl.uniform1f(u.uCount, memories);
        gl.uniform1fv(u.uGlow, glow);
      });

    function use({ program, uniforms: u }) {
      gl.useProgram(program);
      gl.uniform2fv(u.uCenter, center);
      gl.uniformMatrix3fv(u.uView, false, view);
      gl.uniform1f(u.uScale, scale);
      gl.uniform3fv(u.uColor, color);
      gl.uniform1f(u.uTime, now.time);
      gl.uniform1f(u.uPower, now.power);
      gl.uniform1f(u.uLevel, now.level);
    }

    function dots(kind, count, set = () => {}) {
      const u = kind.uniforms;
      use(kind);
      gl.uniform2f(u.uSize, width, height);
      gl.uniform1f(u.uDot, Math.max(1.1, scale / 220));
      gl.uniform1f(u.uSpin, now.spin);
      gl.uniform1f(u.uGather, now.gather);
      gl.uniform1f(u.uListen, now.listen);
      gl.uniform1f(u.uThink, now.think);
      gl.uniform1f(u.uSpeak, now.speak);
      gl.uniform1fv(u.uHistory, history);
      set(u);
      gl.drawArrays(gl.POINTS, 0, count);
    }
  }
  requestAnimationFrame(draw);
  return target;
}
