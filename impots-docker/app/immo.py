"""Biens immobiliers (location nue) : prêts et tableaux d'amortissement,
charges déductibles détaillées (modèle 2044), taxe foncière, synthèse annuelle."""
from __future__ import annotations

import calendar
import csv
import io
import json
import re
from datetime import date, datetime, timedelta

from fastapi import HTTPException

from . import db

# ---------------------------------------------------------------- charges (2044)
# clé -> (libellé, ligne 2044)
CHARGES = {
    "gestion": ("Frais d'administration et de gestion (agence, syndic hors charges…)", "221"),
    "assurance_pno": ("Assurance propriétaire non occupant (PNO), loyers impayés", "223"),
    "travaux": ("Travaux de réparation, d'entretien et d'amélioration", "224"),
    "copro": ("Charges de copropriété payées (provisions)", "229"),
    "copro_recup": ("dont part récupérable sur le locataire (à déduire)", "229"),
    "autres": ("Autres charges déductibles", "—"),
    "frais_emprunt": ("Frais de dossier, de garantie, de courtage (année du prêt)", "250"),
    "interets_manuel": ("Intérêts d'emprunt saisis à la main (si pas de tableau)", "250"),
    "assurance_emprunteur_manuel": ("Assurance emprunteur saisie à la main (si pas de tableau)", "250"),
}
FORFAIT_GESTION = 20  # € par local, ligne 222

DEFAULT_PROPERTY = {
    "name": "Mon bien", "adresse": "", "nb_locaux": 1,
    # Taxe foncière de référence (dernier avis reçu)
    "tf_annee": None, "tf_montant": 0.0, "tf_teom": 0.0,
    "tf_revalo_pct": 0.0,          # hausse estimée d'une année sur l'autre
    "tf_mensualisee": True,
    "tf_deductible": True,         # TF (hors TEOM) déductible au réel, ligne 227
}
DEFAULT_YEAR = {"loyers": 0.0, **{k: 0.0 for k in CHARGES}}


def _f(x) -> float:
    if x is None or x == "":
        return 0.0
    if isinstance(x, (int, float)):
        return float(x)
    s = re.sub(r"[\s  €]", "", str(x))
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return 0.0


# ---------------------------------------------------------------- stockage
def _own(prop_id: int, user_id: int) -> dict:
    r = db.rows("SELECT * FROM properties WHERE id=? AND user_id=?", (prop_id, user_id))
    if not r:
        raise HTTPException(404, "Bien introuvable.")
    p = r[0]
    return {**DEFAULT_PROPERTY, **json.loads(p["data"] or "{}"), "id": p["id"]}


def list_properties(user_id: int) -> list[dict]:
    return [{**DEFAULT_PROPERTY, **json.loads(r["data"] or "{}"), "id": r["id"]}
            for r in db.rows("SELECT * FROM properties WHERE user_id=? ORDER BY id", (user_id,))]


def _clean_prop(body: dict) -> dict:
    out = {}
    for k, d in DEFAULT_PROPERTY.items():
        if k not in body:
            continue
        v = body[k]
        if isinstance(d, bool):
            out[k] = bool(v)
        elif isinstance(d, str):
            out[k] = str(v or "")[:120]
        elif k in ("nb_locaux",):
            out[k] = max(0, int(_f(v)))
        elif k == "tf_annee":
            out[k] = int(_f(v)) or None
        else:
            out[k] = _f(v)
    return out


def save_property(user_id: int, body: dict, prop_id: int | None = None) -> dict:
    if prop_id:
        cur = _own(prop_id, user_id)
        data = {**{k: cur[k] for k in DEFAULT_PROPERTY}, **_clean_prop(body)}
        db.execute("UPDATE properties SET data=? WHERE id=? AND user_id=?", (json.dumps(data), prop_id, user_id))
        return _own(prop_id, user_id)
    data = {**DEFAULT_PROPERTY, **_clean_prop(body)}
    pid = db.execute("INSERT INTO properties(user_id,data,created_at) VALUES(?,?,?)",
                     (user_id, json.dumps(data), db.now()))
    return _own(pid, user_id)


