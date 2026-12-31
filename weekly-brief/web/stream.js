// 배경: 수많은 소식이 평행하게 흐르고, 그중 '달라진' 몇 줄만 방향을 바꾸며 빛난다.
const Stream = (() => {
  const cv = document.getElementById("stream"), c = cv.getContext("2d");
  const still = matchMedia("(prefers-reduced-motion: reduce)").matches;
  let w, h, lines, mouse = {x: -999, y: -999}, energy = 0, target = 0, dim = 1, dimTo = 1, frame = 0, base = "150,170,200", k = 1, waves = [];
  const NIGHT = ["94,240,192", "130,172,255", "94,240,192", "130,172,255"], DAY = ["0,140,108", "36,80,184", "0,140,108", "36,80,184"];
  let hues = NIGHT;
  function size() {
    const r = Math.min(devicePixelRatio || 1, 2); w = innerWidth; h = innerHeight;
    cv.width = w * r; cv.height = h * r; c.setTransform(r, 0, 0, r, 0, 0);
    lines = Array.from({length: Math.ceil(h / 24)}, (_, i) => ({y: i * 24 + 8, hot: i % 11 === 5, hue: Math.floor(i / 11) % 4, jump: (i % 22 === 5 ? -1 : 1) * (50 + (i * 37) % 60), at: .5 + ((i * 53) % 40) / 100, p: (i * 97 % 100) / 100, v: .0007 + (i * 31 % 10) / 14000}));
  }
  const bend = (l, x, t) => {
    const s = 1 / (1 + Math.exp(-(x / w - l.at) * 24)), near = Math.exp(-((x - mouse.x) ** 2 + (l.y - mouse.y) ** 2) / 16000);
    let push = 0;
    for (const v of waves) { const d = Math.hypot(x - v.x, l.y - v.y), age = (t - v.t) / 1000; push += Math.sin((d - age * 620) / 34) * 15 * Math.exp(-(((d - age * 620) / 95) ** 2)) * Math.max(0, 1 - age / 1.9); }
    return l.y + push + (l.hot ? l.jump * s : 0) + Math.sin(x / 210 + t / 1700 + l.y) * (1.5 + energy * 7) + near * (l.y - mouse.y) * .5;
  };
  function draw(t = 0) {
    energy += (target - energy) * .04; dim += (dimTo - dim) * .05;
    c.clearRect(0, 0, w, h); waves = waves.filter(v => t - v.t < 1900);
    for (const l of lines) {
      const hot = hues[l.hue];
      c.beginPath();
      for (let x = -10; x <= w + 14; x += 14) c.lineTo(x, bend(l, x, t));
      if (l.hot) { const g = c.createLinearGradient(0, 0, w, 0); g.addColorStop(0, `rgba(${base},${.07 * k})`); g.addColorStop(Math.max(0, l.at - .1), `rgba(${base},${.1 * k})`); g.addColorStop(Math.min(1, l.at + .1), `rgba(${hot},${.34 * dim})`); g.addColorStop(1, `rgba(${hot},${.12 * dim})`); c.strokeStyle = g; c.lineWidth = 1.5; }
      else { c.strokeStyle = `rgba(${base},${.05 * k * dim})`; c.lineWidth = 1; }
      c.stroke();
      if (still) continue;
      l.p = (l.p + l.v * (1 + energy * 7)) % 1;
      if (l.hot || energy > .15) { const x = l.p * w, y = bend(l, x, t); c.beginPath(); c.arc(x, y, l.hot ? 2.6 : 1.5, 0, 7); c.fillStyle = l.hot && x / w > l.at ? `rgb(${hot})` : `rgba(${base},.7)`; c.globalAlpha = dim; c.fill(); c.globalAlpha = 1; }
    }
    if (!still) frame = requestAnimationFrame(draw);
  }
  addEventListener("resize", () => { size(); if (still) draw(); });
  addEventListener("pointermove", e => { mouse = {x: e.clientX, y: e.clientY}; });
  addEventListener("pointerdown", e => { if (!still) waves = [...waves.slice(-3), {x: e.clientX, y: e.clientY, t: performance.now()}]; });
  document.addEventListener("visibilitychange", () => { cancelAnimationFrame(frame); if (!document.hidden) draw(performance.now()); });
  size(); draw();
  return {wave: () => { if (!still) waves.push({x: w / 2, y: h * .45, t: performance.now()}); }, look: v => { [base, hues, k] = v === "light" ? ["60,84,120", DAY, 1.7] : ["170,186,220", NIGHT, 1.15]; if (still) draw(); }, busy: on => { target = on ? 1 : 0; }, quiet: on => { dimTo = on ? 0 : 1; }};
})();
