"""Suivi du prélèvement à la source (PAS) : saisie, import CSV, lecture des
fiches de paie PDF, et comparaison avec l'impôt simulé."""
from __future__ import annotations

import csv
import io
import re

from . import db, engine, params

AMOUNT = r"-?\d{1,3}(?:[   .]\d{3})*,\d{2,4}|-?\d+,\d{2,4}|-?\d+\.\d{2}"
AMOUNT_RE = re.compile(AMOUNT)
MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
        "septembre", "octobre", "novembre", "décembre"]
KINDS = {"retenue": "Retenue sur salaire / pension", "acompte": "Acompte (foncier, BIC…)",
         "regul": "Régularisation / solde N-1 (hors calcul)"}


def num(s) -> float:
    if s is None or s == "":
        return 0.0
    if isinstance(s, (int, float)):
        return float(s)
    s = str(s).strip().replace("€", "").replace("%", "")
    s = re.sub(r"[   ]", "", s)
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    return float(s)


# ------------------------------------------------------------ fiche de paie
def _period(text: str):
    t = text.lower()
    m = re.search(r"p[ée]riode\s*(?:du|:)?\s*\d{2}/(\d{2})/(\d{4})", t)
    if m:
        return int(m.group(1)), int(m.group(2))
    m = re.search(r"(" + "|".join(MOIS) + r")\s+(20\d{2})", t)
    if m:
        return MOIS.index(m.group(1)) + 1, int(m.group(2))
    m = re.search(r"\b(0[1-9]|1[0-2])/(20\d{2})\b", t)
    if m:
        return int(m.group(1)), int(m.group(2))
    return None, None


def _pas_line(line: str):
    """Ligne « Impôt sur le revenu prélevé à la source  base  taux  montant »."""
    vals = [num(x) for x in AMOUNT_RE.findall(line)]
    pct = re.findall(r"(\d+(?:,\d+)?)\s*%", line)
    if not vals:
        return None
    montant = abs(vals[-1])
    base = taux = None
    if pct:
        taux = round(num(pct[-1]) / 100, 4)
    others = [abs(v) for v in vals[:-1]]
    for v in others:
        if taux is None and 0 < v <= 60 and any(abs(b * v / 100 - montant) < 1 for b in others if b != v):
            taux = round(v / 100, 4)
    cands = [v for v in others if v > montant]
    if cands:
        base = max(cands)
    if taux is None and base:
        taux = round(montant / base, 4)
    return {"base": base, "rate": taux, "amount": montant}


def parse_payslip_text(text: str) -> dict:
    res = {"month": None, "year": None, "base": None, "rate": None, "amount": None,
           "net_imposable": None, "cumul_net_imposable": None, "net_avant_impot": None,
           "lignes_reconnues": []}
    res["month"], res["year"] = _period(text)
    for raw in text.splitlines():
        l = raw.lower()
        if ("source" in l and re.search(r"pr[ée]l[èe]v|imp[ôo]t", l)) \
                and "avant" not in l and res["amount"] is None:
            r = _pas_line(raw)
            if r and r["amount"]:
                res.update(r)
                res["lignes_reconnues"].append(raw.strip())
        elif ("net imposable" in l or "net fiscal" in l) and AMOUNT_RE.search(raw):
            vals = [num(x) for x in AMOUNT_RE.findall(raw)]
            if "cumul" in l:
                res["cumul_net_imposable"] = vals[-1]
            elif res["net_imposable"] is None:
                res["net_imposable"] = vals[0]
                if len(vals) > 1 and vals[-1] > vals[0] * 1.5:  # colonne cumul sur la même ligne
                    res["cumul_net_imposable"] = vals[-1]
            res["lignes_reconnues"].append(raw.strip())
        elif "net à payer avant" in l or "net a payer avant" in l:
            vals = [num(x) for x in AMOUNT_RE.findall(raw)]
            if vals:
                res["net_avant_impot"] = vals[0]
                res["lignes_reconnues"].append(raw.strip())
    if res["base"] is None and res["net_imposable"]:
        res["base"] = res["net_imposable"]
    return res


def parse_payslip_pdf(data: bytes) -> dict:
    import pdfplumber

    with pdfplumber.open(io.BytesIO(data)) as pdf:
        text = "\n".join((page.extract_text() or "") for page in pdf.pages)
    out = parse_payslip_text(text)
    out["texte_extrait"] = bool(text.strip())
    return out


