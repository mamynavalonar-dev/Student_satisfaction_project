# Déploiement production — Student Satisfaction Project

Ce document décrit la procédure de déploiement de la branche V17 sans dépendre d'un hébergeur particulier. Le service choisi doit fournir Python 3.11+, HTTPS, des variables d'environnement et PostgreSQL.

## 1. Pré-requis du service

Le déploiement doit disposer de :

- Python 3.11 ou version compatible avec `requirements.txt` ;
- PostgreSQL persistant ;
- HTTPS ;
- variables d'environnement/secrets ;
- un processus web long-running ;
- une commande de build et, idéalement, une commande pre-deploy/release.

Le fichier `Procfile` contient la commande Gunicorn du projet.

## 2. Variables d'environnement obligatoires

Copier la structure de `.env.example` dans le gestionnaire de variables de la plateforme. Ne pas téléverser de fichier `.env` contenant de vraies valeurs.

Production minimale :

```text
DJANGO_ENV=production
DJANGO_DEBUG=0
DJANGO_SECRET_KEY=<secret Django long et aléatoire>
DJANGO_ALLOWED_HOSTS=<domaine fourni par l'hébergeur>
DJANGO_CSRF_TRUSTED_ORIGINS=https://<domaine fourni par l'hébergeur>
DATABASE_URL=postgresql://<user>:<password>@<host>:<port>/<database>

DJANGO_SECURE_SSL_REDIRECT=1
DJANGO_TRUST_X_FORWARDED_PROTO=<0 ou 1 selon le proxy de l'hébergeur>
DJANGO_HSTS_SECONDS=3600
DJANGO_HSTS_INCLUDE_SUBDOMAINS=0
DJANGO_HSTS_PRELOAD=0

PORTFOLIO_DEMO_ENABLED=1
PORTFOLIO_DEMO_USERNAME=portfolio-demo
PORTFOLIO_DEMO_EMAIL=portfolio-demo@example.invalid
PORTFOLIO_DEMO_PASSWORD=<secret du compte de démonstration, 12 caractères minimum>
PORTFOLIO_MODEL_PATH=deployment/model/portfolio_model.joblib
```

`DJANGO_TRUST_X_FORWARDED_PROTO=1` ne doit être utilisé que si le proxy de la plateforme contrôle correctement `X-Forwarded-Proto`.

Ne pas activer `DJANGO_HSTS_INCLUDE_SUBDOMAINS=1` ou `DJANGO_HSTS_PRELOAD=1` avant d'avoir confirmé que le domaine et tous ses sous-domaines resteront exclusivement en HTTPS.

## 3. E-mail / réinitialisation de mot de passe

Le backend console convient uniquement au développement. Pour une vraie réinitialisation de mot de passe, configurer un SMTP :

```text
EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend
DEFAULT_FROM_EMAIL=<adresse d'expédition>
SERVER_EMAIL=<adresse serveur>
EMAIL_HOST=<serveur SMTP>
EMAIL_PORT=587
EMAIL_HOST_USER=<utilisateur SMTP>
EMAIL_HOST_PASSWORD=<secret SMTP>
EMAIL_USE_TLS=1
EMAIL_USE_SSL=0
EMAIL_TIMEOUT=10
```

Ne jamais publier les identifiants SMTP dans Git.

## 4. Vérification de l'artefact ML

Avant toute release :

```powershell
python .\scripts\verify_release.py
```

Le fichier `deployment/model/portfolio_model.sha256` est la source de vérité du hash du modèle packagé. La vérification doit afficher `RELEASE_CHECK_OK`.

Le modèle portfolio est versionné avec le code afin qu'un déploiement neuf puisse effectuer des prédictions immédiatement après le bootstrap.

## 5. Build

Commande générique de build :

```text
python -m pip install -r requirements.txt
python manage.py collectstatic --noinput
```

Certaines plateformes installent automatiquement `requirements.txt`. Dans ce cas, conserver au minimum `python manage.py collectstatic --noinput` comme étape de build.

## 6. Base de données et bootstrap

Après création de PostgreSQL et avant l'ouverture du service :

```text
python manage.py migrate --noinput
python manage.py setup_roles
python manage.py bootstrap_portfolio
```

