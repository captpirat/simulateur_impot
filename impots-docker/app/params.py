"""Résolution des paramètres pour une année de revenus :
défauts embarqués < valeurs officielles récupérées < ajustements manuels."""
from __future__ import annotations

import json

from . import db
from .defaults import BAREME_YEAR, DEFAULTS, INDEXED, LABELS


def years() -> list[int]:
    ys = set(DEFAULTS) | {r["year"] for r in db.rows("SELECT DISTINCT year FROM fetched_params")}
    return sorted(ys)


def _base_defaults(year: int) -> dict:
    if year in DEFAULTS:
        return dict(DEFAULTS[year])
    known = [y for y in DEFAULTS if y <= year] or [min(DEFAULTS)]
    return dict(DEFAULTS[max(known)])


def resolve(year: int, user_id: int | None = None) -> tuple[dict, dict]:
    """Retourne (valeurs, méta) ; méta[key] = {source, source_date, provisional}.
    Les ajustements manuels sont propres à chaque compte."""
    values = _base_defaults(year)
    meta = {k: {"source": "défaut embarqué (Excel juillet 2026)", "source_date": None,
                "provisional": False} for k in values}
    for r in db.rows("SELECT * FROM fetched_params WHERE year=?", (year,)):
        values[r["key"]] = json.loads(r["value"])
        meta[r["key"]] = {"source": r["source"], "source_date": r["source_date"],
                          "provisional": bool(r["provisional"]), "fetched_at": r["fetched_at"]}
    overrides = (db.rows("SELECT * FROM overrides WHERE year=? AND user_id=?", (year, user_id))
                 if user_id is not None else [])
    _index_provisional(year, values, meta, overrides)
    for r in overrides:
        values[r["key"]] = json.loads(r["value"])
        meta[r["key"]] = {**meta.get(r["key"], {}), "source": "ajustement manuel",
                          "provisional": False}
    return values, meta


def _index_provisional(year: int, values: dict, meta: dict, overrides: list[dict]):
    """Barème pas encore voté pour cette année : on part du dernier connu et on applique
    l'indexation estimée (par défaut 0 %), une fois par année d'écart."""
    pct = values.get("indexation_provisoire_pct", 0.0) or 0.0
    for r in overrides:
        if r["key"] == "indexation_provisoire_pct":
            pct = float(json.loads(r["value"]) or 0)
    src = meta["bareme"].get("source_date")
    steps = year - (int(src[:4]) if src else BAREME_YEAR)
    label = f" + indexation estimée {pct:g} %/an" if pct else ""
    if steps > 0:
        k = (1 + pct / 100) ** steps
        values["bareme"] = [[round(s * k) if s else 0, t] for s, t in values["bareme"]]
        for key in ("bareme",) + INDEXED:
            if pct and key != "bareme":
                values[key] = round(values[key] * k)
            meta[key] = {**meta.get(key, {}), "provisional": True, "source": meta[key]["source"] + label}
    gd = values.get("pas_grille_date")
    gsteps = year - int(gd[:4]) if gd else 0
    if gsteps > 0:
        k = (1 + pct / 100) ** gsteps
        values["pas_grille_metropole"] = [[None if b is None else round(b * k), t]
                                          for b, t in values["pas_grille_metropole"]]
        for key in ("pas_grille_metropole", "pas_grille_date"):
            meta[key] = {**meta.get(key, {}), "provisional": True, "source": meta[key]["source"] + label}


def describe(year: int, user_id: int) -> dict:
    values, meta = resolve(year, user_id)
    return {
        "year": year,
        "provisional": any(m.get("provisional") for k, m in meta.items() if k == "bareme"),
        "items": [{"key": k, "label": LABELS.get(k, k), "value": values[k], **meta.get(k, {})}
                  for k in values],
    }


def set_override(year: int, key: str, value, user_id: int):
    if value is None:
        db.execute("DELETE FROM overrides WHERE year=? AND key=? AND user_id=?", (year, key, user_id))
    else:
        db.execute("INSERT OR REPLACE INTO overrides(user_id,year,key,value) VALUES(?,?,?,?)",
                   (user_id, year, key, json.dumps(value)))
