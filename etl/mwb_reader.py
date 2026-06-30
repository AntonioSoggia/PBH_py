"""
mwb_reader.py
"""

import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path
from dataclasses import dataclass, field


# ── Data Structures ───────────────────────────────────────────────────────────

@dataclass
class ColumnDef:
    name:        str
    data_type:   str  = ""
    length:      str  = ""
    precision:   int  = 0       # ← was missing
    scale:       int  = 0       # ← was missing
    is_nullable: bool = True
    default:     str  = ""
    comment:     str  = ""
    is_pk:       bool = False
    is_fk:       bool = False


@dataclass
class ForeignKey:
    fk_name:       str
    owner_table:   str
    owner_columns: list[str]
    ref_table:     str
    ref_columns:   list[str]
    on_delete:     str = "RESTRICT"
    on_update:     str = "RESTRICT"

@dataclass
class TableDef:
    name:         str
    comment:      str              = ""
    columns:      list[ColumnDef]  = field(default_factory=list)
    foreign_keys: list[ForeignKey] = field(default_factory=list)

    # AJOUTE CES DEUX LIGNES :
    def __hash__(self):
        return hash(self.name)
        
    def __eq__(self, other):
        return isinstance(other, TableDef) and self.name == other.name

    def column_names(self) -> list[str]:
        return [c.name for c in self.columns]
    
    def pk_columns(self) -> list[str]:
        return [c.name for c in self.columns if c.is_pk]

    def fk_column_names(self) -> list[str]:
        fk_cols = []
        for fk in self.foreign_keys:
            fk_cols.extend(fk.owner_columns)
        return fk_cols


@dataclass
class MWBSchema:
    tables:       dict[str, TableDef] = field(default_factory=dict)
    foreign_keys: list[ForeignKey]    = field(default_factory=list)

    def get_table(self, name: str) -> TableDef | None:
        return self.tables.get(name)

    def table_names(self) -> list[str]:           # ← was floating outside class
        return list(self.tables.keys())

    def get_column_names(self, table_name: str) -> list[str]:
        t = self.get_table(table_name)
        return t.column_names() if t else []

    def get_children_of(self, table_name: str) -> list[ForeignKey]:
        return [fk for fk in self.foreign_keys if fk.ref_table == table_name]

    def get_parents_of(self, table_name: str) -> list[ForeignKey]:
        return [fk for fk in self.foreign_keys if fk.owner_table == table_name]

    def insert_order(self, target_tables: list[str]) -> list[str]:
        ordered   = []
        remaining = list(target_tables)

        for _ in range(len(target_tables) + 1):
            if not remaining:
                break
            for table in list(remaining):
                parents = [
                    fk.ref_table
                    for fk in self.get_parents_of(table)
                    if fk.ref_table in target_tables
                ]
                if all(p in ordered for p in parents):
                    ordered.append(table)
                    remaining.remove(table)

        ordered.extend(remaining)
        return ordered

    def print_report(self) -> None:
        print("\n" + "=" * 65)
        print("📐 MWB SCHEMA REPORT")
        print("=" * 65)
        for table_name, table in self.tables.items():
            print(f"\n  📋 {table_name} ({len(table.columns)} columns)")
            print(f"  {'─' * 55}")
            for col in table.columns:
                flags    = []
                if col.is_pk: flags.append("PK")
                if col.is_fk: flags.append("FK")
                nullable = "NULL" if col.is_nullable else "NOT NULL"
                length   = f"({col.length})" if col.length else ""
                flag_str = f" [{', '.join(flags)}]" if flags else ""
                print(f"    {col.name:<40} {col.data_type}{length:<15} {nullable}{flag_str}")
            if table.foreign_keys:
                print("  🔗 Foreign Keys:")
                for fk in table.foreign_keys:
                    print(f"    {fk.owner_columns} → {fk.ref_table}.{fk.ref_columns} (ON DELETE {fk.on_delete})")
        print("\n" + "=" * 65)
        print("\n📊 RELATIONSHIP MAP")
        print("─" * 65)
        for fk in self.foreign_keys:
            print(f"  {fk.owner_table}.{fk.owner_columns} → {fk.ref_table}.{fk.ref_columns}")
        print()


# ── XML Parsing Helpers ───────────────────────────────────────────────────────

def _text(node, key: str) -> str:
    for child in node:
        if child.get("key") == key:
            return (child.text or "").strip()
    return ""


def _parse_column(col_node) -> ColumnDef:
    col = ColumnDef(
        name        = _text(col_node, "name"),
        is_nullable = _text(col_node, "isNotNull") != "1",
        default     = _text(col_node, "defaultValue"),
        comment     = _text(col_node, "comment"),
        length      = _text(col_node, "length"),
        precision   = int(_text(col_node, "precision") or 0),   # ← was missing
        scale       = int(_text(col_node, "scale")     or 0),   # ← was missing
    )
    for child in col_node:
        if child.get("key") in ("simpleType", "userType"):
            raw = (child.text or "").strip()
            if raw:
                # Extract the base data type name
                type_name = raw.split(".")[-1].upper()
                # Remove MySQL Workbench-specific suffixes
                # _f suffix for datetime_f (fractional seconds)
                type_name = type_name.replace("_F", "")
                col.data_type = type_name
            else:
                col.data_type = ""
    
    # Convert -1 to empty string for length/precision/scale
    # MySQL Workbench uses -1 to indicate "not applicable" or "default"
    if col.length == "-1":
        col.length = ""
    if col.precision == -1:
        col.precision = 0
    if col.scale == -1:
        col.scale = 0
    
    return col


