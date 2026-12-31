from logging.config import fileConfig
import os
import sys
from pathlib import Path
from alembic import context
from sqlalchemy.engine import make_url
from sqlalchemy import engine_from_config, pool
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from safeyatra.accounts import integrate_accounts
from flask import Flask

config = context.config
if config.config_file_name is not None: fileConfig(config.config_file_name)
url = os.environ.get("MIGRATION_DATABASE_URL") or os.environ.get("DATABASE_URL")
if not url: raise RuntimeError("Set DATABASE_URL to the isolated statewide development database before migrating.")
if url.startswith("postgres://"): url = "postgresql+psycopg://" + url[len("postgres://"):]
elif url.startswith("postgresql://"): url = "postgresql+psycopg://" + url[len("postgresql://"):]
config.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
target_metadata = None

def get_metadata():
    app = Flask(__name__)
    integrate_accounts(app, database_url=None)
    return app.extensions["safeyatra_accounts"]["models"][0].metadata

target_metadata = get_metadata()

def run_migrations_offline():
    context.configure(url=config.get_main_option("sqlalchemy.url"), target_metadata=target_metadata, literal_binds=True, dialect_opts={"paramstyle":"named"}, compare_type=True)
    with context.begin_transaction(): context.run_migrations()

def run_migrations_online():
    connectable = engine_from_config(config.get_section(config.config_ini_section), prefix="sqlalchemy.", poolclass=pool.NullPool, connect_args={"sslmode":(make_url(url).query.get("sslmode") if make_url(url).query.get("sslmode") in ("verify-full", "verify-ca") else "require")} if url.startswith("postgresql+") else {})
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)
        with context.begin_transaction(): context.run_migrations()

if context.is_offline_mode(): run_migrations_offline()
else: run_migrations_online()
