#!/usr/bin/env python3
"""Traductor reutilizable de archivos de localización.

No requiere paquetes externos. Usa el endpoint público de Google Translate y,
por tanto, necesita conexión a Internet y envía el texto traducible a Google.
"""

from __future__ import annotations

import argparse
import csv
import html
import json
import queue
import re
import sys
import threading
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass
from io import StringIO
from pathlib import Path
from typing import Callable, Iterable


SUPPORTED = {".txt", ".ini", ".cfg", ".loc", ".lang", ".json", ".csv", ".tsv"}
COMMENT_PREFIXES = ("//", "#", ";")
TOKEN_RE = re.compile(
    r"(<[^>]+>|\\[nrt]|/[nrt]|\{[^{}]+\}|\[[A-Za-z_][^\]]*\]|"
    r"%\d*\$?[A-Za-z]|%[A-Za-z0-9_.-]+%|\$\{[^{}]+\}|https?://\S+)"
)
WARBAND_ROW_RE = re.compile(r"^[A-Za-z0-9_][^|,\t \"\r\n]*\|")
WARBAND_TOKEN_RE = re.compile(r"\{|\}|\^+|\||" + TOKEN_RE.pattern)


@dataclass(frozen=True)
class GlossaryTerm:
    source: str
    target: str
    case_sensitive: bool = False


def read_text(path: Path, *, newline: str | None = None) -> str:
    for encoding in ("utf-8-sig", "utf-8", "cp1252"):
        try:
            with path.open(encoding=encoding, newline=newline) as handle:
                return handle.read()
        except UnicodeDecodeError:
            continue
    raise UnicodeError(f"No se pudo determinar la codificación de {path}")


def load_glossary(path: Path | None) -> list[GlossaryTerm]:
    if not path or not path.exists():
        return []
    terms: list[GlossaryTerm] = []
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            source = (row.get("source") or "").strip()
            target = (row.get("target") or "").strip()
            if source:
                case = (row.get("case_sensitive") or "").strip().lower()
                terms.append(GlossaryTerm(source, target, case in {"1", "true", "yes", "si", "sí"}))
    return sorted(terms, key=lambda term: len(term.source), reverse=True)


def warband_token_spans(text: str) -> Iterable[tuple[int, int]]:
    depth = 0
    for match in WARBAND_TOKEN_RE.finditer(text):
        token = match.group()
        if token == "{":
            if depth == 0:
                start = match.start()
            depth += 1
        elif depth:
            if token == "}":
                depth -= 1
                if depth == 0:
                    yield start, match.end()
        else:
            yield match.span()
    if depth:
        yield start, len(text)


def protect(text: str, glossary: Iterable[GlossaryTerm], *, warband: bool = False) -> tuple[str, list[str]]:
    replacements: list[str] = []

    def stash(value: str) -> str:
        index = len(replacements)
        replacements.append(value)
        marker = f"ZXQ{index}QXZ"
        return marker if warband else f" {marker} "

    if warband:
        parts = []
        end = 0
        for start, stop in warband_token_spans(text):
            parts.extend((text[end:start], stash(text[start:stop])))
            end = stop
        parts.append(text[end:])
        text = "".join(parts)
    else:
        text = TOKEN_RE.sub(lambda match: stash(match.group(0)), text)
    for term in glossary:
        flags = 0 if term.case_sensitive else re.IGNORECASE
        text = re.sub(re.escape(term.source), lambda _match, value=term.target: stash(value), text, flags=flags)
    return text, replacements


def restore(text: str, replacements: list[str], *, warband: bool = False) -> str:
    padding = "" if warband else r"\s*"
    for index, value in enumerate(replacements):
        text = re.sub(
            rf"{padding}ZXQ{index}QXZ{padding}",
            lambda _match, replacement=value: replacement,
            text,
            flags=re.IGNORECASE,
        )
    return text


