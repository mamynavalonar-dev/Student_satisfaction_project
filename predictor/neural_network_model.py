# predictor/neural_network_model.py
from __future__ import annotations

import logging
import warnings
import os
import unicodedata
from datetime import datetime
from pathlib import Path
from uuid import uuid4

import joblib
import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.metrics import (
    accuracy_score,
    confusion_matrix,
    f1_score,
    make_scorer,
    precision_score,
    recall_score,
)
from sklearn.model_selection import (
    GridSearchCV,
    StratifiedGroupKFold,
    StratifiedKFold,
    train_test_split,
)
from sklearn.neural_network import MLPClassifier
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

from .models import ModelTraining

# V14C227_ARTIFACT_REASON_SOURCE
def _localized_artifact_reason(kind, **values):
    from django.utils.translation import get_language

    language = str(get_language() or "").lower()
    is_english = language.startswith("en")

    if kind == "missing_joblib":
        if is_english:
            return "Missing .joblib file."
        return "Fichier .joblib introuvable."

    if kind == "sklearn_version":
        saved = values.get("saved", "")
        current = values.get("current", "")

        if is_english:
            return (
                f"Saved with scikit-learn {saved}; "
                f"current environment {current}. "
                "Retrain this model before activation."
            )

        return (
            f"Enregistré avec scikit-learn {saved}, "
            f"environnement actuel {current}. "
            "Réentraînez ce modèle avant de l'activer."
        )

    return str(values.get("fallback", ""))


logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parent.parent
MODEL_DIR = BASE_DIR / "model_artifacts"

FEATURE_COLUMNS = [
    "qualite_enseignement",
    "charge_travail",
    "interactivite",
    "type_cours",
    "niveau_etudiant",
]
REQUIRED_COLUMNS = FEATURE_COLUMNS + ["satisfaction"]
NUMERIC_COLUMNS = ["qualite_enseignement", "charge_travail", "interactivite"]
CATEGORICAL_COLUMNS = ["type_cours", "niveau_etudiant"]
ALLOWED_TYPES = {"présentiel", "distanciel", "hybride"}
ALLOWED_LEVELS = {"L1", "L2", "L3", "M1", "M2"}
MAX_BATCH_ROWS = 5000


def _ascii_key(value: object) -> str:
    text = str(value).strip().lower()
    return "".join(
        char for char in unicodedata.normalize("NFKD", text)
        if not unicodedata.combining(char)
    )


def _normalize_type(value: object) -> str:
    key = _ascii_key(value)
    mapping = {
        "presentiel": "présentiel",
        "distanciel": "distanciel",
        "hybride": "hybride",
    }
    return mapping.get(key, str(value).strip().lower())


def _normalize_satisfaction(series: pd.Series) -> pd.Series:
    numeric = pd.to_numeric(series, errors="coerce")

    if numeric.notna().all():
        return numeric

    mapping = {
        "1": 1,
        "0": 0,
        "satisfait": 1,
        "satisfaite": 1,
        "oui": 1,
        "true": 1,
        "non satisfait": 0,
        "non satisfaite": 0,
        "insatisfait": 0,
        "insatisfaite": 0,
        "non": 0,
        "false": 0,
    }
    aliases = series.astype(str).str.strip().str.lower().map(mapping)
    return numeric.fillna(aliases)


