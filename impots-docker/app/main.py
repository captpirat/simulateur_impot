from __future__ import annotations

import json
from contextlib import asynccontextmanager
import logging
from datetime import date
from pathlib import Path

from fastapi import Body, Depends, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from . import auth, db, engine, immo, mailer, optim, params, pas, updater
from .defaults import LABELS

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
log = logging.getLogger("app")

@asynccontextmanager
async def lifespan(_app):
    db.init()
    auth.setup_code()  # affiche le code d'installation dans les logs si aucun compte
    updater.start_scheduler()
    yield


app = FastAPI(title="Simulateur impôt sur le revenu", version="2.0", docs_url=None, redoc_url=None,
              lifespan=lifespan)

DEFAULT_PROFILE = {
    "situation": "couple", "enfants": 0, "salaire1": 0, "salaire2": 0, "autres": 0,
    "foncier_regime": "micro", "loyers": 0, "charges": 0, "renov": False,
    "meuble_recettes": 0, "meuble_type": "longue", "credits": 0, "avance_credits": 0,
    "foncier_auto": False, "interets": 0, "deficits_anterieurs": 0,
    # déductions, réductions et crédits détaillés
    "per1": 0, "per2": 0, "csg_deductible": 0, "frais_reels1": 0, "frais_reels2": 0,
    "dons": 0, "dons_aide": 0, "emploi_domicile": 0, "garde_enfants": 0, "enfants_moins_6": 0,
    # réglages de l'optimisation PER (plafonds de l'avis d'impôt, 0 = estimation)
    "per_plafond1": 0, "per_plafond2": 0, "per_mutualisation": False,
}
User = Depends(auth.require_user)
Admin = Depends(auth.require_admin)


@app.middleware("http")
async def security(request: Request, call_next):
    # Anti-CSRF : toute requête API qui modifie quelque chose doit venir de l'appli
    if (request.url.path.startswith("/api/") and request.method not in ("GET", "HEAD", "OPTIONS")
            and request.headers.get("x-requested-with") != "fetch"):
        return JSONResponse({"detail": "Requête refusée."}, status_code=403)
    resp = await call_next(request)
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Referrer-Policy", "no-referrer")
    if request.url.path.startswith("/api/"):
        resp.headers.setdefault("Cache-Control", "no-store")
    return resp


@app.get("/healthz")
def healthz():
    return {"ok": True}


# =========================================================== authentification
def _base_url(request: Request) -> str:
    return mailer.public_url() or str(request.base_url).rstrip("/")


def _login_response(request: Request, uid: int):
    resp = JSONResponse({"ok": True, "user": auth.get_user(uid)})
    auth.set_cookie(resp, request, auth.create_session(uid))
    return resp


@app.get("/api/auth/status")
def auth_status(request: Request):
    u = auth.session_user(request)
    return {"authenticated": bool(u), "user": auth.get_user(u["id"]) if u else None,
            "needs_setup": auth.user_count() == 0,
            "forgot_enabled": mailer.enabled() and bool(mailer.public_url())}


@app.post("/api/auth/setup")
def auth_setup(request: Request, body: dict = Body(...)):
    ip = auth.client_ip(request)
    auth.throttle("setup", ip)
    if auth.user_count() > 0:
        raise HTTPException(409, "L'installation est déjà faite.")
    if not auth.check_setup_code(body.get("code", "")):
        auth.record_failure("setup", ip)
        raise HTTPException(403, "Code d'installation incorrect (voir les logs du conteneur).")
    uid = auth.create_user(body.get("email", ""), body.get("name", ""), body.get("password", ""), True)
    moved = db.claim_legacy(uid)
    if moved:
        log.info("%s élément(s) de l'ancienne version rattaché(s) au compte administrateur", moved)
    auth.setup_code()
    return _login_response(request, uid)


