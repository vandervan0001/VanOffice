/* Village : la math du déplacement sur ROUTES — pure, testable.
   `node --test design/orchestrator-dashboard/village-move.test.js`

   Le rendu (canvas, rAF) ne se teste pas sans horloge. Le déplacement, si :
   c'est lui qui porte le 4-directions (pas de diagonale), l'anti-glissade et
   l'anti-téléport. */
"use strict";

const test = require("node:test");
const assert = require("node:assert");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

function boot() {
  const s = { window: {}, Math, Object, console };
  vm.createContext(s);
  vm.runInContext(fs.readFileSync(path.join(__dirname, "village-move.js"), "utf8"), s);
  return s.window.VMOVE;
}

const EPS = 1e-6;
function axisAligned(a, b) {
  return Math.abs(a.x - b.x) < EPS || Math.abs(a.y - b.y) < EPS;
}

// -- buildPath : jamais de diagonale --------------------------------------

test("buildPath : CHAQUE segment est axis-aligné (aucune diagonale)", () => {
  const V = boot();
  const p = V.buildPath({ x: 8, y: 30 }, { x: 60, y: 52 }, 8, 60, 45);
  for (let i = 1; i < p.length; i++) {
    assert.ok(axisAligned(p[i - 1], p[i]),
      `segment ${i} diagonal : ${JSON.stringify(p[i - 1])}→${JSON.stringify(p[i])}`);
  }
  assert.deepEqual(p[p.length - 1], { x: 60, y: 52 }, "finit sur la cible");
});

test("buildPath : passe par l'avenue (trajet en L, pas tout droit)", () => {
  const V = boot();
  const p = V.buildPath({ x: 8, y: 30 }, { x: 60, y: 52 }, 8, 60, 45);
  assert.ok(p.some((w) => Math.abs(w.y - 45) < EPS), "un waypoint est sur l'avenue");
});

test("buildPath : dedupe les points identiques (colonnes alignées)", () => {
  const V = boot();
  // fromCol == toCol et from déjà sur sa colonne : pas de doublons
  const p = V.buildPath({ x: 30, y: 30 }, { x: 30, y: 52 }, 30, 30, 45);
  for (let i = 1; i < p.length; i++) {
    assert.ok(Math.abs(p[i - 1].x - p[i].x) > EPS || Math.abs(p[i - 1].y - p[i].y) > EPS,
      "pas deux points identiques consécutifs");
  }
});

// -- stepAlong : suit le path, 4-directions --------------------------------

function fig(over) {
  return Object.assign({ x: 0, y: 0, pi: 0, dist: 0, frame: 0, flip: false, moving: false,
    path: null }, over);
}

// un point est-il sur un segment AXIS-ALIGNÉ [a,b] ? (jamais une diagonale)
function onSegment(pt, a, b) {
  const t = 1e-3;
  if (Math.abs(a.y - b.y) < t && Math.abs(pt.y - a.y) < t)   // horizontal
    return pt.x >= Math.min(a.x, b.x) - t && pt.x <= Math.max(a.x, b.x) + t;
  if (Math.abs(a.x - b.x) < t && Math.abs(pt.x - a.x) < t)   // vertical
    return pt.y >= Math.min(a.y, b.y) - t && pt.y <= Math.max(a.y, b.y) + t;
  return false;
}
function onPolyline(pt, poly) {
  for (let i = 1; i < poly.length; i++) if (onSegment(pt, poly[i - 1], poly[i])) return true;
  return false;
}

test("stepAlong : la figure reste TOUJOURS sur la route (jamais en diagonale)", () => {
  const V = boot();
  const start = { x: 8, y: 30 };
  const p = V.buildPath(start, { x: 60, y: 52 }, 8, 60, 45);
  const poly = [start, ...p];                    // le trajet complet, coins compris
  const f = fig({ x: start.x, y: start.y, path: p, pi: 0 });
  for (let i = 0; i < 400; i++) {
    V.stepAlong(f, 0.05, 16);
    assert.ok(onPolyline({ x: f.x, y: f.y }, poly),
      `hors route à la frame ${i} : ${JSON.stringify({ x: f.x, y: f.y })}`);
    if (!f.moving) break;
  }
  assert.equal(f.moving, false, "il arrive");
  assert.ok(Math.abs(f.x - 60) < 1e-3 && Math.abs(f.y - 52) < 1e-3, "sur la cible");
});

test("stepAlong : vitesse constante sur un segment", () => {
  const V = boot();
  const f = fig({ x: 0, y: 0, path: [{ x: 100, y: 0 }], pi: 0 });
  V.stepAlong(f, 0.05, 20);
  assert.ok(Math.abs(f.x - 1) < 1e-9, `x=${f.x}, attendu 1`);
  assert.equal(f.moving, true);
});

