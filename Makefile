# Makefile del proyecto. Todo se ejecuta vía docker compose.
# `make` sin argumentos o `make help` lista los targets agrupados por sección.
#
# Variables útiles (se pueden sobreescribir en la línea de comandos):
#   DATA            ruta del Parquet crudo a procesar (default: data/raw/gaia_bulk.parquet)
#   PER_FILE        filas a sub-muestrear por cada CSV.gz en `make ingest-bulk` (default: 4000)
#   N_RUNS          repeticiones por query en `make benchmark` (default: 5)

ifneq (,$(wildcard .env))
    include .env
    export
endif

SHELL := /bin/bash
COMPOSE := docker compose
DC_EXEC := $(COMPOSE) exec

# ---------- Variables configurables ----------------------------------
DATA           ?= data/raw/gaia_bulk.parquet
WITH_CELLS     := data/processed/gaia_with_cells.parquet
BOUNDARIES_DIR := data/processed/boundaries
PER_FILE       ?= 4000
N_RUNS         ?= 5

# ---------- Meta -----------------------------------------------------
.DEFAULT_GOAL := help

.PHONY: help up down nuke build \
        psql shell-app sanity-db test \
        ingest-bulk \
        explore \
        apply-schema apply-indexes \
        tessellate boundaries load-stars load-cells \
        pipeline verify \
        benchmark storage-stats \
        precision direction benchmark-plots \
        precision-plots storage-plots \
        results all all-no-ingest

help:  ## Lista los targets agrupados por sección
	@awk '\
		BEGIN { FS = ":.*?## " } \
		/^##@/ { printf "\n\033[1;33m%s\033[0m\n", substr($$0, 5); next } \
		/^[a-zA-Z0-9_-]+:.*?##/ { printf "  \033[36m%-24s\033[0m %s\n", $$1, $$2 } \
	' $(MAKEFILE_LIST)
	@echo ""
	@echo "Variables: DATA=$(DATA)  PER_FILE=$(PER_FILE)  N_RUNS=$(N_RUNS)"
	@echo ""

##@ Infraestructura

up:  ## Arranca db + app en background (build si hace falta)
	$(COMPOSE) up -d --build

build:  ## (Re)construye las imágenes sin arrancar
	$(COMPOSE) build

down:  ## Detiene y elimina los contenedores (conserva volumen db_data)
	$(COMPOSE) down

nuke:  ## Como `down` pero borra el volumen db_data (se pierden datos de Postgres)
	$(COMPOSE) down -v

sanity-db:  ## Comprueba que PostGIS + H3 funcionan en la BD
	$(DC_EXEC) db psql -U $(POSTGRES_USER) -d $(POSTGRES_DB) -c \
		"SELECT extname, extversion FROM pg_extension ORDER BY extname;"
	$(DC_EXEC) db psql -U $(POSTGRES_USER) -d $(POSTGRES_DB) -c \
		"SELECT ST_AsText(ST_MakePoint(0,0)) AS postgis_ok;"
	$(DC_EXEC) db psql -U $(POSTGRES_USER) -d $(POSTGRES_DB) -c \
		"SELECT h3_lat_lng_to_cell(POINT(0,0)::point, 5) AS h3_ok;"

##@ Acceso

psql:  ## Abre psql dentro del contenedor db
	$(DC_EXEC) db psql -U $(POSTGRES_USER) -d $(POSTGRES_DB)

shell-app:  ## Abre bash en el contenedor app
	$(DC_EXEC) app bash

test:  ## Ejecuta la suite de tests con pytest
	$(DC_EXEC) app uv run --extra dev pytest tests/ -v

##@ Datos (-> data/raw/)

# Los datos se obtienen del **bulk download** del Gaia Archive:
#   https://cdn.gea.esac.esa.int/Gaia/gdr3/gaia_source/
# Descarga manual con `wget` (ver README) y los .csv.gz se ponen en
# `data/gaia_bulk/`. Este target ingiere ese directorio a un Parquet.
#
# Ejemplos:
#   make ingest-bulk                       # 4000 filas/fichero (default)
#   make ingest-bulk PER_FILE=500          # muestra pequeña para probar
#   make ingest-bulk PER_FILE=20000 \\
#                    DATA=data/raw/big.parquet

ingest-bulk:  ## Convierte data/gaia_bulk/*.csv.gz -> $(DATA) (PER_FILE=$(PER_FILE) filas/fichero)
	$(DC_EXEC) app uv run python -m teselaciones.ingest_bulk \
		--bulk-dir data/gaia_bulk \
		--output   $(DATA) \
		--per-file $(PER_FILE)

