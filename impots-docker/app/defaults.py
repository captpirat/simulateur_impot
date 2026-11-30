"""Paramètres fiscaux embarqués (valeurs de secours, utilisées hors ligne).

Clé = année des REVENUS (ex. 2025 = revenus 2025, déclarés au printemps 2026).
Ces valeurs reprennent l'onglet « Paramètres 2026 » du simulateur Excel d'origine.
Elles sont remplacées automatiquement par les valeurs officielles récupérées
par l'updater (OpenFisca-France pour l'IR, BOFiP pour la grille du taux neutre).
"""

# Grille du taux neutre (taux par défaut) du prélèvement à la source, métropole.
# Format : liste de [borne_haute_mensuelle (None = au-delà), taux].
# Grille 2025 (LF 2025) ; la grille applicable au 1er mai 2026 est la grille 2025
# revalorisée de 0,9 % (LF 2026 art. 4). Recoupée : 43 % au-delà de 55 558 €,
# 5,3 % pour 2 500 €. L'updater la remplace par la version publiée au BOFiP
# (BOI-BAREME-000037) dès qu'il y a accès.
_GRILLE_2025 = [
    [1620, 0.0], [1683, 0.005], [1791, 0.013], [1911, 0.021], [2042, 0.029],
    [2151, 0.035], [2294, 0.041], [2714, 0.053], [3107, 0.075], [3539, 0.099],
    [3983, 0.119], [4648, 0.138], [5574, 0.158], [6974, 0.179], [8711, 0.20],
    [12091, 0.24], [16376, 0.28], [25706, 0.33], [55062, 0.38], [None, 0.43],
]
_GRILLE_2026 = [[None if b is None else round(b * 1.009), t] for b, t in _GRILLE_2025]

BASE_2025 = {
    # Barème progressif par part : [seuil d'entrée, taux]
    "bareme": [[0, 0.0], [11600, 0.11], [29579, 0.30], [84577, 0.41], [181917, 0.45]],
    # Décote = constante - taux x impôt brut ; seuil d'application = constante / taux
    "decote_constante_celib": 897,
    "decote_constante_couple": 1483,
    "decote_taux": 0.4525,
    "plafond_qf_demi_part": 1807,
    "abat10_taux": 0.10,
    "abat10_min": 509,
    "abat10_max": 14555,
    "micro_foncier_plafond": 15000,
    "micro_foncier_taux": 0.30,
    "deficit_foncier_plafond": 10700,
    "deficit_foncier_plafond_majore": 21400,
    "ps_foncier": 0.172,
    "ps_lmnp": 0.186,
    "lmnp_longue_duree_plafond": 77700,
    "lmnp_longue_duree_taux": 0.50,
    "lmnp_tourisme_nc_plafond": 15000,
    "lmnp_tourisme_nc_taux": 0.30,
    "recouvrement_min": 61,
    "pas_grille_metropole": _GRILLE_2025,
    "pas_grille_date": "2025-05-01",
    # Hausse annuelle supposée du barème pour les années dont la loi de finances
    # n'est pas encore connue (réglable par chaque compte).
    "indexation_provisoire_pct": 0.0,
}

# Année de revenus du barème embarqué ci-dessus
BAREME_YEAR = 2025
# Paramètres revalorisés chaque année avec le barème
INDEXED = ("decote_constante_celib", "decote_constante_couple", "plafond_qf_demi_part",
           "abat10_min", "abat10_max")

DEFAULTS = {
    2025: dict(BASE_2025),
    # Revenus 2026 : barème de la LF 2027 pas encore connu -> valeurs 2025
    # (provisoires), grille PAS 2026 connue (applicable depuis le 01/05/2026).
    2026: {**BASE_2025, "pas_grille_metropole": _GRILLE_2026,
           "pas_grille_date": "2026-05-01"},
}

LABELS = {
    "bareme": "Barème progressif (par part)",
    "decote_constante_celib": "Décote – constante célibataire (€)",
    "decote_constante_couple": "Décote – constante couple (€)",
    "decote_taux": "Décote – taux",
    "plafond_qf_demi_part": "Plafond de l'avantage QF par demi-part (€)",
    "abat10_taux": "Abattement salaires – taux",
    "abat10_min": "Abattement salaires – minimum par déclarant (€)",
    "abat10_max": "Abattement salaires – maximum par déclarant (€)",
    "micro_foncier_plafond": "Micro-foncier – seuil de loyers (€)",
    "micro_foncier_taux": "Micro-foncier – abattement",
    "deficit_foncier_plafond": "Déficit foncier imputable (€)",
    "deficit_foncier_plafond_majore": "Déficit foncier majoré – rénov. énergétique (€)",
    "ps_foncier": "Prélèvements sociaux – foncier",
    "ps_lmnp": "Prélèvements sociaux – LMNP",
    "lmnp_longue_duree_plafond": "Micro-BIC longue durée / classé – seuil (€)",
    "lmnp_longue_duree_taux": "Micro-BIC longue durée / classé – abattement",
    "lmnp_tourisme_nc_plafond": "Micro-BIC tourisme non classé – seuil (€)",
    "lmnp_tourisme_nc_taux": "Micro-BIC tourisme non classé – abattement",
    "recouvrement_min": "Seuil de mise en recouvrement (€)",
    "pas_grille_metropole": "Grille du taux neutre PAS (métropole)",
    "pas_grille_date": "Grille PAS applicable depuis",
    "indexation_provisoire_pct": "Indexation estimée du barème provisoire (%/an)",
}
