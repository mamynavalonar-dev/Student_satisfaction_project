# Audit du portfolio Student Satisfaction

Audit du 10 décembre 2026. Le commit `138c420` sert de référence pour GitHub et le déploiement Vercel observé avant les correctifs documentés ici.

## Données et étiquetage

Le CSV du portfolio contient **2 000 observations entièrement synthétiques**, dont 883 satisfaites (44,15 %) et 1 117 non satisfaites. Les 2 000 combinaisons de caractéristiques sont uniques. La commande suivante reproduit toutes les lignes et leur ordre dans le CSV fourni.

```powershell
python generate_synthetic_data.py --rows 2000 --seed 42 --output "$env:TEMP/student-satisfaction-audit.csv"
Get-FileHash "$env:TEMP/student-satisfaction-audit.csv" -Algorithm SHA256
```

Le CSV fourni se trouve dans [data/](data/satisfaction_etudiants_synthetiques_v8_2000.csv). Son SHA-256 est `412686158b8543ccd844d28160518f0117f7d1932dc81d9e2ce20da02f63555a`. La comparaison des lignes reste valable si Git convertit les fins de ligne.

Le [générateur Python](generate_synthetic_data.py) énumère les 5 145 profils possibles et en tire 2 000 sans remise. Le poids d'un profil est le produit de cinq poids. Les notes du milieu de l'échelle sont favorisées et les poids de tirage des formats sont 45 % présentiel, 30 % distanciel et 25 % hybride. Après tirage sans remise, le CSV contient respectivement 829, 624 et 547 profils. Ces choix décrivent la simulation.

Pour chaque profil, le générateur construit un score latent, le transforme en probabilité par une sigmoïde, puis tire `satisfaction` selon une loi de Bernoulli. L'étiquette 1 représente la classe « satisfait » et 0 la classe « non satisfait ».

```text
score = -0,25 + 0,58 × (qualité − 4) + 0,48 × (interactivité − 4)
        − 0,24 × |charge − 4| + effet_format + effet_niveau + bruit N(0, 0,90²)
P(satisfaction=1) = 1 / (1 + exp(−score))
```

La version V8 étend le sujet initial. Elle utilise trois scores de 1 à 7, avec une **charge de travail perçue** de « très léger » à « très lourd », et cinq niveaux de L1 à M2. Le sujet décrivait une qualité et une interactivité de 1 à 5, une charge en heures hebdomadaires et trois niveaux, L1 à L3. L'interface de ce portfolio est un formulaire web Django, conformément au choix de mise en œuvre indiqué. Le modèle fourni et ses métriques documentent la V8. Un modèle prévu pour des heures ou une autre échelle demanderait un contrat d'entrée et une évaluation adaptés.

## Découpage, sélection et contrôle des fuites

1. Le code valide le CSV, normalise les catégories, retire les doublons exacts et sépare les cinq variables de la cible.
2. `train_test_split` crée **1 600 observations d'entraînement et 400 de test**, avec une stratification sur la cible et la graine 42. Les 400 observations contiennent 223 négatifs et 177 positifs.
3. Sur les 1 600 lignes de train, `GridSearchCV` compare quatre combinaisons dans **trois plis stratifiés**. Dans chaque pli, le pipeline apprend la standardisation des trois valeurs numériques et l'encodage one-hot du format et du niveau sur la partie entraînement du pli.
4. Le MLP réserve aussi 10 % de ce qu'il reçoit pour son arrêt anticipé. Ce contrôle interne suit l'accuracy. Le prétraitement est ajusté avant ce découpage interne, et les données de validation croisée et de test final restent à l'extérieur de cet ajustement.
5. Le meilleur réglage est choisi sur le **F1 moyen en validation croisée**, puis le pipeline est réajusté sur la partition de 1 600. Le test final fournit les chiffres affichés.

