"""Turns almost any file into clean tables.

A file is read into a draft workspace, so the result can be looked at before it is kept.
Every change made to the data is written down in `notes` and shown to the user. No model is
involved, and the original file is never changed.
"""
from __future__ import annotations

import configparser
import csv
import email
import email.policy
import gzip
import io
import json
import re
import shutil
import statistics
import tarfile
import tempfile
import tomllib
import zipfile
from pathlib import Path

import pandas as pd

from . import public
from .workspace import FILE_TYPES, MAX_IMPORT_TABLES, DataError, Workspace, clean_name, one, quote, sql_path

MAX_PAGES = 200
MAX_SCANS = 40  # pages or pictures read by the text reader in one go
MAX_UNPACKED = 1 << 30
MAX_PACKED_FILES = 200
MAX_TREE_BYTES = 80 << 20  # larger JSON goes straight to the database, unflattened
MAX_TIDY_ROWS = 300_000
PICTURES = {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".tif", ".tiff", ".webp"}
SHEETS = {".xlsx", ".xls", ".xlsm", ".xlsb", ".ods"}
TEXTS = {".txt", ".log", ".md", ".text", ".csv", ".tsv"}
ADVICE = {
    ".doc": "Open it in Word and save it as .docx, then try again.", ".rtf": "Open it in Word and save it as .docx, then try again.",
    ".ppt": "Open it in PowerPoint and save it as .pptx, then try again.", ".msg": "In Outlook, save the message as .eml, then try again.",
    ".numbers": "In Numbers, export it to Excel or CSV, then try again.", ".pages": "In Pages, export it to Word or PDF, then try again.",
    ".heic": "Save the photo as JPG, then try again.", ".7z": "Unpack it first, then add the files.", ".rar": "Unpack it first, then add the files.",
    ".pkl": "Python pickle files can run code when opened, so they are never read. Save the data as CSV or Parquet.",
    ".pickle": "Python pickle files can run code when opened, so they are never read. Save the data as CSV or Parquet.",
}