def validate_training_dataframe(df: pd.DataFrame) -> pd.DataFrame:
    """Valide et normalise un CSV d'entraînement avant tout apprentissage."""
    if df is None or df.empty:
        raise ValueError("Le fichier CSV est vide.")

    data = df.copy()
    data.columns = [str(column).strip() for column in data.columns]

    missing = [column for column in REQUIRED_COLUMNS if column not in data.columns]
    extra = [column for column in data.columns if column not in REQUIRED_COLUMNS]

    if missing:
        raise ValueError(f"Colonnes manquantes : {', '.join(missing)}")
    if extra:
        raise ValueError(
            "Colonnes supplémentaires non autorisées : " + ", ".join(extra)
        )

    data = data[REQUIRED_COLUMNS].copy()

    for column in NUMERIC_COLUMNS:
        values = pd.to_numeric(data[column], errors="coerce")
        if values.isna().any():
            raise ValueError(f"La colonne '{column}' contient des valeurs non numériques ou vides.")
        if not np.isfinite(values.to_numpy(dtype=float)).all():
            raise ValueError(f"La colonne '{column}' contient une valeur infinie.")
        if not ((values >= 1) & (values <= 7)).all():
            raise ValueError(f"La colonne '{column}' doit contenir uniquement des valeurs de 1 à 7.")
        if not np.equal(values, np.floor(values)).all():
            raise ValueError(f"La colonne '{column}' doit contenir uniquement des entiers.")
        data[column] = values.astype(int)

    data["type_cours"] = data["type_cours"].map(_normalize_type)
    invalid_types = sorted(set(data["type_cours"]) - ALLOWED_TYPES)
    if invalid_types:
        raise ValueError(
            "Valeurs invalides dans 'type_cours' : " + ", ".join(invalid_types)
        )

    data["niveau_etudiant"] = data["niveau_etudiant"].astype(str).str.strip().str.upper()
    invalid_levels = sorted(set(data["niveau_etudiant"]) - ALLOWED_LEVELS)
    if invalid_levels:
        raise ValueError(
            "Valeurs invalides dans 'niveau_etudiant' : " + ", ".join(invalid_levels)
        )

    satisfaction = _normalize_satisfaction(data["satisfaction"])
    if not satisfaction.isin([0, 1]).all():
        raise ValueError("La colonne 'satisfaction' doit contenir uniquement 0 ou 1.")
    data["satisfaction"] = satisfaction.astype(int)

    classes = set(data["satisfaction"].unique())
    if classes != {0, 1}:
        raise ValueError("Le CSV doit contenir les deux classes : 0 (insatisfait) et 1 (satisfait).")

    duplicate_count = int(data.duplicated().sum())
    if duplicate_count:
        data = data.drop_duplicates().reset_index(drop=True)

    if len(data) < 20:
        raise ValueError("Le CSV doit contenir au moins 20 lignes distinctes pour entraîner le modèle.")

    class_counts = data["satisfaction"].value_counts()
    if int(class_counts.min()) < 5:
        raise ValueError("Chaque classe doit contenir au moins 5 observations distinctes.")

    data.attrs["duplicates_removed"] = duplicate_count
    return data


def preprocess_data(df: pd.DataFrame):
    """Compatibilité : retourne les variables brutes validées et la cible."""
    data = validate_training_dataframe(df)
    return data[FEATURE_COLUMNS].copy(), data["satisfaction"].copy()


def _make_one_hot_encoder():
    # Compatibilité scikit-learn avant/après 1.2.
    try:
        return OneHotEncoder(handle_unknown="ignore", sparse_output=False)
    except TypeError:
        return OneHotEncoder(handle_unknown="ignore", sparse=False)


DEFAULT_CV_SPLITS = 3
DEFAULT_PARAM_GRID = {
    "classifier__hidden_layer_sizes": [
        (64, 32),
        (128, 64, 32),
    ],
    "classifier__alpha": [0.0001, 0.001],
}


def _build_pipeline(
    *,
    hidden_layer_sizes=(128, 64, 32),
    alpha=0.001,
    early_stopping=True,
) -> Pipeline:
    preprocessor = ColumnTransformer(
        transformers=[
            ("numeric", StandardScaler(), NUMERIC_COLUMNS),
            ("categorical", _make_one_hot_encoder(), CATEGORICAL_COLUMNS),
        ],
        remainder="drop",
    )

    classifier = MLPClassifier(
        hidden_layer_sizes=tuple(hidden_layer_sizes),
        activation="relu",
        solver="adam",
        alpha=float(alpha),
        max_iter=1000,
        random_state=42,
        early_stopping=early_stopping,
        validation_fraction=0.1,
    )

    return Pipeline([
        ("preprocessor", preprocessor),
        ("classifier", classifier),
    ])