def delete_property(user_id: int, prop_id: int):
    _own(prop_id, user_id)
    db.execute("DELETE FROM properties WHERE id=? AND user_id=?", (prop_id, user_id))


def get_year(prop_id: int, year: int, user_id: int) -> dict:
    _own(prop_id, user_id)
    r = db.rows("SELECT data FROM property_years WHERE property_id=? AND year=?", (prop_id, year))
    return {**DEFAULT_YEAR, **(json.loads(r[0]["data"]) if r else {})}


def save_year(prop_id: int, year: int, user_id: int, body: dict) -> dict:
    _own(prop_id, user_id)
    data = {k: max(0.0, _f(body.get(k))) for k in DEFAULT_YEAR}
    db.execute("INSERT OR REPLACE INTO property_years(property_id,user_id,year,data) VALUES(?,?,?,?)",
               (prop_id, user_id, year, json.dumps(data)))
    return get_year(prop_id, year, user_id)


# ---------------------------------------------------------------- prêts
def list_loans(prop_id: int, user_id: int) -> list[dict]:
    _own(prop_id, user_id)
    out = []
    for l in db.rows("SELECT * FROM loans WHERE property_id=? AND user_id=? ORDER BY id", (prop_id, user_id)):
        rows = db.rows("SELECT date, capital, interets, assurance, crd FROM loan_rows WHERE loan_id=? ORDER BY date",
                       (l["id"],))
        years: dict[int, dict] = {}
        for r in rows:
            y = years.setdefault(int(r["date"][:4]), {"year": int(r["date"][:4]), "capital": 0.0,
                                                      "interets": 0.0, "assurance": 0.0, "echeances": 0})
            y["capital"] += r["capital"]; y["interets"] += r["interets"]; y["assurance"] += r["assurance"]
            y["echeances"] += 1
        out.append({"id": l["id"], "name": l["name"], "source": l["source"], "filename": l["filename"],
                    "created_at": l["created_at"], "nb": len(rows),
                    "debut": rows[0]["date"] if rows else None, "fin": rows[-1]["date"] if rows else None,
                    "par_annee": [years[k] for k in sorted(years)]})
    return out


def save_loan(prop_id: int, user_id: int, name: str, source: str, filename: str, rows: list[dict]) -> int:
    _own(prop_id, user_id)
    if not rows:
        raise HTTPException(400, "Tableau vide.")
    lid = db.execute("INSERT INTO loans(property_id,user_id,name,source,filename,created_at) VALUES(?,?,?,?,?,?)",
                     (prop_id, user_id, (name or "Prêt")[:80], source, (filename or "")[:120], db.now()))
    with db.conn() as c:
        c.executemany("INSERT INTO loan_rows(loan_id,date,capital,interets,assurance,crd) VALUES(?,?,?,?,?,?)",
                      [(lid, r["date"], r["capital"], r["interets"], r["assurance"], r.get("crd")) for r in rows])
    return lid


def delete_loan(loan_id: int, user_id: int):
    if not db.execute_count("DELETE FROM loans WHERE id=? AND user_id=?", (loan_id, user_id)):
        raise HTTPException(404, "Prêt introuvable.")


def loans_year(prop_id: int, user_id: int, year: int) -> dict:
    r = db.rows("SELECT COALESCE(SUM(lr.capital),0) capital, COALESCE(SUM(lr.interets),0) interets, "
                "COALESCE(SUM(lr.assurance),0) assurance, COUNT(lr.date) n FROM loan_rows lr "
                "JOIN loans l ON l.id = lr.loan_id WHERE l.property_id=? AND l.user_id=? AND substr(lr.date,1,4)=?",
                (prop_id, user_id, str(year)))[0]
    monthly: dict[int, float] = {}
    for x in db.rows("SELECT lr.date, lr.capital+lr.interets+lr.assurance t FROM loan_rows lr JOIN loans l "
                     "ON l.id=lr.loan_id WHERE l.property_id=? AND l.user_id=? AND substr(lr.date,1,4)=?",
                     (prop_id, user_id, str(year))):
        m = int(x["date"][5:7])
        monthly[m] = monthly.get(m, 0.0) + x["t"]
    has = db.rows("SELECT COUNT(*) n FROM loans WHERE property_id=? AND user_id=?", (prop_id, user_id))[0]["n"]
    return {**r, "has_loans": has > 0, "par_mois": monthly}


