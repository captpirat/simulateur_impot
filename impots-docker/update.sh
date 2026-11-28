#!/usr/bin/env bash
# Met à jour le simulateur : sauvegarde de la base, récupération du code (git pull),
# reconstruction de l'image, redémarrage, vérification de santé, puis
# rafraîchissement des paramètres fiscaux officiels.
#
# Usage : ./update.sh [options]
#   --no-backup   ne pas sauvegarder la base avant la mise à jour
#   --no-pull     ne pas faire de git pull (reconstruit le code local tel quel)
#   --no-params   ne pas relancer la mise à jour des paramètres officiels
#   --prune       supprimer ensuite les images Docker « dangling » (sans tag)
#   -h, --help    afficher cette aide
#
# Configuration (port, dossier de données, mot de passe…) : fichier .env.
# Au premier lancement, .env est créé à partir de .env.example.
set -Eeuo pipefail

cd "$(dirname "$(readlink -f "$0")")"

BACKUP=1 PULL=1 PARAMS=1 PRUNE=0
SERVICE=impots

for arg in "$@"; do
  case "$arg" in
    --no-backup) BACKUP=0 ;;
    --no-pull) PULL=0 ;;
    --no-params) PARAMS=0 ;;
    --prune) PRUNE=1 ;;
    -h|--help) sed -n '2,14p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "Option inconnue : $arg (voir --help)" >&2; exit 2 ;;
  esac
done

if [ -t 1 ]; then B=$'\e[1m' G=$'\e[32m' Y=$'\e[33m' R=$'\e[31m' N=$'\e[0m'; else B='' G='' Y='' R='' N=''; fi
step() { echo "${B}==> $*${N}"; }
ok()   { echo "${G}✔ $*${N}"; }
warn() { echo "${Y}⚠ $*${N}"; }
die()  { echo "${R}✘ $*${N}" >&2; exit 1; }
trap 'die "Échec à la ligne $LINENO. Rien n’a été supprimé ; la sauvegarde éventuelle est dans $DATA_DIR/backups/."' ERR
DATA_DIR=./data

# --- configuration (.env)
if [ ! -f .env ]; then
  cp .env.example .env
  chmod 600 .env
  warn "Fichier .env créé à partir de .env.example."
  echo "  Choisis au moins le PORT (et si possible PUBLIC_URL et SMTP_*), puis relance ./update.sh :"
  echo "    nano $(pwd)/.env"
  exit 0
