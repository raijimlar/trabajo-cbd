"""Visualizacion: mapas de densidad all-sky y graficos de resultados.

Subcomandos: ``density-map <tess> <res>``, ``benchmark-plots [csv]``,
``precision-plots [csv]``, ``storage-plots [csv]``.

Mapas en Mollweide (areas fieles), color log por estrellas/m2; los
contornos vienen de cells_* como MULTIPOLYGON ya partido en el
antimeridiano (ver boundaries.py).
"""
from __future__ import annotations

import glob
import os
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import psycopg
import typer
from matplotlib.cm import ScalarMappable
from matplotlib.collections import PolyCollection
from matplotlib.colors import LogNorm
from shapely import wkb as shapely_wkb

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


def query_density_cells(conn, tess: str, res: str) -> pd.DataFrame:
    """DataFrame con cell_id, n_stars, area_m2, geom_wkb (bytes).

    Solo para casos pequeños; para mapas all-sky usa ``iter_density_cells``.
    Usamos WKB binario en vez de WKT: ~3-4× más pequeño y más rápido de
    parsear con ``shapely.wkb.loads``.
    """
    sql = _density_cells_sql(tess, res)
    with conn.cursor() as cur:
        cur.execute(sql)
        cols = [d[0] for d in cur.description]
        rows = cur.fetchall()
    return pd.DataFrame(rows, columns=cols)


def _density_cells_sql(tess: str, res: str) -> str:
    cell_col = f"{tess}_r_{res}"
    cells_table = f"cells_{tess}_{res}"
    return f"""
        WITH counts AS (
            SELECT {cell_col} AS cid, COUNT(*) AS n
            FROM stars
            WHERE {cell_col} IS NOT NULL
            GROUP BY {cell_col}
        )
        SELECT
            counts.n AS n_stars,
            c.area_m2,
            ST_AsBinary(c.geom) AS geom_wkb
        FROM counts
        JOIN {cells_table} c ON c.cell_id = counts.cid;
    """


def iter_density_cells(
    conn, tess: str, res: str, chunk_size: int = 5000
):
    """Itera (n_stars, area_m2, geom_wkb) con cursor server-side.

    Evita cargar ~941k geometrias de h3_fine en memoria a la vez.
    """
    sql = _density_cells_sql(tess, res)
    with conn.cursor(name="density_cells") as cur:
        cur.execute(sql)
        while True:
            rows = cur.fetchmany(chunk_size)
            if not rows:
                break
            for row in rows:
                yield row


def _lng_to_mollweide_rad(lng_deg: np.ndarray) -> np.ndarray:
    """Normaliza longitud a [-180, 180] y pasa a radianes."""
    return np.radians(((lng_deg + 180.0) % 360.0) - 180.0)


def draw_density_streaming(
    ax,
    rows_iter,
    title: str,
    *,
    metric: str,
    vmin: float,
    vmax: float,
    cmap: str = "viridis",
    chunk_size: int = 50_000,
):
    """Dibuja en ``ax`` los poligonos por chunks rasterizados.

    Pico de RAM ~ chunk_size, no el total. Requiere vmin/vmax precomputados.
    """
    norm = LogNorm(vmin=max(vmin, 1e-18), vmax=max(vmax, vmin * 10))
    n_total = 0

    def _flush(verts: list[np.ndarray], vals: list[float]) -> None:
        if not verts:
            return
        coll = PolyCollection(verts, cmap=cmap, norm=norm, linewidths=0)
        coll.set_array(np.asarray(vals))
        coll.set_rasterized(True)
        ax.add_collection(coll)

    verts: list[np.ndarray] = []
    vals: list[float] = []
    for n_stars, area_m2, raw in rows_iter:
        if metric == "density":
            if not area_m2 or area_m2 <= 0:
                continue
            v = float(n_stars) / float(area_m2)
        else:
            v = float(n_stars)
        if v <= 0:
            continue
        geom = shapely_wkb.loads(bytes(raw))
        polys = list(geom.geoms) if geom.geom_type == "MultiPolygon" else [geom]
        for poly in polys:
            coords = np.asarray(poly.exterior.coords, dtype=np.float32)
            x = _lng_to_mollweide_rad(coords[:, 0])
            y = np.radians(coords[:, 1])
            verts.append(np.column_stack([x, y]))
            vals.append(v)
            if len(verts) >= chunk_size:
                _flush(verts, vals)
                n_total += len(verts)
                verts, vals = [], []

    _flush(verts, vals)
    n_total += len(verts)

    if n_total == 0:
        ax.set_title(f"{title}\n(sin poligonos)")
        return None

    ax.set_title(title)
    ax.grid(True, alpha=0.3, linewidth=0.5)
    sm = ScalarMappable(norm=norm, cmap=cmap)
    sm.set_array([])
    return sm


