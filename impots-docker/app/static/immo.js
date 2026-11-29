"use strict";
/* Onglets « Immobilier » et « Budget mensuel ». Utilise les utilitaires d'app.js. */

const IMMO = { data: null, previews: {} };
const num = v => (v === "" || v == null) ? 0 : (parseFloat(String(v).replace(",", ".")) || 0);

async function loadImmo() {
  const d = await api(`/api/immo/${state.year}`);
  IMMO.data = d;
  $("#immoKpis").innerHTML = d.nb ? `
    <div class="kpi hl"><div class="label">Loyers ${state.year}</div><div class="value">${eur(d.loyers)}</div><div class="sub">${d.nb} bien(s)</div></div>
    <div class="kpi"><div class="label">Charges déductibles (réel)</div><div class="value">${eur(d.charges)}</div><div class="sub">dont intérêts et frais d'emprunt ${eur(d.interets)}</div></div>
    <div class="kpi"><div class="label">Résultat foncier réel</div><div class="value ${d.loyers - d.charges < 0 ? "good" : ""}">${eur(d.loyers - d.charges)}</div><div class="sub">micro-foncier : ${eur(d.loyers * (1 - d.micro_taux))}</div></div>
    <div class="kpi"><div class="label">Taxe foncière ${state.year}</div><div class="value">${eur(d.taxe_fonciere)}</div><div class="sub">trésorerie des biens : <b class="${d.tresorerie < 0 ? "bad" : "good"}">${eur(d.tresorerie)}</b></div></div>`
    : `<div class="alert info" style="grid-column:1/-1">Aucun bien pour l'instant. Ajoute ton bien pour détailler les charges, importer ton tableau d'amortissement et suivre la taxe foncière.</div>`;
  $("#props").innerHTML = d.biens.map(renderProp).join("");
}

function field(name, label, value, attrs = "") {
  return `<label>${label} <input name="${name}" type="number" step="0.01" value="${value ?? ""}" ${attrs}></label>`;
}