@app.post("/api/auth/login")
def auth_login(request: Request, body: dict = Body(...)):
    email, ip = (body.get("email") or "").strip(), auth.client_ip(request)
    auth.throttle("login", ip)
    auth.throttle("login", email)
    u = auth.find_by_email(email) if email else None
    if not auth.verify_password(body.get("password") or "", u["password_hash"] if u else None) or not u["active"]:
        auth.record_failure("login", ip)
        auth.record_failure("login", email)
        raise HTTPException(401, "E-mail ou mot de passe incorrect.")
    auth.clear_failures("login", email)
    return _login_response(request, u["id"])


@app.post("/api/auth/logout")
def auth_logout(request: Request):
    auth.destroy_session(request)
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(auth.COOKIE, path="/")
    return resp


@app.post("/api/auth/forgot")
def auth_forgot(request: Request, body: dict = Body(...)):
    ip = auth.client_ip(request)
    auth.throttle("forgot", ip)
    auth.record_failure("forgot", ip)  # compte chaque demande : max 8 / 15 min / IP
    if not (mailer.enabled() and mailer.public_url()):
        raise HTTPException(400, "L'envoi d'e-mails n'est pas configuré : demande à l'administrateur.")
    u = auth.find_by_email((body.get("email") or "").strip())
    if u and u["active"]:
        token = auth.create_token("reset", email=u["email"], user_id=u["id"])
        try:
            mailer.reset_mail(u["email"], u["name"], f"{mailer.public_url()}/?reset={token}")
        except Exception as e:  # noqa: BLE001
            log.error("Envoi de l'e-mail de réinitialisation impossible : %s", e)
    # réponse identique que le compte existe ou non
    return {"ok": True, "message": "Si un compte existe pour cette adresse, un e-mail vient d'être envoyé."}


@app.get("/api/auth/token/{token}")
def auth_token_info(token: str):
    t = auth.get_token(token)
    if not t:
        raise HTTPException(404, "Lien invalide ou expiré.")
    return {"purpose": t["purpose"], "email": t["email"], "name": t["name"]}


@app.post("/api/auth/accept")
def auth_accept(request: Request, body: dict = Body(...)):
    """Finalise une invitation (création du compte) ou une réinitialisation."""
    token = body.get("token") or ""
    t = auth.get_token(token)
    if not t:
        raise HTTPException(404, "Lien invalide ou expiré.")
    if t["purpose"] == "invite":
        uid = auth.create_user(t["email"], body.get("name") or t["name"], body.get("password", ""), bool(t["is_admin"]))
    else:
        uid = t["user_id"]
        u = auth.get_user(uid)
        if not u or not u["active"]:
            raise HTTPException(404, "Compte introuvable ou désactivé.")
        auth.set_password(uid, body.get("password", ""))
    auth.consume_token(token)
    return _login_response(request, uid)


# =========================================================== mon compte
@app.get("/api/me")
def me(u=User):
    return auth.get_user(u["id"])


@app.put("/api/me")
def me_update(body: dict = Body(...), u=User):
    name = (body.get("name") or "").strip()[:80]
    if name:
        db.execute("UPDATE users SET name=? WHERE id=?", (name, u["id"]))
    return auth.get_user(u["id"])


@app.post("/api/me/password")
def me_password(request: Request, body: dict = Body(...), u=User):
    auth.throttle("pw", u["id"])
    full = auth.find_by_email(u["email"])
    if not auth.verify_password(body.get("current") or "", full["password_hash"]):
        auth.record_failure("pw", u["id"])
        raise HTTPException(403, "Mot de passe actuel incorrect.")
    auth.set_password(u["id"], body.get("new") or "")
    return _login_response(request, u["id"])  # les autres sessions sont fermées


@app.get("/api/export")
def export(u=User):
    payload = {t: db.rows(f"SELECT * FROM {t} WHERE user_id=?", (u["id"],)) for t in db.EXPORT_TABLES}
    payload["loan_rows"] = db.rows("SELECT lr.* FROM loan_rows lr JOIN loans l ON l.id=lr.loan_id WHERE l.user_id=?",
                                   (u["id"],))
    payload["compte"] = auth.get_user(u["id"])
    return JSONResponse(payload, headers={
        "Content-Disposition": f"attachment; filename=impots-sauvegarde-{date.today()}.json"})


