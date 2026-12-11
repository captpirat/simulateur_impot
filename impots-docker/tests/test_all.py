import os
import tempfile

os.environ["DB_PATH"] = os.path.join(tempfile.mkdtemp(), "t.db")

from app import db, engine, pas, updater  # noqa: E402
from app.defaults import DEFAULTS  # noqa: E402

P = DEFAULTS[2025]


def test_cas_type_officiel():
    r = engine.calculer({"situation": "couple", "enfants": 2, "autres": 45000}, P)
    assert r["parts"] == 3
    assert round(r["decote"], 2) == 975.29
    assert r["impot_net"] == 147


def test_salaires_et_foncier():
    r = engine.calculer({"situation": "couple", "salaire1": 42000, "salaire2": 31000, "loyers": 9000}, P)
    assert r["rni"] == 72000
    assert r["impot_net"] == 7808
    assert round(r["ps_total"], 1) == 1083.6


def test_plafonnement_qf():
    r = engine.calculer({"situation": "couple", "enfants": 3, "salaire1": 120000, "salaire2": 90000}, P)
    assert r["plafonnement_actif"]
    assert r["impot_brut"] == r["impot_base"] - r["plafond_avantage"]


def test_deficit_foncier_et_abattement():
    r = engine.calculer({"situation": "seul", "salaire1": 3000, "foncier_regime": "reel",
                         "loyers": 5000, "charges": 20000}, P)
    assert r["abattement1"] == 509
    assert r["foncier"] == -10700 and r["deficit_reporte"] == 4300


def test_recouvrement():
    r = engine.calculer({"situation": "seul", "salaire1": 19400}, P)
    assert 0 < r["impot_net"] < 61 and r["impot_du"] == 0


def test_taux_neutre():
    g = DEFAULTS[2026]["pas_grille_metropole"]
    assert engine.taux_neutre(2500, g) == 0.053
    assert engine.taux_neutre(60000, g) == 0.43
    assert g[-2][0] == 55558
    assert engine.taux_neutre(1000, g) == 0.0


def test_openfisca_parse():
    doc = {"brackets": [
        {"threshold": {"2024-01-01": {"value": 0}}, "rate": {"2024-01-01": {"value": 0}}},
        {"threshold": {"2024-01-01": {"value": 11497}, "2025-01-01": {"value": 11600}}, "rate": {"2020-01-01": {"value": 0.11}}},
        {"threshold": {"2024-01-01": {"value": 29315}, "2025-01-01": {"value": 29579}}, "rate": {"2014-01-01": {"value": 0.3}}},
        {"threshold": {"2024-01-01": {"value": 83823}, "2025-01-01": {"value": 84577}}, "rate": {"2014-01-01": {"value": 0.41}}},
        {"threshold": {"2013-01-01": {"value": 151200}, "2014-01-01": {"value": None}}, "rate": {"2012-01-01": {"value": 0.45}}},
    ]}
    v, src, latest = updater.parse_openfisca(doc, "2025-01-01", True)
    assert v == [[0, 0], [11600, 0.11], [29579, 0.3], [84577, 0.41]] and src == "2025-01-01"
    v24, _, _ = updater.parse_openfisca(doc, "2024-01-01", True)
    assert v24[1] == [11497, 0.11]
    v26, _, latest = updater.parse_openfisca(doc, "2026-01-01", True)
    assert v26 == v and latest < "2026-01-01"  # => provisoire


def _bofip_html():
    g = DEFAULTS[2026]["pas_grille_metropole"]
    rows, lo = [], None
    for b, t in g:
        tx = f"{t * 100:.1f}".replace(".", ",").replace(",0", "") + " %"
        if lo is None:
            lab = f"Inférieure à {b:,} €".replace(",", " ")
        elif b is None:
            lab = f"Supérieure ou égale à {lo:,} €".replace(",", " ")
        else:
            lab = f"Supérieure ou égale à {lo:,} € et inférieure à {b:,} €".replace(",", " ")
        rows.append(f"<tr><td><p>{lab}</p></td><td><p>{tx}</p></td></tr>")
        lo = b
    body = "".join(rows)
    guy = body.replace("43 %", "43 %")
    return (f"<html><body><h2>I. Grille applicable en métropole</h2>"
            f"<p>Grille des taux par défaut applicables aux contribuables domiciliés en métropole et hors de France à compter du 1er mai 2026</p>"
            f"<table><tr><th>Base mensuelle de prélèvement</th><th>Taux proportionnel</th></tr>{body}</table>"
            f"<p>Grille applicable en Guadeloupe, à La Réunion et en Martinique à compter du 1er mai 2026</p>"
            f"<table>{guy}</table></body></html>")


