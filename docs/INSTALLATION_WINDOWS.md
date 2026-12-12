# Installer l'ERP Kode eBPx sous Windows avec PostgreSQL

Comptez 15 minutes. Les tables sont créées automatiquement par l'ERP au premier lancement.

## 1. Installer PostgreSQL

1. Télécharger l'installeur Windows : https://www.postgresql.org/download/windows/
   (version 15, 16 ou 17).
2. Lancer l'installeur et garder les options par défaut (PostgreSQL Server, pgAdmin 4,
   Command Line Tools ; port **5432**).
3. Choisir un mot de passe pour le super-utilisateur **postgres** et le noter.
4. À la fin, décocher Stack Builder (inutile).

Le service « postgresql-x64-16 » démarre alors automatiquement avec Windows.

## 2. Créer la base de l'ERP

**Avec pgAdmin 4** (menu Démarrer › pgAdmin 4) : se connecter au serveur avec le mot de passe
postgres, clic droit sur la base *postgres* › *Query Tool*, coller le contenu de
`docs/creer_base.sql`, puis exécuter (F5).

**Ou en ligne de commande** (invite de commandes, dans le dossier de l'ERP) :

```bat
"C:\Program Files\PostgreSQL\16\bin\psql.exe" -U postgres -f docs\creer_base.sql
```

Le script crée l'utilisateur `kode` (mot de passe `kode`) et la base `kode_ebpx`.
Changez le mot de passe dans le script avant de l'exécuter pour un usage réel.

## 3. Installer Python

Télécharger Python 3.11 ou plus récent : https://www.python.org/downloads/windows/
Pendant l'installation, cocher **« Add python.exe to PATH »**.

## 4. Configurer et lancer l'ERP

1. Récupérer le code (bouton *Code › Download ZIP* sur GitHub, ou `git clone`) et le
   décompresser, par exemple dans `C:\Users\HP\Desktop\ERP KODE\kode-ebpx`.
2. Copier `config.env.exemple` en **`config.env`** et vérifier la ligne :
   ```
   DATABASE_URL=postgresql+psycopg://kode:kode@localhost:5432/kode_ebpx
   ```
   (format : `postgresql+psycopg://UTILISATEUR:MOT_DE_PASSE@SERVEUR:PORT/BASE`).
   Modifier aussi `SECRET_KEY` (une longue chaîne au hasard).
3. Copier le classeur du modèle caoutchouc dans `modeles\caoutchouc_naturel.xlsx`
   (facultatif : il peut aussi être importé plus tard depuis l'ERP).
4. Double-cliquer sur **`lancer.bat`**. Au premier lancement il installe les dépendances
   (1 à 2 minutes), crée les tables dans PostgreSQL, puis ouvre http://127.0.0.1:5000.
5. Se connecter avec **admin / admin1234**, puis changer le mot de passe (menu utilisateur ›
   *Mon profil*).

## Accès depuis d'autres postes du réseau

Dans `lancer.bat`, remplacer `--listen=127.0.0.1:5000` par `--listen=0.0.0.0:5000`, autoriser
le port 5000 dans le pare-feu Windows, puis ouvrir `http://NOM-DU-PC:5000` depuis les autres postes.

## Sauvegarde et restauration

```bat
"C:\Program Files\PostgreSQL\16\bin\pg_dump.exe" -U kode -F c -f sauvegarde_kode.dump kode_ebpx
"C:\Program Files\PostgreSQL\16\bin\pg_restore.exe" -U kode -d kode_ebpx --clean sauvegarde_kode.dump
```

## En cas de problème

| Message au lancement | Solution |
|---|---|
| `password authentication failed for user "kode"` | Le mot de passe de `config.env` ne correspond pas à celui du script SQL. |
| `database "kode_ebpx" does not exist` | L'étape 2 n'a pas été faite. |
| `connection refused` | Le service PostgreSQL est arrêté : *Services Windows* › postgresql-x64-16 › Démarrer. |
| Mot de passe admin oublié | `.venv\Scripts\flask --app run reset-admin` (remet admin / admin1234). |
