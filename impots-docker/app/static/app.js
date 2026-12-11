"use strict";
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const eur = (v, d = 0) => (v == null || isNaN(v)) ? "–" : Number(v).toLocaleString("fr-FR", { style: "currency", currency: "EUR", maximumFractionDigits: d, minimumFractionDigits: d });
const pct = (v, d = 1) => (v == null || isNaN(v)) ? "–" : (v * 100).toLocaleString("fr-FR", { maximumFractionDigits: d, minimumFractionDigits: d }) + " %";
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const MOIS = ["janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.", "oct.", "nov.", "déc."];

async function api(path, opts = {}) {
  const o = { ...opts, headers: { "X-Requested-With": "fetch", ...(opts.headers || {}) }, credentials: "same-origin" };
  if (o.body && !(o.body instanceof FormData)) { o.body = JSON.stringify(o.body); o.headers["Content-Type"] = "application/json"; }
  const r = await fetch(path, o);
  if (r.status === 401 && !path.startsWith("/api/auth/")) { showAuth("login", "Session expirée : reconnecte-toi."); throw new Error("Connexion requise"); }
  if (!r.ok) { let m = r.statusText; try { m = (await r.json()).detail || m; } catch { } throw new Error(m); }
  return r.json();
}
const debounce = (fn, ms = 250) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; };

const state = { year: null, profile: null, scenarios: [] };
const FIELDS = ["situation", "enfants", "salaire1", "salaire2", "autres", "foncier_auto", "foncier_regime", "loyers", "charges", "interets", "deficits_anterieurs", "renov", "meuble_recettes", "meuble_type", "credits", "avance_credits",
  "per1", "per2", "frais_reels1", "frais_reels2", "csg_deductible", "dons", "dons_aide", "emploi_domicile", "garde_enfants", "enfants_moins_6"];

// ------------------------------------------------------------ onglets
$$(".tabs button").forEach(b => b.addEventListener("click", () => {
  $$(".tabs button").forEach(x => x.classList.toggle("active", x === b));
  $$(".tab").forEach(t => t.classList.toggle("active", t.id === "tab-" + b.dataset.tab));
  try { localStorage.setItem("tab", b.dataset.tab); } catch { }
  refreshTab(b.dataset.tab);
}));
function refreshTab(t) {
  if (t === "me") loadMe();
  if (t === "adm") loadAdmin();
  if (t === "immo" && state.year) loadImmo();
  if (t === "bud" && state.year) loadBudget();
  if (t === "opt" && state.year) loadOptim();
  if (!state.year) return;
  if (t === "pas") loadPas();
  if (t === "par") loadParams();
  if (t === "cmp") renderCmp();
}

// ------------------------------------------------------------ formulaire
function readForm(form) {
  const d = {};
  FIELDS.forEach(k => {
    const el = form.elements[k]; if (!el) return;
    d[k] = el.type === "checkbox" ? el.checked : el.type === "number" ? (parseFloat(el.value) || 0) : el.value;
  });
  return d;
}
function fillForm(form, d) {
  FIELDS.forEach(k => {
    const el = form.elements[k]; if (!el) return;
    if (el.type === "checkbox") el.checked = !!d[k]; else el.value = d[k] ?? "";
  });
}

// ------------------------------------------------------------ simulateur
const simForm = $("#simForm");
const runSim = debounce(async () => {
  const r = await api(`/api/simulate/${state.year}`, { method: "POST", body: readForm(simForm) });
  renderSim(r);
  updateCompare(r);
});
simForm.addEventListener("input", runSim);
$("#saveProfile").addEventListener("click", async () => {
  state.profile = await api(`/api/profile/${state.year}`, { method: "PUT", body: readForm(simForm) });
  $("#saveMsg").textContent = "✔ enregistré – utilisé par le suivi des prélèvements";
  setTimeout(() => $("#saveMsg").textContent = "", 4000);
});

