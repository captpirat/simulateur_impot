"""Module immobilier : tableaux d'amortissement, taxe foncière, synthèse."""
import io
from datetime import datetime

import openpyxl

from app import immo

ROWS = immo.generate_schedule(200000, 3.5, 240, "2025-03-05", 25)


def _fr(v):
    return f"{v:,.2f}".replace(",", " ").replace(".", ",")


def test_generateur_mensualite_constante():
    assert round(ROWS[0]["capital"] + ROWS[0]["interets"], 2) == 1159.92  # 200 k€, 3,5 %, 20 ans
    assert ROWS[-1]["crd"] == 0 and ROWS[-1]["date"] == "2045-02-05"
    assert round(sum(r["capital"] for r in ROWS), 2) == 200000


def test_differe():
    r = immo.generate_schedule(100000, 3, 120, "2026-01-10", 0, differe_mois=6)
    assert all(x["capital"] == 0 for x in r[:6]) and r[6]["capital"] > 0 and r[-1]["crd"] == 0


def test_csv_banque():
    lines = ["Tableau d'amortissement", "", "N° échéance;Date d'échéance;Montant échéance;Capital amorti;Intérêts;Assurance;Capital restant dû"]
    lines += [f"{i+1};{r['date'][8:10]}/{r['date'][5:7]}/{r['date'][:4]};{_fr(r['capital']+r['interets']+25)};"
              f"{_fr(r['capital'])};{_fr(r['interets'])};25,00;{_fr(r['crd'])}" for i, r in enumerate(ROWS)]
    lines.append("Total;;;200 000,00;;;")
    res = immo.parse_amortization("pret.csv", "\n".join(lines).encode("latin-1"))
    assert len(res["rows"]) == 240 and not res["warnings"]
    i26 = sum(r["interets"] for r in res["rows"] if r["date"].startswith("2026"))
    assert round(i26, 2) == round(sum(r["interets"] for r in ROWS if r["date"].startswith("2026")), 2)
    assert res["rows"][0]["assurance"] == 25


def test_xlsx_avec_titres_et_vraies_dates():
    wb = openpyxl.Workbook(); ws = wb.active
    ws.append(["BANQUE"]); ws.append([]); ws.append(["Échéance", "Date", "Mensualité", "Dont intérêts",
                                                    "Dont capital", "Dont assurance", "Capital restant dû"])
    for i, r in enumerate(ROWS):
        ws.append([i + 1, datetime.fromisoformat(r["date"]), r["capital"] + r["interets"] + 25,
                   r["interets"], r["capital"], 25, r["crd"]])
    b = io.BytesIO(); wb.save(b)
    res = immo.parse_amortization("t.xlsx", b.getvalue())
    assert len(res["rows"]) == 240 and res["rows"][12]["date"] == "2026-03-05"


def test_pdf_texte():
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas
    pb = io.BytesIO(); c = canvas.Canvas(pb, pagesize=A4); y = 800
    c.drawString(40, y, "Date      Echéance    Intérêts    Capital amorti    Assurance    Capital restant dû"); y -= 16
    for r in ROWS[:40]:
        c.drawString(40, y, f"{r['date'][8:10]}/{r['date'][5:7]}/{r['date'][:4]}   {_fr(r['capital']+r['interets']+25)}"
                             f"   {_fr(r['interets'])}   {_fr(r['capital'])}   25,00   {_fr(r['crd'])}"); y -= 14
    c.save()
    res = immo.parse_amortization("offre.pdf", pb.getvalue())
    assert len(res["rows"]) == 40 and res["rows"][0]["interets"] == 583.33 and res["rows"][0]["capital"] == 576.59


def test_sans_dates_demande_premiere_echeance():
    txt = "Rang;Mensualité;Intérêts;Amortissement;Capital restant\n" + "\n".join(
        f"{i+1};{r['capital']+r['interets']:.2f};{r['interets']:.2f};{r['capital']:.2f};{r['crd']:.2f}" for i, r in enumerate(ROWS[:24]))
    r = immo.parse_amortization("p.csv", txt.encode())
    assert not r["rows"] and r["needs_start_date"]
    r = immo.parse_amortization("p.csv", txt.encode(), "2025-03-05")
    assert len(r["rows"]) == 24 and r["rows"][12]["date"] == "2026-03-05"


def test_fichier_non_reconnu():
    r = immo.parse_amortization("x.csv", b"a;b;c\n1;2;3\n")
    assert not r["rows"] and r["warnings"]


def test_taxe_fonciere_estimation_et_mensualisation():
    p = {**immo.DEFAULT_PROPERTY, "tf_annee": 2025, "tf_montant": 1200, "tf_teom": 150, "tf_revalo_pct": 2}
    tf = immo.taxe_fonciere(p, 2026)
    assert tf["estimee"] and tf["montant"] == 1224 and tf["teom"] == 153 and tf["hors_teom"] == 1071
    assert [m["montant"] for m in tf["mensualites"][:10]] == [120.0] * 10   # 1/10 de la TF 2025
    assert tf["mensualites"][-1] == {"month": 11, "montant": 24.0}           # solde
    tf25 = immo.taxe_fonciere(p, 2025)
    assert not tf25["estimee"] and tf25["montant"] == 1200
    p1 = {**p, "tf_mensualisee": False}
    assert immo.taxe_fonciere(p1, 2026)["mensualites"] == [{"month": 10, "montant": 1224}]
