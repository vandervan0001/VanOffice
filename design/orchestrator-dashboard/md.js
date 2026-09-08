/* ============================================================
   ORCHESTRATOR — Rendu Markdown sûr par construction
   ============================================================

   L'orchestrateur répond en Markdown (titres, tableaux, listes, gras…). Le
   chat l'affichait tel quel : la syntaxe sortait littéralement et les retours
   à la ligne s'écrasaient. Ce module la rend en HTML.

   C'est une DEUXIÈME surface XSS après html.js : le texte d'un message est une
   donnée arbitraire (l'agent peut recopier n'importe quoi, y compris du HTML).
   La règle est donc la même que le reste du client — et elle est TENUE de la
   même façon : on ne fabrique JAMAIS de chaîne HTML à la main. Chaque fragment
   passe par H.html`…`, donc :
     - tout le TEXTE interpolé est échappé (aucune balise ne peut être injectée) ;
     - les seules balises émises sont celles qu'on écrit ici, en dur ;
     - il n'y a pas de raw() — comme dans html.js, par choix.
   Le seul endroit où l'échappement textuel ne suffit pas est l'URL d'un lien :
   `href="javascript:…"` est un attribut valide même parfaitement échappé. On
   valide donc le SCHÉMA (allowlist), exactement comme H.color() valide une
   couleur avant de la poser dans un style="". Cf. mémoire « CSRF localhost
   n'est pas une défense » : un outil bindé sur 127.0.0.1 exécute ce qu'on rend.

   Rendu volontairement partiel (le sous-ensemble que l'orchestrateur produit) :
   titres, gras/italique/barré, code inline et bloc, listes ul/ol, tableaux GFM,
   citations, liens, règles horizontales, paragraphes (sauts de ligne → <br>). */
