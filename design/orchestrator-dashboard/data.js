/* ============================================================
   ORCHESTRATOR — Couche d'accès (le vrai backend, plus de démo)
   ============================================================

   Ce fichier contenait des données de démo. Il est devenu la seule frontière
   entre les APIs et les vues : il fetch, normalise, et absorbe ICI — en un
   seul endroit — les désaccords de forme entre le backend et la maquette :

     backend            maquette
     ref                id
     department         dept
     {active, recent}   tableau plat d'activité

   Les erreurs HTTP sont rejetées par get() ; le routeur les rend dans un
   état d’erreur réessayable plutôt que de laisser un écran blanc.
*/
window.ORC = (function () {
  "use strict";

  const NEUTRAL = { label: "?", hex: "#8b91a0", slug: "x", known: false };

  async function get(url) {
    const res = await fetch(url, { headers: { Accept: "application/json" } });
    if (!res.ok) throw new Error(`${url} → ${res.status}`);
    return res.json();
  }

  async function post(url, body) {
    const res = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || `${url} → ${res.status}`);
    return data;
  }

  /* -- état partagé ------------------------------------------------------
     Le roster et la config changent rarement (un recrutement) ; on les
     garde pour ne pas les refetcher à chaque tick de 2 s du Bureau. */
  const state = {
    departments: {},
    tiers: {},
    agents: [],
    warning: "",
    chatBusy: false,
    chatDraft: "",
    missionDraft: "",
  };

  /** Le descripteur d'un département — JAMAIS un accès direct D[x].

      L'orchestrateur recrute (casting.create_agent_file) : l'ensemble des
      départements est OUVERT. Une table fermée finit par recevoir `finance`,
      rendre undefined, et faire lever la vue entière — écran blanc. */
  function dept(key) {
    return state.departments[key] || { ...NEUTRAL, label: key || "?" };
  }

  /** Le département d'une ref d'agent : "dev/developer" → "dev". */
  function deptOf(ref) {
    const s = String(ref || "");
    return s.includes("/") ? s.split("/")[0] : "direction";
  }

  async function loadStatics() {
    const [config, roster] = await Promise.all([
      get("/api/config"), get("/api/roster"),
    ]);
    state.departments = config.departments || {};
    state.tiers = config.tiers || {};
    state.agents = roster.agents || [];
    state.warning = roster.warning || "";
    return state;
  }

  /** Le Bureau : un sprite par EXÉCUTION, pas par agent.

      Le serveur groupait par agent (`activeByRef[e.agent] = e`) : deux
      exécutions simultanées du même agent — le cas normal d'une escouade
      dev ×2 — s'écrasaient, une seule s'affichait. On groupe par run_id. */
  function officeRooms(agents, activity) {
    const runsByAgent = {};
    (activity.active || []).forEach((e) => {
      (runsByAgent[e.agent] = runsByAgent[e.agent] || []).push(e);
    });

    const rooms = {};
    agents.forEach((a) => {
      const key = a.department;
      (rooms[key] = rooms[key] || []).push(a);
    });

    return Object.keys(rooms).sort().map((key) => {
      const seats = [];
      rooms[key].forEach((a) => {
        const runs = runsByAgent[a.ref] || [];
        if (!runs.length) {
          seats.push({ agent: a, run: null, instance: 0 });
        } else {
          runs.forEach((run, i) => seats.push({ agent: a, run, instance: i }));
        }
      });
      return {
        key,
        dept: dept(key),
        seats,
        working: seats.filter((s) => s.run).length,
      };
    });
  }

  /** Le libellé d'une place : `dev/developer#2` pour la 2e instance. */
  function seatLabel(seat) {
    const name = String(seat.agent.ref).split("/").pop();
    return seat.instance ? `${name}#${seat.instance + 1}` : name;
  }

  /**
   * La scène du VILLAGE (idée reprise d'Agent-Quest, MIT — un agent est un
   * personnage qui MARCHE vers un lieu qui révèle son activité ; ici, vers le
   * chantier de sa mission).
   *
   * Fonction PURE et déterministe (aucun Math.random : les positions doivent
   * être stables d'un tick à l'autre, sinon les sprites tremblent au lieu de
   * marcher). Coordonnées en POURCENTAGES du conteneur (0–100).
   *
   * Modèle :
   *   - une MAISON par département (le roster est ouvert : un recruté a la
   *     sienne), alignées en haut ;
   *   - un CHANTIER par mission active (projet présent dans activity.active),
   *     disposés en bas ;
   *   - une FIGURE par exécution (une escouade de 2 devs = 2 figures), avec
   *     une clé STABLE `ref#i` pour qu'une figure au repos qui se met au
   *     travail garde son identité et marche au lieu de réapparaître.
   *
   * Chaque figure porte `home` (devant sa maison) et `target` (son chantier
   * si elle travaille, sinon sa maison). La vue interpole home→target en CSS.
   */
  function villageScene(agents, activity) {
    const runsByRef = {};
    (activity.active || []).forEach((e) => {
      (runsByRef[e.agent] = runsByRef[e.agent] || []).push(e);
    });

    // maisons : une par département présent, alignées en haut
    const depts = [...new Set(agents.map((a) => a.department))].sort();
    // marge de 13 % : une maison à 3 occupants étale ses sprites de ±7 % ;
    // à 8 % de marge, le sprite de gauche tombait à 1 % (rogné). À 13 %, il
    // tombe à 6 % — dans la carte ET sans coller au voisin. `edge()` reste le
    // filet pour les cas extrêmes (beaucoup de recrues → maisons serrées).
    const houses = depts.map((key, i) => ({
      key,
      dept: dept(key),
      x: pctSlot(i, depts.length, 13),
      y: 17,
    }));
    const houseX = Object.fromEntries(houses.map((h) => [h.key, h.x]));

    // chantiers : un par mission active, en bas, en rangées de 3
    const projects = [...new Set((activity.active || [])
      .map((e) => e.project).filter(Boolean))].sort();
    const sites = projects.map((project, i) => {
      const row = Math.floor(i / 3);
      const inRow = Math.min(3, projects.length - row * 3);
      return {
        project,
        x: pctSlot(i % 3, inRow, 14),
        y: 60 + row * 26,
      };
    });
    const siteX = Object.fromEntries(sites.map((s) => [s.project, s.x]));
    const siteY = Object.fromEntries(sites.map((s) => [s.project, s.y]));

    // combien de figures déjà posées sur chaque chantier (pour les espacer)
    const atSite = {};
    // index de chaque agent dans sa maison (pour espacer les voisins)
    const inDept = {};
    const figures = [];

    for (const a of agents) {
      const runs = runsByRef[a.ref] || [];
      const count = Math.max(1, runs.length);   // au moins une figure (au repos)
      const dk = a.department;
      for (let i = 0; i < count; i++) {
        const seat = inDept[dk] = (inDept[dk] || 0) + 1;
        const home = {
          // borné loin des bords : sans ça, le sprite le plus à gauche d'une
          // maison à 3 occupants débordait et « developer » devenait « eloper »
          x: edge((houseX[dk] ?? 50) + fan(seat - 1, 7)),
          y: 30,
        };
        const run = runs[i] || null;
        let target = home;
        if (run && siteX[run.project] !== undefined) {
          const n = atSite[run.project] = (atSite[run.project] || 0) + 1;
          target = {
            x: edge(siteX[run.project] + fan(n - 1, 11)),
            y: siteY[run.project] - 12,
          };
        }
        figures.push({
          key: `${a.ref}#${i}`,
          ref: a.ref,
          name: a.ref.split("/").pop() + (i ? `#${i + 1}` : ""),
          deptKey: dk,
          hex: dept(dk).hex,
          disabled: a.disabled,
          working: !!run,
          run,
          home,
          target,
        });
      }
    }
    // travail EN COURS : nb de figures actives (on ne track pas les tokens, donc
    // l'« entrepôt » du village se remplit du travail vivant, pas de jetons).
    const busy = figures.filter((f) => f.working).length;
    return { houses, sites, figures, busy };
  }

  // une position en % pour l'élément i sur n, avec une marge de bord
  function pctSlot(i, n, margin) {
    if (n <= 1) return 50;
    return margin + (i * (100 - 2 * margin)) / (n - 1);
  }

  // décalage symétrique autour de 0 pour espacer des voisins : 0, +s, -s, +2s…
  function fan(k, step) {
    const dir = k % 2 ? -1 : 1;
    return dir * Math.ceil(k / 2) * step;
  }

  // garde une position à l'écart des bords (l'étiquette d'un sprite déborde
  // sinon, rognée par l'overflow:hidden de la carte)
  function edge(x) {
    return Math.max(5, Math.min(95, x));
  }

  return {
    get, post, state, dept, deptOf, loadStatics, officeRooms, seatLabel,
    villageScene,
    projets: () => get("/api/projets"),
    projet: (slug) => get(`/api/projet/${encodeURIComponent(slug)}`),
    logbook: (slug) => get(`/api/logbook/${encodeURIComponent(slug)}`),
    pipelines: () => get("/api/pipelines"),
    portfolio: () => get("/api/portfolio"),
    team: () => get("/api/team"),
    saveTeam: (patch) => post("/api/team", patch),
    activity: () => get("/api/activity"),
    chatHistory: () => get("/api/chat"),
    sendChat: (message) => post("/api/chat", { message }),
    settings: () => get("/api/settings"),
    saveSettings: (provider) => post("/api/settings", { provider }),
    launchMission: (mission, pipeline) => post("/api/missions", { mission, pipeline }),
  };
})();