# =========================================================== administration
@app.get("/api/admin/users")
def admin_users(a=Admin):
    users = db.rows(f"SELECT {auth.PUBLIC_FIELDS} FROM users ORDER BY name COLLATE NOCASE")
    invites = db.rows("SELECT email, name, is_admin, created_at, expires_at FROM tokens "
                      "WHERE purpose='invite' AND used_at IS NULL AND expires_at > ? ORDER BY created_at DESC",
                      (db.now(),))
    return {"users": users, "invites": invites, "smtp": mailer.enabled(), "public_url": mailer.public_url()}


def _deliver(kind: str, request: Request, email: str, name: str, token: str, inviter: str) -> dict:
    link = f"{_base_url(request)}/?{'invite' if kind == 'invite' else 'reset'}={token}"
    if mailer.enabled():
        try:
            (mailer.invite_mail(email, name, inviter, link) if kind == "invite"
             else mailer.reset_mail(email, name, link))
            return {"sent": True}
        except Exception as e:  # noqa: BLE001
            log.error("Envoi d'e-mail impossible : %s", e)
            return {"sent": False, "link": link, "error": f"Envoi impossible : {e}"}
    return {"sent": False, "link": link}


@app.post("/api/admin/invite")
def admin_invite(request: Request, body: dict = Body(...), a=Admin):
    email = auth.normalize_email(body.get("email", ""))
    if auth.find_by_email(email):
        raise HTTPException(409, "Un compte existe déjà avec cette adresse.")
    name = (body.get("name") or "").strip()[:80]
    token = auth.create_token("invite", email=email, name=name, is_admin=bool(body.get("is_admin")),
                              created_by=a["id"])
    return _deliver("invite", request, email, name, token, a["name"] or a["email"])


@app.delete("/api/admin/invites/{email}")
def admin_cancel_invite(email: str, a=Admin):
    db.execute("DELETE FROM tokens WHERE purpose='invite' AND email=? AND used_at IS NULL", (email,))
    return {"ok": True}


@app.post("/api/admin/users/{uid}/reset")
def admin_reset(uid: int, request: Request, a=Admin):
    u = auth.get_user(uid)
    if not u:
        raise HTTPException(404, "Compte introuvable.")
    token = auth.create_token("reset", email=u["email"], user_id=uid, created_by=a["id"])
    return _deliver("reset", request, u["email"], u["name"], token, a["name"])


@app.patch("/api/admin/users/{uid}")
def admin_update(uid: int, body: dict = Body(...), a=Admin):
    u = auth.get_user(uid)
    if not u:
        raise HTTPException(404, "Compte introuvable.")
    if uid == a["id"] and (body.get("active") is False or body.get("is_admin") is False):
        raise HTTPException(400, "Tu ne peux pas te retirer tes propres droits.")
    if "active" in body:
        db.execute("UPDATE users SET active=? WHERE id=?", (int(bool(body["active"])), uid))
        if not body["active"]:
            db.execute("DELETE FROM sessions WHERE user_id=?", (uid,))
    if "is_admin" in body:
        db.execute("UPDATE users SET is_admin=? WHERE id=?", (int(bool(body["is_admin"])), uid))
    return auth.get_user(uid)


@app.delete("/api/admin/users/{uid}")
def admin_delete(uid: int, a=Admin):
    if uid == a["id"]:
        raise HTTPException(400, "Tu ne peux pas supprimer ton propre compte.")
    # ON DELETE CASCADE supprime sessions, profils, scénarios, prélèvements, ajustements
    if not db.execute_count("DELETE FROM users WHERE id=?", (uid,)):
        raise HTTPException(404, "Compte introuvable.")
    db.execute("DELETE FROM tokens WHERE user_id=?", (uid,))
    return {"ok": True}


