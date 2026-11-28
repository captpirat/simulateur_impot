"""Envoi d'e-mails (SMTP) : invitations et réinitialisations de mot de passe."""
from __future__ import annotations

import html
import logging
import os
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr, make_msgid

log = logging.getLogger("mailer")


def cfg() -> dict:
    e = os.environ.get
    return {
        "host": e("SMTP_HOST", ""), "port": int(e("SMTP_PORT", "587") or 587),
        "user": e("SMTP_USER", ""), "password": e("SMTP_PASSWORD", ""),
        "security": (e("SMTP_SECURITY", "starttls") or "starttls").lower(),  # starttls | ssl | none
        "sender": e("SMTP_FROM", "") or e("SMTP_USER", ""),
        "sender_name": e("SMTP_FROM_NAME", "Mes impôts"),
    }


def enabled() -> bool:
    c = cfg()
    return bool(c["host"] and c["sender"])


def public_url() -> str:
    return (os.environ.get("PUBLIC_URL") or "").rstrip("/")


def send(to: str, subject: str, text: str, link: str | None = None, button: str | None = None):
    c = cfg()
    if not enabled():
        raise RuntimeError("SMTP non configuré")
    msg = EmailMessage()
    msg["From"] = formataddr((c["sender_name"], c["sender"]))
    msg["To"] = to
    msg["Subject"] = subject
    msg["Message-ID"] = make_msgid(domain=c["sender"].split("@")[-1])
    body = text + (f"\n\n{link}\n" if link else "") + "\n-- \nMes impôts (simulateur familial)\n"
    msg.set_content(body)
    paras = "".join(f"<p>{html.escape(p)}</p>" for p in text.split("\n\n"))
    btn = (f'<p><a href="{html.escape(link)}" style="display:inline-block;background:#2f5fd0;color:#fff;'
           f'padding:10px 18px;border-radius:8px;text-decoration:none;font-weight:600">{html.escape(button or link)}</a></p>'
           f'<p style="color:#666;font-size:12px">Lien direct : {html.escape(link)}</p>') if link else ""
    msg.add_alternative(f'<div style="font-family:system-ui,sans-serif;font-size:15px;color:#1b2333">{paras}{btn}</div>',
                        subtype="html")
    ctx = ssl.create_default_context()
    if c["security"] == "ssl":
        s = smtplib.SMTP_SSL(c["host"], c["port"], timeout=20, context=ctx)
    else:
        s = smtplib.SMTP(c["host"], c["port"], timeout=20)
    try:
        s.ehlo()
        if c["security"] == "starttls":
            s.starttls(context=ctx)
            s.ehlo()
        if c["user"]:
            s.login(c["user"], c["password"])
        s.send_message(msg)
    finally:
        try:
            s.quit()
        except Exception:  # noqa: BLE001
            pass
    log.info("E-mail « %s » envoyé", subject)


def invite_mail(to: str, name: str, inviter: str, link: str):
    send(to, "Ton accès au simulateur d'impôts familial",
         f"Bonjour {name or ''},\n\n{inviter} t'a créé un compte sur le simulateur d'impôts familial. "
         f"Clique sur le bouton ci-dessous pour choisir ton mot de passe. Le lien est valable 7 jours.\n\n"
         f"Tes données (revenus, prélèvements) ne sont visibles que par toi.",
         link, "Créer mon mot de passe")


def reset_mail(to: str, name: str, link: str):
    send(to, "Réinitialisation de ton mot de passe",
         f"Bonjour {name or ''},\n\nUne réinitialisation de mot de passe a été demandée pour ton compte. "
         f"Le lien ci-dessous est valable 2 heures. Si tu n'es pas à l'origine de cette demande, ignore ce message.",
         link, "Choisir un nouveau mot de passe")
