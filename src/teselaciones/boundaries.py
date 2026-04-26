"""Genera contornos (MULTIPOLYGON WKT) de las celdas presentes en los datos
para cada (teselación × resolución).

Las celdas H3/HEALPix que cruzan el antimeridiano (RA = 0/360) se parten
en dos piezas dentro de [-180, 180]; las demás quedan como un
``MULTIPOLYGON`` de una pieza. La cuadrícula no se parte porque arranca
en RA = 0 con pasos que dividen 360.
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable

import numpy as np
import pandas as pd
import typer
from shapely.geometry import MultiPolygon, Polygon, box
from shapely.ops import transform
from shapely.validation import make_valid

from teselaciones.tessellate import (
    GRID_STEPS_DEG,
    H3_RESOLUTIONS,
    HP_NSIDES,
)

app = typer.Typer(add_completion=False, help=__doc__)


# ---------------------------------------------------------------------
# Utilidades de antimeridiano
# ---------------------------------------------------------------------

def _unwrap_longitudes(lngs: list[float]) -> list[float]:
    """Polilínea continua: suma/resta 360° cuando hay un salto > 180°."""
    if not lngs:
        return []
    out = [lngs[0]]
    for current in lngs[1:]:
        prev = out[-1]
        while current - prev > 180.0:
            current -= 360.0
        while current - prev < -180.0:
            current += 360.0
        out.append(current)
    return out


def _wrap_polygon(vertices_lng_lat: list[tuple[float, float]]) -> MultiPolygon:
    """MultiPolygon partido en el antimeridiano si hace falta."""
    if len(vertices_lng_lat) < 3:
        raise ValueError(f"Polígono con < 3 vértices: {vertices_lng_lat}")

    lngs = [float(v[0]) for v in vertices_lng_lat]
    lats = [float(v[1]) for v in vertices_lng_lat]

    lngs_cont = _unwrap_longitudes(lngs)
    poly = Polygon(zip(lngs_cont, lats))
    if not poly.is_valid:
        poly = make_valid(poly)
        if poly.geom_type not in ("Polygon", "MultiPolygon"):
            poly = Polygon(zip(lngs_cont, lats))  # fallback

    # Caso rápido: polígono íntegro dentro de [-180, 180].
    min_lng, _, max_lng, _ = poly.bounds
    if min_lng >= -180.0 and max_lng <= 180.0:
        if poly.geom_type == "Polygon":
            return MultiPolygon([poly])
        return poly  # type: ignore[return-value]

    # Caso con cruce: clippeamos contra tres ventanas desplazadas.
    parts: list[Polygon] = []
    for k in (-1, 0, 1):
        clip = box(-180.0 + k * 360.0, -90.0, 180.0 + k * 360.0, 90.0)
        piece = poly.intersection(clip)
        if piece.is_empty:
            continue
        shifted = transform(lambda x, y, k=k: (x - k * 360.0, y), piece)
        if shifted.geom_type == "Polygon":
            if not shifted.is_empty:
                parts.append(shifted)
        elif shifted.geom_type == "MultiPolygon":
            parts.extend(p for p in shifted.geoms if not p.is_empty)

    if not parts:
        return MultiPolygon([Polygon(zip(lngs_cont, lats))])  # red de seguridad

    return MultiPolygon(parts)


# ---------------------------------------------------------------------
# Contornos por teselación
# ---------------------------------------------------------------------

def _boundary_grid(cell_id: int, step_deg: float) -> list[tuple[float, float]]:
    """Inverso de ``assign_grid``: reconstruye el cuadrado de la celda."""
    k = int(np.ceil(180.0 / step_deg)) + 1
    cell_id = int(cell_id)
    i = cell_id // k
    j = cell_id % k
    lng_min = i * step_deg
    lng_max = lng_min + step_deg
    lat_min = j * step_deg - 90.0
    lat_max = lat_min + step_deg
    lng_min = ((lng_min + 180.0) % 360.0) - 180.0
    lng_max = ((lng_max + 180.0) % 360.0) - 180.0
    return [
        (lng_min, lat_min),
        (lng_max, lat_min),
        (lng_max, lat_max),
        (lng_min, lat_max),
        (lng_min, lat_min),
    ]


def _boundary_h3(cell_hex: str) -> list[tuple[float, float]]:
    import h3

    pts = h3.cell_to_boundary(cell_hex)  # h3 v4: tupla de (lat, lng)
    coords = [(float(lng), float(lat)) for lat, lng in pts]
    coords.append(coords[0])
    return coords


def _boundary_healpix(pix: int, nside: int) -> list[tuple[float, float]]:
    import healpy as hp  # type: ignore[import-untyped]

    # boundaries -> array (3, 4) con x, y, z de los 4 vértices.
    vecs = hp.boundaries(nside, int(pix), step=1, nest=True)
    x, y, z = vecs[0], vecs[1], vecs[2]
    lats = np.rad2deg(np.arcsin(np.clip(z, -1.0, 1.0)))
    lngs = np.rad2deg(np.arctan2(y, x))
    coords = [(float(l), float(la)) for l, la in zip(lngs, lats)]
    coords.append(coords[0])
    return coords


# ---------------------------------------------------------------------
# Orquestador
# ---------------------------------------------------------------------

BoundaryFn = Callable[[object], list[tuple[float, float]]]


def _combos() -> list[tuple[str, str, str, BoundaryFn]]:
    """(tess, res_name, columna_cell_id, fn_contorno)."""
    out: list[tuple[str, str, str, BoundaryFn]] = []
    for res_name, step in GRID_STEPS_DEG.items():
        out.append(
            ("grid", res_name, f"grid_r_{res_name}", lambda c, s=step: _boundary_grid(c, s))
        )
    for res_name, _r in H3_RESOLUTIONS.items():
        out.append(
            ("h3", res_name, f"h3_r_{res_name}", lambda c: _boundary_h3(c))
        )
    for res_name, ns in HP_NSIDES.items():
        out.append(
            ("hp", res_name, f"hp_r_{res_name}", lambda c, n=ns: _boundary_healpix(c, n))
        )
    return out


def generate_boundaries_for(
    df: pd.DataFrame,
    column: str,
    boundary_fn: BoundaryFn,
) -> pd.DataFrame:
    """DataFrame con ``cell_id`` y ``geom_wkt`` para cada celda única."""
    unique_ids = df[column].dropna().unique()
    records: list[dict] = []
    errors = 0
    for cell_id in unique_ids:
        try:
            ring = boundary_fn(cell_id)
            multipoly = _wrap_polygon(ring)
            records.append({"cell_id": cell_id, "geom_wkt": multipoly.wkt})
        except Exception as exc:  # noqa: BLE001
            errors += 1
            if errors <= 3:
                typer.secho(
                    f"  fallo con cell_id={cell_id!r}: {exc}",
                    fg=typer.colors.YELLOW,
                    err=True,
                )
    if errors:
        typer.secho(f"  ({errors} celdas fallidas)", fg=typer.colors.YELLOW, err=True)
    return pd.DataFrame.from_records(records)


@app.command()
def main(
    input: Path = typer.Option(
        Path("data/processed/gaia_with_cells.parquet"),
        "--input",
        "-i",
        help="Parquet con las 9 columnas cell_id (salida de `tessellate`).",
    ),
    output_dir: Path = typer.Option(
        Path("data/processed/boundaries"),
        "--output-dir",
        "-o",
        help="Directorio donde escribir un Parquet por (tess, res).",
    ),
) -> None:
    """Genera ``data/processed/boundaries/cells_<tess>_<res>.parquet`` (9 ficheros)."""
    if not input.exists():
        typer.secho(f"No existe {input}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)

    df = pd.read_parquet(input)
    typer.echo(f"Leídas {len(df):,} filas con columnas {list(df.columns)}")

    output_dir.mkdir(parents=True, exist_ok=True)

    for tess, res_name, column, boundary_fn in _combos():
        typer.echo(f"\n[{tess:4s} {res_name:6s}] enumerando celdas únicas de {column}...")
        boundaries = generate_boundaries_for(df, column, boundary_fn)
        out_path = output_dir / f"cells_{tess}_{res_name}.parquet"
        boundaries.to_parquet(out_path, index=False)
        typer.echo(f"              {len(boundaries):,} celdas -> {out_path}")

    typer.secho(f"\nOK. 9 ficheros escritos en {output_dir}/", fg=typer.colors.GREEN)


if __name__ == "__main__":
    app()