# ------------------------------------------------------------ CSV
def parse_csv(content: str) -> list[dict]:
    """Colonnes acceptées (en-tête, ; ou ,) : annee, mois, declarant, type, base, montant, taux."""
    sample = content[:2000]
    delim = ";" if sample.count(";") >= sample.count(",") else ","
    reader = csv.DictReader(io.StringIO(content), delimiter=delim)
    out = []
    for r in reader:
        r = {(k or "").strip().lower(): (v or "").strip() for k, v in r.items()}
        mois = r.get("mois") or r.get("month") or ""
        annee = r.get("annee") or r.get("année") or r.get("year") or ""
        m = re.match(r"(\d{4})-(\d{1,2})", mois)
        if m:
            annee, mois = m.group(1), m.group(2)
        if not (annee and mois):
            continue
        taux = r.get("taux") or r.get("rate") or ""
        t = num(taux) if taux else None
        if t is not None and t > 1:
            t /= 100
        out.append({"year": int(annee), "month": int(mois),
                    "declarant": r.get("declarant") or r.get("déclarant") or "1",
                    "kind": r.get("type") or r.get("kind") or "retenue",
                    "base": num(r.get("base")), "amount": num(r.get("montant") or r.get("amount")),
                    "rate": t, "origin": "csv", "note": r.get("note", "")})
    return out


# ------------------------------------------------------------ stockage
def add_line(l: dict, user_id: int) -> int:
    return db.execute(
        "INSERT INTO pas_lines(user_id,year,month,declarant,kind,base,amount,rate,origin,note,created_at)"
        " VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (user_id, int(l["year"]), int(l["month"]), str(l.get("declarant", "1")), l.get("kind", "retenue"),
         num(l.get("base")), num(l.get("amount")),
         None if l.get("rate") in (None, "") else num(l.get("rate")),
         l.get("origin", "saisie"), l.get("note", ""), db.now()))


def lines(year: int, user_id: int) -> list[dict]:
    return db.rows("SELECT * FROM pas_lines WHERE year=? AND user_id=? ORDER BY month, declarant, id",
                   (year, user_id))


def delete_line(line_id: int, user_id: int) -> bool:
    return db.execute_count("DELETE FROM pas_lines WHERE id=? AND user_id=?", (line_id, user_id)) > 0


# ------------------------------------------------------------ synthèse
def summary(year: int, profile: dict, user_id: int) -> dict:
    p, _ = params.resolve(year, user_id)
    sim = engine.calculer(profile, p)
    ls = [l for l in lines(year, user_id) if l["kind"] != "regul"]

    by_month: dict[int, dict] = {}
    for l in ls:
        m = by_month.setdefault(l["month"], {"month": l["month"], "retenue": 0.0, "acompte": 0.0, "base": 0.0})
        m[l["kind"] if l["kind"] in ("retenue", "acompte") else "retenue"] += l["amount"]
        if l["kind"] == "retenue":
            m["base"] += l["base"] or 0
    months = sorted(by_month)
    total = sum(l["amount"] for l in ls)
    base_cumul = sum(m["base"] for m in by_month.values())
    last = max(months) if months else 0
    restants = 12 - last
    n = len(months)
    moy = total / n if n else 0.0
    moy_base = base_cumul / n if n else 0.0
    projete = total + moy * restants
    base_projetee = base_cumul + moy_base * restants

    avance = num(profile.get("avance_credits"))
    attendu = sim["impot_final"] + avance  # l'avance de janvier est reprise au solde
    solde = attendu - projete
    taux_ideal_restant = None
    if restants and moy_base:
        taux_ideal_restant = max(0.0, (attendu - total) / (moy_base * restants))

    salaires_profil = num(profile.get("salaire1")) + num(profile.get("salaire2")) + num(profile.get("autres"))
    alertes = []
    if base_projetee and salaires_profil and abs(base_projetee - salaires_profil) / salaires_profil > 0.08:
        alertes.append(f"Les bases de prélèvement projetées ({base_projetee:,.0f} €) s'écartent de plus de 8 % "
                       f"des revenus saisis dans la simulation ({salaires_profil:,.0f} €).".replace(",", " "))
    if n and n < last:
        alertes.append(f"Il manque des mois : {n} mois saisis sur {last}.")

    rate_moy = (sum(l["amount"] for l in ls if l["kind"] == "retenue") / base_cumul) if base_cumul else None
    return {
        "year": year, "simulation": sim,
        "impot_attendu": attendu, "preleve": total, "mois_saisis": n, "dernier_mois": last,
        "projete_fin_annee": projete, "solde_estime": solde,
        "base_cumul": base_cumul, "base_projetee": base_projetee,
        "taux_moyen_applique": rate_moy, "taux_theorique": sim["taux_pas_theorique"],
        "taux_ideal_restant": taux_ideal_restant, "par_mois": [by_month[m] for m in months],
        "avancement": (total / attendu) if attendu > 0 else None,
        "taux_neutre_info": {"grille_date": p.get("pas_grille_date")},
        "alertes": alertes,
    }
