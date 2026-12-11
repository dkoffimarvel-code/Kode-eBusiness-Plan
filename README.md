# ERP Kode eBPx

ERP de **business plans** multi-sociétés et multi-devises, écrit en Python (Flask + SQLAlchemy).
Chaque domaine d'activité possède son modèle de business plan (un classeur Excel) ; le premier
domaine livré est le **traitement du caoutchouc naturel** (usinage du fond de tasse en TSR10/TSR20).

## Démarrage rapide

```bash
# Windows : double-cliquer sur lancer.bat
# Linux / macOS :
./lancer.sh
```

ou manuellement :

```bash
python -m venv .venv
.venv/Scripts/pip install -r requirements.txt     # Windows (.venv/bin/pip sous Linux)
python run.py                                     # http://127.0.0.1:5000
```

Compte administrateur créé au premier démarrage : **admin / admin1234**.
L'identifiant et le mot de passe se modifient dans l'ERP (menu utilisateur › *Mon profil*,
ou *Utilisateurs & accès*). En cas d'oubli : `flask --app run reset-admin`.

**Modèle caoutchouc** : copier le classeur Excel de référence du secteur sous le nom
`modeles/caoutchouc_naturel.xlsx` avant le premier démarrage, ou l'importer ensuite depuis
*Paramétrage › Domaines & modèles › Traitement du caoutchouc naturel › Importer*.
Le classeur n'est pas versionné dans ce dépôt (données du client).

## Base de données

| Usage            | Configuration                                                                 |
|------------------|-------------------------------------------------------------------------------|
| Local (défaut)   | SQLite, fichier `instance/kode_ebpx.db` créé automatiquement                  |
| Production       | PostgreSQL : `DATABASE_URL=postgresql+psycopg://user:mdp@hote:5432/kode_ebpx` puis `pip install "psycopg[binary]"` |

Autres variables : `SECRET_KEY` (obligatoire en production), `KODE_MODELES_DIR`,
`KODE_ADMIN_USERNAME`, `KODE_ADMIN_PASSWORD` (compte initial uniquement).

## Fonctionnalités

**Multi-sociétés** — chaque société a son paramétrage : devise de base, unité d'affichage,
exercice, horizon, préfixe des codes clients, statut initial des business plans, page de garde
à l'export, domaines d'activité ouverts. Le sélecteur en haut de l'écran change de société ;
clients et business plans sont cloisonnés par société.

**Multi-devises** — référentiel de devises (XOF, XAF, EUR, USD…), taux de change par société
(taux direct, inverse ou croisé via la devise de base). Chaque client et chaque business plan a
sa devise ; les indicateurs clés sont affichés et exportés avec leur contre-valeur.

**Utilisateurs et droits** — super-administrateur ; rôles (Administrateur société, Analyste
financier, Validateur, Lecteur, ou rôles personnalisés) attribués **par utilisateur et par
société**, avec ajout ou retrait de droits individuels. Journal d'audit de toutes les opérations.

**Domaines d'activité et modèles** — un domaine = un modèle de business plan (classeur Excel),
versionné. N'importe quel classeur peut devenir un modèle : les constantes numériques et les
cellules en police bleue deviennent des saisies, les formules sont recalculées par l'ERP. La
configuration du modèle (JSON) définit les indicateurs clés, le graphique et les textes
dynamiques (`{{client.nom}}`, `{{bp.nom}}`, `{{societe.nom}}`, `{{devise}}`, `{{date}}`).

**Clients et business plans** — à la création d'un client, l'utilisateur choisit son domaine
d'activité et nomme le business plan : le modèle prédéfini du domaine est généré et associé au
client. Un client peut avoir plusieurs business plans et plusieurs versions (copie d'une version
existante ou nouveau départ du modèle), avec statuts Brouillon / En revue / Validé / Archivé
(un business plan validé est verrouillé). Comparaison des indicateurs entre versions.

**Saisie et calcul** — chaque onglet du modèle est affiché comme dans Excel ; les hypothèses se
saisissent dans la grille (format français accepté : `2 300`, `1,5`, `15 %`) et tout est recalculé
instantanément par le moteur de formules intégré. Sur le modèle caoutchouc, les 2 703 formules
recalculées par l'ERP sont identiques aux valeurs calculées par Excel (test automatique).

**Export Excel** — classeur complet avec ses formules, mises en forme et graphiques (Excel
recalcule à l'ouverture), ou version « valeurs figées » ; page de garde avec l'identité du client
et les indicateurs clés, convertis dans la devise choisie.

## Structure

```
kode_ebpx/
  engine/formula.py    moteur de formules Excel (analyse + évaluation)
  engine/workbook.py   lecture d'un modèle, recalcul, export
  models.py            schéma de la base (SQLAlchemy)
  services.py          règles métier (création client → BP, saisies, KPI, export)
  presets.py           domaines prédéfinis (caoutchouc, générique)
  seed.py              initialisation (devises, rôles, admin, société, domaines)
  views/               écrans (auth, sociétés, utilisateurs, domaines, clients, BP)
  templates/, static/  interface (Bootstrap, Chart.js embarqués : fonctionne hors ligne)
modeles/               classeurs des modèles prédéfinis (non versionnés)
tests/                 tests automatiques (pytest)
```

## Tests

```bash
pip install -r requirements-dev.txt
pytest
```

Le test de conformité du modèle caoutchouc s'exécute quand `modeles/caoutchouc_naturel.xlsx`
est présent.

## Limites connues (v1)

- Le schéma de base est créé automatiquement (`create_all`) ; pas encore de migrations Alembic.
- Fonctions Excel prises en charge : SUM, IF, IFERROR, ROUND/ROUNDUP/ROUNDDOWN, MIN, MAX,
  AVERAGE, COUNT/COUNTA/COUNTIF, SUMIF, SUMPRODUCT, INDEX, MATCH, VLOOKUP/HLOOKUP, NPV, IRR,
  PMT, AND/OR/NOT, ABS, INT, MOD, POWER, SQRT, LN, EXP, CONCATENATE. Une fonction absente
  affiche `#NAME?` dans l'ERP, mais l'export Excel reste correct.
- Les montants du modèle restent dans la devise du modèle ; la conversion s'applique aux
  indicateurs clés (affichage et page de garde de l'export).
