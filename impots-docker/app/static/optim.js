"use strict";
/* Onglet « Optimisation » : PER et autres leviers. Utilise les utilitaires d'app.js. */

const OPT = { data: null };
const optNum = v => (v === "" || v == null) ? 0 : (parseFloat(String(v).replace(",", ".")) || 0);
const OTHER = [
  ["dons", "Dons", d => `<label>Organismes d'intérêt général (66 %) <input name="dons" type="number" step="10"></label>
     <label>Aide aux personnes en difficulté (75 %) <input name="dons_aide" type="number" step="10"></label>`,
   d => "Réduction dans la limite de 20 % du revenu imposable ; la réduction ne peut pas dépasser l'impôt."],
  ["emploi", "Emploi à domicile", d => `<label>Dépenses de l'année <input name="emploi_domicile" type="number" step="100"></label>`,
   d => "Crédit de 50 % (ménage, jardinage, soutien scolaire…), remboursé même sans impôt."],
  ["garde", "Garde d'enfants de moins de 6 ans", d => `<label>Dépenses (crèche, assistante maternelle) <input name="garde_enfants" type="number" step="100"></label>
     <label>Enfants concernés <input name="enfants_moins_6" type="number" min="0" step="1"></label>`,
   d => "Crédit de 50 % dans la limite de 3 500 € par enfant, aides CAF déduites."],
  ["frais", "Frais réels", d => `<label>Vous <input name="frais_reels1" type="number" step="100"></label>
     ${d.per.couple ? `<label>Conjoint <input name="frais_reels2" type="number" step="100"></label>` : ""}`,
   d => `Utiles seulement s'ils dépassent l'abattement forfaitaire de 10 % : ${eur(d.forfait_10["1"])}${d.per.couple ? " / " + eur(d.forfait_10["2"]) : ""}. Trajets (barème kilométrique), repas, double résidence…`],
  ["travaux", "Travaux sur un bien loué", d => `<label>Travaux supplémentaires <input name="travaux_supp" type="number" step="100"></label>`,
   d => "Location nue au réel : déductibles des loyers, le gain comprend les prélèvements sociaux (17,2 %). Pour les intégrer, saisis-les dans 🏠 Immobilier."],
];

function optCollect() {
  const levers = {}, f1 = $("#optPer").elements, f2 = $("#optOther").elements;
  ["per1", "per2"].forEach(k => levers[k] = optNum(f1[k].value));
  [...f2].filter(x => x.name).forEach(x => levers[x.name] = optNum(x.value));
  const opts = { per_plafond1: optNum(f1.per_plafond1.value), per_plafond2: optNum(f1.per_plafond2.value), mutualisation: f1.mutualisation.checked };
  return { levers, opts };
}

async function loadOptim(body = {}) {
  const d = await api(`/api/optim/${state.year}`, { method: "POST", body });
  OPT.data = d;
  const f1 = $("#optPer").elements;
  if (!body.levers) {   // premier chargement : remplir les champs
    f1.per1.value = d.levers.per1 || ""; f1.per2.value = d.levers.per2 || "";
    f1.per_plafond1.value = d.opts.per_plafond1 || ""; f1.per_plafond2.value = d.opts.per_plafond2 || "";
    f1.mutualisation.checked = !!d.opts.mutualisation;
    $("#optTable").innerHTML = `<tr><th>Levier</th><th>Montant</th><th class="num">Gain estimé seul</th></tr>` + OTHER.map(([k, label, inputs, hint]) =>
      `<tr><td><b>${label}</b><div class="hint">${hint(d)}</div></td><td><div class="inline">${inputs(d)}</div></td><td class="num" data-gain="${k}"></td></tr>`).join("");
    [...$("#optOther").elements].filter(x => x.name).forEach(x => x.value = d.levers[x.name] || "");
  }
  $$("#tab-opt [data-couple]").forEach(e => e.hidden = !d.per.couple);
  f1.per_plafond1.placeholder = `estimé : ${d.per.estimations["1"].plafond}`;
  f1.per_plafond2.placeholder = `estimé : ${d.per.estimations["2"].plafond}`;
  renderOptim(d);
}

