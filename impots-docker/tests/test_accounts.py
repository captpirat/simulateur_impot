"""Comptes multiples : installation, invitations, e-mails, isolation des données."""
import email
import email.policy
import json
import os
import re
import socket
import sqlite3
import tempfile
import threading

import pytest
from fastapi.testclient import TestClient

H = {"X-Requested-With": "fetch"}
PW = "motdepasse-solide"


# ---------------------------------------------------------------- faux SMTP
class FakeSMTP(threading.Thread):
    """Serveur SMTP minimal (sans TLS) qui garde les messages reçus."""

    def __init__(self):
        super().__init__(daemon=True)
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(5)
        self.port = self.sock.getsockname()[1]
        self.messages = []

    def run(self):
        while True:
            try:
                c, _ = self.sock.accept()
            except OSError:
                return
            f = c.makefile("rwb")
            f.write(b"220 fake\r\n"); f.flush()
            data, in_data = [], False
            for raw in f:
                line = raw.decode("utf-8", "replace")
                if in_data:
                    if line in (".\r\n", ".\n"):
                        self.messages.append("".join(data)); data, in_data = [], False
                        f.write(b"250 ok\r\n"); f.flush()
                    else:
                        data.append(line)
                    continue
                cmd = line[:4].upper()
                if cmd == "EHLO":
                    f.write(b"250-fake\r\n250 8BITMIME\r\n")
                elif cmd == "DATA":
                    in_data = True; f.write(b"354 go\r\n")
                elif cmd == "QUIT":
                    f.write(b"221 bye\r\n"); f.flush(); break
                else:
                    f.write(b"250 ok\r\n")
                f.flush()
            c.close()


@pytest.fixture()
def env(monkeypatch):
    smtp = FakeSMTP(); smtp.start()
    tmp = tempfile.mkdtemp()
    monkeypatch.setenv("DB_PATH", os.path.join(tmp, "a.db"))
    monkeypatch.setenv("AUTO_UPDATE", "0")
    monkeypatch.setenv("SMTP_HOST", "127.0.0.1")
    monkeypatch.setenv("SMTP_PORT", str(smtp.port))
    monkeypatch.setenv("SMTP_SECURITY", "none")
    monkeypatch.setenv("SMTP_FROM", "impots@famille.test")
    monkeypatch.setenv("PUBLIC_URL", "https://impots.famille.test")
    from app import auth, db
    monkeypatch.setattr(db, "DB_PATH", os.path.join(tmp, "a.db"))
    auth._setup_code = None
    auth._fail.clear()
    return smtp, tmp


def client():
    from app.main import app
    return TestClient(app)


def setup_admin(c):
    from app import auth
    code = auth.setup_code()
    r = c.post("/api/auth/setup", headers=H, json={"code": code, "email": "papa@famille.test",
                                                    "name": "Papa", "password": PW})
    assert r.status_code == 200, r.text
    return r.json()["user"]


def decoded(msg: str) -> str:
    """Corps texte de l'e-mail, décodé comme le ferait un client mail."""
    m = email.message_from_string(msg, policy=email.policy.default)
    return m["Subject"] + "\n" + m.get_body(preferencelist=("plain",)).get_content()


def link_from(msg: str) -> str:
    return re.search(r"https://impots\.famille\.test/\?(?:invite|reset)=[\w-]+", decoded(msg)).group(0)


def token_of(link: str) -> str:
    return link.split("=", 1)[1]


def invite(c, email, name, smtp):
    r = c.post("/api/admin/invite", headers=H, json={"email": email, "name": name})
    assert r.status_code == 200 and r.json()["sent"], r.text
    return link_from(smtp.messages[-1])


def accept(link, password=PW, name=None):
    c = client()
    r = c.post("/api/auth/accept", headers=H, json={"token": token_of(link), "password": password, "name": name})
    return c, r


# ---------------------------------------------------------------- tests
def test_setup_requires_code_and_only_once(env):
    with client() as c:
        st = c.get("/api/auth/status").json()
        assert st["needs_setup"] and not st["authenticated"]
        r = c.post("/api/auth/setup", headers=H, json={"code": "0000-0000", "email": "x@y.fr", "password": PW})
        assert r.status_code == 403
        u = setup_admin(c)
        assert u["is_admin"] and c.get("/api/auth/status").json()["authenticated"]
        r = c.post("/api/auth/setup", headers=H, json={"code": "x", "email": "z@y.fr", "password": PW})
        assert r.status_code == 409