fi
# Lecture simple de .env (KEY=VALUE), sans exécuter son contenu
env_get() {
  local line v
  line=$(grep -E "^[[:space:]]*$1=" .env | tail -n1) || true
  v=${line#*=}
  v=$(printf '%s' "$v" | sed -E 's/[[:space:]]+#.*$//; s/^[[:space:]]+//; s/[[:space:]]+$//')
  v=${v#\"}; v=${v%\"}; v=${v#\'}; v=${v%\'}
  echo "${v:-$2}"
}
PORT=$(env_get PORT 8080)
BIND_ADDRESS=$(env_get BIND_ADDRESS 0.0.0.0)
DATA_DIR=$(env_get DATA_DIR ./data)
KEEP_BACKUPS="${KEEP_BACKUPS:-$(env_get KEEP_BACKUPS 10)}"
[[ "$PORT" =~ ^[0-9]+$ ]] && [ "$PORT" -ge 1 ] && [ "$PORT" -le 65535 ] || die "PORT invalide dans .env : '$PORT'"
mkdir -p "$DATA_DIR"

# --- docker compose (plugin) ou docker-compose (ancien binaire)
if docker compose version >/dev/null 2>&1; then DC=(docker compose)
elif command -v docker-compose >/dev/null 2>&1; then DC=(docker-compose)
else die "docker compose introuvable."; fi

running() { [ -n "$("${DC[@]}" ps -q --status running "$SERVICE" 2>/dev/null)" ]; }

# --- 1. sauvegarde
if [ "$BACKUP" = 1 ] && [ -f "$DATA_DIR/impots.db" ]; then
  step "Sauvegarde de la base"
  mkdir -p "$DATA_DIR/backups"
  name="impots-$(date +%Y%m%d-%H%M%S).db"
  if running; then
    # Copie cohérente via l'API de sauvegarde SQLite, même pendant que l'app tourne
    "${DC[@]}" exec -T "$SERVICE" python -c \
      "import sqlite3,sys; s=sqlite3.connect('/data/impots.db'); d=sqlite3.connect(sys.argv[1]); s.backup(d); d.close()" \
      "/data/backups/$name"
  else
    cp -p "$DATA_DIR/impots.db" "$DATA_DIR/backups/$name"
  fi
  ok "$DATA_DIR/backups/$name"
  # rotation : on garde les KEEP_BACKUPS plus récentes
  mapfile -t old < <(ls -1t "$DATA_DIR"/backups/impots-*.db 2>/dev/null | tail -n +"$((KEEP_BACKUPS + 1))")
  if [ "${#old[@]}" -gt 0 ]; then rm -f -- "${old[@]}"; echo "  ${#old[@]} ancienne(s) sauvegarde(s) retirée(s)"; fi
fi

# --- 2. code
if [ "$PULL" = 1 ]; then
  step "Récupération du code (git pull)"
  git rev-parse --is-inside-work-tree >/dev/null 2>&1 || die "Ce dossier n'est pas un dépôt git (utilise --no-pull)."
  if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
    git status --short --untracked-files=no
    die "Modifications locales non commitées : commit/stash-les, ou relance avec --no-pull."
  fi
  before=$(git rev-parse HEAD)
  git pull --ff-only
  after=$(git rev-parse HEAD)
  if [ "$before" = "$after" ]; then ok "Déjà à jour ($(git log -1 --format='%h %s'))"
  else ok "Mis à jour :"; git log --oneline "$before..$after" | sed 's/^/   /'; fi
fi

# --- 3. port libre ?
current_port=$("${DC[@]}" port "$SERVICE" 8000 2>/dev/null | awk -F: '{print $NF}' | head -1 || true)
if [ -f compose.override.yaml ] && grep -q '!reset' compose.override.yaml; then
  :  # pas de port publié (reverse proxy)
elif [ "$current_port" != "$PORT" ]; then
  in_use=""
  if command -v ss >/dev/null 2>&1; then
    ss -Hltn "sport = :$PORT" 2>/dev/null | grep -q . && in_use=1
  elif command -v nc >/dev/null 2>&1; then
    nc -z 127.0.0.1 "$PORT" 2>/dev/null && in_use=1
  fi
  if [ -n "$in_use" ]; then
    other=$(docker ps --format '{{.Names}}\t{{.Ports}}' | grep -E ":$PORT->" | cut -f1 | head -1 || true)
    die "Le port $PORT est déjà utilisé${other:+ par le conteneur « $other »}. Change PORT dans .env."
  fi
fi

# --- 4. image + redémarrage
step "Reconstruction de l'image"
"${DC[@]}" build --pull
step "Redémarrage du conteneur"
"${DC[@]}" up -d --remove-orphans

# --- 5. santé
step "Vérification de santé"
cid=$("${DC[@]}" ps -q "$SERVICE")
status=""
for _ in $(seq 1 30); do
  status=$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$cid" 2>/dev/null || echo "?")
  [ "$status" = "healthy" ] && break
  # healthcheck toutes les 60 s : on interroge aussi directement l'app
  if "${DC[@]}" exec -T "$SERVICE" python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/healthz',timeout=3)" >/dev/null 2>&1; then
    status=healthy; break
  fi
  sleep 2
done
if [ "$status" != "healthy" ]; then
  "${DC[@]}" logs --tail 40 "$SERVICE" || true
  die "Le conteneur ne répond pas (état : $status)."
fi
ok "Application en ligne"

# --- 6. paramètres officiels
if [ "$PARAMS" = 1 ]; then
  step "Mise à jour des paramètres fiscaux officiels"
  "${DC[@]}" exec -T "$SERVICE" python - <<'PY' || warn "Mise à jour des paramètres impossible (voir l'onglet Paramètres)."
from app import db, updater
db.init()
res = updater.run_all()
for src, r in res.items():
    if r.get("status") == "ok":
        ch = r.get("changes") or []
        print(f"  ✔ {src} : " + ("; ".join(ch) if ch else "à jour"))
    else:
        print(f"  ⚠ {src} : {r.get('message', r.get('status'))}")
PY
fi

# --- 7. premier démarrage : code d'installation
users=$("${DC[@]}" exec -T "$SERVICE" python -c "from app import db, auth; db.init(); print(auth.user_count())" 2>/dev/null || echo "?")
if [ "$users" = "0" ]; then
  code=$("${DC[@]}" logs "$SERVICE" 2>/dev/null | grep -o "Code d'installation : [0-9-]*" | tail -1 | awk '{print $NF}')
  echo
  echo "${B}Aucun compte n'existe encore.${N} Ouvre l'application et crée le compte administrateur"
  echo "avec le code d'installation : ${B}${code:-voir « docker compose logs $SERVICE »}${N}"
fi

# --- 8. nettoyage optionnel
if [ "$PRUNE" = 1 ]; then
  step "Suppression des images sans tag (dangling)"
  docker image prune -f
fi

port=$("${DC[@]}" port "$SERVICE" 8000 2>/dev/null | awk -F: '{print $NF}' | head -1 || true)
if [ -n "$port" ] && [ "$port" != "0" ]; then
  host=$([ "$BIND_ADDRESS" = "0.0.0.0" ] && (hostname -I 2>/dev/null | awk '{print $1}') || echo "$BIND_ADDRESS")
  ok "Terminé — http://${host:-localhost}:$port"
else
  ok "Terminé — accessible via ton reverse proxy (http://$(env_get CONTAINER_NAME impots):8000)"
fi