# ---------------------------------------------------------------- génération d'un tableau
def _add_months(d: date, n: int) -> date:
    m = d.month - 1 + n
    y, m = d.year + m // 12, m % 12 + 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def generate_schedule(capital: float, taux_annuel_pct: float, duree_mois: int, premiere: str,
                      assurance_mensuelle: float = 0.0, differe_mois: int = 0) -> list[dict]:
    """Prêt amortissable à mensualités constantes (hors assurance)."""
    if capital <= 0 or duree_mois <= 0 or duree_mois > 600:
        raise HTTPException(400, "Capital ou durée invalide.")
    try:
        d0 = date.fromisoformat(premiere)
    except ValueError as e:
        raise HTTPException(400, "Date de première échéance invalide.") from e
    i = taux_annuel_pct / 100 / 12
    rows, crd = [], capital
    amort_mois = duree_mois - differe_mois
    mens = crd / amort_mois if i == 0 else crd * i / (1 - (1 + i) ** -amort_mois)
    for k in range(duree_mois):
        interets = round(crd * i, 2)
        if k < differe_mois:
            cap = 0.0
        else:
            cap = round(mens - interets, 2) if k < duree_mois - 1 else round(crd, 2)
        crd = round(crd - cap, 2)
        rows.append({"date": _add_months(d0, k).isoformat(), "capital": cap, "interets": interets,
                     "assurance": round(assurance_mensuelle, 2), "crd": max(crd, 0.0)})
    return rows


# ---------------------------------------------------------------- lecture d'un tableau
MOIS = {"janv": 1, "jan": 1, "fév": 2, "fev": 2, "févr": 2, "mars": 3, "mar": 3, "avr": 4, "mai": 5,
        "juin": 6, "juil": 7, "août": 8, "aout": 8, "sept": 9, "sep": 9, "oct": 10, "nov": 11, "déc": 12, "dec": 12}
NUM_RE = re.compile(r"-?\d{1,3}(?:[   .]\d{3})+(?:,\d+)?|-?\d+(?:[.,]\d+)?")


def parse_date(v) -> date | None:
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    if v is None:
        return None
    s = str(v).strip().lower()
    m = re.match(r"^(\d{1,2})[/.-](\d{1,2})[/.-](\d{2,4})\b", s)
    if m:
        d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        y += 2000 if y < 100 else 0
        try:
            return date(y, mo, d)
        except ValueError:
            return None
    m = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})", s)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
    m = re.match(r"^(\d{1,2})[/.-](\d{4})$", s)
    if m and 1 <= int(m.group(1)) <= 12:
        return date(int(m.group(2)), int(m.group(1)), 1)
    m = re.match(r"^([a-zéû]+)\.?\s+(\d{4})$", s)
    if m:
        for k, n in MOIS.items():
            if m.group(1).startswith(k):
                return date(int(m.group(2)), n, 1)
    return None


def _num(v) -> float | None:
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v)
    if v is None:
        return None
    s = str(v).strip().replace("€", "").strip()
    if not s or not re.search(r"\d", s) or parse_date(s):
        return None
    m = NUM_RE.search(s)
    return _f(m.group(0)) if m else None


def _norm(s) -> str:
    return re.sub(r"\s+", " ", str(s or "").lower().replace("\n", " ")).strip()


def classify_header(h: str) -> str | None:
    h = _norm(h)
    if not h:
        return None
    if "date" in h:
        return "date"
    if re.search(r"restant|crd|capital d[uû]|reste d[uû]|encours", h):
        return "crd"
    if "intér" in h or "interet" in h:
        return "interets"
    if "assur" in h:
        return "assurance"
    if re.search(r"n°|^no\b|num[ée]ro|^rang|^#", h):
        return "numero"
    if re.search(r"amorti|capital|principal", h):
        return "capital"
    if re.search(r"mensualit|[ée]ch[ée]ance|montant|total|versement", h):
        return "echeance"
    if re.search(r"p[ée]riode|mois", h):
        return "date"
    return None


