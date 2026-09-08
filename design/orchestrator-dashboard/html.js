/* ============================================================
   ORCHESTRATOR — Échappement par construction
   ============================================================

   Le serveur ne rend plus de HTML : il rend du JSON brut. Tout le HTML est
   construit ici, donc tout l'échappement aussi. C'est LE point sensible du
   client : le texte d'une mission, le `role` lu dans un .md, une note du
   vault sont des données arbitraires.

   Le principe : html`…` ne rend PAS une chaîne, mais un objet marqué.
   À l'interpolation :
     - un objet marqué (issu d'un html`…`) est inséré tel quel ;
     - un tableau est joint, élément par élément, chacun selon cette règle ;
     - TOUTE autre valeur est échappée.

   Conséquence : l'imbrication — omniprésente dans les vues — est sûre PAR
   DÉFAUT, et il n'existe aucun `raw()`. Une première version de ce design
   en prévoyait un « pour les fragments de confiance » : avec ce niveau
   d'imbrication il aurait été appelé une quarantaine de fois et serait
   redevenu exactement le esc() manuel qu'il prétendait remplacer, en
   ajoutant une fausse impression de sécurité.

   ATTENTION — échapper & < > " ' ne protège QUE le contenu textuel et les
   attributs quotés. Pour les couleurs venues du backend (départements
   recrutés par le casting), voir `color()` : un attribut style="" n'est pas
   du texte, et un échappement textuel n'y sert à rien.
*/
window.H = (function () {
  "use strict";

  const MARK = Symbol("html");

  const ENTITIES = {
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  };

  function esc(value) {
    return String(value == null ? "" : value).replace(/[&<>"']/g, (c) => ENTITIES[c]);
  }

  function marked(str) {
    return { [MARK]: true, s: str };
  }

  function isMarked(v) {
    return v !== null && typeof v === "object" && v[MARK] === true;
  }

  /** Résout une valeur interpolée en HTML sûr. */
  function resolve(v) {
    if (v == null || v === false) return "";       // `cond && html`…`` → rien
    if (isMarked(v)) return v.s;                   // déjà du HTML construit ici
    if (Array.isArray(v)) return v.map(resolve).join("");
    return esc(v);                                 // tout le reste : données
  }

  /** Le tagged template. Usage : html`<p>${texte}</p>` */
  function html(strings, ...values) {
    let out = strings[0];
    for (let i = 0; i < values.length; i++) {
      out += resolve(values[i]) + strings[i + 1];
    }
    return marked(out);
  }

  /** Rend un objet marqué dans un élément. Le SEUL point d'entrée du DOM. */
  function render(el, node) {
    el.innerHTML = isMarked(node) ? node.s : esc(node);
  }

  const HEX = /^#[0-9a-f]{3}$|^#[0-9a-f]{6}$/i;

  /**
   * Valide une couleur avant de l'insérer dans un style="".
   *
   * Un attribut style n'est pas du texte : `red;background-image:url(...)`
   * y injecte des propriétés CSS sans le moindre caractère à échapper —
   * depuis un outil localhost, ça exfiltre. Les couleurs viennent de
   * /api/config, donc du backend, donc de données : elles sont validées, pas
   * échappées.
   */
  function color(value) {
    return HEX.test(String(value || "")) ? String(value) : "#8b91a0";
  }

  return { html, render, esc, color, isMarked };
})();