window.MD = (function () {
  "use strict";
  const H = window.H;
  const html = H.html;

  // Bornes anti-DoS. Le texte d'un message est une donnée arbitraire (l'agent
  // peut recopier n'importe quoi) : une red-team empirique a montré qu'une ligne
  // de milliers de « [ » fige le thread (ReDoS O(n²) sur la regex de lien), et
  // qu'une longue séquence d'emphase fait déborder la pile (emphasise récursif).
  // Ce ne sont PAS des XSS (l'échappement tient) mais des dénis de service du
  // rendu. On les coupe : au-delà d'une taille, on n'applique plus le formatage
  // inline (juste l'échappement), et render() ne throw JAMAIS (fallback texte).
  const MAX_INLINE = 2000;    // longueur max d'un segment passé à emphasise()
  const MAX_TOTAL = 200000;   // au-delà, rendu direct en texte brut échappé

  /* -- URLs : allowlist de schéma (la seule validation non-textuelle) ------- */

  /** Rend l'URL si son schéma est sûr, sinon null (le lien devient du texte).
   *  Les navigateurs ignorent espaces/contrôles DANS un schéma
   *  (`java\nscript:` = `javascript:`) : on teste donc une version dépouillée. */
  function safeHref(url) {
    const raw = String(url == null ? "" : url).trim();
    const stripped = raw.replace(/[\s\u0000-\u001f\u007f-\u009f]/g, "");
    const scheme = /^([a-z][a-z0-9+.-]*):/i.exec(stripped);
    if (scheme) {
      const s = scheme[1].toLowerCase();
      return (s === "http" || s === "https" || s === "mailto") ? raw : null;
    }
    return raw; // pas de schéma → relatif / ancre / chemin : sûr
  }

  /* -- inline : gras, italique, code, liens, barré ------------------------- */

  /** Applique gras/italique/barré/liens à un fragment SANS code (récursif).
   *  Chaque règle découpe `avant | jeton | après` et recurse sur des sous-
   *  chaînes strictement plus courtes → terminaison garantie ; le cas de base
   *  (aucun jeton) échappe le texte via H. */
  function emphasise(text) {
    // borne ReDoS + profondeur de récursion : un segment trop long est juste
    // échappé, sans formatage inline (cf. MAX_INLINE).
    if (text.length > MAX_INLINE) return html`${text}`;
    let m;
    if ((m = /^([\s\S]*?)\[([^\]]*)\]\(([^)\s]+)\)([\s\S]*)$/.exec(text))) {
      const href = safeHref(m[3]);
      const link = href
        ? html`<a class="md-a" href="${href}" target="_blank" rel="noopener noreferrer">${emphasise(m[2])}</a>`
        : emphasise(m[2]); // schéma refusé → on ne garde que le libellé
      return html`${[emphasise(m[1]), link, emphasise(m[4])]}`;
    }
    if ((m = /^([\s\S]*?)(\*\*|__)([\s\S]+?)\2([\s\S]*)$/.exec(text))) {
      return html`${[emphasise(m[1]), html`<strong>${emphasise(m[3])}</strong>`, emphasise(m[4])]}`;
    }
    if ((m = /^([\s\S]*?)~~([\s\S]+?)~~([\s\S]*)$/.exec(text))) {
      return html`${[emphasise(m[1]), html`<del>${emphasise(m[2])}</del>`, emphasise(m[3])]}`;
    }
    if ((m = /^([\s\S]*?)(\*|_)([^\s*_][\s\S]*?)\2([\s\S]*)$/.exec(text))) {
      return html`${[emphasise(m[1]), html`<em>${emphasise(m[3])}</em>`, emphasise(m[4])]}`;
    }
    return html`${text}`; // texte pur → échappé par H
  }

  /** Rend une portion inline : les spans de code `…` sont isolés EN PREMIER
   *  (leur contenu n'est jamais réinterprété), le reste part dans emphasise(). */
  function inline(text) {
    const parts = [];
    const re = /`([^`]+)`/g;
    let last = 0, m;
    while ((m = re.exec(text))) {
      if (m.index > last) parts.push(emphasise(text.slice(last, m.index)));
      parts.push(html`<code class="md-code">${m[1]}</code>`);
      last = m.index + m[0].length;
    }
    if (last < text.length) parts.push(emphasise(text.slice(last)));
    return html`${parts}`;
  }

  /* -- blocs --------------------------------------------------------------- */

  const RE_BLANK = /^\s*$/;
  const RE_FENCE = /^\s*```/;
  const RE_HEAD = /^\s*(#{1,6})\s+(.*)$/;
  const RE_HR = /^\s*(-{3,}|\*{3,}|_{3,})\s*$/;
  const RE_QUOTE = /^\s*>\s?(.*)$/;
  const RE_UL = /^\s*[-*+]\s+(.*)$/;
  const RE_OL = /^\s*\d+\.\s+(.*)$/;
  const RE_DELIM = /^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$/;

  function isBlockStart(l) {
    return RE_FENCE.test(l) || RE_HEAD.test(l) || RE_HR.test(l)
        || RE_QUOTE.test(l) || RE_UL.test(l) || RE_OL.test(l);
  }

  /** Une ligne de tableau ? (une ligne avec `|` suivie d'une ligne de tirets) */
  function tableAt(lines, i) {
    return i + 1 < lines.length
        && lines[i].indexOf("|") !== -1
        && RE_DELIM.test(lines[i + 1])
        && lines[i + 1].indexOf("-") !== -1;
  }

  function cells(row) {
    return row.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
  }

  function heading(level, content) {
    const inner = inline(content);
    // niveau ∈ 1..6, validé par la regex : on écrit chaque balise en dur
    // (H échapperait un nom de balise interpolé).
    switch (level) {
      case 1: return html`<h1 class="md-h md-h1">${inner}</h1>`;
      case 2: return html`<h2 class="md-h md-h2">${inner}</h2>`;
      case 3: return html`<h3 class="md-h md-h3">${inner}</h3>`;
      case 4: return html`<h4 class="md-h md-h4">${inner}</h4>`;
      case 5: return html`<h5 class="md-h md-h5">${inner}</h5>`;
      default: return html`<h6 class="md-h md-h6">${inner}</h6>`;
    }
  }

  function paragraph(ls) {
    const parts = [];
    ls.forEach((l, idx) => {
      if (idx) parts.push(html`<br>`);
      parts.push(inline(l));
    });
    return html`<p class="md-p">${parts}</p>`;
  }

  /** Repli qui ne peut NI récurser NI backtracker : échappe ligne par ligne.
   *  C'est le filet de sécurité — une entrée pathologique s'affiche en texte
   *  brut plutôt que de casser le rendu du chat. */
  function plainFallback(text) {
    const parts = [];
    String(text == null ? "" : text).replace(/\r\n?/g, "\n").split("\n").forEach((l, idx) => {
      if (idx) parts.push(html`<br>`);
      parts.push(html`${l}`);
    });
    return html`<div class="md-plain">${parts}</div>`;
  }

  /** Point d'entrée. Retourne un objet marqué H et ne throw JAMAIS : une donnée
   *  d'agent pathologique dégrade en texte brut, elle ne casse pas le chat. */
  function render(text) {
    const src = String(text == null ? "" : text);
    if (src.length > MAX_TOTAL) return plainFallback(src);
    try {
      return renderBlocks(src);
    } catch (_e) {
      return plainFallback(src);
    }
  }

  /** Découpe le texte en blocs et rend chacun. Retourne un objet marqué H. */
  function renderBlocks(text) {
    const lines = String(text == null ? "" : text).replace(/\r\n?/g, "\n").split("\n");
    const out = [];
    let i = 0;
    while (i < lines.length) {
      const line = lines[i];

      if (RE_BLANK.test(line)) { i++; continue; }

      if (RE_FENCE.test(line)) {                       // ``` bloc de code ```
        const buf = [];
        i++;
        while (i < lines.length && !RE_FENCE.test(lines[i])) buf.push(lines[i++]);
        if (i < lines.length) i++;                     // consomme le ``` de fin
        out.push(html`<pre class="md-pre"><code>${buf.join("\n")}</code></pre>`);
        continue;
      }

      let m;
      if ((m = RE_HEAD.exec(line))) {                  // # titre
        out.push(heading(m[1].length, m[2]));
        i++;
        continue;
      }

      if (RE_HR.test(line)) {                          // --- règle horizontale
        out.push(html`<hr class="md-hr">`);
        i++;
        continue;
      }

      if (RE_QUOTE.test(line)) {                        // > citation
        const buf = [];
        while (i < lines.length && (m = RE_QUOTE.exec(lines[i]))) { buf.push(m[1]); i++; }
        const parts = [];
        buf.forEach((l, idx) => { if (idx) parts.push(html`<br>`); parts.push(inline(l)); });
        out.push(html`<blockquote class="md-quote">${parts}</blockquote>`);
        continue;
      }

      if (tableAt(lines, i)) {                          // | tableau | GFM |
        const head = cells(lines[i]);
        i += 2;                                         // saute l'en-tête + les tirets
        const rows = [];
        while (i < lines.length && lines[i].indexOf("|") !== -1 && !RE_BLANK.test(lines[i])) {
          rows.push(cells(lines[i])); i++;
        }
        out.push(html`<table class="md-tbl">
          <thead><tr>${head.map((c) => html`<th>${inline(c)}</th>`)}</tr></thead>
          <tbody>${rows.map((rw) => html`<tr>${rw.map((c) => html`<td>${inline(c)}</td>`)}</tr>`)}</tbody>
        </table>`);
        continue;
      }

      if (RE_UL.test(line)) {                           // - liste à puces
        const items = [];
        while (i < lines.length && (m = RE_UL.exec(lines[i]))) { items.push(m[1]); i++; }
        out.push(html`<ul class="md-ul">${items.map((it) => html`<li class="md-li">${inline(it)}</li>`)}</ul>`);
        continue;
      }

      if (RE_OL.test(line)) {                           // 1. liste numérotée
        const items = [];
        while (i < lines.length && (m = RE_OL.exec(lines[i]))) { items.push(m[1]); i++; }
        out.push(html`<ol class="md-ol">${items.map((it) => html`<li class="md-li">${inline(it)}</li>`)}</ol>`);
        continue;
      }

      const para = [line];                              // paragraphe
      i++;
      while (i < lines.length && !RE_BLANK.test(lines[i])
             && !isBlockStart(lines[i]) && !tableAt(lines, i)) {
        para.push(lines[i]); i++;
      }
      out.push(paragraph(para));
    }
    return html`${out}`;
  }

  return { render, safeHref };
})();
