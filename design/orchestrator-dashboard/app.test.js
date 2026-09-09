import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";

test("le bouton Réessayer relance la vue après erreur et conserve le brouillon", async () => {
  const listeners = new Map();
  const makeElement = (selector = "") => ({
    selector, children: [], disabled: false, scrollTop: 0, scrollHeight: 0,
    addEventListener(type, fn) { listeners.set(`${selector}:${type}`, fn); },
    querySelector(sel) { return this.children.find((x) => x.selector === sel) || null; },
    querySelectorAll(sel) { return sel === "[data-retry]" ? this.children.filter((x) => x.selector === sel) : []; },
    scrollTo() {},
  });
  const views = makeElement("#views");
  const main = makeElement(".main");
  const nav = makeElement("#snav");
  const navClicks = {};
  const navButton = (route) => ({ dataset: { route }, classList: { toggle() {} }, addEventListener(type, fn) { if (type === "click") navClicks[route] = fn; } });
  nav.querySelectorAll = (selector) => selector === ".nav" ? [navButton("chat"), navButton("projets")] : [];
  let retryButton;
  let rendered = "";
  let intervals = 0;
  const H = {
    html(strings, ...values) {
      const text = strings.reduce((out, s, i) => {
        const value = values[i] && typeof values[i] === "object" ? values[i].text : values[i];
        return out + s + (value ?? "");
      }, "");
      return { text };
    },
    render(target, node) {
      rendered = node.text || "";
      retryButton = rendered.includes("data-retry") ? makeElement("[data-retry]") : null;
      target.children = retryButton ? [retryButton] : [];
    },
  };
  let calls = 0;
  let projectCalls = 0;
  let releaseProjects;
  const historyPushes = [];
  const context = {
    console, H,
    document: {
      getElementById(id) {
        if (id === "views") return views;
        if (id === "snav") return nav;
        if (["port", "crumb"].includes(id) || rendered.includes(`id="${id}"`)) return makeElement(`#${id}`);
        return null;
      },
      querySelector(sel) { return sel === ".main" ? main : null; },
    },
    location: { pathname: "/chat", port: "8765" },
    history: { pushState(_state, _title, path) { historyPushes.push(path); } },
    addEventListener() {},
    setInterval() { intervals += 1; return intervals; }, clearInterval() {},
    window: {},
  };
  context.window = context;
  context.ORC = {
    state: { chatBusy: false, chatDraft: "brouillon à conserver", missionDraft: "", departments: {}, tiers: {}, agents: [] },
    loadStatics: async () => {},
  };
  context.VIEWS = {
    async chat() {
      calls += 1;
      if (calls === 1) throw new Error("serveur indisponible");
      return { text: `<div id="chatlog"></div><form id="chatform"><textarea id="chatinput">${context.ORC.state.chatDraft}</textarea></form><form id="missionform"><textarea id="missioninput"></textarea><select id="provider"></select><select id="pipeline"></select><span id="settings-status"></span><span id="mission-status"></span></form>` };
    },
    chatMessage() { return { text: "" }; },
    async projets() {
      projectCalls += 1;
      if (projectCalls === 1) throw new Error("projets indisponibles");
      return new Promise((resolve) => { releaseProjects = () => resolve({ text: "projets lents" }); });
    },
  };
  vm.runInNewContext(fs.readFileSync(new URL("./app.js", import.meta.url), "utf8"), context, { filename: "app.js" });
  await new Promise((resolve) => setImmediate(resolve));
  assert.match(rendered, /Cette vue n'a pas pu s'afficher/);
  assert.equal(context.document.getElementById("provider"), null, "le panneau d’erreur n’a pas de formulaire de mission");
  assert.ok(retryButton, "l’erreur doit proposer une reprise");
  const click = listeners.get("[data-retry]:click");
  assert.ok(click);
  const first = click();
  const second = click();
  await Promise.all([first, second]);
  assert.equal(calls, 2, "deux clics ne doivent lancer qu’une reprise");
  assert.equal(context.ORC.state.chatDraft, "brouillon à conserver");
  assert.match(rendered, /brouillon à conserver/);
  assert.equal(historyPushes.length, 0, "Réessayer ne doit pas ajouter d’entrée d’historique");
  assert.equal(intervals, 0, "le chat reste une vue non polled");
  assert.ok(navClicks.projets, "le témoin de navigation doit être présent");
  const navigateProjects = navClicks.projets({});
  await new Promise((resolve) => setImmediate(resolve));
  await navigateProjects;
  assert.equal(historyPushes.length, 1, "la navigation réelle ajoute une seule entrée");
  assert.ok(retryButton, "la vue polled doit aussi afficher une reprise après erreur");
  const retryProjects = listeners.get("[data-retry]:click");
  const slowDraw = retryProjects();
  await new Promise((resolve) => setImmediate(resolve));
  assert.ok(navClicks.chat, "le témoin de navigation retour doit être présent");
  navClicks.chat({});
  await new Promise((resolve) => setImmediate(resolve));
  releaseProjects();
  await slowDraw;
  assert.match(rendered, /brouillon à conserver/, "un rendu lent quitté ne doit pas remplacer la nouvelle vue");
  assert.equal(historyPushes.length, 2, "le retour par navigation ajoute une entrée distincte");
  assert.equal(intervals, 1, "Projets reste une vue polled");
});
