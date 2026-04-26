"""Asignación de ``cell_id`` para cada (teselación × resolución).

Tres funciones puras (``assign_grid``, ``assign_h3``, ``assign_healpix``)
que toman arrays de RA/Dec en grados y devuelven ``cell_id`` como
``np.ndarray``. El CLI aplica las 9 combinaciones a un Parquet de
entrada y escribe otro con las 9 columnas añadidas.

Resoluciones: coarse (1° / H3 r4 / Nside 64), medium (0.2° / r6 / 256),
fine (0.05° / r8 / 1024). H3 devuelve strings hex; el resto, ``int64``.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import typer

app = typer.Typer(add_completion=False, help=__doc__)


GRID_STEPS_DEG: dict[str, float] = {"coarse": 1.0, "medium": 0.2, "fine": 0.05}
H3_RESOLUTIONS: dict[str, int] = {"coarse": 4, "medium": 6, "fine": 8}
HP_NSIDES: dict[str, int] = {"coarse": 64, "medium": 256, "fine": 1024}


def assign_grid(ra, dec, step_deg: float) -> np.ndarray:
    """Cell_id de cuadrícula equirrectangular: ``i*K + j`` con
    ``i = floor(ra/step)``, ``j = floor((dec+90)/step)``, ``K = ceil(180/step)+1``.
    """
    ra = np.asarray(ra, dtype=np.float64) % 360.0
    dec = np.asarray(dec, dtype=np.float64)
    k = int(np.ceil(180.0 / step_deg)) + 1
    i = np.floor(ra / step_deg).astype(np.int64)
    j = np.floor((dec + 90.0) / step_deg).astype(np.int64)
    return (i * k + j).astype(np.int64)


def assign_h3(ra, dec, resolution: int) -> np.ndarray:
    """Cell_id H3 (v4) como string hex; el tipo ``H3INDEX`` lo acepta sin casteo."""
    import h3  # import perezoso

    ra_arr = np.atleast_1d(np.asarray(ra, dtype=np.float64))
    dec_arr = np.atleast_1d(np.asarray(dec, dtype=np.float64))
    out = np.empty(ra_arr.shape, dtype=object)
    # h3 v4 no tiene versión vectorizada oficial; iteramos.
    for k in range(ra_arr.size):
        out[k] = h3.latlng_to_cell(float(dec_arr[k]), float(ra_arr[k]), resolution)
    return out


def assign_healpix(ra, dec, nside: int) -> np.ndarray:
    """Cell_id HEALPix NESTED (int64). theta = pi/2 - dec_rad, phi = ra_rad."""
    import healpy as hp  # type: ignore[import-untyped]

    ra_arr = np.asarray(ra, dtype=np.float64)
    dec_arr = np.asarray(dec, dtype=np.float64)
    theta = np.deg2rad(90.0 - dec_arr)
    phi = np.deg2rad(ra_arr)
    pix = hp.ang2pix(nside, theta, phi, nest=True)
    return np.atleast_1d(pix).astype(np.int64)


def add_cell_columns(df: pd.DataFrame) -> pd.DataFrame:
    """Copia de ``df`` con las 9 columnas ``<tess>_r_<res>`` (requiere ra, dec)."""
    ra = df["ra"].to_numpy(dtype=np.float64)
    dec = df["dec"].to_numpy(dtype=np.float64)
    out = df.copy()

    for res_name, step in GRID_STEPS_DEG.items():
        out[f"grid_r_{res_name}"] = assign_grid(ra, dec, step)
    for res_name, r in H3_RESOLUTIONS.items():
        out[f"h3_r_{res_name}"] = assign_h3(ra, dec, r)
    for res_name, nside in HP_NSIDES.items():
        out[f"hp_r_{res_name}"] = assign_healpix(ra, dec, nside)

    return out


@app.command()
def main(
    input: Path = typer.Option(
        Path("data/raw/gaia_smoke.parquet"),
        "--input",
        "-i",
        help="Parquet de entrada con al menos columnas ra, dec.",
    ),
    output: Path = typer.Option(
        Path("data/processed/gaia_with_cells.parquet"),
        "--output",
        "-o",
        help="Parquet de salida con las 9 columnas cell_id añadidas.",
    ),
) -> None:
    """Lee un Parquet, asigna cell_ids para las 9 combinaciones y escribe otro Parquet."""
    if not input.exists():
        typer.secho(f"No existe {input}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)

    df = pd.read_parquet(input)
    typer.echo(f"Leídas {len(df):,} filas con columnas {list(df.columns)}")

    typer.echo("Asignando cell_ids...")
    df_out = add_cell_columns(df)

    output.parent.mkdir(parents=True, exist_ok=True)
    df_out.to_parquet(output, index=False)

    new_cols = [c for c in df_out.columns if c not in df.columns]
    typer.secho(
        f"\nEscrito {output} con {len(df_out):,} filas y "
        f"{len(df_out.columns)} columnas ({len(new_cols)} nuevas).",
        fg=typer.colors.GREEN,
    )

    typer.echo("\nCeldas únicas por teselación/resolución:")
    for col in new_cols:
        n_unique = df_out[col].nunique()
        typer.echo(f"  {col:<20s} {n_unique:>10,}")


if __name__ == "__main__":
    app()
