(() => {
  "use strict";

  const canvas = document.getElementById("sakura");
  const button = document.getElementById("petal-toggle");
  const ctx = canvas && canvas.getContext("2d");
  if (!ctx || !button) return;

  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
  let width = 0;
  let height = 0;
  let petals = [];
  let frame = null;
  let last = 0;
  let choice = null;

  try {
    choice = localStorage.getItem("sakura");
  } catch {}

  const enabled = () => (choice ? choice === "on" : !reducedMotion.matches);
  const random = (min, max) => min + Math.random() * (max - min);

  function createPetal(startAbove) {
    return {
      x: random(0, width),
      y: startAbove ? random(-height * 0.2, -10) : random(0, height),
      size: random(6, 10),
      speed: random(25, 55),
      drift: random(-8, 20),
      angle: random(0, Math.PI * 2),
      spin: random(-1.2, 1.2),
      phase: random(0, Math.PI * 2),
      alpha: random(0.45, 0.8),
    };
  }

  function resize() {
    const ratio = Math.min(window.devicePixelRatio || 1, 2);
    width = window.innerWidth;
    height = window.innerHeight;
    canvas.width = width * ratio;
    canvas.height = height * ratio;
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0);

    const count = width < 768 ? 14 : 36;
    while (petals.length < count) petals.push(createPetal(false));
    petals.length = count;
  }

  function drawPetal(p) {
    ctx.save();
    ctx.translate(p.x, p.y);
    ctx.rotate(p.angle);
    ctx.scale(1, 0.5 + Math.abs(Math.sin(p.phase)) * 0.5);
    ctx.globalAlpha = p.alpha;
    ctx.fillStyle = "#f4a7bb";
    ctx.beginPath();
    ctx.moveTo(0, p.size);
    ctx.bezierCurveTo(-p.size, p.size * 0.3, -p.size * 0.7, -p.size, -p.size * 0.2, -p.size * 0.8);
    ctx.lineTo(0, -p.size * 0.5);
    ctx.lineTo(p.size * 0.2, -p.size * 0.8);
    ctx.bezierCurveTo(p.size * 0.7, -p.size, p.size, p.size * 0.3, 0, p.size);
    ctx.fill();
    ctx.restore();
  }

  function tick(now) {
    const delta = Math.max(0, Math.min((now - last) / 1000, 0.05));
    last = now;
    ctx.clearRect(0, 0, width, height);

    for (let i = 0; i < petals.length; i += 1) {
      const p = petals[i];
      p.phase += delta * 1.5;
      p.angle += p.spin * delta;
      p.y += p.speed * delta;
      p.x += (p.drift + Math.sin(p.phase) * 18) * delta;
      if (p.y > height + 10 || p.x > width + 20 || p.x < -20) {
        petals[i] = createPetal(true);
      }
      drawPetal(petals[i]);
    }
    frame = requestAnimationFrame(tick);
  }

  function update() {
    const on = enabled();
    cancelAnimationFrame(frame);
    ctx.clearRect(0, 0, width, height);
    button.setAttribute("aria-pressed", String(on));
    button.querySelector("span").textContent = on ? "Petals on" : "Petals off";
    if (on) {
      last = performance.now();
      frame = requestAnimationFrame(tick);
    }
  }

  button.addEventListener("click", () => {
    choice = enabled() ? "off" : "on";
    try {
      localStorage.setItem("sakura", choice);
    } catch {}
    update();
  });

  window.addEventListener("resize", resize);
  reducedMotion.addEventListener("change", update);
  resize();
  update();
})();