def _table_from_rows(raw: list[list]) -> tuple[dict, list[list]] | None:
    """Trouve la ligne d'en-tête et renvoie (mapping colonne->index, lignes de données)."""
    for i, row in enumerate(raw[:60]):
        kinds = [classify_header(c) for c in row]
        if "interets" in kinds and sum(k is not None for k in kinds) >= 3:
            mapping = {}
            for j, k in enumerate(kinds):
                if k and k not in mapping:
                    mapping[k] = j
            return mapping, raw[i + 1:]
    return None


def _rows_from_table(mapping: dict, data: list[list], premiere: date | None) -> tuple[list[dict], list[str]]:
    out, warnings = [], []

    def cell(row, k):
        j = mapping.get(k)
        return row[j] if j is not None and j < len(row) else None

    for row in data:
        if not any(c not in (None, "") for c in row):
            continue
        d = parse_date(cell(row, "date")) if "date" in mapping else None
        if d is None:
            # date dans une autre colonne ?
            d = next((parse_date(c) for c in row if parse_date(c)), None)
        n = _num(cell(row, "numero"))
        if d is None and n is not None and premiere and n >= 1 and float(n).is_integer():
            d = _add_months(premiere, int(n) - 1)
        interets, capital = _num(cell(row, "interets")), _num(cell(row, "capital"))
        assurance, crd, ech = _num(cell(row, "assurance")), _num(cell(row, "crd")), _num(cell(row, "echeance"))
        if d is None or interets is None:
            continue  # ligne de total, de titre, etc.
        if capital is None and ech is not None:
            capital = ech - interets - (assurance or 0)
        out.append({"date": d.isoformat(), "capital": round(capital or 0.0, 2), "interets": round(interets, 2),
                    "assurance": round(assurance or 0.0, 2), "crd": crd})
    if not out and "date" not in mapping and "numero" in mapping and not premiere:
        warnings.append("Le tableau n'a pas de colonne de date : indique la date de la première échéance.")
    return out, warnings


def _text_table(text: str) -> list[list]:
    """Découpe un tableau extrait d'un PDF en texte brut (en-tête + lignes de nombres)."""
    lines = [l for l in text.splitlines() if l.strip()]
    rows: list[list] = []
    for l in lines:
        dm = re.match(r"^\s*(\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}|\d{1,2}[/.-]\d{4}|\d{4}-\d{2}-\d{2})\s+(.*)$", l)
        if dm:
            nums = NUM_RE.findall(dm.group(2))
            rows.append([dm.group(1)] + nums)
            continue
        nm = re.match(r"^\s*(\d{1,3})\s+(.*)$", l)
        if nm and len(NUM_RE.findall(nm.group(2))) >= 3:
            rows.append([nm.group(1)] + NUM_RE.findall(nm.group(2)))
            continue
        # ligne d'en-tête : on découpe sur les mots-clés
        low = _norm(l)
        if ("intér" in low or "interet" in low) and len(rows) == 0:
            parts = re.split(r"\s{2,}|\t|\|", l.strip())
            if len(parts) < 3:  # pas d'espaces multiples : on repère les mots-clés dans l'ordre
                keys = re.findall(r"date|[ée]ch[ée]ance|n°|num[ée]ro|p[ée]riode|mensualit[ée]|capital restant(?: d[uû])?|"
                                  r"crd|restant d[uû]|capital(?: amorti)?|amortissement|int[ée]r[êe]ts?|assurance|montant|total",
                                  low)
                parts = keys
            rows.append(parts)
    return rows