class Transformer:
    def __init__(self, ws: Workspace):
        self.ws = ws
        self.notes: list[str] = []
        self.warnings: list[str] = []
        self.unpacked = self.files = 0

    def note(self, text: str) -> None:
        if text not in self.notes:
            self.notes.append(text)

    def warn(self, text: str) -> None:
        if text not in self.warnings:
            self.warnings.append(text)

    # ---------------------------------------------------------------- one file
    def add(self, path: Path, name: str, depth: int = 0) -> list[str]:
        """Read one file into tables, clean them, and return their names."""
        kind = detect(path, name)
        before = set(self.ws.tables)
        try:
            self._read(path, name, kind, depth)
        except DataError:
            raise
        except Exception as e:
            first = str(e).strip().splitlines()[0][:200] if str(e).strip() else type(e).__name__
            raise DataError(f"Could not read {name}: {first}") from e
        made = [t for t in self.ws.tables if t not in before]
        if not made:
            raise DataError(f"No data was found in {name}.")
        if kind not in (".zip", ".tar", ".gz", ".eml"):  # their contents are cleaned one by one
            for t in made:
                self._tidy(t)
        self.ws.save()
        return [t for t in made if t in self.ws.tables]

    def _read(self, path: Path, name: str, kind: str, depth: int) -> None:
        stem = Path(name).stem or "file"
        if kind in ADVICE:
            raise DataError(f"{name} can't be read directly. {ADVICE[kind]}")
        if kind in SHEETS:
            with self.ws.writer() as con:
                for t in self.ws._load_excel(con, path, stem):
                    self.ws._register(con, t, name)
            self.note("Read each sheet of the workbook and found its header row")
        elif kind == ".json" and path.stat().st_size <= MAX_TREE_BYTES:
            self._tree(_load_json(path), stem, name)
        elif kind in (".xml", ".toml", ".ini"):
            self._tree({".xml": _load_xml, ".toml": _load_toml, ".ini": _load_ini}[kind](path), stem, name)
        elif kind == ".html":
            self._html(_text(path), stem, name)
        elif kind == ".pdf":
            self._pdf(path, stem, name)
        elif kind in PICTURES:
            self._picture(path, stem, name)
        elif kind == ".docx":
            self._word(path, stem, name)
        elif kind == ".pptx":
            self._slides(path, stem, name)
        elif kind in (".zip", ".tar", ".gz"):
            self._packed(path, name, kind, depth)
        elif kind == ".eml":
            self._mail(path, stem, name, depth)
        elif kind in (".ics", ".vcf"):
            self._cards(_text(path), stem, name, kind)
        elif kind == ".dta":
            self._store(stem, pd.read_stata(path, convert_categoricals=True), name)
            self.note("Read the Stata file, with its value labels")
        elif kind in (".sas7bdat", ".xpt"):
            self._store(stem, pd.read_sas(path, format="sas7bdat" if kind == ".sas7bdat" else "xport", encoding="latin-1"), name)
            self.note("Read the SAS file")
        elif kind in (".txt", ".log", ".md", ".text"):
            self._words(path, stem, name)
        elif kind in FILE_TYPES:
            # add_file goes by the extension, which detect() may have corrected.
            self.ws.add_file(path, name if name.lower().endswith(kind) else name + kind)
            self.note("Read the file and worked out the type of each column")
        else:
            raise DataError(f"{name} holds no data this app can read. Sound, video and program files can't be turned into tables.")

    def _store(self, label: str, frame: pd.DataFrame, source: str) -> str | None:
        frame = frame.dropna(how="all")
        if not len(frame) or not len(frame.columns):
            return None
        if len(self.ws.tables) >= MAX_IMPORT_TABLES:
            self.warn(f"Only the first {MAX_IMPORT_TABLES} tables were kept.")
            return None
        with self.ws.writer() as con:
            name = clean_name(label, self.ws._taken(con))
            self.ws._frame_to_table(con, frame.reset_index(drop=True), name)
            self.ws._register(con, name, source)
        return name

    def _grids(self, grids: list[list[list]], stem: str, name: str, what: str) -> bool:
        frames = [f for g in grids if (f := to_frame(g)) is not None]
        for i, f in enumerate(frames, 1):
            self._store(stem if len(frames) == 1 else f"{stem}_{i}", f, name)
        if frames:
            self.note(f"Found {len(frames)} table{'s' if len(frames) > 1 else ''} in the {what}")
        return bool(frames)

    # ---------------------------------------------------------------- nested data
    def _tree(self, data, stem: str, name: str) -> None:
        tables: dict[str, list[dict]] = {}
        _plant(data, clean_name(stem, set()), tables)
        for label, rows in tables.items():
            self._store(label, pd.DataFrame(rows), name)
        self.note("Flattened the nested data into rows and columns" + (
            f", with {len(tables)} linked tables" if len(tables) > 1 else ""))

    # ---------------------------------------------------------------- web pages, Word, PowerPoint
    def _html(self, html: str, stem: str, name: str) -> None:
        try:
            frames = pd.read_html(io.StringIO(html), flavor="lxml", keep_default_na=False)
        except ValueError:  # pandas' way of saying there are no tables
            frames = []
        grids = []
        for f in frames:
            named = not all(isinstance(c, int) for c in f.columns)
            head = [[" ".join(dict.fromkeys(map(str, c))) if isinstance(c, tuple) else c for c in f.columns]] if named else []
            grids.append(head + f.astype(object).values.tolist())
        if not self._grids(grids, stem, name, "page"):
            from lxml import html as lh
            page = lh.fromstring(html)
            for bad in page.xpath("//script|//style|//noscript"):
                bad.drop_tree()
            self._lines([(None, t) for t in page.text_content().splitlines()], stem, name, "page")

    def _word(self, path: Path, stem: str, name: str) -> None:
        import docx
        doc = docx.Document(str(path))
        if not self._grids([[[c.text for c in r.cells] for r in t.rows] for t in doc.tables], stem, name, "document"):
            self._lines([(None, p.text) for p in doc.paragraphs], stem, name, "document")

    def _slides(self, path: Path, stem: str, name: str) -> None:
        import pptx
        grids, lines, charts = [], [], 0
        for n, slide in enumerate(pptx.Presentation(str(path)).slides, 1):
            for shape in slide.shapes:
                if shape.has_table:
                    grids.append([[c.text for c in r.cells] for r in shape.table.rows])
                elif shape.has_chart:
                    plot = shape.chart.plots[0]
                    series = list(plot.series)
                    grids.append([["category", *(s.name or f"series {i}" for i, s in enumerate(series, 1))],
                                  *([c, *v] for c, *v in zip(map(str, plot.categories), *(s.values for s in series)))])
                    charts += 1
                elif shape.has_text_frame:
                    lines += [(n, t) for t in shape.text_frame.text.splitlines()]
        if self._grids(grids, stem, name, "slides"):
            if charts:
                self.note(f"Took the numbers behind {charts} chart{'s' if charts > 1 else ''}")
        else:
            self._lines(lines, stem, name, "slides", "slide")

    def _lines(self, lines: list[tuple], stem: str, name: str, what: str, unit: str = "page") -> None:
        """The last resort: no table, so one row per line of text."""
        rows = [(p, t.strip()) for p, t in lines if t.strip()]
        if not rows:
            return
        frame = pd.DataFrame(rows, columns=[unit, "text"])
        frame.insert(0, "line", range(1, len(frame) + 1))
        self._store(stem, frame.dropna(axis=1, how="all"), name)
        self.warn(f"There is no table in this {what}, so each line of text became a row.")

    # ---------------------------------------------------------------- PDF and pictures
    def _pdf(self, path: Path, stem: str, name: str) -> None:
        import pypdfium2 as pdfium
        try:
            pdf = pdfium.PdfDocument(path)
        except pdfium.PdfiumError as e:
            if "password" in str(e).lower():
                raise DataError(f"{name} is protected with a password. Save a copy without it, then try again.") from None
            raise DataError(f"{name} is not a readable PDF.") from None
        try:
            pages, scans = [], []
            for i in range(min(len(pdf), MAX_PAGES)):
                page = pdf[i]
                pages.append(_pdf_words(page))
                if not pages[-1]:
                    scans.append(i)
                page.close()
            if len(pdf) > MAX_PAGES:
                self.warn(f"Only the first {MAX_PAGES} of {len(pdf)} pages were read.")
            if scans:
                from .ocr import read_pictures
                if len(scans) > MAX_SCANS:
                    self.warn(f"Only the first {MAX_SCANS} of {len(scans)} scanned pages were read.")
                # One at a time in memory would be slower; forty small pages are fine.
                images = [pdf[i].render(scale=2.5).to_pil() for i in scans[:MAX_SCANS]]
                found, doubts = read_pictures(images)
                for i, words in zip(scans, found):
                    pages[i] = words
                if any(found):
                    self._scanned(doubts)
        finally:
            pdf.close()
        lines = [[_cells(r) for r in _rows(words)] for words in pages]
        if not self._grids(_join_pages([find_tables(words) for words in pages]), stem, name, "PDF"):
            self._lines([(n, " ".join(c[4] for c in row)) for n, page in enumerate(lines, 1) for row in page], stem, name, "PDF")

    def _scanned(self, doubts: list[str]) -> None:
        self.note("Read the text in the picture on this computer")
        self.warn("These values were read from a picture. Check important figures against the original.")
        if doubts:
            self.warn(f"{len(doubts)} number{'s were' if len(doubts) > 1 else ' was'} hard to read, so check {'them' if len(doubts) > 1 else 'it'} first: "
                      f"{', '.join(doubts[:8])}{'…' if len(doubts) > 8 else ''}")

    def _picture(self, path: Path, stem: str, name: str) -> None:
        from PIL import Image, ImageOps
        from .ocr import read_pictures
        with Image.open(path) as im:
            kind, taken = im.format, im.getexif()
            image = ImageOps.exif_transpose(im).convert("RGB")
        pages, doubts = read_pictures([image])
        words = pages[0]
        if words:
            self._scanned(doubts)
            if not self._grids(find_tables(words), stem, name, "picture"):
                self._lines([(None, " ".join(c[4] for c in _cells(r))) for r in _rows(words)], stem, name, "picture")
            return
        facts = {"file": name, "format": kind, "width": image.width, "height": image.height,
                 "taken": taken.get(306), "camera": taken.get(272)}
        self._store(stem, pd.DataFrame([{k: v for k, v in facts.items() if v}]), name)
        self.warn("There is no text in this picture, so only its details were saved.")

    # ---------------------------------------------------------------- packed files, mail, cards
    def _packed(self, path: Path, name: str, kind: str, depth: int) -> None:
        if depth >= 2:
            raise DataError(f"{name} is packed too many times.")
        skipped, read = [], 0
        with tempfile.TemporaryDirectory(dir=self.ws.folder, ignore_cleanup_errors=True) as tmp:
            for i, (inner, stream) in enumerate(_unpack(path, name, kind)):
                self.files += 1
                if self.files > MAX_PACKED_FILES:
                    self.warn(f"Only the first {MAX_PACKED_FILES} packed files were read.")
                    break
                # The packed name is never used as a path.
                target = Path(tmp) / f"{i}{re.sub(r'[^.a-z0-9]', '', Path(inner).suffix.lower())[:12]}"
                with stream, target.open("wb") as out:
                    while chunk := stream.read(1 << 20):
                        self.unpacked += len(chunk)
                        if self.unpacked > (public.MAX_UNPACKED if public.on() else MAX_UNPACKED):
                            raise DataError(f"{name} unpacks to more than 1 GB.")
                        out.write(chunk)
                try:
                    self.add(target, inner, depth + 1)
                    read += 1
                except DataError:
                    skipped.append(inner)
                target.unlink(missing_ok=True)
        if read:
            self.note(f"Unpacked {read} file{'s' if read > 1 else ''}")
        if skipped:
            self.warn(f"Skipped {len(skipped)} without readable data: {', '.join(skipped[:4])}{'…' if len(skipped) > 4 else ''}")

    def _mail(self, path: Path, stem: str, name: str, depth: int) -> None:
        msg = email.message_from_bytes(path.read_bytes(), policy=email.policy.default)
        body = msg.get_body(preferencelist=("plain", "html"))
        text = body.get_content() if body else ""
        html = msg.get_body(preferencelist=("html",))
        if body is not None and body is html:
            text = re.sub(r"<[^>]+>", " ", text)
        self._store(stem, pd.DataFrame([{"date": str(msg["date"].datetime) if msg["date"] and msg["date"].datetime else None, "from": str(msg["from"] or ""),
                                         "to": str(msg["to"] or ""), "subject": str(msg["subject"] or ""), "text": re.sub(r"\s+", " ", text).strip()}]), name)
        if html is not None and "<table" in html.get_content().lower():
            try:
                frames = pd.read_html(io.StringIO(html.get_content()), flavor="lxml")
                self._grids([[list(f.columns), *f.astype(object).values.tolist()] for f in frames if min(f.shape) > 1], stem + "_table", name, "message")
            except ValueError:
                pass
        self.note("Read the message")
        with tempfile.TemporaryDirectory(dir=self.ws.folder, ignore_cleanup_errors=True) as tmp:
            for i, part in enumerate(msg.iter_attachments()):
                inner, data = part.get_filename() or f"attachment_{i + 1}", part.get_payload(decode=True)
                if not data or depth >= 2:
                    continue
                target = Path(tmp) / str(i)
                target.write_bytes(data)
                try:
                    self.add(target, Path(inner.replace("\\", "/")).name, depth + 1)
                    self.note("Read the attachments")
                except DataError:
                    self.warn(f"The attachment {inner} has no readable data.")

    def _cards(self, text: str, stem: str, name: str, kind: str) -> None:
        text = re.sub(r"\r?\n[ \t]", "", text)  # long values are folded over several lines
        block = "VEVENT" if kind == ".ics" else "VCARD"
        keep = ({"SUMMARY": "title", "DTSTART": "starts", "DTEND": "ends", "LOCATION": "place", "DESCRIPTION": "details", "STATUS": "status", "ORGANIZER": "organizer"}
                if kind == ".ics" else {"FN": "name", "ORG": "company", "TITLE": "job", "EMAIL": "email", "TEL": "phone", "ADR": "address", "BDAY": "birthday"})
        rows = []
        for body in re.findall(rf"BEGIN:{block}\s(.*?)END:{block}", text, re.S):
            row = dict.fromkeys(keep.values())
            for line in body.splitlines():
                head, _, value = line.partition(":")
                key = keep.get(head.split(";")[0].split(".")[-1].upper())
                value = re.sub(r"\\n", " ", value, flags=re.I).replace("\\,", ",").replace("\\;", ";").strip()
                if not key or not value:
                    continue
                if key in ("starts", "ends") and (m := re.fullmatch(r"(\d{4})(\d\d)(\d\d)(?:T(\d\d)(\d\d)(\d\d)Z?)?", value)):
                    value = "-".join(m.groups()[:3]) + (f" {':'.join(m.groups()[3:])}" if m[4] else "")
                if key in ("address", "company"):
                    value = ", ".join(p.strip() for p in value.split(";") if p.strip())
                row[key] = f"{row[key]}, {value}" if row[key] else value.removeprefix("mailto:").removeprefix("MAILTO:")
            rows.append(row)
        self._store(stem, pd.DataFrame(rows).dropna(axis=1, how="all") if rows else pd.DataFrame(), name)
        self.note("Made one row per " + ("calendar event" if kind == ".ics" else "contact"))

    # ---------------------------------------------------------------- plain text
    def _words(self, path: Path, stem: str, name: str) -> None:
        text = _text(path)
        lines = [l.rstrip() for l in text.splitlines()]
        full = [l for l in lines if l.strip()]
        if not full:
            return
        # Tables written in Markdown
        grids, run = [], []
        for l in [*lines, ""]:
            if re.match(r"\s*\|.*\|\s*$", l):
                run.append([c.strip() for c in re.split(r"(?<!\\)\|", l.strip()[1:-1])])
            elif run:
                grids.append([r for r in run if not all(re.fullmatch(r":?-+:?", c) for c in r)])
                run = []
        if self._grids([g for g in grids if len(g) > 1], stem, name, "text"):
            return
        sample = full[:2000]
        for sep in "\t;|,":
            counts = [next(csv.reader([l], delimiter=sep), []) for l in sample]
            wide = statistics.mode(len(c) for c in counts)
            if wide > 1 and len(sample) > 1 and sum(len(c) == wide for c in counts) >= 0.9 * len(sample):
                self.ws.add_file(path, stem + ".csv")
                self.note("Split the text into columns at each " + {"\t": "tab", ";": "semicolon", "|": "bar", ",": "comma"}[sep])
                return
        split = [re.split(r"\s{2,}|\t+", l.strip()) for l in full]
        wide = statistics.mode(len(s) for s in split[:2000])
        if wide > 1 and len(full) > 2 and sum(len(s) == wide for s in split) >= 0.9 * len(full):
            self._grids([[s for s in split if len(s) == wide]], stem, name, "text")
            if missed := sum(len(s) != wide for s in split):
                self.warn(f"{missed} line{'s' if missed > 1 else ''} did not fit the columns and {'were' if missed > 1 else 'was'} left out.")
            return
        for pattern, note in LOGS:
            hits = [m for l in full if (m := pattern.match(l))]
            if len(hits) >= 0.6 * len(full) and len(hits) > 1:
                rows: list[dict] = []
                for l in full:  # a line without a time belongs to the entry above it, as in error traces
                    if m := pattern.match(l):
                        rows.append(m.groupdict())
                    elif rows and "message" in rows[-1]:
                        rows[-1]["message"] += "\n" + l
                frame = pd.DataFrame(rows).replace("-", None)
                if "clock" in frame:
                    frame["time"] = pd.to_datetime(frame.pop("clock"), format="%d/%b/%Y:%H:%M:%S %z", errors="coerce", utc=True).dt.tz_localize(None)
                self._store(stem, frame.dropna(axis=1, how="all"), name)
                self.note(note)
                return
        records, row = [], {}
        pairs = [re.match(r"\s*([^:=\n]{1,40}?)\s*[:=]\s+(.*)$", l) for l in lines]
        if sum(p is not None for p in pairs) >= 0.8 * len(full) and len(full) > 1:
            for l, p in zip(lines, pairs):
                if (not l.strip() or (p and p[1] in row)) and row:
                    records.append(row)
                    row = {}
                if p:
                    row[p[1]] = p[2]
            self._store(stem, pd.DataFrame([*records, row] if row else records), name)
            self.note("Turned the “name: value” lines into columns")
            return
        self._lines([(None, l) for l in full], stem, name, "text")

    # ---------------------------------------------------------------- cleaning
    def _tidy(self, table: str) -> None:
        t, info = quote(table), self.ws.tables[table]
        with self.ws.writer() as con:
            columns = [(c, k) for c, k, *_ in con.execute(f"DESCRIBE {t}").fetchall()]
            empty = [c for c, _ in columns if not one(con, f"SELECT count({quote(c)}) FROM {t}")[0]]
            if empty and len(empty) < len(columns):
                for c in empty:
                    con.execute(f"ALTER TABLE {t} DROP COLUMN {quote(c)}")
                self.note(f"Removed {len(empty)} empty column{'s' if len(empty) > 1 else ''}")
                columns = [c for c in columns if c[0] not in empty]
            rows = one(con, f"SELECT count(*) FROM {t}")[0]
            texts = [c for c, k in columns if k == "VARCHAR"]
            if texts and rows <= MAX_TIDY_ROWS:
                data = con.execute(f"SELECT {', '.join(map(quote, texts))} FROM {t}").fetchall()
                new, names = {}, {}
                for i, c in enumerate(texts):
                    values, note, name = tidy_column(c, [r[i] for r in data])
                    if values is not None:
                        new[f"c{i}"] = values
                        names[c] = (f"c{i}", name)
                    if note:
                        self.note(note)
                if new:
                    con.register("_new", pd.DataFrame(new))
                    picks, used = [], {c.lower() for c, _ in columns}
                    for c, _ in columns:
                        alias, name = names.get(c, (None, c))
                        if name != c and name.lower() in used:
                            name = c
                        picks.append(f"{'n.' + alias if alias else 't.' + quote(c)} AS {quote(name)}")
                    con.execute(f"CREATE TABLE _tidy AS SELECT {', '.join(picks)} FROM {t} t POSITIONAL JOIN _new n")
                    con.unregister("_new")
                    con.execute(f"DROP TABLE {t}")
                    con.execute(f"ALTER TABLE _tidy RENAME TO {t}")
            self._totals(con, table)
            names = [c for c, *_ in con.execute(f"DESCRIBE {t}").fetchall()]
            blank = " AND ".join(f"{quote(c)} IS NULL" for c in names)
            if n := one(con, f"SELECT count(*) FROM {t} WHERE {blank}")[0]:
                con.execute(f"DELETE FROM {t} WHERE {blank}")
                self.note(f"Removed {n} empty row{'s' if n > 1 else ''}")
            total, different = one(con, f"SELECT count(*), (SELECT count(*) FROM (SELECT DISTINCT * FROM {t})) FROM {t}")
            if total > different and len(names) > 1:
                n = total - different
                self.warn(f"{table} has {n} exact repeat{'s' if n > 1 else ''} of other rows. They were kept, because repeats can be real.")
            self.ws._register(con, table, info["source"], partial=info.get("partial", False))

    def _totals(self, con, table: str) -> None:
        """A 'Total' row at the bottom would count everything twice."""
        t = quote(table)
        columns = [(c, k) for c, k, *_ in con.execute(f"DESCRIBE {t}").fetchall()]
        texts = [c for c, k in columns if k == "VARCHAR"]
        numbers = [c for c, k in columns if re.match(r"DOUBLE|BIGINT|INTEGER|DECIMAL|HUGEINT|FLOAT", k)]
        size = one(con, f"SELECT count(*) FROM {t}")[0]
        if not texts or not numbers or not 3 <= size <= 100_000:
            return
        rid, *last = con.execute(f"SELECT rowid, {', '.join(map(quote, texts + numbers))} FROM {t} ORDER BY rowid DESC LIMIT 1").fetchone()
        word = next((v for v in last[:len(texts)] if v), "")
        if not re.fullmatch(r"(grand |sub ?|overall )?totals?:?|totale:?|sum:?", word.strip(), re.I):
            return
        sums = one(con, f"SELECT {', '.join(f'sum({quote(c)})' for c in numbers)} FROM {t} WHERE rowid <> {rid}")
        if any(v is not None and s is not None and v and abs(float(v) - float(s)) <= max(0.02 * size ** 0.5, abs(float(s)) * 1e-6)
               for v, s in zip(last[len(texts):], sums)):
            con.execute(f"DELETE FROM {t} WHERE rowid = {rid}")
            self.note("Removed the total row at the bottom, so sums are not counted twice")
        else:
            self.warn(f"The last row of {table} is called “{word}” but does not match the sum of the rows. It was kept.")


