# -*- coding: utf-8 -*-
"""
Migra tablas latin1 -> utf8mb4 y restaura textos de catálogos
(services, service_categories) desde guestmedical_app.sql.

Uso (desde la raíz del proyecto):
  .venv\\Scripts\\python.exe scripts\\fix_utf8mb4_encoding.py
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

import pymysql
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
DUMP = ROOT.parent / "guestmedical_app.sql"

load_dotenv(ROOT / ".env")


def connect():
    return pymysql.connect(
        host=os.environ["DB_HOST"],
        port=int(os.environ["DB_PORT"]),
        user=os.environ["DB_USER"],
        password=os.environ["DB_PASSWORD"],
        database=os.environ["DB_NAME"],
        charset="utf8mb4",
        use_unicode=True,
        autocommit=False,
        init_command="SET NAMES utf8mb4 COLLATE utf8mb4_unicode_ci",
    )


def latin1_tables(cur, schema: str) -> list[str]:
    cur.execute(
        """
        SELECT t.TABLE_NAME
        FROM information_schema.TABLES t
        JOIN information_schema.COLLATIONS c
          ON c.COLLATION_NAME = t.TABLE_COLLATION
        WHERE t.TABLE_SCHEMA = %s
          AND t.TABLE_TYPE = 'BASE TABLE'
          AND c.CHARACTER_SET_NAME = 'latin1'
        ORDER BY t.TABLE_NAME
        """,
        (schema,),
    )
    return [r[0] for r in cur.fetchall()]


def convert_tables(cur, tables: list[str]) -> None:
    cur.execute(
        "ALTER DATABASE `%s` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
        % os.environ["DB_NAME"]
    )
    for name in tables:
        print(f"  CONVERT {name} -> utf8mb4")
        cur.execute(
            f"ALTER TABLE `{name}` CONVERT TO CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
        )


def parse_sql_string(s: str) -> str:
    """Convierte literal SQL (contenido entre comillas ya extraído) a Python str."""
    return (
        s.replace("''", "'")
        .replace("\\'", "'")
        .replace("\\n", "\n")
        .replace("\\r", "\r")
        .replace("\\t", "\t")
        .replace("\\\\", "\\")
    )


def split_sql_values(values_blob: str) -> list[str]:
    """Separa campos de un VALUES (...), respetando strings con comas."""
    fields: list[str] = []
    i = 0
    n = len(values_blob)
    while i < n:
        while i < n and values_blob[i] in " \t\r\n":
            i += 1
        if i >= n:
            break
        if values_blob[i] == "'":
            i += 1
            buf = []
            while i < n:
                ch = values_blob[i]
                if ch == "\\" and i + 1 < n:
                    buf.append(values_blob[i : i + 2])
                    i += 2
                    continue
                if ch == "'" and i + 1 < n and values_blob[i + 1] == "'":
                    buf.append("''")
                    i += 2
                    continue
                if ch == "'":
                    i += 1
                    break
                buf.append(ch)
                i += 1
            fields.append(parse_sql_string("".join(buf)))
        elif values_blob[i : i + 4].upper() == "NULL" and (
            i + 4 >= n or values_blob[i + 4] in ",)"
        ):
            fields.append(None)
            i += 4
        else:
            j = i
            while j < n and values_blob[j] != ",":
                j += 1
            fields.append(values_blob[i:j].strip())
            i = j
        while i < n and values_blob[i] in " \t\r\n":
            i += 1
        if i < n and values_blob[i] == ",":
            i += 1
    return fields


def extract_insert_rows(dump_text: str, table: str) -> list[list]:
    """Extrae filas de INSERT INTO `table` ... VALUES (...), (...);"""
    pattern = re.compile(
        rf"INSERT INTO `{re.escape(table)}`\s*\(([^)]+)\)\s*VALUES\s*(.*?);",
        re.IGNORECASE | re.DOTALL,
    )
    m = pattern.search(dump_text)
    if not m:
        raise RuntimeError(f"No se encontró INSERT INTO `{table}` en el dump")

    columns = [c.strip().strip("`") for c in m.group(1).split(",")]
    values_part = m.group(2).strip()

    rows: list[list] = []
    i = 0
    n = len(values_part)
    while i < n:
        while i < n and values_part[i] in " \t\r\n,":
            i += 1
        if i >= n:
            break
        if values_part[i] != "(":
            raise RuntimeError(f"Formato inesperado en INSERT `{table}` cerca de {i}")
        i += 1
        depth = 1
        start = i
        in_str = False
        while i < n and depth:
            ch = values_part[i]
            if in_str:
                if ch == "\\" and i + 1 < n:
                    i += 2
                    continue
                if ch == "'" and i + 1 < n and values_part[i + 1] == "'":
                    i += 2
                    continue
                if ch == "'":
                    in_str = False
                i += 1
                continue
            if ch == "'":
                in_str = True
                i += 1
                continue
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0:
                    break
            i += 1
        blob = values_part[start:i]
        i += 1  # skip ')'
        fields = split_sql_values(blob)
        if len(fields) != len(columns):
            raise RuntimeError(
                f"Columnas={len(columns)} campos={len(fields)} en `{table}`: {fields[:3]}..."
            )
        rows.append(fields)
    return columns, rows


def restore_services(cur, dump_text: str) -> int:
    columns, rows = extract_insert_rows(dump_text, "services")
    idx = {c: i for i, c in enumerate(columns)}
    updated = 0
    for row in rows:
        sid = int(row[idx["id"]])
        cur.execute(
            """
            UPDATE services
            SET name_es=%s, name_en=%s, description_es=%s, description_en=%s,
                service_type=%s
            WHERE id=%s
            """,
            (
                row[idx["name_es"]],
                row[idx["name_en"]],
                row[idx["description_es"]],
                row[idx["description_en"]],
                row[idx["service_type"]],
                sid,
            ),
        )
        updated += cur.rowcount
    return updated


def restore_service_categories(cur, dump_text: str) -> int:
    columns, rows = extract_insert_rows(dump_text, "service_categories")
    idx = {c: i for i, c in enumerate(columns)}
    updated = 0
    for row in rows:
        sid = int(row[idx["id"]])
        cur.execute(
            """
            UPDATE service_categories
            SET name=%s, description=%s, name_es=%s, name_en=%s,
                description_es=%s, description_en=%s
            WHERE id=%s
            """,
            (
                row[idx["name"]],
                row[idx["description"]],
                row[idx["name_es"]],
                row[idx["name_en"]],
                row[idx["description_es"]],
                row[idx["description_en"]],
                sid,
            ),
        )
        updated += cur.rowcount
    return updated


def verify(cur) -> None:
    cur.execute(
        """
        SELECT id, name_es, LEFT(description_es, 50)
        FROM services
        WHERE id IN (2, 3, 6, 9, 14)
        ORDER BY id
        """
    )
    print("--- verificación services ---")
    for r in cur.fetchall():
        print(r)
    cur.execute(
        """
        SELECT id, name FROM service_categories ORDER BY id
        """
    )
    print("--- verificación service_categories ---")
    for r in cur.fetchall():
        print(r)
    cur.execute(
        """
        SELECT c.CHARACTER_SET_NAME, COUNT(*)
        FROM information_schema.TABLES t
        JOIN information_schema.COLLATIONS c
          ON c.COLLATION_NAME = t.TABLE_COLLATION
        WHERE t.TABLE_SCHEMA=%s AND t.TABLE_TYPE='BASE TABLE'
        GROUP BY c.CHARACTER_SET_NAME
        """,
        (os.environ["DB_NAME"],),
    )
    print("--- charset tablas ---", cur.fetchall())


def main() -> int:
    if not DUMP.exists():
        print(f"ERROR: no existe dump {DUMP}", file=sys.stderr)
        return 1

    print(f"Leyendo dump: {DUMP}")
    dump_text = DUMP.read_text(encoding="utf-8")

    conn = connect()
    try:
        cur = conn.cursor()
        schema = os.environ["DB_NAME"]

        tables = latin1_tables(cur, schema)
        print(f"Tablas latin1 a migrar: {len(tables)}")
        if tables:
            convert_tables(cur, tables)

        print("Restaurando services desde dump...")
        n_svc = restore_services(cur, dump_text)
        print(f"  services actualizados: {n_svc}")

        print("Restaurando service_categories desde dump...")
        n_cat = restore_service_categories(cur, dump_text)
        print(f"  service_categories actualizados: {n_cat}")

        conn.commit()
        verify(cur)
        print("OK: migración utf8mb4 + restauración de catálogos completada")
        return 0
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