class GoogleTranslator:
    def __init__(self, source_language: str, target_language: str, delay: float, glossary: list[GlossaryTerm]):
        self.source_language = source_language
        self.target_language = target_language
        self.delay = max(0.0, delay)
        self.glossary = glossary
        self.cache: dict[tuple[str, bool], str] = {}

    def translate(self, text: str, retries: int = 5, *, warband: bool = False) -> str:
        if not text.strip() or not re.search(r"[A-Za-zÀ-ÿ\u4e00-\u9fff]", text):
            return text
        key = (text, warband)
        if key in self.cache:
            return self.cache[key]
        protected, replacements = protect(text, self.glossary, warband=warband)
        query = urllib.parse.urlencode({
            "client": "gtx", "sl": self.source_language,
            "tl": self.target_language, "dt": "t", "q": protected,
        })
        url = "https://translate.googleapis.com/translate_a/single?" + query
        last_error: Exception | None = None
        for attempt in range(retries):
            try:
                request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(request, timeout=45) as response:
                    payload = json.loads(response.read().decode("utf-8"))
                translated = "".join(part[0] for part in payload[0] if part[0])
                if warband:
                    result = restore(html.unescape(translated), replacements, warband=True).strip()
                else:
                    result = html.unescape(restore(translated, replacements)).strip()
                self.cache[key] = result
                time.sleep(self.delay)
                return result
            except Exception as error:  # network endpoint can fail temporarily
                last_error = error
                if attempt + 1 < retries:
                    time.sleep(2 ** attempt)
        raise RuntimeError(f"Falló la traducción después de {retries} intentos: {last_error}")


