"""Moteur de calcul : transposition fidèle des formules du simulateur Excel
(onglet « Simulateur »), plus quelques compléments signalés par « [+] »."""
from __future__ import annotations

from typing import Any


def _f(x: Any) -> float:
    try:
        return float(x or 0)
    except (TypeError, ValueError):
        return 0.0


def abattement_10(salaire: float, p: dict) -> float:
    """Abattement forfaitaire de 10 % par déclarant (plancher/plafond)."""
    if salaire <= 0:
        return 0.0
    return min(max(salaire * p["abat10_taux"], p["abat10_min"]), p["abat10_max"], salaire)


def impot_bareme(quotient: float, bareme: list) -> tuple[float, list]:
    """Impôt pour une part + détail tranche par tranche."""
    detail, total = [], 0.0
    for i, (seuil, taux) in enumerate(bareme):
        haut = bareme[i + 1][0] if i + 1 < len(bareme) else None
        base = max(0.0, (quotient if haut is None else min(quotient, haut)) - seuil)
        imp = base * taux
        total += imp
        detail.append({"de": seuil, "a": haut, "taux": taux, "base": base, "impot": imp})
    return total, detail


def tmi(quotient: float, bareme: list) -> float:
    t = bareme[0][1]
    for seuil, taux in bareme:
        if quotient > seuil:
            t = taux
    return t


def parts(situation: str, enfants: int) -> tuple[float, float]:
    base = 2.0 if situation == "couple" else 1.0
    enfants = max(0, int(enfants or 0))
    supp = min(enfants, 2) * 0.5 + max(0, enfants - 2) * 1.0
    return base, supp