##@ Exploración

explore:  ## Figuras exploratorias desde $(DATA) (override: make explore DATA=foo.parquet)
	$(DC_EXEC) app uv run python -m teselaciones.explore \
		--input $(DATA) \
		--output-dir results/figures/exploration

##@ Pipeline (Parquet -> BD cargada)

tessellate:  ## Asigna cell_ids a $(DATA) -> data/processed/gaia_with_cells.parquet
	$(DC_EXEC) app uv run python -m teselaciones.tessellate \
		--input $(DATA) \
		--output $(WITH_CELLS)

boundaries:  ## Genera los 9 contornos -> data/processed/boundaries/
	$(DC_EXEC) app uv run python -m teselaciones.boundaries \
		--input $(WITH_CELLS) \
		--output-dir $(BOUNDARIES_DIR)

apply-schema:  ## Aplica sql/01_schema.sql (drop+create: destructivo)
	$(DC_EXEC) -T db psql -U $(POSTGRES_USER) -d $(POSTGRES_DB) < sql/01_schema.sql

apply-indexes:  ## Aplica sql/02_indexes.sql (ejecutar DESPUÉS de cargar datos)
	$(DC_EXEC) -T db psql -U $(POSTGRES_USER) -d $(POSTGRES_DB) < sql/02_indexes.sql

load-stars:  ## Carga $(WITH_CELLS) en la tabla stars
	$(DC_EXEC) app uv run python -m teselaciones.load stars $(WITH_CELLS)

load-cells:  ## Carga los 9 contornos en cells_<tess>_<res>
	$(DC_EXEC) app uv run python -m teselaciones.load all-cells \
		--boundaries-dir $(BOUNDARIES_DIR)

pipeline: tessellate boundaries apply-schema load-stars load-cells apply-indexes  ## End-to-end: de $(DATA) a BD cargada con índices
	@echo ""
	@echo "Pipeline completo. Lanza 'make verify' para inspeccionar."

verify:  ## Ejecuta sql/verify.sql contra la BD
	$(DC_EXEC) -T db psql -U $(POSTGRES_USER) -d $(POSTGRES_DB) < sql/verify.sql

##@ Resultados (requieren BD cargada)

benchmark:  ## Suite de benchmarks con N_RUNS repeticiones -> results/benchmarks/run_<ts>.csv
	$(DC_EXEC) app uv run python -m teselaciones.benchmark --n-runs $(N_RUNS)

storage-stats:  ## Tamaños de tablas e índices -> results/benchmarks/storage_<ts>.csv
	$(DC_EXEC) app uv run python -m teselaciones.storage_stats

precision:  ## Métricas RMSE/MAE/correlación vs HP_fine -> precision.csv
	$(DC_EXEC) app uv run python -m teselaciones.analysis precision

direction:  ## Perfiles de densidad por anillo de latitud galáctica |b|
	$(DC_EXEC) app uv run python -m teselaciones.analysis direction

benchmark-plots:  ## Barplots de benchmark + speedup + cobertura del prefiltro
	$(DC_EXEC) app uv run python -m teselaciones.viz benchmark-plots

precision-plots:  ## Barplots RMSE/correlacion/error relativo desde precision.csv
	$(DC_EXEC) app uv run python -m teselaciones.viz precision-plots

storage-plots:  ## Barplots de tamano de tablas e indices desde storage_*.csv
	$(DC_EXEC) app uv run python -m teselaciones.viz storage-plots

results: benchmark storage-stats precision direction benchmark-plots precision-plots storage-plots  ## Todos los análisis en orden
	@echo ""
	@echo "Resultados completos. Figuras en results/figures/, CSVs en results/benchmarks/."

##@ End-to-end

all: up test ingest-bulk explore pipeline results  ## Pipeline desde cero (asume data/gaia_bulk/ ya poblado con .csv.gz)
	@echo ""
	@echo "====================================================================="
	@echo "Proyecto ejecutado end-to-end. Abre results/figures/ para ver todo."
	@echo "====================================================================="

all-no-ingest: up test explore pipeline results  ## Como `all` pero salta `ingest-bulk` (usa el $(DATA) ya existente, p.ej. el commiteado en el repo)
	@echo ""
	@echo "====================================================================="
	@echo "Proyecto ejecutado end-to-end (sin ingest). DATA = $(DATA)"
	@echo "====================================================================="

