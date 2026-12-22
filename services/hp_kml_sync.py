"""
PetroMaps — Bot de Sincronización Automática KML de Helmerich & Payne (H&P).
Descarga el mapa público de Google My Maps, parsea locaciones actuales (`RIG XXX`)
y futuras (`RIG XXX - NEW`), resuelve yacimiento/operadora y actualiza `fleet_store`
presentando los equipos de H&P de forma idéntica al resto de las empresas.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import requests

from .fleet_store import bulk_upsert_equipment, load_equipment, save_sync_meta, upsert_company
from .geo_helpers import resolve_area_operadora

HP_KML_URL = "https://www.google.com/maps/d/kml?mid=1weSqIhCycpP0XMub-RENyry0XNgAcKc&forcekml=1"
HP_COMPANY_NAME = "Helmerich & Payne"

_RE_RIG_NEW = re.compile(r"\bRIG\s*[-#]?\s*([A-Z0-9]+)\s*[-–—]?\s*NEW\b", re.IGNORECASE)
_RE_RIG_CUR = re.compile(r"\bRIG\s*[-#]?\s*([A-Z0-9]+)\b", re.IGNORECASE)


def _strip_ns(tag: str) -> str:
    return tag.split("}", 1)[-1] if "}" in tag else tag


def _parse_kml_coordinates(coord_text: str) -> Optional[Tuple[float, float]]:
    if not coord_text:
        return None
    parts = [p.strip() for p in coord_text.strip().split()[0].split(",")]
    if len(parts) < 2:
        return None
    try:
        lon = float(parts[0])
        lat = float(parts[1])
        if -90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0:
            return lat, lon
    except ValueError:
        return None
    return None


def fetch_and_parse_hp_kml(url: str = HP_KML_URL, timeout: int = 12) -> List[Dict[str, Any]]:
    """Descarga el KML desde Google My Maps y devuelve los placemarks parseados."""
    resp = requests.get(
        url,
        timeout=timeout,
        headers={"User-Agent": "PetroMaps-SullApps-SyncBot/2.0"},
    )
    resp.raise_for_status()
    root = ET.fromstring(resp.content)

    placemarks: List[Dict[str, Any]] = []
    for elem in root.iter():
        if _strip_ns(elem.tag) != "Placemark":
            continue
        name = ""
        desc = ""
        coords = None
        for child in elem.iter():
            tag = _strip_ns(child.tag)
            if tag == "name" and not name and child.text:
                name = child.text.strip()
            elif tag == "description" and not desc and child.text:
                desc = re.sub(r"<[^>]+>", " ", child.text).strip()
            elif tag == "coordinates" and coords is None and child.text:
                coords = _parse_kml_coordinates(child.text)
        if name and coords:
            placemarks.append(
                {
                    "raw_name": name,
                    "description": desc,
                    "lat": coords[0],
                    "lon": coords[1],
                }
            )
    return placemarks


def sync_hp_kml_to_store(gdf=None, col_nombre: str = "nombre", col_operadora: str = "operador") -> Dict[str, Any]:
    """
    Ejecuta la sincronización completa del KML de H&P:
    - `RIG XXX` -> ubicación actual del perforador.
    - `RIG XXX - NEW` -> próxima locación (`next_lat`, `next_lon`) del mismo perforador.
    """
    now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
    try:
        placemarks = fetch_and_parse_hp_kml()
    except Exception as exc:
        meta = {
            "ok": False,
            "error": str(exc),
            "last_sync": now_iso,
            "rigs_current": 0,
            "rigs_future": 0,
            "total_placemarks": 0,
        }
        save_sync_meta(meta, key="hp_kml")
        return meta

    # Asegurar que la empresa Helmerich & Payne exista en el catálogo
    try:
        upsert_company({"nombre": HP_COMPANY_NAME, "notas": "Perforación (Sincronización KML automática)"}, autor="Bot H&P")
    except Exception:
        pass

    # Agrupar por número de RIG (ej. "RIG 175")
    rigs_by_key: Dict[str, Dict[str, Any]] = {}
    current_count = 0
    future_count = 0

    for pm in placemarks:
        raw_name = pm["raw_name"]
        lat, lon = pm["lat"], pm["lon"]
        desc = pm.get("description", "")

        m_new = _RE_RIG_NEW.search(raw_name)
        if m_new:
            rig_code = f"RIG {m_new.group(1).upper()}"
            entry = rigs_by_key.setdefault(rig_code, {"nombre": rig_code})
            yac, op = resolve_area_operadora(lat, lon, gdf, col_nombre, col_operadora)
            entry["next_lat"] = lat
            entry["next_lon"] = lon
            entry["next_yacimiento"] = yac
            entry["next_operadora"] = op
            entry["next_label"] = raw_name
            future_count += 1
            continue

        m_cur = _RE_RIG_CUR.search(raw_name)
        if m_cur:
            rig_code = f"RIG {m_cur.group(1).upper()}"
            entry = rigs_by_key.setdefault(rig_code, {"nombre": rig_code})
            yac, op = resolve_area_operadora(lat, lon, gdf, col_nombre, col_operadora)
            entry["lat"] = lat
            entry["lon"] = lon
            entry["yacimiento"] = yac
            entry["operadora"] = op
            if desc:
                entry["detalles"] = desc[:240]
            current_count += 1

    # Preservar extras/detalles colaborativos que usuarios hayan agregado a un RIG de H&P
    existing_all = load_equipment()
    existing_map = {
        str(x.get("nombre", "")).strip().upper(): x
        for x in existing_all
        if str(x.get("empresa", "")).strip().lower() == HP_COMPANY_NAME.lower()
    }

    records_to_upsert: List[Dict[str, Any]] = []
    for rig_code, data in rigs_by_key.items():
        prev = existing_map.get(rig_code.upper())
        rec = {
            "nombre": rig_code,
            "empresa": HP_COMPANY_NAME,
            "familia": "Perforador (RIG)",
            "estado": "activo",
            "visible": prev.get("visible", True) if prev else True,
            "source": "hp_kml",
            "autor": "Bot H&P (KML)",
        }
        for fld in ("lat", "lon", "yacimiento", "operadora", "next_lat", "next_lon", "next_yacimiento", "next_operadora", "next_label"):
            if fld in data:
                rec[fld] = data[fld]
        # Si un usuario ya cargó notas colaborativas, no pisarlas salvo que esté vacío
        if data.get("detalles") and not (prev and prev.get("detalles")):
            rec["detalles"] = data["detalles"]
        records_to_upsert.append(rec)

    synced = bulk_upsert_equipment(records_to_upsert, autor="Bot H&P (KML)")

    meta = {
        "ok": True,
        "error": "",
        "last_sync": now_iso,
        "rigs_synced": synced,
        "rigs_current": current_count,
        "rigs_future": future_count,
        "total_placemarks": len(placemarks),
    }
    save_sync_meta(meta, key="hp_kml")
    return meta