def _tuning_scoring():
    return {
        "accuracy": make_scorer(accuracy_score),
        "precision": make_scorer(precision_score, zero_division=0),
        "recall": make_scorer(recall_score, zero_division=0),
        "f1": make_scorer(f1_score, zero_division=0),
    }


def _make_model_search(*, cv_splits=DEFAULT_CV_SPLITS, param_grid=None, grouped=False):
    if int(cv_splits) < 2:
        raise ValueError("La validation croisée nécessite au moins 2 plis.")

    grid = param_grid or DEFAULT_PARAM_GRID
    splitter = StratifiedGroupKFold if grouped else StratifiedKFold
    cv = splitter(
        n_splits=int(cv_splits),
        shuffle=True,
        random_state=42,
    )

    return GridSearchCV(
        estimator=_build_pipeline(early_stopping=not grouped),
        param_grid=grid,
        scoring=_tuning_scoring(),
        refit="f1",
        cv=cv,
        n_jobs=1,
        return_train_score=False,
        error_score="raise",
    )


def _python_param_value(value):
    if isinstance(value, tuple):
        return [int(item) for item in value]
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        return float(value)
    return value


def _model_selection_payload(search, *, requested_cv_splits: int):
    best_index = int(search.best_index_)
    results = search.cv_results_

    def mean(metric):
        return float(results[f"mean_test_{metric}"][best_index])

    def std(metric):
        return float(results[f"std_test_{metric}"][best_index])

    candidates = []
    for index, params in enumerate(results["params"]):
        candidates.append(
            {
                "hidden_layer_sizes": _python_param_value(
                    params.get("classifier__hidden_layer_sizes")
                ),
                "alpha": float(params.get("classifier__alpha")),
                "accuracy_mean": float(results["mean_test_accuracy"][index]),
                "accuracy_std": float(results["std_test_accuracy"][index]),
                "precision_mean": float(results["mean_test_precision"][index]),
                "precision_std": float(results["std_test_precision"][index]),
                "recall_mean": float(results["mean_test_recall"][index]),
                "recall_std": float(results["std_test_recall"][index]),
                "f1_mean": float(results["mean_test_f1"][index]),
                "f1_std": float(results["std_test_f1"][index]),
                "rank_f1": int(results["rank_test_f1"][index]),
            }
        )

    best_params = search.best_params_
    return {
        "method": "GridSearchCV",
        "selection_metric": "f1",
        "requested_cv_splits": int(requested_cv_splits),
        "cv_splits": int(search.n_splits_),
        "candidate_count": int(len(results["params"])),
        "selected_hidden_layer_sizes": _python_param_value(
            best_params["classifier__hidden_layer_sizes"]
        ),
        "selected_alpha": float(best_params["classifier__alpha"]),
        "accuracy_mean": mean("accuracy"),
        "accuracy_std": std("accuracy"),
        "precision_mean": mean("precision"),
        "precision_std": std("precision"),
        "recall_mean": mean("recall"),
        "recall_std": std("recall"),
        "f1_mean": mean("f1"),
        "f1_std": std("f1"),
        "refit_time_seconds": float(getattr(search, "refit_time_", 0.0)),
        "candidates": candidates,
    }


def _binary_group_splits(cv, X, y, groups):
    for train_indices, test_indices in cv.split(X, y, groups):
        if y.iloc[train_indices].nunique() == y.iloc[test_indices].nunique() == 2:
            yield train_indices, test_indices