def test_api_requires_login_and_csrf_header(env):
    with client() as c:
        assert c.get("/api/profile/2026").status_code == 401
        setup_admin(c)
        assert c.get("/api/profile/2026").status_code == 200
        assert c.put("/api/profile/2026", json={"salaire1": 1}).status_code == 403  # sans en-tête
        assert c.put("/api/profile/2026", headers=H, json={"salaire1": 1}).status_code == 200


def test_invitation_email_and_isolation(env):
    smtp, _ = env
    with client() as papa:
        setup_admin(papa)
        link = invite(papa, "lea@famille.test", "Léa", smtp)
        assert "choisir ton mot de passe" in decoded(smtp.messages[-1])
        assert "To: lea@famille.test" in smtp.messages[-1]

        papa.put("/api/profile/2026", headers=H, json={"salaire1": 55555})
        papa.post("/api/pas/2026/lines", headers=H, json={"month": 1, "amount": 321.0, "base": 4000})
        papa.post("/api/scenarios", headers=H, json=[{"name": "Secret papa", "data": {"salaire1": 1}}])
        papa.put("/api/params/2026/ps_foncier", headers=H, json={"value": 0.5})
        papa_line = papa.get("/api/pas/2026").json()["lines"][0]["id"]

        lea, r = accept(link, name="Léa")
        assert r.status_code == 200 and not r.json()["user"]["is_admin"]
        # le lien ne sert qu'une fois
        assert accept(link)[1].status_code == 404

        # Léa ne voit rien de Papa
        assert lea.get("/api/profile/2026").json()["salaire1"] == 0
        assert lea.get("/api/pas/2026").json()["lines"] == []
        assert lea.get("/api/scenarios").json() == []
        ps = {i["key"]: i for i in lea.get("/api/params/2026").json()["items"]}["ps_foncier"]
        assert ps["value"] == 0.172 and ps["source"] != "ajustement manuel"
        exp = lea.get("/api/export").json()
        assert "55555" not in json.dumps(exp) and exp["compte"]["email"] == "lea@famille.test"
        # et ne peut pas toucher aux données de Papa
        assert lea.delete(f"/api/pas/lines/{papa_line}", headers=H).status_code == 404
        assert len(papa.get("/api/pas/2026").json()["lines"]) == 1
        # ni à l'administration
        assert lea.get("/api/admin/users").status_code == 403
        assert lea.post("/api/admin/invite", headers=H, json={"email": "x@y.fr"}).status_code == 403
        assert lea.post("/api/update", headers=H).status_code == 403

        # ses propres données restent privées aussi
        lea.put("/api/profile/2026", headers=H, json={"salaire1": 31000})
        assert papa.get("/api/profile/2026").json()["salaire1"] == 55555


def test_forgot_password_flow(env):
    smtp, _ = env
    with client() as papa:
        setup_admin(papa)
        n = len(smtp.messages)
        r1 = papa.post("/api/auth/forgot", headers=H, json={"email": "inconnu@famille.test"})
        assert len(smtp.messages) == n  # pas d'e-mail pour une adresse inconnue…
        r2 = papa.post("/api/auth/forgot", headers=H, json={"email": "papa@famille.test"})
        assert r1.json() == r2.json()   # …mais même réponse (pas d'énumération)
        msg = smtp.messages[-1]
        assert "Réinitialisation" in decoded(msg)
        c2, r = accept(link_from(msg), password="nouveau-mot-de-passe")
        assert r.status_code == 200
        # l'ancienne session est fermée, l'ancien mot de passe ne marche plus
        assert papa.get("/api/me").status_code == 401
        bad = client().post("/api/auth/login", headers=H, json={"email": "papa@famille.test", "password": PW})
        assert bad.status_code == 401
        ok = client().post("/api/auth/login", headers=H,
                           json={"email": "papa@famille.test", "password": "nouveau-mot-de-passe"})
        assert ok.status_code == 200


def test_without_smtp_admin_gets_link(env, monkeypatch):
    monkeypatch.setenv("SMTP_HOST", "")
    with client() as papa:
        setup_admin(papa)
        r = papa.post("/api/admin/invite", headers=H, json={"email": "tom@famille.test"}).json()
        assert not r["sent"] and "invite=" in r["link"]
        assert papa.get("/api/auth/status").json()["forgot_enabled"] is False
        assert papa.post("/api/auth/forgot", headers=H, json={"email": "papa@famille.test"}).status_code == 400


