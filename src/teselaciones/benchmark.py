"""Orquestador de benchmarks para los 5 casos de uso.

Casos: ``density_map``, ``cone_search_dense``, ``zoom_densest``,
``count_per_region``, ``knn_polaris``. Cada spec se ejecuta N veces
(default 5); la primera es ``cold`` (precedida de ``DISCARD ALL``),
el resto ``warm``. ``DISCARD ALL`` no vacía shared_buffers ni el OS
page cache; para cold real: ``make down && make up && make benchmark``.

Uso: ``uv run python -m teselaciones.benchmark --n-runs 5``
"""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
import psycopg
import typer

from teselaciones.tessellate import (
    GRID_STEPS_DEG,
    H3_RESOLUTIONS,
    HP_NSIDES,
)

app = typer.Typer(add_completion=False, help=__doc__)


QUERIES_DIR = Path("sql/queries")
PLANS_ROOT = Path("results/benchmarks/plans")

TESSELLATIONS: tuple[str, ...] = ("grid", "h3", "hp")
RESOLUTIONS: tuple[str, ...] = ("coarse", "medium", "fine")
CELL_TYPE_BY_TESS: dict[str, str] = {"grid": "bigint", "h3": "h3index", "hp": "bigint"}


# Cone center: se elige en runtime sobre `stars` (estrella más cercana al
# centroide de la celda HP coarse más poblada), garantizando región densa.
CONE_RADIUS_DEG = 1.0

# Polaris (~89° Dec) - sirve para mostrar el comportamiento cerca del polo,
# donde el grid sufre distorsión por cos(dec).
POLARIS_RA, POLARIS_DEC = 37.95, 89.26
KNN_K = 10


def _conn_string() -> str:
    user = os.environ["POSTGRES_USER"]
    pwd = os.environ["POSTGRES_PASSWORD"]
    db = os.environ["POSTGRES_DB"]
    host = os.environ.get("POSTGRES_HOST", "db")
    port = os.environ.get("POSTGRES_PORT", "5432")
    return f"postgresql://{user}:{pwd}@{host}:{port}/{db}"


def _cells_in_disk_grid(step_deg: float, ra: float, dec: float, radius_deg: float) -> list[int]:
    """Celdas de la cuadrícula que solapan un disco alrededor de (ra, dec)."""
    k = int(np.ceil(180.0 / step_deg)) + 1
    n_lng = int(np.ceil(360.0 / step_deg))
    dec_rad = np.deg2rad(np.clip(dec, -89.9, 89.9))
    ra_margin = radius_deg / max(0.05, np.cos(dec_rad))
    ra_lo = int(np.floor((ra - ra_margin) / step_deg))
    ra_hi = int(np.floor((ra + ra_margin) / step_deg))
    dec_lo = max(0, int(np.floor((dec - radius_deg + 90.0) / step_deg)))
    dec_hi = min(k - 1, int(np.floor((dec + radius_deg + 90.0) / step_deg)))
    out: set[int] = set()
    for i_raw in range(ra_lo, ra_hi + 1):
        i = i_raw % n_lng
        for j in range(dec_lo, dec_hi + 1):
            out.add(int(i) * k + int(j))
    return sorted(out)


def _cells_in_disk_h3(resolution: int, ra: float, dec: float, radius_deg: float) -> list[str]:
    import h3

    origin = h3.latlng_to_cell(dec, ra, resolution)
    edge_km = h3.average_hexagon_edge_length(resolution, unit="km")
    edge_deg = edge_km / 111.32
    k = max(1, int(np.ceil(radius_deg / edge_deg)) + 1)
    return list(h3.grid_disk(origin, k))


def _cells_in_disk_hp(nside: int, ra: float, dec: float, radius_deg: float) -> list[int]:
    import healpy as hp

    vec = hp.ang2vec(np.deg2rad(90.0 - dec), np.deg2rad(ra))
    pixels = hp.query_disc(nside, vec, np.deg2rad(radius_deg), nest=True, inclusive=True)
    return [int(p) for p in pixels]


@dataclass
class Spec:
    query_name: str
    tessellation: str   # "grid" | "h3" | "hp" | "baseline"
    resolution: str     # "coarse" | "medium" | "fine" | "*_to_*" | "none"
    sql: str
    params: dict = field(default_factory=dict)
    n_cells_prefilter: int | None = None  # solo para cone_search_dense tessellated


@dataclass
class RunRecord:
    run_id: str
    timestamp: str
    query_name: str
    tessellation: str
    resolution: str
    run_index: int
    cache_state: str
    time_ms: float
    rows: int
    buffers_shared_hit: int
    buffers_shared_read: int
    n_cells_prefilter: int | None
    plan_path: str


def _deg_to_meters(deg: float) -> float:
    return deg * 111_320.0