# ---------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------

def _global_value_range_sql_single(
    conn, tess: str, res: str, metric: str
) -> tuple[float, float]:
    """Min/max de density|count para un (tess, res), sin traer geometrías."""
    cell_col = f"{tess}_r_{res}"
    cells_table = f"cells_{tess}_{res}"
    if metric == "density":
        expr = "counts.n::double precision / c.area_m2"
    else:
        expr = "counts.n::double precision"
    sql = f"""
        WITH counts AS (
            SELECT {cell_col} AS cid, COUNT(*) AS n
            FROM stars
            WHERE {cell_col} IS NOT NULL
            GROUP BY {cell_col}
        )
        SELECT MIN(v), MAX(v) FROM (
            SELECT {expr} AS v
            FROM counts
            JOIN {cells_table} c ON c.cell_id = counts.cid
            WHERE c.area_m2 > 0
        ) s
        WHERE v > 0;
    """
    with conn.cursor() as cur:
        cur.execute(sql)
        row = cur.fetchone()
    if not row or row[0] is None:
        return 1e-18, 1.0
    return float(row[0]), float(row[1])


def _label_for(metric: str) -> str:
    return "estrellas / m2 (log)" if metric == "density" else "estrellas / celda (log)"


@app.command(name="density-map")
def density_map(
    tess: str = typer.Argument(..., help="grid | h3 | hp"),
    res: str = typer.Argument(..., help="coarse | medium | fine"),
    output: Path = typer.Option(None, "--output", "-o", help="PNG de salida."),
    metric: str = typer.Option(
        "density", "--metric", "-m",
        help="'density' (estrellas/m2) o 'count' (estrellas/celda crudo).",
    ),
    dpi: int = typer.Option(300, "--dpi"),
) -> None:
    """Mapa all-sky para un unico (tess, res)."""
    if tess not in TESSELLATIONS:
        raise typer.BadParameter(f"tess debe ser uno de {TESSELLATIONS}")
    if res not in RESOLUTIONS:
        raise typer.BadParameter(f"res debe ser uno de {RESOLUTIONS}")
    if metric not in ("density", "count"):
        raise typer.BadParameter("metric debe ser 'density' o 'count'")

    if output is None:
        output = Path(f"results/figures/density_maps/{metric}_{tess}_{res}.png")
    output.parent.mkdir(parents=True, exist_ok=True)

    with psycopg.connect(_conn_string()) as conn:
        vmin, vmax = _global_value_range_sql_single(conn, tess, res, metric)
        fig = plt.figure(figsize=(14, 7))
        ax = fig.add_subplot(111, projection="mollweide")
        sm = draw_density_streaming(
            ax, iter_density_cells(conn, tess, res),
            f"{metric.capitalize()} - {tess} {res}",
            metric=metric, vmin=vmin, vmax=vmax,
        )
    if sm is not None:
        fig.colorbar(sm, ax=ax, label=_label_for(metric), pad=0.02, shrink=0.7)
    fig.tight_layout()
    fig.savefig(output, dpi=dpi)
    plt.close(fig)
    typer.secho(f"Guardado {output}", fg=typer.colors.GREEN)


def _latest_benchmark_csv() -> Path | None:
    matches = sorted(glob.glob("results/benchmarks/run_*.csv"))
    return Path(matches[-1]) if matches else None


