"""
PetroMaps — Sincronización Automática GIS de Instalaciones Fijas (Cuenca Neuquina).
Fuentes oficiales:
  1. Subsecretaría de Hidrocarburos de Neuquén (GeoServer WFS: Hidrocarburos:Instalaciones)
  2. Secretaría de Energía de la Nación — API CKAN oficial (`datos.gob.ar` / `datos.energia.gob.ar`)
     Dataset: "Instalaciones de hidrocarburos - Instalaciones Res. 319/1993 (P. Característicos)"
     (con fallback opcional a WFS `sig.energia.gob.ar/wfsenergia` e importación manual CSV/ZIP-SHP).

Reglas críticas:
  - Prioridad: manual > wfs_neuquen > ckan_nacion (> wfs_nacion).
  - NUNCA sobrescribe ni elimina registros con fuente_datos == 'manual'.
  - Deduplicación espacial (< 150 m Haversine) + por external_id para idempotencia total.
  - Ejecución aislada con timeout por fuente: si una falla, la otra sincroniza sin romper la app.
"""

from __future__ import annotations

import csv
import io
import json
import os
import re
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import requests

from .fleet_store import (
    _DATA_DIR,
    _FILE_FIXED_FACILITIES,
    _sb_config,
    _slugify,
    _write_local_json,
    load_fixed_facilities,
    save_sync_meta,
)
from .geo_helpers import (
    _strip_accents_lower,
    classify_fixed_facility_type,
    decimal_to_gms,
    haversine_km,
)

WFS_NEUQUEN_URL = "https://hidrocarburos.energianeuquen.gob.ar/geoserver/wfs"
WMS_NEUQUEN_URL = "https://hidrocarburos.energianeuquen.gob.ar/geoserver/wms"
WFS_NACION_URL = "https://sig.energia.gob.ar/wfsenergia"

FILE_AREAS_NACION_CUENCA = os.path.join(_DATA_DIR, "areas_nacion_cuenca.geojson")

NACION_CONCESIONES_DIRECT_ZIP_URL = (
    "https://datos.energia.gob.ar/dataset/fd3fa993-4a5b-4a0a-a529-a22e8e2695ba/"
    "resource/2d3785d9-e93b-4c35-8a83-dc65210bab84/download/"
    "produccion_hidrocarburos_concesiones_de_explotacion_616.zip"
)


def _decode_bytes_safe(raw: bytes) -> str:
    """Decodifica bytes priorizando UTF-8 (con BOM) y fallback cp1252 / latin-1."""
    for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def sanear_texto(texto: Any) -> str:
    """
    Repara errores de codificación (mojibake como 'AmpliaciÃ³n', 'AlmacÃ©n', 'NeuquÃ©n')
    y normaliza espacios sobrantes de forma segura e idempotente.
    """
    if texto is None:
        return ""
    s = str(texto).strip()
    if not s or s.lower() in ("nan", "none", "null"):
        return ""
    # Intentar reparar mojibake UTF-8 interpretado como Latin-1/CP1252 (hasta 2 pasadas si hubo doble-encoding)
    for _ in range(2):
        if any(marker in s for marker in ("Ã", "Â", "ð", "â€")):
            try:
                fixed = s.encode("latin1").decode("utf-8")
                if fixed and fixed != s:
                    s = fixed
                    continue
            except (UnicodeEncodeError, UnicodeDecodeError):
                try:
                    fixed = s.encode("cp1252").decode("utf-8")
                    if fixed and fixed != s:
                        s = fixed
                        continue
                except (UnicodeEncodeError, UnicodeDecodeError):
                    pass
        break
    return re.sub(r"\s+", " ", s).strip()

CKAN_SEARCH_URLS = [
    ("https://datos.gob.ar/api/3/action/package_search", "Instalaciones Res 319 Caracteristicos"),
    ("https://datos.energia.gob.ar/api/3/action/package_search", "instalaciones 319"),
]

# URL directa verificada del recurso CSV oficial Res. 319/93 (fallback si package_search falla)
NACION_RES319_DIRECT_CSV_URL = (
    "https://datos.energia.gob.ar/dataset/d57bcebd-252d-4e95-9f4c-c0a2dbf0fe0e/"
    "resource/83448929-d691-43b9-8cdc-0746490bdee2/download/"
    "instalaciones_hidrocarburos_instalaciones_res319_93_p_caracteristicos.csv"
)