def _load_template(name: str) -> str:
    return (QUERIES_DIR / name).read_text(encoding="utf-8")


def _densest_cells(conn) -> dict[tuple[str, str], str]:
    """Para cada (tess, res), devuelve el ``cell_id`` más denso (texto)."""
    out: dict[tuple[str, str], str] = {}
    with conn.cursor() as cur:
        for tess in TESSELLATIONS:
            for res in RESOLUTIONS:
                col = f"{tess}_r_{res}"
                cur.execute(
                    f"SELECT {col}::text FROM stars "
                    f"WHERE {col} IS NOT NULL "
                    f"GROUP BY {col} "
                    f"ORDER BY COUNT(*) DESC LIMIT 1"
                )
                r = cur.fetchone()
                out[(tess, res)] = r[0] if r else ""
    return out


def _pick_cone_center(conn) -> tuple[float, float]:
    """(ra, dec) de la estrella más cercana al centroide de la celda HP coarse más poblada."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT ra, dec FROM stars "
            "WHERE hp_r_coarse = ("
            "  SELECT hp_r_coarse FROM stars "
            "  WHERE hp_r_coarse IS NOT NULL "
            "  GROUP BY hp_r_coarse ORDER BY COUNT(*) DESC LIMIT 1"
            ") "
            "ORDER BY stars.geom <-> ("
            "  SELECT ST_Centroid(geom)::geography FROM cells_hp_coarse "
            "  WHERE cell_id = ("
            "    SELECT hp_r_coarse FROM stars "
            "    WHERE hp_r_coarse IS NOT NULL "
            "    GROUP BY hp_r_coarse ORDER BY COUNT(*) DESC LIMIT 1"
            "  )"
            ") "
            "LIMIT 1"
        )
        row = cur.fetchone()
        if row is None:
            raise RuntimeError("No hay estrellas en stars; carga datos primero.")
        return float(row[0]), float(row[1])


def _nearest_populated_cells(conn, ra: float, dec: float) -> dict[tuple[str, str], str]:
    """Celda poblada más cercana a (ra, dec) en cada (tess, res).

    Para Polaris (Dec≈89°) la celda exacta puede estar vacía; usamos
    la más cercana que sí esté presente en ``cells_<tess>_<res>``.
    """
    out: dict[tuple[str, str], str] = {}
    with conn.cursor() as cur:
        for tess in TESSELLATIONS:
            for res in RESOLUTIONS:
                table = f"cells_{tess}_{res}"
                cur.execute(
                    f"SELECT cell_id::text FROM {table} "
                    f"ORDER BY ST_Centroid(geom)::geography "
                    f"<-> ST_SetSRID(ST_MakePoint(%s, %s), 4326)::geography "
                    f"LIMIT 1",
                    (ra, dec),
                )
                r = cur.fetchone()
                out[(tess, res)] = r[0] if r else ""
    return out


def build_specs(conn) -> list[Spec]:
    specs: list[Spec] = []

    densest = _densest_cells(conn)
    polaris_targets = _nearest_populated_cells(conn, POLARIS_RA, POLARIS_DEC)

    cone_ra, cone_dec = _pick_cone_center(conn)
    typer.echo(
        f"Cone center elegido en runtime: ra={cone_ra:.3f}, dec={cone_dec:.3f} "
        f"(radio {CONE_RADIUS_DEG}°)"
    )
    cone_radius_m = _deg_to_meters(CONE_RADIUS_DEG)

    # Caso 1 - density_map
    tmpl = _load_template("q_density_aggregation.sql")
    for tess in TESSELLATIONS:
        for res in RESOLUTIONS:
            cell_col = f"{tess}_r_{res}"
            specs.append(
                Spec("density_map", tess, res, tmpl.format(cell_col=cell_col))
            )

    # Caso 2 - cone_search_dense (centro elegido en runtime)
    specs.append(
        Spec(
            "cone_search_dense",
            "baseline",
            "none",
            _load_template("q_cone_search_baseline.sql"),
            {
                "ra": cone_ra,
                "dec": cone_dec,
                "radius_m": cone_radius_m,
            },
        )
    )
    tmpl = _load_template("q_cone_search_tessellated.sql")
    for tess in TESSELLATIONS:
        for res in RESOLUTIONS:
            cell_col = f"{tess}_r_{res}"
            cell_type = CELL_TYPE_BY_TESS[tess]
            if tess == "grid":
                cells: list = _cells_in_disk_grid(
                    GRID_STEPS_DEG[res], cone_ra, cone_dec, CONE_RADIUS_DEG
                )
            elif tess == "h3":
                cells = _cells_in_disk_h3(
                    H3_RESOLUTIONS[res], cone_ra, cone_dec, CONE_RADIUS_DEG
                )
            else:  # hp
                cells = _cells_in_disk_hp(
                    HP_NSIDES[res], cone_ra, cone_dec, CONE_RADIUS_DEG
                )
            cell_ids_for_sql = [str(c) for c in cells] if tess == "h3" else cells
            specs.append(
                Spec(
                    "cone_search_dense",
                    tess,
                    res,
                    tmpl.format(cell_col=cell_col, cell_type=cell_type),
                    {
                        "cell_ids": cell_ids_for_sql,
                        "ra": cone_ra,
                        "dec": cone_dec,
                        "radius_m": cone_radius_m,
                    },
                    n_cells_prefilter=len(cells),
                )
            )

    # Caso 3 - zoom_densest: drill-down desde la celda más densa.
    transitions = [("coarse", "medium"), ("medium", "fine")]
    # H3 y HP: jerarquía nativa con columnas precomputadas
    tmpl_native = _load_template("q_drill_down.sql")
    for tess in ("h3", "hp"):
        cell_type = CELL_TYPE_BY_TESS[tess]
        for parent_res, child_res in transitions:
            target = densest.get((tess, parent_res), "")
            if not target:
                continue
            specs.append(
                Spec(
                    "zoom_densest",
                    tess,
                    f"{parent_res}_to_{child_res}",
                    tmpl_native.format(
                        parent_col=f"{tess}_r_{parent_res}",
                        child_col=f"{tess}_r_{child_res}",
                        cell_type=cell_type,
                    ),
                    {"target_cell": target},
                )
            )
    # Grid no tiene jerarquía: deriva el padre con ST_Contains
    tmpl_grid = _load_template("q_drill_down_grid.sql")
    for parent_res, child_res in transitions:
        target = densest.get(("grid", parent_res), "")
        if not target:
            continue
        specs.append(
            Spec(
                "zoom_densest",
                "grid",
                f"{parent_res}_to_{child_res}",
                tmpl_grid.format(parent_res=parent_res, child_res=child_res),
                {"target_cell": target},
            )
        )

    # Caso 4 - count_per_region: estrellas por cap esférico.
    specs.append(
        Spec(
            "count_per_region",
            "baseline",
            "none",
            _load_template("q_spatial_join_baseline.sql"),
        )
    )
    tmpl = _load_template("q_spatial_join_tessellated.sql")
    for tess in TESSELLATIONS:
        for res in RESOLUTIONS:
            cells_table = f"cells_{tess}_{res}"
            cell_col = f"{tess}_r_{res}"
            specs.append(
                Spec(
                    "count_per_region",
                    tess,
                    res,
                    tmpl.format(cells_table=cells_table, cell_col=cell_col),
                )
            )

    # Caso 5 - knn_polaris: 10 estrellas más cercanas a Polaris.
    specs.append(
        Spec(
            "knn_polaris",
            "baseline",
            "none",
            _load_template("q_knn_baseline.sql"),
            {"ra": POLARIS_RA, "dec": POLARIS_DEC, "k": KNN_K},
        )
    )
    tmpl = _load_template("q_knn_tessellated.sql")
    for tess in TESSELLATIONS:
        for res in RESOLUTIONS:
            target = polaris_targets.get((tess, res), "")
            if not target:
                continue
            cells_table = f"cells_{tess}_{res}"
            cell_col = f"{tess}_r_{res}"
            cell_type = CELL_TYPE_BY_TESS[tess]
            specs.append(
                Spec(
                    "knn_polaris",
                    tess,
                    res,
                    tmpl.format(cells_table=cells_table, cell_col=cell_col, cell_type=cell_type),
                    {"target_cell": target, "k": KNN_K},
                )
            )

    return specs


# ---------------------------------------------------------------------
# Ejecución de una spec con EXPLAIN ANALYZE
# ---------------------------------------------------------------------

def _aggregate_buffers(plan_node: dict) -> tuple[int, int]:
    hit = plan_node.get("Shared Hit Blocks", 0) or 0
    read = plan_node.get("Shared Read Blocks", 0) or 0
    for child in plan_node.get("Plans", []) or []:
        ch, cr = _aggregate_buffers(child)
        hit += ch
        read += cr
    return hit, read


def run_spec(
    conn,
    spec: Spec,
    *,
    n_runs: int,
    run_id: str,
    plans_dir: Path,
) -> list[RunRecord]:
    records: list[RunRecord] = []
    with conn.cursor() as cur:
        for i in range(n_runs):
            cache_state = "cold" if i == 0 else "warm"
            if i == 0:
                cur.execute("DISCARD ALL;")
            explain_sql = f"EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) {spec.sql}"
            cur.execute(explain_sql, spec.params)
            row = cur.fetchone()
            plan_list = row[0]
            plan_root = plan_list[0]
            time_ms = float(plan_root.get("Execution Time", 0.0))
            root_plan = plan_root.get("Plan", {})
            rows = int(root_plan.get("Actual Rows", 0))
            shared_hit, shared_read = _aggregate_buffers(root_plan)

            plan_filename = (
                f"{spec.query_name}__{spec.tessellation}__{spec.resolution}__run{i}.json"
            )
            plan_path = plans_dir / plan_filename
            plan_path.write_text(json.dumps(plan_root, indent=2))

            records.append(
                RunRecord(
                    run_id=run_id,
                    timestamp=datetime.now().isoformat(timespec="seconds"),
                    query_name=spec.query_name,
                    tessellation=spec.tessellation,
                    resolution=spec.resolution,
                    run_index=i,
                    cache_state=cache_state,
                    time_ms=time_ms,
                    rows=rows,
                    buffers_shared_hit=shared_hit,
                    buffers_shared_read=shared_read,
                    n_cells_prefilter=spec.n_cells_prefilter,
                    plan_path=str(plan_path),
                )
            )
    return records


def _default_output_path() -> Path:
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    return Path(f"results/benchmarks/run_{ts}.csv")


@app.command()
def run(
    n_runs: int = typer.Option(5, "--n-runs", "-n", help="Repeticiones por query (>=1)."),
    output: Path = typer.Option(None, "--output", "-o", help="CSV de salida."),
    only: list[str] = typer.Option(
        [],
        "--only",
        help=(
            "Filtra por query_name. Valores: density_map, cone_search_dense, "
            "zoom_densest, count_per_region, knn_polaris."
        ),
    ),
    skip_setup: bool = typer.Option(
        False,
        "--skip-setup",
        help="No re-crea la tabla regions (asume que existe).",
    ),
) -> None:
    """Ejecuta los 5 casos de uso y escribe el CSV de resultados."""
    if n_runs < 1:
        raise typer.BadParameter("n_runs debe ser >= 1")

    out_path = output or _default_output_path()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    run_id = out_path.stem.replace("run_", "")
    plans_dir = PLANS_ROOT / run_id
    plans_dir.mkdir(parents=True, exist_ok=True)

    conn_str = _conn_string()
    with psycopg.connect(conn_str, autocommit=True) as conn:
        # Desactivamos el autoprepare de psycopg3: tras `prepare_threshold`
        # ejecuciones psycopg crea un prepared statement server-side, pero
        # `DISCARD ALL` en cada cold-run lo borra sin avisar al cliente y
        # la siguiente ejecución revienta con `prepared statement "_pg3_X"
        # does not exist`.
        conn.prepare_threshold = None

        # Setup tabla `regions` con 12 caps esféricos (idempotente).
        if not skip_setup:
            setup_sql = _load_template("q_spatial_join_setup.sql")
            typer.echo("Setup: creando tabla regions (12 caps esféricos)...")
            with conn.cursor() as cur:
                cur.execute(setup_sql)

        # Verifica que stars no esté vacía
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM stars")
            n_stars = cur.fetchone()[0]
        if n_stars == 0:
            raise RuntimeError(
                "La tabla stars está vacía. Ejecuta `make pipeline` primero."
            )
        typer.echo(f"stars: {n_stars:,} filas. Construyendo specs...")

        specs = build_specs(conn)
        if only:
            specs = [s for s in specs if s.query_name in set(only)]
        typer.echo(
            f"{len(specs)} specs × {n_runs} runs = "
            f"{len(specs) * n_runs} ejecuciones."
        )

        all_records: list[RunRecord] = []
        for idx, spec in enumerate(specs, start=1):
            label = (
                f"[{idx:>3d}/{len(specs)}] "
                f"{spec.query_name:<19s} "
                f"{spec.tessellation:<9s} "
                f"{spec.resolution:<14s}"
            )
            try:
                records = run_spec(
                    conn, spec, n_runs=n_runs, run_id=run_id, plans_dir=plans_dir
                )
                all_records.extend(records)
                warm = [r.time_ms for r in records if r.cache_state == "warm"]
                mn = min(warm) if warm else records[0].time_ms
                cells_str = (
                    f"  cells={spec.n_cells_prefilter:>4d}"
                    if spec.n_cells_prefilter is not None
                    else ""
                )
                typer.echo(
                    f"  {label}  warm_min={mn:8.2f}ms  "
                    f"rows={records[0].rows:>6d}{cells_str}"
                )
            except Exception as exc:  # noqa: BLE001
                typer.secho(
                    f"  {label}  FAILED: {exc}", fg=typer.colors.RED, err=True
                )

    df = pd.DataFrame([asdict(r) for r in all_records])
    df.to_csv(out_path, index=False)
    typer.secho(f"\nEscrito {out_path} ({len(df)} filas).", fg=typer.colors.GREEN)
    typer.secho(f"Planes en {plans_dir}/", fg=typer.colors.GREEN)


if __name__ == "__main__":
    app()
