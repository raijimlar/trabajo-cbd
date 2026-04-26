"""Precisión vs ground truth (HP nside=1024) y sesgo direccional por |b|.

Subcomandos: ``precision`` y ``direction``.
"""
from __future__ import annotations

import os
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import psycopg
import typer

app = typer.Typer(add_completion=False, help=__doc__)


TESSELLATIONS: tuple[str, ...] = ("grid", "h3", "hp")
RESOLUTIONS: tuple[str, ...] = ("coarse", "medium", "fine")


def _conn_string() -> str:
    user = os.environ["POSTGRES_USER"]
    pwd = os.environ["POSTGRES_PASSWORD"]
    db = os.environ["POSTGRES_DB"]
    host = os.environ.get("POSTGRES_HOST", "db")
    port = os.environ.get("POSTGRES_PORT", "5432")
    return f"postgresql://{user}:{pwd}@{host}:{port}/{db}"


def _query_to_df(conn, sql: str, params: tuple | None = None) -> pd.DataFrame:
    # Cursor raw para evitar el warning de pandas 2.x con conexiones DBAPI.
    with conn.cursor() as cur:
        cur.execute(sql, params or ())
        cols = [desc[0] for desc in cur.description]
        rows = cur.fetchall()
    return pd.DataFrame(rows, columns=cols)


def _precision_sql(tess: str, res: str) -> str:
    """(d_true, d_pred) por cada hp_r_fine poblado."""
    cell_col = f"{tess}_r_{res}"
    cells_table = f"cells_{tess}_{res}"
    return f"""
        WITH cell_density AS (
            SELECT s.{cell_col} AS cid,
                   COUNT(*)::double precision AS n,
                   MAX(c.area_m2) AS area_m2
            FROM stars s
            JOIN {cells_table} c ON c.cell_id = s.{cell_col}
            WHERE s.{cell_col} IS NOT NULL
            GROUP BY s.{cell_col}
        ),
        star_pred AS (
            SELECT s.hp_r_fine, cd.n / cd.area_m2 AS d_pred
            FROM stars s
            JOIN cell_density cd ON cd.cid = s.{cell_col}
            WHERE s.hp_r_fine IS NOT NULL
        ),
        pixel_pred AS (
            SELECT hp_r_fine, AVG(d_pred) AS d_pred
            FROM star_pred GROUP BY hp_r_fine
        ),
        pixel_true AS (
            SELECT s.hp_r_fine,
                   COUNT(*)::double precision / MAX(chp.area_m2) AS d_true
            FROM stars s
            JOIN cells_hp_fine chp ON chp.cell_id = s.hp_r_fine
            WHERE s.hp_r_fine IS NOT NULL
            GROUP BY s.hp_r_fine
        )
        SELECT pt.d_true, pp.d_pred
        FROM pixel_true pt
        JOIN pixel_pred pp USING (hp_r_fine);
    """


def _metrics(true: np.ndarray, pred: np.ndarray) -> dict[str, float]:
    """RMSE, MAE, Pearson y error relativo medio."""
    diff = true - pred
    rmse = float(np.sqrt(np.mean(diff ** 2)))
    mae = float(np.mean(np.abs(diff)))
    with np.errstate(divide="ignore", invalid="ignore"):
        rel = np.where(true > 0, np.abs(diff) / true, np.nan)
    rel_err_mean = float(np.nanmean(rel))
    if len(true) >= 2 and np.std(true) > 0 and np.std(pred) > 0:
        corr = float(np.corrcoef(true, pred)[0, 1])
    else:
        corr = float("nan")
    return {
        "n_pixels": int(len(true)),
        "rmse": rmse,
        "mae": mae,
        "rel_err_mean": rel_err_mean,
        "correlation": corr,
        "mean_true": float(np.mean(true)),
        "mean_pred": float(np.mean(pred)),
    }


@app.command()
def precision(
    output: Path = typer.Option(
        Path("results/benchmarks/precision.csv"), "--output", "-o"
    ),
) -> None:
    """Métricas de precisión vs HP_fine para las 8 combinaciones no triviales."""
    output.parent.mkdir(parents=True, exist_ok=True)

    records: list[dict] = []
    with psycopg.connect(_conn_string()) as conn:
        for tess in TESSELLATIONS:
            for res in RESOLUTIONS:
                if tess == "hp" and res == "fine":
                    continue  # ground truth vs sí mismo
                df = _query_to_df(conn, _precision_sql(tess, res))
                if df.empty:
                    typer.secho(f"  {tess}_{res}: sin datos, se salta", fg=typer.colors.YELLOW)
                    continue
                m = _metrics(df.d_true.to_numpy(), df.d_pred.to_numpy())
                records.append({"tessellation": tess, "resolution": res, **m})
                typer.echo(
                    f"  {tess:<4s} {res:<6s}  "
                    f"n={m['n_pixels']:>6d}  "
                    f"rmse={m['rmse']:.3e}  "
                    f"corr={m['correlation']:.3f}  "
                    f"rel_err_mean={m['rel_err_mean']:.2%}"
                )

    if not records:
        typer.secho("No se pudo calcular ninguna métrica.", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)

    out = pd.DataFrame.from_records(records)
    out.to_csv(output, index=False)
    typer.secho(f"\nEscrito {output}", fg=typer.colors.GREEN)