# Capas oficiales verificadas en GetCapabilities de GeoServer Neuquén (WMS livianas, apagadas por defecto)
WMS_NEUQUEN_LAYERS: List[Dict[str, str]] = [
    {"key": "wms_ductos", "label": "Ductos Principales", "layer": "Hidrocarburos:Ductos"},
    {"key": "wms_lineas", "label": "Líneas de Conducción", "layer": "Hidrocarburos:Lineas_de_conduccion"},
    {"key": "wms_locaciones", "label": "Locaciones", "layer": "Hidrocarburos:Locaciones"},
    {"key": "wms_pozos", "label": "Pozos", "layer": "Hidrocarburos:Pozos"},
    {"key": "wms_pozos_vm", "label": "Pozos Vaca Muerta", "layer": "Hidrocarburos:Pozos_VM"},
    {"key": "wms_concesiones", "label": "Concesiones (WMS)", "layer": "Hidrocarburos:Concesiones"},
    {"key": "wms_areas", "label": "Áreas Hidrocarburíferas (WMS)", "layer": "Hidrocarburos:Areas"},
]

# Bounding box obligatorio para Cuenca Neuquina (Neuquén, Río Negro, La Pampa, sur de Mendoza)
CUENCA_NQN_LAT_MIN, CUENCA_NQN_LAT_MAX = -40.5, -36.0
CUENCA_NQN_LON_MIN, CUENCA_NQN_LON_MAX = -71.0, -67.0

SOURCE_PRIORITY = {"manual": 3, "wfs_neuquen": 2, "ckan_nacion": 1, "wfs_nacion": 1}
DEDUP_RADIUS_KM = 0.15  # 150 metros