def _parse_table(table_node) -> TableDef:
    table = TableDef(
        name    = _text(table_node, "name"),
        comment = _text(table_node, "comment"),
    )

    # ── Build col UUID → col name map for this table ──────────────────────────
    # PK index entries reference columns by their XML UUID, not by name.
    # We need this map to resolve UUID → name when marking PKs.
    col_uuid_to_name: dict[str, str] = {}

    for child in table_node:
        if child.get("key") == "columns":
            for col_node in child:
                col      = _parse_column(col_node)
                col_uuid = col_node.get("id", "")
                if col.name:
                    table.columns.append(col)
                    if col_uuid:
                        col_uuid_to_name[col_uuid] = col.name  # ← was missing

    # ── Mark PK columns ───────────────────────────────────────────────────────
    pk_col_names: set[str] = set()

    for child in table_node:
        if child.get("key") == "indices":
            for idx_node in child:
                if _text(idx_node, "isPrimary") == "1":
                    for ic in idx_node:
                        if ic.get("key") == "columns":
                            for ic_col in ic:
                                for attr in ic_col:
                                    if attr.get("key") == "referencedColumn":
                                        col_uuid = (attr.text or "").strip()
                                        # ← was comparing UUID to name — always missed
                                        name = col_uuid_to_name.get(col_uuid, "")
                                        if name:
                                            pk_col_names.add(name)

    for col in table.columns:
        if col.name in pk_col_names:
            col.is_pk = True

    return table


def _parse_foreign_keys(root, tables: dict[str, TableDef]) -> list[ForeignKey]:
    col_id_to_name:   dict[str, str] = {}
    col_id_to_table:  dict[str, str] = {}
    table_id_to_name: dict[str, str] = {}

    for node in root.iter("value"):
        struct = node.get("struct-name", "")
        if struct not in ("db.mg.Table", "db.mysql.Table"):
            continue
        table_name = _text(node, "name")
        table_uuid = node.get("id", "")
        if table_name:
            table_id_to_name[table_uuid] = table_name
        for child in node:
            if child.get("key") != "columns":
                continue
            for col_node in child:
                col_uuid = col_node.get("id", "")
                col_name = _text(col_node, "name")
                if col_uuid and col_name:
                    col_id_to_name[col_uuid]  = col_name
                    col_id_to_table[col_uuid] = table_name

    fks = []

    for table_node in root.iter("value"):
        struct = table_node.get("struct-name", "")
        if struct not in ("db.mg.Table", "db.mysql.Table"):
            continue

        owner_table_name = _text(table_node, "name")

        for child in table_node:
            if child.get("key") != "foreignKeys":
                continue

            for fk_node in child:
                fk_name   = _text(fk_node, "name")
                on_delete = _text(fk_node, "deleteRule") or "RESTRICT"
                on_update = _text(fk_node, "updateRule") or "RESTRICT"

                owner_cols:     list[str] = []
                ref_cols:       list[str] = []
                ref_table_name: str       = ""

                for fk_child in fk_node:
                    fk_key = fk_child.get("key", "")

                    if fk_key == "referencedTable":
                        ref_uuid       = (fk_child.text or "").strip()
                        ref_table_name = table_id_to_name.get(ref_uuid, ref_uuid)

                    if fk_key == "columns":
                        for col_ref in fk_child:
                            col_uuid  = (col_ref.text or "").strip()
                            real_name = col_id_to_name.get(col_uuid, "")
                            if real_name:
                                owner_cols.append(real_name)

                    if fk_key == "referencedColumns":
                        for col_ref in fk_child:
                            col_uuid  = (col_ref.text or "").strip()
                            real_name = col_id_to_name.get(col_uuid, "")
                            if real_name:
                                ref_cols.append(real_name)

                if owner_table_name and ref_table_name and owner_cols:
                    fk = ForeignKey(
                        fk_name       = fk_name,
                        owner_table   = owner_table_name,
                        owner_columns = owner_cols,
                        ref_table     = ref_table_name,
                        ref_columns   = ref_cols,
                        on_delete     = on_delete,
                        on_update     = on_update,
                    )
                    fks.append(fk)

                    if owner_table_name in tables:
                        for col in tables[owner_table_name].columns:
                            if col.name in owner_cols:
                                col.is_fk = True

    return fks


# ── Public API ────────────────────────────────────────────────────────────────

def load_mwb(mwb_path: str) -> MWBSchema:
    path = Path(mwb_path)
    if not path.exists():
        raise FileNotFoundError(f".mwb file not found: {mwb_path}")

    with zipfile.ZipFile(path, "r") as zf:
        with zf.open("document.mwb.xml") as xml_file:
            root = ET.parse(xml_file).getroot()

    tables: dict[str, TableDef] = {}
    for node in root.iter("value"):
        struct = node.get("struct-name", "")
        if struct in ("db.mg.Table", "db.mysql.Table"):
            table = _parse_table(node)
            if table.name:
                tables[table.name] = table

    fks = _parse_foreign_keys(root, tables)

    for fk in fks:
        if fk.owner_table in tables:
            tables[fk.owner_table].foreign_keys.append(fk)

    return MWBSchema(tables=tables, foreign_keys=fks)