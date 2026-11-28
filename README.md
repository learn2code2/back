# Code2Escape · Backend

Backend del escape room educativo (HackEPS · reto JetBrains): FastAPI + SQLModel + Alembic sobre **Tiger Data** (Postgres con TimescaleDB y pgvector).

## Requisitos

- [Docker](https://docs.docker.com/get-docker/) con Docker Compose
- [uv](https://docs.astral.sh/uv/) (gestiona Python y las dependencias)

## Puesta en marcha (local)

```bash
# 1. Configuración: copia la plantilla y pon una contraseña
cp .env.example .env
#    edita .env: cambia "cambia-esto" (aparece 2 veces) por la misma contraseña

# 2. Base de datos (Postgres 17 + TimescaleDB + pgvector, en el puerto 5433)
docker compose up -d --wait

# 3. Dependencias de Python
uv sync

# 4. Crear el esquema
uv run alembic upgrade head
```

Comprobación: `uv run alembic current` debe mostrar `(head)`.

Si el puerto 5433 está ocupado, cambia `POSTGRES_PORT` en `.env` y el puerto de `DATABASE_URL`.

## Tiger Cloud

Basta con cambiar `DATABASE_URL` en `.env` por la cadena de conexión del servicio (con `?sslmode=require`) y ejecutar `uv run alembic upgrade head`.

## Estructura

```
app/
  config.py      # lee .env
  db.py          # engine y sesión
  models/        # tablas (SQLModel)
alembic/versions/
  …_extensiones_usuarios_cursos_y_contenido.py   # migración 1
  …_progreso_actividad_comunicacion_e_.py        # migración 2: hypertables
  …_continuous_aggregates_del_dashboard.py       # migración 3: dashboard
```

## Comandos útiles

```bash
docker compose stop                                   # parar la BD (los datos se conservan)
docker compose exec db psql -U code2escape -d tsdb    # consola SQL
uv run alembic revision --autogenerate -m "mensaje"   # nueva migración tras cambiar modelos
```

Los secretos van solo en `.env`, que nunca se sube al repo.
