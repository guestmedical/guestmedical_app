# -*- coding: utf-8 -*-
"""Inspeccionar charset de BD y muestras de servicios."""
import os
import sys
from collections import Counter

from dotenv import load_dotenv
import pymysql

load_dotenv()

conn = pymysql.connect(
    host=os.environ["DB_HOST"],
    port=int(os.environ["DB_PORT"]),
    user=os.environ["DB_USER"],
    password=os.environ["DB_PASSWORD"],
    database=os.environ["DB_NAME"],
    charset="utf8mb4",
)
cur = conn.cursor()

cur.execute(
    "SELECT DEFAULT_CHARACTER_SET_NAME, DEFAULT_COLLATION_NAME "
    "FROM information_schema.SCHEMATA WHERE SCHEMA_NAME=%s",
    (os.environ["DB_NAME"],),
)
print("DB:", cur.fetchone())

cur.execute(
    """
    SELECT t.TABLE_NAME, t.TABLE_COLLATION,
           c.CHARACTER_SET_NAME
    FROM information_schema.TABLES t
    JOIN information_schema.COLLATIONS c
      ON c.COLLATION_NAME = t.TABLE_COLLATION
    WHERE t.TABLE_SCHEMA=%s AND t.TABLE_TYPE='BASE TABLE'
    ORDER BY c.CHARACTER_SET_NAME, t.TABLE_NAME
    """,
    (os.environ["DB_NAME"],),
)
rows = cur.fetchall()
print("Charset counts:", Counter(r[2] for r in rows))
print("--- non-utf8mb4 tables ---")
for r in rows:
    if r[2] != "utf8mb4":
        print(r)

print("--- sample services ---")
cur.execute("SELECT id, name_es, HEX(LEFT(name_es, 20)), LEFT(description_es, 60) FROM services LIMIT 12")
for r in cur.fetchall():
    print(r)

print("--- rows with literal ? in services ---")
cur.execute(
    """
    SELECT id, name_es, name_en
    FROM services
    WHERE name_es LIKE %s OR name_en LIKE %s
       OR IFNULL(description_es,'') LIKE %s OR IFNULL(description_en,'') LIKE %s
    LIMIT 30
    """,
    ("%?%", "%?%", "%?%", "%?%"),
)
for r in cur.fetchall():
    print(r)

print("--- connection charset ---")
cur.execute("SHOW VARIABLES LIKE 'character_set%'")
for r in cur.fetchall():
    print(r)

cur.close()
conn.close()
print("OK", file=sys.stderr)
