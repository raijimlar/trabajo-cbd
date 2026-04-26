"""Tamaños de tablas e índices del esquema ``public``.

Consulta ``pg_relation_size`` / ``pg_indexes_size`` y escribe un CSV.
"""
from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

import pandas as pd
import psycopg
import typer

app = typer.Typer(add_completion=False, help=__doc__)


_QUERY = """
SELECT
    t.relname                                   AS relation,
    'table'                                     AS kind,
    NULL                                        AS parent_relation,
    pg_relation_size(t.oid)                     AS size_bytes,
    pg_size_pretty(pg_relation_size(t.oid))     AS size_pretty,
    c.reltuples::bigint                         AS row_estimate
FROM pg_class t
JOIN pg_namespace n ON n.oid = t.relnamespace
JOIN pg_class    c ON c.oid = t.oid
WHERE n.nspname = 'public'
  AND t.relkind = 'r'

UNION ALL

SELECT
    i.relname                                   AS relation,
    'index'                                     AS kind,
    tab.relname                                 AS parent_relation,
    pg_relation_size(i.oid)                     AS size_bytes,
    pg_size_pretty(pg_relation_size(i.oid))     AS size_pretty,
    NULL                                        AS row_estimate
FROM pg_index x
JOIN pg_class     i   ON i.oid = x.indexrelid
JOIN pg_class     tab ON tab.oid = x.indrelid
JOIN pg_namespace n   ON n.oid = i.relnamespace
WHERE n.nspname = 'public'

ORDER BY kind, parent_relation NULLS FIRST, size_bytes DESC;
"""


def _conn_string() -> str:
    user = os.environ["POSTGRES_USER"]
    pwd = os.environ["POSTGRES_PASSWORD"]
    db = os.environ["POSTGRES_DB"]
    host = os.environ.get("POSTGRES_HOST", "db")
    port = os.environ.get("POSTGRES_PORT", "5432")
    return f"postgresql://{user}:{pwd}@{host}:{port}/{db}"


@app.command()
def main(
    output: Path = typer.Option(
        None,
        "--output",
        "-o",
        help="CSV de salida (default: results/benchmarks/storage_<timestamp>.csv).",
    ),
) -> None:
    """Consulta pg_class y escribe un CSV con tamaños de tablas/índices."""
    if output is None:
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        output = Path(f"results/benchmarks/storage_{ts}.csv")
    output.parent.mkdir(parents=True, exist_ok=True)

    conn_str = _conn_string()
    with psycopg.connect(conn_str) as conn, conn.cursor() as cur:
        cur.execute(_QUERY)
        cols = [desc[0] for desc in cur.description]
        rows = cur.fetchall()
    df = pd.DataFrame(rows, columns=cols)

    df["collected_at"] = datetime.now().isoformat(timespec="seconds")
    df.to_csv(output, index=False)

    typer.secho(f"Escrito {output} ({len(df)} filas).", fg=typer.colors.GREEN)
    # Resumen en stdout
    tables = df[df["kind"] == "table"]
    indexes = df[df["kind"] == "index"]
    typer.echo(f"\nTablas: {len(tables)}, índices: {len(indexes)}")
    typer.echo(f"Bytes totales tablas:  {tables['size_bytes'].sum():>15,}")
    typer.echo(f"Bytes totales índices: {indexes['size_bytes'].sum():>15,}")
    typer.echo("\nTop 10 objetos por tamaño:")
    top = df.nlargest(10, "size_bytes")[["relation", "kind", "size_pretty", "row_estimate"]]
    typer.echo(top.to_string(index=False))


if __name__ == "__main__":
    app()