`bootstrap_portfolio` est idempotente : elle crée ou remet en conformité le compte public et le modèle actif packagé.

Elle ne doit pas être remplacée par un entraînement automatique à chaque déploiement.

## 7. Compte administrateur personnel

Le compte public portfolio ne doit jamais devenir administrateur.

Pour créer votre compte d'administration personnel :

```text
python manage.py createsuperuser
python manage.py setup_roles --promote-superuser <nom_utilisateur>
```

Conserver ces identifiants privés.

## 8. Processus web

Commande de démarrage équivalente au `Procfile` :

```text
gunicorn student_satisfaction_project.wsgi:application --bind 0.0.0.0:${PORT:-8000} --workers 2 --threads 2 --timeout 120 --access-logfile - --error-logfile -
```

La plateforme doit fournir `PORT` lorsqu'elle l'impose.

## 9. Health-check

Configurer le health-check HTTP de la plateforme sur :

```text
/health/
```

Réponse attendue avec une base accessible :

```json
{"status":"ok"}
```

Une base indisponible renvoie HTTP 503 sans exposer les détails de connexion.

## 10. Vérifications après déploiement

Vérifier dans cet ordre :

```text
1. /health/ retourne HTTP 200.
2. Les fichiers CSS/JS se chargent sans 404.
3. Le compte administrateur personnel peut se connecter.
4. Le lien /?demo=1 ouvre une session portfolio.
5. Une prédiction portfolio réelle incrémente le compteur de cette session.
6. Une seconde session part de zéro et la démo garde les saisies hors de StudentFeedback.
7. Le compte portfolio ne peut pas modifier son profil, son mot de passe ou son rôle.
8. L'administration, l'entraînement, les données et les statistiques restent interdits au compte portfolio.
9. Le changement FR/EN et le thème fonctionnent sur desktop et mobile.
10. La réinitialisation de mot de passe envoie réellement un e-mail lorsque SMTP est configuré.
```

## 11. Accès public à la démonstration

Partager le lien `/?demo=1` dans le portfolio. La page utilise le formulaire de connexion de démonstration protégé par CSRF, avec un rôle utilisateur limité.

Ne jamais afficher :

- le mot de passe du superutilisateur ;
- `PORTFOLIO_DEMO_PASSWORD` ;
- `DJANGO_SECRET_KEY` ;
- `DATABASE_URL` ;
- les secrets SMTP ;
- des tokens JWT d'administration.

Pour renouveler le secret du compte de démonstration, modifier `PORTFOLIO_DEMO_PASSWORD` dans la plateforme puis relancer :

```text
python manage.py bootstrap_portfolio
```

## 12. Release Git

Avant fusion vers `main` :

```powershell
python .\scripts\verify_release.py
python manage.py check
python manage.py makemigrations --check --dry-run
python manage.py test
git diff --check
git status --short
```

Après validation de GitHub Actions, fusionner la branche de production vers `main`, taguer la release puis pousser le tag.

Le choix exact de l'hébergeur et ses commandes spécifiques seront ajoutés seulement après sélection de la plateforme.

## 13. Déploiement sur Vercel avec PostgreSQL

Vercel utilise le projet Django directement à partir de `manage.py` et de son WSGI. Aucun ancien wrapper `api/index.py` ni rewrite `vercel.json` n'est utilisé.

Le runtime Vercel est fixé à Python 3.12 par `.python-version` et `pyproject.toml`. Le build exécute `scripts/vercel_build.py`.

### Neon

Connecter Neon depuis Vercel Marketplace pour **Preview** et **Production**. L'application utilise `DATABASE_URL` au runtime. Si l'intégration expose aussi `DATABASE_URL_UNPOOLED`, le build l'utilise automatiquement pour les migrations et le bootstrap.

Activer les branches Neon de Preview afin que les déploiements Preview n'écrivent pas dans la base de production.

### Supabase

Pour le runtime serverless, utiliser l'URL du **Transaction pooler** sur le port `6543`, avec TLS, dans `DATABASE_URL`. Django désactive les requêtes préparées côté serveur et les curseurs côté serveur pour ce type de connexion Supabase. Régler `DJANGO_DB_CONN_MAX_AGE=0` pour fermer la connexion cliente en fin de requête dans cette configuration.