function renderOptim(d) {
  const per = d.per, b = d.base, s = d.scenario;
  const verse = d.per_verse;
  const al = [...d.alertes];
  if (!d.saved) al.unshift(`Aucune situation ${state.year} enregistrée : renseigne le simulateur et clique « Enregistrer comme ma situation ».`);
  $("#optAlerts").innerHTML = al.map(a => `<div class="alert">${esc(a)}</div>`).join("");
  $("#optKpis").innerHTML = `
    <div class="kpi"><div class="label">Impôt + PS actuels</div><div class="value">${eur(b.impot_final + b.ps_total)}</div><div class="sub">taux marginal ${pct(b.tmi, 0)}</div></div>
    <div class="kpi hl"><div class="label">Avec ces optimisations</div><div class="value">${eur(s.impot_final + s.ps_total)}</div><div class="sub">taux marginal ${pct(s.tmi, 0)}</div></div>
    <div class="kpi"><div class="label">Économie d'impôt</div><div class="value ${d.gain_total > 0 ? "good" : ""}">${eur(d.gain_total)}</div><div class="sub">soit ${eur(d.gain_total / 12)} / mois</div></div>
    <div class="kpi"><div class="label">Épargne versée sur le PER</div><div class="value">${eur(verse)}</div><div class="sub">${verse ? `effort réel après impôt : ${eur(verse - d.per_gain)}` : "aucun versement"}${d.autres_depenses ? ` · autres dépenses : ${eur(d.autres_depenses)}` : ""}</div></div>`;

  const e1 = per.estimations["1"];
  $("#perEstim").innerHTML = `Plafond estimé : 10 % des revenus d'activité ${esc(per.source_revenus)} après abattement, entre ${eur(e1.minimum)} et ${eur(e1.maximum)} (PASS ${eur(e1.pass)}).
    Retenu : <b>${eur(per.plafonds["1"])}</b>${per.couple ? ` et <b>${eur(per.plafonds["2"])}</b>` : ""}${per.mutualisation ? " (mutualisés)" : ""}.`;

  // courbe : économie cumulée selon le versement
  const pts = per.points, W = 560, H = 220, P = 40;
  const maxX = Math.max(per.plafond_total, 1), maxY = Math.max(...pts.map(x => x.economie), 1) * 1.1;
  const X = v => P + (v / maxX) * (W - P - 14), Y = v => H - P + 6 - (v / maxY) * (H - P - 10);
  const path = pts.map((p, i) => `${i ? "L" : "M"}${X(p.versement).toFixed(1)},${Y(p.economie).toFixed(1)}`).join(" ");
  const cur = pts.reduce((a, p) => Math.abs(p.versement - Math.min(verse, maxX)) < Math.abs(a.versement - Math.min(verse, maxX)) ? p : a, pts[0]);
  const ticks = [0, .25, .5, .75, 1].map(t => `<text x="${X(maxX * t)}" y="${H - 8}" text-anchor="middle">${eur(maxX * t)}</text>`).join("");
  $("#perChart").innerHTML = pts.length > 1 ? `<div class="chart"><svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Économie d'impôt selon le versement PER">
    <line x1="${P}" x2="${W - 14}" y1="${H - P + 6}" y2="${H - P + 6}" stroke="var(--border)"/>
    <path d="${path}" fill="none" stroke="var(--bar)" stroke-width="2.5"/>
    ${verse ? `<line x1="${X(cur.versement)}" x2="${X(cur.versement)}" y1="${Y(cur.economie)}" y2="${H - P + 6}" stroke="var(--bad)" stroke-dasharray="4 3"/>
      <circle cx="${X(cur.versement)}" cy="${Y(cur.economie)}" r="5" fill="var(--bad)"/>
      <text x="${Math.min(X(cur.versement) + 8, W - 150)}" y="${Math.max(Y(cur.economie) - 8, 14)}">${eur(verse)} → −${eur(cur.economie)}</text>` : ""}
    <text x="${P}" y="14">économie d'impôt</text>${ticks}</svg>
    <div class="legend"><span>versement total sur le PER (jusqu'au plafond : ${eur(per.plafond_total)})</span></div></div>` : "";
  const segs = per.segments.filter(sg => sg.jusqu_a > sg.de);
  $("#perSegments").innerHTML = segs.length ? `<ul class="seglist">${segs.map(sg => `<li>de ${eur(sg.de)} à ${eur(sg.jusqu_a)} : chaque euro versé fait économiser <b>${pct(sg.taux, 0)}</b></li>`).join("")}</ul>
    ${verse ? `<p>Pour ${eur(verse)} versés : <b>${eur(d.per_gain)}</b> d'impôt en moins, soit un effort réel de ${eur(verse - d.per_gain)}.</p>` : ""}` : "";
  $("#perSegments").insertAdjacentHTML("beforeend", `<p class="muted">Courbe et paliers calculés avec les autres leviers ci-dessous déjà appliqués.</p>`);
  d.detail.forEach(x => { const el = $(`[data-gain="${x.key}"]`); if (el) el.innerHTML = x.gain ? `<b class="good">−${eur(x.gain)}</b>${x.gain_ps ? `<div class="hint">dont PS ${eur(x.gain_ps)}</div>` : ""}` : "–"; });
}

const optRefresh = debounce(() => loadOptim(optCollect()), 350);
$("#optPer").addEventListener("input", optRefresh);
$("#optOther").addEventListener("input", optRefresh);
$("#perMax").addEventListener("click", () => {
  const p = OPT.data.per, f = $("#optPer").elements;
  f.per1.value = p.plafonds["1"]; f.per2.value = p.couple ? p.plafonds["2"] : 0; optRefresh();
});
$("#perSweet").addEventListener("click", () => {
  const p = OPT.data.per, f = $("#optPer").elements;
  const segs = p.segments.filter(sg => sg.jusqu_a > sg.de);
  const target = segs.length > 1 ? segs[0].jusqu_a : p.plafond_total;
  const a = Math.min(target, p.mutualisation ? target : p.plafonds["1"]);
  f.per1.value = a; f.per2.value = p.couple ? Math.max(0, target - a) : 0; optRefresh();
});
$("#optApply").addEventListener("click", async () => {
  const { levers, opts } = optCollect();
  const prof = await api(`/api/optim/${state.year}/apply`, { method: "POST", body: { levers, opts } });
  state.profile = prof; fillForm(simForm, prof); runSim();
  $("#optMsg").textContent = "✔ Appliqué : le simulateur, le suivi et le budget en tiennent compte." + (levers.travaux_supp ? " (Les travaux sont à saisir dans 🏠 Immobilier.)" : "");
  setTimeout(() => $("#optMsg").textContent = "", 6000);
});
$("#optReset").addEventListener("click", () => loadOptim());
