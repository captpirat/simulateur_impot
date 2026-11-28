from __future__ import annotations

import json
from contextlib import asynccontextmanager
import logging
from datetime import date
from pathlib import Path

from fastapi import Body, Depends, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from . import auth, db, engine, mailer, params, pas, updater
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
    payload = {t: db.rows(f"SELECT * FROM {t} WHERE user_id=?", (u["id"],)) for t in db.PRIVATE_TABLES}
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
    ys = params.years()
    cur = date.today().year
    if cur not in ys:
        ys.append(cur)
    return {"years": sorted(ys), "current": cur, "last_update": db.get_setting("last_update")}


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


@app.get("/api/profile/{year}")
def get_profile(year: int, u=User):
    return _profile(year, u["id"])


@app.put("/api/profile/{year}")
def put_profile(year: int, body: dict = Body(...), u=User):
    db.execute("INSERT OR REPLACE INTO profiles(user_id,year,data) VALUES(?,?,?)",
               (u["id"], year, json.dumps({**DEFAULT_PROFILE, **_clean(body)})))
    return _profile(year, u["id"])


@app.post("/api/simulate/{year}")
def simulate(year: int, body: dict = Body(...), u=User):
    p, _ = params.resolve(year, u["id"])
    return engine.calculer({**DEFAULT_PROFILE, **_clean(body)}, p)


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
    return {"lines": pas.lines(year, u["id"]), "summary": pas.summary(year, _profile(year, u["id"]), u["id"]),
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


@app.api_route("/api/{rest:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
def api_404(rest: str):
    return Response(status_code=404)


app.mount("/", StaticFiles(directory=Path(__file__).parent / "static", html=True), name="static")
