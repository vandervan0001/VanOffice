/* Tests de l'échappement — `node --test design/orchestrator-dashboard/`
   (lancés aussi par pytest via tests/test_frontend.py, skippés si node manque)

   C'est la garantie que le serveur tenait avant ce chantier (html.escape) et
   que le client doit désormais tenir seul. */
"use strict";

const test = require("node:test");
const assert = require("node:assert");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const sandbox = { window: {} };
vm.createContext(sandbox);
vm.runInContext(
  fs.readFileSync(path.join(__dirname, "html.js"), "utf8"), sandbox);
const { html, esc, color, render } = sandbox.window.H;

test("le texte interpolé est échappé", () => {
  const attaque = '<img src=x onerror=alert(1)>';
  assert.equal(html`<p>${attaque}</p>`.s,
    "<p>&lt;img src=x onerror=alert(1)&gt;</p>");
});

test("les guillemets sont échappés — un attribut quoté ne s'échappe pas", () => {
  const attaque = '" onmouseover="alert(1)';
  const out = html`<div title="${attaque}"></div>`.s;
  assert.ok(!out.includes('" onmouseover'));
  assert.ok(out.includes("&quot;"));
});

test("l'apostrophe est échappée (attribut en quotes simples)", () => {
  assert.ok(html`<i data-x='${"a'b"}'>`.s.includes("&#39;"));
});

test("un fragment html`` imbriqué N'EST PAS ré-échappé", () => {
  const ligne = html`<td>${"<b>"}</td>`;
  const table = html`<table>${ligne}</table>`;
  // le fragment garde son balisage, mais la donnée reste échappée
  assert.equal(table.s, "<table><td>&lt;b&gt;</td></table>");
});

test("un tableau de fragments est joint sans ré-échappement", () => {
  const lignes = ["a", "<b>"].map((x) => html`<li>${x}</li>`);
  assert.equal(html`<ul>${lignes}</ul>`.s, "<ul><li>a</li><li>&lt;b&gt;</li></ul>");
});

test("un tableau de CHAÎNES est échappé élément par élément", () => {
  assert.equal(html`<p>${["<a>", "<b>"]}</p>`.s, "<p>&lt;a&gt;&lt;b&gt;</p>");
});

test("null, undefined et false ne rendent rien (pattern cond && html``)", () => {
  assert.equal(html`<p>${null}${undefined}${false}</p>`.s, "<p></p>");
  assert.equal(html`<p>${0}</p>`.s, "<p>0</p>"); // 0 n'est pas rien
});

test("une chaîne qui ressemble à du HTML construit n'est pas crue sur parole", () => {
  // un objet venu du JSON ne peut pas se faire passer pour un fragment :
  // le marqueur est un Symbol local, non sérialisable en JSON
  const usurpateur = JSON.parse('{"s": "<script>alert(1)</script>"}');
  assert.ok(!html`<p>${usurpateur}</p>`.s.includes("<script>"));
});

test("color() valide au lieu d'échapper : un style n'est pas du texte", () => {
  assert.equal(color("#28d6c8"), "#28d6c8");
  assert.equal(color("#abc"), "#abc");
  // l'injection CSS ne contient aucun caractère à échapper
  assert.equal(color("red;background-image:url(https://evil/?c=x)"), "#8b91a0");
  assert.equal(color("javascript:alert(1)"), "#8b91a0");
  assert.equal(color(undefined), "#8b91a0");
});

test("esc() sur les 5 caractères", () => {
  assert.equal(esc(`&<>"'`), "&amp;&lt;&gt;&quot;&#39;");
  assert.equal(esc(null), "");
});

test("render() n'accepte que du HTML construit ici", () => {
  const el = { innerHTML: "" };
  render(el, html`<b>${"<i>"}</b>`);
  assert.equal(el.innerHTML, "<b>&lt;i&gt;</b>");
  render(el, "<script>alert(1)</script>"); // une chaîne nue est échappée
  assert.ok(!el.innerHTML.includes("<script>"));
});