def _latest_storage_csv() -> Path | None:
    matches = sorted(glob.glob("results/benchmarks/storage_*.csv"))
    return Path(matches[-1]) if matches else None


# Descripcion del baseline para cada caso de uso (subtítulo de los plots).
BASELINE_LABEL: dict[str, str] = {
    "cone_search_dense":
        "baseline = GiST(stars.geom) + ST_DWithin(disco 1 grado)",
    "count_per_region":
        "baseline = ST_Contains entre regions y stars (sin teselacion)",
    "knn_polaris":
        "baseline = KNN GiST con operador <-> sobre stars.geom",
    "density_map":
        "(no hay baseline: GROUP BY cell_id en las 3 teselaciones)",
    "zoom_densest":
        "(no hay baseline: solo grid usa ST_Contains; H3/HP, jerarquia nativa)",
}


def _theoretical_disk_area_m2(radius_deg: float) -> float:
    """Area del cap esferico de radio ``radius_deg`` (aprox. plana, ~0.005% a 1°)."""
    r_m = radius_deg * 111_320.0
    return float(np.pi * r_m * r_m)


def _cell_area_means(conn) -> pd.DataFrame:
    """Area media (m2) de cada celda por (tess, res) desde la BD."""
    rows: list[dict] = []
    with conn.cursor() as cur:
        for tess in TESSELLATIONS:
            for res in RESOLUTIONS:
                cur.execute(f"SELECT AVG(area_m2) FROM cells_{tess}_{res};")
                (v,) = cur.fetchone()
                rows.append({"tessellation": tess, "resolution": res,
                             "area_mean_m2": float(v) if v is not None else 0.0})
    return pd.DataFrame(rows)