def test_deactivate_and_delete_user(env):
    smtp, tmp = env
    with client() as papa:
        setup_admin(papa)
        lea, _ = accept(invite(papa, "lea@famille.test", "Léa", smtp))
        lea.post("/api/pas/2026/lines", headers=H, json={"month": 2, "amount": 50})
        uid = lea.get("/api/me").json()["id"]
        papa.patch(f"/api/admin/users/{uid}", headers=H, json={"active": False})
        assert lea.get("/api/me").status_code == 401
        assert client().post("/api/auth/login", headers=H,
                             json={"email": "lea@famille.test", "password": PW}).status_code == 401
        assert papa.delete(f"/api/admin/users/{uid}", headers=H).status_code == 200
        con = sqlite3.connect(os.path.join(tmp, "a.db"))
        assert con.execute("SELECT COUNT(*) FROM pas_lines WHERE user_id=?", (uid,)).fetchone()[0] == 0
        # l'admin ne peut ni se supprimer ni se retirer ses droits
        me = papa.get("/api/me").json()["id"]
        assert papa.delete(f"/api/admin/users/{me}", headers=H).status_code == 400
        assert papa.patch(f"/api/admin/users/{me}", headers=H, json={"is_admin": False}).status_code == 400


def test_login_throttling(env):
    with client() as c:
        setup_admin(c)
        x = client()
        codes = [x.post("/api/auth/login", headers=H, json={"email": "papa@famille.test", "password": "faux"}).status_code
                 for _ in range(9)]
        assert codes[:8] == [401] * 8 and codes[8] == 429


def test_password_policy(env):
    smtp, _ = env
    with client() as papa:
        setup_admin(papa)
        _, r = accept(invite(papa, "kid@famille.test", "Kid", smtp), password="court")
        assert r.status_code == 400


def test_legacy_single_user_data_is_claimed_by_first_admin(env):
    _, tmp = env
    path = os.path.join(tmp, "a.db")
    con = sqlite3.connect(path)  # base de la version 1 (sans comptes)
    con.executescript("""
      CREATE TABLE profiles (year INTEGER PRIMARY KEY, data TEXT);
      CREATE TABLE pas_lines (id INTEGER PRIMARY KEY AUTOINCREMENT, year INTEGER, month INTEGER,
        declarant TEXT, kind TEXT, base REAL, amount REAL, rate REAL, origin TEXT, note TEXT, created_at TEXT);
      INSERT INTO profiles VALUES (2026, '{"salaire1": 42000}');
      INSERT INTO pas_lines(year,month,declarant,kind,base,amount) VALUES (2026,1,'1','retenue',3000,210);""")
    con.commit(); con.close()
    with client() as c:
        setup_admin(c)
        assert c.get("/api/profile/2026").json()["salaire1"] == 42000
        assert c.get("/api/pas/2026").json()["lines"][0]["amount"] == 210


