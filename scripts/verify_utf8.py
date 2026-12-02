# -*- coding: utf-8 -*-
"""Verifica que las tildes estén bien en BD y que se puedan guardar."""
import os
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
    init_command="SET NAMES utf8mb4 COLLATE utf8mb4_unicode_ci",
)
cur = conn.cursor()

cur.execute(
    "SELECT id, name_es, HEX(name_es) FROM services WHERE id IN (2,3,6,9) ORDER BY id"
)
print("=== HEX check (C3xx = UTF-8 accented) ===")
for sid, name, hx in cur.fetchall():
    has_q = "3F" in (hx or "") and "?" in name
    # UTF-8 for Ó is C393, for Á is C381, for Ñ is C391, for É is C389
    ok = any(x in (hx or "") for x in ("C381", "C389", "C38D", "C393", "C39A", "C391", "C3B1"))
    print(f"id={sid} ok_utf8={ok} literal_q={has_q} name={name!r}")
    print(f"  hex_prefix={hx[:48]}")

# Round-trip write test on a throwaway update of description then restore
cur.execute("SELECT description_es FROM services WHERE id=2")
original = cur.fetchone()[0]
test = "Prueba de tilde: Atención médica, niño, categoría ÁÉÍÓÚÑ"
cur.execute("UPDATE services SET description_es=%s WHERE id=2", (test,))
conn.commit()
cur.execute("SELECT description_es, HEX(description_es) FROM services WHERE id=2")
got, hx = cur.fetchone()
print("=== write/read test ===")
print("wrote:", test)
print("got  :", got)
print("match:", got == test)
print("hex  :", hx[:80])
cur.execute("UPDATE services SET description_es=%s WHERE id=2", (original,))
conn.commit()
print("restored original description")

cur.execute(
    "SELECT COUNT(*) FROM services WHERE name_es LIKE %s OR IFNULL(description_es,'') LIKE %s",
    ("%?%", "%?%"),
)
print("services still with ?: ", cur.fetchone()[0])

out = open("scripts/verify_utf8_out.txt", "w", encoding="utf-8")
cur.execute("SELECT id, name_es FROM services WHERE id IN (2,3,6,9,14) ORDER BY id")
for r in cur.fetchall():
    out.write(f"{r[0]}|{r[1]}\n")
out.write(f"write_match={got == test}\n")
out.close()
conn.close()
print("OK")
