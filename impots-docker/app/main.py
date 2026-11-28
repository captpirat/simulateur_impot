from __future__ import annotations

import base64
import json
import os
import secrets
from datetime import date
from pathlib import Path

from fastapi import Body, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from . import db, engine, params, pas, updater

app = FastAPI(title="Simulateur impôt sur le revenu", version="1.0")
PASSWORD = os.environ.get("APP_PASSWORD", "")
USER = os.environ.get("APP_USER", "admin")

DEFAULT_PROFILE = {
    "situation": "couple", "enfants": 0, "salaire1": 0, "salaire2": 0, "autres": 0,
    "foncier_regime": "micro", "loyers": 0, "charges": 0, "renov": False,
    "meuble_recettes": 0, "meuble_type": "longue", "credits": 0, "avance_credits": 0,
}


@app.middleware("http")
async def basic_auth(request: Request, call_next):
    if PASSWORD and request.url.path != "/healthz":
        ok = False
        h = request.headers.get("authorization", "")
        if h.startswith("Basic "):
            try:
                u, _, p = base64.b64decode(h[6:]).decode().partition(":")
                ok = secrets.compare_digest(u, USER) and secrets.compare_digest(p, PASSWORD)
            except Exception:  # noqa: BLE001
                ok = False
        if not ok:
            return Response(status_code=401, headers={"WWW-Authenticate": 'Basic realm="impots"'})
    return await call_next(request)


@app.on_event("startup")
def startup():
    db.init()
    updater.start_scheduler()


@app.get("/healthz")
def healthz():
    return {"ok": True}


# ----------------------------------------------------------- paramètres
@app.get("/api/years")
def years():
    ys = params.years()
    cur = date.today().year
    if cur not in ys:
        ys.append(cur)
    return {"years": sorted(ys), "current": cur,
            "last_update": db.get_setting("last_update")}


@app.get("/api/params/{year}")
def get_params(year: int):
    return params.describe(year)


@app.put("/api/params/{year}/{key}")
def put_param(year: int, key: str, body: dict = Body(...)):
    params.set_override(year, key, body.get("value"))
    return params.describe(year)


@app.post("/api/update")
def update_now():
    return updater.run_all()


@app.get("/api/update/log")
def update_log():
    return db.rows("SELECT * FROM update_log ORDER BY id DESC LIMIT 50")


# ----------------------------------------------------------- simulation
def _profile(year: int) -> dict:
    r = db.rows("SELECT data FROM profiles WHERE year=?", (year,))
    return {**DEFAULT_PROFILE, **(json.loads(r[0]["data"]) if r else {})}


@app.get("/api/profile/{year}")
def get_profile(year: int):
    return _profile(year)


@app.put("/api/profile/{year}")
def put_profile(year: int, body: dict = Body(...)):
    db.execute("INSERT OR REPLACE INTO profiles(year,data) VALUES(?,?)",
               (year, json.dumps({**DEFAULT_PROFILE, **body})))
    return _profile(year)


@app.post("/api/simulate/{year}")
def simulate(year: int, body: dict = Body(...)):
    p, _ = params.resolve(year)
    return engine.calculer({**DEFAULT_PROFILE, **body}, p)


@app.get("/api/scenarios")
def list_scenarios():
    return [{**r, "data": json.loads(r["data"])}
            for r in db.rows("SELECT * FROM scenarios ORDER BY position, id")]


@app.post("/api/scenarios")
def save_scenarios(body: list = Body(...)):
    db.execute("DELETE FROM scenarios")
    for i, s in enumerate(body[:5]):
        db.execute("INSERT INTO scenarios(name,data,position) VALUES(?,?,?)",
                   (s.get("name") or f"Scénario {i + 1}", json.dumps(s.get("data", {})), i))
    return list_scenarios()


# ----------------------------------------------------------- PAS
@app.get("/api/pas/{year}")
def pas_get(year: int):
    return {"lines": pas.lines(year), "summary": pas.summary(year, _profile(year)), "kinds": pas.KINDS}


@app.post("/api/pas/{year}/lines")
def pas_add(year: int, body: dict = Body(...)):
    if not 1 <= int(body.get("month", 0)) <= 12:
        raise HTTPException(400, "mois invalide")
    pas.add_line({**body, "year": year})
    return pas_get(year)


@app.delete("/api/pas/lines/{line_id}")
def pas_delete(line_id: int):
    db.execute("DELETE FROM pas_lines WHERE id=?", (line_id,))
    return {"ok": True}


@app.post("/api/pas/import-csv")
async def pas_import(file: UploadFile = File(...)):
    raw = await file.read()
    try:
        content = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        content = raw.decode("latin-1")
    ls = pas.parse_csv(content)
    for l in ls:
        pas.add_line(l)
    return {"imported": len(ls)}


@app.post("/api/pas/parse-payslip")
async def pas_parse(file: UploadFile = File(...)):
    data = await file.read()
    if len(data) > 15 * 1024 * 1024:
        raise HTTPException(413, "fichier trop volumineux")
    try:
        return pas.parse_payslip_pdf(data)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, f"PDF illisible : {e}") from e


@app.get("/api/pas/taux-neutre/{year}")
def taux_neutre(year: int, base: float):
    p, _ = params.resolve(year)
    return {"base": base, "taux": engine.taux_neutre(base, p["pas_grille_metropole"]),
            "grille_date": p.get("pas_grille_date")}


# ----------------------------------------------------------- sauvegarde
@app.get("/api/export")
def export():
    payload = {t: db.rows(f"SELECT * FROM {t}") for t in
               ("profiles", "scenarios", "pas_lines", "overrides")}
    return JSONResponse(payload, headers={
        "Content-Disposition": f"attachment; filename=impots-sauvegarde-{date.today()}.json"})


app.mount("/", StaticFiles(directory=Path(__file__).parent / "static", html=True), name="static")