# =========================================================== paramètres
@app.get("/api/years")
def years(u=User):
    cur = date.today().year
    ys = sorted(set(params.years()) | {cur, cur + 1})
    return {"years": ys, "current": cur, "next": cur + 1, "last_update": db.get_setting("last_update")}


@app.get("/api/params/{year}")
def get_params(year: int, u=User):
    return params.describe(year, u["id"])


@app.put("/api/params/{year}/{key}")
def put_param(year: int, key: str, body: dict = Body(...), u=User):
    if key not in LABELS or key in ("bareme", "pas_grille_metropole", "pas_grille_date"):
        raise HTTPException(400, "Paramètre non modifiable.")
    v = body.get("value")
    if v is not None and not isinstance(v, (int, float)):
        raise HTTPException(400, "Valeur numérique attendue.")
    params.set_override(year, key, v, u["id"])
    return params.describe(year, u["id"])


@app.post("/api/update")
def update_now(a=Admin):
    return updater.run_all()


@app.get("/api/update/log")
def update_log(u=User):
    return db.rows("SELECT * FROM update_log ORDER BY id DESC LIMIT 50")


# =========================================================== simulation
def _profile(year: int, uid: int) -> dict:
    r = db.rows("SELECT data FROM profiles WHERE year=? AND user_id=?", (year, uid))
    return {**DEFAULT_PROFILE, **(json.loads(r[0]["data"]) if r else {})}


def _clean(body: dict) -> dict:
    return {k: body[k] for k in DEFAULT_PROFILE if k in body}


def _effective(profile: dict, year: int, uid: int) -> dict:
    """Si « utiliser mes biens » est coché, loyers/charges/intérêts viennent de l'onglet Immobilier."""
    if not profile.get("foncier_auto"):
        return profile
    p, _ = params.resolve(year, uid)
    t = immo.totals(uid, year, p["micro_foncier_taux"])
    if not t["nb"]:
        return profile
    return {**profile, "loyers": t["loyers"], "charges": t["charges"], "interets": t["interets"]}


@app.get("/api/profile/{year}")
def get_profile(year: int, u=User):
    return _profile(year, u["id"])


@app.put("/api/profile/{year}")
def put_profile(year: int, body: dict = Body(...), u=User):
    # fusion avec l'existant : un champ absent du formulaire n'est pas remis à zéro
    db.execute("INSERT OR REPLACE INTO profiles(user_id,year,data) VALUES(?,?,?)",
               (u["id"], year, json.dumps({**_profile(year, u["id"]), **_clean(body)})))
    return _profile(year, u["id"])


@app.post("/api/simulate/{year}")
def simulate(year: int, body: dict = Body(...), u=User):
    p, _ = params.resolve(year, u["id"])
    eff = _effective({**DEFAULT_PROFILE, **_clean(body)}, year, u["id"])
    return {**engine.calculer(eff, p), "entrees_effectives": {k: eff.get(k) for k in ("loyers", "charges", "interets")}}


@app.get("/api/scenarios")
def list_scenarios(u=User):
    return [{**r, "data": json.loads(r["data"])}
            for r in db.rows("SELECT id, name, data, position FROM scenarios WHERE user_id=? ORDER BY position, id",
                             (u["id"],))]


@app.post("/api/scenarios")
def save_scenarios(body: list = Body(...), u=User):
    db.execute("DELETE FROM scenarios WHERE user_id=?", (u["id"],))
    for i, s in enumerate(body[:5]):
        db.execute("INSERT INTO scenarios(user_id,name,data,position) VALUES(?,?,?,?)",
                   (u["id"], (s.get("name") or f"Scénario {i + 1}")[:60], json.dumps(_clean(s.get("data", {}))), i))
    return list_scenarios(u)


# =========================================================== prélèvements
@app.get("/api/pas/{year}")
def pas_get(year: int, u=User):
    return {"lines": pas.lines(year, u["id"]),
            "summary": pas.summary(year, _effective(_profile(year, u["id"]), year, u["id"]), u["id"]),
            "kinds": pas.KINDS}