function line(label, v, cls = "") { return `<tr class="${cls}"><td>${label}</td><td class="num">${v}</td></tr>`; }
function syncFoncierAuto(r) {
  const auto = simForm.elements.foncier_auto.checked;
  ["loyers", "charges", "interets"].forEach(k => {
    const el = simForm.elements[k]; el.disabled = auto;
    if (auto && r && r.entrees_effectives) el.value = Math.round(r.entrees_effectives[k] || 0);
  });
}
function renderSim(r) {
  syncFoncierAuto(r);
  const alerts = r.alertes.map(a => `<div class="alert">${esc(a)}</div>`).join("");
  const tr = r.tranches.map(t => `<tr><td>${pct(t.taux, 0)} (${eur(t.de)} – ${t.a ? eur(t.a) : "au-delà"})</td><td class="num">${eur(t.base)}</td><td class="num">${eur(t.impot, 2)}</td></tr>`).join("");
  $("#simOut").innerHTML = `
  <div class="kpis">
    <div class="kpi hl"><div class="label">Impôt sur le revenu net</div><div class="value">${eur(r.impot_du)}</div><div class="sub">${r.credits ? "après crédits : " + eur(r.impot_final) : "avant réductions / crédits"}</div></div>
    <div class="kpi"><div class="label">Prélèvements sociaux</div><div class="value">${eur(r.ps_total)}</div><div class="sub">IR + PS : ${eur(r.total)}</div></div>
    <div class="kpi"><div class="label">TMI / taux moyen</div><div class="value">${pct(r.tmi, 0)}</div><div class="sub">taux moyen ${pct(r.taux_moyen)}</div></div>
    <div class="kpi"><div class="label">Taux PAS théorique</div><div class="value">${pct(r.taux_pas_theorique)}</div><div class="sub">impôt net / revenus dans le champ du PAS</div></div>
  </div>
  ${alerts}
  <div class="card">
    <h2>Parts et revenu net imposable</h2>
    <table class="lines">
      ${line("Parts de base", r.parts_base)}${line("Parts enfants", r.parts_supp)}${line("Nombre de parts", r.parts, "total")}
      ${line("Abattement 10 % – vous / conjoint", eur(r.abattement1) + " / " + eur(r.abattement2), "sub")}
      ${line("Revenu net imposable – salaires et autres", eur(r.rni_salaires))}
      ${line(`Foncier net avant plafond (${r.foncier_regime_applique === "reel" ? "réel" : "micro"})`, eur(r.foncier_avant_plafond), "sub")}
      ${line("Revenu foncier retenu", eur(r.foncier))}
      ${r.deficit_interets ? line("dont déficit dû aux intérêts (reportable sur les revenus fonciers seulement)", eur(r.deficit_interets), "sub") : ""}
      ${r.deficit_reporte ? line("Déficit reportable sur 10 ans", eur(r.deficit_reporte), "sub") : ""}
      ${r.deficit_anterieur_impute ? line("Déficits antérieurs imputés", "− " + eur(r.deficit_anterieur_impute), "sub") : ""}
      ${line("Location meublée (micro-BIC)", eur(r.bic))}
      ${line("Revenu net imposable global", eur(r.rni), "total")}
      ${line("Quotient familial", eur(r.quotient))}
    </table>
  </div>
  <div class="card">
    <h2>Barème appliqué à une part</h2>
    <div class="scroll"><table class="data"><tr><th>Tranche</th><th class="num">Montant dans la tranche</th><th class="num">Impôt</th></tr>${tr}
    <tr><td><b>Impôt pour 1 part</b></td><td></td><td class="num"><b>${eur(r.impot_1part, 2)}</b></td></tr></table></div>
  </div>
  <div class="card">
    <h2>Quotient familial, décote, prélèvements sociaux</h2>
    <table class="lines">
      ${line("Impôt brut (× nb de parts)", eur(r.brut_qf, 2))}
      ${line("Impôt « de base » sans enfants", eur(r.impot_base, 2), "sub")}
      ${line("Avantage QF / plafond", eur(r.avantage_qf, 2) + " / " + eur(r.plafond_avantage, 2), "sub")}
      ${line("Impôt brut après plafonnement" + (r.plafonnement_actif ? " ⚠️ plafonné" : ""), eur(r.impot_brut, 2), "total")}
      ${line(`Décote (seuil ${eur(r.seuil_decote)})`, "− " + eur(r.decote, 2))}
      ${line("Impôt sur le revenu net", eur(r.impot_net), "total")}
      ${r.deduction_per ? line("dont déduction PER (revenu global)", eur(r.deduction_per), "sub") : ""}
      ${r.reduction_dons ? line("Réduction pour dons", "− " + eur(r.reduction_dons)) : ""}
      ${r.credit_emploi ? line("Crédit emploi à domicile", "− " + eur(r.credit_emploi)) : ""}
      ${r.credit_garde ? line("Crédit garde d'enfants", "− " + eur(r.credit_garde)) : ""}
      ${r.autres_credits ? line("Autres réductions / crédits", "− " + eur(r.autres_credits)) : ""}
      ${r.credits ? line("Impôt après réductions et crédits", eur(r.impot_final), "total") : ""}
      ${line("PS foncier / LMNP", eur(r.ps_foncier) + " / " + eur(r.ps_lmnp), "sub")}
      ${line("Total IR + prélèvements sociaux", eur(r.total), "total")}
      ${line("Taux global (IR + PS) / RNI", pct(r.taux_global))}
      ${line("RNI − impôts et PS : par an / par mois", eur(r.reste_annuel) + " / " + eur(r.reste_mensuel))}
    </table>
  </div>`;
}

// ------------------------------------------------------------ comparateur
const CMP_ROWS = [
  ["situation", "Situation", "select", [["couple", "Couple (imposition commune)"], ["seul", "Seul(e)"]]],
  ["enfants", "Enfants à charge", "number"], ["salaire1", "Vous – salaire (€)", "number"], ["salaire2", "Conjoint – salaire (€)", "number"],
  ["autres", "Autres revenus (€)", "number"],
  ["foncier_regime", "Régime foncier", "select", [["micro", "Micro-foncier"], ["reel", "Réel"]]],
  ["loyers", "Loyers bruts (€)", "number"], ["charges", "Charges si réel (€)", "number"], ["renov", "Rénovation énergétique", "checkbox"],
  ["meuble_recettes", "Recettes meublé (€)", "number"],
  ["meuble_type", "Type de meublé", "select", [["longue", "Longue durée / classé"], ["tourisme_nc", "Tourisme non classé"]]],
  ["credits", "Réductions / crédits (€)", "number"],
];
const CMP_OUT = [["parts", "Nombre de parts", v => v], ["rni", "Revenu net imposable", eur], ["quotient", "Quotient familial", eur],
  ["impot_brut", "Impôt brut après plafonnement QF", eur], ["decote", "Décote", eur], ["impot_du", "IR net à payer", eur],
  ["ps_total", "Prélèvements sociaux", eur], ["total", "Total IR + PS", eur], ["tmi", "TMI", v => pct(v, 0)],
  ["taux_moyen", "Taux moyen", pct], ["reste_annuel", "RNI − impôts et PS", eur]];