@app.command(name="benchmark-plots")
def benchmark_plots(
    csv: Path = typer.Argument(
        None, help="CSV de benchmark.py (default: el mas reciente)."
    ),
    output_dir: Path = typer.Option(
        Path("results/figures/benchmarks"), "--output-dir", "-o"
    ),
    cone_radius_deg: float = typer.Option(
        1.0, "--cone-radius-deg",
        help="Radio del cone search usado en el benchmark (para coverage_prefilter).",
    ),
) -> None:
    """Genera barplots de tiempo, speedup, y cobertura del prefiltro."""
    if csv is None:
        csv = _latest_benchmark_csv()
    if csv is None or not csv.exists():
        typer.secho(
            "No hay CSV de benchmarks; pasa uno explicito o corre `make benchmark`.",
            fg=typer.colors.RED,
            err=True,
        )
        raise typer.Exit(code=1)

    output_dir.mkdir(parents=True, exist_ok=True)
    df = pd.read_csv(csv)
    typer.echo(f"Leido {csv} ({len(df)} filas).")
    warm = df[df.cache_state == "warm"].copy()
    if warm.empty:
        warm = df

    warm["tess_res"] = warm.apply(
        lambda r: f"{r.tessellation}.{r.resolution}"
        if r.tessellation != "baseline" else "baseline",
        axis=1,
    )

    # 1. Barplot de tiempo mediano por query
    for query_name, sub in warm.groupby("query_name"):
        agg = (
            sub.groupby(["tessellation", "resolution"])["time_ms"]
            .median()
            .unstack("resolution")
        )
        fig, ax = plt.subplots(figsize=(10, 5))
        agg.plot(kind="bar", ax=ax, edgecolor="black", linewidth=0.5)
        ax.set_ylabel("tiempo warm mediano (ms)")
        ax.set_xlabel("teselacion")
        title = f"Benchmark - {query_name}"
        sub_label = BASELINE_LABEL.get(query_name)
        if sub_label:
            title += f"\n{sub_label}"
        ax.set_title(title, fontsize=11)
        baseline_ms = sub.loc[sub.tessellation == "baseline", "time_ms"].median()
        if pd.notna(baseline_ms):
            ax.axhline(
                baseline_ms, color="red", linestyle="--", linewidth=1,
                label=f"baseline mediano = {baseline_ms:.1f} ms",
            )
            ax.legend(loc="best", fontsize=8)
        ax.grid(True, axis="y", alpha=0.3)
        ax.tick_params(axis="x", rotation=0)
        ax.set_yscale("log")
        fig.tight_layout()
        out = output_dir / f"bench_{query_name}.png"
        fig.savefig(out, dpi=300)
        plt.close(fig)
        typer.echo(f"  {out}")

    # 2. Panel comparativo
    query_names = sorted(warm.query_name.unique())
    n = len(query_names)
    ncols = 2 if n > 1 else 1
    nrows = (n + ncols - 1) // ncols
    fig, axes = plt.subplots(nrows, ncols, figsize=(14, 4 * nrows), squeeze=False)
    axes_flat = axes.ravel()
    for ax, query_name in zip(axes_flat, query_names):
        sub = warm[warm.query_name == query_name]
        agg = (
            sub.groupby(["tessellation", "resolution"])["time_ms"]
            .median()
            .unstack("resolution")
        )
        agg.plot(kind="bar", ax=ax, edgecolor="black", linewidth=0.5)
        ax.set_title(query_name)
        ax.set_ylabel("ms (log)")
        ax.set_xlabel("")
        ax.set_yscale("log")
        ax.grid(True, axis="y", alpha=0.3)
        ax.tick_params(axis="x", rotation=0)
        baseline_ms = sub.loc[sub.tessellation == "baseline", "time_ms"].median()
        if pd.notna(baseline_ms):
            ax.axhline(baseline_ms, color="red", linestyle="--", linewidth=1)
    for ax in axes_flat[n:]:
        ax.set_visible(False)
    fig.suptitle("Tiempo warm mediano por query (escala log; linea roja = baseline)",
                 fontsize=14)
    fig.tight_layout()
    panel = output_dir / "benchmark_panel.png"
    fig.savefig(panel, dpi=300, bbox_inches="tight")
    plt.close(fig)
    typer.secho(f"\nPanel: {panel}", fg=typer.colors.GREEN)

    # 3. Speedup vs baseline
    speed_records: list[dict] = []
    for query_name in query_names:
        sub = warm[warm.query_name == query_name]
        baseline_ms = sub.loc[sub.tessellation == "baseline", "time_ms"].median()
        if pd.isna(baseline_ms):
            continue
        for (tess, res), grp in sub[sub.tessellation != "baseline"].groupby(
            ["tessellation", "resolution"]
        ):
            speed_records.append({
                "query_name": query_name,
                "tessellation": tess,
                "resolution": res,
                "speedup": baseline_ms / grp["time_ms"].median(),
            })
    if speed_records:
        sp = pd.DataFrame(speed_records)
        for query_name, sub in sp.groupby("query_name"):
            agg = sub.pivot(index="tessellation", columns="resolution",
                            values="speedup")
            fig, ax = plt.subplots(figsize=(10, 5))
            agg.plot(kind="bar", ax=ax, edgecolor="black", linewidth=0.5)
            ax.axhline(1.0, color="red", linestyle="--", linewidth=1,
                       label="baseline (=1.0)")
            ax.set_ylabel("speedup (baseline / tessellated)")
            ax.set_xlabel("teselacion")
            ax.set_title(
                f"Speedup vs baseline - {query_name}\n"
                f"(>1: la teselacion es mas rapida; <1: peor)",
                fontsize=11,
            )
            ax.set_yscale("log")
            ax.grid(True, axis="y", alpha=0.3)
            ax.tick_params(axis="x", rotation=0)
            ax.legend(loc="best", fontsize=8)
            fig.tight_layout()
            out = output_dir / f"speedup_{query_name}.png"
            fig.savefig(out, dpi=300)
            plt.close(fig)
            typer.echo(f"  {out}")

    # 4. Cobertura del prefiltro: ratio = area_cubierta / area_disco.
    # ~1 = ajuste perfecto; >1 = la teselacion sobreestima.
    if "n_cells_prefilter" in warm.columns:
        cells = warm.dropna(subset=["n_cells_prefilter"])
        cells = cells[cells.tessellation != "baseline"]
        if not cells.empty:
            try:
                with psycopg.connect(_conn_string()) as conn:
                    areas = _cell_area_means(conn)
            except Exception as exc:  # noqa: BLE001
                typer.secho(
                    f"(no se pudo conectar a la BD para coverage: {exc}; "
                    f"se omite el plot de cobertura)",
                    fg=typer.colors.YELLOW, err=True,
                )
                areas = None

            if areas is not None:
                disk_area = _theoretical_disk_area_m2(cone_radius_deg)
                m = (
                    cells.drop_duplicates(["tessellation", "resolution"])
                    .merge(areas, on=["tessellation", "resolution"])
                )
                m["coverage"] = (
                    m["n_cells_prefilter"] * m["area_mean_m2"] / disk_area
                )
                agg = m.pivot(index="tessellation", columns="resolution",
                              values="coverage")
                fig, ax = plt.subplots(figsize=(10, 5))
                agg.plot(kind="bar", ax=ax, edgecolor="black", linewidth=0.5)
                ax.axhline(1.0, color="red", linestyle="--", linewidth=1,
                           label="area teorica del disco")
                ax.set_ylabel("area_prefiltro / area_disco")
                ax.set_xlabel("teselacion")
                ax.set_title(
                    f"Cobertura del prefiltro - cone_search_dense (radio {cone_radius_deg} grados)\n"
                    "(1.0 = ajuste perfecto; >1 = la teselacion sobreestima area)",
                    fontsize=11,
                )
                ax.grid(True, axis="y", alpha=0.3)
                ax.tick_params(axis="x", rotation=0)
                ax.legend(loc="best", fontsize=8)
                fig.tight_layout()
                out = output_dir / "coverage_prefilter.png"
                fig.savefig(out, dpi=300)
                plt.close(fig)
                typer.secho(f"Cobertura: {out}", fg=typer.colors.GREEN)