def parse_amortization(filename: str, content: bytes, premiere: str | None = None) -> dict:
    name = (filename or "").lower()
    d0 = date.fromisoformat(premiere) if premiere else None
    tables: list[list[list]] = []
    if name.endswith((".xlsx", ".xlsm")):
        import openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(content), data_only=True, read_only=True)
        for ws in wb.worksheets:
            tables.append([list(r) for r in ws.iter_rows(values_only=True)])
    elif name.endswith(".pdf"):
        import pdfplumber
        with pdfplumber.open(io.BytesIO(content)) as pdf:
            merged, text = [], []
            for page in pdf.pages:
                for t in page.extract_tables() or []:
                    merged.extend(t)
                text.append(page.extract_text() or "")
            if merged:
                tables.append(merged)
            tables.append(_text_table("\n".join(text)))
    else:
        try:
            txt = content.decode("utf-8-sig")
        except UnicodeDecodeError:
            txt = content.decode("latin-1")
        sample = txt[:3000]
        delim = max([";", "\t", ","], key=sample.count)
        tables.append(list(csv.reader(io.StringIO(txt), delimiter=delim)))

    best: tuple[list, list, dict] | None = None
    for raw in tables:
        found = _table_from_rows(raw)
        if not found:
            continue
        mapping, data = found
        rows, warns = _rows_from_table(mapping, data, d0)
        if best is None or len(rows) > len(best[0]):
            best = (rows, warns, mapping)
    best = best or ([], [], {})
    rows, warns, mapping = best
    if not rows:
        warns = warns or ["Impossible de reconnaître un tableau d'amortissement (il faut au moins une colonne "
                          "« intérêts » et des dates ou numéros d'échéance). Tu peux saisir le prêt à la main."]
        return {"rows": [], "warnings": warns, "columns": mapping,
                "needs_start_date": bool(mapping and "date" not in mapping)}
    rows.sort(key=lambda r: r["date"])
    if "capital" not in mapping and "echeance" not in mapping:
        warns.append("Pas de colonne capital : le capital remboursé est inconnu (sans effet sur les impôts).")
    if "assurance" not in mapping:
        warns.append("Pas de colonne assurance : ajoute-la à la main dans les charges si elle est payée à part.")
    total_i = sum(r["interets"] for r in rows)
    if total_i <= 0:
        warns.append("Le total des intérêts est nul : vérifie le fichier.")
    return {"rows": rows, "warnings": warns, "columns": mapping, "needs_start_date": False}


# ---------------------------------------------------------------- taxe foncière
def taxe_fonciere(prop: dict, year: int) -> dict:
    """Estimation de la TF de l'année à partir du dernier avis connu."""
    ref_y, ref = prop.get("tf_annee"), _f(prop.get("tf_montant"))
    teom_ref = min(_f(prop.get("tf_teom")), ref)
    if not ref_y or ref <= 0:
        return {"connue": False, "montant": 0.0, "teom": 0.0, "hors_teom": 0.0, "estimee": False,
                "mensualites": [], "reference": None}
    k = (1 + _f(prop.get("tf_revalo_pct")) / 100) ** max(0, year - int(ref_y))
    montant, teom = round(ref * k, 0), round(teom_ref * k, 0)
    estimee = year != int(ref_y)
    # Mensualisation : 10 prélèvements (janvier à octobre) = 1/10 de la TF de l'an dernier,
    # le solde est prélevé en novembre (et décembre si besoin).
    base_prec = round(ref * (1 + _f(prop.get("tf_revalo_pct")) / 100) ** max(0, year - 1 - int(ref_y)), 0) \
        if year > int(ref_y) else montant
    mens = []
    if prop.get("tf_mensualisee"):
        m = round(base_prec / 10, 2)
        mens = [{"month": i, "montant": m} for i in range(1, 11)]
        solde = round(montant - m * 10, 2)
        if solde > 0:
            if solde > 2 * m:  # solde important : réparti sur novembre et décembre
                mens += [{"month": 11, "montant": round(solde / 2, 2)}, {"month": 12, "montant": round(solde / 2, 2)}]
            else:
                mens.append({"month": 11, "montant": solde})
    else:
        mens = [{"month": 10, "montant": montant}]  # paiement en une fois (mi-octobre)
    return {"connue": True, "montant": montant, "teom": teom, "hors_teom": montant - teom, "estimee": estimee,
            "reference": {"annee": ref_y, "montant": ref}, "mensualites": mens}


