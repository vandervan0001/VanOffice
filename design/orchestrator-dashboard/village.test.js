/* La scène du village — fonction pure, déterministe.
   `node --test design/orchestrator-dashboard/village.test.js`

   Le rendu (la MARCHE) ne se teste pas sans horloge de rendu ; la SCÈNE, si :
   qui va où, avec quelle clé stable. C'est elle qui porte toute la logique. */
"use strict";

const test = require("node:test");
const assert = require("node:assert");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

function boot() {
  const s = { window: {}, fetch: async () => ({ ok: true, json: async () => ({}) }),
              Set, Object, Math, JSON, String, Number, Array, Promise, console };
  vm.createContext(s);
  vm.runInContext(fs.readFileSync(path.join(__dirname, "data.js"), "utf8"), s);
  return s.window.ORC;
}

const AGENTS = [
  { ref: "dev/developer", department: "dev", disabled: false },
  { ref: "dev/qa", department: "dev", disabled: false },
  { ref: "product/product-manager", department: "product", disabled: false },
  { ref: "orchestrator", department: "direction", disabled: false },
];

const idle = { active: [], recent: [] };

test("vault au repos : une figure par agent, toutes chez elles", () => {
  const ORC = boot();
  const scene = ORC.villageScene(AGENTS, idle);
  assert.equal(scene.figures.length, AGENTS.length);
  assert.equal(scene.sites.length, 0, "aucune mission → aucun chantier");
  for (const f of scene.figures) {
    assert.equal(f.working, false);
    assert.deepEqual(f.target, f.home, "au repos, la cible EST la maison");
  }
});

test("une maison par département, y compris un RECRUTÉ", () => {
  const ORC = boot();
  const withRecruit = [...AGENTS, { ref: "finance/analyste", department: "finance", disabled: false }];
  const scene = ORC.villageScene(withRecruit, idle);
  const depts = scene.houses.map((h) => h.key).sort();
  assert.deepEqual(depts, ["dev", "direction", "finance", "product"]);
});

test("un agent au travail marche vers le chantier de SA mission", () => {
  const ORC = boot();
  const activity = { active: [
    { run_id: "1-1", agent: "dev/developer", stage: "impl", title: "Dev",
      tier: "standard", project: "cli-facturation" },
  ], recent: [] };
  const scene = ORC.villageScene(AGENTS, activity);
  assert.equal(scene.sites.length, 1);
  const dev = scene.figures.find((f) => f.ref === "dev/developer");
  assert.equal(dev.working, true);
  assert.equal(scene.busy, 1, "l'entrepôt compte 1 agent au travail");
  assert.notDeepEqual(dev.target, dev.home, "il quitte sa maison");
  // sa cible est bien au niveau du chantier
  const site = scene.sites[0];
  assert.ok(Math.abs(dev.target.x - site.x) < 20, "près du chantier en x");
});

test("ESCOUADE : 2 exécutions du même dev = 2 figures au même chantier, espacées", () => {
  const ORC = boot();
  const activity = { active: [
    { run_id: "1-1", agent: "dev/developer", stage: "impl", project: "p" },
    { run_id: "1-2", agent: "dev/developer", stage: "impl", project: "p" },
  ], recent: [] };
  const scene = ORC.villageScene(AGENTS, activity);
  const devs = scene.figures.filter((f) => f.ref === "dev/developer");
  assert.equal(devs.length, 2, "une figure par exécution");
  assert.deepEqual(devs.map((d) => d.key).sort(),
    ["dev/developer#0", "dev/developer#1"]);
  assert.notEqual(devs[0].target.x, devs[1].target.x, "espacées, pas superposées");
  assert.equal(scene.sites.length, 1, "un seul chantier pour une seule mission");
});

test("clé STABLE : au repos puis au travail, la figure #0 garde son identité", () => {
  const ORC = boot();
  const repos = ORC.villageScene(AGENTS, idle)
    .figures.find((f) => f.ref === "dev/developer");
  const travail = ORC.villageScene(AGENTS, { active: [
    { run_id: "1-1", agent: "dev/developer", stage: "x", project: "p" }], recent: [] })
    .figures.find((f) => f.ref === "dev/developer");
  assert.equal(repos.key, travail.key, "même clé → le sprite MARCHE, il ne saute pas");
  assert.equal(repos.key, "dev/developer#0");
});

test("deux missions distinctes = deux chantiers séparés", () => {
  const ORC = boot();
  const activity = { active: [
    { run_id: "1-1", agent: "dev/developer", stage: "x", project: "alpha" },
    { run_id: "2-1", agent: "dev/qa", stage: "y", project: "beta" },
  ], recent: [] };
  const scene = ORC.villageScene(AGENTS, activity);
  assert.equal(scene.sites.length, 2);
  const dev = scene.figures.find((f) => f.ref === "dev/developer");
  const qa = scene.figures.find((f) => f.ref === "dev/qa");
  assert.notDeepEqual(dev.target, qa.target, "chacun vers SON chantier");
});

test("aucune figure ne colle au bord : les étiquettes ne sont pas rognées", () => {
  const ORC = boot();
  // le pire cas réel : la maison DEV a 3 agents ; le sprite le plus à gauche
  // débordait et « developer » s'affichait « eloper »
  const scene = ORC.villageScene(AGENTS, idle);
  for (const f of scene.figures) {
    assert.ok(f.home.x >= 5 && f.home.x <= 95,
      `${f.key} déborde en x=${f.home.x}`);
    assert.ok(f.target.x >= 5 && f.target.x <= 95, `${f.key} cible hors carte`);
  }
});

test("un département BONDÉ (5 agents) reste dans la carte", () => {
  const ORC = boot();
  const bonde = Array.from({ length: 5 }, (_, i) =>
    ({ ref: `dev/a${i}`, department: "dev", disabled: false }));
  const scene = ORC.villageScene(bonde, idle);
  for (const f of scene.figures) {
    assert.ok(f.home.x >= 5 && f.home.x <= 95, `${f.key} déborde en x=${f.home.x}`);
  }
});

test("DÉTERMINISTE : deux appels identiques → positions identiques", () => {
  const ORC = boot();
  const a = JSON.stringify(ORC.villageScene(AGENTS, idle));
  const b = JSON.stringify(ORC.villageScene(AGENTS, idle));
  assert.equal(a, b, "aucun Math.random : les sprites ne tremblent pas");
});