def test_bofip_extract():
    g, eff = updater.extract_pas_grille(_bofip_html())
    assert eff == "2026-05-01"
    assert g == [[None if b is None else float(b), t] for b, t in DEFAULTS[2026]["pas_grille_metropole"]]


def test_payslip_text():
    txt = """BULLETIN DE PAIE
Période du 01/10/2026 au 31/10/2026
Net à payer avant impôt sur le revenu 2 812,45
Impôt sur le revenu prélevé à la source 3 245,67 7,50 % 243,43
Net imposable 3 245,67 32 101,20
Cumul net imposable 32 101,20"""
    r = pas.parse_payslip_text(txt)
    assert (r["month"], r["year"]) == (10, 2026)
    assert r["amount"] == 243.43 and r["base"] == 3245.67 and r["rate"] == 0.075
    assert r["net_imposable"] == 3245.67 and r["cumul_net_imposable"] == 32101.20
    assert r["net_avant_impot"] == 2812.45


def test_payslip_without_percent_sign():
    r = pas.parse_payslip_text("Octobre 2026\nPrélèvement à la source 2 600,00 4,40 114,40")
    assert r["month"] == 10 and r["amount"] == 114.40 and r["rate"] == 0.044 and r["base"] == 2600


def test_csv_and_summary():
    db.init()
    uid = db.execute("INSERT INTO users(email,name) VALUES('csv@test.fr','csv')")
    content = "annee;mois;declarant;type;base;montant;taux\n" + "\n".join(
        f"2026;{m};1;retenue;3000,00;210,00;7,0" for m in range(1, 11))
    ls = pas.parse_csv(content)
    assert len(ls) == 10 and ls[0]["rate"] == 0.07
    for l in ls:
        pas.add_line(l, uid)
    s = pas.summary(2026, {"situation": "seul", "salaire1": 36000}, uid)
    assert s["preleve"] == 2100 and s["dernier_mois"] == 10
    assert s["projete_fin_annee"] == 2520
    assert abs(s["solde_estime"] - (s["impot_attendu"] - 2520)) < 0.01


def test_update_openfisca_real_files(monkeypatch):
    """Updater sur une copie des vrais fichiers OpenFisca (nov. 2026)."""
    import httpx
    from pathlib import Path

    from app import params

    root = Path(__file__).parent / "fixtures" / "openfisca"

    def handler(req):
        rel = req.url.path.split("/parameters/", 1)[1]
        return httpx.Response(200, text=(root / rel).read_text(encoding="utf-8"))

    db.init()
    monkeypatch.setattr(updater, "OPENFISCA_BASE", "https://of.test/parameters/")
    with httpx.Client(transport=httpx.MockTransport(handler)) as c:
        updater.update_openfisca(c)
    v25, m25 = params.resolve(2025)
    assert v25["bareme"][1] == [11600, 0.11] and v25["decote_constante_couple"] == 1483
    assert v25["plafond_qf_demi_part"] == 1807 and v25["abat10_max"] == 14555
    assert m25["abat10_max"]["source"] == "OpenFisca-France" and not m25["bareme"]["provisional"]
    v24, _ = params.resolve(2024)
    assert v24["bareme"][1] == [11497, 0.11] and v24["abat10_min"] == 504
    _, m26 = params.resolve(2026)
    assert m26["bareme"]["provisional"] and m26["decote_constante_celib"]["provisional"]