def calculer(inp: dict, p: dict) -> dict:
    """inp : situation ('couple'|'seul'), enfants, salaire1, salaire2, autres,
    foncier_regime ('micro'|'reel'), loyers, charges, renov (bool),
    meuble_recettes, meuble_type ('longue'|'tourisme_nc'), credits."""
    situation = inp.get("situation", "couple")
    s1, s2, autres = _f(inp.get("salaire1")), _f(inp.get("salaire2")), _f(inp.get("autres"))
    loyers, charges = _f(inp.get("loyers")), _f(inp.get("charges"))
    meuble = _f(inp.get("meuble_recettes"))
    alertes: list[str] = []

    p_base, p_supp = parts(situation, inp.get("enfants", 0))
    n_parts = p_base + p_supp

    # Salaires après abattement 10 %
    ab1, ab2 = abattement_10(s1, p), abattement_10(s2, p)
    # [+] Frais réels : retenus à la place de l'abattement de 10 % s'ils sont plus élevés
    fr1, fr2 = _f(inp.get("frais_reels1")), _f(inp.get("frais_reels2"))
    frais_reels_1, frais_reels_2 = fr1 > ab1 and s1 > 0, fr2 > ab2 and s2 > 0
    if frais_reels_1:
        ab1 = min(fr1, s1)
    if frais_reels_2:
        ab2 = min(fr2, s2)
    rni_sal = (s1 - ab1) + (s2 - ab2) + autres

    # Foncier (location nue)
    reel = inp.get("foncier_regime") == "reel" or loyers > p["micro_foncier_plafond"]
    if loyers > p["micro_foncier_plafond"] and inp.get("foncier_regime") != "reel":
        alertes.append("Loyers > seuil micro-foncier : régime réel appliqué automatiquement.")
    # [+] « charges » inclut les intérêts d'emprunt ; « interets » en précise la part.
    interets = min(_f(inp.get("interets")), charges) if reel else 0.0
    foncier_avant = (loyers - charges) if reel else loyers * (1 - p["micro_foncier_taux"])
    plafond_def = p["deficit_foncier_plafond_majore"] if inp.get("renov") else p["deficit_foncier_plafond"]
    deficit_interets = 0.0
    if foncier_avant < 0:
        # La part du déficit due aux intérêts (intérêts > loyers) ne s'impute que
        # sur les revenus fonciers des 10 années suivantes (art. 156-I-3° CGI).
        deficit = -foncier_avant
        deficit_interets = min(deficit, max(0.0, interets - loyers))
        imputable = min(deficit - deficit_interets, plafond_def)
        foncier = -imputable
        deficit_reporte = deficit - imputable
    else:
        foncier = foncier_avant
        deficit_reporte = 0.0
    # [+] Déficits fonciers antérieurs reportés : imputables sur le revenu foncier positif
    def_ant = _f(inp.get("deficits_anterieurs"))
    deficit_ant_impute = min(def_ant, foncier) if foncier > 0 else 0.0
    foncier -= deficit_ant_impute

    # Meublé (micro-BIC)
    if inp.get("meuble_type", "longue") == "longue":
        bic = meuble * (1 - p["lmnp_longue_duree_taux"])
        if meuble > p["lmnp_longue_duree_plafond"]:
            alertes.append("[+] Recettes meublées > seuil micro-BIC : le régime réel serait obligatoire.")
    else:
        bic = meuble * (1 - p["lmnp_tourisme_nc_taux"])
        if meuble > p["lmnp_tourisme_nc_plafond"]:
            alertes.append("[+] Recettes meublé de tourisme non classé > seuil micro-BIC.")

    revenu_global = rni_sal + foncier + bic
    # [+] Charges déductibles du revenu global : PER (6NS/6NT), CSG déductible (6DE)
    per = _f(inp.get("per1")) + _f(inp.get("per2"))
    csg_ded = _f(inp.get("csg_deductible"))
    deductions = min(per + csg_ded, max(0.0, revenu_global))
    rni = max(0.0, revenu_global - deductions)
    qf = rni / n_parts
    imp_1part, detail = impot_bareme(qf, p["bareme"])
    brut_qf = imp_1part * n_parts

    # Plafonnement du quotient familial
    imp_base_1p, _ = impot_bareme(rni / p_base, p["bareme"])
    imp_base = imp_base_1p * p_base
    avantage = imp_base - brut_qf
    plafond_av = p_supp * 2 * p["plafond_qf_demi_part"]
    brut = max(brut_qf, imp_base - plafond_av)
    plafonnement_actif = brut > brut_qf + 0.005

    # Décote
    cst = p["decote_constante_couple"] if situation == "couple" else p["decote_constante_celib"]
    seuil_decote = cst / p["decote_taux"]
    decote = 0.0
    if brut > 0 and brut < seuil_decote:
        decote = max(0.0, cst - p["decote_taux"] * brut)
    impot_net = round(max(0.0, brut - decote))

    # [+] Seuil de mise en recouvrement (art. 1657 CGI)
    non_recouvre = 0 < impot_net < p.get("recouvrement_min", 61)
    impot_du = 0 if non_recouvre else impot_net
    if non_recouvre:
        alertes.append(f"[+] Impôt < {p.get('recouvrement_min', 61)} € : non mis en recouvrement.")

    # [+] Réductions d'impôt (dons) : ne peuvent pas rendre l'impôt négatif
    dons_aide = _f(inp.get("dons_aide"))
    base_aide = min(dons_aide, p.get("dons_aide_plafond", 2000))
    base_dons = min(_f(inp.get("dons")) + (dons_aide - base_aide), p.get("dons_plafond_rni", 0.2) * rni)
    reduction_dons_brute = base_aide * p.get("dons_aide_taux", 0.75) + base_dons * p.get("dons_taux", 0.66)
    reduction_dons = min(reduction_dons_brute, impot_du)
    # [+] Crédits d'impôt (remboursables)
    nb_enfants = max(0, int(_f(inp.get("enfants"))))
    plaf_emploi = min(p.get("emploi_domicile_plafond", 12000) + p.get("emploi_domicile_majoration", 1500) * nb_enfants,
                      p.get("emploi_domicile_plafond_max", 15000))
    credit_emploi = p.get("emploi_domicile_taux", 0.5) * min(_f(inp.get("emploi_domicile")), plaf_emploi)
    nb_moins_6 = min(max(0, int(_f(inp.get("enfants_moins_6")))), nb_enfants)  # enfants à charge de moins de 6 ans
    credit_garde = p.get("garde_taux", 0.5) * min(_f(inp.get("garde_enfants")), p.get("garde_plafond", 3500) * nb_moins_6)
    autres_credits = _f(inp.get("credits"))
    credits = reduction_dons + credit_emploi + credit_garde + autres_credits
    impot_final = impot_du - credits  # [+] négatif = remboursement

    # Prélèvements sociaux
    ps_f = p["ps_foncier"] * max(0.0, foncier_avant - deficit_ant_impute)
    ps_m = p["ps_lmnp"] * max(0.0, bic)
    ps = ps_f + ps_m

    # [+] Taux personnalisé PAS théorique (tous ces revenus entrent dans le champ du PAS)
    base_pas = s1 + s2 + autres + max(0.0, foncier) + bic
    taux_pas = round(impot_net / base_pas, 3) if base_pas > 0 else 0.0

    return {
        "parts_base": p_base, "parts_supp": p_supp, "parts": n_parts,
        "abattement1": ab1, "abattement2": ab2,
        "rni_salaires": rni_sal, "foncier_avant_plafond": foncier_avant,
        "foncier_regime_applique": "reel" if reel else "micro",
        "plafond_deficit": plafond_def, "foncier": foncier, "deficit_reporte": deficit_reporte,
        "deficit_interets": deficit_interets, "deficit_anterieur_impute": deficit_ant_impute,
        "bic": bic, "rni": rni, "quotient": qf, "tranches": detail,
        "impot_1part": imp_1part, "brut_qf": brut_qf, "qf_base": rni / p_base,
        "impot_base": imp_base, "avantage_qf": avantage, "plafond_avantage": plafond_av,
        "plafonnement_actif": plafonnement_actif, "impot_brut": brut,
        "seuil_decote": seuil_decote, "decote": decote, "impot_net": impot_net,
        "non_recouvre": non_recouvre, "impot_du": impot_du, "credits": credits,
        "revenu_global": revenu_global, "deduction_per": min(per, deductions), "deduction_csg": deductions - min(per, deductions),
        "frais_reels_1": frais_reels_1, "frais_reels_2": frais_reels_2,
        "reduction_dons": reduction_dons, "reduction_dons_perdue": reduction_dons_brute - reduction_dons,
        "credit_emploi": credit_emploi, "credit_garde": credit_garde, "autres_credits": autres_credits,
        # [+] CSG déductible l'année suivante (case 6DE) sur les revenus du patrimoine de l'année
        "csg_deductible_n1": p.get("csg_deductible_taux", 0.068) * (max(0.0, foncier_avant - deficit_ant_impute) + max(0.0, bic)),
        "impot_final": impot_final,
        "ps_foncier": ps_f, "ps_lmnp": ps_m, "ps_total": ps, "total": impot_du + ps,
        # Quand le quotient familial est plafonné, l'impôt se calcule sur les parts de base :
        # c'est alors leur tranche qui donne le vrai taux marginal.
        "tmi": tmi(rni / p_base if plafonnement_actif else qf, p["bareme"]),
        "taux_moyen": impot_net / rni if rni else 0.0,
        "taux_global": (impot_du + ps) / rni if rni else 0.0,
        "reste_annuel": rni - (impot_du + ps), "reste_mensuel": (rni - (impot_du + ps)) / 12,
        "base_pas": base_pas, "taux_pas_theorique": taux_pas,
        "alertes": alertes,
    }


def taux_neutre(base_mensuelle: float, grille: list) -> float:
    """Taux par défaut (grille BOFiP) pour une base mensuelle."""
    for borne, taux in grille:
        if borne is None or base_mensuelle < borne:
            return taux
    return grille[-1][1]
