// L'inclinazione della scena, che dà la profondità: segue il mouse sul PC e la mano sul telefono.
//
// Va da -1 a 1 e arriva al reattore, e allo stile come --tilt-x e --tilt-y.

const REACH = 25; // gradi: quanto va inclinato il telefono per arrivare in fondo
const SETTLE = 0.02; // quanto in fretta il modo in cui si tiene il telefono diventa quello dritto

const between = (low, value, high) => Math.max(low, Math.min(value, high));

export function followTilt(reactor) {
  if (matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  const goal = [0, 0];
  const now = [0, 0];
  let moving = false;
  let last;

  function step(at) {
    const elapsed = between(0, (at - last) / 1000, 0.1);
    last = at;
    moving = false;
    for (const i of [0, 1]) {
      now[i] += (goal[i] - now[i]) * (1 - Math.exp(-elapsed * 5));
      if (Math.abs(goal[i] - now[i]) > 0.002) moving = true;
      document.documentElement.style.setProperty(i ? "--tilt-y" : "--tilt-x", now[i].toFixed(3));
    }
    reactor.tilt = now;
    if (moving) requestAnimationFrame(step); // arrivati, non si lavora più
  }

  function lean(x, y) {
    goal[0] = between(-1, x, 1);
    goal[1] = between(-1, y, 1);
    if (moving) return;
    moving = true;
    last = performance.now();
    requestAnimationFrame(step);
  }

  addEventListener("pointermove", ({ pointerType, clientX, clientY }) => {
    if (pointerType === "mouse") lean((clientX / innerWidth) * 2 - 1, (clientY / innerHeight) * 2 - 1);
  });
  document.documentElement.addEventListener("pointerleave", () => lean(0, 0));

  // Su iPhone servirebbe un permesso apposta: lì il reattore ondeggia soltanto
  let straight = null; // come si sta tenendo il telefono
  addEventListener("deviceorientation", ({ beta, gamma }) => {
    if (beta === null || gamma === null) return; // un PC senza sensori
    const held = [gamma, beta];
    if (!straight || held.some((angle, i) => Math.abs(angle - straight[i]) > 60)) straight = held;
    straight = straight.map((angle, i) => angle + (held[i] - angle) * SETTLE);
    lean((held[0] - straight[0]) / REACH, (held[1] - straight[1]) / REACH);
  });
}