def detect_line_mode(text: str) -> str:
    meaningful = [line for line in text.splitlines() if line.strip() and not line.lstrip().startswith(COMMENT_PREFIXES)]
    if meaningful and sum("=" in line for line in meaningful) >= max(1, len(meaningful) // 2):
        return "keyvalue"
    return "plain"


def translate_line_file(text: str, translator: GoogleTranslator, mode: str) -> str:
    output: list[str] = []
    for line in text.splitlines(keepends=True):
        ending = "\r\n" if line.endswith("\r\n") else "\n" if line.endswith("\n") else ""
        content = line[:-len(ending)] if ending else line
        if not content.strip() or content.lstrip().startswith(COMMENT_PREFIXES):
            output.append(content + ending)
            continue
        if mode == "keyvalue" and "=" in content:
            key, value = content.split("=", 1)
            translated = key + "=" + translator.translate(value)
        else:
            translated = translator.translate(content)
        output.append(translated + ending)
    return "".join(output)


def translate_json_value(value, translator: GoogleTranslator):
    if isinstance(value, str):
        return translator.translate(value)
    if isinstance(value, list):
        return [translate_json_value(item, translator) for item in value]
    if isinstance(value, dict):
        return {key: translate_json_value(item, translator) for key, item in value.items()}
    return value


def translate_warband(text: str, translator: GoogleTranslator) -> str:
    output = []
    for line_number, line in enumerate(StringIO(text, newline=""), 1):
        content = line.rstrip("\r\n")
        key, separator, value = content.partition("|")
        if not separator or not value.strip() or content.lstrip().startswith(COMMENT_PREFIXES):
            output.append(line)
            continue
        body = value.strip()
        translated = translator.translate(body, warband=True)
        markers = [body[start:end] for start, end in warband_token_spans(body)]
        translated_markers = [translated[start:end] for start, end in warband_token_spans(translated)]
        if "\n" in translated or "\r" in translated or markers != translated_markers:
            raise ValueError(f"La línea {line_number} de Warband tiene saltos o marcadores modificados")
        start = len(key) + len(separator) + len(value) - len(value.lstrip())
        output.append(line[:start] + translated + line[start + len(body):])
    return "".join(output)


def translate_table(path: Path, translator: GoogleTranslator, translate_first_column: bool) -> str:
    text = read_text(path, newline="")
    if path.suffix.lower() == ".csv":
        first_row = next((line.lstrip() for line in text.splitlines()
                          if line.strip() and not line.lstrip().startswith(COMMENT_PREFIXES)), "")
        if WARBAND_ROW_RE.match(first_row):
            return translate_warband(text, translator)
    delimiter = "\t" if path.suffix.lower() == ".tsv" else ","
    rows = list(csv.reader(text.splitlines(), delimiter=delimiter))
    rendered: list[list[str]] = []
    for row_index, row in enumerate(rows):
        new_row = []
        for column_index, cell in enumerate(row):
            should_translate = row_index > 0 and (translate_first_column or column_index > 0)
            new_row.append(translator.translate(cell) if should_translate else cell)
        rendered.append(new_row)
    buffer = StringIO(newline="")
    csv.writer(buffer, delimiter=delimiter, lineterminator="\n").writerows(rendered)
    return buffer.getvalue()


def validate_keyvalue(source: str, target: str) -> None:
    def entries(value: str):
        return [line.split("=", 1)[0] for line in value.splitlines()
                if "=" in line and not line.lstrip().startswith(COMMENT_PREFIXES)]
    if entries(source) != entries(target):
        raise ValueError("La validación detectó claves modificadas o ausentes")
    source_tokens = TOKEN_RE.findall(source)
    target_tokens = TOKEN_RE.findall(target)
    if source_tokens != target_tokens:
        raise ValueError("La validación detectó marcadores o etiquetas modificados")


def translate_file(source: Path, destination: Path, translator: GoogleTranslator,
                   translate_first_column: bool = False) -> None:
    suffix = source.suffix.lower()
    if suffix == ".json":
        data = json.loads(read_text(source))
        translated = json.dumps(translate_json_value(data, translator), ensure_ascii=False, indent=2) + "\n"
    elif suffix in {".csv", ".tsv"}:
        translated = translate_table(source, translator, translate_first_column)
    else:
        original = read_text(source)
        mode = detect_line_mode(original)
        translated = translate_line_file(original, translator, mode)
        if mode == "keyvalue":
            validate_keyvalue(original, translated)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(translated, encoding="utf-8", newline="")


def collect_files(source: Path, recursive: bool) -> list[Path]:
    candidates = source.rglob("*") if recursive else source.glob("*")
    return sorted(path for path in candidates if path.is_file() and path.suffix.lower() in SUPPORTED)


def run_translation(source: Path, destination: Path, source_language: str,
                    target_language: str, glossary_path: Path | None, delay: float,
                    recursive: bool, overwrite: bool, translate_first_column: bool,
                    log: Callable[[str], None] = print) -> tuple[int, int]:
    source = source.resolve()
    destination = destination.resolve()
    if source == destination or source in destination.parents:
        raise ValueError("La carpeta de salida no puede ser igual ni estar dentro de la carpeta de origen")
    files = collect_files(source, recursive)
    if not files:
        raise FileNotFoundError("No se encontraron archivos compatibles")
    translator = GoogleTranslator(source_language, target_language, delay, load_glossary(glossary_path))
    completed = skipped = 0
    for index, path in enumerate(files, 1):
        relative = path.relative_to(source)
        target = destination / relative
        if target.exists() and not overwrite:
            skipped += 1
            log(f"[{index}/{len(files)}] OMITIDO: {relative}")
            continue
        log(f"[{index}/{len(files)}] Traduciendo: {relative}")
        translate_file(path, target, translator, translate_first_column)
        completed += 1
    log(f"Terminado: {completed} traducidos, {skipped} omitidos.")
    return completed, skipped


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Traduce carpetas de archivos de localización")
    parser.add_argument("source", type=Path, nargs="?", help="Carpeta de origen")
    parser.add_argument("destination", type=Path, nargs="?", help="Carpeta de salida")
    parser.add_argument("--from", dest="source_language", default="auto", help="Código de idioma de origen")
    parser.add_argument("--to", dest="target_language", default="es", help="Código de idioma de destino")
    parser.add_argument("--glossary", type=Path, help="Archivo CSV de glosario")
    parser.add_argument("--delay", type=float, default=0.10, help="Pausa entre solicitudes")
    parser.add_argument("--no-recursive", action="store_true", help="No procesar subcarpetas")
    parser.add_argument("--overwrite", action="store_true", help="Sobrescribir archivos de salida")
    parser.add_argument("--translate-first-column", action="store_true", help="Traducir primera columna de CSV/TSV")
    parser.add_argument("--accept-online-translation", action="store_true",
                        help="Confirma que el texto puede enviarse a Google Translate")
    return parser


def launch_gui() -> None:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    root = tk.Tk()
    root.title("Traductor automático de localización")
    root.geometry("820x610")
    root.minsize(720, 520)
    values = {
        "source": tk.StringVar(), "destination": tk.StringVar(),
        "from": tk.StringVar(value="auto"), "to": tk.StringVar(value="es"),
        "glossary": tk.StringVar(value=str(Path(__file__).with_name("glosario.csv"))),
        "recursive": tk.BooleanVar(value=True), "overwrite": tk.BooleanVar(value=False),
        "first_column": tk.BooleanVar(value=False), "consent": tk.BooleanVar(value=False),
    }
    frame = ttk.Frame(root, padding=16)
    frame.pack(fill="both", expand=True)

    def folder_row(row: int, label: str, variable: tk.StringVar) -> None:
        ttk.Label(frame, text=label).grid(row=row, column=0, sticky="w", pady=5)
        ttk.Entry(frame, textvariable=variable).grid(row=row, column=1, sticky="ew", padx=8)
        ttk.Button(frame, text="Examinar…", command=lambda: variable.set(filedialog.askdirectory() or variable.get())).grid(row=row, column=2)

    folder_row(0, "Carpeta de origen", values["source"])
    folder_row(1, "Carpeta de salida", values["destination"])
    ttk.Label(frame, text="Glosario CSV").grid(row=2, column=0, sticky="w", pady=5)
    ttk.Entry(frame, textvariable=values["glossary"]).grid(row=2, column=1, sticky="ew", padx=8)
    ttk.Button(frame, text="Examinar…", command=lambda: values["glossary"].set(
        filedialog.askopenfilename(filetypes=[("CSV", "*.csv")]) or values["glossary"].get())).grid(row=2, column=2)

    languages = ttk.Frame(frame)
    languages.grid(row=3, column=0, columnspan=3, sticky="w", pady=8)
    ttk.Label(languages, text="Idioma origen:").pack(side="left")
    ttk.Entry(languages, width=8, textvariable=values["from"]).pack(side="left", padx=(5, 20))
    ttk.Label(languages, text="Idioma destino:").pack(side="left")
    ttk.Entry(languages, width=8, textvariable=values["to"]).pack(side="left", padx=5)

    ttk.Checkbutton(frame, text="Procesar subcarpetas", variable=values["recursive"]).grid(row=4, column=0, columnspan=3, sticky="w")
    ttk.Checkbutton(frame, text="Sobrescribir archivos ya existentes en la salida", variable=values["overwrite"]).grid(row=5, column=0, columnspan=3, sticky="w")
    ttk.Checkbutton(frame, text="Traducir también la primera columna de CSV/TSV", variable=values["first_column"]).grid(row=6, column=0, columnspan=3, sticky="w")
    ttk.Checkbutton(frame, text="Acepto que el texto traducible se envíe a Google Translate", variable=values["consent"]).grid(row=7, column=0, columnspan=3, sticky="w", pady=(10, 5))

    output = tk.Text(frame, height=18, wrap="word", state="disabled")
    output.grid(row=8, column=0, columnspan=3, sticky="nsew", pady=10)
    frame.columnconfigure(1, weight=1)
    frame.rowconfigure(8, weight=1)
    messages: queue.Queue[tuple[str, str]] = queue.Queue()

    def append(message: str) -> None:
        output.configure(state="normal")
        output.insert("end", message + "\n")
        output.see("end")
        output.configure(state="disabled")

    def worker() -> None:
        try:
            glossary = Path(values["glossary"].get()) if values["glossary"].get().strip() else None
            run_translation(Path(values["source"].get()), Path(values["destination"].get()),
                            values["from"].get().strip() or "auto", values["to"].get().strip() or "es",
                            glossary, 0.10, values["recursive"].get(), values["overwrite"].get(),
                            values["first_column"].get(), lambda text: messages.put(("log", text)))
            messages.put(("done", "Traducción terminada correctamente."))
        except Exception as error:
            messages.put(("error", str(error)))

    def start() -> None:
        if not values["source"].get() or not values["destination"].get():
            messagebox.showwarning("Faltan carpetas", "Selecciona las carpetas de origen y salida.")
            return
        if not values["consent"].get():
            messagebox.showwarning("Confirmación necesaria", "Debes aceptar el envío del texto a Google Translate.")
            return
        start_button.configure(state="disabled")
        append("Iniciando…")
        threading.Thread(target=worker, daemon=True).start()

    def poll() -> None:
        try:
            while True:
                kind, message = messages.get_nowait()
                append(message)
                if kind in {"done", "error"}:
                    start_button.configure(state="normal")
                    (messagebox.showinfo if kind == "done" else messagebox.showerror)("Traductor", message)
        except queue.Empty:
            pass
        root.after(150, poll)

    start_button = ttk.Button(frame, text="TRADUCIR", command=start)
    start_button.grid(row=9, column=0, columnspan=3, pady=5)
    poll()
    root.mainloop()


def main() -> int:
    args = build_parser().parse_args()
    if args.source is None and args.destination is None:
        launch_gui()
        return 0
    if args.source is None or args.destination is None:
        print("Debes indicar origen y destino.", file=sys.stderr)
        return 2
    if not args.accept_online_translation:
        print("Añade --accept-online-translation para confirmar el envío de texto a Google Translate.", file=sys.stderr)
        return 2
    run_translation(args.source, args.destination, args.source_language, args.target_language,
                    args.glossary, args.delay, not args.no_recursive, args.overwrite,
                    args.translate_first_column)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