@app.command(name="precision-plots")
def precision_plots(
    csv: Path = typer.Argument(
        Path("results/benchmarks/precision.csv"),
        help="CSV producido por `analysis precision`.",
    ),
    output_dir: Path = typer.Option(
        Path("results/figures/benchmarks"), "--output-dir", "-o"
    ),
) -> None:
    """Barplots de RMSE, correlacion y error relativo medio vs HP_fine."""
    if not csv.exists():
        typer.secho(
            f"No existe {csv}; corre `make precision`.",
            fg=typer.colors.RED, err=True,
        )
        raise typer.Exit(code=1)
    output_dir.mkdir(parents=True, exist_ok=True)
    df = pd.read_csv(csv)
    typer.echo(f"Leido {csv} ({len(df)} filas).")

    metrics = [
        ("rmse", "RMSE de densidad (estrellas/m2, log)", True),
        ("correlation", "Correlacion de Pearson vs HP_fine", False),
        ("rel_err_mean", "Error relativo medio (fraccion)", True),
    ]
    for col, ylabel, log in metrics:
        agg = df.pivot(index="tessellation", columns="resolution", values=col)
        fig, ax = plt.subplots(figsize=(9, 5))
        agg.plot(kind="bar", ax=ax, edgecolor="black", linewidth=0.5)
        ax.set_ylabel(ylabel)
        ax.set_xlabel("teselacion")
        ax.set_title(
            f"Precision - {col}\n"
            "(comparativo vs ground truth = HP nside 1024)",
            fontsize=11,
        )
        if log:
            ax.set_yscale("log")
        ax.grid(True, axis="y", alpha=0.3)
        ax.tick_params(axis="x", rotation=0)
        fig.tight_layout()
        out = output_dir / f"precision_{col}.png"
        fig.savefig(out, dpi=300)
        plt.close(fig)
        typer.echo(f"  {out}")

    typer.secho("OK precision-plots.", fg=typer.colors.GREEN)


_TESS_RES_PAT = (
    "(?P<tess>grid|h3|hp)_(?P<res>coarse|medium|fine)"
)