# Puntos menores de ductos en Res. 319/93 que no constituyen instalaciones de superficie relevantes
_NACION_SKIP_TOKENS = (
    "valvula", "cruce", "empalme", "mojon", "cartel", "poste", "trampa",
    "camara", "derivacion", "brida", "codo", "junta", "proteccion catodica",
    "rectificador", "venteo", "antorcha", "quema", "interconexion", "punto de medicion",
    "puente", "alcantarilla", "camino", "ruta", "alambrado", "tranquera",
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _in_cuenca_neuquina(lat: float, lon: float) -> bool:
    return (CUENCA_NQN_LAT_MIN <= lat <= CUENCA_NQN_LAT_MAX) and (CUENCA_NQN_LON_MIN <= lon <= CUENCA_NQN_LON_MAX)


def _extract_point_lat_lon(geom: Any, props: Dict[str, Any]) -> Optional[Tuple[float, float]]:
    if isinstance(geom, str) and geom.strip().startswith("{"):
        try:
            geom = json.loads(geom)
        except Exception:
            geom = None
    if isinstance(geom, dict):
        coords = geom.get("coordinates")
        gtype = str(geom.get("type") or "")
        if gtype == "Point" and isinstance(coords, (list, tuple)) and len(coords) >= 2:
            try:
                lon, lat = float(coords[0]), float(coords[1])
                if -90 <= lat <= 90 and -180 <= lon <= 180:
                    return lat, lon
            except (TypeError, ValueError):
                pass
        elif gtype == "MultiPoint" and isinstance(coords, list) and coords:
            try:
                lon, lat = float(coords[0][0]), float(coords[0][1])
                if -90 <= lat <= 90 and -180 <= lon <= 180:
                    return lat, lon
            except (TypeError, ValueError, IndexError):
                pass
    for lat_k, lon_k in (("LATITUD", "LONGITUD"), ("latitud", "longitud"), ("lat", "lon"), ("y", "x")):
        if props.get(lat_k) is not None and props.get(lon_k) is not None:
            try:
                lat, lon = float(str(props[lat_k]).replace(",", ".")), float(str(props[lon_k]).replace(",", "."))
                if -90 <= lat <= 90 and -180 <= lon <= 180:
                    return lat, lon
            except (TypeError, ValueError):
                pass
    return None


def _names_similar(a: str, b: str) -> bool:
    na = re.sub(r"[^a-z0-9]+", " ", _strip_accents_lower(a)).strip()
    nb = re.sub(r"[^a-z0-9]+", " ", _strip_accents_lower(b)).strip()
    if not na or not nb:
        return False
    if na == nb or na in nb or nb in na:
        return True
    ta = {w for w in na.split() if len(w) >= 3}
    tb = {w for w in nb.split() if len(w) >= 3}
    if not ta or not tb:
        return False
    return len(ta & tb) >= 1


def _parse_nacion_csv_text(csv_text: str, source_tag: str = "ckan_nacion") -> List[Dict[str, Any]]:
    """Parsea el CSV oficial de Res. 319/93 (P. Característicos) filtrando Cuenca Neuquina e instalaciones reales."""
    items: List[Dict[str, Any]] = []
    try:
        csv.field_size_limit(10_000_000)
    except Exception:
        pass
    # Normalizar \r sueltos que suelen romper csv.DictReader en archivos de Nación
    cleaned_text = csv_text.replace("\r\n", "\n").replace("\r", " ")
    reader = csv.DictReader(io.StringIO(cleaned_text, newline=""))
    idx = 0
    while True:
        try:
            row = next(reader)
        except StopIteration:
            break
        except csv.Error:
            continue
        idx += 1
        if not isinstance(row, dict):
            continue
        pt = _extract_point_lat_lon(row.get("geojson"), row)
        if not pt:
            continue
        lat, lon = pt
        if not _in_cuenca_neuquina(lat, lon):
            continue

        cuenca = _strip_accents_lower(str(row.get("cuenca") or row.get("CUENCA") or ""))
        if cuenca and "neuqu" not in cuenca:
            continue

        raw_tipo = sanear_texto(row.get("tipo") or row.get("TIPO") or row.get("tipo_instalacion") or "")
        desc = sanear_texto(row.get("descpc") or row.get("descripcion") or row.get("DESCRIPCION") or "")
        npc = sanear_texto(row.get("npc") or row.get("nombre") or row.get("NOMBRE") or "")
        empresa = sanear_texto(row.get("empresa_informante") or row.get("operador") or row.get("OPERADOR") or row.get("empresa") or "")
        area = sanear_texto(row.get("yacimiento") or row.get("YACIMIENTO") or row.get("area") or row.get("AREA") or "")

        # Descartar puntos menores de traza (válvulas, mojones, cruces, postes, etc.)
        check_skip = _strip_accents_lower(f"{raw_tipo} {desc} {npc}")
        if any(tok in check_skip for tok in _NACION_SKIP_TOKENS):
            continue

        nombre = npc or desc or raw_tipo
        if not nombre:
            continue
        # Si el tipo es solo genérico/vacío y no clasifica a ninguna instalación conocida, omitir ruido
        classified = classify_fixed_facility_type(nombre, desc, raw_tipo)
        if classified == "Otra Instalación Fija" and "planta" not in check_skip and "tanque" not in check_skip and "estacion" not in check_skip:
            continue

        ext_raw = str(row.get("id") or row.get("ID") or f"{npc}_{lat:.4f}_{lon:.4f}_{idx}").strip()
        det_parts = [p for p in [raw_tipo, desc if desc.lower() != nombre.lower() else "", "Res. 319/93 Nación"] if p]
        items.append(
            {
                "external_id": f"nac:{_slugify(ext_raw)[:48]}",
                "nombre": nombre[:120],
                "raw_tipo": raw_tipo,
                "empresa": empresa,
                "operadora": empresa,
                "yacimiento": area,
                "lat": lat,
                "lon": lon,
                "detalles": " · ".join(det_parts)[:300],
                "fuente_datos": source_tag,
            }
        )
    return items


def fetch_wfs_neuquen(timeout: int = 20) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Descarga instalaciones oficiales desde GeoServer WFS de Neuquén (JSON con fallback CSV)."""
    headers = {"User-Agent": "PetroMaps-SullApps-GISSync/2.0"}
    params_json = {
        "service": "WFS",
        "version": "2.0.0",
        "request": "GetFeature",
        "typeNames": "Hidrocarburos:Instalaciones",
        "outputFormat": "application/json",
        "srsName": "EPSG:4326",
    }
    raw_items: List[Dict[str, Any]] = []
    mode_used = "json"
    try:
        resp = requests.get(WFS_NEUQUEN_URL, params=params_json, headers=headers, timeout=timeout)
        resp.raise_for_status()
        data = json.loads(_decode_bytes_safe(resp.content))
        features = data.get("features") or []
        for idx, feat in enumerate(features):
            props = feat.get("properties") or {}
            pt = _extract_point_lat_lon(feat.get("geometry"), props)
            if not pt:
                continue
            lat, lon = pt
            if not _in_cuenca_neuquina(lat, lon):
                continue
            nombre = sanear_texto(props.get("NOMBRE") or props.get("INSTALACIO") or props.get("Nombre") or "")
            if not nombre:
                continue
            raw_tipo = sanear_texto(props.get("TIPO_INST") or props.get("Tipo instalación") or props.get("INSTALACIO") or "")
            operador = sanear_texto(props.get("OPERADOR_I") or props.get("Operador") or "")
            area = sanear_texto(props.get("AREA") or "")
            estado = sanear_texto(props.get("ESTADO") or "")
            obs = sanear_texto(props.get("OBSERVACIO") or "")
            ext_id = sanear_texto(props.get("ID_INST") or props.get("ID_NQN") or feat.get("id") or f"nqn_{idx}")

            det_parts = [p for p in [raw_tipo, f"Estado GIS: {estado}" if estado else "", obs] if p]
            raw_items.append(
                {
                    "external_id": f"nqn:{ext_id}",
                    "nombre": nombre,
                    "raw_tipo": raw_tipo,
                    "empresa": operador,
                    "operadora": operador,
                    "yacimiento": area,
                    "lat": lat,
                    "lon": lon,
                    "detalles": " · ".join(det_parts)[:300],
                    "fuente_datos": "wfs_neuquen",
                }
            )
    except Exception:
        mode_used = "csv"
        params_csv = dict(params_json, outputFormat="csv")
        resp = requests.get(WFS_NEUQUEN_URL, params=params_csv, headers=headers, timeout=timeout)
        resp.raise_for_status()
        reader = csv.DictReader(io.StringIO(_decode_bytes_safe(resp.content), newline=""))
        for idx, row in enumerate(reader):
            pt = _extract_point_lat_lon(None, row)
            if not pt:
                continue
            lat, lon = pt
            if not _in_cuenca_neuquina(lat, lon):
                continue
            nombre = sanear_texto(row.get("NOMBRE") or row.get("INSTALACIO") or "")
            if not nombre:
                continue
            raw_tipo = sanear_texto(row.get("TIPO_INST") or "")
            operador = sanear_texto(row.get("OPERADOR_I") or "")
            area = sanear_texto(row.get("AREA") or "")
            estado = sanear_texto(row.get("ESTADO") or "")
            ext_id = sanear_texto(row.get("ID_INST") or row.get("ID_NQN") or f"nqn_csv_{idx}")
            raw_items.append(
                {
                    "external_id": f"nqn:{ext_id}",
                    "nombre": nombre,
                    "raw_tipo": raw_tipo,
                    "empresa": operador,
                    "operadora": operador,
                    "yacimiento": area,
                    "lat": lat,
                    "lon": lon,
                    "detalles": " · ".join([p for p in [raw_tipo, f"Estado GIS: {estado}" if estado else ""] if p])[:300],
                    "fuente_datos": "wfs_neuquen",
                }
            )

    return raw_items, {"ok": True, "fetched": len(raw_items), "format": mode_used, "error": ""}


def fetch_ckan_nacion(timeout: int = 30) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """
    Fuente primaria de Nación: consulta la API CKAN oficial (`datos.gob.ar` con fallback
    `datos.energia.gob.ar`), ubica el recurso CSV más reciente de Res. 319/93 (P. Característicos)
    y filtra instalaciones de superficie dentro de la Cuenca Neuquina.
    """
    headers = {"User-Agent": "PetroMaps-SullApps-GISSync/2.0"}
    csv_url = ""
    pkg_title = ""
    last_err = ""

    for api_url, query in CKAN_SEARCH_URLS:
        try:
            r = requests.get(api_url, params={"q": query, "rows": 5}, headers=headers, timeout=22)
            r.raise_for_status()
            pkgs = (r.json().get("result") or {}).get("results") or []
            for p in pkgs:
                title = str(p.get("title") or "")
                if "319" in title or "caracter" in title.lower() or "instalaciones" in title.lower():
                    for res in p.get("resources") or []:
                        fmt = str(res.get("format") or "").upper()
                        url = str(res.get("url") or "").strip()
                        if url and (fmt == "CSV" or url.lower().endswith(".csv")):
                            csv_url = url
                            pkg_title = title
                            break
                if csv_url:
                    break
            if csv_url:
                break
        except Exception as exc:
            last_err = str(exc)

    if not csv_url:
        # Fallback a URL directa oficial verificada
        csv_url = NACION_RES319_DIRECT_CSV_URL
        pkg_title = "Instalaciones Res. 319/1993 (URL directa)"

    try:
        resp = requests.get(csv_url, headers=headers, timeout=timeout)
        resp.raise_for_status()
    except Exception as exc:
        return [], {
            "ok": False,
            "fetched": 0,
            "error": (
                f"El servidor de Energía Nación no respondió desde Streamlit Cloud ({exc}). "
                f"Usá el botón de descarga directa y carga manual CSV debajo (funciona desde IP Argentina)."
            ),
        }

    csv_text = _decode_bytes_safe(resp.content)
    items = _parse_nacion_csv_text(csv_text, source_tag="ckan_nacion")
    return items, {
        "ok": True,
        "fetched": len(items),
        "dataset": pkg_title,
        "resource_url": csv_url,
        "error": "",
    }


def _merge_and_persist_facilities(
    incoming: List[Dict[str, Any]],
    sources_report: Dict[str, Any],
    now_iso: str,
) -> Dict[str, Any]:
    existing_list = load_fixed_facilities()
    by_id: Dict[str, Dict[str, Any]] = {str(f.get("id")): f for f in existing_list if f.get("id")}
    by_ext_id: Dict[str, str] = {
        str(f.get("external_id")): str(f.get("id"))
        for f in existing_list
        if f.get("external_id")
    }

    inserted = 0
    updated = 0
    skipped_dup = 0
    dirty_records: List[Dict[str, Any]] = []

    for item in incoming:
        src = item["fuente_datos"]
        src_prio = SOURCE_PRIORITY.get(src, 1)
        ext_id = item["external_id"]
        lat = float(item["lat"])
        lon = float(item["lon"])
        nombre = item["nombre"]
        operadora = item.get("operadora", "")
        tipo_norm = classify_fixed_facility_type(nombre, item.get("detalles", ""), item.get("raw_tipo", ""))
        gms_str = decimal_to_gms(lat, lon)

        # 1. Mismo external_id
        if ext_id in by_ext_id:
            fid = by_ext_id[ext_id]
            cur = by_id.get(fid)
            if cur:
                cur_src = str(cur.get("fuente_datos") or "manual").lower()
                if cur_src == "manual" or SOURCE_PRIORITY.get(cur_src, 3) > src_prio:
                    skipped_dup += 1
                    continue
                cur.update(
                    {
                        "nombre": nombre,
                        "tipo": tipo_norm,
                        "empresa": operadora or cur.get("empresa", ""),
                        "operadora": operadora or cur.get("operadora", ""),
                        "yacimiento": item.get("yacimiento") or cur.get("yacimiento", ""),
                        "lat": lat,
                        "lon": lon,
                        "coordenadas_gms": gms_str,
                        "detalles": item.get("detalles", "") or cur.get("detalles", ""),
                        "ultima_sincronizacion": now_iso,
                        "updated_at": now_iso,
                    }
                )
                dirty_records.append(cur)
                updated += 1
                continue

        # 2. Deduplicación espacial (< 150 m) respetando prioridad manual > wfs_neuquen > ckan_nacion
        is_dup = False
        for cur in by_id.values():
            if cur.get("lat") is None or cur.get("lon") is None:
                continue
            d_km = haversine_km(lat, lon, float(cur["lat"]), float(cur["lon"]))
            if d_km < DEDUP_RADIUS_KM:
                cur_src = str(cur.get("fuente_datos") or "manual").lower()
                same_name_or_op = _names_similar(nombre, str(cur.get("nombre") or "")) or _names_similar(operadora, str(cur.get("operadora") or cur.get("empresa") or ""))
                if cur_src == "manual" or same_name_or_op or SOURCE_PRIORITY.get(cur_src, 1) >= src_prio:
                    is_dup = True
                    break

        if is_dup:
            skipped_dup += 1
            continue

        # 3. Nuevo registro oficial
        new_id = f"gis_{_slugify(ext_id)}_{_slugify(nombre)[:24]}"
        rec = {
            "id": new_id,
            "nombre": nombre,
            "tipo": tipo_norm,
            "empresa": operadora,
            "lat": lat,
            "lon": lon,
            "coordenadas_gms": gms_str,
            "yacimiento": item.get("yacimiento", ""),
            "operadora": operadora,
            "detalles": item.get("detalles", ""),
            "extras": [],
            "suggestions": [],
            "visible": True,
            "fuente_datos": src,
            "external_id": ext_id,
            "ultima_sincronizacion": now_iso,
            "autor": "GIS Neuquén (WFS)" if src == "wfs_neuquen" else "GIS Nación (CKAN Res. 319/93)",
            "autor_avatar": "",
            "autor_color": "#0F766E" if src == "wfs_neuquen" else "#1D4ED8",
            "updated_at": now_iso,
        }
        by_id[new_id] = rec
        by_ext_id[ext_id] = new_id
        dirty_records.append(rec)
        inserted += 1

    final_list = sorted(by_id.values(), key=lambda x: (str(x.get("tipo", "")).lower(), str(x.get("nombre", "")).lower()))
    _write_local_json(_FILE_FIXED_FACILITIES, final_list)

    sb_url, sb_headers = _sb_config()
    if sb_url and sb_headers and dirty_records:
        chunk_size = 100
        for i in range(0, len(dirty_records), chunk_size):
            chunk = dirty_records[i : i + chunk_size]
            try:
                r_sb = requests.post(f"{sb_url}/rest/v1/pm_fixed_facilities?on_conflict=id", headers=sb_headers, json=chunk, timeout=15)
                if r_sb.status_code >= 400:
                    compat_chunk = [
                        {
                            k: v
                            for k, v in rec.items()
                            if k not in ("autor_avatar", "autor_color", "extras", "suggestions", "coordenadas_gms", "fuente_datos", "external_id", "ultima_sincronizacion")
                        }
                        for rec in chunk
                    ]
                    requests.post(f"{sb_url}/rest/v1/pm_fixed_facilities?on_conflict=id", headers=sb_headers, json=compat_chunk, timeout=15)
            except Exception:
                pass

    any_ok = any(v.get("ok") for v in sources_report.values())
    summary = {
        "ok": any_ok,
        "last_sync": now_iso,
        "inserted": inserted,
        "updated": updated,
        "skipped_dup": skipped_dup,
        "total_facilities": len(final_list),
        "sources": sources_report,
    }
    save_sync_meta(summary, key="gis_facilities")
    return summary


def sync_gis_facilities(sync_neuquen: bool = True, sync_nacion: bool = True) -> Dict[str, Any]:
    """Ejecuta sincronización resiliente desde Neuquén (WFS) y Nación (CKAN datos.gob.ar)."""
    now_iso = _now_iso()
    sources_report: Dict[str, Any] = {}
    incoming: List[Dict[str, Any]] = []

    if sync_neuquen:
        try:
            items_nqn, rep_nqn = fetch_wfs_neuquen(timeout=20)
            incoming.extend(items_nqn)
            sources_report["wfs_neuquen"] = rep_nqn
        except Exception as exc:
            sources_report["wfs_neuquen"] = {"ok": False, "fetched": 0, "error": str(exc)}

    if sync_nacion:
        try:
            items_nac, rep_nac = fetch_ckan_nacion(timeout=90)
            incoming.extend(items_nac)
            sources_report["ckan_nacion"] = rep_nac
        except Exception as exc:
            sources_report["ckan_nacion"] = {"ok": False, "fetched": 0, "error": str(exc)}

    return _merge_and_persist_facilities(incoming, sources_report, now_iso)


def import_nacion_facilities_from_file(file_bytes: bytes, filename: str) -> Dict[str, Any]:
    """Permite subir manualmente el CSV o ZIP-SHP de Nación (Res. 319/93) desde el Panel Admin si el portal estuviera caído."""
    now_iso = _now_iso()
    ext = (filename or "").lower().rsplit(".", 1)[-1]
    items: List[Dict[str, Any]] = []

    try:
        if ext == "zip":
            import geopandas as gpd

            with tempfile.TemporaryDirectory() as tmpdir:
                with zipfile.ZipFile(io.BytesIO(file_bytes)) as zf:
                    zf.extractall(tmpdir)
                shp_path = ""
                for root_d, _, files in __import__("os").walk(tmpdir):
                    for fn in files:
                        if fn.lower().endswith(".shp"):
                            shp_path = __import__("os").path.join(root_d, fn)
                            break
                if not shp_path:
                    return {"ok": False, "error": "El ZIP no contiene un archivo .shp válido."}
                gdf = gpd.read_file(shp_path)
                if gdf.crs and gdf.crs.to_epsg() != 4326:
                    gdf = gdf.to_crs(epsg=4326)
                for idx, row in gdf.iterrows():
                    geom = row.geometry
                    if geom is None or geom.is_empty:
                        continue
                    pt_g = geom.centroid if geom.geom_type != "Point" else geom
                    lat, lon = float(pt_g.y), float(pt_g.x)
                    if not _in_cuenca_neuquina(lat, lon):
                        continue
                    props = row.to_dict()
                    raw_tipo = str(props.get("tipo") or props.get("TIPO") or "").strip()
                    desc = str(props.get("descpc") or props.get("DESCPC") or "").strip()
                    npc = str(props.get("npc") or props.get("NPC") or props.get("nombre") or "").strip()
                    emp = str(props.get("empresa_in") or props.get("empresa_informante") or props.get("OPERADOR") or "").strip()
                    check_skip = _strip_accents_lower(f"{raw_tipo} {desc} {npc}")
                    if any(tok in check_skip for tok in _NACION_SKIP_TOKENS):
                        continue
                    nombre = npc or desc or raw_tipo
                    if not nombre:
                        continue
                    items.append(
                        {
                            "external_id": f"nac_shp:{_slugify(nombre)}_{idx}",
                            "nombre": nombre[:120],
                            "raw_tipo": raw_tipo,
                            "empresa": emp,
                            "operadora": emp,
                            "yacimiento": "",
                            "lat": lat,
                            "lon": lon,
                            "detalles": f"{raw_tipo} · {desc} · Res. 319/93 (Manual)".strip()[:300],
                            "fuente_datos": "ckan_nacion",
                        }
                    )
        else:
            csv_text = _decode_bytes_safe(file_bytes)
            items = _parse_nacion_csv_text(csv_text, source_tag="ckan_nacion")
    except Exception as exc:
        return {"ok": False, "error": f"Error leyendo archivo de Nación: {exc}"}

    return _merge_and_persist_facilities(
        items,
        {"ckan_nacion": {"ok": True, "fetched": len(items), "dataset": f"Carga manual ({filename})", "error": ""}},
        now_iso,
    )


def sanitize_all_stored_facilities() -> Dict[str, int]:
    """
    Repara mojibake (tildes/eñes rotas como 'Ã³', 'Ã©') en todos los registros ya
    almacenados en `pm_fixed_facilities` (JSON local y Supabase).
    """
    all_fac = load_fixed_facilities()
    dirty: List[Dict[str, Any]] = []
    text_fields = ("nombre", "tipo", "empresa", "operadora", "yacimiento", "detalles", "autor")

    for fac in all_fac:
        changed = False
        for fld in text_fields:
            orig = str(fac.get(fld) or "")
            cleaned = sanear_texto(orig)
            if cleaned != orig:
                fac[fld] = cleaned
                changed = True
        if changed:
            fac["tipo"] = classify_fixed_facility_type(fac.get("nombre", ""), fac.get("detalles", ""), fac.get("tipo", ""))
            dirty.append(fac)

    if dirty:
        _write_local_json(_FILE_FIXED_FACILITIES, all_fac)
        sb_url, sb_headers = _sb_config()
        if sb_url and sb_headers:
            for i in range(0, len(dirty), 100):
                chunk = dirty[i : i + 100]
                try:
                    r_sb = requests.post(f"{sb_url}/rest/v1/pm_fixed_facilities?on_conflict=id", headers=sb_headers, json=chunk, timeout=15)
                    if r_sb.status_code >= 400:
                        compat = [
                            {k: v for k, v in r.items() if k not in ("autor_avatar", "autor_color", "extras", "suggestions", "coordenadas_gms", "fuente_datos", "external_id", "ultima_sincronizacion")}
                            for r in chunk
                        ]
                        requests.post(f"{sb_url}/rest/v1/pm_fixed_facilities?on_conflict=id", headers=sb_headers, json=compat, timeout=15)
                except Exception:
                    pass
    return {"checked": len(all_fac), "fixed": len(dirty)}


def _normalize_provincia_name(raw_prov: str, lat: float, lon: float) -> str:
    p = _strip_accents_lower(sanear_texto(raw_prov))
    if "rio negro" in p:
        return "Río Negro"
    if "pampa" in p:
        return "La Pampa"
    if "mendoza" in p:
        return "Mendoza"
    if "neuqu" in p:
        return "Neuquén"
    # Inferencia geográfica aproximada si el atributo provincia viene vacío
    if lat > -37.25:
        return "Mendoza" if lon < -68.4 else "La Pampa"
    if lon > -68.05 and lat < -37.5:
        return "Río Negro"
    return "Neuquén"


def sync_national_areas_cuenca_neuquina(file_bytes: Optional[bytes] = None, timeout: int = 45) -> Dict[str, Any]:
    """
    Descarga (o procesa desde archivo ZIP subido) la capa nacional de Concesiones de Explotación
    de la Secretaría de Energía, filtra a la Cuenca Neuquina (Río Negro, La Pampa y Sur de Mendoza)
    y guarda `data/areas_nacion_cuenca.geojson` para complementar el shapefile provincial de Neuquén.
    """
    import geopandas as gpd

    raw_zip = file_bytes
    used_url = ""
    if raw_zip is None:
        headers = {"User-Agent": "PetroMaps-SullApps-GISSync/2.0"}
        zip_url = ""
        try:
            r = requests.get(
                "https://datos.gob.ar/api/3/action/package_search",
                params={"q": "concesiones explotacion hidrocarburos", "rows": 5},
                headers=headers,
                timeout=18,
            )
            r.raise_for_status()
            for p in (r.json().get("result") or {}).get("results") or []:
                for res in p.get("resources") or []:
                    fmt = str(res.get("format") or "").upper()
                    url = str(res.get("url") or "").strip()
                    if url and (fmt == "SHP" or url.lower().endswith(".zip")):
                        zip_url = url
                        break
                if zip_url:
                    break
        except Exception:
            pass
        if not zip_url:
            zip_url = NACION_CONCESIONES_DIRECT_ZIP_URL
        used_url = zip_url
        try:
            resp = requests.get(zip_url, headers=headers, timeout=timeout)
            resp.raise_for_status()
            raw_zip = resp.content
        except Exception as exc:
            return {"ok": False, "count": 0, "error": f"No se pudo descargar concesiones nacionales: {exc}"}

    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            with zipfile.ZipFile(io.BytesIO(raw_zip)) as zf:
                zf.extractall(tmpdir)
            shp_path = ""
            for root_d, _, files in os.walk(tmpdir):
                for fn in files:
                    if fn.lower().endswith(".shp"):
                        shp_path = os.path.join(root_d, fn)
                        break
            if not shp_path:
                return {"ok": False, "count": 0, "error": "El archivo ZIP no contiene un .shp válido."}

            gdf = gpd.read_file(shp_path)
            if gdf.crs and gdf.crs.to_epsg() != 4326:
                gdf = gdf.to_crs(epsg=4326)

            cols_low = {c.lower(): c for c in gdf.columns}
            col_nom = next((cols_low[k] for k in ("nombre_de_", "nombre_area", "nombre", "area", "yacimiento", "concesion") if k in cols_low), None)
            col_op = next((cols_low[k] for k in ("empresa_op", "operador", "empresa_in", "empresa", "operadora") if k in cols_low), None)
            col_prov = next((cols_low[k] for k in ("provincia", "prov", "jurisdicci") if k in cols_low), None)
            col_cuenca = next((cols_low[k] for k in ("cuenca", "cuenca_sed") if k in cols_low), None)

            kept_rows = []
            for _, row in gdf.iterrows():
                geom = row.geometry
                if geom is None or geom.is_empty:
                    continue
                c_pt = geom.centroid
                lat, lon = float(c_pt.y), float(c_pt.x)
                if not _in_cuenca_neuquina(lat, lon):
                    continue
                cuenca_s = _strip_accents_lower(sanear_texto(row.get(col_cuenca) if col_cuenca else ""))
                if cuenca_s and "neuqu" not in cuenca_s:
                    continue
                prov_norm = _normalize_provincia_name(str(row.get(col_prov) if col_prov else ""), lat, lon)
                # Priorizar polígonos provinciales dentro de Neuquén (evitar duplicar áreas de NQN)
                if prov_norm == "Neuquén":
                    continue
                nom = sanear_texto(row.get(col_nom) if col_nom else "") or "Área s/n"
                op = sanear_texto(row.get(col_op) if col_op else "") or "Sin operadora"
                kept_rows.append(
                    {
                        "nombre": nom,
                        "operador": op,
                        "provincia": prov_norm,
                        "fuente_area": "nacion_ckan",
                        "geometry": geom,
                    }
                )

            if not kept_rows:
                return {"ok": False, "count": 0, "error": "No se encontraron polígonos de Río Negro, La Pampa o Mendoza en el archivo."}

            out_gdf = gpd.GeoDataFrame(kept_rows, crs="EPSG:4326")
            os.makedirs(_DATA_DIR, exist_ok=True)
            out_gdf.to_file(FILE_AREAS_NACION_CUENCA, driver="GeoJSON")
            by_prov = out_gdf["provincia"].value_counts().to_dict()
            return {"ok": True, "count": len(out_gdf), "by_provincia": by_prov, "source": used_url or "archivo_manual", "error": ""}
    except Exception as exc:
        return {"ok": False, "count": 0, "error": f"Error procesando shapefile nacional: {exc}"}
