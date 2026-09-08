/* ============================================================
   ORCHESTRATOR — Le VILLAGE, rendu avec les vrais assets pixel-art
   ============================================================

   Refonte « digne d'Agent-Quest » demandée par Tai : herbe, forêt, routes en
   terre, vrais bâtiments médiévaux, déco, personnages animés.

   On réutilise les ASSETS d'Agent-Quest (pack Tiny Swords, CC0 domaine public ;
   bâtiments custom du repo Agent-Quest, MIT). Ce sont des IMAGES, pas du code —
   servies en statique par le serveur stdlib, comme les polices .woff2 : aucune
   dépendance npm, aucun build. Attribution : design/orchestrator-dashboard/
   assets/CREDITS.md.

   Idée de Tai : chaque MISSION active fait apparaître un bâtiment EN
   CONSTRUCTION (House_Construction) ; les agents de la mission y convergent.

   Le DÉPLACEMENT (routes, 4 directions, village-move.js) est inchangé — seul
   le rendu passe des sprites CSS aux vrais assets. Un seul <canvas>, boucle
   rAF, dt clampé, pause onglet caché, 1re frame synchrone (KB : rAF ne tire pas
   en onglet non peint, un screenshot force une frame).
*/
(function () {
  "use strict";
  const O = window.ORC;
  const H = window.H;
  const VM = window.VMOVE;

  const ASSETS = {
    grass: "/assets/terrain/grass.png", tree: "/assets/terrain/tree.png",
    pawn: "/assets/char/pawn.png", construction: "/assets/buildings/construction.png",
    house: "/assets/buildings/house.png", castle: "/assets/buildings/castle.png",
    library: "/assets/buildings/library.png", forge: "/assets/buildings/forge.png",
    tavern: "/assets/buildings/tavern.png", tower: "/assets/buildings/tower.png",
    alchemist: "/assets/buildings/alchemist.png",
    d01: "/assets/deco/01.png", d03: "/assets/deco/03.png", d06: "/assets/deco/06.png",
    d09: "/assets/deco/09.png", d12: "/assets/deco/12.png", d15: "/assets/deco/15.png",
  };
  // un type de bâtiment par département (un recruté aura une maison générique)
  const BUILDING = { direction: "castle", product: "library", dev: "forge",
    marketing: "tavern", ops: "alchemist" };
  const BLD_H = { castle: 116, library: 108, forge: 110, tavern: 104, tower: 108,
    alchemist: 112, house: 76, construction: 72 };
  const DECO = ["d01", "d03", "d06", "d09", "d12", "d15"];
  const TILE = 64;                 // taille d'une tuile d'herbe (px logiques)
  const CHAR = 74;                 // taille de rendu d'un personnage
  const FOOT = 0.64;               // les pieds du perso sont à ~64 % du sprite

  // décale verticalement le nom selon la MAISON (position stable, ne saute pas
  // quand l'agent marche) : deux voisins d'un même bâtiment (écartés de ~7 %)
  // ont une parité différente → étiquettes sur deux lignes, jamais superposées
  function nameOffset(homeX) {
    return (Math.round(homeX) % 2) ? 16 : 2;
  }

  let E = null;
  let IMG = null;                  // cache d'images (chargé une fois)

  function loadImages() {
    if (IMG) return Promise.resolve(IMG);
    return Promise.all(Object.entries(ASSETS).map(([k, src]) => new Promise((res) => {
      const im = new Image();
      im.onload = () => res([k, im]);
      im.onerror = () => res([k, null]);
      im.src = src;
    }))).then((pairs) => { IMG = {}; pairs.forEach(([k, im]) => (IMG[k] = im)); return IMG; });
  }

  async function loadScene() {
    const [activity] = await Promise.all([
      O.activity(),
      O.loadStatics(),
    ]);
    // on garde l'activité BRUTE (pour le journal), en plus de la scène
    return { scene: O.villageScene(O.state.agents, activity), activity };
  }

  /* -- journal du village : les 10 derniers événements, plus récent en haut - */

  const VERB = {
    agent_start: ["démarre", "#28d6c8"], agent_done: ["termine", "#7fe28a"],
    agent_fail: ["échoue", "#ff7a7a"], agent_skip: ["saute", "#8b91a0"],
    mission_start: ["mission lancée", "#c8f04a"], mission_done: ["mission finie", "#7fe28a"],
    mission_fail: ["mission échouée", "#ff7a7a"],
  };

  function updateLog(activity) {
    const el = document.getElementById("vlog");
    if (!el) return;
    const events = (activity.recent || []).slice(-10).reverse();
    const rows = events.map((e) => {
      const [verbe, col] = VERB[e.event] || [e.event, "#8b91a0"];
      const t = (e.ts || "").slice(11) || "";
      const who = e.agent || e.mission || "orchestrateur";
      const quoi = e.title || e.stage || "";
      return H.html`<div class="vlr"><span class="vlt">${t}</span><span
        class="vla">${who}</span> <span style="color:${H.color(col)}">${verbe}</span>${
        quoi ? H.html` ${quoi}` : ""}</div>`;
    });
    H.render(el, H.html`<h4>Activité du village</h4>${
      rows.length ? rows : H.html`<div class="vlr" style="color:var(--muted)">rien pour l'instant…</div>`}`);
  }

  /* -- éléments bâtis du décor de fond (place, fermes) ------------------ */

  // une ferme d'ambiance (bâtiment décoratif), ancrée par sa base
  function ambientHouse(c, x, y) {
    const im = IMG.house; if (!im) return;
    const s = 62 / im.height, w = im.width * s;
    c.drawImage(im, Math.round(x - w / 2), Math.round(y - 62), Math.round(w), 62);
  }

  // la place centrale : esplanade de terre + un puits (centre du village)
  function plaza(c, x, y) {
    x = Math.round(x); y = Math.round(y);
    c.fillStyle = "#7d5e3f";
    c.beginPath(); c.ellipse(x, y + 8, 88, 38, 0, 0, Math.PI * 2); c.fill();
    c.fillStyle = "#70502f";
    c.beginPath(); c.ellipse(x, y + 8, 60, 26, 0, 0, Math.PI * 2); c.fill();
    // puits : margelle en pierre, eau, poteaux + toit de bois
    c.fillStyle = "#8a8f99"; c.beginPath(); c.ellipse(x, y, 23, 13, 0, 0, Math.PI * 2); c.fill();
    c.fillStyle = "#6b7280"; c.beginPath(); c.ellipse(x, y, 23, 13, 0, 0, Math.PI * 2);
    c.lineWidth = 2; c.stroke();
    c.fillStyle = "#22314e"; c.beginPath(); c.ellipse(x, y - 1, 15, 8, 0, 0, Math.PI * 2); c.fill();
    c.fillStyle = "#727884"; c.fillRect(x - 22, y - 4, 44, 5);
    c.fillStyle = "#6b4f34"; c.fillRect(x - 19, y - 34, 4, 32); c.fillRect(x + 15, y - 34, 4, 32);
    c.fillStyle = "#9a5f34";
    c.beginPath(); c.moveTo(x - 27, y - 30); c.lineTo(x, y - 46); c.lineTo(x + 27, y - 30); c.closePath(); c.fill();
    c.fillStyle = "#7a4c2a"; c.fillRect(x - 27, y - 31, 54, 4);
  }

  /* -- fond baké (herbe + routes + forêt + déco), refait au resize ------- */

  function bakeGround(scene) {
    const w = E.cssW, h = E.cssH, AV = VMOVE.AVENUE_Y;
    const off = document.createElement("canvas");
    off.width = w; off.height = h;
    const c = off.getContext("2d");
    c.imageSmoothingEnabled = false;

    // herbe : la tuile pleine (1,1) du tilemap, répétée
    if (IMG.grass) {
      for (let y = 0; y < h; y += TILE)
        for (let x = 0; x < w; x += TILE)
          c.drawImage(IMG.grass, 64, 64, 64, 64, x, y, TILE, TILE);
    } else { c.fillStyle = "#4b6b34"; c.fillRect(0, 0, w, h); }

    // routes en terre (mêmes colonnes que les paths des agents)
    const px = (v) => v / 100 * w, py = (v) => v / 100 * h;
    const dirt = (x1, y1, x2, y2) => {
      c.lineCap = "round";
      c.strokeStyle = "#6b4f34"; c.lineWidth = 26;
      c.beginPath(); c.moveTo(px(x1), py(y1)); c.lineTo(px(x2), py(y2)); c.stroke();
      c.strokeStyle = "#7d5e3f"; c.lineWidth = 20;
      c.beginPath(); c.moveTo(px(x1), py(y1)); c.lineTo(px(x2), py(y2)); c.stroke();
    };
    // RUES PERMANENTES : l'avenue relie les bâtiments, une ruelle descend de
    // chacun — même sans mission (une bourgade a ses rues au repos)
    const hx = scene.houses.map((o) => o.x);
    const cx = hx.length ? (Math.min(...hx) + Math.max(...hx)) / 2 : 50;
    if (hx.length) {
      dirt(Math.min(...hx), AV, Math.max(...hx), AV);
      scene.houses.forEach((o) => dirt(o.x, 26, o.x, AV));
      dirt(cx, AV, cx, 72);                     // ruelle vers la place centrale
    }
    // ruelles des chantiers de mission (par-dessus), quand il y en a
    scene.sites.forEach((s) => dirt(s.x, AV, s.x, s.y));

    // PLACE CENTRALE : esplanade de terre + puits, dans le bas
    plaza(c, px(cx), py(72));
    // fermes d'ambiance sur les côtés (décor, hors des colonnes de chantier)
    ambientHouse(c, px(8), py(82));
    ambientHouse(c, px(92), py(85));
    ambientHouse(c, px(cx - 22), py(88));

    // forêt : arbres denses sur les bords + coins, positions déterministes
    const tree = (x, y, s) => {
      if (!IMG.tree) return;
      c.drawImage(IMG.tree, 0, 0, 192, 192, Math.round(px(x) - s / 2),
        Math.round(py(y) - s * 0.82), s, s);
    };
    for (let i = 0; i < 74; i++) {
      const hsh = ((i * 2654435761) >>> 0);
      let x = (hsh % 100), y = ((hsh >> 7) % 100);
      // garder le CENTRE dégagé (bâtiments, agents, place : y6..y78, x6..x94)
      const central = x > 4 && x < 96 && y > 6 && y < 78;
      if (central) { if ((hsh & 1)) x = (x % 6); else x = 94 + (x % 6); }
      tree(x, Math.max(4, y), 58 + (hsh % 26));
    }

    // déco (buissons/rochers/champignons) : remplit le bas de la carte
    for (let i = 0; i < 22; i++) {
      const hsh = ((i * 40503 + 12345) >>> 0);
      const key = DECO[i % DECO.length];
      const im = IMG[key]; if (!im) continue;
      const x = 5 + (hsh % 90), y = 60 + ((hsh >> 8) % 36);
      const s = 34 + (hsh % 14);
      c.drawImage(im, 0, 0, 64, 64, Math.round(px(x) - s / 2), Math.round(py(y) - s / 2), s, s);
    }
    return off;
  }

  /* -- entités du premier plan (bâtiments, chantiers, persos) : Y-triées - */

  function drawBuilding(key, cx, baseY, label, color) {
    const im = IMG[key]; const H_ = BLD_H[key] || 90;
    if (im) {
      const s = H_ / im.height, w = im.width * s;
      E.ctx.drawImage(im, Math.round(cx - w / 2), Math.round(baseY - H_), Math.round(w), H_);
    }
    if (label) plate(label, cx, baseY + 4, color);
  }

  function drawPawn(cx, footY, frame, flip, alpha) {
    const im = IMG.pawn; if (!im) return;
    const dx = Math.round(cx - CHAR / 2), dy = Math.round(footY - CHAR * FOOT);
    E.ctx.globalAlpha = alpha == null ? 1 : alpha;
    if (flip) {
      E.ctx.save(); E.ctx.translate(Math.round(cx), 0); E.ctx.scale(-1, 1);
      E.ctx.drawImage(im, frame * 192, 0, 192, 192, Math.round(-CHAR / 2), dy, CHAR, CHAR);
      E.ctx.restore();
    } else {
      E.ctx.drawImage(im, frame * 192, 0, 192, 192, dx, dy, CHAR, CHAR);
    }
    E.ctx.globalAlpha = 1;
  }

  function drawFigures() {
    const w = E.cssW, h = E.cssH, now = E.now;
    const items = [];
    for (const ho of E.scene.houses) {
      const key = BUILDING[ho.key] || "house";
      items.push({ footY: ho.y / 100 * h, kind: "b", cx: ho.x / 100 * w,
        bkey: key, label: ho.dept.label.toUpperCase(), color: ho.dept.hex });
    }
    for (const s of E.scene.sites) {
      items.push({ footY: s.y / 100 * h, kind: "c", cx: s.x / 100 * w, label: s.project });
    }
    // entrepôt près de la place : se remplit du travail EN COURS (pas de tokens
    // trackés → on compte les agents au boulot). Décor si personne ne bosse.
    const hx = E.scene.houses.map((o) => o.x);
    const cxPct = hx.length ? (Math.min(...hx) + Math.max(...hx)) / 2 : 50;
    items.push({ footY: 73 / 100 * h, kind: "sh",
      cx: (cxPct + 22) / 100 * w, count: E.scene.busy || 0 });
    for (const n of E.npcs) items.push({ footY: n.y / 100 * h, kind: "n", npc: n });
    for (const key in E.figures) {
      const f = E.figures[key];
      items.push({ footY: f.y / 100 * h, kind: "f", fig: f });
    }
    items.sort((a, b) => a.footY - b.footY);

    for (const it of items) {
      if (it.kind === "b") drawBuilding(it.bkey, it.cx, it.footY, it.label, it.color);
      else if (it.kind === "c") {
        drawBuilding("construction", it.cx, it.footY, shortName(it.label), "#c8f04a");
      } else if (it.kind === "sh") {
        drawStorehouse(it.cx, it.footY, it.count);
      } else if (it.kind === "n") {
        drawPawn(it.npc.x / 100 * w, it.npc.y / 100 * h, Math.floor(now * 3) % 6, it.npc.flip, .75);
      } else {
        const f = it.fig;
        const frame = Math.floor((f.moving ? f.dist * 1.5 : now * 4)) % 6;
        drawPawn(f.x / 100 * w, f.y / 100 * h, frame, f.flip, f.disabled ? .45 : 1);
        label(f.name, f.x / 100 * w, f.y / 100 * h + nameOffset(f.home.x),
          f.disabled ? "#cfd3da" : "#ffffff");
        if (f.working && f.run) bubble(f, f.x / 100 * w, f.y / 100 * h - CHAR + 6);
      }
    }
  }

  function draw() {
    const ctx = E.ctx;
    ctx.clearRect(0, 0, E.cssW, E.cssH);
    if (E.ground) ctx.drawImage(E.ground, 0, 0);
    else { ctx.fillStyle = "#4b6b34"; ctx.fillRect(0, 0, E.cssW, E.cssH); }
    if (!IMG || !IMG.pawn) {
      ctx.fillStyle = "#fff"; ctx.font = "14px 'JetBrains Mono', monospace";
      ctx.textAlign = "center"; ctx.fillText("chargement du village…", E.cssW / 2, E.cssH / 2);
      return;
    }
    drawFigures();
  }

  /* -- texte lisible sur l'herbe (contour sombre) ---------------------- */

  function label(text, cx, y, color) {
    const ctx = E.ctx;
    ctx.font = "bold 11px 'JetBrains Mono', monospace";
    ctx.textAlign = "center"; ctx.textBaseline = "top";
    ctx.lineWidth = 3; ctx.strokeStyle = "rgba(11,12,17,.85)";
    ctx.strokeText(text, Math.round(cx), Math.round(y));
    ctx.fillStyle = color; ctx.fillText(text, Math.round(cx), Math.round(y));
  }

  function plate(text, cx, y, color) {
    const ctx = E.ctx;
    ctx.font = "bold 11px 'JetBrains Mono', monospace";
    ctx.textAlign = "center"; ctx.textBaseline = "top";
    const wtxt = ctx.measureText(text).width;
    ctx.fillStyle = "rgba(11,12,17,.72)";
    ctx.fillRect(Math.round(cx - wtxt / 2 - 6), Math.round(y), Math.round(wtxt + 12), 17);
    ctx.fillStyle = color || "#edeef2";
    ctx.fillText(text, Math.round(cx), Math.round(y + 3));
  }

  // grenier en bois : compteur du travail en cours (⛃ N au travail)
  function drawStorehouse(cx, footY, count) {
    const c = E.ctx; cx = Math.round(cx); const y = Math.round(footY);
    c.fillStyle = "#6b4f34"; c.fillRect(cx - 18, y - 34, 36, 34);          // corps
    c.fillStyle = "#7d5e3f"; c.fillRect(cx - 18, y - 22, 36, 4);
    c.fillRect(cx - 18, y - 12, 36, 4);                                    // planches
    c.fillStyle = "#9a5f34"; c.beginPath();
    c.moveTo(cx - 22, y - 34); c.lineTo(cx, y - 48); c.lineTo(cx + 22, y - 34);
    c.closePath(); c.fill();                                              // toit
    c.fillStyle = "#7a4c2a"; c.fillRect(cx - 22, y - 35, 44, 4);
    c.fillStyle = "#5a3f28"; c.fillRect(cx - 6, y - 15, 12, 15);           // porte
    plate("⛃ " + count, cx, y + 4, count ? "#e8c26a" : "#9aa0ab");
  }

  function bubble(f, cx, y) {
    const ctx = E.ctx;
    // ellipse animée : l'agent « réfléchit » (Dev. → Dev.. → Dev...)
    const dots = ".".repeat(1 + (Math.floor((E.now || 0) * 2) % 3));
    const txt = (f.run.title || f.run.stage || "") + dots + (f.run.tier ? " ⚡" : "");
    ctx.font = "9px 'JetBrains Mono', monospace";
    ctx.textAlign = "center"; ctx.textBaseline = "top";
    const wtxt = Math.min(120, ctx.measureText(txt).width);
    ctx.fillStyle = "rgba(20,22,30,.92)";
    ctx.fillRect(Math.round(cx - wtxt / 2 - 5), Math.round(y - 2), Math.round(wtxt + 10), 14);
    ctx.fillStyle = "#edeef2";
    ctx.save(); ctx.beginPath();
    ctx.rect(Math.round(cx - wtxt / 2 - 4), Math.round(y - 2), Math.round(wtxt + 8), 14); ctx.clip();
    ctx.fillText(txt, Math.round(cx), Math.round(y)); ctx.restore();
  }

  function shortName(slug) {
    const s = String(slug).replace(/^\d{4}-\d{2}-\d{2}-/, "");
    return s.length > 20 ? s.slice(0, 19) + "…" : s;
  }

  /* -- PNJ : villageois qui déambulent (vie ambiante) ------------------- */

  function makeNpcs() {
    return Array.from({ length: 3 }, (_, i) => {
      const hsh = ((i * 2246822519) >>> 0);
      return { cx: 16 + (hsh % 68), cy: 80 + ((hsh >> 8) % 14),
        rx: 4 + (hsh % 5), ry: 2 + ((hsh >> 4) % 3),
        phase: (hsh % 628) / 100, speed: .3 + (hsh % 30) / 100,
        x: 0, y: 0, px: 0, flip: false };
    });
  }
  function stepNpcs(now) {
    for (const n of E.npcs) {
      n.px = n.x;
      n.x = n.cx + Math.cos(now * n.speed + n.phase) * n.rx;
      n.y = n.cy + Math.sin(now * n.speed + n.phase) * n.ry;
      if (n.x < n.px - .01) n.flip = true; else if (n.x > n.px + .01) n.flip = false;
    }
  }

  /* -- déplacement : chemins sur routes (identique v-routes) ------------ */

  function buildPaths(scene) {
    const AV = VMOVE.AVENUE_Y;
    const houseX = {}; scene.houses.forEach((o) => (houseX[o.key] = o.x));
    const siteX = {}; scene.sites.forEach((s) => (siteX[s.project] = s.x));
    for (const key in E.figures) {
      const f = E.figures[key];
      if (!f.dirty) continue;
      f.dirty = false;
      const from = { x: f.x, y: f.y }, to = { x: f.gx, y: f.gy };
      if (Math.abs(from.x - to.x) < 0.2 && Math.abs(from.y - to.y) < 0.2) {
        f.path = []; f.pi = 0; f.moving = false; continue;
      }
      const homeCol = houseX[f.deptKey] != null ? houseX[f.deptKey] : f.home.x;
      if (f.working && f.run && siteX[f.run.project] != null) {
        f.lastWorkCol = siteX[f.run.project];
        f.path = VMOVE.buildPath(from, to, homeCol, f.lastWorkCol, AV);
      } else {
        const fromCol = f.lastWorkCol != null ? f.lastWorkCol : from.x;
        f.path = VMOVE.buildPath(from, to, fromCol, homeCol, AV);
      }
      f.pi = 0;
    }
  }

  function snapToGoals() {
    for (const key in E.figures) {
      const f = E.figures[key];
      f.x = f.gx; f.y = f.gy; f.path = []; f.pi = 0; f.moving = false;
    }
  }

  /* -- boucle + cycle de vie ------------------------------------------- */

  function loop(t) {
    if (!E || !E.running) return;
    if (!E.canvas.isConnected) { stop(); return; }
    let dt = (t - E.last) / 1000; E.last = t;
    if (dt > 0.1) dt = 0.1;
    E.now += dt;
    for (const key in E.figures) VM.stepAlong(E.figures[key], dt, VM.SPEED);
    stepNpcs(E.now);
    draw();
    E.raf = requestAnimationFrame(loop);
  }

  function measure() {
    const root = E.root;
    const dpr = Math.max(1, Math.floor(window.devicePixelRatio || 1));
    E.cssW = root.clientWidth || 820; E.cssH = root.clientHeight || 480;
    E.canvas.width = E.cssW * dpr; E.canvas.height = E.cssH * dpr;
    E.canvas.style.width = E.cssW + "px"; E.canvas.style.height = E.cssH + "px";
    E.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    E.ctx.imageSmoothingEnabled = false;
  }

  function start(root, scene) {
    stop();
    const canvas = document.createElement("canvas");
    canvas.id = "village-canvas";
    root.appendChild(canvas);
    E = { root, canvas, ctx: canvas.getContext("2d"), scene, figures: {},
      npcs: makeNpcs(), ground: null, raf: 0, last: 0, now: 0, running: false,
      rm: matchMedia("(prefers-reduced-motion:reduce)").matches, onVis: null, onResize: null };
    measure();
    VM.reconcile(E.figures, scene.figures);
    buildPaths(scene);
    draw();                                   // 1re frame (« chargement… » si pas prêt)

    loadImages().then(() => {
      if (!E) return;
      E.ground = bakeGround(E.scene);
      if (E.rm) { snapToGoals(); draw(); return; }
      draw();
      if (!E.running) { E.running = true; E.last = performance.now(); E.raf = requestAnimationFrame(loop); }
    });

    E.onVis = () => {
      if (!E) return;
      if (document.hidden) { cancelAnimationFrame(E.raf); E.running = false; }
      else if (!E.running && !E.rm && IMG) { E.running = true; E.last = performance.now(); E.raf = requestAnimationFrame(loop); }
    };
    E.onResize = () => { if (!E) return; measure(); if (IMG) E.ground = bakeGround(E.scene); draw(); };
    document.addEventListener("visibilitychange", E.onVis);
    window.addEventListener("resize", E.onResize);
  }

  function stop() {
    if (!E) return;
    E.running = false; cancelAnimationFrame(E.raf);
    if (E.onVis) document.removeEventListener("visibilitychange", E.onVis);
    if (E.onResize) window.removeEventListener("resize", E.onResize);
    E = null;
  }

  /* -- exposé à app.js ------------------------------------------------- */

  window.VIEWS.village = async function village() {
    const st = await loadScene();
    village._pending = st;
    return H.html`
      <div class="eyebrow">Équipe en mouvement</div>
      <div class="vhead"><div>
        <h1 class="serif">Le <em>village</em>.</h1>
        <p class="lead">Chaque département a son bâtiment ; chaque mission fait
        lever un chantier où ses agents convergent. Assets pixel-art repris
        d'<a href="https://github.com/FulAppiOS/Agent-Quest" target="_blank"
        rel="noopener">Agent-Quest</a> (Tiny Swords, CC0).</p>
      </div></div>
      <hr class="seam" />
      <div class="vstage">
        <div class="vscroll"><div class="village" id="village"></div></div>
        <div class="vlog" id="vlog"></div>
      </div>`;
  };

  window.VIEWS.villageMount = function () {
    const root = document.getElementById("village");
    const st = window.VIEWS.village._pending;
    if (root && st) { start(root, st.scene); updateLog(st.activity); }
  };

  window.VIEWS.villageTick = async function () {
    if (!E) return;
    const st = await loadScene();
    if (!E) return;
    const before = E.scene.sites.map((s) => s.project).join("|");
    E.scene = st.scene;
    VM.reconcile(E.figures, st.scene.figures);
    buildPaths(st.scene);
    if (IMG && st.scene.sites.map((s) => s.project).join("|") !== before) E.ground = bakeGround(st.scene);
    if (E.rm) { snapToGoals(); draw(); }
    updateLog(st.activity);
  };

  window.VIEWS.villageUnmount = function () { stop(); };
})();