# ---------------------------------------------------------------- immobilier
def test_immo_flow_isolation_and_simulation(env):
    smtp, _ = env
    with client() as papa:
        setup_admin(papa)
        b = papa.post("/api/immo/properties", headers=H, json={"name": "Studio", "tf_annee": 2025,
                                                                "tf_montant": 900, "tf_teom": 100}).json()
        pid = b["id"]
        papa.put(f"/api/immo/properties/{pid}/year/2026", headers=H,
                 json={"loyers": 7200, "copro": 1200, "copro_recup": 400, "travaux": 500, "assurance_pno": 120})
        gen = papa.post(f"/api/immo/properties/{pid}/loans/generate", headers=H,
                        json={"capital": 120000, "taux": 3.5, "duree_mois": 240, "premiere": "2025-01-15",
                              "assurance_mensuelle": 15}).json()
        assert len(gen["rows"]) == 240
        assert papa.post(f"/api/immo/properties/{pid}/loans", headers=H,
                         json={"name": "Prêt", "source": "manuel", "rows": gen["rows"]}).status_code == 200
        d = papa.get("/api/immo/2026").json()
        bien = d["biens"][0]
        lig = {l["key"]: l["montant"] for l in bien["charges_lignes"]}
        i26 = sum(r["interets"] for r in gen["rows"] if r["date"].startswith("2026"))
        assert round(lig["interets"], 2) == round(i26, 2) and lig["assurance_emprunteur"] == 180
        assert lig["copro"] == 800 and lig["forfait"] == 20 and lig["taxe_fonciere"] == 800
        assert round(bien["charges"], 2) == round(sum(lig.values()), 2)

        # simulateur : « utiliser mes biens »
        r = papa.post("/api/simulate/2026", headers=H, json={"salaire1": 40000, "situation": "seul",
                                                             "foncier_regime": "reel", "foncier_auto": True}).json()
        assert r["entrees_effectives"]["loyers"] == 7200
        assert round(r["foncier_avant_plafond"], 2) == round(7200 - bien["charges"], 2)

        # budget mensuel : taxe foncière mensualisée (1/10 de 900 de janvier à octobre)
        papa.put("/api/profile/2026", headers=H, json={"salaire1": 40000, "situation": "seul",
                                                       "foncier_regime": "reel", "foncier_auto": True})
        bud = papa.get("/api/budget/2026").json()
        assert bud["mois"][0]["taxe_fonciere"] == 90 and bud["mois"][0]["pret"] > 0
        assert round(bud["totaux"]["taxe_fonciere"], 2) == 900

        # isolation : Léa ne voit ni ne touche le bien de Papa
        lea, _ = accept(invite(papa, "lea@famille.test", "Léa", smtp))
        assert lea.get("/api/immo/2026").json()["nb"] == 0
        assert lea.put(f"/api/immo/properties/{pid}", headers=H, json={"name": "x"}).status_code == 404
        assert lea.put(f"/api/immo/properties/{pid}/year/2026", headers=H, json={"loyers": 1}).status_code == 404
        assert lea.post(f"/api/immo/properties/{pid}/loans", headers=H,
                        json={"rows": gen["rows"][:2]}).status_code == 404
        loan_id = papa.get("/api/immo/2026").json()["biens"][0]["prets"][0]["id"]
        assert lea.delete(f"/api/immo/loans/{loan_id}", headers=H).status_code == 404
        assert lea.delete(f"/api/immo/properties/{pid}", headers=H).status_code == 404
        assert papa.get("/api/immo/2026").json()["nb"] == 1

        # export : les biens et le tableau sont inclus pour Papa
        exp = papa.get("/api/export").json()
        assert len(exp["properties"]) == 1 and len(exp["loan_rows"]) == 240

        # suppression du bien : prêts et lignes partent avec
        assert papa.delete(f"/api/immo/properties/{pid}", headers=H).status_code == 200
        assert papa.get("/api/export").json()["loan_rows"] == []


# ---------------------------------------------------------------- année N+1
def test_years_and_prepare_next_year(env):
    from datetime import date
    cur = date.today().year
    with client() as c:
        setup_admin(c)
        y = c.get("/api/years").json()
        assert y["current"] == cur and y["next"] == cur + 1 and cur + 1 in y["years"]
        # situation N avec un déficit foncier dont une part ne s'impute pas (intérêts)
        c.put(f"/api/profile/{cur}", headers=H, json={"situation": "seul", "salaire1": 40000,
              "foncier_regime": "reel", "loyers": 6000, "charges": 11000, "interets": 8000})
        b = c.post("/api/immo/properties", headers=H, json={"name": "T2"}).json()
        c.put(f"/api/immo/properties/{b['id']}/year/{cur}", headers=H,
              json={"loyers": 6000, "travaux": 3000, "copro": 900, "frais_emprunt": 800})
        r = c.post(f"/api/prepare/{cur + 1}", headers=H,
                   json={"source": cur, "salaires_pct": 2.5, "loyers_pct": 1}).json()
        p = c.get(f"/api/profile/{cur + 1}").json()
        assert p["salaire1"] == 41000 and p["loyers"] == 6060
        assert p["deficits_anterieurs"] == 2000  # part due aux intérêts, reportée
        yr = c.get(f"/api/immo/{cur + 1}").json()["biens"][0]["saisie"]
        assert yr["loyers"] == 6060 and yr["copro"] == 900 and yr["travaux"] == 0 and yr["frais_emprunt"] == 0
        # deuxième préparation : confirmation demandée
        assert c.post(f"/api/prepare/{cur + 1}", headers=H, json={"source": cur}).status_code == 409
        assert c.post(f"/api/prepare/{cur + 1}", headers=H,
                      json={"source": cur, "overwrite": True, "copier_travaux": True}).status_code == 200
        assert c.get(f"/api/immo/{cur + 1}").json()["biens"][0]["saisie"]["travaux"] == 3000

        # comparaison N / N+1 et indexation estimée du barème provisoire
        cmp0 = c.get(f"/api/compare/{cur}/{cur + 1}").json()
        assert cmp0[str(cur + 1)]["provisional"] and cmp0[str(cur + 1)]["saved"]
        c.put(f"/api/params/{cur + 1}/indexation_provisoire_pct", headers=H, json={"value": 2})
        par = {i["key"]: i for i in c.get(f"/api/params/{cur + 1}").json()["items"]}
        assert par["bareme"]["value"][1][0] > 11600 and "indexation estimée 2" in par["bareme"]["source"]
        cmp1 = c.get(f"/api/compare/{cur}/{cur + 1}").json()
        assert cmp1[str(cur + 1)]["impot_du"] < cmp0[str(cur + 1)]["impot_du"]  # barème relevé -> impôt plus bas
        # l'indexation de l'un ne touche pas les autres comptes
        from app import params as P
        autre = db_insert_user("autre@famille.test")
        assert P.resolve(cur + 1, autre)[0]["bareme"][1][0] == P.resolve(cur + 1)[0]["bareme"][1][0]
        assert P.resolve(cur + 1, autre)[0]["bareme"][1][0] < par["bareme"]["value"][1][0]


