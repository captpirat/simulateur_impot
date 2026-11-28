# Mes impôts – simulateur IR & suivi du prélèvement à la source (Docker)

Version web auto-hébergée du classeur « Simulateur Impôt Revenu 2026 » :
mêmes règles de calcul, plus la mise à jour automatique des paramètres
officiels et le suivi de tes prélèvements à la source.

## Démarrage

```bash
docker compose up -d --build
```

Puis ouvre `http://<ton-serveur>:8080`.
Tes données (situation, prélèvements, paramètres) sont dans `./data/impots.db`.

Si le port est accessible en dehors de chez toi, mets un mot de passe dans
`compose.yaml` (`APP_PASSWORD`), ou passe par ton reverse proxy / VPN.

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
`data/backups/impots-AAAAMMJJ-HHMMSS.db` vers `data/impots.db`, puis
`docker compose up -d`.

## Ce que fait l'application

| Onglet | Rôle |
|---|---|
| Simulateur | Le calcul détaillé du fichier Excel : abattement 10 %, foncier micro/réel et déficit, LMNP micro-BIC, quotient familial et son plafonnement, décote, prélèvements sociaux, TMI. En plus : seuil de recouvrement de 61 €, réductions et crédits d'impôt globaux, taux PAS théorique. |
| Comparateur | 5 scénarios côte à côte, avec l'écart par rapport au premier. |
| Suivi prélèvements | Ce qui a été prélevé, la projection au 31/12, le solde estimé de septembre N+1 et le taux qui solderait l'année. |
| Paramètres | Toutes les valeurs, avec leur source et leur date ; ajustement manuel possible ; bouton « Mettre à jour » ; journal. |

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

## Variables d'environnement

| Variable | Défaut | Rôle |
|---|---|---|
| `APP_PASSWORD` / `APP_USER` | vide / `admin` | Authentification HTTP Basic si un mot de passe est défini |
| `PUID` / `PGID` | `1000` | Utilisateur propriétaire de `./data` (sur un NAS : ton `id -u` / `id -g`) |
| `AUTO_UPDATE` | `1` | `0` désactive les mises à jour automatiques |
| `UPDATE_INTERVAL_HOURS` | `24` | Fréquence des vérifications |
| `OPENFISCA_BASE`, `BOFIP_PAS_URL` | URLs officielles | Pour pointer vers un miroir |

## Sauvegarde

Paramètres → « Exporter mes données » produit un fichier JSON. Tu peux aussi
copier simplement `./data/impots.db`.

## Tests

```bash
pip install -r requirements.txt pytest && python -m pytest tests
```

Ils couvrent le cas-type officiel (couple, 2 enfants, 45 000 € → 147 €),
la lecture des vrais fichiers OpenFisca, l'analyse de la grille BOFiP,
des fiches de paie et du CSV, et la synthèse PAS.

## Limites

Outil personnel, pas un conseil fiscal. Ne sont pas modélisés : demi-part
parent isolé ou invalidité, LMNP au réel, revenus du capital (PFU),
CEHR/CDHR, détail des réductions et crédits. Le simulateur officiel
d'impots.gouv.fr fait foi.