@app.post("/api/pas/{year}/lines")
def pas_add(year: int, body: dict = Body(...), u=User):
    if not 1 <= int(body.get("month", 0)) <= 12:
        raise HTTPException(400, "mois invalide")
    if body.get("kind", "retenue") not in pas.KINDS:
        raise HTTPException(400, "type invalide")
    pas.add_line({**body, "year": year}, u["id"])
    return pas_get(year, u)


@app.delete("/api/pas/lines/{line_id}")
def pas_delete(line_id: int, u=User):
    if not pas.delete_line(line_id, u["id"]):
        raise HTTPException(404, "Ligne introuvable.")
    return {"ok": True}


@app.post("/api/pas/import-csv")
async def pas_import(file: UploadFile = File(...), u=User):
    raw = await file.read()
    if len(raw) > 2 * 1024 * 1024:
        raise HTTPException(413, "fichier trop volumineux")
    try:
        content = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        content = raw.decode("latin-1")
    ls = [l for l in pas.parse_csv(content) if 1 <= l["month"] <= 12 and l["kind"] in pas.KINDS]
    for l in ls:
        pas.add_line(l, u["id"])
    return {"imported": len(ls)}


@app.post("/api/pas/parse-payslip")
async def pas_parse(file: UploadFile = File(...), u=User):
    data = await file.read()
    if len(data) > 15 * 1024 * 1024:
        raise HTTPException(413, "fichier trop volumineux")
    try:
        return pas.parse_payslip_pdf(data)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, "PDF illisible.") from e


@app.get("/api/pas/taux-neutre/{year}")
def taux_neutre(year: int, base: float, u=User):
    p, _ = params.resolve(year, u["id"])
    return {"base": base, "taux": engine.taux_neutre(base, p["pas_grille_metropole"]),
            "grille_date": p.get("pas_grille_date")}


# =========================================================== préparer l'année suivante
@app.post("/api/prepare/{year}")
def prepare_year(year: int, body: dict = Body(...), u=User):
    """Prépare la simulation de « year » à partir de celle de « source » (par défaut year-1)."""
    uid = u["id"]
    src = int(body.get("source") or year - 1)
    if src == year:
        raise HTTPException(400, "Choisis une année source différente.")
    sal = 1 + immo._f(body.get("salaires_pct")) / 100
    loy = 1 + immo._f(body.get("loyers_pct")) / 100
    overwrite = bool(body.get("overwrite"))
    has_target = bool(db.rows("SELECT 1 FROM profiles WHERE user_id=? AND year=?", (uid, year)))
    target_years = db.rows("SELECT COUNT(*) n FROM property_years WHERE user_id=? AND year=?", (uid, year))[0]["n"]
    if (has_target or target_years) and not overwrite:
        raise HTTPException(409, f"Une simulation {year} existe déjà : confirme pour la remplacer.")
    done = []
    # 1. situation
    prof = _profile(src, uid)
    p_src, _ = params.resolve(src, uid)
    sim = engine.calculer(_effective(prof, src, uid), p_src)
    new = dict(prof)
    for k in ("salaire1", "salaire2", "autres"):
        new[k] = round(immo._f(prof.get(k)) * sal)
    for k in ("loyers", "meuble_recettes"):
        new[k] = round(immo._f(prof.get(k)) * loy)
    # déficits fonciers non utilisés : ceux de l'année source + reliquat des antérieurs
    new["deficits_anterieurs"] = round(sim["deficit_reporte"] + max(
        0.0, immo._f(prof.get("deficits_anterieurs")) - sim["deficit_anterieur_impute"]))
    new["avance_credits"] = 0
    # CSG déductible l'année suivante sur les revenus du patrimoine de l'année source (case 6DE)
    new["csg_deductible"] = round(sim["csg_deductible_n1"])
    db.execute("INSERT OR REPLACE INTO profiles(user_id,year,data) VALUES(?,?,?)", (uid, year, json.dumps(new)))
    def _pc(x):
        return f"{(x - 1) * 100:+.1f} %".replace(".", ",").replace(",0 %", " %")
    done.append(f"situation {src} recopiée (salaires {_pc(sal)}, loyers {_pc(loy)})")
    if new["csg_deductible"]:
        done.append(f"{new['csg_deductible']:.0f} € de CSG déductible reportés (case 6DE)")
    if new["deficits_anterieurs"]:
        done.append(f"{new['deficits_anterieurs']:.0f} € de déficit foncier reporté")
    # 2. biens : loyers et charges récurrentes
    n = 0
    for b in immo.list_properties(uid):
        y = immo.get_year(b["id"], src, uid)
        if not any(y.values()):
            continue
        ny = {**y, "loyers": round(y["loyers"] * loy, 2), "frais_emprunt": 0.0}
        if not body.get("copier_travaux"):
            ny["travaux"] = 0.0
        immo.save_year(b["id"], year, uid, ny)
        n += 1
    if n:
        done.append(f"loyers et charges de {n} bien(s) repris" + ("" if body.get("copier_travaux") else " (hors travaux)"))
    return {"ok": True, "done": done, "profile": _profile(year, uid)}


