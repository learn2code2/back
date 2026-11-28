"""Entorno de Alembic: cómo se conecta y con qué compara.

- La URL se lee de DATABASE_URL (.env) a través de app.config, así no hay
  contraseñas en alembic.ini y basta con cambiar .env para migrar Tiger Cloud.
- target_metadata = SQLModel.metadata: con esto `alembic revision --autogenerate`
  compara nuestros modelos con la base de datos y propone los cambios.
  Lo específico de Timescale (hypertables, continuous aggregates) no lo detecta:
  eso se escribe a mano en las migraciones con op.execute(...).
"""

from logging.config import fileConfig

from sqlalchemy import engine_from_config, pool

from alembic import context
from app.config import get_settings
from app.models import SQLModel

config = context.config

# configparser interpreta "%" como interpolación: se escapa por si la
# contraseña de Tiger contiene ese carácter.
config.set_main_option("sqlalchemy.url", get_settings().database_url.replace("%", "%%"))

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = SQLModel.metadata


def run_migrations_offline() -> None:
    """Genera el SQL sin conectarse (alembic upgrade head --sql)."""
    context.configure(
        url=config.get_main_option("sqlalchemy.url"),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Se conecta a la base de datos y aplica las migraciones."""
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,  # detecta también cambios de tipo de columna
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