# -------------------------------------------------------------------- what kind of file is it?
def detect(path: Path, name: str) -> str:
    """The real type of a file. The contents win over a missing or wrong extension."""
    ext = Path(name).suffix.lower()
    ext = {".htm": ".html", ".xhtml": ".html", ".geojson": ".json", ".jsonl": ".json", ".ndjson": ".json", ".ipynb": ".json", ".rss": ".xml", ".atom": ".xml",
           ".gpx": ".xml", ".kml": ".xml", ".svg": ".xml", ".cfg": ".ini", ".tgz": ".tar", ".markdown": ".md", ".pickle": ".pkl", ".vcard": ".vcf"}.get(ext, ext)
    with path.open("rb") as f:
        head = f.read(4096)
    if name.lower().endswith((".tar.gz", ".tar.bz2", ".tar.xz")):
        return ".tar"
    for magic, kind in ((b"%PDF", ".pdf"), (b"\x89PNG", ".png"), (b"\xff\xd8\xff", ".jpg"), (b"GIF8", ".gif"), (b"PAR1", ".parquet"),
                        (b"SQLite format 3", ".sqlite"), (b"\x1f\x8b", ".gz"), (b"7z\xbc\xaf", ".7z"), (b"Rar!", ".rar"), (b"{\\rtf", ".rtf")):
        if head.startswith(magic):
            return ".tar" if kind == ".gz" and ext == ".tar" else kind
    if head[8:12] == b"DUCK":
        return ".duckdb"
    known = FILE_TYPES | SHEETS | PICTURES | TEXTS | set(ADVICE) | {
        ".json", ".xml", ".toml", ".ini", ".html", ".docx", ".pptx", ".zip", ".tar", ".eml", ".ics", ".vcf", ".dta", ".sas7bdat", ".xpt"}
    if head.startswith(b"PK\x03\x04"):
        if ext in {".pbix", ".pbit", ".twbx", ".tdsx"}:
            return ext
        with zipfile.ZipFile(path) as z:
            inside = set(z.namelist())
            for sign, kind in (("word/document.xml", ".docx"), ("ppt/presentation.xml", ".pptx"), ("xl/workbook.xml", ".xlsx"), ("xl/workbook.bin", ".xlsb")):
                if sign in inside:
                    return kind
            if "mimetype" in inside and b"spreadsheet" in z.read("mimetype")[:200]:
                return ".ods"
        return ".zip"
    if ext in known and ext not in {".pdf", ".docx", ".pptx", ".zip", ".xlsx", ".xlsm", ".xlsb", ".ods", ".parquet"}:
        return ext
    if b"\0" in head and not head.startswith((b"\xff\xfe", b"\xfe\xff")):
        return "binary"
    text = head.decode("utf-8", "replace").lstrip("\ufeff \r\n\t")
    if re.match(r"<!doctype html|<html", text, re.I):
        return ".html"
    if text.startswith("<?xml") or re.match(r"<[A-Za-z][\w:.-]*[\s>]", text):
        return ".xml"
    if text[:1] in "{[" and text[:1]:
        return ".json"
    if text.startswith("BEGIN:VCALENDAR"):
        return ".ics"
    if text.startswith("BEGIN:VCARD"):
        return ".vcf"
    return ".txt"