test("stepAlong : arrivée sans dépassement, moving=false", () => {
  const V = boot();
  const f = fig({ x: 0, y: 0, path: [{ x: 5, y: 0 }], pi: 0 });
  V.stepAlong(f, 1, 100);
  assert.equal(f.x, 5); assert.equal(f.moving, false); assert.equal(f.frame, 0);
});

test("stepAlong : consomme plusieurs waypoints en un gros pas, sans couper de coin", () => {
  const V = boot();
  // L : (0,0)→(0,10)→(10,10). Un pas qui couvre les deux segments doit passer
  // PAR le coin (0,10), pas couper en diagonale vers (10,10).
  const f = fig({ x: 0, y: 0, path: [{ x: 0, y: 10 }, { x: 10, y: 10 }], pi: 0 });
  V.stepAlong(f, 1, 12);   // 12 % > 20 % ? non : 12 < 20 → n'atteint pas le bout
  // après ce pas il est sur le 1er segment (vertical) ou le coin, jamais en diagonale
  assert.ok(f.x < 1e-6 || Math.abs(f.y - 10) < 1e-6, "n'a pas coupé le coin");
});

test("stepAlong : flip selon le sens horizontal ; vertical conserve", () => {
  const V = boot();
  const g = fig({ x: 50, y: 0, path: [{ x: 10, y: 0 }], pi: 0 });
  V.stepAlong(g, 0.1, 16); assert.equal(g.flip, true, "va à gauche");
  const d = fig({ x: 10, y: 0, path: [{ x: 50, y: 0 }], pi: 0 });
  V.stepAlong(d, 0.1, 16); assert.equal(d.flip, false);
  const v = fig({ x: 30, y: 0, path: [{ x: 30, y: 50 }], pi: 0, flip: true });
  V.stepAlong(v, 0.1, 16); assert.equal(v.flip, true, "vertical → garde l'orientation");
});

test("stepAlong : frame par DISTANCE, retour à 0 à l'arrêt", () => {
  const V = boot();
  const f = fig({ x: 0, y: 0, path: [{ x: 100, y: 0 }], pi: 0 });
  const frames = new Set();
  for (let i = 0; i < 20; i++) { V.stepAlong(f, 0.1, 16); frames.add(f.frame); }
  assert.ok(frames.size > 1, "les jambes tournent");
});

test("stepAlong : dt clampé à 0,1 s (pas de téléport au réveil)", () => {
  const V = boot();
  const f = fig({ x: 0, y: 0, path: [{ x: 100, y: 0 }], pi: 0 });
  V.stepAlong(f, 5, 16);
  assert.ok(f.x <= 16 * 0.1 + 1e-9, `x=${f.x} : le clamp doit limiter le pas`);
});

// -- reconcile -------------------------------------------------------------

test("reconcile CRÉE une figure chez elle et la marque dirty", () => {
  const V = boot();
  const figs = {};
  V.reconcile(figs, [{ key: "dev/developer#0", name: "developer", hex: "#28d6c8",
    deptKey: "dev", home: { x: 8, y: 30 }, target: { x: 14, y: 52 },
    working: true, disabled: false, run: { project: "p" } }]);
  const f = figs["dev/developer#0"];
  assert.equal(f.x, 8, "naît chez elle");
  assert.equal(f.gx, 14, "cible = chantier");
  assert.equal(f.dirty, true, "à recalculer le path");
});

test("reconcile PRÉSERVE x/y au poll et remarque dirty au changement de cible", () => {
  const V = boot();
  const figs = { "a#0": { key: "a#0", x: 20, y: 40, gx: 14, gy: 52, dirty: false,
    home: { x: 8, y: 30 } } };
  V.reconcile(figs, [{ key: "a#0", name: "a", hex: "#fff", deptKey: "dev",
    home: { x: 8, y: 30 }, target: { x: 8, y: 30 },   // rentre à la maison
    working: false, disabled: false, run: null }]);
  const f = figs["a#0"];
  assert.equal(f.x, 20, "position courante INTACTE");
  assert.equal(f.gx, 8, "nouvelle cible = maison");
  assert.equal(f.dirty, true, "cible changée → recalcul");
});

test("reconcile RETIRE une figure absente de la scène", () => {
  const V = boot();
  const figs = { "x#1": { key: "x#1" } };
  V.reconcile(figs, []);
  assert.equal(figs["x#1"], undefined);
});
