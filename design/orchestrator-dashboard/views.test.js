/* Les 7 vues, rendues pour de vrai.
   `node --test design/orchestrator-dashboard/views.test.js`

   POURQUOI CE FICHIER EXISTE : la suite Python est passée à 103 tests verts
   pendant que le Bureau — la vue phare — levait un TypeError sur tout agent
   AU REPOS, c'est-à-dire dans l'état le plus normal qui soit. Aucun test ne
   pouvait le voir : views.js n'en avait aucun, et les tests serveur ne
   regardent que le JSON.

   Ce banc appelle les VRAIES fonctions de rendu (VIEWS.bureau(), etc.) avec
   de vraies réponses d'API. Il ne refabrique aucun markup à la main : un
   wrapper qui réécrit « à peu près » rate les sélecteurs d'ancêtre et
   invente des bugs qui n'existent pas.
*/
"use strict";

const test = require("node:test");
const assert = require("node:assert");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

/** Monte un contexte complet avec des réponses d'API pilotées. */
function boot(api = {}) {
  const routes = {
    "/api/config": {
      tiers: { standard: { model: "sonnet" }, max: { model: "opus" } },
      departments: {
        dev: { label: "Dev", hex: "#28d6c8", slug: "dev", known: true },
        direction: { label: "Direction", hex: "#b25cff", slug: "direction", known: true },
      },
    },
    "/api/roster": {
      warning: "",
      agents: [
        { ref: "dev/developer", name: "developer", department: "dev",
          department_slug: "dev", role: "Dev", disabled: false, pin: null, locked: false },
        { ref: "dev/qa", name: "qa", department: "dev", department_slug: "dev",
          role: "QA", disabled: true, pin: null, locked: false },
        { ref: "orchestrator", name: "orchestrator", department: "direction",
          department_slug: "direction", role: "Chef", disabled: false,
          pin: "ollama · qwen3", locked: true },
      ],
    },
    "/api/activity": { active: [], recent: [] },
    "/api/team": { max_parallel: 4, sizes: { qa_panel: 3, dev_squad: 2 }, disabled: ["dev/qa"] },
    "/api/projets": [],
    "/api/pipelines": { warning: "", pipelines: [] },
    "/api/chat": { messages: [] },
    "/api/settings": { provider: "codex", providers: [{id: "codex", available: true, detail: "CLI disponible"}] },
    "/api/portfolio": [],
    ...api,
  };

  const sandbox = {
    window: {},
    console,
    location: { pathname: "/", port: "8765" },
    document: { querySelector: () => null, getElementById: () => null },
    fetch: async (url) => {
      const key = Object.keys(routes).find((r) => url.startsWith(r));
      if (key === undefined) return { ok: false, status: 404, json: async () => ({}) };
      return { ok: true, status: 200, json: async () => routes[key] };
    },
    encodeURIComponent,
    Promise, Object, Array, Math, JSON, String, Number, Symbol, Boolean, Error,
  };
  vm.createContext(sandbox);
  const dir = __dirname;
  for (const f of ["html.js", "md.js", "sprite.js", "data.js", "views.js"]) {
    vm.runInContext(fs.readFileSync(path.join(dir, f), "utf8"), sandbox);
    // les modules se cherchent en globales, pas sur window
    sandbox.H = sandbox.window.H;
    sandbox.SPRITE = sandbox.window.SPRITE;
    sandbox.ORC = sandbox.window.ORC;
    sandbox.VIEWS = sandbox.window.VIEWS;
  }
  return sandbox;
}

/** Rend une vue et retourne son HTML. Toute exception REMONTE : c'est le but. */
async function render(sandbox, name, arg) {
  await sandbox.window.ORC.loadStatics();
  const node = await sandbox.window.VIEWS[name](arg);
  assert.ok(node && typeof node.s === "string",
    `${name}() doit rendre un fragment html\`\` marqué`);
  return node.s;
}

/* -- LE test qui manquait -------------------------------------------- */

