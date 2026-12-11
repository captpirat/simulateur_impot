# Mes impôts – simulateur IR & suivi du prélèvement à la source (Docker)

Version web auto-hébergée du classeur « Simulateur Impôt Revenu 2026 » :
mêmes règles de calcul, plus la mise à jour automatique des paramètres
officiels et le suivi de tes prélèvements à la source.

## Démarrage

```bash
./update.sh          # 1er lancement : crée .env et s'arrête
nano .env            # choisis PORT, PUBLIC_URL, SMTP_*, DATA_DIR…
./update.sh          # construit et démarre
```

L'application est ensuite sur `http://<ton-serveur>:<PORT>`.
Avant de démarrer, le script vérifie que le port est libre et indique quel
conteneur l'occupe s'il est déjà pris.

Au premier démarrage, `update.sh` affiche un **code d'installation** (il est
aussi dans `docker compose logs impots`). Ouvre l'application, saisis ce code
et crée ton compte : ce sera le compte administrateur. Si tu utilisais déjà
la version sans comptes, tes données lui sont rattachées automatiquement.

## Comptes et famille

- **Un compte par personne.** Chaque compte a sa propre situation, ses
  scénarios, ses prélèvements et ses ajustements de paramètres. Toutes les
  requêtes sont filtrées sur le compte connecté : personne ne peut lire ni
  modifier les données d'un autre, administrateur compris (dans l'application).
  Seuls les paramètres fiscaux officiels, publics, sont communs.
- **Invitations** (onglet Administration) : tu saisis le prénom et l'e-mail,
  la personne reçoit un lien valable 7 jours pour choisir son mot de passe.
  Sans serveur d'e-mail, le lien s'affiche et tu le transmets toi-même.
- **Mot de passe oublié** : lien par e-mail valable 2 heures. Il faut que
  `SMTP_*` et `PUBLIC_URL` soient renseignés. Sinon, l'administrateur génère
  le lien depuis l'onglet Administration.
- **Administration** : désactiver un compte (déconnexion immédiate), le
  réactiver, donner ou retirer le rôle admin, ou le supprimer avec toutes
  ses données.
- **Sécurité** : mots de passe d'au moins 10 caractères hachés avec scrypt,
  cookie de session `HttpOnly`/`SameSite`, blocage après 8 essais ratés en
  15 minutes, liens à usage unique, toutes les sessions fermées après un
  changement de mot de passe, protection CSRF.

> Sur un serveur, l'administrateur a toujours accès au fichier `impots.db`.
> L'isolation protège les membres les uns des autres dans l'application, pas
> de la personne qui gère la machine.

### Envoi des e-mails

Renseigne dans `.env` le serveur SMTP de ta messagerie, par exemple pour Gmail :
`SMTP_HOST=smtp.gmail.com`, `SMTP_PORT=587`, `SMTP_SECURITY=starttls`,
`SMTP_USER=ton.adresse@gmail.com`, et pour `SMTP_PASSWORD` un « mot de passe
d'application » Google (pas ton mot de passe habituel). Mets aussi dans
`PUBLIC_URL` l'adresse à laquelle ta famille ouvre l'application, par exemple
`https://impots.mondomaine.fr`, sans quoi les liens des e-mails ne mènent nulle part.

### Configuration (`.env`)

| Variable | Défaut | Rôle |
|---|---|---|
| `PORT` | `8080` | Port de ta machine |
| `BIND_ADDRESS` | `0.0.0.0` | `127.0.0.1` pour n'écouter qu'en local (derrière un reverse proxy) |
| `CONTAINER_NAME` / `COMPOSE_PROJECT_NAME` / `IMAGE_NAME` | `impots` / `impots` / `impots-simulateur` | Noms Docker, à changer en cas de collision |
| `DATA_DIR` | `./data` | Dossier de la base et des sauvegardes (chemin absolu possible) |
| `PUID` / `PGID` | `1000` | Propriétaire des fichiers (`id -u` / `id -g`, ex. sur un NAS) |
| `PUBLIC_URL` | vide | Adresse publique utilisée dans les liens des e-mails |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_SECURITY`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM`, `SMTP_FROM_NAME` | vide, `587`, `starttls`… | Envoi des invitations et des réinitialisations |
| `SESSION_DAYS` | `30` | Durée d'une session |
| `COOKIE_SECURE` | `auto` | Cookie réservé au https (`auto` = selon la connexion) |
| `TRUSTED_PROXY_IPS` | `127.0.0.1` | IP du reverse proxy dont on accepte les en-têtes `X-Forwarded-*` |
| `AUTO_UPDATE` / `UPDATE_INTERVAL_HOURS` | `1` / `24` | Mise à jour automatique des paramètres officiels |
| `TZ` | `Europe/Paris` | Fuseau horaire |
| `KEEP_BACKUPS` | `10` | Sauvegardes conservées par `update.sh` |

Le fichier `.env` n'est pas versionné, car il contient tes identifiants SMTP.

### Derrière un reverse proxy (Traefik, Nginx Proxy Manager, Caddy…)

```bash
cp compose.override.example.yaml compose.override.yaml   # puis adapte le nom du réseau
./update.sh
```