def _text(path: Path) -> str:
    raw = path.read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp1252", "replace")


LOGS = [
    (re.compile(r'(?P<address>\S+) \S+ (?P<user>\S+) \[(?P<clock>[^\]]+)\] "(?P<method>[A-Z]+) (?P<path>\S+)[^"]*" (?P<status>\d{3}) (?P<bytes>\d+|-)'
                r'(?: "(?P<referrer>[^"]*)" "(?P<browser>[^"]*)")?'), "Split the web server log into columns"),
    (re.compile(r"\[?(?P<time>\d{4}-\d\d-\d\d[T ]\d\d:\d\d:\d\d)(?:[.,]\d+)?(?:Z|[+-]\d\d:?\d\d)?\]?[\s|:-]*"
                r"(?:\[?(?P<level>TRACE|DEBUG|INFO|NOTICE|WARN(?:ING)?|ERROR|CRITICAL|FATAL)\]?[\s|:-]*)?(?P<message>.*)"),
     "Split each log line into time, level and message"),
]


# -------------------------------------------------------------------- nested data to rows
def _load_json(path: Path):
    text = _text(path)
    try:
        return json.loads(text)
    except ValueError:
        try:
            return [json.loads(l) for l in text.splitlines() if l.strip()]
        except ValueError:
            raise DataError("This JSON file is damaged or incomplete.") from None