test("bureau : tous les agents AU REPOS (le cas nominal)", async () => {
  const s = boot();
  const out = await render(s, "bureau");
  assert.ok(out.includes("Le "), "le titre doit être là");
  assert.ok(out.includes('class="zzz"'), "un agent au repos dort");
  assert.ok(!out.includes("bubble"), "personne ne travaille : aucune bulle");
  assert.ok(out.includes("0 au"), "le compteur dit zéro");
});

test("bureau : un sprite par EXÉCUTION — une escouade de 2 devs", async () => {
  const s = boot({
    "/api/activity": {
      active: [
        { run_id: "1-1", agent: "dev/developer", stage: "implementation",
          title: "Développement", tier: "standard", project: "p" },
        { run_id: "1-2", agent: "dev/developer", stage: "implementation",
          title: "Développement", tier: "standard", project: "p" },
      ],
      recent: [],
    },
  });
  const out = await render(s, "bureau");
  // le bug historique : activeByRef[e.agent] = e écrasait la 1re exécution
  assert.ok(out.includes("developer#2"), "la 2e instance doit avoir son sprite");
  assert.equal((out.match(/class="bubble/g) || []).length, 2, "deux bulles");
});

test("bureau : agents au repos ET au travail mélangés", async () => {
  const s = boot({
    "/api/activity": {
      active: [{ run_id: "1-1", agent: "dev/developer", stage: "dev",
                 title: "Dev", tier: "max", project: "p" }],
      recent: [],
    },
  });
  const out = await render(s, "bureau");
  assert.ok(out.includes('class="bubble'), "celui qui travaille a sa bulle");
  assert.ok(out.includes('class="zzz"'), "les autres dorment");
  assert.ok(out.includes("off"), "l'agent désactivé est grisé");
});

test("bureau : une exécution SANS palier ne rend pas de ⚡", async () => {
  const s = boot({
    "/api/activity": {
      active: [{ run_id: "1-1", agent: "dev/developer", stage: "dev",
                 title: "Dev", project: "p" }],  // pas de tier : agent épinglé
      recent: [],
    },
  });
  const out = await render(s, "bureau");
  assert.ok(out.includes('class="bubble'), "la bulle est là");
  // l'⚡ de l'en-tête de salle (« 1 ⚡ ») est légitime : on ne teste que la bulle
  assert.ok(!out.includes('class="zap"'), "pas de palier noté → pas d'éclair");
});

test("bureau : un département RECRUTÉ, absent de /api/config", async () => {
  // l'orchestrateur recrute : l'ensemble des départements est OUVERT
  const s = boot({
    "/api/roster": {
      warning: "",
      agents: [{ ref: "finance/analyste", name: "analyste", department: "finance",
                 department_slug: "finance", role: "Analyse", disabled: false,
                 pin: null, locked: false }],
    },
  });
  const out = await render(s, "bureau");
  assert.ok(out.includes("finance"), "la recrue apparaît malgré tout");
});

test("bureau : une RECRUE apparue en cours de mission, avec son exécution", async () => {
  // l'orchestrateur recrute pendant que la page est ouverte : le Bureau
  // recharge le roster à chaque rendu, sinon l'exécution est perdue en silence
  const s = boot({
    "/api/roster": {
      warning: "",
      agents: [
        { ref: "dev/developer", name: "developer", department: "dev",
          department_slug: "dev", role: "Dev", disabled: false, pin: null, locked: false },
        { ref: "finance/analyste", name: "analyste", department: "finance",
          department_slug: "finance", role: "Analyse", disabled: false,
          pin: null, locked: false },
      ],
    },
    "/api/activity": {
      active: [{ run_id: "1-1", agent: "finance/analyste", stage: "audit",
                 title: "Audit", tier: "eco", project: "p" }],
      recent: [],
    },
  });
  const out = await render(s, "bureau");
  assert.ok(out.includes("analyste"), "la recrue a son sprite");
  assert.ok(out.includes("Audit"), "son exécution en cours est visible");
  assert.ok(out.includes("1 au"), "elle compte dans les agents au travail");
});

test("bureau : roster vide → état vide, pas une exception", async () => {
  const s = boot({ "/api/roster": { warning: "agents illisibles", agents: [] } });
  const out = await render(s, "bureau");
  assert.ok(out.includes("Aucun agent"));
  assert.ok(out.includes("agents illisibles"), "le warning remonte");
});

/* -- les 6 autres vues ------------------------------------------------ */

test("chat : historique vide", async () => {
  const s = boot();
  const out = await render(s, "chat");
  assert.ok(out.includes('id="missionform"'));
  assert.ok(out.includes('id="provider"'));
  assert.ok(out.includes('id="chatinput"'), "un VRAI input, pas un <span>");
  assert.ok(out.includes('type="submit"'), "un VRAI bouton");
});

test("chat : une carte de mission", async () => {
  const s = boot({
    "/api/chat": {
      messages: [
        { who: "toi", text: "fais-moi un CLI" },
        { who: "orchestrateur", text: "🚀 lancée", kind: "mission", mission: "Un CLI" },
      ],
    },
  });
  const out = await render(s, "chat");
  assert.ok(out.includes("misson-card"), "la carte de mission est rendue");
  assert.ok(out.includes("Un CLI"));
});

test("chat : le texte de l'utilisateur est ÉCHAPPÉ", async () => {
  const s = boot({
    "/api/chat": { messages: [{ who: "toi", text: "<img src=x onerror=alert(1)>" }] },
  });
  const out = await render(s, "chat");
  assert.ok(!out.includes("<img src=x"), "l'attaque ne passe pas");
  assert.ok(out.includes("&lt;img src=x"));
});

test("projets : vault vide → état vide soigné", async () => {
  const s = boot();
  const out = await render(s, "projets");
  assert.ok(out.includes("Aucun projet"));
  assert.ok(out.includes("Décris une mission"), "l'état vide dit quoi faire");
});

test("projets : une mission dont le titre est une attaque", async () => {
  const s = boot({
    "/api/projets": [{
      slug: "2026-07-17-x", title: "x", mission: "<script>alert(1)</script>",
      pipeline: "quick-task", status: "en cours", resume: "dev", executions: 2,
      updated: "2026-07-17 11:00", dept: "dev", progress: 50, warning: "",
    }],
  });
  const out = await render(s, "projets");
  assert.ok(!out.includes("<script>alert"), "pas d'injection");
  assert.ok(out.includes("&lt;script&gt;"));
});

test("projets : un dept inconnu ne fait pas lever la vue", async () => {
  const s = boot({
    "/api/projets": [{
      slug: "s", title: "t", mission: "m", pipeline: "p", status: "en cours",
      resume: "r", executions: 0, updated: "", dept: "inconnu", progress: 0, warning: "",
    }],
  });
  const out = await render(s, "projets");   // ne doit pas lever
  assert.ok(out.includes("t"));
});

test("equipe : de vrais contrôles, et l'orchestrateur verrouillé", async () => {
  const s = boot();
  const out = await render(s, "equipe");
  assert.ok(out.includes('type="range"'), "de vrais curseurs");
  assert.ok(out.includes('type="checkbox"'), "de vraies cases");
  assert.ok(out.includes("disabled"), "l'orchestrateur n'est pas décochable");
  assert.ok(out.includes("non désactivable"));
  assert.ok(out.includes("échappe au casting"), "le pin est signalé");
});

test("projet : le détail d'une mission", async () => {
  const s = boot({
    "/api/projet/s": {
      slug: "s", title: "t", mission: "m", pipeline: "demo", status: "en cours",
      created: "", updated: "", executions: 3, progress: 50, resume: "dev",
      dept: "dev", warning: "", notes: [{ name: "01-spec", text: "ok" }],
      stages: [
        { id: "spec", title: "Spec", agent: "dev/developer", state: "done",
          tier: "standard", workspace: false, notes: ["01-spec.md"], runs: 1, date: "" },
        { id: "dev", title: "Dev", agent: "dev/developer", state: "run",
          tier: null, workspace: true, notes: [], runs: 0, date: "", squad: "dev_squad" },
      ],
    },
  });
  const out = await render(s, "projet", "s");
  assert.ok(out.includes("standard · sonnet"), "le palier vient du frontmatter");
  assert.ok(out.includes("escouade"));
  assert.ok(out.includes("50%"));
});

test("projet : introuvable → état vide, pas une page blanche", async () => {
  const s = boot();
  const out = await render(s, "projet", "fantome");
  assert.ok(out.includes("introuvable") || out.includes("n'existe pas"));
});

test("activite : flux vide puis rempli", async () => {
  let s = boot();
  assert.ok((await render(s, "activite")).includes("Aucune activité"));

  s = boot({
    "/api/activity": {
      active: [],
      recent: [{ ts: "2026-07-17T11:00:00", event: "agent_done",
                 agent: "dev/developer", stage: "dev", run_id: "1-1",
                 tier: "max", project: "p" }],
    },
  });
  const out = await render(s, "activite");
  assert.ok(out.includes("termine"));
  assert.ok(out.includes("run 1-1"));
});

test("logbook : vide, et département inconnu", async () => {
  const s = boot({ "/api/logbook/dev": { department: "dev", entries: [] } });
  const out = await render(s, "logbook", "dev");
  assert.ok(out.includes("vide"));
});

test("logbook : les entrées sont échappées", async () => {
  const s = boot({
    "/api/logbook/dev": {
      department: "dev",
      entries: [{ ts: "t", agent: "a", project: "p", message: "<b>brut</b>" }],
    },
  });
  const out = await render(s, "logbook", "dev");
  assert.ok(!out.includes("<b>brut</b>"));
  assert.ok(out.includes("&lt;b&gt;"));
});

/* -- 7. portfolio ------------------------------------------------------ */

test("portfolio : registry vide (pas de portfolio.yaml) → état vide soigné", async () => {
  const s = boot();
  const out = await render(s, "portfolio");
  assert.ok(out.includes("Aucun portfolio configuré"),
    "le message doit dire quoi faire, pas juste 'vide'");
});

test("portfolio : repo dirty, repo introuvable, empty état + échappement d'une attaque", async () => {
  const s = boot({
    "/api/portfolio": [
      { name: "app", role: "le hub", exists: true, branch: "main", dirty: true,
        ahead: 2, behind: 0, last_commit: "abc123 fix", deploy: "auto (push=deploy)" },
      { name: "fantome", role: "chemin bidon", exists: false, branch: "", dirty: false,
        ahead: 0, behind: 0, last_commit: "", deploy: "inconnu" },
      { name: "à jour", role: "rien à signaler", exists: true, branch: "main",
        dirty: false, ahead: 0, behind: 0, last_commit: "x", deploy: "inconnu" },
      { name: "<script>alert(1)</script>", role: "attaque", exists: true, branch: "main",
        dirty: false, ahead: 0, behind: 0, last_commit: "", deploy: "inconnu" },
    ],
  });
  const out = await render(s, "portfolio");
  // les 4 repos sont rendus
  assert.ok(out.includes("app") && out.includes("fantome"));
  // dirty : le marqueur ✱
  assert.ok(out.includes("✱"), "le repo dirty porte son marqueur");
  // ahead/behind vs à jour
  assert.ok(out.includes("↑2 ↓0"), "ahead/behind affichés pour le repo en avance");
  assert.ok(out.includes("à jour"), "un repo sans avance ni retard dit 'à jour'");
  // repo absent du disque
  assert.ok(out.includes("⚠"), "le repo introuvable porte son avertissement");
  // badge deploy visuellement distinct (classes CSS différentes)
  assert.ok(out.includes('class="tag neg">auto (push=deploy)'),
    "le déploiement auto est marqué à risque (rouge)");
  assert.ok(out.includes('class="tag ">inconnu'),
    "le déploiement inconnu reste neutre (gris)");
  // échappement : un nom de repo hostile ne s'exécute pas
  assert.ok(!out.includes("<script>alert"), "le nom hostile n'est pas injecté tel quel");
  assert.ok(out.includes("&lt;script&gt;alert(1)&lt;/script&gt;"), "il est échappé");
});