J'ai reconstruit le découpage depuis le CSV. Les 400 profils et étiquettes correspondent, dans l'ordre, à ceux conservés comme référence dans [l'artefact du portfolio](deployment/model/portfolio_model.joblib). Les moyennes et variances du scaler correspondent aux valeurs calculées sur le train. Les prédictions du pipeline sur le test reproduisent la matrice et les scores enregistrés. [Documentation sur les fuites de données dans scikit-learn](https://scikit-learn.org/stable/common_pitfalls.html#data-leakage)

**Défaut corrigé pour les nouveaux CSV.** Deux lignes aux mêmes caractéristiques et aux étiquettes opposées pouvaient se retrouver de part et d'autre d'un découpage. Le code regroupe maintenant ces observations pour le test et la validation croisée, et désactive l'arrêt anticipé interne dans ce cas, puisqu'il répartirait les lignes individuellement. Le test groupé vise environ 20 %. Une autre validation contrôlait la cible après conversion en entier, ce qui acceptait des valeurs comme 0,5. La vérification porte maintenant sur les valeurs 0 et 1 avant cette conversion.

## Choix du MLP et comparaison

Le MLP répond au sujet et permet d'apprendre des relations non linéaires, comme une charge optimale intermédiaire. Le réseau utilise ReLU et Adam. La grille a comparé `(64, 32)` et `(128, 64, 32)` avec `alpha` égal à 0,0001 ou 0,001. Le meilleur F1 moyen de la grille était **65,38 % ± 1,63 point** pour `(128, 64, 32)`, avec `alpha=0,001`. Les trois nombres sont les largeurs des couches cachées du réglage retenu. La recherche couvre quatre configurations.

Les références ont été entraînées sur les mêmes 1 600 observations et évaluées sur les mêmes 400. La régression logistique utilise les mêmes transformations, réajustées sur le train. Le classifieur majoritaire prédit toujours 0.

| Modèle | Accuracy | F1 positif | Précision positive | Rappel positif |
| --- | ---: | ---: | ---: | ---: |
| Prédiction de la classe majoritaire | 55,75 % | 0,00 % | 0,00 % | 0,00 % |
| Régression logistique | 71,75 % | 66,67 % | 69,75 % | 63,84 % |
| MLP du portfolio | 70,75 % | 66,28 % | 67,65 % | 64,97 % |

Le MLP classe correctement **283 cas sur 400**. Il trouve 115 des 177 cas satisfaits, en manque 62 et annonce à tort 55 satisfaits. Le F1 est la moyenne harmonique de la précision et du rappel de la classe « satisfait ». Il complète l'accuracy, qui mesure la proportion de classifications correctes pour les deux classes.

Sur ce découpage, la régression logistique gagne 1 point d'accuracy et 0,38 point de F1. Le MLP retrouve deux cas satisfaits de plus. Les écarts sont modestes sur 400 cas. Le MLP est conservé pour la démonstration pédagogique. Les résultats mesurent la capacité à reproduire des régularités de la simulation. Il manquerait une collecte auprès d'étudiants, une évaluation sur des cours ou cohortes distincts et une mesure de calibration pour étayer un usage réel. Les probabilités et les explications Shapley décrivent le modèle et sa référence.

### Recalcul des résultats sur le test

Depuis la racine du dépôt avec les dépendances installées, exécuter le code Python suivant. Il utilise uniquement l'artefact livré par ce dépôt.

```python
import joblib
import pandas as pd
from sklearn.base import clone
from sklearn.dummy import DummyClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, confusion_matrix, f1_score
from sklearn.model_selection import train_test_split
from sklearn.pipeline import make_pipeline

data = pd.read_csv("data/satisfaction_etudiants_synthetiques_v8_2000.csv")
mlp = joblib.load("deployment/model/portfolio_model.joblib")["pipeline"]
X_train, X_test, y_train, y_test = train_test_split(
    data[mlp.feature_names_in_], data["satisfaction"],
    test_size=0.2, stratify=data["satisfaction"], random_state=42,
)
logistic = make_pipeline(
    clone(mlp.named_steps["preprocessor"]),
    LogisticRegression(max_iter=1000, random_state=42),
).fit(X_train, y_train)
majority = DummyClassifier(strategy="most_frequent").fit(X_train, y_train)
for name, model in [("MLP", mlp), ("Logistique", logistic), ("Majoritaire", majority)]:
    pred = model.predict(X_test)
    print(name, accuracy_score(y_test, pred), f1_score(y_test, pred),
          confusion_matrix(y_test, pred).tolist())
```

## Parcours d'une prédiction et compte démo

* Le formulaire Django reçoit les cinq caractéristiques et valide les choix. Une erreur de saisie apparaît sous le champ concerné.
* Django charge l'artefact du modèle actif et vérifie son format et sa version scikit-learn. Le pipeline applique le scaler et le one-hot déjà appris. L'inférence renvoie la classe et les deux probabilités. La « confiance » affichée est la probabilité estimée de la classe prédite.
* L'explication individuelle est calculée à partir des cinq variables et d'un échantillon de référence. Un échec du calcul de l'explication laisse disponible le résultat principal.
* Une prédiction individuelle ordinaire est écrite dans `StudentFeedback`, puis l'application tente de créer une notification. Les prédictions par lot et celles de l'API produisent un résultat à consulter ou exporter.

Sur la production observée, le compte `portfolio-demo` a prédit « Satisfait » avec 87,0 % de confiance, puis l'accueil est resté à zéro. Le code calculait la prédiction et passait volontairement outre la création de `StudentFeedback`, tandis que l'accueil comptait cette table. Ce comportement explique le zéro observé avant correction.

Dans la version corrigée, la démo incrémente un agrégat lié à la session Django, avec des mises à jour atomiques de la base. L'accueil affiche le total et le détail par classe. Un autre visiteur connecté au même compte démarre à zéro, ainsi qu'une nouvelle session après déconnexion. Les saisies de démo restent hors de l'historique partagé. L'accueil et la prédiction retournent `Cache-Control: no-store` et la navigation partielle respecte ce contrôle. Le bootstrap conserve aussi le hash du mot de passe de la démo lorsque son secret est identique, pour éviter d'invalider les sessions au redéploiement.

Le test dans Chrome a aussi reproduit un défaut FR/EN après un retour vers l'accueil depuis une prédiction. Le formulaire de langue gardait l'adresse de la page précédente, ce qui pouvait afficher la prédiction sous l'URL de l'accueil. La navigation met maintenant à jour cette destination pour les sélecteurs de langue sur ordinateur et mobile.

## GitHub, Vercel, Neon, Supabase et UptimeRobot

| Contrôle | Constat au 10 décembre 2026 |
| --- | --- |
| GitHub et Vercel | Le déploiement Production marqué Ready est issu de `main` et du commit `138c420` (PR GitHub n° 3). La copie locale a été mise à jour sur ce commit avant les correctifs. |
| Site public et état PostgreSQL | Le site permet la prédiction de démo. Son endpoint `/health/` a retourné `{"status":"ok"}`, ce qui confirme le succès de `SELECT 1` sur la base utilisée à cet instant. |
| Neon | La console indique que la branche `production` a été archivée le 20 septembre 2026 après inactivité et qu'une requête peut la réactiver. Le tableau de bord consulté ne permet pas de relier l'archivage à un dépassement de quota. |
| Vercel et base active | Une connexion de démo en production a actualisé `auth_user.last_login` sur Supabase. La valeur dans Neon était restée inchangée lors d'une première connexion de contrôle. Ces relevés établissent que Vercel Production utilise Supabase. |
| Supabase et historique Neon | Chaque base contient un compte de démo, un enregistrement de modèle, une attribution de rôle et 22 migrations Django. Les deux bases contiennent zéro prédiction et zéro notification. Les migrations et le compte datent du 19 août dans Neon et du 22 septembre dans Supabase. Ce relevé indique une initialisation séparée de Supabase. Il reste compatible avec une reprise sélective éventuelle des réglages. |
| UptimeRobot | Le moniteur nommé « Student Satisfaction — Neon Health » est Up et interroge le `/health/` de Vercel toutes les cinq minutes. Le contrôle PostgreSQL du site cible donc Supabase. |

[Commit GitHub](https://github.com/mamynavalonar-dev/Student_satisfaction_project/commit/138c42071ef2bd21db986f429f8f358b9cdf15c7) · [Santé du site public](https://student-satisfaction-project-mamynavalonar-dev.vercel.app/health/)

Le [guide de déploiement](DEPLOYMENT.md#13-déploiement-sur-vercel-avec-postgresql) précise la configuration Supabase, les vérifications avant restauration et la séparation des environnements. Le nouveau `/live/` vérifie Django sans interroger la base. `/health/` reste disponible pour contrôler PostgreSQL. Le passage d'un fournisseur à l'autre demande de vérifier le contenu des deux bases et de préparer une sauvegarde.

Deux limites de Vercel subsistent pour les rôles privilégiés. Le réentraînement depuis le site écrit l'artefact sur le système de fichiers du serveur, qui ne fournit pas de stockage durable sur Vercel. Le téléchargement d'un lot requiert actuellement que le fichier temporaire soit disponible sur l'instance qui traite la seconde requête. Le chemin public de démo utilise l'artefact packagé et PostgreSQL. [Runtime et système de fichiers Vercel](https://vercel.com/docs/functions/runtimes)

## Réponse prête à adapter pour le recruteur

> Les 2 000 lignes proviennent d'un générateur Python reproductible. Il simule les caractéristiques d'un cours et tire la satisfaction selon une probabilité qui combine qualité, interactivité, charge de travail, format, niveau et bruit. L'étiquette 1 indique un avis simulé satisfait.
>
> J'ai utilisé une séparation stratifiée de 1 600 lignes d'entraînement et 400 de test. La validation croisée à trois plis est restée dans les 1 600 lignes, et le pipeline ajuste le prétraitement sur la partie d'entraînement de chaque pli. L'accuracy de 70,75 % et le F1 de 66,28 % proviennent du test final. Le modèle a correctement classé 283 cas sur 400, avec un rappel de 64,97 % pour la classe satisfait.
>
> Le MLP répond au sujet et peut représenter des relations non linéaires. Les couches 128, 64 et 32 ont obtenu le meilleur F1 de quatre configurations en validation croisée. Une comparaison ajoutée pendant l'audit donne 71,75 % d'accuracy et 66,67 % de F1 à la régression logistique sur le même test. Je conserve le MLP pour le projet pédagogique. Ces résultats restent propres à la simulation.
>
> Django valide les cinq champs, puis réutilise la standardisation et l'encodage appris par le modèle pour afficher la classe et sa probabilité. Une prédiction individuelle ordinaire peut alimenter l'historique. Pour votre essai, le zéro venait du mode démo, qui calcule un résultat en gardant les saisies hors de l'historique partagé. Le correctif préparé fait compter les prédictions de chaque visiteur pendant sa session.