@app.get("/api/compare/{y1}/{y2}")
def compare_years(y1: int, y2: int, u=User):
    out = {}
    for y in (y1, y2):
        p, meta = params.resolve(y, u["id"])
        eff = _effective(_profile(y, u["id"]), y, u["id"])
        r = engine.calculer(eff, p)
        out[str(y)] = {**r, "provisional": bool(meta["bareme"].get("provisional")),
                       "indexation": p.get("indexation_provisoire_pct", 0),
                       "saved": bool(db.rows("SELECT 1 FROM profiles WHERE user_id=? AND year=?", (u["id"], y)))}
    return out


# =========================================================== optimisation
@app.post("/api/optim/{year}")
def optim_run(year: int, body: dict = Body(...), u=User):
    uid = u["id"]
    p, _ = params.resolve(year, uid)
    p_prec, _ = params.resolve(year - 1, uid)
    prof = _effective(_profile(year, uid), year, uid)
    has_prec = bool(db.rows("SELECT 1 FROM profiles WHERE user_id=? AND year=?", (uid, year - 1)))
    prof_prec = _profile(year - 1, uid) if has_prec else None
    levers = {k: prof.get(k, 0) for k in optim.LEVERS if k != "travaux_supp"}
    levers.update({k: v for k, v in (body.get("levers") or {}).items() if k in optim.LEVERS})
    opts = {"per_plafond1": prof.get("per_plafond1"), "per_plafond2": prof.get("per_plafond2"),
            "mutualisation": prof.get("per_mutualisation"), **(body.get("opts") or {})}
    out = optim.analyse(prof, p, p_prec, prof_prec, levers, opts)
    out["levers"] = levers
    out["opts"] = opts
    out["forfait_10"] = {"1": engine.abattement_10(immo._f(prof.get("salaire1")), p),
                         "2": engine.abattement_10(immo._f(prof.get("salaire2")), p)}
    out["saved"] = bool(db.rows("SELECT 1 FROM profiles WHERE user_id=? AND year=?", (uid, year)))
    out["profil"] = {k: prof.get(k) for k in ("situation", "enfants", "salaire1", "salaire2", "foncier_regime", "loyers")}
    return out


@app.post("/api/optim/{year}/apply")
def optim_apply(year: int, body: dict = Body(...), u=User):
    prof = _profile(year, u["id"])
    lev = {k: immo._f(v) for k, v in (body.get("levers") or {}).items() if k in optim.LEVERS and k != "travaux_supp"}
    opts = body.get("opts") or {}
    prof.update(lev)
    prof.update({"per_plafond1": immo._f(opts.get("per_plafond1")), "per_plafond2": immo._f(opts.get("per_plafond2")),
                 "per_mutualisation": bool(opts.get("mutualisation"))})
    db.execute("INSERT OR REPLACE INTO profiles(user_id,year,data) VALUES(?,?,?)", (u["id"], year, json.dumps(prof)))
    return _profile(year, u["id"])