Pour `DATABASE_URL_UNPOOLED`, utiliser la connexion directe lorsque le réseau prend en charge IPv6, ou le **Session pooler** sur le port `5432` pour IPv4. Cette URL vise le même projet Supabase et sert aux migrations et au bootstrap. Configurer les deux URL pour chaque environnement Vercel utilisé par le projet. Une Preview doit viser une base distincte de Production. [Connexions PostgreSQL et poolers Supabase](https://supabase.com/docs/guides/database/connecting-to-postgres)

**Avant de changer la base active**, sauvegarder les bases accessibles et comparer, en lecture seule, le schéma Django, la dernière migration et les comptes de lignes des utilisateurs, des avis, des modèles et des notifications. Distinguer une base initialisée par `migrate` et `bootstrap_portfolio` d'une restauration de données. En cas de transfert nécessaire, restaurer d'abord dans une destination de test et valider les comptes, les relations et les séquences. Si les deux bases ont des écritures utiles, rapprocher les données avant toute restauration ou bascule. [Guide de migration Neon vers Supabase](https://supabase.com/kb/guides/migrate-from-neon)

Si Django utilise uniquement PostgreSQL, désactiver la Data API Supabase ou vérifier les droits des rôles `anon` et `authenticated` et les politiques RLS des tables dans les schémas exposés. [Documentation des politiques RLS](https://supabase.com/docs/guides/database/postgres/row-level-security)

### Variables applicatives Vercel

Activer **Automatically expose System Environment Variables** dans les paramètres Vercel. Les variables système Vercel servent alors à construire automatiquement `ALLOWED_HOSTS` et `CSRF_TRUSTED_ORIGINS`, sans wildcard.

Ajouter pour Preview et Production :

```text
DJANGO_ENV=production
DJANGO_DEBUG=0
DJANGO_SECRET_KEY=<secret fort>
DJANGO_SECURE_SSL_REDIRECT=1
DJANGO_HSTS_SECONDS=3600
PORTFOLIO_DEMO_ENABLED=1
PORTFOLIO_DEMO_USERNAME=portfolio-demo
PORTFOLIO_DEMO_EMAIL=portfolio-demo@example.invalid
PORTFOLIO_DEMO_PASSWORD=<secret défini dans Vercel, au moins 12 caractères>
PORTFOLIO_MODEL_PATH=deployment/model/portfolio_model.joblib
```

`DJANGO_ALLOWED_HOSTS` et `DJANGO_CSRF_TRUSTED_ORIGINS` peuvent rester absents si les variables système Vercel sont exposées.

### Build

En Preview ou Production, `scripts/vercel_build.py` :

1. vérifie l'intégrité de la release ;
2. applique les migrations ;
3. initialise le RBAC ;
4. provisionne le modèle et le compte portfolio si la démo est activée.

Les opérations sont idempotentes.

### Connexions

Le runtime Vercel utilise `DATABASE_URL`. `DJANGO_DB_CONN_MAX_AGE` vaut 30 secondes par défaut sur Vercel et reste configurable. Les hébergements WSGI traditionnels conservent 600 secondes par défaut et WhiteNoise.

### Supervision

`GET/HEAD /live/` vérifie que Django répond sans réveiller PostgreSQL. `GET/HEAD /health/` exécute `SELECT 1` et renvoie 503 si PostgreSQL est indisponible. Garder un contrôle de la base à une fréquence adaptée en complément du moniteur HTTP. Une sonde SQL fréquente peut réduire le temps d'inactivité du calcul Neon. [Archivage des branches Neon](https://neon.com/docs/guides/branch-archiving)

Exécuter périodiquement `python manage.py clearsessions` sur la base active. Django supprime alors les sessions expirées et les agrégats de démonstration liés.

### Ordre de release

Vérifier les variables de la branche Preview, puis lancer son déploiement avec une base isolée. Tester `/live/`, `/health/`, l'accès public par `/?demo=1`, l'incrément après prédiction, l'isolation dans un autre navigateur, les permissions, les statiques et FR/EN. Valider ensuite la CI et répéter ces vérifications sur la Production. Conserver l'ancien déploiement et la sauvegarde jusqu'à confirmation du bon fonctionnement. [Intégration Git de Vercel](https://vercel.com/docs/git)
