/* ============================================================
   ORCHESTRATOR — Les vues (rendu de chaque écran, sur données réelles)
   ============================================================

   Chaque vue est asynchrone : elle va chercher ses données, puis rend un
   fragment html`` (donc échappé par construction — voir html.js).

   Trois règles tenues ici :
     - aucune vue ne lève : un vault vide ou partiel a son état soigné ;
     - aucun accès direct à une table de départements (l'orchestrateur
       recrute, l'ensemble est ouvert) : tout passe par ORC.dept() ;
     - le chat n'est jamais reconstruit par un tick : ses messages sont
       ajoutés au DOM (voir app.js).
*/
window.VIEWS = (function () {
  "use strict";

  const { html, color } = H;
  const O = window.ORC;
  const SP = window.SPRITE;

  /* -- briques ---------------------------------------------------------- */

  const STATUS = {
    "en cours": ["cyan", "en cours"],
    "terminé": ["pos", "terminé"],
    "échec": ["neg", "échec"],
    "interrompu": ["neg", "interrompu"],
  };

  function statusTag(s) {
    const [cls, label] = STATUS[s] || ["", s || "?"];
    return html`<span class="tag ${cls}">${label}</span>`;
  }

  function tierTag(t) {
    // pas de palier noté → pas de pastille. Jamais de valeur inventée :
    // les notes d'avant ce chantier n'ont pas de `tier:`, et un agent qui
    // épingle provider:/model: échappe au casting.
    if (!t) return "";
    const spec = O.state.tiers[t] || {};
    const model = spec.model ? ` · ${spec.model}` : "";
    return html`<span class="tier ${t}">${t}${model}</span>`;
  }

  function deptDot(key) {
    return html`<span class="dotc" style="background:${color(O.dept(key).hex)}"></span>`;
  }

  function kpi(label, value, sub, cls) {
    return html`<div class="kpi">
      <div class="kl">${label}</div>
      <div class="kv ${cls || ""}">${value}</div>
      <div class="ksub">${sub}</div>
    </div>`;
  }

  function empty(text, hint) {
    return html`<div class="card card-pad" style="text-align:center">
      <div style="font-size:15px">${text}</div>
      ${hint ? html`<div class="mono-note" style="margin-top:8px">${hint}</div>` : ""}
    </div>`;
  }

  function warn(message) {
    return message
      ? html`<div class="callout" style="border-left-color:var(--warn)">
          <b>Attention :</b> ${message}</div>`
      : "";
  }

  // tronque un texte trop long (slug de projet, titre) pour qu'il n'occupe
  // pas tout l'écran
  function clip(text, n) {
    const s = String(text || "");
    return s.length > n ? s.slice(0, n - 1) + "…" : s;
  }

  function head(eyebrow, title, lead, actions) {
    return html`
      <div class="eyebrow">${eyebrow}</div>
      <div class="vhead">
        <div><h1 class="serif">${title}</h1>
        ${lead ? html`<p class="lead">${lead}</p>` : ""}</div>
        ${actions ? html`<div class="head-actions">${actions}</div>` : ""}
      </div>
      <hr class="seam" />`;
  }

  /* -- 0. CHAT — le point de contact ------------------------------------ */

  function chatMessage(m) {
    const mine = m.who === "toi";
    // L'orchestrateur répond en Markdown → on le rend (titres, tableaux, listes,
    // code…), de façon sûre via MD. Ton message à toi est du texte brut d'un
    // <input> : on le garde échappé tel quel, sans interprétation.
    const body = mine
      ? html`<div class="txt">${m.text}</div>`
      : html`<div class="txt md">${window.MD.render(m.text)}</div>`;
    // La maquette montrait une carte de mission riche (pipeline + casting).
    // Elle n'existe pas à cet instant : orchestrator_reply ne connaît que la
    // mission reformulée, et le projet — comme son casting — est créé plus
    // tard, dans le process détaché. On rend ce qui est vrai.
    const card = (m.kind === "mission" && m.mission)
      ? html`<div class="misson-card">
          <div class="mc-h"><span class="mt">Mission lancée</span>
            <span class="tag cyan">en arrière-plan</span></div>
          <div class="mc-b"><div class="mrow">
            <span class="mk">Mission</span><span class="mv">${m.mission}</span>
          </div></div>
          <div class="mc-f">
            <span class="mono-note">Équipe et étapes visibles dans le projet</span>
            <a class="btn btn-ghost btn-sm" href="/projets" data-link>suivre →</a>
          </div>
        </div>`
      : "";
    if (mine) {
      return html`<div class="msg user">
        <div class="bub"><div class="nmrow"><span class="n">Vous</span></div>
        ${body}</div><div class="who">VO</div></div>`;
    }
    return html`<div class="msg orc">
      <div class="who"><span class="prism"></span></div>
      <div class="bub"><div class="nmrow">
        <span class="n" style="color:var(--magenta)">Orchestrateur</span>
      </div>${body}${card}</div></div>`;
  }

  async function chat() {
    const [history, settings, catalog] = await Promise.all([O.chatHistory(), O.settings(), O.pipelines()]);
    const provider = settings.providers.find(p => p.id === settings.provider);
    return html`
      ${head("VanOffice · studio local", html`Ton prochain projet <em>commence ici.</em>`,
        "Décris un résultat concret. L’équipe développe, vérifie et rassemble les fichiers à récupérer.")}
      <div class="card card-pad setup-row">
        <div><label class="field-label" for="provider">Fournisseur</label>
          <select id="provider">${settings.providers.map(p => html`<option value="${p.id}" ${p.id === settings.provider ? "selected" : ""}>${p.id}${p.available ? "" : " · à configurer"}</option>`)}</select></div>
        <div class="grow"><p id="provider-detail" class="mono-note">${provider ? provider.detail : "Choisis un fournisseur."}</p>
          <p class="mono-note">Utilise ton compte Claude Code ou Codex. Les missions consomment les crédits de ce compte.</p></div>
        <span id="settings-status" role="status"></span>
      </div>
      <form id="missionform" class="card card-pad mission-form">
        <label class="field-label" for="missioninput">Que veux-tu construire ?</label>
        <textarea id="missioninput" rows="4" required maxlength="20000" placeholder="Par exemple : un minuteur Pomodoro en français, sans dépendance, utilisable sur mobile, avec démarrer, pause et réinitialiser…">${O.state.missionDraft}</textarea>
        <div class="mission-examples">
          <button type="button" class="btn btn-ghost btn-sm" data-example="Crée un minuteur Pomodoro en français, autonome sans dépendance. Démarrer, pause, réinitialiser ; interface mobile et README pour le lancer.">Minuteur Pomodoro</button>
          <button type="button" class="btn btn-ghost btn-sm" data-example="Crée un outil Python qui liste les fichiers d’un dossier et leur taille, sans jamais les modifier. Ajoute une aide, des tests et un README.">Petit outil Python</button>
        </div>
        <div class="mission-controls">
          <div><label class="field-label" for="pipeline">Parcours</label>
            <select id="pipeline">${catalog.pipelines.map(p => html`<option value="${p.id}" ${p.id === "quick-task" ? "selected" : ""}>${({"quick-task":"Développement rapide + QA", "product-full":"Produit complet", research:"Recherche et synthèse"})[p.id] || p.id} · ${p.stages} étapes</option>`)}</select></div>
          <button class="btn btn-primary" type="submit">Lancer la mission →</button>
        </div>
        <p id="mission-status" class="mono-note" role="status" aria-live="polite">Les fichiers sont créés dans un dossier propre à chaque mission. Le parcours Recherche produit des notes.</p>
      </form>
      <div class="sect-head"><h2>Échanger avec l’orchestrateur</h2></div>
      <div class="chat">
        <div id="chatlog" role="log" aria-live="polite">
          ${(history.messages || []).length ? history.messages.map(chatMessage) : html`
            <div class="msg orc"><div class="who"><span class="prism"></span></div>
            <div class="bub"><div class="txt">Pose une question ou précise une idée avant de lancer une mission.</div>
            <div class="mono-note">La conversation est conservée sur cet ordinateur.</div></div></div>`}
        </div>
        <form class="prompt-bar" id="chatform">
          <div class="prompt-in">
            <textarea id="chatinput" aria-label="Message à l’orchestrateur" rows="2" maxlength="20000" autocomplete="off" placeholder="Écris un message…">${O.state.chatDraft}</textarea>
            <button class="send" type="submit" aria-label="Envoyer">↵</button>
          </div>
          <div class="prompt-hint"><span class="mono-note">Une demande de réalisation peut lancer une mission. Maj + Entrée : nouvelle ligne.</span></div>
        </form>
      </div>`;
  }

  /* -- 1. PROJETS ------------------------------------------------------- */

  async function projets() {
    const [list, team, pipes] = await Promise.all([
      O.projets(),
      O.team(),
      O.pipelines(),
    ]);
    const running = list.filter((p) => p.status === "en cours").length;
    const agents = O.state.agents;

    const rows = list.map((p) => html`
      <tr class="click" data-link href="/p/${p.slug}">
        <td><div class="cellflex">${deptDot(p.dept)}
          <div><div class="nm">${p.title}</div>
          <div class="sub">${p.mission}</div></div></div></td>
        <td><span class="tag">${p.pipeline || "?"}</span></td>
        <td>${statusTag(p.status)}</td>
        <td class="mono" style="color:var(--muted)">${p.resume}</td>
        <td class="num mono">${p.executions}</td>
        <td class="num mono" style="color:var(--muted)">${p.updated}</td>
      </tr>`);

    return html`
      ${head("Missions et livrables",
             html`Tes <em>projets</em>.`,
             "Retrouve les missions en cours, leurs résultats et les erreurs à résoudre.",
             html`<a class="btn btn-primary" href="/" data-link>parler à
                  l'orchestrateur</a>`)}
      ${warn(O.state.warning)}

      <div class="g4">
        ${kpi("Projets", list.length, "enregistrés localement")}
        ${kpi("En cours", running, "mission(s) active(s)", "cyan")}
        ${kpi("Sessions //", team.max_parallel, "max par mission")}
        ${kpi("Agents actifs", agents.filter((a) => !a.disabled).length,
              `sur ${agents.length} · ${team.disabled.length} désactivé(s)`)}
      </div>

      <div class="sect split">
        <div class="card">
          <div class="card-pad" style="padding-bottom:2px">
            <div class="sect-head" style="margin:0"><h2>Projets</h2>
            <span class="more" data-link href="/activite">flux d'activité →</span>
            </div></div>
          <div style="padding:6px 22px 12px">
            ${list.length ? html`<table class="tbl">
              <thead><tr><th>Mission</th><th>Pipeline</th><th>Statut</th>
              <th>Étape</th><th class="num">Exéc.</th><th class="num">Maj</th>
              </tr></thead><tbody>${rows}</tbody></table>`
              : empty("Aucun projet pour l'instant.",
                      "Décris une mission à l'orchestrateur : il crée le projet.")}
          </div>
        </div>
        <div style="display:flex;flex-direction:column;gap:14px">
          <div class="card card-pad">
            <div class="mono-note" style="letter-spacing:.12em;
                 text-transform:uppercase;margin-bottom:14px">Réglages de l’équipe</div>
            ${miniCursor("max_parallel", team.max_parallel, 16)}
            ${miniCursor("qa_panel", team.sizes.qa_panel, 8)}
            ${miniCursor("dev_squad", team.sizes.dev_squad, 8)}
            <a class="btn btn-ghost btn-sm" style="width:100%;margin-top:16px"
               href="/equipe" data-link>ajuster les curseurs →</a>
          </div>
          <div class="callout"><b>Attention :</b> <code>max_parallel</code>
          plafonne <b>par mission</b>. N missions en arrière-plan = jusqu'à
          N × ${team.max_parallel} sessions simultanées.</div>
        </div>
      </div>

      <div class="sect">
        <div class="sect-head"><h2>Pipelines disponibles</h2>
        <span class="mono-note">Parcours de travail</span></div>
        <div class="g3">${(pipes.pipelines || []).map((p) => html`
          <div class="card card-pad">
            <div style="display:flex;align-items:center;justify-content:space-between">
              <span class="tag lime">${p.id}</span>
              <span class="mono-note">${p.stages} étapes</span></div>
            <p style="color:var(--muted);font-size:13.5px;margin-top:14px;
               line-height:1.55">${p.description}</p>
          </div>`)}</div>
      </div>`;
  }

  function miniCursor(name, val, max) {
    const cells = Array.from({ length: max }, (_, i) =>
      html`<i class="${i < (val || 0) ? "on" : ""}" style="height:12px"></i>`);
    return html`<div style="margin-bottom:14px">
      <div style="display:flex;justify-content:space-between;align-items:baseline">
        <span class="mono-note">${name}</span>
        <span class="mono-note" style="color:var(--fg)">${val}</span></div>
      <div class="track" style="margin-top:7px">${cells}</div></div>`;
  }

  /* -- 2. DÉTAIL PROJET ------------------------------------------------- */

  const GLYPH = { done: "✓", run: "▸", pend: "·", skip: "×", fail: "!" };

  async function projet(slug) {
    let p;
    try {
      p = await O.projet(slug);
    } catch (err) {
      return html`${head("Projet", "Projet introuvable.")}
        ${empty("Ce projet n'existe pas dans le vault.",
                String(err.message || err))}`;
    }

    const steps = p.stages.map((s) => {
      const flags = [];
      if (s.squad) flags.push(html`<span class="tag cyan">escouade</span>`);
      if (s.panel) flags.push(html`<span class="tag mag">panel</span>`);
      if (s.loop) flags.push(html`<span class="tag warn">boucle · max ${s.loop.max_rounds}</span>`);
      if (s.group) flags.push(html`<span class="tag">groupe ${s.group} · ∥</span>`);
      if (s.loop_only) flags.push(html`<span class="tag">jouée si échec</span>`);
      if (s.workspace) flags.push(html`<span class="tag">workspace</span>`);
      return html`<div class="step ${s.state}">
        <div class="rail"><div class="node">${GLYPH[s.state] || "·"}</div>
        <div class="line"></div></div>
        <div class="sbody">
          <div class="sh"><span class="st">${s.title}</span>
          ${tierTag(s.tier)}${flags}</div>
          <div class="smeta"><span>agent · ${s.agent}</span>
          ${s.runs ? html`<span>${s.runs} note(s) · ${s.date}</span>` : ""}</div>
          ${s.notes.length ? html`<div class="sout">${s.notes.join(" · ")}</div>` : ""}
        </div></div>`;
    });

    const done = p.stages.filter((s) => s.state === "done").length;
    return html`
      ${head("Détail de la mission", clip(p.title, 48),
             html`<span class="lead-clamp">${p.mission}</span>`,
             statusTag(p.status))}
      ${warn(p.warning)}

      <div class="g4">
        ${kpi("Pipeline", p.pipeline || "?", `${p.stages.length} étapes`)}
        ${kpi("Progression", `${p.progress}%`, `${done} étape(s) faite(s)`, "cyan")}
        ${kpi("Exécutions", p.executions, "notes du vault")}
        ${kpi("Créé", p.created || "?", p.updated ? `maj ${p.updated}` : "")}
      </div>

      <div class="sect split">
        <div class="card card-pad">
          <div class="sect-head" style="margin-top:0"><h2>Déroulé de la mission</h2>
          <span class="mono-note">Résultats des étapes</span></div>
          <div class="bar spectral" style="margin:4px 0 24px">
            <i style="width:${Math.max(0, Math.min(100, p.progress))}%"></i></div>
          ${p.stages.length ? html`<div class="flow">${steps}</div>`
            : empty("Aucune étape lisible.", p.warning || "")}
        </div>
        <div style="display:flex;flex-direction:column;gap:14px">
          <div class="card card-pad">
            <div class="mono-note" style="letter-spacing:.12em;
                 text-transform:uppercase;margin-bottom:14px">Notes de la mission</div>
            <div class="mono-note" style="line-height:2;color:var(--muted)">
              ${(p.notes || []).map((n) => html`${n.name}<br>`)}
            </div>
          </div>
        </div>
      </div>

      <div class="sect card card-pad">
        <div class="sect-head"><h2>Livrables · ${(p.files || []).length} fichier(s)</h2>
          <a class="btn btn-primary" href="${p.download_url}">Télécharger le ZIP ↓</a></div>
        ${p.status !== "terminé" ? warn("Mission non validée : le téléchargement contient le travail disponible, qui peut être incomplet.") : ""}
        ${(p.files || []).length ? html`<ul class="file-list">${p.files.map(f => html`<li><code>${f.path}</code><span class="mono-note">${Math.max(1, Math.ceil(f.bytes / 1024))} Ko</span></li>`)}</ul>` : html`<p class="mono-note">Aucun fichier source pour le moment. Le ZIP contient les notes disponibles.</p>`}
      </div>
      <div class="sect">
        <div class="sect-head"><h2>Rapports et notes</h2></div>
        ${(p.notes || []).map((n) => html`
          <details class="card card-pad note" data-note="${n.name}" ${/^9[89]-/.test(n.name) ? "open" : ""}>
            <summary>${n.name}</summary>
            <div class="md">${window.MD.render(n.text.replace(/^---\n[\s\S]*?\n---\n?/, ""))}</div>
          </details>`)}
      </div>`;
  }

  /* -- 3. ÉQUIPE — de VRAIS contrôles ----------------------------------- */

  function cursor(name, val, max, desc) {
    return html`<div class="cursor">
      <div style="display:flex;align-items:baseline;justify-content:space-between">
        <span class="cl">${name}</span>
        <span class="mono-note">de 1 à ${max}</span></div>
      <div class="cv" id="cv-${name}">${val}</div>
      <input type="range" name="${name}" min="1" max="${max}" value="${val}"
             style="width:100%;margin-top:14px;accent-color:var(--accent)" />
      <div class="cd">${desc}</div>
    </div>`;
  }

  async function equipe() {
    const team = await O.team().catch(() => null);
    if (!team) {
      return html`${head("Équipe", "Équipe")}
        ${empty("Réglages illisibles.", "Le serveur répond-il ?")}`;
    }
    const grouped = {};
    O.state.agents.forEach((a) => {
      (grouped[a.department] = grouped[a.department] || []).push(a);
    });

    const blocks = Object.keys(grouped).sort().map((key) => {
      const d = O.dept(key);
      return html`<div class="sect" style="margin-top:22px">
        <div class="mono-note" style="letter-spacing:.14em;text-transform:uppercase;
             color:${color(d.hex)};margin-bottom:6px">${d.label}</div>
        <div class="card card-pad" style="padding-top:4px;padding-bottom:4px">
          ${grouped[key].map((a) => html`<label class="agtoggle">
            <div class="grow">
              <div class="an">${a.ref}${a.locked
                ? html` <span class="mono-note" style="color:var(--magenta)">·
                  non désactivable</span>` : ""}</div>
              <div class="ar">${a.role}${a.pin
                ? html` · pin ${a.pin} (échappe au casting)` : ""}</div>
            </div>
            <input type="checkbox" name="enabled" value="${a.ref}"
                   ${a.disabled ? "" : "checked"} ${a.locked ? "disabled" : ""}
                   style="width:18px;height:18px;accent-color:var(--accent);
                          cursor:${a.locked ? "not-allowed" : "pointer"}" />
          </label>`)}
        </div></div>`;
    });

    return html`
      ${head("Organisation de l’équipe",
             html`Les <em>curseurs</em> de l'équipe.`,
             "Trois cadrans plafonnent la puissance ; les cases coupent les " +
             "agents. Les réglages s'appliquent à la prochaine mission.")}
      ${warn(O.state.warning)}
      <form id="teamform">
        <div class="g3">
          ${cursor("max_parallel", team.max_parallel, 16,
                   "Nombre maximal d’agents qui travaillent en même temps sur une mission.")}
          ${cursor("qa_panel", team.sizes.qa_panel, 8,
                   "Avis parallèles en QA. Verdict = majorité stricte.")}
          ${cursor("dev_squad", team.sizes.dev_squad, 8,
                   "Devs en parallèle. L'architecte découpe en lots ; chaque " +
                   "dev travaille dans son propre dossier avant l’intégration.")}
        </div>
        <div class="sect">
          <div class="sect-head"><h2>Agents — activation</h2>
          <span class="mono-note">Agent décoché : ses étapes sont sautées</span></div>
          ${blocks}
        </div>
        <div style="display:flex;gap:12px;align-items:center;margin-top:20px">
          <button class="btn btn-primary" type="submit">Enregistrer</button>
          <span class="mono-note" id="teamsaved"></span>
        </div>
      </form>`;
  }

  /* -- 4. BUREAU -------------------------------------------------------- */

  /** La bulle d'un agent AU TRAVAIL. N'est appelée que si `run` existe.
   *
   *  Le palier est déjà porté par la couleur de bordure (.bubble.max /
   *  .bubble.standard) : l'écrire en toutes lettres mangeait la largeur et
   *  réduisait « Développement » à « D ». Le texte complet reste au survol.
   *
   *  Cette fonction est séparée EXPRÈS : quand son contenu vivait dans le
   *  .map() des sièges, une retouche a sorti `run.title` de la branche
   *  conditionnelle. Un agent au repos (run = null) faisait alors lever la
   *  vue entière — le Bureau ne s'affichait plus dans le cas le plus normal
   *  qui soit. Un paramètre non-null par contrat rend la faute impossible.
   */
  function bubble(run) {
    const label = run.title || run.stage;
    return html`<div class="bubble ${run.tier || ""}"
                     title="${label}${run.tier ? ` · palier ${run.tier}` : ""}">
      <span class="bt">${label}</span>
      ${run.tier ? html`<span class="zap">⚡</span>` : ""}
    </div>`;
  }

  async function bureau() {
    // Le roster est rechargé à CHAQUE rendu, pas seulement au démarrage :
    // l'orchestrateur recrute en cours de mission (casting.create_agent_file).
    // Sans ça, la recrue n'avait ni salle ni sprite, et son exécution en cours
    // était silencieusement PERDUE — sur l'écran du présent, précisément.
    // Deux lectures locales de .md toutes les 2 s : le prix est nul.
    const [activity] = await Promise.all([
      O.activity(),
      O.loadStatics(),
    ]);
    const rooms = O.officeRooms(O.state.agents, activity);
    const working = rooms.reduce((n, r) => n + r.working, 0);

    if (!O.state.agents.length) {
      return html`${head("Bureau", html`Le <em>Bureau</em>.`)}
        ${warn(O.state.warning)}
        ${empty("Aucun agent.", "Vérifie le dossier agents/ — `doctor` en dit plus.")}`;
    }

    const html_rooms = rooms.map((room) => html`
      <div class="room">
        <div class="rhead">
          <span class="rt" style="color:${color(room.dept.hex)}">${room.dept.label}</span>
          <span class="rc">${room.working ? `${room.working} ⚡` : "au repos"}</span>
        </div>
        <div class="floor">${room.seats.map((seat) => {
          const off = seat.agent.disabled;
          const run = seat.run;   // null dès que l'agent est au repos
          const deco = run
            ? bubble(run)
            : (off ? "" : html`<div class="zzz">z</div>`);
          const work = !!run;
          return html`<div class="agent ${work ? "work" : ""} ${off ? "off" : ""}">
            ${deco}${SP.build(room.dept.hex, 4)}
            <div class="anm">${O.seatLabel(seat)}</div></div>`;
        })}</div>
      </div>`);

    return html`
      ${head("Équipe en direct",
             html`Le <em>Bureau</em>.`,
             "Les personnages montrent les agents au repos et les missions sur lesquelles ils travaillent.",
             html`<span class="pill"><span class="dot"></span>${working} au
                  travail</span>`)}
      ${warn(O.state.warning)}
      <div class="rooms">${html_rooms}</div>`;
  }

  /* -- 5. ACTIVITÉ ------------------------------------------------------ */

  const EVENTS = {
    agent_start: ["start", "démarre"], agent_done: ["done", "termine"],
    agent_fail: ["fail", "échoue"], agent_skip: ["skip", "saute"],
    mission_start: ["mission", "mission lancée"],
    mission_done: ["done", "mission terminée"],
    mission_fail: ["fail", "mission en échec"],
    gate_fail: ["fail", "QA non validée"],
  };

  async function activite() {
    const activity = await O.activity();
    const events = (activity.recent || []).slice().reverse();

    const rows = events.map((e) => {
      const [cls, label] = EVENTS[e.event] || ["", e.event];
      return html`<div class="ev ${cls}">
        <div class="et">${(e.ts || "").slice(11) || "—"}</div>
        <div class="erail"><div class="edot"></div><div class="eline"></div></div>
        <div class="ebody">
          <span style="color:var(--fg)">${e.agent || e.mission || "orchestrateur"}</span>
          <span style="color:var(--muted)"> ${label} </span>${e.stage || ""}
          <div class="emeta">
            ${e.run_id ? html`<span class="rid">run ${e.run_id}</span>` : ""}
            ${e.tier ? html`<span>⚡ ${e.tier}</span>` : ""}
            ${e.project ? html`<span>${e.project}</span>` : ""}
          </div></div></div>`;
    });

    return html`
      ${head("Suivi en direct",
             html`Le <em>flux</em> d'activité.`,
             "Les démarrages, les résultats et les erreurs des missions.")}
      <div class="split">
        <div class="card card-pad">
          ${events.length ? html`<div class="feed">${rows}</div>`
            : empty("Aucune activité pour l'instant.",
                    "Lance une mission depuis le chat : le flux se remplit.")}
        </div>
        <div style="display:flex;flex-direction:column;gap:14px">
          <div class="callout">Le flux vit dans <code>runs/</code>, qui n'est
          pas versionné, et n'est lu que sur ses derniers 256 Ko : il montre le
          présent, pas l'histoire. Le vault, lui, garde tout.</div>
        </div>
      </div>`;
  }

  /* -- 6. LOGBOOKS ------------------------------------------------------ */

  async function logbook(slug) {
    // les logbooks sont nommés slugify(department) : l'URL prend le SLUG,
    // pas le libellé — sinon « Ops & Data » a un logbook introuvable
    const depts = {};
    O.state.agents.forEach((a) => { depts[a.department_slug] = a.department; });
    const keys = Object.keys(depts).sort();
    const active = slug && depts[slug] ? slug : keys[0];
    if (!active) {
      return html`${head("Journaux", html`Les <em>logbooks</em>.`)}
        ${empty("Aucun département.", "Le roster est vide.")}`;
    }

    const data = await O.logbook(active);
    const picker = keys.map((k) => html`
      <button class="${k === active ? "on" : ""}" data-link href="/log/${k}"
              type="button">${O.dept(depts[k]).label}</button>`);

    return html`
      ${head("Journaux par département",
             html`Les <em>logbooks</em>.`,
             "Un journal horodaté par département — la mémoire d'entreprise, " +
             "en markdown versionnable dans le vault.")}
      <div class="deptpick" id="deptpick">${picker}</div>
      <div class="card card-pad" style="margin-top:18px">
        ${(data.entries || []).length ? html`<div class="log">
          ${data.entries.map((l) => html`<div class="logrow">
            <div class="lts">${l.ts}</div>
            <div class="lc"><div class="lt">${l.agent}${l.project
              ? html` · ${l.project}` : ""}</div>
            <div class="lm">${l.message}</div></div>
          </div>`)}</div>`
          : empty("Ce logbook est vide.",
                  "Les agents y écrivent à chaque étape exécutée.")}
      </div>`;
  }

  /* -- 7. PORTFOLIO ------------------------------------------------------

     Lecture seule, config-gated : sans portfolio.yaml côté serveur,
     /api/portfolio rend [] et cette vue n'affiche qu'un état vide — jamais
     une page blanche ni une tentative d'écriture (voir portfolio.py). */

  function deployBadge(deploy) {
    // 'auto (push=deploy)' : un push sur main déploie en prod (ex. Cloudflare
    // Pages) — ça doit sauter aux yeux. 'inconnu' reste neutre : ce n'est PAS
    // la preuve que le déploiement est découplé, juste l'absence de preuve.
    const risky = deploy === "auto (push=deploy)";
    return html`<span class="tag ${risky ? "neg" : ""}">${deploy}</span>`;
  }

  async function portfolio() {
    const list = await O.portfolio();

    const rows = list.map((r) => html`
      <tr>
        <td><div class="cellflex">
          <div><div class="nm">${r.name}${r.exists ? "" : html`
            <span class="tag warn">⚠ introuvable</span>`}</div>
          <div class="sub">${r.role || "—"}</div></div>
        </div></td>
        <td class="mono">${r.branch || "—"}${r.dirty ? html`
          <span style="color:var(--warn)" title="modifications non commitées"> ✱</span>` : ""}</td>
        <td class="mono">${(r.ahead || r.behind) ? html`↑${r.ahead} ↓${r.behind}` : "à jour"}</td>
        <td>${deployBadge(r.deploy)}</td>
        <td class="mono" style="color:var(--muted)">${r.last_commit || "—"}</td>
      </tr>`);

    return html`
      ${head("Dépôts locaux · consultation",
             html`Le <em>portfolio</em>.`,
             "Les repos externes suivis par prysmial-hq : branche, propreté, " +
             "avance/retard sur l'upstream, mode de déploiement. Rien n'est " +
             "écrit ici — aucune commande git d'écriture, aucun mkdir.")}
      <div class="card">
        <div style="padding:6px 22px 12px">
          ${list.length ? html`<table class="tbl">
            <thead><tr><th>Repo</th><th>Branche</th><th>Sync</th>
            <th>Déploiement</th><th>Dernier commit</th></tr></thead>
            <tbody>${rows}</tbody></table>`
            : empty("Aucun portfolio configuré — ajoute un portfolio.yaml",
                    "Registry lu depuis la racine de la config — voir portfolio.py.")}
        </div>
      </div>`;
  }

  return { chat, chatMessage, projets, projet, equipe, bureau, activite, logbook, portfolio };
})();