async function renderCmp() {
  if (!state.scenarios.length) {
    const saved = await api("/api/scenarios");
    state.scenarios = saved.length ? saved.map(s => ({ name: s.name, data: s.data })) : defaultScenarios();
  }
  const sc = state.scenarios;
  let h = `<tr><th></th>${sc.map((s, i) => `<th><input data-name="${i}" value="${esc(s.name)}"></th>`).join("")}</tr><tr class="section"><td>Hypothèses</td></tr>`;
  CMP_ROWS.forEach(([k, label, type, opts]) => {
    h += `<tr><td>${label}</td>${sc.map((s, i) => {
      const v = s.data[k];
      if (type === "select") return `<td><select data-i="${i}" data-k="${k}">${opts.map(([o, l]) => `<option value="${o}" ${o === v ? "selected" : ""}>${l}</option>`).join("")}</select></td>`;
      if (type === "checkbox") return `<td><input type="checkbox" data-i="${i}" data-k="${k}" ${v ? "checked" : ""}></td>`;
      return `<td><input type="number" step="100" data-i="${i}" data-k="${k}" value="${v ?? 0}"></td>`;
    }).join("")}</tr>`;
  });
  h += `<tr class="section"><td>Résultats</td></tr>`;
  const res = await Promise.all(sc.map(s => api(`/api/simulate/${state.year}`, { method: "POST", body: s.data })));
  CMP_OUT.forEach(([k, label, f]) => {
    h += `<tr><td>${label}</td>${res.map((r, i) => {
      const diff = i > 0 && typeof r[k] === "number" && ["impot_du", "total"].includes(k) ? r[k] - res[0][k] : null;
      return `<td class="num">${f(r[k])}${diff ? ` <small class="${diff > 0 ? "bad" : "good"}">(${diff > 0 ? "+" : ""}${eur(diff)})</small>` : ""}</td>`;
    }).join("")}</tr>`;
  });
  const t = $("#cmpTable"); t.innerHTML = h;
  t.oninput = debounce(e => {
    const el = e.target;
    if (el.dataset.name != null) { sc[+el.dataset.name].name = el.value; return; }
    const s = sc[+el.dataset.i]; if (!s) return;
    s.data[el.dataset.k] = el.type === "checkbox" ? el.checked : el.type === "number" ? (parseFloat(el.value) || 0) : el.value;
    renderCmp();
  }, 500);
}
function defaultScenarios() {
  const p = state.profile || {};
  return ["Situation actuelle", "+ Revenu locatif", "+ Augmentation salaire", "Scénario 4", "Scénario 5"].map(name => ({ name, data: { ...p } }));
}
$("#cmpSave").addEventListener("click", async () => { await api("/api/scenarios", { method: "POST", body: state.scenarios }); $("#cmpSave").textContent = "✔ Enregistré"; setTimeout(() => $("#cmpSave").textContent = "💾 Enregistrer", 2000); });
$("#cmpFromProfile").addEventListener("click", () => { state.scenarios = defaultScenarios(); renderCmp(); });

// ------------------------------------------------------------ suivi PAS
const pasForm = $("#pasForm");
pasForm.elements.month.innerHTML = MOIS.map((m, i) => `<option value="${i + 1}">${m}</option>`).join("");
pasForm.elements.month.value = new Date().getMonth() + 1;

