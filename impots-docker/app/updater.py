"""Mise à jour automatique des paramètres à partir de sources officielles.

1. OpenFisca-France (moteur socio-fiscal open source de l'État, mis à jour à
   chaque loi de finances) : barème IR, décote, plafond QF, abattement 10 %,
   micro-foncier, déficit foncier, seuil de recouvrement.
2. BOFiP (bofip.impots.gouv.fr, BOI-BAREME-000037) : grille du taux neutre
   du prélèvement à la source (métropole).

Aucune donnée personnelle n'est envoyée : on ne fait que des GET publics.
Une valeur n'est retenue qu'après validation ; sinon la précédente est gardée.
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from datetime import date
from html.parser import HTMLParser

import httpx
import yaml

from . import db

log = logging.getLogger("updater")

OPENFISCA_BASE = os.environ.get(
    "OPENFISCA_BASE",
    "https://raw.githubusercontent.com/openfisca/openfisca-france/master/openfisca_france/parameters/",
)
BOFIP_PAS_URL = os.environ.get("BOFIP_PAS_URL", "https://bofip.impots.gouv.fr/bofip/11255-PGP.html")
INTERVAL_H = float(os.environ.get("UPDATE_INTERVAL_HOURS", "24"))
UA = {"User-Agent": "simulateur-impot-perso/1.0 (usage personnel)"}

IR = "impot_revenu/"
OPENFISCA_MAP = {
    "bareme": (IR + "bareme_ir_depuis_1945/bareme.yaml", True),
    "decote_constante_celib": (IR + "calcul_impot_revenu/plaf_qf/decote/seuil_celib.yaml", True),
    "decote_constante_couple": (IR + "calcul_impot_revenu/plaf_qf/decote/seuil_couple.yaml", True),
    "decote_taux": (IR + "calcul_impot_revenu/plaf_qf/decote/taux.yaml", False),
    "plafond_qf_demi_part": (IR + "calcul_impot_revenu/plaf_qf/plafond_avantages_procures_par_demi_part/general.yaml", True),
    "abat10_taux": (IR + "calcul_revenus_imposables/deductions/abatpro/taux.yaml", False),
    "abat10_min": (IR + "calcul_revenus_imposables/deductions/abatpro/min.yaml", True),
    "abat10_max": (IR + "calcul_revenus_imposables/deductions/abatpro/max.yaml", True),
    "micro_foncier_plafond": (IR + "calcul_revenus_imposables/rpns/micro/microfoncier/plafond_recettes.yaml", False),
    "micro_foncier_taux": (IR + "calcul_revenus_imposables/rpns/micro/microfoncier/taux.yaml", False),
    "deficit_foncier_plafond": (IR + "calcul_revenus_imposables/foncier_deduc/plafond.yaml", False),
    "recouvrement_min": (IR + "calcul_impot_revenu/recouvrement/min_avant_credits_impots.yaml", False),
    "pass_annuel": ("prelevements_sociaux/pss/plafond_securite_sociale_annuel.yaml", False),
    "dons_taux": (IR + "calcul_reductions_impots/dons/taux_reduction.yaml", False),
    "dons_plafond_rni": (IR + "calcul_reductions_impots/dons/plafond_dons.yaml", False),
    "dons_aide_taux": (IR + "calcul_reductions_impots/dons/dons_coluche/taux.yaml", False),
    "dons_aide_plafond": (IR + "calcul_reductions_impots/dons/dons_coluche/plafond.yaml", False),
    "emploi_domicile_taux": (IR + "credits_impots/emploi_salarie_domicile/taux.yaml", False),
    "emploi_domicile_plafond": (IR + "credits_impots/emploi_salarie_domicile/plafond.yaml", False),
    "emploi_domicile_majoration": (IR + "credits_impots/emploi_salarie_domicile/increment_plafond.yaml", False),
    "emploi_domicile_plafond_max": (IR + "credits_impots/emploi_salarie_domicile/plafond_maximum.yaml", False),
    "garde_taux": (IR + "credits_impots/gardenf/taux.yaml", False),
    "garde_plafond": (IR + "credits_impots/gardenf/plafond.yaml", False),
}


# ---------------------------------------------------------------- OpenFisca
def _at(values: dict, d: str):
    """Valeur en vigueur à la date d (clé la plus récente <= d)."""
    keys = sorted((str(k) for k in values), reverse=True)
    for k in keys:
        if k <= d:
            v = values.get(k) if k in values else values.get(date.fromisoformat(k))
            return (v or {}).get("value") if isinstance(v, dict) else v, k
    return None, None


def _norm(values: dict) -> dict:
    return {str(k): v for k, v in (values or {}).items()}


def parse_openfisca(doc: dict, d: str, is_bareme: bool):
    """Retourne (valeur, date_source, date_derniere_maj_du_fichier)."""
    if is_bareme:
        out, src, latest = [], None, ""
        for b in doc.get("brackets", []):
            th, rt = _norm(b.get("threshold")), _norm(b.get("rate"))
            latest = max([latest] + list(th))
            t, kt = _at(th, d)
            r, _ = _at(rt, d)
            if t is not None and r is not None:
                out.append([float(t), float(r)])
                src = max(src or "", kt)
        out.sort()
        return out, src, latest
    vals = _norm(doc.get("values"))
    v, k = _at(vals, d)
    return v, k, max(vals) if vals else None


def validate(key: str, v) -> bool:
    if key == "bareme":
        return (isinstance(v, list) and len(v) >= 4 and v[0][0] == 0
                and all(v[i][0] < v[i + 1][0] for i in range(len(v) - 1))
                and all(0 <= t <= 1 for _, t in v))
    return isinstance(v, (int, float)) and v >= 0


def _store(year: int, key: str, value, source: str, source_date, provisional: bool) -> str | None:
    old = db.rows("SELECT value FROM fetched_params WHERE year=? AND key=?", (year, key))
    new_json = json.dumps(value)
    db.execute("INSERT OR REPLACE INTO fetched_params VALUES(?,?,?,?,?,?,?)",
               (year, key, new_json, source, source_date, int(provisional), db.now()))
    if old and old[0]["value"] != new_json:
        return f"{key} ({year}) : {old[0]['value']} → {new_json}"
    if not old:
        return None
    return None


def update_openfisca(client: httpx.Client) -> list[str]:
    cur = date.today().year
    years = list(range(2024, cur + 2))  # jusqu'à l'année prochaine (anticipation)
    changes = []
    for key, (path, indexed) in OPENFISCA_MAP.items():
        r = client.get(OPENFISCA_BASE + path)
        r.raise_for_status()
        doc = yaml.safe_load(r.text)
        for y in years:
            v, src, latest = parse_openfisca(doc, f"{y}-01-01", key == "bareme")
            if v is None or not validate(key, v):
                continue
            # Paramètre indexé chaque année mais pas encore publié pour y -> provisoire
            provisional = bool(indexed and latest and latest < f"{y}-01-01")
            ch = _store(y, key, v, "OpenFisca-France", src, provisional)
            if ch:
                changes.append(ch)
    return changes


# ---------------------------------------------------------------- BOFiP
MOIS = {m: i + 1 for i, m in enumerate(
    "janvier février mars avril mai juin juillet août septembre octobre novembre décembre".split())}
DATE_RE = re.compile(r"(\d{1,2})(?:er)?\s+(" + "|".join(MOIS) + r")\s+(\d{4})", re.I)
NUM_RE = re.compile(r"\d{1,3}(?:[\s  .]\d{3})*(?:,\d+)?|\d+(?:,\d+)?")


class _TableParser(HTMLParser):
    """Collecte chaque <table> avec ses lignes et le texte qui la précède."""

    def __init__(self):
        super().__init__()
        self.tables, self.text = [], []
        self._depth, self._row, self._cell, self._cur = 0, None, None, None

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self._depth += 1
            if self._depth == 1:
                self._cur = {"context": " ".join(self.text)[-600:], "rows": []}
        elif self._depth and tag == "tr":
            self._row = []
        elif self._depth and tag in ("td", "th"):
            self._cell = []

    def handle_endtag(self, tag):
        if tag == "table" and self._depth:
            self._depth -= 1
            if self._depth == 0:
                self.tables.append(self._cur)
        elif self._depth and tag in ("td", "th") and self._cell is not None and self._row is not None:
            self._row.append(" ".join("".join(self._cell).split()))
            self._cell = None
        elif self._depth and tag == "tr" and self._row is not None:
            if self._row:
                self._cur["rows"].append(self._row)
            self._row = None

    def handle_data(self, data):
        if self._cell is not None:
            self._cell.append(data)
        elif not self._depth and data.strip():
            self.text.append(data.strip())


def _num(s: str) -> float:
    return float(re.sub(r"[\s  .]", "", s).replace(",", "."))


def parse_grille_rows(rows: list[list[str]]):
    grille = []
    for row in rows:
        txt = " ".join(row)
        pct = [c for c in row if "%" in c]
        if not pct:
            continue
        m = NUM_RE.findall(pct[-1])
        if not m:
            continue
        taux = round(_num(m[-1]) / 100, 4)
        bornes_txt = " ".join(c for c in row if c is not pct[-1])
        montants = [_num(x) for x in NUM_RE.findall(bornes_txt)]
        derniere_tranche = (re.search(r"sup[ée]rieure?|au-del[àa]|plus de|≥", txt, re.I)
                            and len(montants) <= 1)
        if derniere_tranche:
            grille.append([None, taux])
        elif montants:
            grille.append([max(montants), taux])
    return grille


def valid_grille(g) -> bool:
    if len(g) < 15 or g[-1][0] is not None:
        return False
    bornes = [b for b, _ in g[:-1]]
    taux = [t for _, t in g]
    return (all(b is not None for b in bornes)
            and all(bornes[i] < bornes[i + 1] for i in range(len(bornes) - 1))
            and all(taux[i] <= taux[i + 1] for i in range(len(taux) - 1)) and taux[-1] <= 0.6)


def extract_pas_grille(html: str):
    """Retourne (grille, date_effet ISO) pour la métropole, la plus récente."""
    p = _TableParser()
    p.feed(html)
    best = None
    for t in p.tables:
        ctx = t["context"].lower()
        if "guadeloupe" in ctx[-250:] or "guyane" in ctx[-250:]:
            continue
        g = parse_grille_rows(t["rows"])
        if not valid_grille(g):
            continue
        dates = DATE_RE.findall(t["context"])
        eff = None
        if dates:
            j, m, a = dates[-1]
            eff = f"{int(a):04d}-{MOIS[m.lower()]:02d}-{int(j):02d}"
        score = (("métropole" in ctx or "metropole" in ctx), eff or "")
        if best is None or score > best[0]:
            best = (score, g, eff)
    return (best[1], best[2]) if best else (None, None)


def update_bofip(client: httpx.Client) -> list[str]:
    r = client.get(BOFIP_PAS_URL, follow_redirects=True)
    r.raise_for_status()
    g, eff = extract_pas_grille(r.text)
    if not g:
        raise ValueError("grille du taux neutre introuvable ou invalide dans la page BOFiP")
    year = int(eff[:4]) if eff else date.today().year
    changes = []
    for key, val in (("pas_grille_metropole", g), ("pas_grille_date", eff)):
        ch = _store(year, key, val, "BOFiP BOI-BAREME-000037", eff, False)
        if ch:
            changes.append(ch)
    return changes


# ---------------------------------------------------------------- orchestration
_running = threading.Lock()


def run_all() -> dict:
    if not _running.acquire(blocking=False):
        return {"status": "déjà en cours"}
    result = {}
    try:
        with httpx.Client(timeout=30, headers=UA) as client:
            for name, fn in (("OpenFisca-France", update_openfisca), ("BOFiP", update_bofip)):
                try:
                    changes = fn(client)
                    msg = ("; ".join(changes)) if changes else "à jour, aucun changement"
                    db.log(name, "ok", msg)
                    result[name] = {"status": "ok", "changes": changes}
                except Exception as e:  # noqa: BLE001
                    log.warning("Mise à jour %s échouée : %s", name, e)
                    db.log(name, "erreur", str(e)[:500])
                    result[name] = {"status": "erreur", "message": str(e)[:500]}
        db.set_setting("last_update", db.now())
    finally:
        _running.release()
    return result


def start_scheduler():
    if os.environ.get("AUTO_UPDATE", "1") in ("0", "false", "no"):
        return

    def loop():
        time.sleep(3)
        while True:
            run_all()
            time.sleep(max(1.0, INTERVAL_H) * 3600)

    threading.Thread(target=loop, daemon=True, name="updater").start()
