"""Carga Parquets procesados en PostgreSQL.

Subcomandos: ``stars``, ``cells <tess> <res>`` y ``all-cells``. Usan
``COPY ... FROM STDIN`` a una tabla temporal y un ``INSERT ... SELECT``
final (que para celdas calcula ``area_m2`` con ``ST_Area::geography``).

Conexión por env vars: ``POSTGRES_{HOST,PORT,USER,PASSWORD,DB}``.
"""
from __future__ import annotations

import os
from pathlib import Path

import pandas as pd
import psycopg
import typer
from tqdm import tqdm

app = typer.Typer(add_completion=False, help=__doc__)


VALID_TESSELLATIONS = {"grid", "h3", "hp"}
VALID_RESOLUTIONS = {"coarse", "medium", "fine"}


STARS_COPY_COLS: tuple[str, ...] = (
    "source_id",
    "ra",
    "dec",
    "parallax",
    "g_mag",
    "bp_rp",
    "l",
    "b",
    "grid_r_coarse",
    "grid_r_medium",
    "grid_r_fine",
    "h3_r_coarse",
    "h3_r_medium",
    "h3_r_fine",
    "hp_r_coarse",
    "hp_r_medium",
    "hp_r_fine",
)


def _conn_string() -> str:
    user = os.environ["POSTGRES_USER"]
    pwd = os.environ["POSTGRES_PASSWORD"]
    db = os.environ["POSTGRES_DB"]
    host = os.environ.get("POSTGRES_HOST", "db")
    port = os.environ.get("POSTGRES_PORT", "5432")
    return f"postgresql://{user}:{pwd}@{host}:{port}/{db}"


# ---------------------------------------------------------------------
# stars
# ---------------------------------------------------------------------

def _prepare_stars_df(df: pd.DataFrame) -> pd.DataFrame:
    """Renombra y selecciona columnas. NaN -> None lo hace _nan_to_none."""
    if "phot_g_mean_mag" in df.columns and "g_mag" not in df.columns:
        df = df.rename(columns={"phot_g_mean_mag": "g_mag"})
    missing = [c for c in STARS_COPY_COLS if c not in df.columns]
    if missing:
        raise typer.BadParameter(
            f"El Parquet de entrada no tiene las columnas necesarias: {missing}. "
            "¿Pasaste por `tessellate` antes?"
        )
    df = df[list(STARS_COPY_COLS)].copy()
    return df


