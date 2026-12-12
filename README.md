# ERP Kode eBPx

ERP de **business plans** multi-sociétés et multi-devises, écrit en Python (Flask + SQLAlchemy).
Chaque domaine d'activité possède son modèle de business plan (un classeur Excel) ; le premier
domaine livré est le **traitement du caoutchouc naturel** (usinage du fond de tasse en TSR10/TSR20).

## Démarrage rapide

L'ERP fonctionne sur **PostgreSQL**. Guide pas à pas pour Windows :
[docs/INSTALLATION_WINDOWS.md](docs/INSTALLATION_WINDOWS.md).

1. Créer l'utilisateur et la base PostgreSQL : `psql -U postgres -f docs/creer_base.sql`
2. Copier `config.env.exemple` en `config.env` et renseigner la connexion :
   `DATABASE_URL=postgresql+psycopg://kode:kode@localhost:5432/kode_ebpx`
3. Lancer : double-clic sur `lancer.bat` (Windows) ou `./lancer.sh` (Linux / macOS),
   puis ouvrir http://127.0.0.1:5000

Les tables et les données de référence sont créées automatiquement au premier lancement.

Compte administrateur créé au premier démarrage : **admin / admin1234**.
L'identifiant et le mot de passe se modifient dans l'ERP (menu utilisateur › *Mon profil*,
ou *Utilisateurs & accès*). En cas d'oubli : `flask --app run reset-admin`.

**Modèle caoutchouc** : copier le classeur Excel de référence du secteur sous le nom
`modeles/caoutchouc_naturel.xlsx` avant le premier démarrage, ou l'importer ensuite depuis
*Paramétrage › Domaines & modèles › Traitement du caoutchouc naturel › Importer*.
Le classeur n'est pas versionné dans ce dépôt (données du client).

## Base de données

PostgreSQL 13 ou plus récent, pilote `psycopg` 3. Paramètres lus dans les variables
d'environnement, puis dans `config.env` (non versionné) :

| Paramètre | Rôle |
|---|---|
| `DATABASE_URL` | `postgresql+psycopg://utilisateur:motdepasse@serveur:5432/base` |
| `PG_HOST`, `PG_PORT`, `PG_DB`, `PG_USER`, `PG_PASSWORD` | alternative à `DATABASE_URL` (défauts : localhost, 5432, kode_ebpx, kode, kode) |
| `SECRET_KEY` | clé des sessions, obligatoire en production |
| `KODE_MODELES_DIR` | dossier des modèles prédéfinis (défaut `modeles/`) |
| `KODE_ADMIN_USERNAME`, `KODE_ADMIN_PASSWORD` | compte administrateur initial |

Pour un simple essai sans PostgreSQL : `DATABASE_URL=sqlite:///kode_ebpx.db`.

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

**Modèle stocké en base** — à l'import, le classeur est converti en onglets, lignes et cellules
(libellés, valeurs par défaut, formules, cellules de saisie, mise en forme) enregistrés en base ;
le fichier Excel n'est plus utilisé ensuite que comme archive. L'éditeur de modèle (*Domaines &
modèles › Configurer › onglet*) permet de modifier libellés, valeurs, formules, cellules de saisie
et types de lignes, d'ajouter des cellules, et de dupliquer un modèle en nouvelle version.

**Écrans natifs** — chaque onglet est un écran de l'ERP : titre, navigation par sections, tableaux
avec en-têtes de colonnes, champs de saisie, lignes de total, commentaires (masquables) et filtre
« saisies uniquement ». Une « vue tableur » reste disponible. Saisie à la française (`2 300`,
`1,5`, `15 %`) et recalcul instantané par le moteur de formules intégré. Sur le modèle caoutchouc, les 2 703 formules
recalculées par l'ERP sont identiques aux valeurs calculées par Excel (test automatique).

**Parité EUR/USD liée à la BCE** — la cellule *Parité EUR/USD* de l'onglet Hypothèses (modèle
caoutchouc) suit le taux de référence publié par la Banque centrale européenne. L'ERP interroge la
BCE toutes les 30 minutes (`KODE_BCE_MINUTES` dans `config.env`) ; la BCE publiant un taux par jour
ouvré vers 16 h (heure de Francfort), chaque nouvelle publication est reprise par tous les business
plans dès leur prochain affichage. La cellule porte la mention « BCE jj/mm » ; une saisie manuelle
l'emporte (vider la cellule rétablit le lien) et un business plan validé conserve le taux du jour
de sa validation. Le bloc « Taux de référence de la BCE » (Paramétrage › Société & devises) affiche
la dernière publication et permet une actualisation immédiate (aussi : `flask --app kode_ebpx sync-bce`).
D'autres cellules peuvent être liées via le paramètre `market_links` d'un modèle, par ex.
`{"ref": "Hypothèses!C10", "source": "BCE", "pair": "EUR/USD", "inverse": true}`.