async function loadPas() {
  const d = await api(`/api/pas/${state.year}`);
  pasForm.elements.kind.innerHTML = Object.entries(d.kinds).map(([k, l]) => `<option value="${k}">${l}</option>`).join("");
  const s = d.summary;
  const solde = s.solde_estime;
  $("#pasKpis").innerHTML = `
    <div class="kpi hl"><div class="label">Impôt attendu (simulation ${state.year})</div><div class="value">${eur(s.impot_attendu)}</div><div class="sub">taux théorique ${pct(s.taux_theorique)}</div></div>
    <div class="kpi"><div class="label">Déjà prélevé (${s.mois_saisis} mois)</div><div class="value">${eur(s.preleve)}</div>
      <div class="progress"><span style="width:${Math.min(100, (s.avancement || 0) * 100)}%"></span></div><div class="sub">${s.avancement != null ? pct(s.avancement, 0) + " de l'impôt attendu" : ""}</div></div>
    <div class="kpi"><div class="label">Projection au 31 décembre</div><div class="value">${eur(s.projete_fin_annee)}</div><div class="sub">taux moyen appliqué ${pct(s.taux_moyen_applique)}</div></div>
    <div class="kpi"><div class="label">Solde estimé en sept. ${state.year + 1}</div><div class="value ${solde > 0 ? "bad" : "good"}">${solde > 0 ? "à payer " : solde < 0 ? "remboursé " : ""}${eur(Math.abs(solde))}</div>
      <div class="sub">${s.taux_ideal_restant != null ? "taux pour finir à 0 : " + pct(s.taux_ideal_restant) : ""}</div></div>`;
  const al = [...s.alertes];
  if (!state.profile || !(state.profile.salaire1 || state.profile.salaire2 || state.profile.autres))
    al.unshift("Aucune situation enregistrée pour " + state.year + " : renseigne le simulateur puis clique « Enregistrer comme ma situation ».");
  if (s.taux_ideal_restant != null && s.taux_moyen_applique && Math.abs(s.taux_ideal_restant - s.taux_moyen_applique) > 0.01)
    al.push(`Ton taux actuel (${pct(s.taux_moyen_applique)}) diffère du taux qui solderait l'année (${pct(s.taux_ideal_restant)}). Tu peux le moduler dans « Gérer mon prélèvement à la source » sur impots.gouv.fr (une baisse n'est acceptée que si l'écart d'impôt est significatif).`);
  $("#pasAlerts").innerHTML = al.map(a => `<div class="alert">${esc(a)}</div>`).join("");
  renderChart(s);
  $("#pasTable").innerHTML = `<tr><th>Mois</th><th>Décl.</th><th>Type</th><th class="num">Base</th><th class="num">Taux</th><th class="num">Montant</th><th>Origine</th><th></th></tr>` +
    (d.lines.length ? d.lines.map(l => `<tr><td>${MOIS[l.month - 1]}</td><td>${l.declarant === "2" ? "Conj." : "Vous"}</td><td>${esc(l.kind)}</td><td class="num">${eur(l.base, 2)}</td><td class="num">${l.rate != null ? pct(l.rate) : "–"}</td><td class="num">${eur(l.amount, 2)}</td><td><span class="badge">${esc(l.origin)}</span> ${esc(l.note)}</td><td><button class="del" data-id="${l.id}" title="Supprimer">✕</button></td></tr>`).join("")
      : `<tr><td colspan="8" class="muted">Aucun prélèvement saisi pour ${state.year}.</td></tr>`);
  updateTN();
}
$("#pasTable").addEventListener("click", async e => {
  const id = e.target.dataset.id; if (!id) return;
  if (!confirm("Supprimer cette ligne ?")) return;
  await api(`/api/pas/lines/${id}`, { method: "DELETE" }); loadPas();
});
function renderChart(s) {
  const W = 640, H = 200, P = 28, bw = (W - P * 2) / 12;
  const byM = Object.fromEntries(s.par_mois.map(m => [m.month, m]));
  const target = s.impot_attendu > 0 ? s.impot_attendu / 12 : 0;
  const max = Math.max(target, ...s.par_mois.map(m => m.retenue + m.acompte), 1) * 1.15;
  const y = v => H - P - (v / max) * (H - P * 2);
  let g = "";
  for (let i = 0; i < 12; i++) {
    const m = byM[i + 1] || { retenue: 0, acompte: 0 }, x = P + i * bw + 4;
    g += `<rect x="${x}" y="${y(m.retenue)}" width="${bw - 8}" height="${H - P - y(m.retenue)}" fill="var(--bar)" rx="2"><title>${MOIS[i]} : ${eur(m.retenue, 2)}</title></rect>`;
    if (m.acompte) g += `<rect x="${x}" y="${y(m.retenue + m.acompte)}" width="${bw - 8}" height="${y(m.retenue) - y(m.retenue + m.acompte)}" fill="var(--bar-2)" rx="2"><title>acompte ${eur(m.acompte, 2)}</title></rect>`;
    g += `<text x="${x + (bw - 8) / 2}" y="${H - 8}" text-anchor="middle">${MOIS[i]}</text>`;
  }
  if (target) g += `<line x1="${P}" x2="${W - P}" y1="${y(target)}" y2="${y(target)}" stroke="var(--bad)" stroke-dasharray="5 4"/><text x="${W - P}" y="${y(target) - 5}" text-anchor="end">cible mensuelle ${eur(target)}</text>`;
  $("#pasChart").innerHTML = `<div class="chart"><svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Prélèvements par mois">${g}<line x1="${P}" x2="${W - P}" y1="${H - P}" y2="${H - P}" stroke="var(--border)"/></svg>
  <div class="legend"><span><i style="background:var(--bar)"></i>retenue</span><span><i style="background:var(--bar-2)"></i>acompte</span><span><i style="background:var(--bad)"></i>impôt attendu / 12</span></div></div>`;
}
pasForm.addEventListener("submit", async e => {
  e.preventDefault();
  const f = pasForm.elements;
  const ratePct = parseFloat(f.rate_pct.value);
  await api(`/api/pas/${state.year}/lines`, { method: "POST", body: {
    month: +f.month.value, declarant: f.declarant.value, kind: f.kind.value,
    base: parseFloat(f.base.value) || 0, amount: parseFloat(f.amount.value) || 0,
    rate: isNaN(ratePct) ? null : ratePct / 100, note: f.note.value, origin: f.note.dataset.origin || "saisie" } });
  f.note.dataset.origin = ""; f.amount.value = ""; f.base.value = ""; f.rate_pct.value = ""; f.note.value = "";
  loadPas();
});
$("#payslip").addEventListener("change", async e => {
  const msg = $("#payslipMsg");
  for (const file of e.target.files) {
    const fd = new FormData(); fd.append("file", file);
    msg.textContent = "Lecture de " + file.name + "…";
    try {
      const r = await api("/api/pas/parse-payslip", { method: "POST", body: fd });
      if (!r.texte_extrait) { msg.textContent = "⚠️ " + file.name + " : PDF sans texte (scanné ?) – saisie manuelle nécessaire."; continue; }
      const f = pasForm.elements;
      if (r.month) f.month.value = r.month;
      if (r.year && r.year !== state.year) msg.textContent = `⚠️ Fiche de ${r.year}, année affichée ${state.year}.`;
      f.kind.value = "retenue";
      f.base.value = r.base ?? ""; f.amount.value = r.amount ?? ""; f.rate_pct.value = r.rate != null ? (r.rate * 100).toFixed(1) : "";
      f.note.value = file.name.slice(0, 60); f.note.dataset.origin = "fiche de paie";
      msg.innerHTML = (r.amount ? "✔ " : "⚠️ prélèvement non trouvé – ") + esc(file.name) + " : vérifie le formulaire puis « Ajouter »." +
        (r.cumul_net_imposable ? `<br>Cumul net imposable lu : <b>${eur(r.cumul_net_imposable, 2)}</b>` : "");
      if (e.target.files.length > 1 && r.amount) { pasForm.requestSubmit(); await new Promise(res => setTimeout(res, 300)); }
    } catch (err) { msg.textContent = "Erreur : " + err.message; }
  }
  e.target.value = "";
});
$("#csvFile").addEventListener("change", async e => {
  const fd = new FormData(); fd.append("file", e.target.files[0]);
  try { const r = await api("/api/pas/import-csv", { method: "POST", body: fd }); $("#payslipMsg").textContent = `✔ ${r.imported} ligne(s) importée(s).`; loadPas(); }
  catch (err) { $("#payslipMsg").textContent = "Erreur : " + err.message; }
  e.target.value = "";
});
const updateTN = debounce(async () => {
  const r = await api(`/api/pas/taux-neutre/${state.year}?base=${parseFloat($("#tnBase").value) || 0}`);
  $("#tnOut").innerHTML = `${pct(r.taux)} <div class="muted">grille du ${r.grille_date ? new Date(r.grille_date).toLocaleDateString("fr-FR") : "?"}</div>`;
});
$("#tnBase").addEventListener("input", updateTN);

