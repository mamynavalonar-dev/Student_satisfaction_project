from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
MANAGE = ROOT / "manage.py"
VERIFY_RELEASE = ROOT / "scripts" / "verify_release.py"


def env_bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def run(command: list[str], env: dict[str, str]) -> None:
    print("+ " + " ".join(command), flush=True)
    subprocess.run(command, cwd=ROOT, env=env, check=True)


def supabase_database(url: str) -> tuple[str, str] | None:
    connection = urlsplit(url)
    host = connection.hostname or ""
    if host.endswith(".pooler.supabase.com"):
        _, _, project = unquote(connection.username or "").rpartition(".")
    elif host.startswith("db.") and host.endswith(".supabase.co"):
        project = host.removeprefix("db.").removesuffix(".supabase.co")
    else:
        return None
    database = unquote(connection.path.removeprefix("/")) or "postgres"
    return project, database


def main() -> int:
    target = os.environ.get("VERCEL_ENV", "").strip().lower()

    if target not in {"preview", "production"}:
        print(
            "VERCEL_BUILD_SKIP: environnement Vercel "
            f"{target or 'absent'} ; aucun bootstrap distant."
        )
        return 0

    database_url = os.environ.get("DATABASE_URL", "").strip()
    if not database_url:
        raise RuntimeError(
            f"DATABASE_URL est obligatoire pour un build Vercel {target}."
        )

    command_env = os.environ.copy()
    unpooled = os.environ.get("DATABASE_URL_UNPOOLED", "").strip()
    runtime_database = supabase_database(database_url)

    if unpooled:
        migration_database = supabase_database(unpooled)
        if (runtime_database or migration_database) and runtime_database != migration_database:
            raise RuntimeError(
                "DATABASE_URL et DATABASE_URL_UNPOOLED doivent viser la même base Supabase."
            )
        command_env["DATABASE_URL"] = unpooled
        db_mode = "directe/non poolée pour migrations"
    else:
        db_mode = "DATABASE_URL disponible"

    commands = [
        [sys.executable, str(VERIFY_RELEASE)],
        [sys.executable, str(MANAGE), "migrate", "--noinput"],
        [sys.executable, str(MANAGE), "setup_roles"],
    ]

    if env_bool("PORTFOLIO_DEMO_ENABLED"):
        commands.append(
            [sys.executable, str(MANAGE), "bootstrap_portfolio"]
        )

    print("VERCEL_BUILD_TARGET:", target, "| DB:", db_mode)
    if runtime_database:
        print("VERCEL_BUILD_DB_PROVIDER: Supabase")

    if env_bool("VERCEL_BUILD_DRY_RUN"):
        for command in commands:
            print("DRY_RUN:", " ".join(command))
        print("VERCEL_BUILD_DRY_RUN_OK")
        return 0

    for command in commands:
        run(command, command_env)

    print("VERCEL_BUILD_OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