_DIRECTION_SQL = """
    WITH cell_density AS (
        SELECT s.{cell_col} AS cid,
               COUNT(*)::double precision AS n_cell,
               MAX(c.area_m2) AS area_cell
        FROM stars s
        JOIN {cells_table} c ON c.cell_id = s.{cell_col}
        WHERE s.{cell_col} IS NOT NULL
        GROUP BY s.{cell_col}
    )
    SELECT
        WIDTH_BUCKET(ABS(s.b), 0.0, 90.0, {n_bins}) AS bin_id,
        COUNT(*)::double precision AS n_stars,
        AVG(cd.n_cell / cd.area_cell) AS mean_density
    FROM stars s
    JOIN cell_density cd ON cd.cid = s.{cell_col}
    WHERE s.{cell_col} IS NOT NULL AND s.b IS NOT NULL
    GROUP BY bin_id
    ORDER BY bin_id;
"""


def _direction_for(conn, tess: str, res: str, n_bins: int) -> pd.DataFrame:
    """Densidad media (estrellas/m²) por anillo de |b| para una (tess, res)."""
    cell_col = f"{tess}_r_{res}"
    cells_table = f"cells_{tess}_{res}"
    sql = _DIRECTION_SQL.format(
        n_bins=n_bins,
        cells_table=cells_table,
        cell_col=cell_col,
    )
    df = _query_to_df(conn, sql)
    df["tessellation"] = tess
    df["resolution"] = res
    df["b_low"] = (df["bin_id"] - 1) * (90.0 / n_bins)
    df["b_high"] = df["bin_id"] * (90.0 / n_bins)
    df["b_mid"] = (df["b_low"] + df["b_high"]) / 2.0
    return df


@app.command()
def direction(
    output_csv: Path = typer.Option(
        Path("results/benchmarks/direction.csv"), "--output-csv"
    ),
    output_fig: Path = typer.Option(
        Path("results/figures/direction_profile.png"), "--output-fig"
    ),
    n_bins: int = typer.Option(18, "--n-bins", help="Número de anillos de |b| en [0, 90°]."),
) -> None:
    """Perfiles de densidad por anillo de latitud galáctica ``|b|``."""
    output_csv.parent.mkdir(parents=True, exist_ok=True)
    output_fig.parent.mkdir(parents=True, exist_ok=True)

    # Sanity check: la columna b debe tener variabilidad en [-90, 90].
    with psycopg.connect(_conn_string()) as conn_check:
        with conn_check.cursor() as cur:
            cur.execute(
                "SELECT MIN(b), MAX(b), COUNT(b), COUNT(DISTINCT b) FROM stars"
            )
            b_min, b_max, b_n, b_distinct = cur.fetchone()
    if b_n == 0 or b_distinct is None or b_distinct < 2:
        typer.secho(
            f"AVISO: columna `b` no apta para análisis direccional "
            f"(min={b_min}, max={b_max}, no-null={b_n}, distinct={b_distinct}). "
            "Re-descarga gaia con la columna `b` válida.",
            fg=typer.colors.YELLOW,
            err=True,
        )

    dfs: list[pd.DataFrame] = []
    with psycopg.connect(_conn_string()) as conn:
        for tess in TESSELLATIONS:
            for res in RESOLUTIONS:
                df = _direction_for(conn, tess, res, n_bins)
                if not df.empty:
                    dfs.append(df)
                    typer.echo(
                        f"  {tess}_{res}: {len(df)} bins, "
                        f"[{df.n_stars.min():.0f}-{df.n_stars.max():.0f}] estrellas/bin"
                    )

    if not dfs:
        typer.secho("No hay estrellas con b válido; ¿cargaste con el schema actualizado?",
                    fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)

    combined = pd.concat(dfs, ignore_index=True)
    combined.to_csv(output_csv, index=False)

    fig, axes = plt.subplots(1, len(RESOLUTIONS), figsize=(16, 5), sharey=True)
    for ax, res in zip(axes, RESOLUTIONS):
        sub = combined[combined.resolution == res]
        for tess in TESSELLATIONS:
            tess_sub = sub[sub.tessellation == tess]
            if tess_sub.empty:
                continue
            ax.plot(
                tess_sub.b_mid,
                tess_sub.mean_density,
                marker="o",
                linewidth=1.2,
                label=tess,
            )
        ax.set_title(f"resolución: {res}")
        ax.set_xlabel("|b| (grados)")
        ax.grid(True, alpha=0.3)
        ax.set_yscale("log")
    axes[0].set_ylabel("densidad media (estrellas/m²), log")
    axes[0].legend(loc="best")
    fig.suptitle("Densidad por anillo de latitud galáctica", fontsize=14)
    fig.tight_layout()
    fig.savefig(output_fig, dpi=300, bbox_inches="tight")
    plt.close(fig)

    typer.secho(f"\nEscrito {output_csv}", fg=typer.colors.GREEN)
    typer.secho(f"Figura {output_fig}", fg=typer.colors.GREEN)


if __name__ == "__main__":
    app()
