/* ============================================================
   ORCHESTRATOR — Routeur (History API) & interactions
   ============================================================

   Deux règles non négociables, chacune payée par un bug évité :

   1. VRAIES URLs. Le prototype routait en mémoire, l'URL ne bougeait jamais :
      pas de partage de lien, pas de rechargement, pas de bouton Retour. Le
      serveur sait replier /p/<slug> et /log/<dept> sur index.html.

   2. LE CHAT N'EST JAMAIS RE-RENDU PAR UN TICK. Un setInterval(render, 2000)
      naïf sur une SPA qui rend par innerHTML efface la saisie en cours toutes
      les 2 s, fait sauter le focus, remet le scroll en haut, et un
      POST /api/chat en vol (un appel LLM, des dizaines de secondes) résout
      dans un DOM détruit — la réponse est perdue. Les vues qui montrent un
      état évolutif pollent seulement quand elles sont affichées.
*/
(function () {
  "use strict";

  const { html, render } = H;
  const V = window.VIEWS;
  const O = window.ORC;

  const views = document.getElementById("views");
  const crumb = document.getElementById("crumb");
  const nav = document.getElementById("snav");

  const POLLED = { bureau: true, activite: true, projets: true, projet: true };
  // Le village se rafraîchit AUTREMENT : pas de re-render innerHTML (qui
  // ferait sauter les sprites en pleine marche), mais un déplacement des
  // nœuds persistants. Son ticker vit ici, hors de POLLED.
  const TICKERS = { village: () => V.villageTick() };
  const TITLES = {
    chat: "Point de contact", projets: "Projets", projet: "Détail projet",
    equipe: "Curseurs & agents", bureau: "Bureau", activite: "Activité",
    logbook: "Logbooks", village: "Village", portfolio: "Portfolio",
  };

  let timer = null;
  let current = { name: "chat", arg: "" };
  let ticket = 0;   // invalide le rendu d'une vue quittée entre-temps

  /** L'URL → une vue et son argument. */
  function parse(pathname) {
    const path = pathname.replace(/\/+$/, "") || "/";
    if (path === "/" || path === "/chat") return { name: "chat", arg: "" };
    if (path === "/projets") return { name: "projets", arg: "" };
    if (path === "/bureau") return { name: "bureau", arg: "" };
    if (path === "/activite") return { name: "activite", arg: "" };
    if (path === "/equipe") return { name: "equipe", arg: "" };
    if (path === "/village") return { name: "village", arg: "" };
    if (path === "/logbook") return { name: "logbook", arg: "" };
    if (path === "/portfolio") return { name: "portfolio", arg: "" };
    if (path.startsWith("/p/")) {
      return { name: "projet", arg: decodeURIComponent(path.slice(3)) };
    }
    if (path.startsWith("/log/")) {
      return { name: "logbook", arg: decodeURIComponent(path.slice(5)) };
    }
    return { name: "chat", arg: "" };
  }

  function href(route) {
    if (route.name === "chat") return "/";
    if (route.name === "projet") return `/p/${route.arg}`;
    if (route.name === "logbook") return route.arg ? `/log/${route.arg}` : "/logbook";
    return `/${route.name}`;
  }

  async function draw(route, refresh = false) {
    // quitter une vue : couper la boucle rAF du village s'il tournait, sinon
    // elle continue sur un canvas détaché (fuite CPU). Idempotent hors village.
    if (V.villageUnmount) V.villageUnmount();
    const mine = ++ticket;
    let node;
    try {
      node = await V[route.name](route.arg);
    } catch (err) {
      // une vue ne doit JAMAIS blanchir la page
      node = html`<div class="callout" style="border-left-color:var(--neg)">
        <b>Cette vue n'a pas pu s'afficher.</b> ${String(err && err.message || err)}
        <div class="mono-note" style="margin-top:8px">Vérifie que VanOffice est toujours lancé, puis réessaie.</div>
        <button type="button" class="btn btn-ghost btn-sm" data-retry>Réessayer</button>
      </div>`;
    }
    if (mine !== ticket) return;  // on a changé de vue pendant le fetch
    const scroll = document.querySelector(".main").scrollTop;
    const notes = new Map([...views.querySelectorAll("details[data-note]")].map(el => [el.dataset.note, el.open]));
    render(views, html`<div class="view on ${refresh ? "refresh" : ""}">${node}</div>`);
    views.querySelectorAll("details[data-note]").forEach(el => {
      if (notes.has(el.dataset.note)) el.open = notes.get(el.dataset.note);
    });
    document.querySelector(".main").scrollTop = scroll;
    wire(route);
  }

  async function go(route, push) {
    current = route;
    crumb.textContent = TITLES[route.name] || route.name;
    nav.querySelectorAll(".nav").forEach((b) =>
      b.classList.toggle("on", b.dataset.route === route.name));
    if (push) history.pushState(null, "", href(route));
    document.querySelector(".main").scrollTo(0, 0);

    await draw(route);
    // Deux navigations rapprochées : le draw() de la 1re résout APRÈS que la
    // 2e a programmé son polling. Sans cette garde, il écrasait le timer de
    // la vue courante par un timer pour une vue quittée — qui ne fait plus
    // rien. Le Bureau cessait DÉFINITIVEMENT de se rafraîchir, sans erreur.
    if (current !== route) return;
    schedule(route);
  }

  /** Le rafraîchissement : réservé aux vues qui montrent le présent.
   *
   *  Les vues POLLED se re-rendent en entier. Le village, lui, a un TICKER :
   *  il déplace ses sprites sans reconstruire le DOM, pour ne pas interrompre
   *  la marche. Dans les deux cas, une seule minuterie à la fois. */
  function schedule(route) {
    if (timer) clearInterval(timer);
    timer = null;
    const ticker = TICKERS[route.name];
    if (ticker) {
      timer = setInterval(() => {
        if (current !== route) return;
        ticker().catch(err => { crumb.textContent = `Connexion interrompue · ${err.message}`; });
      }, 2000);
      return;
    }
    if (!POLLED[route.name]) return;
    timer = setInterval(() => {
      if (current !== route) return;
      draw(route, true);
    }, 2000);
  }

  /* -- interactions par vue --------------------------------------------- */

  function wire(route) {
    const retry = views.querySelector("[data-retry]");
    if (retry) {
      let busy = false;
      retry.addEventListener("click", async () => {
        if (busy || current !== route) return;
        busy = true;
        retry.disabled = true;
        await draw(route);
      });
      return;
    }
    views.querySelectorAll("[data-link][href]").forEach((el) => {
      el.style.cursor = "pointer";
      el.addEventListener("click", (ev) => {
        ev.preventDefault();
        go(parse(el.getAttribute("href")), true);
      });
    });
    if (route.name === "chat") { wireChat(); wireMission(); }
    if (route.name === "equipe") wireTeam();
    // le shell du village est rendu par innerHTML ; ses figures persistantes
    // se montent APRÈS, sur l'élément réel
    if (route.name === "village" && V.villageMount) V.villageMount();
  }

  function wireChat() {
    const log = document.getElementById("chatlog");
    const form = document.getElementById("chatform");
    const input = document.getElementById("chatinput");
    if (!form || !log) return;
    input.disabled = O.state.chatBusy;
    input.addEventListener("input", () => { O.state.chatDraft = input.value; });
    input.addEventListener("keydown", ev => {
      if (ev.key === "Enter" && !ev.shiftKey && !ev.isComposing) { ev.preventDefault(); form.requestSubmit(); }
    });
    log.scrollTop = log.scrollHeight;

    function bubble(who, text, pending) {
      const div = document.createElement("div");
      render(div, V.chatMessage({ who, text }));
      log.appendChild(div);
      log.scrollTop = log.scrollHeight;
      return div;
    }
    if (O.state.chatBusy) bubble("orchestrateur", "Réponse en cours…", true);

    form.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const message = input.value.trim();
      if (!message || O.state.chatBusy) return;
      O.state.chatBusy = true;
      O.state.chatDraft = "";
      input.value = "";
      input.disabled = true;
      bubble("toi", message);
      const pending = bubble("orc", "🎯 l'orchestrateur réfléchit…", true);
      try {
        const res = await O.sendChat(message);
        pending.remove();
        bubble("orc", res.text || "(pas de réponse)");
        // une mission vient d'être lancée : le Bureau s'anime déjà
      } catch (err) {
        pending.remove();
        bubble("orc", `❌ ${err.message || err}`);
      } finally {
        O.state.chatBusy = false;
        input.disabled = false;
        if (form.isConnected) input.focus();
        else if (current.name === "chat") await draw(current);
      }
    });
  }

  function wireMission() {
    const form = document.getElementById("missionform");
    const input = document.getElementById("missioninput");
    const selector = document.getElementById("provider");
    const settingsStatus = document.getElementById("settings-status");
    selector.addEventListener("change", async () => {
      selector.disabled = true;
      settingsStatus.textContent = "Enregistrement…";
      try {
        const result = await O.saveSettings(selector.value);
        await O.loadStatics();
        document.getElementById("provider-detail").textContent = result.providers.find(p => p.id === result.provider)?.detail || "";
        settingsStatus.textContent = "Enregistré";
      } catch (err) { settingsStatus.textContent = err.message; }
      finally { selector.disabled = false; }
    });
    input.addEventListener("input", () => { O.state.missionDraft = input.value; });
    form.querySelectorAll("[data-example]").forEach(button => button.addEventListener("click", () => {
      input.value = button.dataset.example;
      O.state.missionDraft = input.value;
      input.focus();
    }));
    form.addEventListener("submit", async ev => {
      ev.preventDefault();
      if (O.state.missionBusy || selector.disabled) return;
      const status = document.getElementById("mission-status");
      const button = form.querySelector('button[type="submit"]');
      O.state.missionBusy = true;
      button.disabled = true;
      status.textContent = "Lancement de la mission…";
      try {
        await O.launchMission(input.value.trim(), document.getElementById("pipeline").value);
        O.state.missionDraft = "";
        await go({ name: "projets", arg: "" }, true);
      } catch (err) { status.textContent = `Mission non lancée : ${err.message}`; }
      finally { O.state.missionBusy = false; button.disabled = false; }
    });
  }

  function wireTeam() {
    const form = document.getElementById("teamform");
    if (!form) return;
    const saved = document.getElementById("teamsaved");

    form.querySelectorAll('input[type="range"]').forEach((r) => {
      const out = document.getElementById(`cv-${r.name}`);
      r.addEventListener("input", () => { out.textContent = r.value; });
    });

    form.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      saved.textContent = "enregistrement…";
      const range = (n) => Number(form.querySelector(`input[name="${n}"]`).value);
      const disabled = Array.from(
        form.querySelectorAll('input[name="enabled"]:not(:disabled)'))
        .filter((c) => !c.checked).map((c) => c.value);
      try {
        // corps COMPLET : le serveur fusionne, mais on envoie l'état vu à
        // l'écran pour qu'il n'y ait aucun écart entre ce que Tai voit et
        // ce que team.yaml reçoit
        await O.saveTeam({
          max_parallel: range("max_parallel"),
          sizes: { qa_panel: range("qa_panel"), dev_squad: range("dev_squad") },
          disabled,
        });
        await O.loadStatics();   // le roster porte les `disabled`
        saved.textContent = "✔ enregistré — s'applique à la prochaine mission";
      } catch (err) {
        saved.textContent = `❌ ${err.message || err}`;
      }
    });
  }

  /* -- démarrage --------------------------------------------------------- */

  // le port était écrit en dur dans la maquette (:8765) : faux dès que le
  // serveur écoute ailleurs (`serve --port`)
  document.getElementById("port").textContent =
    location.port ? `:${location.port}` : "";

  nav.querySelectorAll(".nav").forEach((b) =>
    b.addEventListener("click", () => go({ name: b.dataset.route, arg: "" }, true)));

  window.addEventListener("popstate", () => go(parse(location.pathname), false));

  (async function start() {
    try {
      await O.loadStatics();
    } catch (err) {
      render(views, html`<div class="callout" style="border-left-color:var(--neg)">
        <b>Le serveur ne répond pas.</b> Lance <code>python -m orchestrator
        serve</code>, puis recharge.</div>`);
      return;
    }
    go(parse(location.pathname), false);
  })();
})();