**Lignes et champs ajoutés** — dans un onglet du business plan (par exemple *Dimensionnement*),
le bouton « Ajouter une ligne / un champ » (ou le **+** au survol d'une ligne) insère une ligne
sous la ligne choisie : *ligne calculée* (les formules de la ligne de référence sont recopiées, ex.
`Quantité × Prix`) ou *champ de saisie libre*. Comme dans Excel, les lignes suivantes descendent,
toutes les formules du classeur sont réajustées et le total de la section englobe la nouvelle
ligne. Ces lignes sont propres au business plan (reprises dans ses nouvelles versions et dans
l'export Excel), modifiables et supprimables ; le modèle du domaine n'est pas modifié.

**Document rédigé (PDF et Word)** — l'onglet *Document* d'un business plan présente le plan
d'affaires rédigé (page de garde, sommaire, chapitres, encadrés, indicateurs, tableaux, graphiques,
organigramme, analyse SWOT). Les chiffres, tableaux et graphiques sont **liés aux cellules** du
business plan et se recalculent à chaque modification des données ; des **scénarios** (cours,
taux de marche, parité…) sont recalculés avec le modèle complet. Le bouton *Rédiger* ouvre
l'éditeur par chapitre, avec une aide à la syntaxe (`{{=Résultat!E13 ÷1000}}`, `[[tableau …]]`,
`[[graphique …]]`, `[[scénario …]]`…). Exports **PDF** (mise en page A4, pied de page numéroté,
filigrane « DRAFT » tant que le plan n'est pas validé) et **Word** (.docx modifiable). Chaque modèle
porte un document type (*Domaines & modèles › modèle › Document rédigé*), repris par ses business
plans ; un business plan peut ensuite avoir son propre texte, repris par ses nouvelles versions.
Le PDF est produit avec Microsoft Edge ou Google Chrome (installés sur le poste ou le serveur ;
chemin forcé possible par la variable `KODE_NAVIGATEUR`), à défaut avec LibreOffice.

**Assistant IA (Claude)** — l'onglet *Assistant IA* d'un business plan répond aux questions sur
ses chiffres (« pourquoi le TRI baisse-t-il en année 3 ? »), produit une **analyse des chiffres et
des risques** et peut **ajouter une réponse au document** comme nouveau chapitre. Dans l'éditeur du
document, le bouton *Rédiger avec l'IA* propose un texte pour le chapitre ouvert, à partir d'une
consigne (« rédige ce chapitre », « plus concis »…) : la proposition reste à relire et n'est
enregistrée qu'après validation. L'assistant cite les cellules du modèle, qui restent liées aux
données. Il s'active avec une clé d'API Claude (`ANTHROPIC_API_KEY` dans `config.env`) ; le modèle
se change par `KODE_IA_MODELE` et `KODE_IA=0` le désactive. **Les données du business plan consulté
(valeurs calculées, hypothèses, texte du document) sont envoyées à Anthropic** à chaque demande :
l'accès est réservé à la permission *Utiliser l'assistant IA* (rôles Administrateur société et
Analyste financier par défaut). Les échanges sont conservés par business plan et tracés dans
l'audit.

**Export Excel** — classeur généré depuis la base, avec ses formules et mises en forme (Excel
recalcule à l'ouverture), ou version « valeurs figées » ; page de garde avec l'identité du client
et les indicateurs clés, convertis dans la devise choisie.

## Structure

```
kode_ebpx/
  engine/formula.py    moteur de formules Excel (analyse + évaluation)
  engine/workbook.py   lecture d'un modèle, recalcul, export
  models.py            schéma de la base (SQLAlchemy)
  services.py          règles métier (création client → BP, saisies, KPI, export)
  document/            document rédigé : langage, valeurs liées, HTML, PDF, Word, graphiques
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
pytest                                                      # SQLite en mémoire
TEST_DATABASE_URL=postgresql+psycopg://kode:kode@localhost:5432/kode_test pytest   # sur PostgreSQL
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
