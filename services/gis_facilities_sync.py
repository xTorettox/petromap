"""
PetroMaps — Sincronización Automática GIS de Instalaciones Fijas (Cuenca Neuquina).
Fuentes oficiales:
  1. Subsecretaría de Hidrocarburos de Neuquén (GeoServer WFS: Hidrocarburos:Instalaciones)
  2. Secretaría de Energía de la Nación (WFS Res. 319/93, filtrado espacialmente a Cuenca Neuquina)

Reglas críticas:
  - Prioridad: manual > wfs_neuquen > wfs_nacion.
  - NUNCA sobrescribe ni elimina registros con fuente_datos == 'manual'.
  - Deduplicación espacial (< 150 m Haversine) + por external_id para idempotencia total.
  - Ejecución aislada con timeout por fuente: si una falla, la otra sincroniza sin romper la app.
"""

from __future__ import annotations

import csv
import io
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import requests

from .fleet_store import (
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

# Bounding box obligatorio para Cuenca Neuquina (Neuquén, Río Negro, La Pampa, sur de Mendoza)
CUENCA_NQN_LAT_MIN, CUENCA_NQN_LAT_MAX = -40.5, -36.0
CUENCA_NQN_LON_MIN, CUENCA_NQN_LON_MAX = -71.0, -67.0

SOURCE_PRIORITY = {"manual": 3, "wfs_neuquen": 2, "wfs_nacion": 1}
DEDUP_RADIUS_KM = 0.15  # 150 metros


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _in_cuenca_neuquina(lat: float, lon: float) -> bool:
    return (CUENCA_NQN_LAT_MIN <= lat <= CUENCA_NQN_LAT_MAX) and (CUENCA_NQN_LON_MIN <= lon <= CUENCA_NQN_LON_MAX)


def _extract_point_lat_lon(geom: Any, props: Dict[str, Any]) -> Optional[Tuple[float, float]]:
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


def fetch_wfs_neuquen(timeout: int = 20) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Descarga instalaciones oficiales desde GeoServer WFS de Neuquén (JSON con fallback CSV)."""
    headers = {"User-Agent": "PetroMaps-SullApps-GISSync/1.0"}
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
        data = resp.json()
        features = data.get("features") or []
        for idx, feat in enumerate(features):
            props = feat.get("properties") or {}
            pt = _extract_point_lat_lon(feat.get("geometry"), props)
            if not pt:
                continue
            lat, lon = pt
            if not _in_cuenca_neuquina(lat, lon):
                continue
            nombre = str(props.get("NOMBRE") or props.get("INSTALACIO") or props.get("Nombre") or "").strip()
            if not nombre:
                continue
            raw_tipo = str(props.get("TIPO_INST") or props.get("Tipo instalación") or props.get("INSTALACIO") or "").strip()
            operador = str(props.get("OPERADOR_I") or props.get("Operador") or "").strip()
            area = str(props.get("AREA") or "").strip()
            estado = str(props.get("ESTADO") or "").strip()
            obs = str(props.get("OBSERVACIO") or "").strip()
            ext_id = str(props.get("ID_INST") or props.get("ID_NQN") or feat.get("id") or f"nqn_{idx}").strip()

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
        # Fallback automático a CSV
        mode_used = "csv"
        params_csv = dict(params_json, outputFormat="csv")
        resp = requests.get(WFS_NEUQUEN_URL, params=params_csv, headers=headers, timeout=timeout)
        resp.raise_for_status()
        reader = csv.DictReader(io.StringIO(resp.text))
        for idx, row in enumerate(reader):
            pt = _extract_point_lat_lon(None, row)
            if not pt:
                continue
            lat, lon = pt
            if not _in_cuenca_neuquina(lat, lon):
                continue
            nombre = str(row.get("NOMBRE") or row.get("INSTALACIO") or "").strip()
            if not nombre:
                continue
            raw_tipo = str(row.get("TIPO_INST") or "").strip()
            operador = str(row.get("OPERADOR_I") or "").strip()
            area = str(row.get("AREA") or "").strip()
            estado = str(row.get("ESTADO") or "").strip()
            ext_id = str(row.get("ID_INST") or row.get("ID_NQN") or f"nqn_csv_{idx}").strip()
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


def fetch_wfs_nacion(timeout: int = 16) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """
    Consulta GetCapabilities en Secretaría de Energía de la Nación (Res. 319/93),
    ubica la capa de instalaciones de superficie y descarga features dentro de la Cuenca Neuquina.
    """
    headers = {"User-Agent": "PetroMaps-SullApps-GISSync/1.0"}
    cap_resp = requests.get(
        WFS_NACION_URL,
        params={"service": "WFS", "version": "1.1.0", "request": "GetCapabilities"},
        headers=headers,
        timeout=timeout,
    )
    cap_resp.raise_for_status()
    root = ET.fromstring(cap_resp.content)
    layer_names = [e.text.strip() for e in root.iter() if e.tag.endswith("Name") and e.text]

    # Priorizar capas de instalaciones / plantas / baterías / 319
    target_layer = ""
    for kw in ("instalaciones", "planta", "bateria", "319", "superficie"):
        for ln in layer_names:
            if kw in ln.lower():
                target_layer = ln
                break
        if target_layer:
            break

    if not target_layer:
        return [], {"ok": False, "fetched": 0, "error": "No se detectó capa de instalaciones en GetCapabilities de Nación."}

    resp = requests.get(
        WFS_NACION_URL,
        params={
            "service": "WFS",
            "version": "1.1.0",
            "request": "GetFeature",
            "typeName": target_layer,
            "outputFormat": "application/json",
            "srsName": "EPSG:4326",
        },
        headers=headers,
        timeout=timeout,
    )
    resp.raise_for_status()
    data = resp.json()
    raw_items: List[Dict[str, Any]] = []
    for idx, feat in enumerate(data.get("features") or []):
        props = feat.get("properties") or {}
        pt = _extract_point_lat_lon(feat.get("geometry"), props)
        if not pt:
            continue
        lat, lon = pt
        if not _in_cuenca_neuquina(lat, lon):
            continue
        cuenca = _strip_accents_lower(str(props.get("cuenca") or props.get("CUENCA") or ""))
        if cuenca and "neuqu" not in cuenca:
            continue

        nombre = str(props.get("nombre") or props.get("NOMBRE") or props.get("instalacion") or props.get("INSTALACION") or "").strip()
        if not nombre:
            continue
        raw_tipo = str(props.get("tipo") or props.get("TIPO") or props.get("tipo_instalacion") or "").strip()
        operador = str(props.get("operador") or props.get("OPERADOR") or props.get("empresa") or props.get("EMPRESA") or "").strip()
        area = str(props.get("yacimiento") or props.get("YACIMIENTO") or props.get("area") or props.get("AREA") or "").strip()
        ext_id = str(props.get("id") or props.get("ID") or feat.get("id") or f"nac_{idx}").strip()

        raw_items.append(
            {
                "external_id": f"nac:{ext_id}",
                "nombre": nombre,
                "raw_tipo": raw_tipo,
                "empresa": operador,
                "operadora": operador,
                "yacimiento": area,
                "lat": lat,
                "lon": lon,
                "detalles": f"{raw_tipo} (Res. 319/93 Nación)".strip()[:300],
                "fuente_datos": "wfs_nacion",
            }
        )

    return raw_items, {"ok": True, "fetched": len(raw_items), "layer": target_layer, "error": ""}


def sync_gis_facilities(sync_neuquen: bool = True, sync_nacion: bool = True) -> Dict[str, Any]:
    """
    Ejecuta la sincronización resiliente de instalaciones fijas desde Neuquén y Nación:
    - Respeta prioridad manual > wfs_neuquen > wfs_nacion.
    - Nunca pisa registros manuales.
    - Deduplica por external_id y espacialmente (< 150 m Haversine).
    - Persiste en lote en JSON local + Supabase REST.
    """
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
            items_nac, rep_nac = fetch_wfs_nacion(timeout=16)
            incoming.extend(items_nac)
            sources_report["wfs_nacion"] = rep_nac
        except Exception as exc:
            sources_report["wfs_nacion"] = {"ok": False, "fetched": 0, "error": str(exc)}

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

        # 1. ¿Ya existe por external_id?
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

        # 2. Deduplicación espacial (< 150 m) contra todos los registros existentes (manuales o de mayor/igual prioridad)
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
            "autor": "GIS Neuquén (WFS)" if src == "wfs_neuquen" else "GIS Nación (Res. 319/93)",
            "autor_avatar": "",
            "autor_color": "#0F766E" if src == "wfs_neuquen" else "#1D4ED8",
            "updated_at": now_iso,
        }
        by_id[new_id] = rec
        by_ext_id[ext_id] = new_id
        dirty_records.append(rec)
        inserted += 1

    # Guardar todo en disco local + batch upsert en Supabase (chunks de 100)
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