function renderProp(b) {
  const p = b.bien, y = b.saisie, d = IMMO.data, tf = b.taxe_fonciere, lo = b.pret;
  const better = b.resultat_reel < b.resultat_micro ? "reel" : "micro";
  const lignes = b.charges_lignes.map(l => `<tr><td class="muted">${l.ligne}</td><td>${esc(l.label)}${l.info ? ` <span class="badge">${esc(l.info)}</span>` : ""}</td><td class="num">${eur(l.montant, 2)}</td></tr>`).join("");
  const prets = b.prets.map(l => {
    const cur = l.par_annee.find(x => x.year === state.year) || { interets: 0, assurance: 0, capital: 0 };
    return `<tr><td>${esc(l.name)}<div class="muted">${l.source === "manuel" ? "saisi à la main" : esc(l.filename || "fichier")} · ${l.nb} échéances · ${l.debut ? new Date(l.debut).toLocaleDateString("fr-FR", { month: "short", year: "numeric" }) : ""} → ${l.fin ? new Date(l.fin).toLocaleDateString("fr-FR", { month: "short", year: "numeric" }) : ""}</div></td>
      <td class="num">${eur(cur.interets, 2)}</td><td class="num">${eur(cur.assurance, 2)}</td><td class="num">${eur(cur.capital, 2)}</td>
      <td><button class="del" data-del-loan="${l.id}" title="Supprimer ce prêt">✕</button></td></tr>`;
  }).join("");
  const mens = tf.mensualites.map(x => `${MOIS[x.month - 1]} ${eur(x.montant, 2)}`).join(" · ");
  return `
  <div class="card prop" data-pid="${p.id}">
    <div class="row-between"><h2>🏠 ${esc(p.name)}</h2><button class="del" data-del-prop="${p.id}" data-name="${esc(p.name)}">🗑️ Supprimer le bien</button></div>
    <div class="grid3">
      <form class="form compact" data-form="bien">
        <h3>Le bien</h3>
        <label>Nom <input name="name" value="${esc(p.name)}" maxlength="80"></label>
        <label>Nombre de locaux loués <input name="nb_locaux" type="number" min="0" step="1" value="${p.nb_locaux}"></label>
        <h3>Taxe foncière</h3>
        <div class="inline">
          <label>Année du dernier avis <input name="tf_annee" type="number" step="1" value="${p.tf_annee ?? ""}" placeholder="${state.year - 1}"></label>
          <label>Montant total (€) <input name="tf_montant" type="number" step="1" value="${p.tf_montant || ""}"></label>
        </div>
        <div class="inline">
          <label>dont ordures ménagères (TEOM) € <input name="tf_teom" type="number" step="1" value="${p.tf_teom || ""}"></label>
          <label>Hausse estimée par an (%) <input name="tf_revalo_pct" type="number" step="0.1" value="${p.tf_revalo_pct || 0}"></label>
        </div>
        <label class="check"><input name="tf_mensualisee" type="checkbox" ${p.tf_mensualisee ? "checked" : ""}> Mensualisée (10 prélèvements de janvier à octobre)</label>
        <label class="check"><input name="tf_deductible" type="checkbox" ${p.tf_deductible ? "checked" : ""}> L'inclure dans les charges déductibles (hors TEOM)</label>
        <div class="ok-box">${tf.connue ? `TF ${state.year} ${tf.estimee ? "estimée" : "(avis)"} : <b>${eur(tf.montant)}</b>${tf.teom ? ` dont TEOM ${eur(tf.teom)}` : ""}<br><span class="muted">${mens}</span>` : "Renseigne ton dernier avis de taxe foncière."}</div>
      </form>

      <form class="form compact" data-form="annee">
        <h3>Loyers et charges payés en ${state.year}</h3>
        ${field("loyers", "Loyers encaissés (hors charges) €", y.loyers || "")}
        ${field("copro", "Charges de copropriété payées €", y.copro || "")}
        ${field("copro_recup", "… dont récupérées sur le locataire €", y.copro_recup || "")}
        ${field("travaux", "Travaux (entretien, réparation, amélioration) €", y.travaux || "")}
        ${field("assurance_pno", "Assurance PNO / loyers impayés €", y.assurance_pno || "")}
        ${field("gestion", "Frais de gestion (agence…) €", y.gestion || "")}
        ${field("autres", "Autres charges déductibles €", y.autres || "")}
        ${field("frais_emprunt", "Frais de dossier / garantie / courtage €", y.frais_emprunt || "")}
        ${lo.has_loans ? `<p class="muted">Intérêts et assurance emprunteur : calculés depuis ton tableau d'amortissement.</p>` : `
        ${field("interets_manuel", "Intérêts d'emprunt € (ou importe le tableau →)", y.interets_manuel || "")}
        ${field("assurance_emprunteur_manuel", "Assurance emprunteur €", y.assurance_emprunteur_manuel || "")}`}
        <span class="muted saved"></span>
      </form>

      <div>
        <h3>Prêt(s)</h3>
        ${b.prets.length ? `<div class="scroll"><table class="data"><tr><th>Prêt</th><th class="num">Intérêts ${state.year}</th><th class="num">Assurance</th><th class="num">Capital</th><th></th></tr>${prets}</table></div>` : `<p class="muted">Aucun tableau d'amortissement.</p>`}
        <details ${b.prets.length ? "" : "open"}><summary>➕ Importer un tableau d'amortissement</summary>
          <p class="muted">Excel (.xlsx), CSV ou PDF de ta banque. Il faut au moins une colonne « intérêts » et des dates (ou des numéros d'échéance).</p>
          <label>Nom du prêt <input data-loan-name value="Prêt immobilier"></label>
          <label>Date de la 1re échéance <small class="muted">(seulement si le tableau n'a pas de dates)</small> <input data-premiere type="date"></label>
          <label class="file">📄 Choisir le fichier<input data-loan-file type="file" accept=".xlsx,.xlsm,.csv,.txt,.pdf"></label>
        </details>
        <details><summary>✍️ Saisir le prêt à la main (le tableau est calculé)</summary>
          <form class="form compact" data-form="gen">
            <label>Nom <input name="name" value="Prêt immobilier"></label>
            <div class="inline"><label>Capital emprunté € <input name="capital" type="number" step="100" required></label>
            <label>Taux annuel % <input name="taux" type="number" step="0.01" required></label></div>
            <div class="inline"><label>Durée (mois) <input name="duree_mois" type="number" step="1" value="240" required></label>
            <label>1re échéance <input name="premiere" type="date" required></label></div>
            <div class="inline"><label>Assurance / mois € <input name="assurance_mensuelle" type="number" step="0.01"></label>
            <label>Différé (mois) <input name="differe_mois" type="number" step="1" value="0"></label></div>
            <button type="submit">Calculer le tableau</button>
          </form>
        </details>
        <div data-preview></div>
      </div>
    </div>

    <h3>Synthèse fiscale ${state.year} (déclaration 2044)</h3>
    <div class="grid2b">
      <div class="scroll"><table class="data"><tr><th>Ligne</th><th>Charge</th><th class="num">Montant</th></tr>${lignes}
        <tr><td></td><td><b>Total des charges déductibles</b></td><td class="num"><b>${eur(b.charges, 2)}</b></td></tr></table></div>
      <div>
        <table class="lines">
          <tr><td>Loyers</td><td class="num">${eur(b.loyers)}</td></tr>
          <tr class="${better === "reel" ? "total" : ""}"><td>Résultat au réel</td><td class="num">${eur(b.resultat_reel)}</td></tr>
          <tr class="${better === "micro" ? "total" : ""}"><td>Revenu imposable en micro-foncier (abattement ${pct(d.micro_taux, 0)})</td><td class="num">${eur(b.resultat_micro)}</td></tr>
        </table>
        <div class="alert info">Pour ce bien, le <b>${better === "reel" ? "régime réel" : "micro-foncier"}</b> est le plus avantageux cette année
          (écart de ${eur(Math.abs(b.resultat_micro - b.resultat_reel))} de revenu imposable).
          ${d.loyers > d.micro_plafond ? " Tes loyers dépassent le seuil du micro-foncier : le réel est obligatoire." : ""}
          L'option pour le réel engage pour 3 ans, et le régime s'apprécie sur l'ensemble de tes biens en location nue.</div>
        <h3>Trésorerie ${state.year}</h3>
        <table class="lines">
          <tr><td>Encaissé (loyers + charges et TEOM refacturées)</td><td class="num">${eur(b.tresorerie.entrees)}</td></tr>
          <tr><td>Décaissé (charges, taxe foncière, mensualités)</td><td class="num">− ${eur(b.tresorerie.sorties)}</td></tr>
          <tr class="total"><td>Cash-flow avant impôt</td><td class="num ${b.tresorerie.solde < 0 ? "bad" : "good"}">${eur(b.tresorerie.solde)}</td></tr>
          <tr class="sub"><td>dont capital remboursé (ton épargne)</td><td class="num">${eur(b.tresorerie.capital_rembourse)}</td></tr>
        </table>
      </div>
    </div>
  </div>`;
}

function previewHtml(pid, r) {
  const rows = r.par_annee.map(y => `<tr${y.year === state.year ? ' class="total"' : ""}><td>${y.year}</td><td class="num">${y.echeances}</td><td class="num">${eur(y.interets, 2)}</td><td class="num">${eur(y.assurance, 2)}</td><td class="num">${eur(y.capital, 2)}</td></tr>`).join("");
  return `<div class="ok-box"><b>Aperçu : ${r.rows.length} échéances lues</b>${r.filename ? ` dans ${esc(r.filename)}` : ""}
    ${(r.warnings || []).map(w => `<div class="alert">${esc(w)}</div>`).join("")}
    <div class="scroll" style="max-height:260px"><table class="data"><tr><th>Année</th><th class="num">Échéances</th><th class="num">Intérêts</th><th class="num">Assurance</th><th class="num">Capital</th></tr>${rows}</table></div>
    <div class="actions"><button class="primary" data-save-loan="${pid}">✔ Enregistrer ce prêt</button><button data-cancel-preview="${pid}">Annuler</button></div></div>`;
}

// ---- événements (délégués)
$("#props").addEventListener("change", async e => {
  const card = e.target.closest(".prop"); if (!card) return;
  const pid = card.dataset.pid, form = e.target.closest("form");
  if (form && form.dataset.form === "annee") {
    const body = Object.fromEntries([...form.elements].filter(x => x.name).map(x => [x.name, num(x.value)]));
    await api(`/api/immo/properties/${pid}/year/${state.year}`, { method: "PUT", body });
    await loadImmoKeepFocus();
    const s = $(`.prop[data-pid="${pid}"] form[data-form="annee"] .saved`); if (s) s.textContent = "✔ enregistré";
    return;
  }
  if (form && form.dataset.form === "bien") {
    const f = form.elements;
    await api(`/api/immo/properties/${pid}`, { method: "PUT", body: {
      name: f.name.value, nb_locaux: num(f.nb_locaux.value), tf_annee: num(f.tf_annee.value) || null,
      tf_montant: num(f.tf_montant.value), tf_teom: num(f.tf_teom.value), tf_revalo_pct: num(f.tf_revalo_pct.value),
      tf_mensualisee: f.tf_mensualisee.checked, tf_deductible: f.tf_deductible.checked } });
    loadImmoKeepFocus();
  }
  if (e.target.matches("[data-loan-file]")) {
    const file = e.target.files[0]; if (!file) return;
    const fd = new FormData(); fd.append("file", file);
    const prem = card.querySelector("[data-premiere]").value;
    const out = card.querySelector("[data-preview]");
    out.innerHTML = `<p class="muted">Lecture de ${esc(file.name)}…</p>`;
    try {
      const r = await api(`/api/immo/properties/${pid}/loans/parse${prem ? "?premiere=" + prem : ""}`, { method: "POST", body: fd });
      if (!r.rows.length) { out.innerHTML = r.warnings.map(w => `<div class="alert">${esc(w)}</div>`).join(""); if (r.needs_start_date) card.querySelector("[data-premiere]").focus(); }
      else { IMMO.previews[pid] = { ...r, name: card.querySelector("[data-loan-name]").value, source: "fichier" }; out.innerHTML = previewHtml(pid, r); }
    } catch (err) { out.innerHTML = `<div class="alert">${esc(err.message)}</div>`; }
    e.target.value = "";
  }
});
$("#props").addEventListener("submit", async e => {
  const form = e.target; if (form.dataset.form !== "gen") return;
  e.preventDefault();
  const card = form.closest(".prop"), pid = card.dataset.pid, f = form.elements;
  const out = card.querySelector("[data-preview]");
  try {
    const r = await api(`/api/immo/properties/${pid}/loans/generate`, { method: "POST", body: {
      capital: num(f.capital.value), taux: num(f.taux.value), duree_mois: num(f.duree_mois.value), premiere: f.premiere.value,
      assurance_mensuelle: num(f.assurance_mensuelle.value), differe_mois: num(f.differe_mois.value) } });
    IMMO.previews[pid] = { ...r, name: f.name.value, source: "manuel" }; out.innerHTML = previewHtml(pid, r);
  } catch (err) { out.innerHTML = `<div class="alert">${esc(err.message)}</div>`; }
});
$("#props").addEventListener("click", async e => {
  const t = e.target;
  try {
    if (t.dataset.saveLoan) {
      const pid = t.dataset.saveLoan, pv = IMMO.previews[pid];
      await api(`/api/immo/properties/${pid}/loans`, { method: "POST", body: { name: pv.name, source: pv.source, filename: pv.filename, rows: pv.rows } });
      delete IMMO.previews[pid]; loadImmo();
    } else if (t.dataset.cancelPreview) {
      delete IMMO.previews[t.dataset.cancelPreview]; t.closest("[data-preview]").innerHTML = "";
    } else if (t.dataset.delLoan) {
      if (!confirm("Supprimer ce prêt et son tableau d'amortissement ?")) return;
      await api(`/api/immo/loans/${t.dataset.delLoan}`, { method: "DELETE" }); loadImmo();
    } else if (t.dataset.delProp) {
      if (!confirm(`Supprimer « ${t.dataset.name} », ses prêts et toutes ses données ? C'est définitif.`)) return;
      await api(`/api/immo/properties/${t.dataset.delProp}`, { method: "DELETE" }); loadImmo();
    }
  } catch (err) { alert(err.message); }
});
$("#addProp").addEventListener("click", async () => {
  await api("/api/immo/properties", { method: "POST", body: { name: `Bien ${(IMMO.data?.nb || 0) + 1}`, tf_annee: state.year - 1 } });
  loadImmo();
});
// recharge la synthèse sans perdre la saisie en cours
async function loadImmoKeepFocus() {
  const a = document.activeElement, card = a?.closest?.(".prop"), name = a?.name;
  const pid = card?.dataset.pid, form = a?.closest?.("form")?.dataset.form;
  const previews = {}; $$("#props [data-preview]").forEach(p => previews[p.closest(".prop").dataset.pid] = p.innerHTML);
  await loadImmo();
  Object.entries(previews).forEach(([id, html]) => { const el = $(`.prop[data-pid="${id}"] [data-preview]`); if (el) el.innerHTML = html; });
  if (pid && name) { const el = $(`.prop[data-pid="${pid}"] form[data-form="${form}"] [name="${name}"]`); if (el) { el.focus(); if (el.setSelectionRange && el.type === "text") el.setSelectionRange(el.value.length, el.value.length); } }
}