# =========================================================== immobilier
@app.get("/api/immo/{year}")
def immo_get(year: int, u=User):
    p, _ = params.resolve(year, u["id"])
    t = immo.totals(u["id"], year, p["micro_foncier_taux"])
    for b in t["biens"]:
        b["prets"] = immo.list_loans(b["id"], u["id"])
        b["bien"] = next(x for x in immo.list_properties(u["id"]) if x["id"] == b["id"])
    return {**t, "charges_def": immo.CHARGES, "micro_taux": p["micro_foncier_taux"],
            "micro_plafond": p["micro_foncier_plafond"]}


@app.post("/api/immo/properties")
def immo_add(body: dict = Body(...), u=User):
    if len(immo.list_properties(u["id"])) >= 20:
        raise HTTPException(400, "20 biens maximum.")
    return immo.save_property(u["id"], body)


@app.put("/api/immo/properties/{pid}")
def immo_update(pid: int, body: dict = Body(...), u=User):
    return immo.save_property(u["id"], body, pid)


@app.delete("/api/immo/properties/{pid}")
def immo_delete(pid: int, u=User):
    immo.delete_property(u["id"], pid)
    return {"ok": True}


@app.put("/api/immo/properties/{pid}/year/{year}")
def immo_year(pid: int, year: int, body: dict = Body(...), u=User):
    return immo.save_year(pid, year, u["id"], body)


def _preview(rows: list[dict], warnings: list[str], extra: dict | None = None) -> dict:
    years: dict[int, dict] = {}
    for r in rows:
        y = years.setdefault(int(r["date"][:4]), {"year": int(r["date"][:4]), "capital": 0.0, "interets": 0.0,
                                                  "assurance": 0.0, "echeances": 0})
        y["capital"] += r["capital"]; y["interets"] += r["interets"]; y["assurance"] += r["assurance"]
        y["echeances"] += 1
    return {"rows": rows, "warnings": warnings, "par_annee": [years[k] for k in sorted(years)], **(extra or {})}


@app.post("/api/immo/properties/{pid}/loans/parse")
async def immo_parse(pid: int, request: Request, file: UploadFile = File(...), u=User):
    immo._own(pid, u["id"])
    data = await file.read()
    if len(data) > 10 * 1024 * 1024:
        raise HTTPException(413, "fichier trop volumineux")
    premiere = request.query_params.get("premiere") or None
    try:
        r = immo.parse_amortization(file.filename or "", data, premiere)
    except HTTPException:
        raise
    except Exception as e:  # noqa: BLE001
        log.warning("Lecture du tableau impossible : %s", e)
        raise HTTPException(400, "Fichier illisible (formats acceptés : Excel .xlsx, CSV, PDF).") from e
    return _preview(r["rows"], r["warnings"], {"columns": r["columns"], "needs_start_date": r["needs_start_date"],
                                               "filename": file.filename})


@app.post("/api/immo/properties/{pid}/loans/generate")
def immo_generate(pid: int, body: dict = Body(...), u=User):
    immo._own(pid, u["id"])
    rows = immo.generate_schedule(immo._f(body.get("capital")), immo._f(body.get("taux")),
                                  int(immo._f(body.get("duree_mois"))), str(body.get("premiere") or ""),
                                  immo._f(body.get("assurance_mensuelle")), int(immo._f(body.get("differe_mois"))))
    return _preview(rows, [])


@app.post("/api/immo/properties/{pid}/loans")
def immo_save_loan(pid: int, body: dict = Body(...), u=User):
    rows = body.get("rows") or []
    if not isinstance(rows, list) or not 0 < len(rows) <= 1200:
        raise HTTPException(400, "Tableau invalide.")
    clean = []
    for r in rows:
        d = immo.parse_date(r.get("date"))
        if not d:
            raise HTTPException(400, "Date invalide dans le tableau.")
        clean.append({"date": d.isoformat(), "capital": immo._f(r.get("capital")), "interets": immo._f(r.get("interets")),
                      "assurance": immo._f(r.get("assurance")),
                      "crd": None if r.get("crd") in (None, "") else immo._f(r.get("crd"))})
    immo.save_loan(pid, u["id"], body.get("name") or "Prêt", body.get("source") or "fichier",
                   body.get("filename") or "", clean)
    return {"ok": True, "prets": immo.list_loans(pid, u["id"])}


