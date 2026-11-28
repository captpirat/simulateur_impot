# simulateur_impot

| Dossier | Contenu |
|---|---|
| [`impots-docker/`](impots-docker/) | Simulateur d'impôt sur le revenu + suivi du prélèvement à la source, en Docker (web, mise à jour auto des paramètres officiels). |

Démarrage rapide :

```bash
cd impots-docker
./update.sh     # crée .env au 1er lancement : choisis ton PORT, puis relance
```

Puis http://<ton-serveur>:<PORT> — voir [`impots-docker/README.md`](impots-docker/README.md).
