"""Built-in HTML game templates (zero AI cost). Each renders to one self-contained file.

Shared shell: HUD with score/best (localStorage), start/game-over overlay, keyboard +
mouse + touch controls, and a strict Content-Security-Policy so a downloaded game can't
make any network requests.
"""

from __future__ import annotations

import html
import re

CSP = (
    "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
    "img-src data: blob:; media-src data: blob:; font-src data:; connect-src 'none'; "
    "form-action 'none'; base-uri 'none'"
)

SHELL = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,user-scalable=no">
<meta http-equiv="Content-Security-Policy" content="__CSP__">
<title>__TITLE__</title>
<style>
:root{--accent:__ACCENT__;--bg:__BG__;--fg:#f5f5f7;--muted:#a0a6b0;--card:rgba(255,255,255,.06)}
*{box-sizing:border-box;margin:0;padding:0}
html,body{height:100%;background:var(--bg);color:var(--fg);font-family:system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;overflow:hidden;touch-action:none;-webkit-user-select:none;user-select:none}
#hud{position:fixed;top:0;left:0;right:0;display:flex;justify-content:space-between;align-items:center;gap:12px;padding:10px 16px;font-weight:700;z-index:2;pointer-events:none;font-size:15px}
#hud .title{opacity:.75;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
#stage{position:fixed;inset:44px 0 26px 0;display:flex;align-items:center;justify-content:center}
canvas{display:block;border-radius:14px;box-shadow:0 10px 40px rgba(0,0,0,.35);background:var(--card);touch-action:none}
#overlay{position:fixed;inset:0;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:16px;background:rgba(0,0,0,.6);backdrop-filter:blur(4px);z-index:5;text-align:center;padding:24px}
#overlay.hidden{display:none}
#overlay h1{font-size:clamp(30px,7vw,58px);color:var(--accent);line-height:1.1}
#overlay p{color:var(--muted);max-width:520px;line-height:1.5;white-space:pre-line}
button{font:inherit;font-weight:700;border:0;border-radius:999px;padding:12px 30px;background:var(--accent);color:#111;cursor:pointer;font-size:18px}
button:active{transform:scale(.97)}
.footer{position:fixed;bottom:6px;width:100%;text-align:center;color:var(--muted);font-size:11px;pointer-events:none;opacity:.7}
__CSS__
</style>
</head>
<body>
<div id="hud"><span class="title">__TITLE__</span><span>Score <b id="score">0</b> &middot; Best <b id="best">-</b></span></div>
<div id="stage">__STAGE__</div>
<div id="overlay"><h1>__TITLE__</h1><p id="msg">__HELP__</p><button id="play">Play</button></div>
<div class="footer">made with ZeroX</div>
<script>
"use strict";
const CFG = { speed: __SPEED__, accent: "__ACCENT__", bg: "__BG__", lowerIsBetter: __LOWER__ };
const KEY = "zeroai-__SLUG__-best";
const $ = (id) => document.getElementById(id);
let score = 0;
let best = null;
try { const raw = localStorage.getItem(KEY); best = raw === null ? null : Number(raw); } catch (e) {}
$("best").textContent = best === null ? "-" : best;
function setScore(v) { score = v; $("score").textContent = v; }
function recordBest(v) {
  const better = best === null || (CFG.lowerIsBetter ? v < best : v > best);
  if (better) { best = v; $("best").textContent = v; try { localStorage.setItem(KEY, String(v)); } catch (e) {} }
  return better;
}
let playing = false;
function showOverlay(title, msg, btn) {
  playing = false;
  $("overlay").classList.remove("hidden");
  $("overlay").querySelector("h1").textContent = title;
  $("msg").textContent = msg;
  $("play").textContent = btn || "Play again";
}
let resume = null; // set by a game to make the overlay button continue instead of restarting
function begin() {
  $("overlay").classList.add("hidden"); playing = true;
  if (resume) { const r = resume; resume = null; r(); } else start();
}
$("play").addEventListener("click", begin);
document.addEventListener("keydown", (e) => {
  if ((e.key === "Enter" || e.key === " ") && !$("overlay").classList.contains("hidden")) { e.preventDefault(); begin(); }
});
function rand(n) { return Math.floor(Math.random() * n); }
function shuffle(a) { for (let i = a.length - 1; i > 0; i--) { const j = rand(i + 1); [a[i], a[j]] = [a[j], a[i]]; } return a; }
__JS__
</script>
</body>
</html>
"""

# Canvas helpers shared by the canvas games
CANVAS_JS = """
const cv = $("c");
const ctx = cv.getContext("2d");
let W = 480, H = 480;
function fit(w, h) {
  W = w; H = h;
  const box = $("stage").getBoundingClientRect();
  const s = Math.min((box.width - 16) / W, (box.height - 16) / H);
  cv.style.width = Math.floor(W * s) + "px";
  cv.style.height = Math.floor(H * s) + "px";
  const d = window.devicePixelRatio || 1;
  cv.width = Math.floor(W * d); cv.height = Math.floor(H * d);
  ctx.setTransform(d, 0, 0, d, 0, 0);
}
function toLocal(clientX, clientY) {
  const r = cv.getBoundingClientRect();
  return { x: (clientX - r.left) * (W / r.width), y: (clientY - r.top) * (H / r.height) };
}
function onSwipe(cb) {
  let sx = 0, sy = 0;
  cv.addEventListener("touchstart", (e) => { const t = e.touches[0]; sx = t.clientX; sy = t.clientY; }, { passive: true });
  cv.addEventListener("touchend", (e) => {
    const t = e.changedTouches[0]; const dx = t.clientX - sx, dy = t.clientY - sy;
    if (Math.max(Math.abs(dx), Math.abs(dy)) < 20) return;
    cb(Math.abs(dx) > Math.abs(dy) ? (dx > 0 ? "right" : "left") : (dy > 0 ? "down" : "up"));
  }, { passive: true });
}
function roundRect(x, y, w, h, r) {
  ctx.beginPath(); ctx.moveTo(x + r, y); ctx.arcTo(x + w, y, x + w, y + h, r); ctx.arcTo(x + w, y + h, x, y + h, r);
  ctx.arcTo(x, y + h, x, y, r); ctx.arcTo(x, y, x + w, y, r); ctx.closePath(); ctx.fill();
}
const DIRKEYS = { ArrowUp: "up", w: "up", W: "up", ArrowDown: "down", s: "down", S: "down",
  ArrowLeft: "left", a: "left", A: "left", ArrowRight: "right", d: "right", D: "right" };
"""

GAMES: dict[str, dict[str, str]] = {}

GAMES["snake"] = {
    "name": "Snake",
    "help": "Eat the food, don't hit the walls or yourself.\nArrows / WASD or swipe.",
    "stage": '<canvas id="c"></canvas>',
    "canvas": "1",
    "js": """
const N = 20, CELL = 24;
let snake, dir, nextDir, food, acc, last, alive;
fit(N * CELL, N * CELL);
addEventListener("resize", () => fit(N * CELL, N * CELL));
function placeFood() {
  do { food = { x: rand(N), y: rand(N) }; } while (snake.some((p) => p.x === food.x && p.y === food.y));
}
function start() {
  snake = [{ x: 10, y: 10 }, { x: 9, y: 10 }, { x: 8, y: 10 }];
  dir = nextDir = { x: 1, y: 0 }; acc = 0; last = performance.now(); alive = true;
  setScore(0); placeFood(); requestAnimationFrame(loop);
}
const DV = { up: { x: 0, y: -1 }, down: { x: 0, y: 1 }, left: { x: -1, y: 0 }, right: { x: 1, y: 0 } };
function turn(name) { const v = DV[name]; if (v && (v.x !== -dir.x || v.y !== -dir.y)) nextDir = v; }
document.addEventListener("keydown", (e) => { if (DIRKEYS[e.key]) { e.preventDefault(); turn(DIRKEYS[e.key]); } });
onSwipe(turn);
function step() {
  dir = nextDir;
  const head = { x: snake[0].x + dir.x, y: snake[0].y + dir.y };
  if (head.x < 0 || head.y < 0 || head.x >= N || head.y >= N || snake.some((p) => p.x === head.x && p.y === head.y)) {
    alive = false; recordBest(score); showOverlay("Game over", "Score: " + score); return;
  }
  snake.unshift(head);
  if (head.x === food.x && head.y === food.y) { setScore(score + 1); placeFood(); } else snake.pop();
}
function draw() {
  ctx.clearRect(0, 0, W, H);
  ctx.fillStyle = "rgba(255,255,255,0.04)";
  for (let i = 0; i < N; i++) for (let j = (i % 2); j < N; j += 2) ctx.fillRect(i * CELL, j * CELL, CELL, CELL);
  ctx.fillStyle = "#ff5c7a"; roundRect(food.x * CELL + 4, food.y * CELL + 4, CELL - 8, CELL - 8, 8);
  snake.forEach((p, i) => { ctx.fillStyle = i === 0 ? CFG.accent : "rgba(255,255,255,0.85)"; roundRect(p.x * CELL + 2, p.y * CELL + 2, CELL - 4, CELL - 4, 6); });
}
function loop(now) {
  if (!alive) return;
  const interval = Math.max(45, 140 / CFG.speed - score * 1.5);
  acc += now - last; last = now;
  while (acc >= interval && alive) { acc -= interval; step(); }
  if (alive) { draw(); requestAnimationFrame(loop); }
}
""",
}

GAMES["pong"] = {
    "name": "Pong",
    "help": "First to 7 wins. Move with the mouse / finger, or W/S and the arrow keys.",
    "stage": '<canvas id="c"></canvas>',
    "canvas": "1",
    "js": """
fit(640, 400);
addEventListener("resize", () => fit(640, 400));
const PH = 80, PW = 12;
let py, ay, ball, keys = {}, mine, theirs, last, running;
cv.addEventListener("mousemove", (e) => { py = toLocal(e.clientX, e.clientY).y - PH / 2; });
cv.addEventListener("touchmove", (e) => { py = toLocal(e.touches[0].clientX, e.touches[0].clientY).y - PH / 2; }, { passive: true });
document.addEventListener("keydown", (e) => { keys[e.key] = true; });
document.addEventListener("keyup", (e) => { keys[e.key] = false; });
function serve(toLeft) {
  const sp = 300 * CFG.speed;
  const a = (Math.random() * 0.8 - 0.4);
  ball = { x: W / 2, y: H / 2, vx: (toLeft ? -1 : 1) * sp * Math.cos(a), vy: sp * Math.sin(a) };
}
function start() { py = ay = H / 2 - PH / 2; mine = theirs = 0; setScore(0); serve(Math.random() < 0.5); last = performance.now(); running = true; requestAnimationFrame(loop); }
function clampP(v) { return Math.max(0, Math.min(H - PH, v)); }
function loop(now) {
  if (!running) return;
  const dt = Math.min(0.033, (now - last) / 1000); last = now;
  if (keys.ArrowUp || keys.w || keys.W) py -= 420 * dt;
  if (keys.ArrowDown || keys.s || keys.S) py += 420 * dt;
  py = clampP(py);
  const aiSpeed = 260 * CFG.speed;
  const target = ball.y - PH / 2;
  ay = clampP(ay + Math.max(-aiSpeed * dt, Math.min(aiSpeed * dt, target - ay)));
  ball.x += ball.vx * dt; ball.y += ball.vy * dt;
  if (ball.y < 6 || ball.y > H - 6) { ball.vy *= -1; ball.y = Math.max(6, Math.min(H - 6, ball.y)); }
  const hit = (px, pyy) => ball.y > pyy - 6 && ball.y < pyy + PH + 6;
  if (ball.vx < 0 && ball.x < 20 + PW && ball.x > 14 && hit(20, py)) { ball.vx = -ball.vx * 1.05; ball.vy += ((ball.y - (py + PH / 2)) / PH) * 260; }
  if (ball.vx > 0 && ball.x > W - 20 - PW && ball.x < W - 14 && hit(W - 20, ay)) { ball.vx = -ball.vx * 1.05; ball.vy += ((ball.y - (ay + PH / 2)) / PH) * 260; }
  if (ball.x < -10) { theirs++; serve(false); }
  if (ball.x > W + 10) { mine++; setScore(mine); serve(true); }
  if (mine >= 7 || theirs >= 7) {
    running = false; recordBest(mine);
    showOverlay(mine >= 7 ? "You win!" : "You lose", mine + " : " + theirs); return;
  }
  ctx.clearRect(0, 0, W, H);
  ctx.fillStyle = "rgba(255,255,255,0.15)";
  for (let y = 10; y < H; y += 28) ctx.fillRect(W / 2 - 2, y, 4, 14);
  ctx.font = "bold 40px system-ui"; ctx.textAlign = "center"; ctx.fillStyle = "rgba(255,255,255,0.35)";
  ctx.fillText(mine, W / 2 - 60, 50); ctx.fillText(theirs, W / 2 + 60, 50);
  ctx.fillStyle = CFG.accent; roundRect(20, py, PW, PH, 6);
  ctx.fillStyle = "#e8e8ea"; roundRect(W - 20 - PW, ay, PW, PH, 6);
  ctx.beginPath(); ctx.arc(ball.x, ball.y, 7, 0, Math.PI * 2); ctx.fill();
  requestAnimationFrame(loop);
}
""",
}

GAMES["breakout"] = {
    "name": "Breakout",
    "help": "Break every brick. Mouse / finger or arrow keys to move. 3 lives.",
    "stage": '<canvas id="c"></canvas>',
    "canvas": "1",
    "js": """
fit(480, 600);
addEventListener("resize", () => fit(480, 600));
const COLS = 8, ROWS = 6, BW = 52, BH = 18, GAP = 6, TOP = 70;
let px, ball, bricks, lives, level, keys = {}, last, running, stuck;
cv.addEventListener("mousemove", (e) => { px = toLocal(e.clientX, e.clientY).x - 45; });
cv.addEventListener("touchmove", (e) => { px = toLocal(e.touches[0].clientX, e.touches[0].clientY).x - 45; }, { passive: true });
cv.addEventListener("click", () => { stuck = false; });
cv.addEventListener("touchend", () => { stuck = false; });
document.addEventListener("keydown", (e) => { keys[e.key] = true; if (e.key === " ") stuck = false; });
document.addEventListener("keyup", (e) => { keys[e.key] = false; });
function build() {
  bricks = [];
  for (let r = 0; r < ROWS; r++) for (let c = 0; c < COLS; c++)
    bricks.push({ x: 18 + c * (BW + GAP), y: TOP + r * (BH + GAP), alive: true, hue: (r * 40 + level * 30) % 360 });
}
function resetBall() { stuck = true; ball = { x: 0, y: 0, vx: 0, vy: 0 }; }
function start() { lives = 3; level = 1; setScore(0); px = W / 2 - 45; build(); resetBall(); last = performance.now(); running = true; requestAnimationFrame(loop); }
function launch() {
  const sp = (330 + level * 25) * CFG.speed;
  const a = -Math.PI / 2 + (Math.random() * 0.8 - 0.4);
  ball.vx = sp * Math.cos(a); ball.vy = sp * Math.sin(a);
}
function loop(now) {
  if (!running) return;
  const dt = Math.min(0.025, (now - last) / 1000); last = now;
  if (keys.ArrowLeft || keys.a) px -= 520 * dt;
  if (keys.ArrowRight || keys.d) px += 520 * dt;
  px = Math.max(0, Math.min(W - 90, px));
  if (stuck) { ball.x = px + 45; ball.y = H - 42; }
  else {
    if (ball.vx === 0 && ball.vy === 0) launch();
    ball.x += ball.vx * dt; ball.y += ball.vy * dt;
    if (ball.x < 7 || ball.x > W - 7) { ball.vx *= -1; ball.x = Math.max(7, Math.min(W - 7, ball.x)); }
    if (ball.y < 7) { ball.vy = Math.abs(ball.vy); }
    if (ball.vy > 0 && ball.y > H - 40 && ball.y < H - 24 && ball.x > px - 4 && ball.x < px + 94) {
      const t = (ball.x - (px + 45)) / 45;
      const sp = Math.hypot(ball.vx, ball.vy);
      ball.vx = sp * Math.sin(t * 1.05); ball.vy = -Math.abs(sp * Math.cos(t * 1.05));
    }
    for (const b of bricks) {
      if (!b.alive) continue;
      if (ball.x > b.x - 6 && ball.x < b.x + BW + 6 && ball.y > b.y - 6 && ball.y < b.y + BH + 6) {
        b.alive = false; setScore(score + 10 * level);
        const fromSide = ball.x < b.x || ball.x > b.x + BW;
        if (fromSide) ball.vx *= -1; else ball.vy *= -1;
        break;
      }
    }
    if (ball.y > H + 10) {
      lives--;
      if (lives <= 0) { running = false; recordBest(score); showOverlay("Game over", "Score: " + score); return; }
      resetBall();
    }
    if (bricks.every((b) => !b.alive)) { level++; build(); resetBall(); }
  }
  ctx.clearRect(0, 0, W, H);
  for (const b of bricks) if (b.alive) { ctx.fillStyle = "hsl(" + b.hue + ",75%,60%)"; roundRect(b.x, b.y, BW, BH, 5); }
  ctx.fillStyle = CFG.accent; roundRect(px, H - 30, 90, 12, 6);
  ctx.fillStyle = "#fff"; ctx.beginPath(); ctx.arc(ball.x, ball.y, 7, 0, Math.PI * 2); ctx.fill();
  ctx.font = "bold 16px system-ui"; ctx.textAlign = "left"; ctx.fillStyle = "rgba(255,255,255,0.7)";
  ctx.fillText("Lives " + "\\u2764".repeat(lives) + "   Level " + level, 16, 34);
  if (stuck) { ctx.textAlign = "center"; ctx.fillText("click / tap / space to launch", W / 2, H / 2 + 80); }
  requestAnimationFrame(loop);
}
""",
}

GAMES["flappy"] = {
    "name": "Flappy",
    "help": "Tap, click, or press Space to flap through the gaps.",
    "stage": '<canvas id="c"></canvas>',
    "canvas": "1",
    "js": """
fit(400, 600);
addEventListener("resize", () => fit(400, 600));
let bird, pipes, last, spawn, running;
const GAPH = 165 / Math.sqrt(CFG.speed);
function flap() { if (running) bird.vy = -360; }
cv.addEventListener("mousedown", flap);
cv.addEventListener("touchstart", (e) => { e.preventDefault(); flap(); }, { passive: false });
document.addEventListener("keydown", (e) => { if (e.key === " " || e.key === "ArrowUp") { e.preventDefault(); flap(); } });
function start() { bird = { x: 110, y: H / 2, vy: 0 }; pipes = []; spawn = 0; setScore(0); last = performance.now(); running = true; requestAnimationFrame(loop); }
function die() { running = false; recordBest(score); showOverlay("Ouch!", "Score: " + score); }
function loop(now) {
  if (!running) return;
  const dt = Math.min(0.03, (now - last) / 1000); last = now;
  bird.vy += 1050 * dt; bird.y += bird.vy * dt;
  spawn -= dt;
  const speed = 150 * CFG.speed;
  if (spawn <= 0) { spawn = 1.55 / CFG.speed; pipes.push({ x: W + 30, top: 70 + Math.random() * (H - 140 - GAPH), passed: false }); }
  for (const p of pipes) {
    p.x -= speed * dt;
    if (!p.passed && p.x + 30 < bird.x) { p.passed = true; setScore(score + 1); }
    const inX = bird.x + 15 > p.x - 30 && bird.x - 15 < p.x + 30;
    if (inX && (bird.y - 13 < p.top || bird.y + 13 > p.top + GAPH)) { die(); return; }
  }
  pipes = pipes.filter((p) => p.x > -60);
  if (bird.y > H - 12 || bird.y < -40) { die(); return; }
  ctx.clearRect(0, 0, W, H);
  ctx.fillStyle = "rgba(255,255,255,0.12)";
  for (const p of pipes) { roundRect(p.x - 30, -10, 60, p.top + 10, 8); roundRect(p.x - 30, p.top + GAPH, 60, H, 8); }
  ctx.save(); ctx.translate(bird.x, bird.y); ctx.rotate(Math.max(-0.5, Math.min(1.2, bird.vy / 600)));
  ctx.fillStyle = CFG.accent; ctx.beginPath(); ctx.ellipse(0, 0, 17, 13, 0, 0, Math.PI * 2); ctx.fill();
  ctx.fillStyle = "#fff"; ctx.beginPath(); ctx.arc(7, -4, 4, 0, Math.PI * 2); ctx.fill();
  ctx.fillStyle = "#111"; ctx.beginPath(); ctx.arc(8, -4, 2, 0, Math.PI * 2); ctx.fill();
  ctx.fillStyle = "#ffb347"; ctx.beginPath(); ctx.moveTo(14, 1); ctx.lineTo(24, 4); ctx.lineTo(14, 7); ctx.fill();
  ctx.restore();
  ctx.font = "bold 44px system-ui"; ctx.textAlign = "center"; ctx.fillStyle = "rgba(255,255,255,0.85)"; ctx.fillText(score, W / 2, 70);
  requestAnimationFrame(loop);
}
""",
}

GAMES["2048"] = {
    "name": "2048",
    "help": "Slide tiles with arrows / WASD or swipe. Merge equal numbers to reach 2048.",
    "stage": '<div id="board"></div>',
    "css": """
#board{display:grid;grid-template-columns:repeat(4,1fr);grid-template-rows:repeat(4,1fr);gap:10px;padding:10px;background:var(--card);border-radius:14px;width:min(92vw,calc(100vh - 120px),460px);aspect-ratio:1}
.cell{border-radius:10px;background:rgba(255,255,255,.06);display:flex;align-items:center;justify-content:center;font-weight:800;font-size:clamp(18px,6vw,36px);transition:background .1s}
""",
    "js": """
const board = $("board");
let grid, won;
for (let i = 0; i < 16; i++) { const d = document.createElement("div"); d.className = "cell"; board.appendChild(d); }
const cells = [...board.children];
function addTile() {
  const empty = []; grid.forEach((v, i) => { if (!v) empty.push(i); });
  if (empty.length) grid[empty[rand(empty.length)]] = Math.random() < 0.9 ? 2 : 4;
}
function color(v) { if (!v) return ""; const l = Math.max(30, 75 - Math.log2(v) * 4); return "hsl(" + (35 + Math.log2(v) * 18) + ",80%," + l + "%)"; }
function render() { cells.forEach((c, i) => { const v = grid[i]; c.textContent = v || ""; c.style.background = color(v); c.style.color = v > 4 ? "#fff" : "#222"; }); }
function start() { grid = Array(16).fill(0); won = false; setScore(0); addTile(); addTile(); render(); }
function slide(line) {
  const vals = line.filter((v) => v); const out = [];
  for (let i = 0; i < vals.length; i++) {
    if (vals[i] === vals[i + 1]) { out.push(vals[i] * 2); setScore(score + vals[i] * 2); if (vals[i] * 2 === 2048) won = true; i++; } else out.push(vals[i]);
  }
  while (out.length < 4) out.push(0);
  return out;
}
function move(dir) {
  if (!playing) return;
  const before = grid.join();
  for (let k = 0; k < 4; k++) {
    let idx = [0, 1, 2, 3].map((i) => (dir === "left" || dir === "right") ? k * 4 + i : i * 4 + k);
    if (dir === "right" || dir === "down") idx = idx.reverse();
    const res = slide(idx.map((i) => grid[i]));
    idx.forEach((i, j) => { grid[i] = res[j]; });
  }
  if (grid.join() !== before) addTile();
  render();
  if (won) { won = false; recordBest(score); showOverlay("2048!", "You made it. Score: " + score, "Keep going"); resume = () => {}; return; }
  if (!canMove()) { recordBest(score); showOverlay("No moves left", "Score: " + score); }
}
function canMove() {
  if (grid.includes(0)) return true;
  for (let i = 0; i < 16; i++) { if (i % 4 < 3 && grid[i] === grid[i + 1]) return true; if (i < 12 && grid[i] === grid[i + 4]) return true; }
  return false;
}
const KEYS2 = { ArrowUp: "up", w: "up", ArrowDown: "down", s: "down", ArrowLeft: "left", a: "left", ArrowRight: "right", d: "right" };
document.addEventListener("keydown", (e) => { if (KEYS2[e.key] && $("overlay").classList.contains("hidden")) { e.preventDefault(); move(KEYS2[e.key]); } });
let sx = 0, sy = 0;
board.addEventListener("touchstart", (e) => { sx = e.touches[0].clientX; sy = e.touches[0].clientY; }, { passive: true });
board.addEventListener("touchend", (e) => {
  const dx = e.changedTouches[0].clientX - sx, dy = e.changedTouches[0].clientY - sy;
  if (Math.max(Math.abs(dx), Math.abs(dy)) > 24) move(Math.abs(dx) > Math.abs(dy) ? (dx > 0 ? "right" : "left") : (dy > 0 ? "down" : "up"));
}, { passive: true });
""",
}

GAMES["tictactoe"] = {
    "name": "Tic-Tac-Toe",
    "help": "You are X. Beat the computer! Wins add to your score.",
    "stage": '<div id="ttt"></div>',
    "css": """
#ttt{display:grid;grid-template-columns:repeat(3,1fr);grid-template-rows:repeat(3,1fr);gap:10px;width:min(90vw,calc(100vh - 140px),420px);aspect-ratio:1}
#ttt div{background:var(--card);border-radius:16px;display:flex;align-items:center;justify-content:center;font-size:clamp(40px,14vw,90px);font-weight:900;cursor:pointer}
#ttt div.x{color:var(--accent)} #ttt div.o{color:#e8e8ea}
""",
    "js": """
const el = $("ttt"); let b, wins = 0;
for (let i = 0; i < 9; i++) { const d = document.createElement("div"); d.addEventListener("click", () => play(i)); el.appendChild(d); }
const sq = [...el.children];
const LINES = [[0,1,2],[3,4,5],[6,7,8],[0,3,6],[1,4,7],[2,5,8],[0,4,8],[2,4,6]];
function winner(s) { for (const [a, c, d] of LINES) if (s[a] && s[a] === s[c] && s[a] === s[d]) return s[a]; return s.includes("") ? null : "draw"; }
function render() { sq.forEach((d, i) => { d.textContent = b[i]; d.className = b[i] === "X" ? "x" : b[i] === "O" ? "o" : ""; }); }
function start() { b = Array(9).fill(""); render(); setScore(wins); }
function minimax(s, me) {
  const w = winner(s); if (w === "O") return 10; if (w === "X") return -10; if (w === "draw") return 0;
  let bestV = me ? -99 : 99;
  for (let i = 0; i < 9; i++) if (!s[i]) { s[i] = me ? "O" : "X"; const v = minimax(s, !me); s[i] = ""; bestV = me ? Math.max(bestV, v) : Math.min(bestV, v); }
  return bestV;
}
function aiMove() {
  const free = b.map((v, i) => v ? -1 : i).filter((i) => i >= 0);
  // easy: often random · normal: sometimes random · hard: perfect
  const sloppy = CFG.speed < 0.9 ? 0.6 : CFG.speed < 1.2 ? 0.25 : 0;
  if (Math.random() < sloppy) return free[rand(free.length)];
  let bi = free[0], bv = -99;
  for (const i of free) { b[i] = "O"; const v = minimax(b, false); b[i] = ""; if (v > bv) { bv = v; bi = i; } }
  return bi;
}
function end(w) {
  if (w === "X") { wins++; setScore(wins); recordBest(wins); showOverlay("You win!", "Wins: " + wins, "Next round"); }
  else if (w === "O") { showOverlay("Computer wins", "Wins this session: " + wins, "Try again"); wins = 0; }
  else showOverlay("Draw", "Wins: " + wins, "Next round");
}
function play(i) {
  if (!playing || b[i]) return;
  b[i] = "X"; render(); let w = winner(b); if (w) return end(w);
  b[aiMove()] = "O"; render(); w = winner(b); if (w) end(w);
}
""",
}

GAMES["memory"] = {
    "name": "Memory",
    "help": "Flip two cards at a time and find all the pairs in as few moves as possible.",
    "stage": '<div id="mem"></div>',
    "css": """
#mem{display:grid;grid-template-columns:repeat(4,1fr);grid-template-rows:repeat(4,1fr);gap:10px;width:min(92vw,calc(100vh - 130px),460px);aspect-ratio:1}
#mem div{border-radius:14px;background:var(--accent);display:flex;align-items:center;justify-content:center;font-size:clamp(26px,9vw,52px);cursor:pointer;transition:transform .15s,background .15s;min-height:0}
#mem div.open,#mem div.done{background:var(--card);animation:pop .18s}
@keyframes pop{50%{transform:scale(.9)}}
#mem div.done{opacity:.55}
""",
    "lower": "1",
    "js": """
const EMO = ["\\u{1F355}", "\\u{1F680}", "\\u{1F3AE}", "\\u{1F436}", "\\u{1F308}", "\\u{1F340}", "\\u{1F35F}", "\\u{1F47E}"];
const box = $("mem"); let deck, open, moves, found, lock;
function start() {
  deck = shuffle([...EMO, ...EMO]); open = []; moves = 0; found = 0; lock = false; setScore(0);
  box.innerHTML = "";
  deck.forEach((e, i) => { const d = document.createElement("div"); d.addEventListener("click", () => flip(i, d)); box.appendChild(d); });
}
function flip(i, d) {
  if (!playing || lock || d.classList.contains("open") || d.classList.contains("done")) return;
  d.classList.add("open"); d.textContent = deck[i]; open.push([i, d]);
  if (open.length < 2) return;
  moves++; setScore(moves);
  const [[a, da], [b, db]] = open; open = [];
  if (deck[a] === deck[b]) {
    da.classList.add("done"); db.classList.add("done"); found++;
    if (found === EMO.length) { const nb = recordBest(moves); setTimeout(() => showOverlay("Cleared!", moves + " moves" + (nb ? " \\u2014 new best!" : "")), 300); }
  } else {
    lock = true;
    setTimeout(() => { da.classList.remove("open"); db.classList.remove("open"); da.textContent = db.textContent = ""; lock = false; }, 650 / CFG.speed);
  }
}
""",
}

GAMES["clicker"] = {
    "name": "Clicker",
    "help": "Click the orb to earn points, then buy upgrades. Progress is saved in this browser.",
    "stage": '<div id="clk"><div id="orb"></div><div id="shop"></div></div>',
    "css": """
#clk{display:flex;flex-wrap:wrap;gap:28px;align-items:center;justify-content:center;padding:12px;max-height:100%;overflow:auto}
#orb{width:min(60vw,260px);aspect-ratio:1;border-radius:50%;background:radial-gradient(circle at 35% 30%,#fff8,transparent 45%),var(--accent);box-shadow:0 0 60px var(--accent);cursor:pointer;transition:transform .06s}
#orb:active{transform:scale(.94)}
#shop{display:flex;flex-direction:column;gap:10px;min-width:240px}
#shop button{border-radius:12px;text-align:left;font-size:15px;background:var(--card);color:var(--fg);padding:12px 16px}
#shop button:disabled{opacity:.4;cursor:default}
#shop small{display:block;color:var(--muted);font-weight:500}
.pop{position:fixed;pointer-events:none;font-weight:800;color:var(--accent);animation:up .7s forwards}
@keyframes up{to{transform:translateY(-60px);opacity:0}}
""",
    "js": """
const SAVE = KEY + "-state";
const UP = [
  { id: "power", name: "Stronger clicks", base: 15, desc: "+1 per click" },
  { id: "auto", name: "Auto-clicker", base: 50, desc: "+1 per second" },
  { id: "mega", name: "Mega factory", base: 600, desc: "+10 per second" },
];
let st;
function load() { try { st = JSON.parse(localStorage.getItem(SAVE)) || null; } catch (e) { st = null; } if (!st) st = { pts: 0, power: 0, auto: 0, mega: 0 }; }
function save() { try { localStorage.setItem(SAVE, JSON.stringify(st)); } catch (e) {} }
function cost(u) { return Math.floor(u.base * Math.pow(1.35, st[u.id])); }
function perClick() { return 1 + st.power; }
function perSec() { return (st.auto + st.mega * 10) * CFG.speed; }
const shopButtons = UP.map((u) => {
  const btn = document.createElement("button");
  btn.addEventListener("click", () => { if (st.pts >= cost(u)) { st.pts -= cost(u); st[u.id]++; save(); render(); } });
  $("shop").appendChild(btn);
  return btn;
});
function render() {
  setScore(Math.floor(st.pts)); recordBest(Math.floor(st.pts));
  // update in place: rebuilding the buttons 10x/second would eat clicks
  UP.forEach((u, i) => {
    const btn = shopButtons[i];
    const label = u.name + " (" + st[u.id] + ")<small>" + u.desc + " — cost " + cost(u) + "</small>";
    if (btn.innerHTML !== label) btn.innerHTML = label;
    btn.disabled = st.pts < cost(u);
  });
}
$("orb").addEventListener("click", (e) => {
  if (!playing) return;
  st.pts += perClick(); render();
  const p = document.createElement("div"); p.className = "pop"; p.textContent = "+" + perClick();
  p.style.left = e.clientX + "px"; p.style.top = e.clientY + "px"; document.body.appendChild(p); setTimeout(() => p.remove(), 700);
});
let ticker = null;
function start() {
  load(); render();
  if (!ticker) {
    ticker = setInterval(() => { if (playing) { st.pts += perSec() / 10; render(); } }, 100);
    setInterval(save, 3000);
  }
}
""",
}

GAMES["reaction"] = {
    "name": "Reaction Test",
    "help": "Wait for green, then click or tap as fast as you can. Lower is better (ms).",
    "stage": '<div id="rx">Click to start</div>',
    "css": """
#rx{width:min(92vw,560px);height:min(60vh,360px);border-radius:20px;display:flex;align-items:center;justify-content:center;text-align:center;font-size:clamp(22px,5vw,34px);font-weight:800;cursor:pointer;background:var(--card);padding:20px}
#rx.wait{background:#c0392b} #rx.go{background:#27ae60}
""",
    "lower": "1",
    "js": """
const pad = $("rx"); let state = "idle", t0 = 0, timer = null, tries = [];
function start() { tries = []; state = "idle"; pad.className = ""; pad.textContent = "Click to start (5 tries)"; setScore(0); }
function arm() { state = "wait"; pad.className = "wait"; pad.textContent = "Wait for green\\u2026"; timer = setTimeout(() => { state = "go"; pad.className = "go"; pad.textContent = "CLICK!"; t0 = performance.now(); }, (1200 + Math.random() * 2500) / CFG.speed); }
function hit() {
  if (!playing) return;
  if (state === "idle" || state === "result") { arm(); return; }
  if (state === "wait") { clearTimeout(timer); state = "result"; pad.className = ""; pad.textContent = "Too soon! Click to retry"; return; }
  if (state === "go") {
    const ms = Math.round(performance.now() - t0); tries.push(ms); setScore(ms);
    state = "result"; pad.className = "";
    if (tries.length >= 5) {
      const avg = Math.round(tries.reduce((a, b) => a + b, 0) / tries.length);
      const nb = recordBest(avg);
      showOverlay(avg + " ms average", "Tries: " + tries.join(", ") + " ms" + (nb ? "\\nNew best!" : ""));
    } else pad.textContent = ms + " ms \\u2014 click for try " + (tries.length + 1) + "/5";
  }
}
pad.addEventListener("mousedown", hit);
pad.addEventListener("touchstart", (e) => { e.preventDefault(); hit(); }, { passive: false });
""",
}

GAMES["minesweeper"] = {
    "name": "Minesweeper",
    "help": "Clear the board without hitting a mine.\nRight-click or long-press to flag. Lower time is better.",
    "stage": '<div id="ms"></div>',
    "css": """
#ms{display:grid;gap:3px;background:var(--card);padding:8px;border-radius:12px}
#ms div{width:var(--s);height:var(--s);border-radius:5px;background:var(--accent);display:flex;align-items:center;justify-content:center;font-weight:800;font-size:calc(var(--s) * .55);cursor:pointer}
#ms div.r{background:rgba(255,255,255,.08);cursor:default}
#ms div.b{background:#e74c3c}
""",
    "lower": "1",
    "js": """
const SIZE = CFG.speed < 0.9 ? 9 : CFG.speed < 1.2 ? 12 : 16;
const MINES = Math.round(SIZE * SIZE * (CFG.speed < 0.9 ? 0.12 : CFG.speed < 1.2 ? 0.15 : 0.18));
const el = $("ms"); let mines, shown, flags, first, t0, tick, over;
const NUM = ["", "#5dade2", "#58d68d", "#f5b041", "#af7ac5", "#ec7063", "#48c9b0", "#fff", "#aaa"];
function cellPx() { const box = $("stage").getBoundingClientRect(); return Math.floor(Math.min(42, (Math.min(box.width, box.height) - 30) / SIZE - 3)); }
function nb(i) { const r = Math.floor(i / SIZE), c = i % SIZE, out = []; for (let dr = -1; dr <= 1; dr++) for (let dc = -1; dc <= 1; dc++) { if (!dr && !dc) continue; const rr = r + dr, cc = c + dc; if (rr >= 0 && cc >= 0 && rr < SIZE && cc < SIZE) out.push(rr * SIZE + cc); } return out; }
function count(i) { return nb(i).filter((j) => mines.has(j)).length; }
function start() {
  mines = new Set(); shown = new Set(); flags = new Set(); first = true; over = false; setScore(0);
  clearInterval(tick); el.innerHTML = ""; el.style.setProperty("--s", cellPx() + "px"); el.style.gridTemplateColumns = "repeat(" + SIZE + ", var(--s))";
  for (let i = 0; i < SIZE * SIZE; i++) {
    const d = document.createElement("div");
    d.addEventListener("click", () => reveal(i));
    d.addEventListener("contextmenu", (e) => { e.preventDefault(); flag(i); });
    let lp = null;
    d.addEventListener("touchstart", () => { lp = setTimeout(() => { flag(i); lp = "done"; }, 420); }, { passive: true });
    d.addEventListener("touchend", (e) => { if (lp === "done") { e.preventDefault(); } else clearTimeout(lp); lp = null; });
    el.appendChild(d);
  }
}
function place(safe) {
  const avoid = new Set([safe, ...nb(safe)]);
  while (mines.size < MINES) { const m = rand(SIZE * SIZE); if (!avoid.has(m)) mines.add(m); }
  t0 = performance.now(); tick = setInterval(() => setScore(Math.floor((performance.now() - t0) / 1000)), 250);
}
function flag(i) { if (!playing || over || shown.has(i)) return; const d = el.children[i]; if (flags.has(i)) { flags.delete(i); d.textContent = ""; } else { flags.add(i); d.textContent = "\\u{1F6A9}"; } }
function reveal(i) {
  if (!playing || over || flags.has(i) || shown.has(i)) return;
  if (first) { first = false; place(i); }
  if (mines.has(i)) {
    over = true; clearInterval(tick);
    mines.forEach((m) => { el.children[m].className = "b"; el.children[m].textContent = "\\u{1F4A3}"; });
    setTimeout(() => showOverlay("Boom!", "You hit a mine."), 500); return;
  }
  const stack = [i];
  while (stack.length) {
    const j = stack.pop(); if (shown.has(j)) continue; shown.add(j);
    const d = el.children[j]; const n = count(j); d.className = "r"; d.textContent = n || ""; d.style.color = NUM[n];
    if (!n) nb(j).forEach((k) => { if (!shown.has(k) && !flags.has(k)) stack.push(k); });
  }
  if (shown.size === SIZE * SIZE - MINES) {
    over = true; clearInterval(tick); const secs = Math.floor((performance.now() - t0) / 1000); setScore(secs);
    const nbst = recordBest(secs); showOverlay("Cleared!", secs + " seconds" + (nbst ? "\\nNew best!" : ""));
  }
}
""",
}


_SPEEDS = {"easy": 0.75, "normal": 1.0, "hard": 1.4, "insane": 1.9}
_HEX = re.compile(r"^#[0-9a-fA-F]{3,8}$")


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")[:40] or "game"


def safe_color(value: str | None, default: str) -> str:
    v = (value or "").strip()
    named = {
        "red": "#ff5c5c", "orange": "#ff9f43", "yellow": "#ffd93d", "green": "#4cd964", "teal": "#2ed3c6",
        "blue": "#4d9fff", "purple": "#a66bff", "pink": "#ff6fb5", "white": "#f5f5f7", "black": "#0c0c10",
        "gray": "#8e8e93", "grey": "#8e8e93", "gold": "#f1c40f", "cyan": "#22d3ee", "navy": "#101a3a",
    }
    if v.lower() in named:
        return named[v.lower()]
    return v if _HEX.match(v) else default


def render_template(
    name: str,
    *,
    title: str | None = None,
    accent: str | None = None,
    background: str | None = None,
    difficulty: str | None = None,
) -> str:
    game = GAMES[name]
    t = (title or game["name"]).strip()[:60] or game["name"]
    js = (CANVAS_JS if game.get("canvas") else "") + game["js"]
    speed = _SPEEDS.get((difficulty or "normal").strip().lower(), 1.0)
    out = SHELL
    # JS-side strings go through json-ish escaping; HTML-side through html.escape
    replacements = {
        "__CSP__": CSP,
        "__CSS__": game.get("css", ""),
        "__STAGE__": game["stage"],
        "__HELP__": html.escape(game["help"]),
        "__JS__": js,
        "__SPEED__": str(speed),
        "__LOWER__": "true" if game.get("lower") else "false",
        "__SLUG__": slugify(t),
        "__ACCENT__": safe_color(accent, "#7c5cff"),
        "__BG__": safe_color(background, "#14141c"),
    }
    for key, val in replacements.items():
        out = out.replace(key, val)
    return out.replace("__TITLE__", html.escape(t))
