"""Reads tables and formulas out of Power BI and Tableau files."""
from __future__ import annotations

import re
import shutil
import tempfile
import zipfile
from pathlib import Path
from xml.etree import ElementTree

import pandas as pd

from .workspace import MAX_IMPORT_ROWS, MAX_IMPORT_TABLES, DataError

MAX_UNPACKED = 2 * 1024**3
MAX_FORMULAS = 80
INSIDE = {".hyper", ".csv", ".txt", ".tsv", ".xlsx", ".xls", ".json"}


def read_power_bi(path: Path) -> tuple[dict[str, pd.DataFrame], list[dict]]:
    if path.suffix == ".pbit":
        raise DataError("A .pbit file is a template without data. Open it in Power BI, load the data and save it as .pbix.")
    if "DataModel" not in _names(path):
        raise DataError("This Power BI file has no data inside: it reads from a model stored elsewhere. "
                        "In Power BI, export the tables to Excel or CSV, or connect to the same database here.")
    from pbixray import PBIXRay
    with PBIXRay(str(path)) as model:
        names = [str(t) for t in model.tables if not re.match(r"(LocalDateTable|DateTableTemplate)_", str(t))]
        frames = {n: model.get_table(n) for n in names[:MAX_IMPORT_TABLES]}
        found = model.dax_measures
    formulas = [{"name": str(r["Name"]), "formula": str(r["Expression"]).strip()} for _, r in found.iterrows()] if len(found) else []
    return {n: f for n, f in frames.items() if len(f.columns)}, formulas[:MAX_FORMULAS]


def read_hyper(path: Path, folder: Path) -> dict[str, Path]:
    """Each table of a Tableau extract, as a Parquet file."""
    from tableauhyperapi import Connection, HyperProcess, Telemetry, escape_string_literal
    out = {}
    with HyperProcess(Telemetry.DO_NOT_SEND_USAGE_DATA_TO_TABLEAU, parameters={"log_config": ""}) as hyper, \
            Connection(hyper.endpoint, str(path)) as con:
        for schema in con.catalog.get_schema_names():
            for table in con.catalog.get_table_names(schema):
                target = folder / f"hyper_{path.stem[:20]}_{len(out)}.parquet"
                con.execute_command(f"COPY (SELECT * FROM {table} LIMIT {MAX_IMPORT_ROWS}) TO "
                                    f"{escape_string_literal(str(target))} WITH (format => 'parquet')")
                name = table.name.unescaped
                # Tableau calls nearly every table "Extract", so the file name says more.
                name = path.stem if name.lower() == "extract" else re.sub(r"(\.csv|\$)?_[0-9A-F]{32}$", "", name)
                out[name if name not in out else f"{name}_{len(out)}"] = target
    return out


def unpack_tableau(path: Path, folder: Path) -> tuple[list[Path], list[dict]]:
    """Data files and calculated fields of a packaged workbook or data source."""
    files, formulas = [], []
    if path.suffix in (".twb", ".tds"):
        raise DataError("This Tableau file only points to its data. In Tableau, save it as a packaged workbook (.twbx) and add that.")
    _names(path)
    with zipfile.ZipFile(path) as z:
        if sum(i.file_size for i in z.infolist()) > MAX_UNPACKED:
            raise DataError("The files packed inside are larger than 2 GB.")
        for info in z.infolist():
            name = Path(info.filename.replace("\\", "/")).name  # never a folder from the file itself
            ext = Path(name).suffix.lower()
            if ext in (".twb", ".tds"):
                formulas += _calculated_fields(z.read(info))
            elif ext in INSIDE:
                home = Path(tempfile.mkdtemp(dir=folder))
                with z.open(info) as src, (home / name).open("wb") as out:
                    shutil.copyfileobj(src, out)
                files.append(home / name)
    if not files:
        raise DataError("No data is packed inside this Tableau file. In Tableau, create an extract, save as .twbx and add that.")
    unique = {(f["name"], f["formula"]): f for f in formulas}
    return files, list(unique.values())[:MAX_FORMULAS]


def _calculated_fields(xml: bytes) -> list[dict]:
    try:
        root = ElementTree.fromstring(xml)
    except ElementTree.ParseError:
        return []
    columns = [(c, c.find("calculation")) for c in root.iter("column")]
    captions = {c.get("name", ""): f"[{c.get('caption')}]" for c, _ in columns if c.get("caption")}
    out = []
    for c, calc in columns:
        if calc is None or calc.get("class") != "tableau" or not calc.get("formula"):
            continue
        formula = re.sub(r"\[[^\]]+\]", lambda m: captions.get(m[0], m[0]), calc.get("formula"))
        out.append({"name": c.get("caption") or c.get("name", "").strip("[]"), "formula": formula.strip()})
    return out


def _names(path: Path) -> list[str]:
    try:
        with zipfile.ZipFile(path) as z:
            return z.namelist()
    except zipfile.BadZipFile:
        raise DataError("This file is damaged or is not the type its name says.") from None
