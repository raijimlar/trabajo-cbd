"""Genera figuras exploratorias a partir de un Parquet de Gaia.

Pensado para revisar rápidamente qué hemos descargado y tener figuras
aprovechables para la memoria y la presentación. No es la visualización
"oficial" de resultados (esa vive en ``viz.py``).

Aviso sobre el CMD
------------------
La figura ``04_cmd.png`` es un **diagrama color-magnitud observacional
crudo**: eje Y en magnitud aparente G (sin corrección por distancia) y
eje X en BP-RP sin desextinguir. No es un HR diagram físico: la secuencia
principal se emborrona por la mezcla de distancias y por la extinción
del disco galáctico. Solo lo usamos como diagnóstico de que los datos
descargados tienen rangos razonables; el proyecto no usa este diagrama
para nada más.

Uso típico (dentro del contenedor app)::

    uv run python -m teselaciones.explore \\
        --input data/raw/gaia.parquet \\
        --output-dir results/figures/exploration
"""
from __future__ import annotations

from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import typer

app = typer.Typer(add_completion=False, help=__doc__)


def _ra_to_mollweide(ra_deg: pd.Series) -> np.ndarray:
    """Convierte RA (grados, [0, 360)) a longitud en radianes ([-pi, pi])."""
    return np.deg2rad(((ra_deg + 180.0) % 360.0) - 180.0)


@app.command()
def main(
    input: Path = typer.Option(
        Path("data/raw/gaia_smoke.parquet"),
        "--input",
        "-i",
        help="Ruta al Parquet a explorar.",
    ),
    output_dir: Path = typer.Option(
        Path("results/figures/exploration"),
        "--output-dir",
        "-o",
        help="Carpeta donde guardar los PNG.",
    ),
    dpi: int = typer.Option(300, "--dpi", help="Resolución de salida."),
) -> None:
    """Lee el Parquet y produce 5 figuras PNG de diagnóstico."""
    if not input.exists():
        typer.secho(f"No existe {input}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)

    df = pd.read_parquet(input)
    typer.echo(f"Leídas {len(df):,} filas de {input}")
    typer.echo(f"Columnas: {list(df.columns)}")
    typer.echo(
        f"\nRango RA : [{df['ra'].min():.2f}, {df['ra'].max():.2f}]"
        f"\nRango Dec: [{df['dec'].min():.2f}, {df['dec'].max():.2f}]"
    )

    output_dir.mkdir(parents=True, exist_ok=True)

    # 1. Scatter en coordenadas ecuatoriales planas
    fig, ax = plt.subplots(figsize=(10, 6))
    ax.scatter(df["ra"], df["dec"], s=0.3, alpha=0.25, c="k", linewidths=0)
    ax.set_xlabel("RA (grados)")
    ax.set_ylabel("Dec (grados)")
    ax.set_title(f"Posición celeste - {len(df):,} estrellas")
    ax.invert_xaxis()  # convenio astronómico
    ax.grid(True, alpha=0.3)
    fig.tight_layout()
    fig.savefig(output_dir / "01_scatter_ecuatorial.png", dpi=dpi)
    plt.close(fig)

    # 2. Mapa all-sky en proyección Mollweide
    fig = plt.figure(figsize=(12, 6))
    ax = fig.add_subplot(111, projection="mollweide")
    lon = _ra_to_mollweide(df["ra"])
    lat = np.deg2rad(df["dec"])
    ax.scatter(lon, lat, s=0.3, alpha=0.25, c="k", linewidths=0)
    ax.grid(True, alpha=0.3)
    ax.set_title(f"Mapa all-sky - proyección Mollweide - {len(df):,} estrellas")
    fig.tight_layout()
    fig.savefig(output_dir / "02_mollweide.png", dpi=dpi)
    plt.close(fig)

    # 3. Histograma de magnitud G
    fig, ax = plt.subplots(figsize=(8, 5))
    ax.hist(df["phot_g_mean_mag"].dropna(), bins=60, color="C0", edgecolor="white")
    ax.set_xlabel("G (magnitud aparente)")
    ax.set_ylabel("Número de estrellas")
    ax.set_title("Distribución de magnitud G")
    fig.tight_layout()
    fig.savefig(output_dir / "03_gmag_hist.png", dpi=dpi)
    plt.close(fig)

    # 4. Color-Magnitude Diagram (Y invertido: arriba = brillante)
    fig, ax = plt.subplots(figsize=(7, 8))
    cmd = df.dropna(subset=["bp_rp", "phot_g_mean_mag"])
    ax.scatter(cmd["bp_rp"], cmd["phot_g_mean_mag"], s=0.3, alpha=0.25, c="k", linewidths=0)
    ax.invert_yaxis()
    ax.set_xlabel("BP − RP (color)")
    ax.set_ylabel("G (magnitud aparente)")
    ax.set_title(
        f"CMD observacional (G aparente, sin corregir distancia ni extinción) "
        f"- {len(cmd):,} estrellas"
    )
    ax.grid(True, alpha=0.3)
    fig.tight_layout()
    fig.savefig(output_dir / "04_cmd.png", dpi=dpi)
    plt.close(fig)

    # 5. Densidad espacial (hexbin log)
    fig, ax = plt.subplots(figsize=(10, 6))
    hb = ax.hexbin(df["ra"], df["dec"], gridsize=80, bins="log", cmap="viridis")
    ax.invert_xaxis()
    ax.set_xlabel("RA (grados)")
    ax.set_ylabel("Dec (grados)")
    ax.set_title("Densidad de estrellas (hexbin, escala logarítmica)")
    fig.colorbar(hb, ax=ax, label="log₁₀(N)")
    fig.tight_layout()
    fig.savefig(output_dir / "05_densidad_hexbin.png", dpi=dpi)
    plt.close(fig)

    typer.secho(
        f"\nGeneradas 5 figuras en {output_dir}/",
        fg=typer.colors.GREEN,
    )
    for p in sorted(output_dir.glob("*.png")):
        typer.echo(f"  - {p.name}")


if __name__ == "__main__":
    app()
