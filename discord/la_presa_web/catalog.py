"""Lectura del catálogo compartido con el asistente web de Kelonio.

No mantiene una copia paralela del catálogo: descarga assets/asistente.js,
extrae el objeto DATA que consume la web y utiliza sus mismos flujos y guías.
"""

from __future__ import annotations

import json
import re
import unicodedata
from typing import Any
from urllib.parse import quote


DEFAULT_CATALOG_SOURCE = (
    "https://raw.githubusercontent.com/Kelonio-hub/Archivos-Kelonio/"
    "main/assets/asistente.js"
)
DEFAULT_SITE_BASE = "https://kelonio-hub.github.io/Archivos-Kelonio"
DEFAULT_RAW_BASE = (
    "https://raw.githubusercontent.com/Kelonio-hub/Archivos-Kelonio/main"
)


def extract_data_object(source_text: str) -> dict[str, Any]:
    """Extrae y valida el objeto DATA JSON incrustado en assets/asistente.js."""
    start_marker = "const DATA = "
    end_marker = "\n  const LANGS"
    start = source_text.find(start_marker)
    if start < 0:
        raise ValueError("No se encuentra 'const DATA =' en assets/asistente.js")
    start += len(start_marker)
    end = source_text.find(end_marker, start)
    if end < 0:
        raise ValueError("No se encuentra el final esperado del objeto DATA")

    raw_json = source_text[start:end].strip().rstrip(";")
    try:
        data = json.loads(raw_json)
    except json.JSONDecodeError as exc:
        raise ValueError(f"El objeto DATA no contiene JSON válido: {exc}") from exc

    required = {"ui", "devices", "flows", "branches", "guides"}
    missing = required.difference(data)
    if missing:
        raise ValueError(f"Faltan apartados del catálogo: {', '.join(sorted(missing))}")
    if not isinstance(data["devices"], list) or not isinstance(data["guides"], dict):
        raise ValueError("La estructura de dispositivos o guías no es válida")
    return data


def localized(value: Any, language: str = "es") -> str:
    """Devuelve el texto de un campo multilingüe, con fallback a español."""
    if isinstance(value, str):
        return value
    if not isinstance(value, dict):
        return ""
    return str(value.get(language) or value.get("es") or value.get("en") or "")


def normalize(value: str) -> str:
    value = unicodedata.normalize("NFD", str(value or "").lower())
    return "".join(char for char in value if unicodedata.category(char) != "Mn")


def device_for_guide(filename: str, item: dict[str, Any]) -> str:
    """Replica la identificación de dispositivo utilizada por el asistente web."""
    name = normalize(filename)
    if re.match(r"^3ds(?:\s|-)", name):
        return "3ds"
    if re.match(r"^sw(?:\s|-)", name):
        return "switch"
    if re.match(r"^wii(?:\s|-)?mini(?:\s|-)", name):
        return "wii-mini"
    if re.match(r"^wii(?:\s|-)?u(?:\s|-)", name):
        return "wiiu"
    if re.match(r"^vwii(?:\s|-|$)", name):
        return "vwii"
    if re.match(r"^nds(?:\s|-)", name):
        return "ndsi"
    if re.match(r"^wii(?:\s|-)", name):
        return "wii"
    if re.match(r"^sd(?:\s|-)", name):
        return "sd"

    title = localized(item.get("title"), "es")
    desc = localized(item.get("desc"), "es")
    text = normalize(f"{filename} {title} {desc}")
    if re.search(r"\b3ds\b", text):
        return "3ds"
    if re.search(r"(switch|sw\s*-)", text):
        return "switch"
    if "wii mini" in text:
        return "wii-mini"
    if re.search(r"wii u|wiiu", text):
        return "wiiu"
    if re.search(r"\bvwii\b", text):
        return "vwii"
    if re.search(r"\b(ndsi|nds|dsi)\b", text):
        return "ndsi"
    if re.search(r"\bwii\b", text):
        return "wii"
    if re.search(r"\bsd\b|\busb\b", text):
        return "sd"
    return ""


def all_device_guides(data: dict[str, Any], device_id: str, language: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for filename, guide in data.get("guides", {}).items():
        if device_for_guide(filename, guide) == device_id:
            items.append({"file": filename, "title": guide.get("title", {}), "desc": guide.get("desc", {})})
    items.sort(key=lambda item: normalize(localized(item.get("title"), language)))
    return items


def error_guides(data: dict[str, Any], device_id: str, language: str) -> list[dict[str, Any]]:
    """Replica los filtros y prioridades del panel de errores de la web."""
    found: list[dict[str, Any]] = []
    for filename, guide in data.get("guides", {}).items():
        if device_for_guide(filename, guide) != device_id:
            continue
        title_es = localized(guide.get("title"), "es")
        desc_es = localized(guide.get("desc"), "es")
        text = normalize(f"{filename} {title_es} {desc_es}")
        if not re.search(
            r"(error|errdisp|arm11|arm9|semibrick|brick|arranque roto|"
            r"ctrnandload|firm patches|launcher \(argc|hshop error)",
            text,
        ):
            continue
        found.append({"file": filename, "title": guide.get("title", {}), "desc": guide.get("desc", {})})

    def priority(item: dict[str, Any]) -> tuple[int, str]:
        text = normalize(f"{item['file']} {localized(item['title'], 'es')}")
        if re.search(r"arm11|arm9|errdisp|ctrnandload|firm patches", text):
            rank = 0
        elif re.search(r"fbi error|hshop error", text):
            rank = 1
        elif re.search(r"arranque roto|semibrick|brick", text):
            rank = 2
        else:
            rank = 3
        return rank, normalize(localized(item["title"], language))

    found.sort(key=priority)
    return found


def guide_url(filename: str, site_base: str = DEFAULT_SITE_BASE) -> str:
    return f"{site_base.rstrip('/')}/guias/{quote(filename, safe='')}"


def asset_url(path: str, raw_base: str = DEFAULT_RAW_BASE) -> str:
    encoded_path = "/".join(quote(part, safe="") for part in path.split("/"))
    return f"{raw_base.rstrip('/')}/{encoded_path}"