// ------------------------------------------------------------ paramètres
function fmtVal(k, v) {
  if (k === "bareme") return v.map(([s, t]) => `${pct(t, 0)} dès ${eur(s)}`).join("<br>");
  if (k === "pas_grille_metropole") return `<details><summary>${v.length} tranches</summary>${v.map(([b, t]) => `${b == null ? "au-delà" : "< " + eur(b)} : ${pct(t)}`).join("<br>")}</details>`;
  if (typeof v === "number") return v <= 1 && v > 0 && !Number.isInteger(v) ? pct(v, 2) : v.toLocaleString("fr-FR");
  return esc(v);
}
async function loadParams() {
  const [d, logs, y] = await Promise.all([api(`/api/params/${state.year}`), api("/api/update/log"), api("/api/years")]);
  $("#lastUpdate").textContent = y.last_update ? "Dernière vérification : " + new Date(y.last_update).toLocaleString("fr-FR") : "Pas encore de vérification.";
  $("#parTable").innerHTML = `<tr><th>Paramètre</th><th>Valeur</th><th>Source</th><th></th></tr>` + d.items.map(it => `
    <tr><td>${esc(it.label)}</td><td class="num">${fmtVal(it.key, it.value)}</td>
    <td>${esc(it.source)}${it.source_date ? ` <span class="muted">(${esc(it.source_date)})</span>` : ""} ${it.provisional ? '<span class="badge warn">provisoire</span>' : ""}</td>
    <td>${["bareme", "pas_grille_metropole"].includes(it.key) ? "" : `<button class="edit" data-k="${it.key}">modifier</button>`}${it.source === "ajustement manuel" ? ` <button class="edit" data-reset="${it.key}">réinitialiser</button>` : ""}</td></tr>`).join("");
  $("#logTable").innerHTML = `<tr><th>Date</th><th>Source</th><th>Statut</th><th>Détail</th></tr>` +
    (logs.length ? logs.map(l => `<tr><td>${new Date(l.ts).toLocaleString("fr-FR")}</td><td>${esc(l.source)}</td><td><span class="badge ${l.status === "ok" ? "ok" : "warn"}">${esc(l.status)}</span></td><td>${esc(l.message)}</td></tr>`).join("") : `<tr><td colspan="4" class="muted">Vide.</td></tr>`);
}
$("#parTable").addEventListener("click", async e => {
  const k = e.target.dataset.k, r = e.target.dataset.reset;
  if (k) {
    const v = prompt("Nouvelle valeur (taux en décimal, ex. 0.172) :"); if (v == null) return;
    const n = parseFloat(v.replace(",", ".")); if (isNaN(n)) return alert("Valeur invalide");
    await api(`/api/params/${state.year}/${k}`, { method: "PUT", body: { value: n } });
  } else if (r) await api(`/api/params/${state.year}/${r}`, { method: "PUT", body: { value: null } });
  else return;
  loadParams(); runSim(); checkProv();
});
$("#updateNow").addEventListener("click", async e => {
  e.target.disabled = true; $("#updateMsg").innerHTML = `<div class="alert info">Interrogation d'OpenFisca-France et du BOFiP…</div>`;
  try {
    const r = await api("/api/update", { method: "POST" });
    $("#updateMsg").innerHTML = Object.entries(r).map(([src, v]) => `<div class="alert ${v.status === "ok" ? "info" : ""}"><b>${esc(src)}</b> : ${v.status === "ok" ? (v.changes?.length ? esc(v.changes.join(" ; ")) : "à jour") : esc(v.message || v.status)}</div>`).join("");
  } finally { e.target.disabled = false; loadParams(); runSim(); checkProv(); }
});

