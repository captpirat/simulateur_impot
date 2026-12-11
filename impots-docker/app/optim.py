"""Optimisation fiscale : PER (plafonds, économie par palier) et autres leviers."""
from __future__ import annotations

from . import engine

LEVERS = ("per1", "per2", "dons", "dons_aide", "emploi_domicile", "garde_enfants", "enfants_moins_6",
          "frais_reels1", "frais_reels2", "travaux_supp")


def _f(x) -> float:
    try:
        return float(x or 0)
    except (TypeError, ValueError):
        return 0.0


def per_plafond(revenus_activite: float, p_prec: dict) -> dict:
    """Plafond épargne retraite d'un déclarant pour les versements de l'année :
    10 % des revenus d'activité de l'année précédente (après abattement 10 % ou frais réels),
    au moins 10 % et au plus 10 % de 8 PASS de l'année précédente."""
    pss = p_prec["pass_annuel"]
    net = max(0.0, revenus_activite - engine.abattement_10(revenus_activite, p_prec))
    mini, maxi = p_prec["per_min_pass"] * pss, p_prec["per_max_pass"] * pss
    return {"net_activite": net, "pass": pss, "minimum": mini, "maximum": maxi,
            "plafond": round(min(max(p_prec["per_taux"] * net, mini), maxi))}


def _total(r: dict) -> float:
    return r["impot_final"] + r["ps_total"]


def _apply(prof: dict, lev: dict) -> dict:
    out = {**prof, **{k: _f(lev.get(k)) for k in LEVERS if k != "travaux_supp"}}
    if _f(lev.get("travaux_supp")):
        out["charges"] = _f(prof.get("charges")) + _f(lev["travaux_supp"])
    return out


def per_table(prof: dict, p: dict, plaf1: float, plaf2: float, mutualise: bool, couple: bool) -> dict:
    """Économie d'impôt selon le versement total, réparti au mieux entre les déclarants."""
    total_plaf = plaf1 + (plaf2 if couple else 0)
    base = engine.calculer({**prof, "per1": 0, "per2": 0}, p)

    def split(v):
        if mutualise or not couple:
            return min(v, plaf1 if not couple else total_plaf), 0.0
        a = min(v, plaf1)
        return a, min(v - a, plaf2)

    step = 250 if total_plaf <= 10000 else 500 if total_plaf <= 25000 else 1000
    points, prev, segments = [], None, []
    v = 0.0
    while v <= total_plaf + 0.01:
        a, b = split(v)
        if mutualise and couple:
            a, b = v, 0.0   # la déduction est commune : l'imputation exacte importe peu pour l'impôt
        r = engine.calculer({**prof, "per1": a, "per2": b}, p)
        eco = base["impot_final"] - r["impot_final"]
        points.append({"versement": round(v), "economie": round(eco), "impot": r["impot_final"], "tmi": r["tmi"]})
        if prev is not None:
            taux = (eco - prev["economie"]) / (v - prev["versement"]) if v > prev["versement"] else 0
            t = round(taux, 2)
            if segments and abs(segments[-1]["taux"] - t) < 0.015:
                segments[-1]["jusqu_a"] = round(v)
            else:
                segments.append({"de": prev["versement"], "jusqu_a": round(v), "taux": t})
        prev = points[-1]
        if v >= total_plaf:
            break
        v = min(v + step, total_plaf)
    return {"base_impot": base["impot_final"], "plafond_total": total_plaf, "points": points, "segments": segments}