def test_deficit_part_interets_non_imputable_sur_revenu_global():
    # loyers 6 000, intérêts 8 000, autres charges 3 000 -> déficit 5 000
    # dont 2 000 dus aux intérêts (report foncier uniquement), 3 000 imputables
    r = engine.calculer({"situation": "seul", "salaire1": 40000, "foncier_regime": "reel",
                         "loyers": 6000, "charges": 11000, "interets": 8000}, P)
    assert r["foncier"] == -3000 and r["deficit_interets"] == 2000 and r["deficit_reporte"] == 2000
    # sans intérêts précisés : ancien comportement (tout imputable)
    r2 = engine.calculer({"situation": "seul", "salaire1": 40000, "foncier_regime": "reel",
                          "loyers": 6000, "charges": 11000}, P)
    assert r2["foncier"] == -5000


def test_deficits_anterieurs():
    r = engine.calculer({"situation": "seul", "salaire1": 30000, "foncier_regime": "reel",
                         "loyers": 10000, "charges": 4000, "deficits_anterieurs": 2500}, P)
    assert r["foncier"] == 3500 and round(r["ps_foncier"], 2) == round(0.172 * 3500, 2)


def test_tmi_avec_plafonnement_du_quotient_familial():
    # couple + 2 enfants, 73 208 € : quotient plafonné -> chaque euro de plus est taxé à 30 %, pas 11 %
    r = engine.calculer({"situation": "couple", "enfants": 2, "autres": 73208}, P)
    r2 = engine.calculer({"situation": "couple", "enfants": 2, "autres": 74208}, P)
    assert r["plafonnement_actif"] and r["tmi"] == 0.30
    assert round(r2["impot_brut"] - r["impot_brut"]) == 300


def test_per_deduit_du_revenu_global():
    base = {"situation": "couple", "salaire1": 50000, "salaire2": 40000}
    r0 = engine.calculer(base, P)
    r1 = engine.calculer({**base, "per1": 3000}, P)
    assert r1["rni"] == r0["rni"] - 3000 and r1["deduction_per"] == 3000
    assert round(r0["impot_net"] - r1["impot_net"]) == 900  # TMI 30 %


def test_frais_reels_si_superieurs_a_l_abattement():
    r = engine.calculer({"situation": "seul", "salaire1": 30000, "frais_reels1": 4500}, P)
    assert r["frais_reels_1"] and r["abattement1"] == 4500
    r = engine.calculer({"situation": "seul", "salaire1": 30000, "frais_reels1": 2000}, P)
    assert not r["frais_reels_1"] and r["abattement1"] == 3000


def test_dons_reduction_plafonnee_et_non_remboursable():
    base = {"situation": "seul", "salaire1": 40000}
    r = engine.calculer({**base, "dons": 1000, "dons_aide": 2500}, P)
    # 2 000 € à 75 % + (1 000 + 500 d'excédent) à 66 %
    assert round(r["reduction_dons"]) == 1500 + 990
    petit = engine.calculer({"situation": "seul", "salaire1": 20000, "dons": 5000}, P)
    assert petit["impot_final"] >= 0 and petit["reduction_dons_perdue"] > 0


def test_credits_emploi_domicile_et_garde():
    r = engine.calculer({"situation": "couple", "enfants": 2, "enfants_moins_6": 1, "salaire1": 30000,
                         "emploi_domicile": 20000, "garde_enfants": 5000}, P)
    assert r["credit_emploi"] == 0.5 * 15000      # 12 000 + 2 × 1 500 = 15 000 (plafond max)
    assert r["credit_garde"] == 0.5 * 3500        # 1 enfant de moins de 6 ans
    assert r["impot_final"] == r["impot_du"] - r["credits"]


def test_csg_deductible():
    r = engine.calculer({"situation": "seul", "salaire1": 30000, "loyers": 10000}, P)  # micro : 7 000
    assert round(r["csg_deductible_n1"], 2) == round(0.068 * 7000, 2)
    r2 = engine.calculer({"situation": "seul", "salaire1": 30000, "loyers": 10000, "csg_deductible": 476}, P)
    assert r2["rni"] == r["rni"] - 476