def _load_toml(path: Path):
    return tomllib.loads(_text(path))


def _load_ini(path: Path):
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    try:
        parser.read_string(_text(path))
    except configparser.Error:
        raise DataError("This settings file could not be read.") from None
    return [{"section": s, "setting": k, "value": v} for s in parser.sections() for k, v in parser[s].items()]


def _load_xml(path: Path):
    from lxml import etree
    # Entities and network access stay off: an XML file must not be able to read other files.
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False, recover=True, remove_comments=True, remove_pis=True)
    root = etree.fromstring(path.read_bytes(), parser)
    if root is None:
        raise DataError("This XML file is damaged or empty.")
    tag = lambda e: etree.QName(e).localname if isinstance(e.tag, str) else ""
    many = set()  # a tag that repeats anywhere is always a list, so every record gets the same shape
    for e in root.iter():
        seen: set[str] = set()
        for c in e:
            many.add((tag(e), tag(c))) if tag(c) in seen else seen.add(tag(c))

    def turn(e, depth=0):
        text = (e.text or "").strip()
        if (not len(e) and not e.attrib) or depth > 40:
            return text or None
        out = {etree.QName(k).localname: v for k, v in e.attrib.items()}
        for c in e:
            if not (key := tag(c)):
                continue
            value = turn(c, depth + 1)
            if (tag(e), key) in many:
                if not isinstance(out.get(key), list):
                    out[key] = []
                out[key].append(value)
            else:
                out[key if key not in out else key + "_2"] = value
        if text:
            out["text"] = text
        return out
    return turn(root)


def _plant(data, name: str, tables: dict, link: dict | None = None) -> None:
    """Put `data` into tables. Lists inside a record become their own table, linked by row number."""
    if isinstance(data, dict):
        values = list(data.values())
        if values and all(isinstance(v, list) and not any(isinstance(x, (dict, list)) for x in v) for v in values) \
                and len(values) > 1 and len({len(v) for v in values}) == 1:
            data = [dict(zip(data, row)) for row in zip(*values)]  # stored by column
        elif len(values) > 1 and all(isinstance(v, dict) for v in values) and len({frozenset(v) for v in values}) == 1:
            data = [{"key": k, **v} for k, v in data.items()]  # records under their own names
        else:
            data = [data]
    if not isinstance(data, list):
        data = [{"value": data}]
    if data and all(isinstance(r, list) for r in data):  # rows as plain lists
        frame = to_frame(data)
        if frame is not None:
            tables.setdefault(name, []).extend(frame.to_dict("records"))
        return
    rows = tables.setdefault(name, [])
    for item in data:
        row = dict(link or {})
        n = len(rows) + 1
        rows.append(row)
        _record(item if isinstance(item, dict) else {"value": item}, "", row, name, n, tables)
    # A wrapper such as {"data": [...]} leaves nothing of its own behind.
    if not any(set(r) - set(link or {}) for r in rows):
        del tables[name]
        for rows in tables.values():
            for r in rows:
                r.pop(f"{name}_row", None)
    elif any(f"{name}_row" in r for t in tables.values() for r in t):
        tables[name] = [{f"{name}_row": i, **r} for i, r in enumerate(rows, 1)]