# ---------------------------------------------------------------- synthèse d'un bien
def property_summary(prop: dict, year: int, user_id: int, micro_taux: float = 0.30) -> dict:
    y = get_year(prop["id"], year, user_id)
    lo = loans_year(prop["id"], user_id, year)
    tf = taxe_fonciere(prop, year)
    interets = lo["interets"] if lo["has_loans"] else y["interets_manuel"]
    ass_emp = lo["assurance"] if lo["has_loans"] and lo["assurance"] > 0 else y["assurance_emprunteur_manuel"]
    copro_ded = max(0.0, y["copro"] - y["copro_recup"])
    lignes = [
        {"key": "gestion", "ligne": "221", "label": CHARGES["gestion"][0], "montant": y["gestion"]},
        {"key": "forfait", "ligne": "222", "label": f"Forfait frais de gestion ({FORFAIT_GESTION} € × {prop['nb_locaux']} local)",
         "montant": FORFAIT_GESTION * prop["nb_locaux"]},
        {"key": "assurance_pno", "ligne": "223", "label": CHARGES["assurance_pno"][0], "montant": y["assurance_pno"]},
        {"key": "travaux", "ligne": "224", "label": CHARGES["travaux"][0], "montant": y["travaux"]},
        {"key": "taxe_fonciere", "ligne": "227", "label": "Taxe foncière hors ordures ménagères"
         + (" (estimée)" if tf["estimee"] else ""), "montant": tf["hors_teom"] if prop["tf_deductible"] else 0.0,
         "info": None if prop["tf_deductible"] else "non incluse (option du bien)"},
        {"key": "copro", "ligne": "229", "label": "Charges de copropriété non récupérables", "montant": copro_ded},
        {"key": "autres", "ligne": "—", "label": CHARGES["autres"][0], "montant": y["autres"]},
        {"key": "interets", "ligne": "250", "label": "Intérêts d'emprunt" + (" (tableau d'amortissement)" if lo["has_loans"] else ""),
         "montant": interets},
        {"key": "assurance_emprunteur", "ligne": "250", "label": "Assurance emprunteur", "montant": ass_emp},
        {"key": "frais_emprunt", "ligne": "250", "label": CHARGES["frais_emprunt"][0], "montant": y["frais_emprunt"]},
    ]
    charges = sum(l["montant"] for l in lignes)
    interets_250 = interets + ass_emp + y["frais_emprunt"]
    loyers = y["loyers"]
    # Trésorerie réelle de l'année (ce qui sort vraiment du compte)
    mensualites = lo["capital"] + lo["interets"] + lo["assurance"] if lo["has_loans"] else interets + ass_emp
    sorties = (y["gestion"] + y["assurance_pno"] + y["travaux"] + y["copro"] + y["autres"] + y["frais_emprunt"]
               + tf["montant"] + mensualites)
    entrees = loyers + y["copro_recup"] + tf["teom"]  # charges et TEOM refacturées au locataire
    return {
        "id": prop["id"], "name": prop["name"], "year": year, "saisie": y,
        "loyers": loyers, "charges_lignes": lignes, "charges": charges, "interets_250": interets_250,
        "resultat_reel": loyers - charges, "resultat_micro": loyers * (1 - micro_taux),
        "taxe_fonciere": tf, "pret": lo,
        "tresorerie": {"entrees": entrees, "sorties": sorties, "solde": entrees - sorties,
                       "capital_rembourse": lo["capital"], "mensualites": mensualites},
    }


def totals(user_id: int, year: int, micro_taux: float = 0.30) -> dict:
    props = [property_summary(p, year, user_id, micro_taux) for p in list_properties(user_id)]
    return {
        "biens": props, "nb": len(props),
        "loyers": sum(p["loyers"] for p in props), "charges": sum(p["charges"] for p in props),
        "interets": sum(p["interets_250"] for p in props),
        "taxe_fonciere": sum(p["taxe_fonciere"]["montant"] for p in props),
        "tresorerie": sum(p["tresorerie"]["solde"] for p in props),
    }
