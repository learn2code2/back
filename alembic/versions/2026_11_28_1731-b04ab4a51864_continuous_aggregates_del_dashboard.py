"""continuous aggregates del dashboard

Crea dos continuous aggregates para el dashboard del profe y el agente
de clase ("¿en qué concepto se atasca la clase ahora mismo?"):

- errores_5min: fallos por franja de 5 min, sala y concepto (desde intentos).
- caidas_5min:  caídas al vacío por franja de 5 min y sala (desde eventos).

Un continuous aggregate es una vista materializada que TimescaleDB mantiene
al día de forma incremental: en cada refresco solo recalcula las franjas
que han cambiado, no toda la tabla. Así el dashboard lee unas pocas filas
ya agregadas en vez de contar miles de intentos en cada petición.

Escrita a mano: Alembic no detecta nada de esto.

Revision ID: b04ab4a51864
Revises: 24dd134c3acf
Create Date: 2026-11-28 17:31:26.782894

"""
from typing import Sequence, Union

from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'b04ab4a51864'
down_revision: Union[str, Sequence[str], None] = '24dd134c3acf'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def crear_politica_refresco(vista: str) -> None:
    """Refresca la vista cada minuto.

    - schedule_interval: cada cuánto se ejecuta el refresco (1 minuto).
    - start_offset: hasta dónde mira hacia atrás en cada refresco (1 día).
      Si llega un dato con más retraso, habría que refrescar a mano.
    - end_offset: no materializa el último minuto, que aún está cambiando.
      Ese tramo lo cubre la agregación en tiempo real (ver abajo).
    """
    op.execute(
        f"""
        SELECT add_continuous_aggregate_policy('{vista}',
            start_offset      => INTERVAL '1 day',
            end_offset        => INTERVAL '1 minute',
            schedule_interval => INTERVAL '1 minute')
        """
    )


def upgrade() -> None:
    """Upgrade schema."""
    # WITH NO DATA: crear la vista con datos no puede hacerse dentro de una
    # transacción, y Alembic ejecuta cada migración dentro de una. La vista
    # nace vacía y la política de refresco la rellena en el primer minuto.
    #
    # materialized_only = false → agregación EN TIEMPO REAL: al consultar,
    # TimescaleDB junta lo ya materializado con lo que aún no se ha
    # materializado (calculado al vuelo desde la tabla original). Así el
    # dashboard ve un fallo nada más ocurrir, sin esperar al refresco.
    op.execute(
        """
        CREATE MATERIALIZED VIEW errores_5min
        WITH (timescaledb.continuous, timescaledb.materialized_only = false) AS
        SELECT time_bucket('5 minutes', ts) AS franja,
               sala_id,
               concepto_error_id,
               count(*)                  AS fallos,
               count(DISTINCT alumno_id) AS alumnos
        FROM intentos
        WHERE NOT correcto
        GROUP BY franja, sala_id, concepto_error_id
        WITH NO DATA
        """
    )
    crear_politica_refresco("errores_5min")

    op.execute(
        """
        CREATE MATERIALIZED VIEW caidas_5min
        WITH (timescaledb.continuous, timescaledb.materialized_only = false) AS
        SELECT time_bucket('5 minutes', ts) AS franja,
               sala_id,
               count(*)                  AS caidas,
               count(DISTINCT alumno_id) AS alumnos
        FROM eventos
        WHERE tipo = 'caida_vacio'
        GROUP BY franja, sala_id
        WITH NO DATA
        """
    )
    crear_politica_refresco("caidas_5min")


def downgrade() -> None:
    """Downgrade schema."""
    # Al borrar la vista, TimescaleDB elimina también su política de refresco.
    op.execute("DROP MATERIALIZED VIEW IF EXISTS caidas_5min")
    op.execute("DROP MATERIALIZED VIEW IF EXISTS errores_5min")