@app.command(name="storage-plots")
def storage_plots(
    csv: Path = typer.Argument(
        None, help="CSV de storage_stats (default: el mas reciente).",
    ),
    output_dir: Path = typer.Option(
        Path("results/figures/benchmarks"), "--output-dir", "-o"
    ),
) -> None:
    """Barplots de tamano de tablas e indices por (tess, res)."""
    if csv is None:
        csv = _latest_storage_csv()
    if csv is None or not csv.exists():
        typer.secho(
            "No hay CSV de storage; pasa uno explicito o corre `make storage-stats`.",
            fg=typer.colors.RED, err=True,
        )
        raise typer.Exit(code=1)
    output_dir.mkdir(parents=True, exist_ok=True)
    df = pd.read_csv(csv)
    typer.echo(f"Leido {csv} ({len(df)} filas).")

    # Solo cells_<tess>_<res> y sus indices; stars/regions se muestran aparte.
    cells = df[df["relation"].str.match(r"^cells_") |
               df["parent_relation"].fillna("").str.match(r"^cells_")].copy()

    def _tag(row: pd.Series) -> str:
        rel = row["parent_relation"] if pd.notna(row["parent_relation"]) else row["relation"]
        m = pd.Series(rel).str.extract(_TESS_RES_PAT).iloc[0]
        if pd.isna(m["tess"]):
            return ""
        return f"{m['tess']}_{m['res']}"

    cells["tess_res"] = cells.apply(_tag, axis=1)
    cells = cells[cells["tess_res"] != ""]
    if cells.empty:
        typer.secho("CSV sin tablas cells_*; nada que dibujar.",
                    fg=typer.colors.YELLOW, err=True)
        raise typer.Exit(code=0)

    grouped = (
        cells.groupby(["tess_res", "kind"])["size_bytes"].sum().unstack("kind",
                                                                        fill_value=0)
    )
    order = [f"{t}_{r}" for t in TESSELLATIONS for r in RESOLUTIONS]
    grouped = grouped.reindex([o for o in order if o in grouped.index])

    grouped_mb = grouped / (1024 ** 2)
    fig, ax = plt.subplots(figsize=(11, 5))
    grouped_mb.plot(kind="bar", stacked=True, ax=ax,
                    edgecolor="black", linewidth=0.5,
                    color={"table": "#4C72B0", "index": "#DD8452"})
    ax.set_ylabel("MB")
    ax.set_xlabel("tabla cells_<tess>_<res>")
    ax.set_title(
        "Tamano de las tablas cells_* y sus indices\n"
        "(coste de almacenamiento por teselacion y resolucion)",
        fontsize=11,
    )
    ax.grid(True, axis="y", alpha=0.3)
    ax.tick_params(axis="x", rotation=20)
    fig.tight_layout()
    out = output_dir / "storage_cells.png"
    fig.savefig(out, dpi=300)
    plt.close(fig)
    typer.echo(f"  {out}")

    # Resumen tabla stars y sus indices.
    stars = df[(df["relation"] == "stars") |
               (df["parent_relation"] == "stars")].copy()
    if not stars.empty:
        stars["label"] = stars.apply(
            lambda r: r["relation"] if r["kind"] == "index" else "stars (tabla)",
            axis=1,
        )
        s_mb = stars.groupby("label")["size_bytes"].sum() / (1024 ** 2)
        s_mb = s_mb.sort_values(ascending=False)
        fig, ax = plt.subplots(figsize=(10, 5))
        s_mb.plot(kind="barh", ax=ax, color="#55A868", edgecolor="black",
                  linewidth=0.5)
        ax.set_xlabel("MB")
        ax.set_title("Tabla stars + indices (tamano por relacion)", fontsize=11)
        ax.grid(True, axis="x", alpha=0.3)
        fig.tight_layout()
        out = output_dir / "storage_stars.png"
        fig.savefig(out, dpi=300)
        plt.close(fig)
        typer.echo(f"  {out}")

    typer.secho("OK storage-plots.", fg=typer.colors.GREEN)


if __name__ == "__main__":
    app()
