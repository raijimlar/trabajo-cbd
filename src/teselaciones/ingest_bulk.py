"""Ingesta de los CSV.gz del bulk download de Gaia DR3.

Convierte un directorio con ficheros ``GaiaSource_*.csv.gz`` en un único
Parquet con: source_id, ra, dec, parallax, phot_g_mean_mag, bp_rp, l, b.

Los ficheros del bulk corresponden a rangos de ``source_id`` (asignado en
orden de pixel HEALPix-12), por lo que sub-muestrear N filas por fichero
da una muestra razonablemente uniforme en cielo.
"""
from __future__ import annotations

import gzip
from pathlib import Path

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import typer

app = typer.Typer(add_completion=False, help=__doc__)


COLUMNS: tuple[str, ...] = (
    "source_id",
    "ra",
    "dec",
    "parallax",
    "phot_g_mean_mag",
    "bp_rp",
    "l",
    "b",
)


def _read_one(
    path: Path,
    *,
    per_file: int | None,
    g_max: float | None,
    b_abs_max: float | None,
    b_abs_min: float | None,
    seed: int,
) -> pd.DataFrame:
    """Lee un CSV.gz de Gaia, filtra y sub-muestrea."""
    # `comment='#'` salta los metadatos; `usecols` evita parsear ~150 cols.
    df = pd.read_csv(
        path,
        compression="gzip",
        comment="#",
        usecols=list(COLUMNS),
        low_memory=False,
    )

    if g_max is not None:
        df = df[df["phot_g_mean_mag"] < g_max]
    if b_abs_max is not None:
        df = df[df["b"].abs() < b_abs_max]
    if b_abs_min is not None:
        df = df[df["b"].abs() > b_abs_min]

    df = df.dropna(subset=["ra", "dec"])

    if per_file is not None and len(df) > per_file:
        df = df.sample(n=per_file, random_state=seed)

    return df


@app.command()
def main(
    bulk_dir: Path = typer.Option(
        Path("data/gaia_bulk"),
        "--bulk-dir",
        help="Directorio con los ficheros GaiaSource_*.csv.gz.",
    ),
    output: Path = typer.Option(
        Path("data/raw/gaia_bulk.parquet"),
        "--output",
        "-o",
        help="Parquet de salida con el esquema del pipeline.",
    ),
    per_file: int = typer.Option(
        4000,
        "--per-file",
        help=(
            "Filas a tomar de cada CSV.gz tras filtrar. Con 250 ficheros, "
            "4000/fichero ≈ 1M filas totales. Pasa 0 para no sub-muestrear "
            "(¡cuidado con la memoria!)."
        ),
    ),
    g_max: float | None = typer.Option(
        None,
        "--g-max",
        help="Filtra phot_g_mean_mag < g_max. Default: sin filtro.",
    ),
    b_abs_max: float | None = typer.Option(
        None,
        "--b-abs-max",
        help="Filtra |b| < valor (grados). Útil para disco galáctico.",
    ),
    b_abs_min: float | None = typer.Option(
        None,
        "--b-abs-min",
        help="Filtra |b| > valor (grados). Combinado con b-abs-max define un anillo.",
    ),
    seed: int = typer.Option(
        42,
        "--seed",
        help="Semilla del sub-muestreo (reproducible).",
    ),
    pattern: str = typer.Option(
        "GaiaSource_*.csv.gz",
        "--pattern",
        help="Glob de los ficheros dentro de --bulk-dir.",
    ),
) -> None:
    """Convierte ``bulk_dir/*.csv.gz`` -> un único Parquet sub-muestreado."""
    if not bulk_dir.is_dir():
        typer.secho(f"No existe el directorio {bulk_dir}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)

    files = sorted(bulk_dir.glob(pattern))
    if not files:
        typer.secho(
            f"No hay ficheros que casen {pattern} en {bulk_dir}",
            fg=typer.colors.RED,
            err=True,
        )
        raise typer.Exit(code=1)

    typer.echo(f"{len(files)} ficheros en {bulk_dir}")
    output.parent.mkdir(parents=True, exist_ok=True)

    # Streaming write para no acumular 125M filas en RAM.
    writer: pq.ParquetWriter | None = None
    total = 0
    per_file_arg = per_file if per_file > 0 else None
    try:
        for i, path in enumerate(files, start=1):
            try:
                df = _read_one(
                    path,
                    per_file=per_file_arg,
                    g_max=g_max,
                    b_abs_max=b_abs_max,
                    b_abs_min=b_abs_min,
                    seed=seed + i,
                )
            except (gzip.BadGzipFile, pd.errors.ParserError, EOFError) as exc:
                typer.secho(
                    f"  [{i:>3d}/{len(files)}] {path.name}: ERROR ({exc}); se salta",
                    fg=typer.colors.YELLOW,
                    err=True,
                )
                continue

            if df.empty:
                typer.echo(f"  [{i:>3d}/{len(files)}] {path.name}: 0 filas tras filtro")
                continue

            df = df[list(COLUMNS)].reset_index(drop=True)

            table = pa.Table.from_pandas(df, preserve_index=False)
            if writer is None:
                writer = pq.ParquetWriter(output, table.schema, compression="zstd")
            writer.write_table(table)
            total += len(df)
            typer.echo(
                f"  [{i:>3d}/{len(files)}] {path.name}: +{len(df):,} filas "
                f"(total {total:,})"
            )
    finally:
        if writer is not None:
            writer.close()

    if total == 0:
        typer.secho("No se escribió nada (todos los ficheros estaban vacíos tras filtro).",
                    fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)

    typer.secho(f"\nEscrito {output} con {total:,} filas.", fg=typer.colors.GREEN)


if __name__ == "__main__":
    app()