def analyse(prof: dict, p: dict, p_prec: dict, prof_prec: dict | None, levers: dict, opts: dict) -> dict:
    couple = prof.get("situation") == "couple"
    # Plafonds PER : avis d'impôt si fourni, sinon estimation sur les salaires de N-1 (ou N à défaut)
    src = prof_prec if prof_prec and (_f(prof_prec.get("salaire1")) or _f(prof_prec.get("salaire2"))) else prof
    estim = {"1": per_plafond(_f(src.get("salaire1")), p_prec), "2": per_plafond(_f(src.get("salaire2")), p_prec)}
    plaf = {k: (_f(opts.get(f"per_plafond{k}")) or estim[k]["plafond"]) for k in ("1", "2")}
    if not couple:
        plaf["2"] = 0.0
    mutualise = bool(opts.get("mutualisation")) and couple

    base = engine.calculer(prof, p)
    scen_prof = _apply(prof, levers)
    scen = engine.calculer(scen_prof, p)

    # Gain de chaque levier pris isolément (par rapport à la situation enregistrée)
    detail = []
    groups = {
        "per": ("Versements PER", ("per1", "per2")),
        "dons": ("Dons", ("dons", "dons_aide")),
        "emploi": ("Emploi à domicile", ("emploi_domicile",)),
        "garde": ("Garde d'enfants de moins de 6 ans", ("garde_enfants", "enfants_moins_6")),
        "frais": ("Frais réels", ("frais_reels1", "frais_reels2")),
        "travaux": ("Travaux déductibles supplémentaires", ("travaux_supp",)),
    }
    for key, (label, keys) in groups.items():
        sub = {k: (levers.get(k) if k in keys else prof.get(k)) for k in LEVERS if k != "travaux_supp"}
        if key == "travaux":
            sub["travaux_supp"] = levers.get("travaux_supp")
        r = engine.calculer(_apply(prof, sub), p)
        depense = sum(_f(levers.get(k)) for k in keys if k != "enfants_moins_6") - \
            sum(_f(prof.get(k)) for k in keys if k not in ("enfants_moins_6", "travaux_supp"))
        detail.append({"key": key, "label": label, "gain": round(_total(base) - _total(r)),
                       "gain_ir": round(base["impot_final"] - r["impot_final"]),
                       "gain_ps": round(base["ps_total"] - r["ps_total"]), "depense": round(depense)})

    alertes = []
    for k in ("1", "2"):
        if _f(levers.get(f"per{k}")) > plaf[k] and not mutualise:
            alertes.append(f"Le versement PER du déclarant {k} dépasse son plafond ({plaf[k]:,.0f} €) : "
                           f"l'excédent ne serait pas déductible.".replace(",", " "))
    if mutualise and _f(levers.get("per1")) + _f(levers.get("per2")) > plaf["1"] + plaf["2"]:
        alertes.append("Le total des versements PER dépasse vos plafonds cumulés.")
    if scen["reduction_dons_perdue"] > 0.5:
        alertes.append("Une partie de la réduction pour dons dépasse ton impôt : elle est perdue cette année "
                       "(l'excédent de dons au-delà de 20 % du revenu est reportable 5 ans).")
    if _f(levers.get("travaux_supp")) and scen_prof.get("foncier_regime") != "reel" and _f(scen_prof.get("loyers")) <= p["micro_foncier_plafond"]:
        alertes.append("Les travaux ne sont déductibles qu'au régime réel : passe le foncier au réel dans le simulateur.")

    # Gain du PER une fois les autres leviers appliqués (c'est ce qu'affiche la courbe)
    sans_per = engine.calculer({**scen_prof, "per1": 0, "per2": 0}, p)
    per_verse = _f(levers.get("per1")) + _f(levers.get("per2"))
    autres_depenses = sum(_f(levers.get(k)) - _f(prof.get(k)) for k in ("dons", "dons_aide", "emploi_domicile", "garde_enfants")) \
        + _f(levers.get("travaux_supp"))
    return {
        "per_verse": per_verse, "per_gain": round(_total(sans_per) - _total(scen)),
        "autres_depenses": round(max(0.0, autres_depenses)),
        "base": {k: base[k] for k in ("impot_final", "impot_du", "ps_total", "rni", "tmi", "credits")},
        "scenario": {k: scen[k] for k in ("impot_final", "impot_du", "ps_total", "rni", "tmi", "credits",
                                          "reduction_dons", "credit_emploi", "credit_garde",
                                          "abattement1", "abattement2", "frais_reels_1", "frais_reels_2")},
        "gain_total": round(_total(base) - _total(scen)),
        "detail": detail,
        "per": {"plafonds": plaf, "estimations": estim, "mutualisation": mutualise, "couple": couple,
                "source_revenus": "année précédente" if src is prof_prec else "année en cours (estimation)",
                **per_table({**prof, **{k: scen_prof[k] for k in LEVERS if k not in ("per1", "per2", "travaux_supp")},
                             "charges": scen_prof.get("charges")}, p, plaf["1"], plaf["2"], mutualise, couple)},
        "abattements": {"1": base["abattement1"], "2": base["abattement2"]},
        "alertes": alertes,
    }