def _record(item: dict, prefix: str, row: dict, name: str, n: int, tables: dict) -> None:
    for k, v in item.items():
        key = f"{prefix}{k}"
        if isinstance(v, dict):
            _record(v, key + "_", row, name, n, tables)
        elif isinstance(v, list) and any(isinstance(x, dict) for x in v):
            _plant(v, clean_name(key, set()) if clean_name(key, set()) != name else key + "_2", tables, {f"{name}_row": n})
        elif isinstance(v, list):
            row[key] = ", ".join(json.dumps(x) if isinstance(x, list) else str(x) for x in v if x is not None) or None
        else:
            row[key] = v


# -------------------------------------------------------------------- packed files
def _unpack(path: Path, name: str, kind: str):
    if kind == ".zip":
        with zipfile.ZipFile(path) as z:
            for i in z.infolist():
                base = Path(i.filename).name
                if i.is_dir() or base.startswith(".") or "__MACOSX" in i.filename:
                    continue
                if i.flag_bits & 1:
                    raise DataError(f"{name} is protected with a password. Unpack it first, then add the files.")
                yield base, z.open(i)
    elif kind == ".tar":
        with tarfile.open(path) as t:
            for m in t:
                if m.isfile() and not Path(m.name).name.startswith("."):
                    yield Path(m.name).name, t.extractfile(m)
    else:
        yield Path(name).stem if name.lower().endswith(".gz") else name, gzip.open(path)


# -------------------------------------------------------------------- finding tables on a page
def _pdf_words(page) -> list[tuple]:
    """Words with their place on the page, top down."""
    text = page.get_textpage()
    height, words, now = page.get_height(), [], None
    for i in range(text.count_chars()):
        c = text.get_text_range(i, 1)
        if not c.strip():
            now = None
            continue
        l, b, r, t = text.get_charbox(i, loose=True)
        top, bottom = height - t, height - b
        size = max(bottom - top, 1)
        if now and -0.5 * size < l - now[2] < 0.18 * size and abs(top - now[1]) < 0.5 * size:
            now[2], now[3], now[4] = max(now[2], r), max(now[3], bottom), now[4] + c
        else:
            now = [l, top, r, bottom, c]
            words.append(now)
    text.close()
    return [tuple(w) for w in words]


def _rows(words: list[tuple]) -> list[list[tuple]]:
    rows: list[list[tuple]] = []
    for w in sorted(words, key=lambda w: (w[1] + w[3]) / 2):
        middle = (w[1] + w[3]) / 2
        if rows:
            ref = rows[-1]
            centre = statistics.fmean((x[1] + x[3]) / 2 for x in ref)
            if abs(middle - centre) < 0.5 * statistics.median(x[3] - x[1] for x in [*ref, w]):
                ref.append(w)
                continue
        rows.append([w])
    return [sorted(r) for r in rows]


def _cells(row: list[tuple]) -> list[tuple]:
    """Join words that are only a space apart."""
    size = statistics.median(w[3] - w[1] for w in row)
    out = [row[0]]
    for w in row[1:]:
        a = out[-1]
        if w[0] - a[2] < 0.75 * size:
            out[-1] = (a[0], min(a[1], w[1]), max(a[2], w[2]), max(a[3], w[3]), f"{a[4]} {w[4]}")
        else:
            out.append(w)
    return out


def find_tables(words: list[tuple]) -> list[list[list]]:
    """Rows of cells that line up, from words and where they stand."""
    if not words:
        return []
    rows = [_cells(r) for r in _rows(words)]
    size = statistics.median(w[3] - w[1] for w in words)
    runs, run = [], []
    for row in rows:
        gap = row[0][1] - run[-1][0][3] if run else 0
        usual = run[-1][0][1] - run[-2][0][3] if len(run) > 1 else gap
        if run and (gap > 2.5 * size or (len(row) == 1 and gap > max(0.9 * size, 1.5 * usual))):
            runs.append(run)
            run = []
        if len(row) > 1 or run:
            run.append(row)
    grids = []
    for run in [*runs, run]:
        run = _unwrap(run, size)
        while run and len(run[-1]) == 1:
            run = run[:-1]
        wide = [r for r in run if len(r) > 1]
        if len(wide) < 3 or statistics.median(len(c[4]) for r in wide for c in r) > 40:
            continue
        most = statistics.mode(len(r) for r in wide)
        columns: list[list[float]] = []
        for l, r in sorted((c[0], c[2]) for row in wide if len(row) == most for c in row):
            if columns and l < columns[-1][1]:
                columns[-1][1] = max(columns[-1][1], r)
            else:
                columns.append([l, r])
        if len(columns) < 2:
            continue
        grid: list[list] = []
        for row in run:
            line: list = [None] * len(columns)
            for c in row:
                at = max(range(len(columns)), key=lambda i: min(c[2], columns[i][1]) - max(c[0], columns[i][0]))
                line[at] = f"{line[at]} {c[4]}" if line[at] else c[4]
            alone = [i for i, v in enumerate(line) if v]
            if len(row) == 1 and alone[0] and grid:  # the second line of a long cell
                grid[-1][alone[0]] = f"{grid[-1][alone[0]] or ''} {line[alone[0]]}".strip()
            else:
                grid.append(line)
        grids.append(grid)
    return grids


def _unwrap(run: list[list[tuple]], size: float) -> list[list[tuple]]:
    """Put the lines of a wrapped cell back into one row, when rows stand clearly further apart than lines."""
    space = lambda a, b: min(c[1] for c in b) - max(c[3] for c in a)
    gaps = [space(a, b) for a, b in zip(run, run[1:])]
    whole = [g for g, a, b in zip(gaps, run, run[1:]) if len(a) > 1 and len(b) > 1]
    usual = statistics.median(whole or gaps or [0])
    if usual < 0.5 * size:
        return run
    out = [list(run[0])]
    for g, row in zip(gaps, run[1:]):
        if g >= 0.5 * usual:
            out.append(list(row))
            continue
        for c in row:  # the same cell when they share a stretch of the page
            for i, a in enumerate(out[-1]):
                if min(a[2], c[2]) > max(a[0], c[0]):
                    out[-1][i] = (min(a[0], c[0]), a[1], max(a[2], c[2]), max(a[3], c[3]), f"{a[4]} {c[4]}")
                    break
            else:
                out[-1].append(c)
        out[-1].sort()
    return out


