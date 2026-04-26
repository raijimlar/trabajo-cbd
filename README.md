# Teselaciones espaciales de Gaia DR3

Comparativa de **tres teselaciones de la esfera** -
cuadrícula regular, **H3** (Uber) y **HEALPix** (NASA/ESA) - sobre
**PostgreSQL + PostGIS + h3-pg**, evaluadas con un subconjunto del
catálogo [Gaia DR3](https://www.cosmos.esa.int/web/gaia/dr3) de la ESA.

Trabajo de la asignatura *Complementos de Bases de Datos* (Universidad
de Sevilla).

---

## Índice

- [Teselaciones espaciales de Gaia DR3](#teselaciones-espaciales-de-gaia-dr3)
  - [Índice](#índice)
  - [1. Glosario astronómico mínimo](#1-glosario-astronómico-mínimo)
  - [2. Las tres teselaciones](#2-las-tres-teselaciones)
  - [3. Las cinco queries](#3-las-cinco-queries)
  - [4. Qué se mide](#4-qué-se-mide)
  - [5. Manual de uso](#5-manual-de-uso)
    - [4.1. Requisitos](#41-requisitos)
    - [4.2. Clonar y configurar](#42-clonar-y-configurar)
    - [4.3. Descarga de datos y ejecución](#43-descarga-de-datos-y-ejecución)
    - [4.4. Sobre el Parquet intermedio](#44-sobre-el-parquet-intermedio)
    - [4.5. Personalización](#45-personalización)
  - [6. Estructura del repositorio](#6-estructura-del-repositorio)
  - [7. Resultados](#7-resultados)
  - [8. Créditos](#8-créditos)

---

## 1. Glosario astronómico mínimo

El proyecto va de bases de datos espaciales; los conceptos
astronómicos solo aparecen como datos de entrada. Lo justo para
entender las queries:

- **Esfera celeste**: la proyección de todas las estrellas a una
  esfera de radio infinito alrededor de la Tierra. Un punto del cielo
  son 2 coordenadas, igual que la Tierra son lat/lon.
- **Coordenadas ecuatoriales `ra` / `dec`** (ascensión recta /
  declinación): análogas a longitud/latitud. `ra ∈ [0°, 360°)`,
  `dec ∈ [-90°, +90°]`. Es lo que usamos para
  `geography(Point, 4326)` en PostGIS - la esfera celeste se trata
  igual que la Tierra, solo cambia la unidad.
- **Coordenadas galácticas `l` / `b`**: rotación del sistema anterior
  para que el plano de la Vía Láctea quede en `b = 0°`. La densidad
  estelar es altísima cerca de `b = 0` (disco) y baja cerca de
  `|b| = 90°` (polos galácticos). Usadas en los análisis de sesgo
  direccional.
- **Magnitud G `phot_g_mean_mag`**: brillo aparente. Escala
  logarítmica e **invertida** (números pequeños = brillante; el Sol
  es G ≈ -26, las estrellas más débiles de Gaia G ≈ 21).
- **Paralaje `parallax`** y **color BP-RP**: distancia y temperatura
  efectivas. Se cargan pero no entran en queries; solo aparecen en
  figuras de exploración.
- **Polaris**: estrella usada como punto fijo en la query KNN.
  Está cerca del polo norte celeste, donde la cuadrícula RA/Dec
  más se distorsiona. El centro del *cone search* se elige en
  *runtime* (Sec. 3) y no es una estrella fija.

## 2. Las tres teselaciones

| Teselación        | Idea                                                   | Propiedad clave                              |
|-------------------|---------------------------------------------------------|----------------------------------------------|
| **Cuadrícula**    | Rejilla equirrectangular sobre `(ra, dec)`              | Trivial; celdas se estrechan en los polos    |
| **H3** (Uber)     | Hexágonos jerárquicos (con 12 pentágonos en la esfera)  | Compacta; jerarquía nativa por bits          |
| **HEALPix** (NASA)| Pixels del estándar de cosmología                       | **Área exactamente igual** para todo pixel   |

Tres niveles de resolución por teselación (definidos en
[`tessellate.py`](src/teselaciones/tessellate.py#L42)):

| Escala | Cuadrícula (paso) | H3 (res) | HEALPix (Nside) |
|--------|-------------------|----------|-----------------|
| Coarse | 1°                | 4        | 64              |
| Medium | 0.2°              | 6        | 256             |
| Fine   | 0.05°             | 8        | 1024            |

> **Áreas de celda en deg²** (toda la esfera son
> $4\pi (180/\pi)^2 \approx 41\,253$ deg²). HEALPix es exacto:
> $A = 41253 / (12\,N_{\mathrm{side}}^2)$. Grid en el ecuador es
> $\text{paso}^2$ y se reduce con $\cos(\mathrm{dec})$. H3 (medias):
> $\sim 0.14 / 0.003 / 6\cdot 10^{-5}$ deg² - varía hasta 2× entre
> hexágonos centrales y pentágonos. Las áreas no están perfectamente
> igualadas entre teselaciones a la misma escala.

## 3. Las cinco queries

Cada query ejercita una propiedad distinta. Para los casos donde tiene
sentido se ejecuta también una **versión baseline** sin teselación,
que busca responder a "¿vale la pena teselar para esta
query, o el índice espacial directo de PostGIS ya basta?". Cada
baseline está documentado en su propio fichero SQL en
[`sql/queries/`](sql/queries/):

| # | Query                | Pregunta                                              | Propiedad                                | Baseline                                              |
|---|----------------------|-------------------------------------------------------|--------------------------------------------------------|--------------------------------------------------------|
| 1 | `density_map`        | "Mapa de densidad del cielo"                          | Igualdad de área (HEALPix) vs corrección por `cos(dec)` | (sin baseline: la query solo tiene sentido teselada)  |
| 2 | `cone_search_dense`  | "Estrellas a < 1° de una estrella real en zona densa" | Compacidad del prefiltro `WHERE cell_id = ANY(...)`    | `ST_DWithin(stars.geom, disco, 1°)` con índice GiST    |
| 3 | `zoom_densest`       | "Drill-down en la celda más densa"                    | Jerarquía padre->hijo nativa vs *spatial join*         | (sin baseline: solo grid usa `ST_Contains`; H3/HP, jerarquía nativa) |
| 4 | `count_per_region`   | "Estrellas por cap esférico (12 zonas)"               | Aproximación de bordes curvos                          | `ST_Contains(regions, stars.geom)` con índice GiST     |
| 5 | `knn_polaris`        | "10 estrellas más cercanas a Polaris"                 | Anti-ventaja: las teselaciones agregan, no localizan   | KNN-GiST: `ORDER BY stars.geom <-> polaris LIMIT 10`   |

> El centro del cone search se elige en runtime tomando una estrella
> real de la celda HEALPix más poblada de la muestra. Así la query
> devuelve siempre filas con un radio pequeño (1°) sea cual sea el
> subconjunto del bulk descargado, y se evita el coste en memoria de
> devolver decenas de miles de estrellas.

Las plantillas SQL están en [`sql/queries/`](sql/queries/) con
placeholders `{tess}`/`{res}` que rellena `benchmark.py` para iterar
las 9 combinaciones (tess × res).

## 4. Qué se mide

El proyecto compara las teselaciones en tres ejes:

- **Tiempo**: para cada query se mide con `EXPLAIN (ANALYZE,
  BUFFERS, FORMAT JSON)`, registrando `time_ms`, `rows`,
  `buffers_shared_hit/read`. Se ejecutan `N_RUNS=5` repeticiones.
- **Almacenamiento**: tras `make pipeline`, `storage_stats.py`
  consulta `pg_class`/`pg_indexes` y reporta tamaño en disco de
  cada tabla y cada índice (CSV `storage_<ts>.csv` y plots
  `storage_stars.png`, `storage_cells.png`).
- **Precisión**: para cada teselación se reproyectan los conteos
  de cada celda al sistema de píxeles HEALPix `fine`
  (`Nside=1024`, área constante) tomado como *ground truth*, y se
  comparan con tres métricas: `RMSE`, correlación de Pearson y
  error relativo medio (`analysis.py precision` -> `precision.csv`).

Además, donde aplica se reporta **`n_cells_prefilter`** (celdas que
mete cada teselación en el `WHERE cell_id = ANY(...)`) y la
**cobertura del prefiltro** (cociente entre el área de las celdas
del prefiltro y el área teórica del disco), métrica geométrica
independiente del hardware.

## 5. Manual de uso

End-to-end: requisitos -> descarga de datos -> ejecución -> resultados.

### 4.1. Requisitos

- **Docker Desktop** (Windows/macOS) o **Docker Engine + Compose v2**
  (Linux).
- **GNU make**. En Windows lo más cómodo es WSL2 (Ubuntu) con
  `sudo apt install make`.
- Un navegador para descargar los datos.

### 4.2. Clonar y configurar

```bash
git clone <repo> teselaciones-gaia
cd teselaciones-gaia
cp .env.example .env       # credenciales de Postgres
```

### 4.3. Descarga de datos y ejecución

> **Atajo para correctores**: el repo incluye
> [`data/raw/gaia_bulk.parquet`](data/raw/gaia_bulk.parquet) ya
> generado (~1M estrellas, ~7 % del cielo). Si solo se quiere
> reproducir los resultados sin descargar nada, basta con
> `make all-no-ingest` (salta `ingest-bulk` y usa ese fichero tal cual).
>
> Si en cambio se quiere regenerar el Parquet a partir de un bulk
> propio, hay que **renombrar o borrar el fichero commiteado** antes
> de `make ingest-bulk` (de lo contrario, este último lo sobrescribe
> con la nueva muestra). P. ej.:
> `mv data/raw/gaia_bulk.parquet data/raw/gaia_bulk_committed.parquet`.

Los datos vienen del **bulk download estático** del Gaia Archive,
publicado como ~3 386 ficheros `GaiaSource_*.csv.gz` (~200 MB cada
uno) en:

> **<https://cdn.gea.esac.esa.int/Gaia/gdr3/gaia_source/>**

**Recomendado: descarga manual desde el navegador** (clic derecho ->
"Guardar enlace como…"). Es la opción más fiable: el listado del CDN
es enorme (~600 KB de HTML), evita lidiar con cuotas y *throttling*,
y para este proyecto no hace falta automatizar la descarga ya que se
ejecuta una sola vez.

- 2 ficheros bastan para un *smoke test* end-to-end del pipeline.
- 250 son los usados para los benchmarks reportados (con 400 mil estrellas extraidas por fichero ≈ 1M estrellas,
  ~7 % del cielo en parches contiguos).

Coloca los `.csv.gz` en `data/gaia_bulk/` (créalo si no existe). No
hace falta descomprimirlos: `make ingest-bulk` los lee directamente.

> **Por qué por bulk y no TAP/ADQL**: el servidor TAP de Gaia
> (`https://gea.esac.esa.int/tap-server/tap`) permite muestreo
> aleatorio uniforme con ADQL, pero las cuotas del servicio público
> hacen que descargas de tantas filas tarden demasiado.

Una vez descargados los ficheros, pipeline completo en una línea:

```bash
make all              # = up + ingest-bulk + explore + pipeline + results
make all-no-ingest    # idem pero salta ingest-bulk (usa el Parquet ya existente)
```

O paso a paso:

```bash
make up                  # arranca contenedores (db + app)
make ingest-bulk         # CSV.gz -> data/raw/gaia_bulk.parquet  (omitir si se usa el commiteado)
make explore             # 5 figuras de diagnóstico desde el Parquet
make pipeline            # tessellate -> boundaries -> schema -> load -> indexes
make verify              # checks contra la BD cargada
make results             # benchmarks + figuras
```

`make help` lista todos los targets agrupados.

Tiempos orientativos en una máquina de desarrollo típica:

- 2 ficheros del bulk (~8 000 estrellas): `make all` ≈ 4 min.
- Parquet commiteado (~1M estrellas): `make all-no-ingest` ≈ 8 min.

### 4.4. Sobre el Parquet intermedio

`make ingest-bulk` no carga directamente los CSV en Postgres: produce
primero un único Parquet (`data/raw/gaia_bulk.parquet`) sub-muestreando
N filas por fichero. Parquet es columnar y comprimido (zstd), así que
solo se leen las 8 columnas necesarias y la E/S baja ~15× frente al
CSV original. Después `make pipeline` añade los `cell_id` y carga ese
Parquet en la BD.

### 4.5. Personalización

```bash
make ingest-bulk PER_FILE=500              # menos filas por CSV
make pipeline DATA=data/raw/otra.parquet   # otro Parquet de entrada
make benchmark N_RUNS=10                   # más repeticiones por query
```

Variables disponibles: `DATA`, `PER_FILE`, `N_RUNS` (ver `make help`).

## 6. Estructura del repositorio

```
sql/
├── 01_schema.sql      # 10 tablas: stars + 9× cells_<tess>_<res>
├── 02_indexes.sql     # B-tree sobre cell_ids, GiST sobre geom
├── verify.sql         # checks post-carga
└── queries/           # 10 plantillas SQL (5 casos × {baseline, tessellated})

src/teselaciones/
├── ingest_bulk.py     # data/gaia_bulk/*.csv.gz -> Parquet
├── explore.py         # 5 figuras de diagnóstico
├── tessellate.py      # assign_grid / assign_h3 / assign_healpix
├── boundaries.py      # polígonos de celda con split antimeridiano
├── load.py            # Parquet -> Postgres (COPY)
├── benchmark.py       # orquestador EXPLAIN ANALYZE -> CSV
├── storage_stats.py   # tamaños de tablas/índices -> CSV
├── analysis.py        # precision (vs HP_fine) + direction (perfil |b|)
└── viz.py             # mapa de densidad ad-hoc + barplots de resultados

data/                  # (en .gitignore)
├── gaia_bulk/         # .csv.gz descargados manualmente
├── raw/               # Parquet ingerido
└── processed/         # Parquet con cell_ids + boundaries

results/
├── benchmarks/        # run_*.csv, storage_*.csv, precision.csv, direction.csv
│   └── plans/         # planes EXPLAIN JSON
└── figures/           # exploration/, benchmarks/
```

**Tabla central `stars`**: una fila por estrella, con
`geom geography(Point, 4326)` y 9 columnas `cell_id` precomputadas
(`grid_r_<res>`, `h3_r_<res>`, `hp_r_<res>`). Cada `cells_<tess>_<res>`
guarda los polígonos como `MULTIPOLYGON` (con split en el
antimeridiano para no romper el dibujado).

## 7. Resultados

CSVs en `results/benchmarks/`:
- `run_<ts>.csv` - tiempos por (query, tess, res, run, cold/warm).
- `storage_<ts>.csv` - bytes por tabla e índice.
- `precision.csv` - RMSE/MAE/correlación de cada (tess, res) frente a
  HEALPix Nside=1024 como ground truth.
- `direction.csv` - densidad media por anillo de `|b|`.

Figuras en `results/figures/` (300 DPI):
- `exploration/` - scatter ecuatorial, Mollweide all-sky,
  histograma G, hexbin de densidad.
- `benchmarks/bench_<query>.png` - tiempo por (tess, res) con el
  baseline marcado en rojo cuando aplica.
- `benchmarks/speedup_<query>.png` - cociente baseline/teselación
  para los casos con baseline (cone, count, knn).
- `benchmarks/coverage_prefilter.png` - cobertura del prefiltro
  (área de las celdas del `ANY(...)` / área teórica del disco) en
  `cone_search_dense`.
- `benchmarks/precision_{rmse,correlation,rel_err_mean}.png` -
  comparación frente al *ground truth* HEALPix `fine`.
- `benchmarks/storage_{stars,cells}.png` - tamaño en disco.

## 8. Créditos

Datos: **Gaia DR3**, ESA Gaia mission (Gaia Collaboration 2023).
Teselaciones: [H3](https://h3geo.org/) (Apache 2.0),
[HEALPix](https://healpix.sourceforge.io/) (BSD).
PostGIS + [h3-pg](https://github.com/zachasme/h3-pg) (Apache 2.0).
