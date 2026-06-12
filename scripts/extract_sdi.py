"""Estrae lo schema (SDI) incorporato nei file .ibd di MySQL 8 senza server.

MySQL 8 serializza il dizionario dati (SDI, JSON compresso zlib) dentro ogni
tablespace file-per-table. Questo script lo legge in puro Python: serve a
ricostruire i CREATE TABLE per l'import dei tablespace.

Uso:
    python scripts/extract_sdi.py stock_data_db/aat.ibd          # JSON completo
    python scripts/extract_sdi.py --check stock_data_db/*.ibd    # verifica schema uniforme
"""

from __future__ import annotations

import argparse
import json
import struct
import sys
import zlib
from pathlib import Path

PAGE_SIZE = 16384
FIL_PAGE_SDI = 17853
PAGE_NEW_INFIMUM = 99
PAGE_NEW_SUPREMUM = 112

# MySQL column "type" -> nome leggibile (sottoinsieme rilevante)
DD_TYPES = {4: "FLOAT", 5: "DOUBLE", 6: "DOUBLE", 9: "BIGINT", 19: "DATETIME"}


def _walk_records(page: bytes) -> list[int]:
    """Offset dei record COMPACT seguendo i puntatori next dal record infimum."""
    offsets = []
    pos = PAGE_NEW_INFIMUM
    for _ in range(10_000):
        rel = struct.unpack(">h", page[pos - 2 : pos])[0]
        pos = (pos + rel) % 65536
        if pos in (PAGE_NEW_SUPREMUM, 0):
            break
        offsets.append(pos)
    return offsets


def read_sdi(path: str | Path) -> list[dict]:
    """Tutti gli oggetti SDI (Table, Tablespace) del tablespace."""
    objects = []
    with open(path, "rb") as fh:
        page_index = 0
        while True:
            page = fh.read(PAGE_SIZE)
            if len(page) < PAGE_SIZE:
                break
            page_type = struct.unpack(">H", page[24:26])[0]
            page_level = struct.unpack(">H", page[64:66])[0]
            if page_type == FIL_PAGE_SDI and page_level == 0:
                for off in _walk_records(page):
                    # record SDI: type(4) id(8) trx(6) roll(7) unc_len(4) comp_len(4) blob
                    unc_len, comp_len = struct.unpack(">II", page[off + 25 : off + 33])
                    blob = page[off + 33 : off + 33 + comp_len]
                    try:
                        payload = zlib.decompress(blob)
                    except zlib.error as exc:  # blob esterno: non gestito
                        raise RuntimeError(
                            f"{path}: SDI esterno alla pagina non supportato ({exc})"
                        ) from exc
                    if len(payload) != unc_len:
                        raise RuntimeError(f"{path}: lunghezza SDI inattesa")
                    objects.append(json.loads(payload))
            page_index += 1
    if not objects:
        raise RuntimeError(f"{path}: nessuna pagina SDI trovata (file non-MySQL8?)")
    return objects


def table_schema(path: str | Path) -> dict:
    """Sintesi dello schema della tabella: nome, colonne visibili, indici."""
    for obj in read_sdi(path):
        if obj.get("dd_object_type") != "Table":
            continue
        table = obj["dd_object"]
        columns = [
            {
                "name": col["name"],
                "type": col["column_type_utf8"],
                "nullable": col["is_nullable"],
            }
            for col in table["columns"]
            # hidden: 1 = visibile; 2 = SE (DB_TRX_ID, DB_ROLL_PTR, DB_ROW_ID)
            if col["hidden"] == 1
        ]
        indexes = [
            {"name": idx["name"], "type": idx["type"]}
            for idx in table.get("indexes", [])
        ]
        return {
            "table": table["name"],
            "mysql_version": obj["mysqld_version_id"],
            "row_format": table.get("row_format"),
            "collation_id": table.get("collation_id"),
            "columns": columns,
            "indexes": indexes,
        }
    raise RuntimeError(f"{path}: oggetto Table non trovato nell'SDI")


def signature(schema: dict) -> tuple:
    """Firma comparabile: stessa firma = stesso CREATE TABLE."""
    return (
        tuple((c["name"], c["type"], c["nullable"]) for c in schema["columns"]),
        tuple((i["name"], i["type"]) for i in schema["indexes"]),
        schema["row_format"],
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="+")
    parser.add_argument("--check", action="store_true", help="verifica schema uniforme")
    parser.add_argument("--full", action="store_true", help="stampa il JSON SDI completo")
    args = parser.parse_args()

    if args.full or (not args.check and len(args.files) == 1):
        for obj in read_sdi(args.files[0]):
            json.dump(obj, sys.stdout, indent=2)
            print()
        return

    groups: dict[tuple, list[str]] = {}
    failures: list[str] = []
    for file in args.files:
        try:
            sig = signature(table_schema(file))
            groups.setdefault(sig, []).append(file)
        except Exception as exc:
            failures.append(f"{file}: {exc}")
    print(f"{len(args.files)} file -> {len(groups)} schemi distinti, {len(failures)} errori")
    for sig, files in groups.items():
        print(f"\n[{len(files)} tabelle] es. {files[0]}")
        for name, type_, nullable in sig[0]:
            print(f"  {name:<10} {type_:<12} {'NULL' if nullable else 'NOT NULL'}")
        print(f"  indici: {sig[1] or 'nessuno'}  row_format: {sig[2]}")
    for failure in failures:
        print("ERRORE:", failure)


if __name__ == "__main__":
    main()