def train_model(
    df: pd.DataFrame,
    *,
    param_grid=None,
    cv_splits=DEFAULT_CV_SPLITS,
):
    # Protocole : split externe d'abord, tuning uniquement sur X_train,
    # puis une seule évaluation finale sur X_test jamais utilisé pour la sélection.
    data = validate_training_dataframe(df)
    duplicates_removed = int(data.attrs.get("duplicates_removed", 0))

    try:
        X = data[FEATURE_COLUMNS].copy()
        y = data["satisfaction"].copy()
        grouped = X.duplicated().any()
        if grouped:
            groups = X.groupby(FEATURE_COLUMNS, sort=False).ngroup()
            holdout = StratifiedGroupKFold(n_splits=5, shuffle=True, random_state=42)
            split = next(_binary_group_splits(holdout, X, y, groups), None)
            if split is None:
                raise ValueError("Les profils répétés ne permettent pas un test avec les deux classes.")
            train_indices, test_indices = split
            X_train, X_test = X.iloc[train_indices], X.iloc[test_indices]
            y_train, y_test = y.iloc[train_indices], y.iloc[test_indices]
            train_groups = groups.iloc[train_indices]
            minority_train_count = int(train_groups.groupby(y_train.to_numpy()).nunique().min())
        else:
            X_train, X_test, y_train, y_test = train_test_split(
                X, y, test_size=0.2, random_state=42, stratify=y
            )
            minority_train_count = int(y_train.value_counts().min())

        requested_cv_splits = int(cv_splits)
        if requested_cv_splits < 2:
            raise ValueError("La validation croisée nécessite au moins 2 plis.")

        effective_cv_splits = min(requested_cv_splits, minority_train_count)
        if effective_cv_splits < 2:
            raise ValueError(
                "Pas assez d'observations par classe dans le train pour la validation croisée."
            )

        search = _make_model_search(
            cv_splits=effective_cv_splits,
            param_grid=param_grid,
            grouped=grouped,
        )
        if grouped:
            splits = list(_binary_group_splits(search.cv, X_train, y_train, train_groups))
            if len(splits) != effective_cv_splits:
                raise ValueError(
                    "Les profils répétés ne permettent pas une validation croisée "
                    "avec les deux classes dans chaque pli."
                )
            search.cv = splits
        search.fit(X_train, y_train)

        # GridSearchCV avec refit='f1' réentraîne le meilleur pipeline
        # sur tout X_train. Le hold-out X_test n'a participé à aucun choix.
        pipeline = search.best_estimator_
        selection = _model_selection_payload(
            search,
            requested_cv_splits=requested_cv_splits,
        )

        y_pred = pipeline.predict(X_test)

        accuracy = float(accuracy_score(y_test, y_pred))
        precision = float(precision_score(y_test, y_pred, zero_division=0))
        recall = float(recall_score(y_test, y_pred, zero_division=0))
        f1 = float(f1_score(y_test, y_pred, zero_division=0))
        matrix = confusion_matrix(y_test, y_pred, labels=[0, 1]).tolist()

        metrics = {
            "accuracy": accuracy,
            "precision": precision,
            "recall": recall,
            "f1": f1,
            "confusion_matrix": matrix,
            "dataset_size": int(len(data)),
            "train_size": int(len(X_train)),
            "test_size": int(len(X_test)),
            "split_strategy": "grouped" if grouped else "stratified",
            "duplicates_removed": duplicates_removed,
            "cv_folds": int(selection["cv_splits"]),
            "cv_accuracy_mean": float(selection["accuracy_mean"]),
            "cv_accuracy_std": float(selection["accuracy_std"]),
            "cv_precision_mean": float(selection["precision_mean"]),
            "cv_precision_std": float(selection["precision_std"]),
            "cv_recall_mean": float(selection["recall_mean"]),
            "cv_recall_std": float(selection["recall_std"]),
            "cv_f1_mean": float(selection["f1_mean"]),
            "cv_f1_std": float(selection["f1_std"]),
            "selected_hidden_layer_sizes": list(
                selection["selected_hidden_layer_sizes"]
            ),
            "selected_alpha": float(selection["selected_alpha"]),
            "candidate_count": int(selection["candidate_count"]),
        }

        MODEL_DIR.mkdir(parents=True, exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        model_filename = (
            f"student_satisfaction_model_{timestamp}_{uuid4().hex[:8]}.joblib"
        )
        model_path = MODEL_DIR / model_filename
        temp_path = model_path.with_suffix(".tmp")

        model_data = {
            "schema_version": 3,
            "pipeline": pipeline,
            "metrics": metrics,
            "model_selection": selection,
            "accuracy": accuracy,
            "training_date": datetime.now(),
            "feature_names": FEATURE_COLUMNS,
            "target_name": "satisfaction",
            "explanation_background": X_train.sample(
                n=min(40, len(X_train)),
                random_state=42,
            ).to_dict(orient="records"),
            "explanation_reference": {
                "features": X_test.to_dict(orient="records"),
                "target": [int(value) for value in y_test.tolist()],
            },
        }

        joblib.dump(model_data, temp_path, compress=3)
        os.replace(temp_path, model_path)

        relative_model_path = model_path.relative_to(BASE_DIR).as_posix()
        return accuracy, relative_model_path, metrics

    except ValueError:
        raise
    except Exception as exc:
        logger.exception("Échec interne de l'entraînement du modèle")
        raise RuntimeError(
            "Une erreur interne est survenue pendant l'entraînement du modèle."
        ) from exc


def _resolve_model_path(stored_path: str) -> Path | None:
    path = Path(stored_path)
    candidates = []

    if path.is_absolute():
        candidates.append(path)
        # Permet de déplacer le projet tout en conservant les anciens enregistrements DB.
        candidates.extend([
            BASE_DIR / path.name,
            MODEL_DIR / path.name,
        ])
    else:
        candidates.extend([
            BASE_DIR / path,
            MODEL_DIR / path.name,
            BASE_DIR / path.name,
        ])

    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None




class ModelVersionMismatchError(ValueError):
    """Artefact scikit-learn sérialisé avec une autre version."""

    def __init__(self, original_version, current_version):
        self.original_version = str(original_version)
        self.current_version = str(current_version)
        super().__init__(
            "Version scikit-learn incompatible : "
            f"modèle {self.original_version}, "
            f"environnement {self.current_version}."
        )


def _load_joblib_strict(model_path):
    """Charge un joblib en refusant explicitement les versions sklearn différentes."""
    from sklearn.exceptions import InconsistentVersionWarning

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", InconsistentVersionWarning)
            return joblib.load(model_path)
    except InconsistentVersionWarning as exc:
        raise ModelVersionMismatchError(
            exc.original_sklearn_version,
            exc.current_sklearn_version,
        ) from exc

def _classify_model_artifact(model_data):
    # Vérifie la structure minimale nécessaire à la prédiction.
    if not isinstance(model_data, dict):
        return False, "Inconnu", "L'artefact n'est pas un dictionnaire attendu."

    pipeline = model_data.get("pipeline")
    if pipeline is not None:
        if callable(getattr(pipeline, "predict", None)) and callable(
            getattr(pipeline, "predict_proba", None)
        ):
            schema_version = model_data.get("schema_version")
            label = f"Pipeline v{schema_version}" if schema_version is not None else "Pipeline"
            return True, label, ""
        return False, "Pipeline invalide", "Le pipeline ne fournit pas predict() et predict_proba()."

    required_legacy = {"model", "scaler", "label_encoders"}
    if required_legacy.issubset(model_data):
        model = model_data.get("model")
        scaler = model_data.get("scaler")
        encoders = model_data.get("label_encoders")
        if (
            callable(getattr(model, "predict", None))
            and callable(getattr(model, "predict_proba", None))
            and callable(getattr(scaler, "transform", None))
            and isinstance(encoders, dict)
        ):
            return True, "Ancien format", ""
        return False, "Ancien format invalide", "Les composants historiques du modèle sont incomplets."

    return (
        False,
        "Format non reconnu",
        "L'artefact ne contient ni pipeline actuel ni structure historique compatible.",
    )


def inspect_model_artifact(stored_path: str):
    """Retourne des métadonnées sûres pour l'interface de gestion des modèles."""
    result = {
        "available": False,
        "compatible": False,
        "format_label": "Indisponible",
        "reason": "",
        "resolved_path": None,
        "file_name": Path(str(stored_path or "")).name or "—",
        "file_size_mb": None,
        "metrics": {},
        "schema_version": None,
    }

    model_path = _resolve_model_path(stored_path)
    if model_path is None:
        result["reason"] = _localized_artifact_reason("missing_joblib")
        return result

    result["available"] = True
    result["resolved_path"] = str(model_path)

    try:
        result["file_size_mb"] = round(model_path.stat().st_size / (1024 * 1024), 2)
    except OSError:
        pass

    try:
        model_data = _load_joblib_strict(model_path)
    except ModelVersionMismatchError as exc:
        result["compatible"] = False
        result["format_label"] = "Version scikit-learn différente"
        result["reason"] = (
            f"Enregistré avec scikit-learn {exc.original_version}, "
            f"environnement actuel {exc.current_version}. "
            "Réentraînez ce modèle avant de l'activer."
        )
        return result
    except Exception as exc:
        logger.exception("Impossible d'inspecter l'artefact %s", model_path)
        result["reason"] = f"Artefact illisible : {exc.__class__.__name__}."
        return result

    compatible, format_label, reason = _classify_model_artifact(model_data)
    result["compatible"] = compatible
    result["format_label"] = format_label
    result["reason"] = reason
    result["schema_version"] = (
        model_data.get("schema_version") if isinstance(model_data, dict) else None
    )

    metrics = model_data.get("metrics") if isinstance(model_data, dict) else None
    if isinstance(metrics, dict):
        clean_metrics = {}
        for key in (
            "accuracy",
            "precision",
            "recall",
            "f1",
            "train_size",
            "test_size",
            "dataset_size",
        ):
            value = metrics.get(key)
            if value is None:
                continue
            try:
                clean_metrics[key] = float(value)
            except (TypeError, ValueError):
                continue
        result["metrics"] = clean_metrics

    return result

def load_model_artifact(stored_path: str):
    """Charge un artefact historique seulement s'il est disponible et compatible."""
    model_path = _resolve_model_path(stored_path)
    if model_path is None:
        raise FileNotFoundError(
            "Le fichier .joblib associé à cet entraînement est introuvable."
        )

    try:
        model_data = _load_joblib_strict(model_path)
    except ModelVersionMismatchError as exc:
        raise ValueError(
            "Version scikit-learn incompatible : "
            f"modèle {exc.original_version}, "
            f"environnement {exc.current_version}. "
            "Réentraînez le modèle avant de l'activer."
        ) from exc
    except Exception as exc:
        logger.exception("Impossible de charger l'artefact historique %s", model_path)
        raise ValueError(
            "Le fichier du modèle existe mais ne peut pas être chargé."
        ) from exc

    compatible, _format_label, reason = _classify_model_artifact(model_data)
    if not compatible:
        raise ValueError(reason or "Le format de ce modèle n'est pas compatible.")

    return model_data, model_path

def load_current_model():
    """Charge le modèle actif ; journalise les erreurs au lieu de les masquer."""
    try:
        active_training = ModelTraining.objects.filter(is_active=True).latest("training_date")
    except ModelTraining.DoesNotExist:
        return None

    try:
        model_data, _ = load_model_artifact(active_training.model_file)
        return model_data
    except (ValueError, FileNotFoundError):
        logger.exception("Impossible de charger le modèle actif")
        return None


def _validate_prediction_input(input_data: dict) -> pd.DataFrame:
    missing = [column for column in FEATURE_COLUMNS if column not in input_data]
    if missing:
        raise ValueError("Données de prédiction incomplètes : " + ", ".join(missing))

    row = dict(input_data)
    for column in NUMERIC_COLUMNS:
        try:
            value = int(row[column])
        except (TypeError, ValueError) as exc:
            raise ValueError(f"'{column}' doit être un entier de 1 à 7.") from exc
        if not 1 <= value <= 7:
            raise ValueError(f"'{column}' doit être compris entre 1 et 7.")
        row[column] = value

    row["type_cours"] = _normalize_type(row["type_cours"])
    if row["type_cours"] not in ALLOWED_TYPES:
        raise ValueError("Type de cours inconnu.")

    row["niveau_etudiant"] = str(row["niveau_etudiant"]).strip().upper()
    if row["niveau_etudiant"] not in ALLOWED_LEVELS:
        raise ValueError("Niveau étudiant inconnu.")

    return pd.DataFrame([row], columns=FEATURE_COLUMNS)



def validate_prediction_dataframe(df: pd.DataFrame, *, max_rows: int = MAX_BATCH_ROWS) -> pd.DataFrame:
    """Valide un lot de prédictions sans exiger de colonne cible satisfaction."""
    if df is None or df.empty:
        raise ValueError("Le fichier CSV est vide.")

    data = df.copy()
    data.columns = [str(column).strip() for column in data.columns]

    missing = [column for column in FEATURE_COLUMNS if column not in data.columns]
    extra = [column for column in data.columns if column not in FEATURE_COLUMNS]

    if missing:
        raise ValueError("Colonnes manquantes : " + ", ".join(missing))
    if extra:
        raise ValueError(
            "Colonnes supplémentaires non autorisées : " + ", ".join(extra)
        )

    data = data[FEATURE_COLUMNS].copy()

    if len(data) > max_rows:
        raise ValueError(
            f"Le CSV contient {len(data)} lignes ; la limite est de {max_rows} lignes par lot."
        )

    for column in NUMERIC_COLUMNS:
        values = pd.to_numeric(data[column], errors="coerce")
        if values.isna().any():
            raise ValueError(
                f"La colonne '{column}' contient des valeurs non numériques ou vides."
            )
        if not np.isfinite(values.to_numpy(dtype=float)).all():
            raise ValueError(f"La colonne '{column}' contient une valeur infinie.")
        if not ((values >= 1) & (values <= 7)).all():
            raise ValueError(
                f"La colonne '{column}' doit contenir uniquement des valeurs de 1 à 7."
            )
        if not np.equal(values, np.floor(values)).all():
            raise ValueError(
                f"La colonne '{column}' doit contenir uniquement des entiers."
            )
        data[column] = values.astype(int)

    data["type_cours"] = data["type_cours"].map(_normalize_type)
    invalid_types = sorted(set(data["type_cours"]) - ALLOWED_TYPES)
    if invalid_types:
        raise ValueError(
            "Valeurs invalides dans 'type_cours' : " + ", ".join(invalid_types)
        )

    data["niveau_etudiant"] = (
        data["niveau_etudiant"].astype(str).str.strip().str.upper()
    )
    invalid_levels = sorted(set(data["niveau_etudiant"]) - ALLOWED_LEVELS)
    if invalid_levels:
        raise ValueError(
            "Valeurs invalides dans 'niveau_etudiant' : " + ", ".join(invalid_levels)
        )

    return data.reset_index(drop=True)


def predict_satisfaction_batch(model_data, df: pd.DataFrame) -> pd.DataFrame:
    """Prédit un DataFrame complet en une seule opération vectorisée."""
    data = validate_prediction_dataframe(df)

    try:
        if "pipeline" in model_data:
            pipeline = model_data["pipeline"]
            predictions = np.asarray(pipeline.predict(data), dtype=int)
            probability_matrix = np.asarray(pipeline.predict_proba(data), dtype=float)
            classes = getattr(pipeline, "classes_", None)
            if classes is None:
                classes = pipeline.named_steps["classifier"].classes_
        else:
            model = model_data["model"]
            scaler = model_data["scaler"]
            label_encoders = model_data["label_encoders"]
            legacy_df = data.copy()

            for column, encoder in label_encoders.items():
                values = legacy_df[column].tolist()
                known_values = set(encoder.classes_)
                unknown_values = sorted({value for value in values if value not in known_values})
                if unknown_values:
                    raise ValueError(
                        f"La valeur '{unknown_values[0]}' n'existait pas dans les données utilisées "
                        "par cet ancien modèle. Réentraînez le modèle avec un CSV à jour."
                    )
                legacy_df[column] = encoder.transform(values)

            if "feature_names" in model_data:
                legacy_df = legacy_df[model_data["feature_names"]]

            scaled = scaler.transform(legacy_df)
            predictions = np.asarray(model.predict(scaled), dtype=int)
            probability_matrix = np.asarray(model.predict_proba(scaled), dtype=float)
            classes = model.classes_

        class_values = [int(value) for value in classes]
        if 0 not in class_values or 1 not in class_values:
            raise ValueError("Le modèle actif ne contient pas les deux classes 0 et 1.")

        satisfied_index = class_values.index(1)
        unsatisfied_index = class_values.index(0)
        probability_satisfied = probability_matrix[:, satisfied_index] * 100.0
        probability_unsatisfied = probability_matrix[:, unsatisfied_index] * 100.0
        confidence = np.where(
            predictions == 1,
            probability_satisfied,
            probability_unsatisfied,
        )

        result = data.copy()
        result["predicted_satisfaction"] = predictions.astype(int)
        result["prediction_label"] = np.where(
            predictions == 1,
            "Satisfait",
            "Non satisfait",
        )
        result["probability_satisfied"] = np.round(probability_satisfied, 2)
        result["probability_unsatisfied"] = np.round(probability_unsatisfied, 2)
        result["confidence"] = np.round(confidence, 2)
        return result

    except ValueError:
        raise
    except Exception as exc:
        logger.exception("Échec de la prédiction par lot")
        raise RuntimeError(
            "Une erreur interne est survenue pendant la prédiction par lot."
        ) from exc

def _format_prediction(prediction: int, probabilities: dict[int, float]):
    probability_satisfied = float(probabilities.get(1, 0.0))
    probability_unsatisfied = float(probabilities.get(0, 0.0))
    prediction_probability = (
        probability_satisfied if prediction == 1 else probability_unsatisfied
    )

    return {
        "prediction": int(prediction),
        "probability_satisfied": probability_satisfied * 100,
        "probability_unsatisfied": probability_unsatisfied * 100,
        "satisfaction_text": "Satisfait" if prediction == 1 else "Non satisfait",
        "prediction_probability": prediction_probability * 100,
    }


def predict_satisfaction(model_data, input_data):
    """Prédit la satisfaction, avec compatibilité des anciens artefacts joblib."""
    try:
        input_df = _validate_prediction_input(input_data)

        if "pipeline" in model_data:
            pipeline = model_data["pipeline"]
            prediction = int(pipeline.predict(input_df)[0])
            probability_values = pipeline.predict_proba(input_df)[0]
            classes = pipeline.named_steps["classifier"].classes_
            probabilities = {
                int(class_value): float(probability)
                for class_value, probability in zip(classes, probability_values)
            }
            return _format_prediction(prediction, probabilities)

        # Compatibilité avec les modèles historiques déjà enregistrés.
        model = model_data["model"]
        scaler = model_data["scaler"]
        label_encoders = model_data["label_encoders"]
        legacy_df = input_df.copy()

        for column, encoder in label_encoders.items():
            value = legacy_df[column].iloc[0]
            if value not in set(encoder.classes_):
                raise ValueError(
                    f"La valeur '{value}' n'existait pas dans les données utilisées par cet ancien modèle. "
                    "Réentraînez le modèle avec un CSV à jour."
                )
            legacy_df[column] = encoder.transform([value])

        if "feature_names" in model_data:
            legacy_df = legacy_df[model_data["feature_names"]]

        scaled = scaler.transform(legacy_df)
        prediction = int(model.predict(scaled)[0])
        probability_values = model.predict_proba(scaled)[0]
        probabilities = {
            int(class_value): float(probability)
            for class_value, probability in zip(model.classes_, probability_values)
        }
        return _format_prediction(prediction, probabilities)

    except Exception as exc:
        logger.exception("Échec de la prédiction")
        raise ValueError(f"Erreur lors de la prédiction : {exc}") from exc