// ------------------------------------------------------------ démarrage
async function checkProv() {
  const d = await api(`/api/params/${state.year}`);
  $("#provBadge").hidden = !d.provisional;
  $("#provBox").hidden = !d.provisional;
  const it = d.items.find(i => i.key === "indexation_provisoire_pct");
  if (it && document.activeElement !== $("#indexPct")) $("#indexPct").value = it.value || 0;
}
// ------------------------------------------------------------ année en cours / N+1
function markSeg() {
  $$(".seg button").forEach(b => b.classList.toggle("active", +state[b.dataset.yr] === state.year));
}
$$(".seg button").forEach(b => b.addEventListener("click", () => {
  const y = state[b.dataset.yr]; $("#year").value = y;
  try { localStorage.setItem("year", y); } catch { }
  setYear(y);
}));
$("#indexPct").addEventListener("change", async e => {
  const v = parseFloat(e.target.value);
  await api(`/api/params/${state.year}/indexation_provisoire_pct`, { method: "PUT", body: { value: isNaN(v) ? null : v } });
  runSim(); checkProv();
});
$("#prepForm").addEventListener("submit", async e => {
  e.preventDefault();
  const f = e.target.elements, out = e.target.querySelector(".msg");
  const body = { source: state.cur, salaires_pct: parseFloat(f.salaires_pct.value) || 0,
    loyers_pct: parseFloat(f.loyers_pct.value) || 0, copier_travaux: f.copier_travaux.checked };
  const go = async overwrite => api(`/api/prepare/${state.next}`, { method: "POST", body: { ...body, overwrite } });
  try {
    let r;
    try { r = await go(false); }
    catch (err) {
      if (!/existe déjà/.test(err.message) || !confirm(err.message + "\n\nRemplacer la simulation " + state.next + " ?")) throw err;
      r = await go(true);
    }
    $("#year").value = state.next; await setYear(state.next);
    out.innerHTML = box("ok-box", "✔ " + r.done.map(esc).join("<br>✔ "));
  } catch (err) { out.innerHTML = box("alert", esc(err.message)); }
});
const CMP_YEARS = [
  ["rni", "Revenu net imposable", v => eur(v)], ["foncier", "dont revenus fonciers retenus", v => eur(v)],
  ["parts", "Nombre de parts", v => v], ["impot_du", "Impôt sur le revenu net", v => eur(v)],
  ["ps_total", "Prélèvements sociaux", v => eur(v)], ["total", "Total impôt + prélèvements sociaux", v => eur(v)],
  ["tmi", "Taux marginal (TMI)", v => pct(v, 0)], ["taux_moyen", "Taux moyen", v => pct(v)],
  ["taux_pas_theorique", "Taux de prélèvement théorique", v => pct(v)]];