Avec cet override, aucun port n'est publié sur la machine : le proxy cible
`http://<CONTAINER_NAME>:8000`. Mets alors `TRUSTED_PROXY_IPS=*` (le conteneur
n'est joignable que par le proxy) et `PUBLIC_URL=https://…`. Pour un accès
depuis l'extérieur, passe par le https du proxy : les mots de passe ne
doivent pas circuler en clair.

## Mettre à jour

```bash
./update.sh
```

Le script fait, dans l'ordre :
1. une sauvegarde de la base dans `data/backups/`. Elle est faite à chaud, sans arrêter l'application, et les 10 dernières sont conservées (`KEEP_BACKUPS=20 ./update.sh` pour en garder plus) ;
2. un `git pull`, qui est refusé s'il y a des modifications locales ;
3. la reconstruction de l'image et le redémarrage ;
4. une vérification que l'application répond (les derniers logs s'affichent sinon) ;
5. la mise à jour des paramètres fiscaux officiels.

Options : `--no-backup`, `--no-pull`, `--no-params`, et `--prune` pour supprimer
les anciennes images sans tag. `./update.sh --help` les détaille.

Pour restaurer une sauvegarde : `docker compose down`, puis copie
`<DATA_DIR>/backups/impots-AAAAMMJJ-HHMMSS.db` vers `<DATA_DIR>/impots.db`, puis
`docker compose up -d`.

## Ce que fait l'application

| Onglet | Rôle |
|---|---|
| Simulateur | Le calcul détaillé du fichier Excel : abattement 10 %, foncier micro/réel et déficit, LMNP micro-BIC, quotient familial et son plafonnement, décote, prélèvements sociaux, TMI. En plus : seuil de recouvrement de 61 €, réductions et crédits d'impôt globaux, taux PAS théorique. |
| Comparateur | 5 scénarios côte à côte, avec l'écart par rapport au premier. |
| Immobilier | Biens en location nue : tableau d'amortissement, charges détaillées, taxe foncière, micro ou réel, trésorerie. |
| Budget mensuel | Calendrier consolidé : retenues, acomptes fonciers, taxe foncière, prêts. |
| Optimisation | PER (plafonds, paliers, effort réel), dons, emploi à domicile, garde, frais réels, travaux. |
| Suivi prélèvements | Ce qui a été prélevé, la projection au 31/12, le solde estimé de septembre N+1 et le taux qui solderait l'année. |
| Paramètres | Toutes les valeurs, avec leur source et leur date ; ajustement manuel possible ; bouton « Mettre à jour » ; journal. |

### Immobilier (location nue)

Un ou plusieurs biens par compte, avec pour chaque année :