// ------------------------------------------------------------ budget mensuel
async function loadBudget() {
  const d = await api(`/api/budget/${state.year}`);
  const t = d.totaux, i = d.impot;
  $("#budKpis").innerHTML = `
    <div class="kpi hl"><div class="label">Fiscalité ${state.year} (impôt + PS + TF)</div><div class="value">${eur(t.total_fiscal)}</div><div class="sub">soit ${eur(t.total_fiscal / 12)} / mois en moyenne</div></div>
    <div class="kpi"><div class="label">Impôt sur le revenu estimé</div><div class="value">${eur(i.total)}</div><div class="sub">dont part due aux revenus fonciers ${eur(i.foncier)}</div></div>
    <div class="kpi"><div class="label">Prélèvements sociaux fonciers</div><div class="value">${eur(i.ps_foncier)}</div><div class="sub">acomptes fonciers : ${eur(i.acompte_annuel / 12)} / mois</div></div>
    <div class="kpi"><div class="label">Taxe foncière</div><div class="value">${eur(t.taxe_fonciere)}</div><div class="sub">${d.solde_septembre != null ? `solde IR sept. ${state.year + 1} : ${d.solde_septembre > 0 ? "à payer " : "remboursé "}${eur(Math.abs(d.solde_septembre))}` : "&nbsp;"}</div></div>`;
  const al = [];
  if (!d.foncier_auto && d.biens.length) al.push("Le simulateur n'utilise pas encore tes biens : coche « Utiliser mes biens » dans le Simulateur puis enregistre ta situation.");
  if (!d.biens.length) al.push("Aucun bien saisi : la taxe foncière et les prêts n'apparaissent pas.");
  if (i.foncier < 0) al.push(`Ton déficit foncier réduit ton impôt d'environ ${eur(-i.foncier)}. Ta retenue sur salaire ne le prend pas en compte : tu seras remboursé en septembre ${state.year + 1}, sauf si tu baisses ton taux dans « Gérer mon prélèvement à la source ».`);
  $("#budAlerts").innerHTML = al.map(a => `<div class="alert">${esc(a)}</div>`).join("");
  const check = ok => ok ? ' <span title="montant réel saisi">✔</span>' : "";
  $("#budTable").innerHTML = `<tr><th>Mois</th><th class="num">Retenue salaires</th><th class="num">Acomptes fonciers</th><th class="num">Taxe foncière</th><th class="num">Total fiscal</th><th class="num">Mensualités prêt</th><th class="num">Loyers</th></tr>` +
    d.mois.map(m => `<tr><td>${MOIS[m.month - 1]}</td><td class="num">${eur(m.retenue)}${check(m.retenue_reelle)}</td><td class="num">${eur(m.acompte)}${check(m.acompte_reel)}</td>
      <td class="num">${m.taxe_fonciere ? eur(m.taxe_fonciere) : "–"}</td><td class="num"><b>${eur(m.total_fiscal)}</b></td>
      <td class="num">${m.pret ? eur(m.pret) : "–"}</td><td class="num">${m.loyers ? eur(m.loyers) : "–"}</td></tr>`).join("") +
    `<tr class="total"><td><b>Total</b></td><td class="num"><b>${eur(t.retenue)}</b></td><td class="num"><b>${eur(t.acompte)}</b></td><td class="num"><b>${eur(t.taxe_fonciere)}</b></td><td class="num"><b>${eur(t.total_fiscal)}</b></td><td class="num"><b>${eur(t.pret)}</b></td><td class="num"><b>${eur(t.loyers)}</b></td></tr>`;
  $("#budBiens").innerHTML = d.biens.length ? `<div class="card"><h2>Par bien</h2><div class="scroll"><table class="data"><tr><th>Bien</th><th class="num">Loyers</th><th class="num">Taxe foncière</th><th class="num">Cash-flow avant impôt</th><th class="num">Capital remboursé</th></tr>` +
    d.biens.map(b => `<tr><td>${esc(b.name)}</td><td class="num">${eur(b.loyers)}</td><td class="num">${eur(b.taxe_fonciere.montant)}${b.taxe_fonciere.estimee ? " <span class='muted'>(est.)</span>" : ""}</td><td class="num ${b.tresorerie.solde < 0 ? "bad" : "good"}">${eur(b.tresorerie.solde)}</td><td class="num">${eur(b.tresorerie.capital_rembourse)}</td></tr>`).join("") + `</table></div></div>` : "";
}