const updateCompare = debounce(async live => {
  if (!state.cur || !state.next) return;
  const d = await api(`/api/compare/${state.cur}/${state.next}`);
  if (live && d[state.year]) d[state.year] = { ...d[state.year], ...live, saved: true };
  const a = d[state.cur], b = d[state.next];
  const rows = CMP_YEARS.map(([k, label, f]) => {
    const diff = typeof a[k] === "number" && typeof b[k] === "number" ? b[k] - a[k] : null;
    const money = ["rni", "foncier", "impot_du", "ps_total", "total"].includes(k);
    const cls = diff && ["impot_du", "ps_total", "total"].includes(k) ? (diff > 0 ? "bad" : "good") : "";
    return `<tr><td>${label}</td><td class="num">${f(a[k])}</td><td class="num">${f(b[k])}</td>
      <td class="num ${cls}">${diff == null || Math.abs(diff) < 0.0005 ? "–" : (diff > 0 ? "+" : "") + (money ? eur(diff) : k === "parts" ? diff : (diff * 100).toLocaleString("fr-FR", { maximumFractionDigits: 1 }) + " pt")}</td></tr>`;
  }).join("");
  const warn = !b.saved ? `<div class="alert">Pas encore de simulation ${state.next} enregistrée : utilise « Préparer ${state.next} à partir de ${state.cur} » ci-dessus.</div>` : "";
  $("#cmpYears").innerHTML = `<details class="card" ${(() => { try { return localStorage.getItem("cmpClosed"); } catch { return null; } })() ? "" : "open"} id="cmpDetails"><summary><b>Comparaison ${state.cur} → ${state.next}</b>
    <span class="muted"> · total ${eur(a.total)} → ${eur(b.total)} (${b.total - a.total >= 0 ? "+" : ""}${eur(b.total - a.total)}, soit ${b.total - a.total >= 0 ? "+" : ""}${eur((b.total - a.total) / 12)} / mois)</span></summary>
    ${warn}<div class="scroll"><table class="data"><tr><th></th><th class="num">${state.cur}${a.provisional ? ' <span class="badge warn">provisoire</span>' : ""}</th><th class="num">${state.next}${b.provisional ? ' <span class="badge warn">provisoire</span>' : ""}</th><th class="num">Écart</th></tr>${rows}</table></div>
    <p class="muted">${b.provisional ? `Barème ${state.next} estimé : dernier barème connu${b.indexation ? ` + ${b.indexation} %/an` : " sans indexation"}. ` : ""}La colonne de l'année affichée suit ta saisie en direct ; l'autre utilise la situation enregistrée.</p></details>`;
  $("#cmpDetails").addEventListener("toggle", e => { try { e.target.open ? localStorage.removeItem("cmpClosed") : localStorage.setItem("cmpClosed", "1"); } catch { } });
}, 400);
async function setYear(y) {
  state.year = +y; state.scenarios = [];
  $$(".yr").forEach(e => e.textContent = y);
  state.profile = await api(`/api/profile/${y}`);
  fillForm(simForm, state.profile);
  runSim(); checkProv(); markSeg();
  const t = $(".tabs button.active").dataset.tab; refreshTab(t);
}
// ------------------------------------------------------------ comptes
const box = (cls, html) => `<div class="${cls}">${html}</div>`;
function showAuth(mode, msg = "", kind = "alert") {
  $("#appRoot").hidden = true; $("#authScreen").hidden = false;
  $$("#authScreen form").forEach(f => f.hidden = f.dataset.mode !== mode);
  $("#authMsg").innerHTML = msg ? box(kind, esc(msg)) : "";
  $(`#authScreen form[data-mode="${mode}"] input:not([disabled])`)?.focus();
}
$$("[data-go]").forEach(a => a.addEventListener("click", e => { e.preventDefault(); showAuth(a.dataset.go); }));
function formData(f) { return Object.fromEntries(new FormData(f).entries()); }
function samePw(d, a, b) { if (d[a] !== d[b]) throw new Error("Les deux mots de passe ne correspondent pas."); }
function onSubmit(form, fn) {
  form.addEventListener("submit", async e => {
    e.preventDefault();
    const btn = form.querySelector("button[type=submit]"); btn.disabled = true;
    const out = form.querySelector(".msg") || $("#authMsg");
    out.innerHTML = "";
    try { await fn(formData(form), out); } catch (err) { out.innerHTML = box("alert", esc(err.message)); }
    finally { btn.disabled = false; }
  });
}
onSubmit($("#fLogin"), async d => { const r = await api("/api/auth/login", { method: "POST", body: d }); $("#fLogin").reset(); startApp(r.user); });
onSubmit($("#fForgot"), async (d, out) => { const r = await api("/api/auth/forgot", { method: "POST", body: d }); out.innerHTML = box("ok-box", esc(r.message)); });
onSubmit($("#fSetup"), async d => { samePw(d, "password", "password2"); const r = await api("/api/auth/setup", { method: "POST", body: d }); startApp(r.user); });
onSubmit($("#fToken"), async d => {
  samePw(d, "password", "password2");
  const r = await api("/api/auth/accept", { method: "POST", body: { ...d, token: state.token } });
  history.replaceState(null, "", "/"); startApp(r.user);
});
$("#logout").addEventListener("click", async () => {
  await api("/api/auth/logout", { method: "POST" });
  location.replace("/?bye=1");
});

async function loadMe() {
  const u = await api("/api/me");
  $("#fMe").elements.email.value = u.email; $("#fMe").elements.name.value = u.name || "";
}
onSubmit($("#fMe"), async (d, out) => { state.user = await api("/api/me", { method: "PUT", body: d }); $("#whoami").textContent = state.user.name; out.innerHTML = box("ok-box", "✔ Enregistré"); });
onSubmit($("#fPw"), async (d, out) => { samePw(d, "new", "new2"); await api("/api/me/password", { method: "POST", body: d }); $("#fPw").reset(); out.innerHTML = box("ok-box", "✔ Mot de passe changé"); });