@app.command()
def stars(
    input: Path = typer.Argument(
        Path("data/processed/gaia_with_cells.parquet"),
        help="Parquet con todas las columnas de stars + 9 cell_id.",
    ),
    truncate: bool = typer.Option(
        True,
        "--truncate/--no-truncate",
        help="Si True (default), TRUNCATE stars antes de cargar. Usa "
        "--no-truncate para appending (duplicados dará error por la PK).",
    ),
) -> None:
    """Carga el Parquet de estrellas en la tabla `stars`."""
    if not input.exists():
        typer.secho(f"No existe {input}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)

    df = pd.read_parquet(input)
    typer.echo(f"Leído {input}: {len(df):,} filas.")
    df = _prepare_stars_df(df)
    typer.echo(f"Columnas a cargar: {list(df.columns)}")

    conn_str = _conn_string()
    with psycopg.connect(conn_str) as conn:
        with conn.cursor() as cur:
            # Silenciamos NOTICE/WARNING durante el COPY: si PostGIS los
            # emite por cada fila al evaluar la columna GENERATED `geom`,
            # el servidor los acumula en el socket y el cliente no los lee
            # hasta cerrar el bloque copy() -> deadlock con
            # wait_event=ClientWrite. synchronous_commit=off evita un
            # fsync por commit en una carga masiva.
            cur.execute("SET LOCAL client_min_messages = ERROR;")
            cur.execute("SET LOCAL synchronous_commit = OFF;")

            if truncate:
                cur.execute("TRUNCATE stars RESTART IDENTITY CASCADE;")
                typer.echo("TRUNCATE stars ejecutado.")

            cols_sql = ", ".join(STARS_COPY_COLS)
            typer.echo("COPY stars FROM STDIN...")
            copy_sql = f"COPY stars ({cols_sql}) FROM STDIN"
            with cur.copy(copy_sql) as cp:
                for row in tqdm(
                    df.itertuples(index=False, name=None),
                    total=len(df),
                    unit=" filas",
                    unit_scale=True,
                    mininterval=0.5,
                ):
                    cp.write_row(tuple(_nan_to_none(v) for v in row))
            typer.echo("Filas enviadas. Finalizando COPY en el servidor...")

            cur.execute("SELECT COUNT(*) FROM stars;")
            (n,) = cur.fetchone()  # type: ignore[misc]
            typer.secho(f"OK. stars tiene {n:,} filas.", fg=typer.colors.GREEN)

        conn.commit()


def _nan_to_none(value):
    """NaN / pd.NA -> None para que psycopg lo mande como NULL."""
    if value is None:
        return None
    if isinstance(value, float) and value != value:
        return None
    if pd.isna(value):
        return None
    return value


# ---------------------------------------------------------------------
# cells_<tess>_<res>
# ---------------------------------------------------------------------

@app.command()
def cells(
    tess: str = typer.Argument(..., help="grid | h3 | hp"),
    res: str = typer.Argument(..., help="coarse | medium | fine"),
    input: Path = typer.Argument(..., help="Parquet con columnas cell_id y geom_wkt."),
    truncate: bool = typer.Option(
        True,
        "--truncate/--no-truncate",
        help="Si True, TRUNCATE la tabla antes de cargar.",
    ),
) -> None:
    """Carga el Parquet de celdas en `cells_<tess>_<res>`."""
    if tess not in VALID_TESSELLATIONS:
        raise typer.BadParameter(f"tess debe ser una de {sorted(VALID_TESSELLATIONS)}")
    if res not in VALID_RESOLUTIONS:
        raise typer.BadParameter(f"res debe ser una de {sorted(VALID_RESOLUTIONS)}")
    if not input.exists():
        typer.secho(f"No existe {input}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)

    table = f"cells_{tess}_{res}"
    df = pd.read_parquet(input)
    if "cell_id" not in df.columns or "geom_wkt" not in df.columns:
        raise typer.BadParameter(
            f"El Parquet debe tener columnas cell_id y geom_wkt. Tiene: {list(df.columns)}"
        )
    typer.echo(f"Leído {input}: {len(df):,} filas -> tabla {table}")

    conn_str = _conn_string()
    with psycopg.connect(conn_str) as conn:
        with conn.cursor() as cur:
            if truncate:
                cur.execute(f"TRUNCATE {table} RESTART IDENTITY CASCADE;")

            # cell_id como TEXT en la temp (vale int o h3 hex); casteo en el INSERT.
            cur.execute(
                "CREATE TEMP TABLE _tmp_cells ("
                "  cell_id TEXT NOT NULL,"
                "  geom_wkt TEXT NOT NULL"
                ") ON COMMIT DROP;"
            )
            typer.echo("COPY _tmp_cells FROM STDIN...")
            with cur.copy("COPY _tmp_cells (cell_id, geom_wkt) FROM STDIN") as cp:
                for row in df[["cell_id", "geom_wkt"]].itertuples(index=False, name=None):
                    cp.write_row((str(row[0]), str(row[1])))

            cell_id_expr = "cell_id::h3index" if tess == "h3" else "cell_id::bigint"

            insert_sql = f"""
                INSERT INTO {table} (cell_id, geom, area_m2)
                SELECT
                    {cell_id_expr},
                    ST_Multi(ST_GeomFromText(geom_wkt, 4326))::geometry(MultiPolygon, 4326),
                    ST_Area(ST_GeomFromText(geom_wkt, 4326)::geography)
                FROM _tmp_cells;
            """
            typer.echo(f"INSERT {table} SELECT desde _tmp_cells...")
            cur.execute(insert_sql)

            cur.execute(f"SELECT COUNT(*), ROUND(AVG(area_m2)::numeric, 0), "
                        f"ROUND(MIN(area_m2)::numeric, 0), ROUND(MAX(area_m2)::numeric, 0) "
                        f"FROM {table};")
            n, avg_a, min_a, max_a = cur.fetchone()  # type: ignore[misc]
            typer.secho(
                f"OK. {table}: {n:,} celdas. "
                f"area_m2 media={avg_a:>18,} min={min_a:>18,} max={max_a:>18,}",
                fg=typer.colors.GREEN,
            )

        conn.commit()


@app.command(name="all-cells")
def all_cells(
    boundaries_dir: Path = typer.Option(
        Path("data/processed/boundaries"),
        "--boundaries-dir",
        help="Directorio con cells_<tess>_<res>.parquet.",
    ),
) -> None:
    """Carga los 9 Parquets de contornos en sus tablas correspondientes."""
    for tess in sorted(VALID_TESSELLATIONS):
        for res in ("coarse", "medium", "fine"):
            pq = boundaries_dir / f"cells_{tess}_{res}.parquet"
            if not pq.exists():
                typer.secho(
                    f"  (falta {pq}, se salta)",
                    fg=typer.colors.YELLOW,
                    err=True,
                )
                continue
            typer.echo(f"\n--- cells_{tess}_{res} ---")
            cells(tess=tess, res=res, input=pq, truncate=True)


if __name__ == "__main__":
    app()