- **Tableau d'amortissement** : dépose le fichier de ta banque (Excel `.xlsx`,
  CSV ou PDF texte). Les colonnes intérêts, assurance, capital, capital restant
  dû et date (ou numéro d'échéance) sont repérées automatiquement, et un
  aperçu année par année s'affiche avant l'enregistrement. Si le fichier n'est
  pas lisible (PDF scanné, par exemple), saisis capital, taux, durée et date de
  1re échéance : le tableau est calculé (mensualités constantes, différé possible).
- **Charges détaillées au réel**, sur le modèle de la déclaration 2044 :
  gestion (221), forfait de 20 € par local (222), assurance PNO (223),
  travaux (224), taxe foncière hors ordures ménagères (227), copropriété
  hors part récupérée (229), autres, intérêts, assurance emprunteur et frais
  d'emprunt (250).
- **Taxe foncière** : à partir du dernier avis, avec la part d'ordures
  ménagères (TEOM) et une hausse annuelle estimée. Calendrier de
  mensualisation (1/10 de l'année précédente de janvier à octobre, puis le
  solde). Une case décide si elle entre dans les charges déductibles.
- **Synthèse** : comparaison micro-foncier / réel et trésorerie de l'année
  (cash-flow avant impôt, capital remboursé).

Dans le simulateur, la case « Utiliser mes biens » reprend automatiquement
les loyers, les charges et les intérêts de l'année. Le moteur applique la
règle du déficit foncier : la part due aux intérêts d'emprunt ne s'impute
que sur les revenus fonciers des années suivantes, et le reste sur le revenu
global dans la limite de 10 700 €. Les déficits des années précédentes peuvent
aussi être saisis.

### Année en cours et anticipation (N+1)

En haut du simulateur, deux boutons permettent de passer de l'année en cours
(par exemple 2026) à l'année suivante (2027), avec un tableau comparatif des
deux années : revenu imposable, impôt, prélèvements sociaux, taux et écart
mensuel.

- **« Préparer 2027 à partir de 2026 »** recopie ta situation, avec une
  évolution des salaires et des loyers en %. Le déficit foncier non utilisé
  est reporté. Les loyers et charges de tes biens sont repris, hors travaux
  (sauf si tu le demandes) et hors frais d'emprunt. Les intérêts de 2027
  viennent du tableau d'amortissement, et la taxe foncière est estimée.
- **Barème provisoire** : tant que la loi de finances n'est pas votée, l'année
  repart du dernier barème connu. Tu peux y appliquer une **indexation
  estimée** (en %/an) sur les tranches, la décote, le plafond du quotient
  familial, l'abattement de 10 % et la grille du taux neutre. Ce réglage est
  propre à ton compte. Les vraies valeurs remplacent l'estimation dès
  qu'OpenFisca les publie.

### Optimisation fiscale

L'onglet 💡 Optimisation part de ta situation enregistrée.

- **PER** : plafond de déduction de chaque déclarant, estimé à 10 % des
  revenus d'activité de l'année précédente (après abattement), entre 10 % et
  80 % du PASS de l'année précédente. Tu peux aussi saisir le « plafond
  épargne retraite » de ton avis d'impôt, qui inclut les 3 années non
  utilisées. Mutualisation des plafonds du couple (case 6QR) possible.
  L'onglet affiche une courbe de l'économie selon le versement, les paliers
  (par exemple 30 % puis 11 % par euro), un bouton « jusqu'au changement de
  tranche » et l'effort réel après impôt.
- **Autres leviers**, avec leur gain : dons (66 %, et 75 % pour l'aide aux
  personnes en difficulté), emploi à domicile (crédit de 50 %), garde
  d'enfants de moins de 6 ans, frais réels au lieu de l'abattement de 10 %,
  travaux déductibles (gain prélèvements sociaux compris).
- « Appliquer à ma simulation » reporte ces montants dans le simulateur, le
  suivi et le budget.

Le moteur calcule aussi la **CSG déductible** (6,8 % des revenus du patrimoine,
case 6DE l'année suivante), reprise automatiquement par « Préparer N+1 ». Les
taux et plafonds (PASS, dons, crédits) sont mis à jour via OpenFisca.

### Budget mensuel

Vue consolidée mois par mois : retenue sur salaires (réelle si saisie, sinon
estimée), acomptes sur revenus fonciers (impôt et prélèvements sociaux),
taxe foncière mensualisée, mensualités de prêt et loyers, avec les totaux de
l'année.

### Mises à jour officielles (automatiques, toutes les 24 h)

- **OpenFisca-France** (moteur socio-fiscal open source de l'État) : barème,
  décote, plafond QF, abattement 10 % min/max, micro-foncier, déficit foncier,
  seuil de recouvrement, pour les revenus 2024, 2025 et l'année en cours.
  Tant que la loi de finances n'est pas votée, l'année en cours reprend
  le barème précédent, signalé « provisoire ».
- **BOFiP BOI-BAREME-000037** : grille du taux neutre du PAS.

Toute valeur récupérée est contrôlée avant d'être retenue. Si une source est
injoignable, l'application garde les dernières valeurs connues.
Les paramètres sans source automatique (prélèvements sociaux 17,2 % / 18,6 %,
seuils LMNP, déficit majoré 21 400 €) restent ceux du fichier Excel et
peuvent être modifiés à la main.

### Récupérer tes prélèvements

Il n'existe pas d'API officielle donnant aux particuliers accès à leur
espace impots.gouv.fr. L'API « Impôt particulier » est réservée aux
administrations habilitées, et automatiser une connexion FranceConnect serait
fragile et risqué. L'application propose donc :

1. **Fiches de paie PDF** : lecture automatique de la période, de la base, du
   taux et du montant prélevé, puis vérification avant ajout. Tu peux en
   sélectionner plusieurs à la fois. Un PDF scanné sans texte n'est pas lisible.
2. **Import CSV** (voir `exemple_prelevements.csv`) :
   `annee;mois;declarant;type;base;montant;taux`, avec `type` égal à
   `retenue`, `acompte` ou `regul`.
3. **Saisie manuelle**, par exemple depuis impots.gouv.fr → « Gérer mon
   prélèvement à la source » → historique des prélèvements.

Aucune donnée personnelle ne sort du conteneur : il fait seulement des
requêtes GET vers les deux sources publiques ci-dessus.

## Sauvegarde

Chaque personne peut exporter ses propres données (Mon compte → « Exporter
mes données »). `update.sh` sauvegarde la base complète, tous comptes
compris, dans `<DATA_DIR>/backups/`.

## Tests

```bash
pip install -r requirements.txt pytest && python -m pytest tests
```

Ils couvrent le cas-type officiel (couple, 2 enfants, 45 000 € → 147 €),
la lecture des vrais fichiers OpenFisca, l'analyse de la grille BOFiP,
des fiches de paie et du CSV, la synthèse PAS, ainsi que les comptes :
installation, invitation et réinitialisation par e-mail (faux serveur SMTP),
isolation des données entre comptes, droits d'administration, blocage des
tentatives et reprise des données de la version sans comptes.

## Limites

Outil personnel, pas un conseil fiscal. Ne sont pas modélisés : demi-part
parent isolé ou invalidité, LMNP au réel, revenus du capital (PFU),
CEHR/CDHR, report des dons excédentaires, versements de l'employeur qui
réduisent le plafond PER, autres réductions (Pinel, investissement PME…). Le simulateur officiel
d'impots.gouv.fr fait foi.
