/* Tests du rendu Markdown — `node --test design/orchestrator-dashboard/`
   (lancés aussi par pytest via tests/test_frontend.py, skippés si node manque)

   md.js rend le Markdown de l'orchestrateur en HTML. C'est une DEUXIÈME surface
   XSS (la 1re est html.js) : le texte d'un message est une donnée arbitraire.
   md.js ne doit émettre QUE des balises qu'il choisit, avec tout le texte
   échappé (via H) et les URLs validées par schéma. Ces tests le prouvent. */
"use strict";

const test = require("node:test");
const assert = require("node:assert");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

// md.js dépend de H (html.js) : on charge les deux dans le même sandbox.
const sandbox = { window: {} };
vm.createContext(sandbox);
for (const f of ["html.js", "md.js"]) {
  vm.runInContext(fs.readFileSync(path.join(__dirname, f), "utf8"), sandbox);
}
const MD = sandbox.window.MD;
const H = sandbox.window.H;
const r = (t) => MD.render(t).s;

/* -- contrat d'intégration ------------------------------------------------- */

test("render() rend un objet marqué H (insérable dans html`…` sans re-échapper)", () => {
  assert.equal(H.isMarked(MD.render("salut")), true);
});

/* -- inline ---------------------------------------------------------------- */

test("gras", () => {
  assert.ok(r("**gras**").includes("<strong>gras</strong>"));
});

test("italique", () => {
  assert.ok(r("*ital*").includes("<em>ital</em>"));
});

test("code inline", () => {
  assert.ok(r("`x = 1`").includes("<code"));
  assert.ok(r("`x = 1`").includes("x = 1"));
});

test("gras dans une liste", () => {
  const out = r("- **fort**");
  assert.ok(out.includes("<li"));
  assert.ok(out.includes("<strong>fort</strong>"));
});

/* -- blocs ----------------------------------------------------------------- */

test("titre ###", () => {
  const out = r("### Titre");
  assert.ok(out.includes("<h3"));
  assert.ok(out.includes("Titre</h3>"));
});

test("liste à puces", () => {
  const out = r("- a\n- b");
  assert.ok(out.includes("<ul"));
  assert.equal((out.match(/<li/g) || []).length, 2);
});

test("liste numérotée", () => {
  const out = r("1. a\n2. b");
  assert.ok(out.includes("<ol"));
  assert.equal((out.match(/<li/g) || []).length, 2);
});

test("tableau GFM", () => {
  const out = r("| Repo | Rôle |\n|---|---|\n| hq | commande |");
  assert.ok(out.includes("<table"));
  assert.ok(out.includes("<th") && out.includes("Repo"));
  assert.ok(out.includes("<td") && out.includes("commande"));
});

test("bloc de code clôturé", () => {
  const out = r("```\nligne1\nligne2\n```");
  assert.ok(out.includes("<pre"));
  assert.ok(out.includes("ligne1"));
});

test("le Markdown DANS un bloc de code n'est PAS interprété", () => {
  const out = r("```\n**pas gras** et - pas une puce\n```");
  assert.ok(!out.includes("<strong>"), "le ** dans un bloc de code doit rester littéral");
  assert.ok(out.includes("**pas gras**"));
});

test("citation", () => {
  assert.ok(r("> une citation").includes("<blockquote"));
});

test("paragraphe : les sauts de ligne simples sont préservés (<br>)", () => {
  const out = r("ligne A\nligne B");
  assert.ok(out.includes("<br"), "un \\n dans un paragraphe doit devenir <br>");
  assert.ok(out.includes("ligne A") && out.includes("ligne B"));
});

/* -- liens : schéma validé ------------------------------------------------- */

test("lien https rendu avec href", () => {
  const out = r("[Prysmial](https://prysmial.com)");
  assert.ok(out.includes('href="https://prysmial.com"'));
  assert.ok(out.includes(">Prysmial</a>"));
});

test("lien relatif interne autorisé", () => {
  assert.ok(r("[projets](/projets)").includes('href="/projets"'));
});

/* -- SÉCURITÉ : les vecteurs XSS ------------------------------------------- */

test("HTML brut dans le texte est échappé, jamais émis", () => {
  const out = r("<img src=x onerror=alert(1)>");
  assert.ok(!out.includes("<img"), "aucune balise <img> ne doit sortir");
  assert.ok(out.includes("&lt;img"));
});

test("HTML dans un bloc de code est échappé", () => {
  const out = r("```\n<script>alert(1)</script>\n```");
  assert.ok(!out.includes("<script>"), "aucune balise <script> littérale");
  assert.ok(out.includes("&lt;script&gt;"));
});

test("le texte d'un lien est échappé", () => {
  const out = r("[<img onerror=alert(1)>](https://ok.com)");
  assert.ok(!out.includes("<img"));
});

test("lien javascript: neutralisé (pas de href exécutable)", () => {
  const out = r("[clique](javascript:alert(1))");
  assert.ok(!/href="javascript:/i.test(out), "aucun href javascript:");
});

test("lien data: neutralisé", () => {
  const out = r("[x](data:text/html,<script>alert(1)</script>)");
  assert.ok(!/href="data:/i.test(out), "aucun href data:");
});

test("injection d'attribut via une URL avec guillemet est inerte", () => {
  // même si le schéma passait, H échappe le " ; on vérifie qu'aucun attribut
  // parasite (onmouseover=…) ne peut se refermer hors du href.
  const out = r('[x](https://a" onmouseover="alert(1))');
  assert.ok(!out.includes('onmouseover="alert'), "pas d'attribut injecté");
});

/* -- DISPONIBILITÉ : ReDoS / stack overflow (red-team) --------------------- */
// Le texte d'un message est une donnée arbitraire (l'agent peut recopier
// n'importe quoi). Sans borne, une ligne pathologique fige ou plante le rendu.

test("une ligne de milliers de '[' se rend vite (pas de ReDoS)", () => {
  // {timeout} de node:test n'interrompt pas un appel SYNCHRONE : on mesure.
  const t0 = Date.now();
  const out = MD.render("*[".repeat(4000)); // 8 000 caractères, pattern cubique
  const ms = Date.now() - t0;
  assert.equal(H.isMarked(out), true);
  assert.ok(ms < 500, `rendu trop lent (${ms} ms) — ReDoS non borné`);
});

test("une longue séquence d'emphase ne fait pas déborder la pile", () => {
  const out = MD.render("a*".repeat(30000)); // 60 000 caractères → stack overflow avant le fix
  assert.equal(H.isMarked(out), true);       // ne throw pas, retourne un marqué
});

test("une longue séquence de '~~' ne throw pas", () => {
  const out = MD.render("~~".repeat(20000));
  assert.equal(H.isMarked(out), true);
});

test("render() ne throw JAMAIS : au pire un fallback texte échappé et sûr", () => {
  const out = MD.render("**".repeat(30000) + "<img src=x onerror=alert(1)>");
  assert.equal(H.isMarked(out), true);
  assert.ok(!out.s.includes("<img"), "le fallback échappe aussi le HTML");
});
