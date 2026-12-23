"""Reads the text in pictures with the reader built into Windows. Nothing leaves the computer.

That reader often misses decimal points: $1,249.50 comes back as $124950. So every number is
read again, twice, without its points and commas. Those are found in the picture itself, in the
space between the digits, and put back where they were seen. Numbers that stay doubtful are reported.
"""
from __future__ import annotations

import json
import logging
import queue
import re
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

import numpy as np

from .workspace import DataError

log = logging.getLogger("analyst")
TIMEOUT = 180  # seconds for one picture; a busy computer is slow to start PowerShell

# The program reads one picture path per line and answers with one line of JSON.
SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$out = New-Object IO.StreamWriter([Console]::OpenStandardOutput(), (New-Object Text.UTF8Encoding($false)))
$in = New-Object IO.StreamReader([Console]::OpenStandardInput(), (New-Object Text.UTF8Encoding($false)))
Add-Type -AssemblyName System.Runtime.WindowsRuntime
[void][Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
[void][Windows.Graphics.Imaging.BitmapDecoder, Windows.Foundation, ContentType = WindowsRuntime]
[void][Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime]
$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
  $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Wait-For($op, $type) { $t = $asTask.MakeGenericMethod($type).Invoke($null, @($op)); [void]$t.Wait(-1); $t.Result }
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
while ($path = $in.ReadLine()) {
  if ($null -eq $engine) { $out.WriteLine('null'); $out.Flush(); continue }
  $file = Wait-For ([Windows.Storage.StorageFile]::GetFileFromPathAsync($path)) ([Windows.Storage.StorageFile])
  $stream = Wait-For ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
  $decoder = Wait-For ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
  $bitmap = Wait-For ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
  $result = Wait-For ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
  $words = @(foreach ($l in $result.Lines) { foreach ($w in $l.Words) { $r = $w.BoundingRect
    @{ x = $r.X; y = $r.Y; w = $r.Width; h = $r.Height; t = $w.Text } } })
  $out.WriteLine((ConvertTo-Json @{ words = $words } -Depth 4 -Compress)); $out.Flush()
  $stream.Dispose()
}
"""


class Reader:
    """One running copy of the Windows reader, because starting it is the slow part."""

    def __enter__(self):
        if sys.platform != "win32":
            raise DataError("Reading text in pictures and scans works on Windows only.")
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.errors = open(Path(self.tmp.name) / "errors.txt", "w+b")
        self.process = subprocess.Popen(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", SCRIPT], stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, stderr=self.errors, creationflags=subprocess.CREATE_NO_WINDOW)
        self.lines: queue.Queue = queue.Queue()
        threading.Thread(target=self._listen, daemon=True).start()
        self.count = 0
        return self

    def _listen(self):
        for line in self.process.stdout:
            self.lines.put(line)
        self.lines.put(b"")

    def __exit__(self, *_):
        self.process.kill()
        self.process.wait()
        self.errors.close()
        self.tmp.cleanup()

    def words(self, image) -> list[tuple]:
        """(left, top, right, bottom, text) for each word."""
        self.count += 1
        path = (Path(self.tmp.name) / f"{self.count}.png").resolve()
        image.save(path, compress_level=1)
        try:
            self.process.stdin.write(f"{path}\n".encode())
            self.process.stdin.flush()
            line = self.lines.get(timeout=TIMEOUT)
        except queue.Empty:
            raise DataError("Reading the picture took too long. Try again when the computer is less busy.") from None
        except OSError:
            line = b""
        try:
            found = json.loads(line)
        except ValueError:
            self.errors.seek(0)
            log.warning("Text reader failed: %s", self.errors.read()[:600].decode("utf-8", "replace"))
            raise DataError("Windows could not read the text in this picture.") from None
        if found is None:
            raise DataError("Windows has no text reader for your language yet. Add one in Settings, under Time & language.")
        return [(w["x"], w["y"], w["x"] + w["w"], w["y"] + w["h"], w["t"]) for w in found["words"] or []]


def read_pictures(images: list) -> tuple[list[list[tuple]], list[str]]:
    """The words of each PIL image, and the numbers that could not be read with certainty."""
    pages, doubts = [], []
    with Reader() as reader:
        for image in images:
            image = image.convert("L")
            # Small print is read much better when enlarged.
            side = max(image.size)
            scale = min(3.0, 2400 / side) if side < 2400 else min(1.0, 5000 / side)
            if abs(scale - 1) > 0.05:
                image = image.resize((max(1, round(image.width * scale)), max(1, round(image.height * scale))), 3)
            words, unsure = _numbers(reader, image, reader.words(image))
            pages.append(words)
            doubts += unsure
    return pages, doubts


# Letters the reader confuses with digits, and what a number may be made of.
LOOKS = str.maketrans("oOQlI|", "000111")
NUMERIC = re.compile(r"[-+(]?[$€£¥]?[-\doOQlI|.,:'’]*[)%$€£¥]?")


def _numeric(text: str) -> bool:
    return bool(NUMERIC.fullmatch(text)) and any(c.isdigit() for c in text)


def _numbers(reader: Reader, image, words: list[tuple]) -> tuple[list[tuple], list[str]]:
    from .transform import _rows
    dollars = sum("$" in w[4] for w in words) > 1
    out, parts = [], []
    for row in _rows(words):
        a = None
        for w in row:
            if dollars and re.fullmatch(r"S[\d.,]+", w[4]):
                w = (*w[:4], "$" + w[4][1:])
            tall = max(w[3] - w[1], a[3] - a[1]) if a else 0
            # "18 75" is one number whose point was missed. After an amount of money, even letters
            # are cents that were misread: "$4,125 m" is $4,125.30
            if a and -2 < w[0] - a[2] < 0.6 * tall and (
                    _numeric(w[4]) or re.fullmatch(r"[oO0]+", w[4]) or (re.search("[$€£¥]", a[4]) and len(w[4]) <= 3)):
                a = parts[-1] = (a[0], min(a[1], w[1]), w[2], max(a[3], w[3]), f"{a[4]} {w[4]}")
            elif _numeric(w[4]):
                a = w
                parts.append(w)
            else:
                a = None
                out.append(w)
    found = []
    for w in parts:
        if m := _marks(image, w):
            found.append((w, m))
        else:
            out.append(w)
    votes = [[_bare(w[4])] for w, _ in found]
    for zoom in (48, 66):
        for n, text in _read_sheet(reader, [m["crop"] for _, m in found], zoom):
            votes[n].append(_bare(text))
    texts, doubts = [], []
    for (w, m), said in zip(found, votes):
        fits = [t for t in said if len(t) == m["glyphs"] and re.fullmatch(r"[-+(]?[$€£¥]?-?\d+[)%$€£¥]?", t)]
        best = max(fits, key=fits.count) if fits else ""
        texts.append([(m["after"].get(0, "") + "".join(c + m["after"].get(n, "") for n, c in enumerate(best, 1))) or w[4],
                      fits.count(best) >= 2 and not m["unsure"]])
    _same_marks(texts)
    for (w, _), (text, sure) in zip(found, texts):
        out.append((*w[:4], text))
        if not sure:
            doubts.append(text)
    return out, doubts


def _read_sheet(reader: Reader, crops: list, zoom: int):
    """Read number pictures, set out one under the other. Gives (which one, text)."""
    from PIL import Image
    line = round(zoom * 2.3)
    for start in range(0, len(crops), 40):
        some = [c.resize((max(1, round(c.width * zoom / 48)), max(1, round(c.height * zoom / 48))), 3) for c in crops[start:start + 40]]
        sheet = Image.new("L", (max(c.width for c in some) + 160, line * len(some) + 60), 255)
        for i, c in enumerate(some):
            sheet.paste(c, (80, 30 + line * i + (line - c.height) // 2))
        rows: dict[int, str] = {}
        for w in sorted(reader.words(sheet)):
            i = int(((w[1] + w[3]) / 2 - 30) // line)
            if 0 <= i < len(some):
                rows[i] = rows.get(i, "") + w[4]
        yield from ((start + i, t) for i, t in rows.items())


def _same_marks(texts: list[list]) -> None:
    """A point and a comma differ by a few dots of ink. Where the grouping settles it, let it decide."""
    number = re.compile(r"(\D*\d{1,3})((?:[.,]\d{3})*)([.,])(\d{1,2})(\D*)")
    ends = [m[3] for t, _ in texts if (m := number.fullmatch(t))]
    if not ends:
        return
    point = max(set(ends), key=ends.count)
    other = "," if point == "." else "."
    for item in texts:
        if m := number.fullmatch(item[0]):
            item[0] = m[1] + re.sub("[.,]", other, m[2]) + point + m[4] + m[5]


def _bare(text: str) -> str:
    return re.sub(r"[.,:'’\s]", "", text).translate(LOOKS)


def _marks(image, word: tuple) -> dict | None:
    """Find the points and commas of one number, between its digits. None when the digits touch."""
    from PIL import Image
    from scipy import ndimage
    high = word[3] - word[1]
    box = (max(0, int(word[0] - 0.15 * high)), max(0, int(word[1] - 0.2 * high)),
           min(image.width, int(word[2] + 0.3 * high)), min(image.height, int(word[3] + 0.35 * high)))
    a = ndimage.gaussian_filter(np.asarray(image.crop(box), dtype=float), high / 40)
    if min(a.shape) < 6:
        return None
    away = np.abs(a - np.median(a))
    strong = np.percentile(away, 98)
    if strong < 30:
        return None
    away = np.clip(away / strong, 0, 1)
    labels, _ = ndimage.label(away > 0.5, structure=np.ones((3, 3)))
    shapes = [(s[1].start, s[0].start, s[1].stop, s[0].stop, i) for i, s in enumerate(ndimage.find_objects(labels), 1)]
    # Lines of the table that run through the box are not part of the number.
    shapes = [s for s in shapes if not (s[2] - s[0] > 0.9 * a.shape[1] or s[3] - s[1] > 0.95 * a.shape[0])]
    tall = [s for s in shapes if s[3] - s[1] > 0.5 * high]
    if not tall:
        return None
    size, base = (float(np.median([v(s) for s in tall])) for v in (lambda s: s[3] - s[1], lambda s: s[3]))
    minus = [s for s in shapes if s[2] - s[0] > 0.15 * size and s[3] - s[1] <= 0.25 * size and s[3] < base - 0.2 * size]
    glyphs = sorted([s for s in shapes if s[3] - s[1] > 0.6 * size] + minus)
    after, unsure = {}, False
    row = lambda part: max(0, min(a.shape[0], round(base + part * size)))
    widths = [b[0] - g[2] for g, b in zip(glyphs, glyphs[1:])]
    usual = float(np.median(widths)) if widths else 0
    clean = np.where(ndimage.binary_dilation(np.isin(labels, [g[4] for g in glyphs]), iterations=max(1, round(high / 25))), away, 0)
    for n, (g, b) in enumerate(zip(glyphs, glyphs[1:]), 1):
        l, r = g[2] + 1, b[0] - 1
        if r - l < 0.05 * size:
            continue
        low, middle = away[row(-0.2):row(0.03), l:r], away[row(-0.85):row(-0.35), l:r]
        ink, plain = (float(np.percentile(p.max(axis=0), 90)) if p.size else 0 for p in (low, middle))
        if ink > 0.3 and ink > 1.6 * plain:
            tail = away[row(0.1):row(0.3), l:r]
            after[n] = "," if tail.size and tail.max() > 0.45 * ink else "."
            clean[row(-0.3):, l:r] = 0
        elif b[0] - g[2] > usual + 0.22 * size:  # a wide space with nothing in it that can be made out
            unsure = True
            if n == len(glyphs) - 2:  # two digits stand apart at the end: cents, with a point too faint to see
                after[n] = "."
    crop = Image.fromarray((255 - 255 * clean).astype("uint8"))
    crop = crop.resize((max(1, round(crop.width * 48 / size)), max(1, min(100, round(crop.height * 48 / size)))), 3)
    return {"glyphs": len(glyphs), "after": after, "crop": crop, "unsure": unsure}