function linkResult(r, what) {
  if (r.sent) return box("ok-box", `✔ ${what} envoyé(e) par e-mail.`);
  return box(r.error ? "alert" : "ok-box", `${r.error ? esc(r.error) + "<br>" : ""}Transmets ce lien à la personne (valable ${what.startsWith("Invitation") ? "7 jours" : "2 heures"}) :` +
    `<div class="linkbox"><input readonly value="${esc(r.link)}"><button type="button" class="copy">Copier</button></div>`);
}
document.addEventListener("click", e => {
  if (!e.target.classList.contains("copy")) return;
  const inp = e.target.previousElementSibling; inp.select();
  const done = () => { e.target.textContent = "✔ Copié"; };
  if (navigator.clipboard) navigator.clipboard.writeText(inp.value).then(done, () => { document.execCommand("copy"); done(); });
  else { document.execCommand("copy"); done(); }
});
async function loadAdmin() {
  const d = await api("/api/admin/users");
  $("#admSmtp").innerHTML = d.smtp ? (d.public_url ? "" : box("alert", "PUBLIC_URL n'est pas défini dans .env : « mot de passe oublié » est désactivé et les liens envoyés utilisent l'adresse de ton navigateur."))
    : box("alert", "Aucun serveur d'e-mail configuré (SMTP_* dans .env) : les liens d'invitation et de réinitialisation s'affichent ici, à transmettre toi-même.");
  const me = state.user.id;
  $("#usersTable").innerHTML = `<tr><th>Nom</th><th>E-mail</th><th>Rôle</th><th>Dernière connexion</th><th></th></tr>` + d.users.map(u => `
    <tr><td>${esc(u.name)}${u.active ? "" : ' <span class="badge warn">désactivé</span>'}</td><td>${esc(u.email)}</td>
    <td>${u.is_admin ? '<span class="badge ok">admin</span>' : "membre"}</td>
    <td>${u.last_login ? new Date(u.last_login).toLocaleString("fr-FR") : "–"}</td>
    <td><div class="actions-cell">${u.id === me ? '<span class="muted">toi</span>' : `
      <button class="edit" data-act="reset" data-id="${u.id}">🔑 Lien mot de passe</button>
      <button class="edit" data-act="${u.active ? "disable" : "enable"}" data-id="${u.id}">${u.active ? "Désactiver" : "Réactiver"}</button>
      <button class="edit" data-act="${u.is_admin ? "unadmin" : "admin"}" data-id="${u.id}">${u.is_admin ? "Retirer admin" : "Rendre admin"}</button>
      <button class="edit" data-act="delete" data-id="${u.id}" data-name="${esc(u.name)}">🗑️ Supprimer</button>`}</div><div class="msg" id="umsg${u.id}"></div></td></tr>`).join("");
  $("#invitesTable").innerHTML = d.invites.length ? `<tr><th>E-mail</th><th>Expire le</th><th></th></tr>` + d.invites.map(i => `
    <tr><td>${esc(i.name ? i.name + " – " : "")}${esc(i.email)}</td><td>${new Date(i.expires_at).toLocaleDateString("fr-FR")}</td>
    <td><button class="edit" data-act="cancel" data-email="${esc(i.email)}">Annuler</button></td></tr>`).join("")
    : `<tr><td class="muted">Aucune invitation en attente.</td></tr>`;
}
onSubmit($("#fInvite"), async (d, out) => {
  const r = await api("/api/admin/invite", { method: "POST", body: { ...d, is_admin: $("#fInvite").elements.is_admin.checked } });
  $("#fInvite").reset(); out.innerHTML = linkResult(r, "Invitation"); loadAdmin();
});
$("#tab-adm").addEventListener("click", async e => {
  const b = e.target.closest("button[data-act]"); if (!b) return;
  const id = b.dataset.id, act = b.dataset.act;
  try {
    if (act === "reset") { const r = await api(`/api/admin/users/${id}/reset`, { method: "POST" }); $("#umsg" + id).innerHTML = linkResult(r, "Lien de réinitialisation"); return; }
    if (act === "delete") {
      if (!confirm(`Supprimer le compte de ${b.dataset.name} et TOUTES ses données (situation, prélèvements, scénarios) ? C'est définitif.`)) return;
      await api(`/api/admin/users/${id}`, { method: "DELETE" });
    } else if (act === "cancel") await api(`/api/admin/invites/${encodeURIComponent(b.dataset.email)}`, { method: "DELETE" });
    else await api(`/api/admin/users/${id}`, { method: "PATCH", body: act === "disable" ? { active: false } : act === "enable" ? { active: true } : { is_admin: act === "admin" } });
    loadAdmin();
  } catch (err) { alert(err.message); }
});

let started = false;
async function startApp(user) {
  state.user = user;
  $("#authScreen").hidden = true; $("#appRoot").hidden = false;
  $("#whoami").textContent = user.name || user.email;
  $$(".admin-only").forEach(e => e.hidden = !user.is_admin);
  if (started) { setYear(state.year); return; }
  started = true;
  const y = await api("/api/years");
  const sel = $("#year");
  state.cur = y.current; state.next = y.next;
  $$(".ycur").forEach(e => e.textContent = y.current); $$(".ynext").forEach(e => e.textContent = y.next);
  sel.innerHTML = y.years.map(v => `<option value="${v}">${v} (décl. ${v + 1})${v === y.current ? " · en cours" : v === y.next ? " · anticipation" : ""}</option>`).join("");
  let start = y.current; try { start = +localStorage.getItem("year") || y.current; } catch { }
  if (!y.years.includes(start)) start = y.current;
  sel.value = start;
  sel.addEventListener("change", () => { try { localStorage.setItem("year", sel.value); } catch { } setYear(sel.value); });
  try { const t = localStorage.getItem("tab"); const b = t && $(`.tabs button[data-tab="${t}"]`); if (b && !b.hidden) b.click(); } catch { }
  setYear(start);
}

(async () => {
  const q = new URLSearchParams(location.search);
  const st = await api("/api/auth/status");
  $("#forgotLink").hidden = !st.forgot_enabled;
  const token = q.get("invite") || q.get("reset");
  if (token) {
    state.token = token;
    try {
      const t = await api(`/api/auth/token/${encodeURIComponent(token)}`);
      const inv = t.purpose === "invite";
      $("#tokenTitle").textContent = inv ? "Bienvenue ! Crée ton mot de passe" : "Nouveau mot de passe";
      $("#tokenInfo").textContent = (inv ? "Compte : " : "Pour le compte ") + t.email;
      $("#tokenName").hidden = !inv; $("#fToken").elements.name.value = t.name || "";
      return showAuth("token");
    } catch (err) { history.replaceState(null, "", "/"); return showAuth(st.needs_setup ? "setup" : "login", err.message); }
  }
  if (q.has("bye")) history.replaceState(null, "", "/");
  if (st.needs_setup) return showAuth("setup");
  if (!st.authenticated) return showAuth("login", q.has("bye") ? "Tu es déconnecté(e)." : "", "ok-box");
  startApp(st.user);
})();
