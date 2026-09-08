/* ============================================================
   ORCHESTRATOR — Village : déplacement sur ROUTES (pur, testé)
   ============================================================

   Aucun accès canvas ni DOM : la seule partie du village qui se teste en node.

   Un agent ne va PAS en ligne droite (diagonale) vers sa balise — c'était le
   défaut de la v1. Il suit des ROUTES : une figure porte un `path` de waypoints
   AXIS-ALIGNÉS, et `stepAlong` la fait avancer de l'un à l'autre. Comme chaque
   segment ne bouge que sur un axe, le déplacement est 4-directionnel
   (haut/bas/gauche/droite), à la façon d'Agent-Quest.

   `buildPath` construit le trajet en L via une AVENUE horizontale : on descend
   la ruelle de son département jusqu'à l'avenue, on longe l'avenue jusqu'à la
   colonne de la destination, on descend jusqu'à elle. Le réseau de routes est
   dessiné aux mêmes colonnes (village.js), donc les agents marchent DESSUS.

   Tout est en POURCENTAGES (0–100), comme villageScene : vitesse indépendante
   de la taille du canvas.
*/
window.VMOVE = (function () {
  "use strict";

  const SPEED = 16;          // %/s
  const PCT_PER_CYCLE = 6;   // un cycle de 4 frames tous les 6 % parcourus
  const AVENUE_Y = 45;       // l'avenue horizontale (entre agents et chantiers)
  const EPS = 1e-6;

  // supprime les points consécutifs identiques (segments de longueur nulle)
  function dedupe(points) {
    const out = [];
    for (const p of points) {
      const last = out[out.length - 1];
      if (!last || Math.abs(last.x - p.x) > EPS || Math.abs(last.y - p.y) > EPS) {
        out.push({ x: p.x, y: p.y });
      }
    }
    return out;
  }

  /** Le trajet en L de `from` à `to` : ruelle `fromCol` → avenue `av` →
   *  ruelle `toCol` → `to`. Chaque segment est axis-aligné (4 directions). */
  function buildPath(from, to, fromCol, toCol, av) {
    return dedupe([
      { x: fromCol, y: from.y },   // rejoint sa ruelle (horizontal)
      { x: fromCol, y: av },       // descend/monte jusqu'à l'avenue (vertical)
      { x: toCol, y: av },         // longe l'avenue (horizontal)
      { x: toCol, y: to.y },       // rejoint la rangée cible (vertical)
      { x: to.x, y: to.y },        // dernier pas jusqu'à la place (horizontal)
    ]);
  }

  /** Avance une figure le long de son `path`. Mute la figure. */
  function stepAlong(f, dt, speed) {
    if (dt > 0.1) dt = 0.1;                 // clamp : pas de téléport au réveil
    let step = (speed == null ? SPEED : speed) * dt;
    const path = f.path;
    if (!path || f.pi >= path.length) { f.moving = false; f.frame = 0; return f; }
    while (f.pi < path.length && step > EPS) {
      const wp = path[f.pi];
      const dx = wp.x - f.x, dy = wp.y - f.y;
      const d = Math.hypot(dx, dy);
      if (d <= EPS) { f.pi++; continue; }
      if (dx < -EPS) f.flip = true; else if (dx > EPS) f.flip = false;
      if (step >= d) { f.x = wp.x; f.y = wp.y; f.dist += d; step -= d; f.pi++; }
      else { f.x += (dx / d) * step; f.y += (dy / d) * step; f.dist += step; step = 0; }
    }
    f.moving = f.pi < path.length;
    f.frame = f.moving ? Math.floor(f.dist / (PCT_PER_CYCLE / 4)) % 4 : 0;
    return f;
  }

  /** Met à jour l'état persistant depuis une nouvelle scène, en PRÉSERVANT la
   *  position courante (x,y) — le poll 2 s ne doit toucher que la CIBLE, sinon
   *  téléportation. Marque `dirty` quand la cible change (village.js recalcule
   *  alors le path). Une figure nouvelle naît chez elle ; une disparue est
   *  retirée. Pure. */
  function reconcile(figures, sceneFigures) {
    const seen = {};
    for (const s of sceneFigures) {
      seen[s.key] = true;
      const f = figures[s.key];
      if (f) {
        if (Math.abs(f.gx - s.target.x) > 1e-3 || Math.abs(f.gy - s.target.y) > 1e-3) {
          f.gx = s.target.x; f.gy = s.target.y; f.dirty = true;
        }
        f.working = s.working; f.disabled = s.disabled;
        f.run = s.run; f.name = s.name; f.hex = s.hex;
        f.deptKey = s.deptKey; f.home = s.home;
      } else {
        figures[s.key] = {
          key: s.key, name: s.name, hex: s.hex, deptKey: s.deptKey,
          x: s.home.x, y: s.home.y, home: s.home,
          gx: s.target.x, gy: s.target.y,
          path: null, pi: 0, dist: 0, frame: 0, flip: false, moving: false,
          working: s.working, disabled: s.disabled, run: s.run,
          dirty: true, lastWorkCol: null,
        };
      }
    }
    for (const key of Object.keys(figures)) if (!seen[key]) delete figures[key];
    return figures;
  }

  return { stepAlong, buildPath, reconcile, dedupe, SPEED, PCT_PER_CYCLE, AVENUE_Y };
})();