def _join_pages(pages: list[list[list[list]]]) -> list[list[list]]:
    """A long table carries on over the next page, often with its header repeated."""
    out: list = []
    for grids in pages:
        for i, g in enumerate(grids):
            if i == 0 and out and len(out[-1][0]) == len(g[0]):
                if g[0] == out[-1][0]:
                    out[-1] += g[1:]
                    continue
                if any(_number(v) for v in g[0]) and not any(_number(v) for v in out[-1][0]):
                    out[-1] += g
                    continue
            out.append(g)
    return out


NUMBER = re.compile(r"[-+(]?\s*[$€£¥₹]?\s*-?(?:\d[\d.,'\u00a0\u202f ]*|\.\d+)\s*[$€£¥₹%]?\)?")


def _number(v) -> bool:
    return isinstance(v, (int, float)) or bool(isinstance(v, str) and NUMBER.fullmatch(v.strip()))


def to_frame(grid: list[list]) -> pd.DataFrame | None:
    """Rows of cells to a table. The first full row without numbers is the header."""
    clean = lambda v: (re.sub(r"\s+", " ", v).strip() or None) if isinstance(v, str) else None if v is None or v != v else v
    grid = [[clean(v) for v in row] for row in grid]
    width = max(map(len, grid), default=0)
    grid = [row + [None] * (width - len(row)) for row in grid if any(v is not None for v in row)]
    keep = [i for i in range(width) if any(r[i] is not None for r in grid)]
    grid = [[r[i] for i in keep] for r in grid]
    if not grid or not keep:
        return None
    filled = lambda r: sum(v is not None for v in r)
    while len(grid) > 2 and filled(grid[0]) == 1 and len(keep) > 2:  # a title above the table
        grid = grid[1:]
    years = all(re.fullmatch(r"(19|20)\d\d", str(v)) for v in grid[0][1:] if v is not None) and len(keep) > 2
    if len(grid) > 1 and filled(grid[0]) >= len(keep) / 2 and (years or not any(_number(v) for v in grid[0])):
        head, body = [str(v) if v is not None else f"column_{i + 1}" for i, v in enumerate(grid[0])], grid[1:]
    else:
        head, body = [f"column_{i + 1}" for i in range(len(keep))], grid
    unique: list[str] = []
    for h in head:
        n, base = 2, h
        while h.lower() in map(str.lower, unique):
            h, n = f"{base}_{n}", n + 1
        unique.append(h)
    return pd.DataFrame(body, columns=unique, dtype=object)


# -------------------------------------------------------------------- cleaning one column
BLANK = {"", "n/a", "#n/a", "null", "nan", "-", "–", "—", "--"}
DATES = [(re.compile(r"\d{4}-\d\d?-\d\d?([T ]\d\d?:\d\d(:\d\d(\.\d+)?)?)?"), "ISO8601"), (re.compile(r"\d{4}/\d\d?/\d\d?"), "%Y/%m/%d"),
         (re.compile(r"\d\d?\.\d\d?\.\d{4}"), "%d.%m.%Y"),
         (re.compile(r"\d\d? [A-Za-z]{3} \d{4}"), "%d %b %Y"), (re.compile(r"\d\d? [A-Za-z]{4,9} \d{4}"), "%d %B %Y"),
         (re.compile(r"\d\d?-[A-Za-z]{3}-\d{4}"), "%d-%b-%Y"), (re.compile(r"[A-Za-z]{3} \d\d?, \d{4}"), "%b %d, %Y"),
         (re.compile(r"[A-Za-z]{4,9} \d\d?, \d{4}"), "%B %d, %Y")]
SLASHES = re.compile(r"(\d\d?)[/-](\d\d?)[/-](\d{4})")


def tidy_column(name: str, values: list) -> tuple[list | None, str, str]:
    """(new values or None, what was done, new column name)"""
    old = values
    values = [None if v is None else re.sub(r"[ \t\u00a0]+", " ", v).strip() for v in values]
    values = [None if v is None or v.lower() in BLANK else v for v in values]
    full = [v for v in values if v is not None]
    changed = values if values != old else None
    if not full:
        return changed, "", name
    if (done := _as_numbers(values, full)) is not None:
        numbers, sign = done
        if sign == "%":
            return numbers, f"Turned the percentages in {name} into numbers", name if "%" in name else f"{name} (%)"
        return numbers, f"Turned {name} into numbers{f' (values were in {sign})' if sign else ''}", name
    for pattern, fmt in DATES:
        if all(pattern.fullmatch(v) for v in full):
            dates = pd.to_datetime(pd.Series(values, dtype=object), format=fmt, errors="coerce")
            if dates.notna().sum() == len(full):
                return dates.tolist(), f"Turned {name} into dates", name
    parts = [SLASHES.fullmatch(v) for v in full]
    if all(parts):
        first, second = max(int(p[1]) for p in parts), max(int(p[2]) for p in parts)
        if (first > 12) != (second > 12):
            clean = pd.Series([None if v is None else v.replace("-", "/") for v in values], dtype=object)
            dates = pd.to_datetime(clean, format="%d/%m/%Y" if first > 12 else "%m/%d/%Y", errors="coerce")
            if dates.notna().sum() == len(full):
                return dates.tolist(), f"Turned {name} into dates ({'day' if first > 12 else 'month'} first)", name
        elif first <= 12:
            return changed, f"Left {name} as text: its dates could be day first or month first", name
    return changed, "", name