def db_insert_user(email):
    from app import db
    return db.execute("INSERT INTO users(email,name) VALUES(?,?)", (email, email))


# ---------------------------------------------------------------- optimisation
def test_optimisation_per_apply_and_isolation(env):
    smtp, _ = env
    from datetime import date
    y = date.today().year
    with client() as c:
        setup_admin(c)
        c.put(f"/api/profile/{y - 1}", headers=H, json={"situation": "couple", "salaire1": 60000, "salaire2": 30000})
        c.put(f"/api/profile/{y}", headers=H, json={"situation": "couple", "enfants": 2, "salaire1": 62000,
                                                     "salaire2": 31000, "foncier_regime": "micro", "loyers": 12000})
        o = c.post(f"/api/optim/{y}", headers=H, json={}).json()
        # plafond estimé sur les salaires N-1 : 10 % de (60 000 - 6 000) = 5 400
        assert o["per"]["plafonds"]["1"] == 5400 and o["per"]["source_revenus"] == "année précédente"
        assert o["per"]["estimations"]["2"]["plafond"] == round(0.1 * 47100)  # minimum 10 % du PASS
        o2 = c.post(f"/api/optim/{y}", headers=H, json={"levers": {"per1": 5000, "dons": 200},
                                                        "opts": {"per_plafond1": 9000}}).json()
        per = next(x for x in o2["detail"] if x["key"] == "per")
        assert per["gain"] > 0 and o2["per"]["plafonds"]["1"] == 9000 and o2["gain_total"] >= per["gain"]
        assert c.post(f"/api/optim/{y}", headers=H, json={"levers": {"per1": 20000}}).json()["alertes"]
        # appliquer -> le profil garde les leviers, et un enregistrement du simulateur ne les efface pas
        c.post(f"/api/optim/{y}/apply", headers=H, json={"levers": {"per1": 5000, "dons": 200},
                                                         "opts": {"per_plafond1": 9000, "mutualisation": True}})
        c.put(f"/api/profile/{y}", headers=H, json={"salaire1": 63000})
        p = c.get(f"/api/profile/{y}").json()
        assert p["per1"] == 5000 and p["dons"] == 200 and p["per_plafond1"] == 9000 and p["salaire1"] == 63000
        sim = c.post(f"/api/simulate/{y}", headers=H, json=p).json()
        assert sim["deduction_per"] == 5000 and sim["reduction_dons"] > 0
        # préparer N+1 reporte la CSG déductible (6,8 % des revenus fonciers nets : 12 000 × 70 %)
        c.post(f"/api/prepare/{y + 1}", headers=H, json={"source": y})
        assert c.get(f"/api/profile/{y + 1}").json()["csg_deductible"] == round(0.068 * 8400)
        # isolation
        lea, _ = accept(invite(c, "lea@famille.test", "Léa", smtp))
        assert lea.get(f"/api/profile/{y}").json()["per1"] == 0
        lea.post(f"/api/optim/{y}/apply", headers=H, json={"levers": {"per1": 1}})
        assert c.get(f"/api/profile/{y}").json()["per1"] == 5000