@app.delete("/api/immo/loans/{lid}")
def immo_delete_loan(lid: int, u=User):
    immo.delete_loan(lid, u["id"])
    return {"ok": True}


# =========================================================== budget mensuel consolidé
@app.get("/api/budget/{year}")
def budget(year: int, u=User):
    uid = u["id"]
    p, _ = params.resolve(year, uid)
    prof = _effective(_profile(year, uid), year, uid)
    avec = engine.calculer(prof, p)
    sans = engine.calculer({**prof, "loyers": 0, "charges": 0, "interets": 0, "deficits_anterieurs": 0}, p)
    ir_foncier = avec["impot_du"] - sans["impot_du"]          # impôt attribuable aux revenus fonciers
    acompte_annuel = max(0.0, ir_foncier + avec["ps_foncier"])
    t = immo.totals(uid, year, p["micro_foncier_taux"])

    lines = pas.lines(year, uid)
    reel_ret = {m: sum(l["amount"] for l in lines if l["month"] == m and l["kind"] == "retenue") for m in range(1, 13)}
    reel_aco = {m: sum(l["amount"] for l in lines if l["month"] == m and l["kind"] == "acompte") for m in range(1, 13)}
    has_ret = any(reel_ret.values())
    has_aco = any(reel_aco.values())
    est_ret = max(0.0, sans["impot_du"] - sans["credits"]) / 12 if sans["impot_du"] else 0.0

    tf_mois = {m: 0.0 for m in range(1, 13)}
    pret_mois = {m: 0.0 for m in range(1, 13)}
    for b in t["biens"]:
        for x in b["taxe_fonciere"]["mensualites"]:
            tf_mois[x["month"]] += x["montant"]
        for m, v in b["pret"]["par_mois"].items():
            pret_mois[int(m)] += v
    loyers_mois = t["loyers"] / 12

    mois = []
    for m in range(1, 13):
        ret = reel_ret[m] if (has_ret and reel_ret[m]) else (0.0 if has_ret and m <= max(l["month"] for l in lines) else est_ret)
        aco = reel_aco[m] if (has_aco and reel_aco[m]) else (0.0 if has_aco else acompte_annuel / 12)
        fiscal = ret + aco + tf_mois[m]
        mois.append({"month": m, "retenue": ret, "retenue_reelle": bool(has_ret and reel_ret[m]),
                     "acompte": aco, "acompte_reel": bool(has_aco and reel_aco[m]),
                     "taxe_fonciere": tf_mois[m], "total_fiscal": fiscal,
                     "pret": pret_mois[m], "loyers": loyers_mois})
    tot = {k: sum(x[k] for x in mois) for k in ("retenue", "acompte", "taxe_fonciere", "total_fiscal", "pret", "loyers")}
    summ = pas.summary(year, prof, uid)
    return {"year": year, "mois": mois, "totaux": tot,
            "impot": {"total": avec["impot_final"], "salaires": sans["impot_du"], "foncier": ir_foncier,
                      "ps_foncier": avec["ps_foncier"], "acompte_annuel": acompte_annuel},
            "solde_septembre": summ["solde_estime"] if lines else None,
            "biens": [{"name": b["name"], "taxe_fonciere": b["taxe_fonciere"], "tresorerie": b["tresorerie"],
                       "loyers": b["loyers"]} for b in t["biens"]],
            "foncier_auto": bool(prof.get("foncier_auto"))}


@app.api_route("/api/{rest:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
def api_404(rest: str):
    return Response(status_code=404)


app.mount("/", StaticFiles(directory=Path(__file__).parent / "static", html=True), name="static")