def _as_numbers(values: list, full: list) -> tuple[list, str] | None:
    if not all(NUMBER.fullmatch(v) for v in full):
        return None
    signs = {s for v in full for s in re.findall(r"[$€£¥₹%]", v)}
    if len(signs) > 1:
        return None
    bare = [re.sub(r"[$€£¥₹%()+\s'\u202f-]", "", v) for v in full]
    # Codes such as 00123 and very long numbers lose digits as numbers; "12 34" is no number at all.
    if any(re.match(r"0\d", b) or len(re.sub(r"\D", "", b)) > 15 for b in bare):
        return None
    if any(re.search(r"\d [\d]", v) and not re.fullmatch(r"\D*\d{1,3}( \d{3})+([.,]\d+)?\D*", v) for v in full):
        return None
    comma = any(re.fullmatch(r"\d+,(\d{1,2}|\d{4,})", b) or re.fullmatch(r"\d{1,3}(\.\d{3})+,\d+", b) or re.fullmatch(r"\d{1,3}(\.\d{3}){2,}", b) for b in bare)
    if comma and signs - {"%"} and any(re.search(r",\d{3,}$", b) for b in bare):
        return None  # "$2,49900" is a misread amount, not 2.499
    shape = r"(\d{1,3}(\.\d{3})+|\d+)(,\d+)?" if comma else r"(\d{1,3}(,\d{3})+|\d+)?(\.\d+)?"
    if not all(b and re.fullmatch(shape, b) for b in bare):
        return None
    out = []
    for v in values:
        if v is None:
            out.append(None)
            continue
        b = re.sub(r"[$€£¥₹%()+\s'\u202f-]", "", v)
        b = b.replace(".", "").replace(",", ".") if comma else b.replace(",", "")
        n = float(b)
        out.append(-n if "-" in v or v.startswith("(") else n)
    if all(v is None or v == int(v) for v in out) and not any("." in b or "," in b and comma for b in bare):
        out = pd.array([None if v is None else int(v) for v in out], dtype="Int64")
    return out, next(iter(signs), "")


# -------------------------------------------------------------------- keeping and downloading
def keep(ws: Workspace, names: list[str], into: Workspace) -> list[str]:
    """Copy tables from a draft into another dataset."""
    added = []
    with ws.lock, into.writer() as con:
        con.execute(f"ATTACH '{sql_path(ws.db)}' AS src (READ_ONLY)")
        try:
            for t in names:
                name = clean_name(t, into._taken(con))
                con.execute(f"CREATE TABLE {quote(name)} AS SELECT * FROM src.main.{quote(t)}")
                into._register(con, name, ws.tables[t]["source"], partial=ws.tables[t].get("partial", False))
                added.append(name)
        finally:
            con.execute("DETACH src")
    if ws.meta.get("formulas"):
        into.meta["formulas"] = [*into.meta.get("formulas", []), *ws.meta["formulas"]]
    into.save()
    return added


KINDS = {"csv": "text/csv; charset=utf-8", "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
         "json": "application/json", "parquet": "application/octet-stream"}


def download(ws: Workspace, names: list[str], kind: str) -> tuple[bytes, str, str]:
    """(contents, media type, extension). Several tables come as one workbook or one zip."""
    with tempfile.TemporaryDirectory(dir=ws.folder, ignore_cleanup_errors=True) as tmp:
        folder = Path(tmp)
        with ws.writer() as con:
            if kind == "xlsx":
                _workbook(con, names, folder / "all.xlsx")
                return (folder / "all.xlsx").read_bytes(), KINDS[kind], kind
            for t in names:
                source = f"SELECT * FROM {quote(t)}"
                if kind == "csv":  # text that Excel would run as a formula gets a quote in front
                    picks = [f"regexp_replace({quote(c)}, '^(=|@|[+-].*[(|!])', '''\\1') AS {quote(c)}" if k == "VARCHAR" else quote(c)
                             for c, k, *_ in con.execute(f"DESCRIBE {quote(t)}").fetchall()]
                    source = f"SELECT {', '.join(picks)} FROM {quote(t)}"
                options = {"csv": "FORMAT csv, HEADER", "json": "FORMAT json, ARRAY true", "parquet": "FORMAT parquet"}[kind]
                con.execute(f"COPY ({source}) TO '{sql_path(folder / f'{t}.{kind}')}' ({options})")
        files = [folder / f"{t}.{kind}" for t in names]
        mark = b"\xef\xbb\xbf" if kind == "csv" else b""  # tells Excel the text is UTF-8
        if len(files) == 1:
            return mark + files[0].read_bytes(), KINDS[kind], kind
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            for f in files:
                z.writestr(f.name, mark + f.read_bytes())
        return out.getvalue(), "application/zip", "zip"


def _workbook(con, names: list[str], path: Path) -> None:
    import xlsxwriter
    book = xlsxwriter.Workbook(str(path), {"strings_to_formulas": False, "strings_to_urls": False, "nan_inf_to_errors": True, "remove_timezone": True})
    head, day, stamp = (book.add_format(f) for f in ({"bold": True, "bg_color": "#E8EDF1", "bottom": 1}, {"num_format": "yyyy-mm-dd"}, {"num_format": "yyyy-mm-dd hh:mm"}))
    used: set[str] = set()
    for t in names:
        if one(con, f"SELECT count(*) FROM {quote(t)}")[0] >= 1_048_576:
            book.close()
            raise DataError(f"{t} has more rows than Excel can hold. Choose CSV or Parquet.")
        label = clean_name(t[:28], used)
        used.add(label)
        sheet = book.add_worksheet(label)
        cur = con.execute(f"SELECT * FROM {quote(t)}")
        columns = [d[0] for d in cur.description]
        widths = [len(c) for c in columns]
        for i, c in enumerate(columns):
            sheet.write_string(0, i, c, head)
        r = 0
        while chunk := cur.fetchmany(5000):
            for row in chunk:
                r += 1
                for i, v in enumerate(row):
                    if v is None:
                        continue
                    if hasattr(v, "year"):
                        plain = not hasattr(v, "hour") or (v.hour, v.minute, v.second) == (0, 0, 0)
                        sheet.write_datetime(r, i, v, day if plain else stamp)
                        widths[i] = max(widths[i], 10 if plain else 16)
                    elif isinstance(v, (int, float, bool)) or type(v).__name__ == "Decimal":
                        sheet.write(r, i, v)
                    else:
                        text = v if isinstance(v, str) else json.dumps(v, default=str, ensure_ascii=False)
                        sheet.write_string(r, i, text[:32000])
                        widths[i] = max(widths[i], min(len(text), 60))
        for i, w in enumerate(widths):
            sheet.set_column(i, i, w + 2)
        sheet.freeze_panes(1, 0)
        if r:
            sheet.autofilter(0, 0, r, len(columns) - 1)
    book.close()


def forget_old_drafts(store, older_than: float) -> None:
    """Drafts that were never kept, for example because the page was closed."""
    for meta in store.folder.glob("*/meta.json"):
        try:
            data = json.loads(meta.read_text(encoding="utf-8"))
            if data.get("draft") and data.get("created", 0) < older_than:
                store.delete(meta.parent.name)
        except (OSError, ValueError, KeyError, shutil.Error):
            continue
