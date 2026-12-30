"""
PetroMaps — Almacenamiento Persistente de Flotas, Empresas, Bases Sullair y Sync Meta.
Patrón híbrido: Supabase REST (si SUPABASE_URL y SUPABASE_KEY están en st.secrets)
con respaldo automático en archivos JSON locales dentro de `data/`.
"""

from __future__ import annotations

import json
import os
import re
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import requests
import streamlit as st

from .geo_helpers import classify_fixed_facility_type, decimal_to_gms, haversine_km

_BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_DATA_DIR = os.path.join(_BASE_DIR, "data")

_FILE_COMPANIES = os.path.join(_DATA_DIR, "pm_companies.json")
_FILE_EQUIPMENT = os.path.join(_DATA_DIR, "pm_equipment.json")
_FILE_BASES = os.path.join(_DATA_DIR, "puntos_fijos.json")
_FILE_FIXED_FACILITIES = os.path.join(_DATA_DIR, "pm_fixed_facilities.json")
_FILE_SYNC_META = os.path.join(_DATA_DIR, "pm_sync_meta.json")

SUPABASE_SQL_SCHEMA = """
-- Ejecutar una única vez en Supabase SQL Editor para persistencia en la nube de PetroMaps
CREATE TABLE IF NOT EXISTS pm_companies (
    id TEXT PRIMARY KEY,
    nombre TEXT NOT NULL UNIQUE,
    base_nombre TEXT DEFAULT '',
    base_lat DOUBLE PRECISION,
    base_lon DOUBLE PRECISION,
    salesforce_id TEXT DEFAULT '',
    notas TEXT DEFAULT '',
    autor TEXT DEFAULT 'Sistema',
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS pm_equipment (
    id TEXT PRIMARY KEY,
    nombre TEXT NOT NULL,
    empresa TEXT NOT NULL,
    familia TEXT NOT NULL DEFAULT 'Perforador (RIG)',
    estado TEXT NOT NULL DEFAULT 'activo',
    visible BOOLEAN DEFAULT TRUE,
    lat DOUBLE PRECISION,
    lon DOUBLE PRECISION,
    yacimiento TEXT DEFAULT '',
    operadora TEXT DEFAULT '',
    next_lat DOUBLE PRECISION,
    next_lon DOUBLE PRECISION,
    next_yacimiento TEXT DEFAULT '',
    next_operadora TEXT DEFAULT '',
    next_label TEXT DEFAULT '',
    extras JSONB DEFAULT '[]'::jsonb,
    suggestions JSONB DEFAULT '[]'::jsonb,
    detalles TEXT DEFAULT '',
    source TEXT DEFAULT 'manual',
    autor TEXT DEFAULT 'Sistema',
    autor_avatar TEXT DEFAULT '',
    autor_color TEXT DEFAULT '',
    location_updated_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS pm_sullair_bases (
    id TEXT PRIMARY KEY,
    nombre TEXT NOT NULL,
    coords_raw TEXT DEFAULT '',
    lat DOUBLE PRECISION NOT NULL,
    lon DOUBLE PRECISION NOT NULL,
    categoria TEXT DEFAULT 'Base Operativa',
    color TEXT DEFAULT '#009639',
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS pm_fixed_facilities (
    id TEXT PRIMARY KEY,
    nombre TEXT NOT NULL,
    tipo TEXT NOT NULL DEFAULT 'PTC (Planta de Tratamiento de Crudo)',
    empresa TEXT DEFAULT '',
    lat DOUBLE PRECISION NOT NULL,
    lon DOUBLE PRECISION NOT NULL,
    coordenadas_gms TEXT DEFAULT '',
    yacimiento TEXT DEFAULT '',
    operadora TEXT DEFAULT '',
    detalles TEXT DEFAULT '',
    extras JSONB DEFAULT '[]'::jsonb,
    suggestions JSONB DEFAULT '[]'::jsonb,
    visible BOOLEAN DEFAULT TRUE,
    fuente_datos TEXT DEFAULT 'manual',
    external_id TEXT DEFAULT '',
    ultima_sincronizacion TIMESTAMPTZ,
    autor TEXT DEFAULT 'Sistema',
    autor_avatar TEXT DEFAULT '',
    autor_color TEXT DEFAULT '',
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

-- Migración idempotente para tablas existentes en Supabase
ALTER TABLE pm_fixed_facilities
    ADD COLUMN IF NOT EXISTS coordenadas_gms TEXT DEFAULT '',
    ADD COLUMN IF NOT EXISTS fuente_datos TEXT DEFAULT 'manual',
    ADD COLUMN IF NOT EXISTS external_id TEXT DEFAULT '',
    ADD COLUMN IF NOT EXISTS ultima_sincronizacion TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS extras JSONB DEFAULT '[]'::jsonb,
    ADD COLUMN IF NOT EXISTS suggestions JSONB DEFAULT '[]'::jsonb,
    ADD COLUMN IF NOT EXISTS autor_avatar TEXT DEFAULT '',
    ADD COLUMN IF NOT EXISTS autor_color TEXT DEFAULT '';

CREATE TABLE IF NOT EXISTS pm_sync_meta (
    key TEXT PRIMARY KEY,
    payload JSONB DEFAULT '{}'::jsonb,
    updated_at TIMESTAMPTZ DEFAULT NOW()
);
""".strip()

DEFAULT_COMPANIES = [
    {"id": "comp_nabors", "nombre": "Nabors", "base_nombre": "Base Nabors Neuquén", "base_lat": -38.9125, "base_lon": -68.0985, "salesforce_id": "", "notas": "Perforación"},
    {"id": "comp_hp", "nombre": "Helmerich & Payne", "base_nombre": "Base H&P Neuquén", "base_lat": -38.9080, "base_lon": -68.1050, "salesforce_id": "", "notas": "Perforación (Sync KML)"},
    {"id": "comp_dls", "nombre": "DLS Archer", "base_nombre": "Base DLS Neuquén", "base_lat": -38.9150, "base_lon": -68.0820, "salesforce_id": "", "notas": "Perforación / Workover"},
    {"id": "comp_sanantonio", "nombre": "San Antonio Internacional", "base_nombre": "Base SAI Neuquén", "base_lat": -38.9200, "base_lon": -68.0750, "salesforce_id": "", "notas": "Perforación / Pulling / Workover"},
    {"id": "comp_halliburton", "nombre": "Halliburton", "base_nombre": "Base Halliburton Añelo", "base_lat": -38.3520, "base_lon": -68.7890, "salesforce_id": "", "notas": "Fractura / Coiled Tubing / Wireline"},
    {"id": "comp_slb", "nombre": "SLB (Schlumberger)", "base_nombre": "Base SLB Añelo", "base_lat": -38.3490, "base_lon": -68.7950, "salesforce_id": "", "notas": "Fractura / Wireline / Coiled Tubing"},
    {"id": "comp_calfrac", "nombre": "Calfrac", "base_nombre": "Base Calfrac Añelo", "base_lat": -38.3560, "base_lon": -68.7820, "salesforce_id": "", "notas": "Set de Fractura"},
    {"id": "comp_tenaris", "nombre": "Tenaris", "base_nombre": "Base Tenaris Añelo", "base_lat": -38.3580, "base_lon": -68.7990, "salesforce_id": "", "notas": "Set de Fractura / Coiled Tubing"},
    {"id": "comp_weatherford", "nombre": "Weatherford", "base_nombre": "Base Weatherford Neuquén", "base_lat": -38.9100, "base_lon": -68.0910, "salesforce_id": "", "notas": "Wireline / Pulling"},
    {"id": "comp_pecom", "nombre": "Pecom", "base_nombre": "Base Pecom Neuquén", "base_lat": -38.9180, "base_lon": -68.0940, "salesforce_id": "", "notas": "Servicios Petroleros"},
]

DEFAULT_NABORS_RIGS = ["F03", "F07", "F10", "F35", "F36", "990", "991"]


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _slugify(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", str(text or "").strip().lower()).strip("_")
    return s or uuid.uuid4().hex[:8]


def _sb_config() -> Tuple[Optional[str], Optional[Dict[str, str]]]:
    try:
        sb_url = str(st.secrets.get("SUPABASE_URL", "")).strip().rstrip("/")
        sb_key = str(st.secrets.get("SUPABASE_KEY", "")).strip()
        if sb_url and sb_key:
            return sb_url, {
                "apikey": sb_key,
                "Authorization": f"Bearer {sb_key}",
                "Content-Type": "application/json",
                "Prefer": "resolution=merge-duplicates,return=minimal",
            }
    except Exception:
        pass
    return None, None


def _read_local_json(path: str, default: Any) -> Any:
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return default


def _write_local_json(path: str, data: Any) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


# ==============================================================================
# EMPRESAS
# ==============================================================================
def load_companies() -> List[Dict[str, Any]]:
    sb_url, headers = _sb_config()
    if sb_url and headers:
        try:
            resp = requests.get(f"{sb_url}/rest/v1/pm_companies?select=*&order=nombre.asc", headers=headers, timeout=4)
            if resp.status_code == 200:
                rows = resp.json()
                if isinstance(rows, list) and rows:
                    _write_local_json(_FILE_COMPANIES, rows)
                    return rows
        except Exception:
            pass

    local = _read_local_json(_FILE_COMPANIES, None)
    if isinstance(local, list) and local:
        return local

    # Seed inicial
    now = _now_iso()
    seeded = [dict(c, autor="Sistema", updated_at=now) for c in DEFAULT_COMPANIES]
    _write_local_json(_FILE_COMPANIES, seeded)
    return seeded


def upsert_company(company: Dict[str, Any], autor: str = "Sistema") -> Dict[str, Any]:
    nombre = str(company.get("nombre") or "").strip()
    if not nombre:
        raise ValueError("El nombre de la empresa es obligatorio.")

    companies = load_companies()
    existing = next((c for c in companies if str(c.get("nombre", "")).strip().lower() == nombre.lower()), None)
    cid = str(company.get("id") or (existing["id"] if existing else f"comp_{_slugify(nombre)}"))

    rec = {
        "id": cid,
        "nombre": nombre,
        "base_nombre": str(company.get("base_nombre") or (existing.get("base_nombre", "") if existing else "")).strip(),
        "base_lat": _to_float_or_none(company.get("base_lat", existing.get("base_lat") if existing else None)),
        "base_lon": _to_float_or_none(company.get("base_lon", existing.get("base_lon") if existing else None)),
        "salesforce_id": str(company.get("salesforce_id") or (existing.get("salesforce_id", "") if existing else "")).strip(),
        "notas": str(company.get("notas") or (existing.get("notas", "") if existing else "")).strip(),
        "autor": autor or "Sistema",
        "updated_at": _now_iso(),
    }

    companies = [c for c in companies if c.get("id") != cid]
    companies.append(rec)
    companies.sort(key=lambda x: str(x.get("nombre", "")).lower())
    _write_local_json(_FILE_COMPANIES, companies)

    sb_url, headers = _sb_config()
    if sb_url and headers:
        try:
            requests.post(f"{sb_url}/rest/v1/pm_companies?on_conflict=id", headers=headers, json=[rec], timeout=5)
        except Exception:
            pass
    return rec


def delete_company(company_id: str) -> None:
    companies = [c for c in load_companies() if c.get("id") != company_id]
    _write_local_json(_FILE_COMPANIES, companies)
    sb_url, headers = _sb_config()
    if sb_url and headers:
        try:
            requests.delete(f"{sb_url}/rest/v1/pm_companies?id=eq.{company_id}", headers=headers, timeout=5)
        except Exception:
            pass


# ==============================================================================
# EQUIPOS / FLOTAS (Persistencia permanente activos + en_base + inactivos)
# ==============================================================================
def _to_float_or_none(val: Any) -> Optional[float]:
    if val is None or val == "":
        return None
    try:
        f = float(val)
        return None if (f != f) else f  # NaN check
    except (TypeError, ValueError):
        return None


def load_equipment() -> List[Dict[str, Any]]:
    sb_url, headers = _sb_config()
    if sb_url and headers:
        try:
            resp = requests.get(f"{sb_url}/rest/v1/pm_equipment?select=*&order=empresa.asc,nombre.asc", headers=headers, timeout=5)
            if resp.status_code == 200:
                rows = resp.json()
                if isinstance(rows, list) and rows:
                    _write_local_json(_FILE_EQUIPMENT, rows)
                    return rows
        except Exception:
            pass

    local = _read_local_json(_FILE_EQUIPMENT, None)
    if isinstance(local, list) and local:
        return local

    # Seed inicial con perforadores Nabors persistentes en base
    now = _now_iso()
    seeded: List[Dict[str, Any]] = []
    for rig in DEFAULT_NABORS_RIGS:
        seeded.append(
            {
                "id": f"eq_nabors_{_slugify(rig)}",
                "nombre": rig,
                "empresa": "Nabors",
                "familia": "Perforador (RIG)",
                "estado": "en_base",
                "visible": True,
                "lat": -38.9125,
                "lon": -68.0985,
                "yacimiento": "",
                "operadora": "",
                "next_lat": None,
                "next_lon": None,
                "next_yacimiento": "",
                "next_operadora": "",
                "next_label": "",
                "extras": [],
                "detalles": "En base operativa Nabors",
                "source": "seed",
                "autor": "Sistema",
                "location_updated_at": now,
                "updated_at": now,
            }
        )
    _write_local_json(_FILE_EQUIPMENT, seeded)
    return seeded


def upsert_equipment(eq: Dict[str, Any], autor: str = "Sistema") -> Dict[str, Any]:
    nombre = str(eq.get("nombre") or "").strip()
    empresa = str(eq.get("empresa") or "").strip()
    if not nombre or not empresa:
        raise ValueError("Nombre de equipo y Empresa son obligatorios.")

    all_eq = load_equipment()
    eq_id = str(eq.get("id") or "").strip()
    existing = None
    if eq_id:
        existing = next((x for x in all_eq if x.get("id") == eq_id), None)
    if existing is None:
        existing = next(
            (
                x
                for x in all_eq
                if str(x.get("nombre", "")).strip().lower() == nombre.lower()
                and str(x.get("empresa", "")).strip().lower() == empresa.lower()
            ),
            None,
        )
    final_id = eq_id or (existing["id"] if existing else f"eq_{_slugify(empresa)}_{_slugify(nombre)}")

    now = _now_iso()
    new_lat = _to_float_or_none(eq.get("lat", existing.get("lat") if existing else None))
    new_lon = _to_float_or_none(eq.get("lon", existing.get("lon") if existing else None))

    # Conservar location_updated_at si el equipo no se movió más de 100 m (para alertas reales de permanencia)
    loc_updated_at = eq.get("location_updated_at")
    if not loc_updated_at:
        if existing and existing.get("lat") is not None and existing.get("lon") is not None and new_lat is not None and new_lon is not None:
            moved_km = haversine_km(float(existing["lat"]), float(existing["lon"]), new_lat, new_lon)
            if moved_km < 0.1:
                loc_updated_at = existing.get("location_updated_at") or existing.get("updated_at") or now
            else:
                loc_updated_at = now
        elif existing and new_lat is None and new_lon is None:
            loc_updated_at = existing.get("location_updated_at") or now
        else:
            loc_updated_at = now

    extras_val = eq.get("extras")
    if extras_val is None:
        extras_val = existing.get("extras", []) if existing else []
    if not isinstance(extras_val, list):
        extras_val = []

    sugg_val = eq.get("suggestions")
    if sugg_val is None:
        sugg_val = existing.get("suggestions", []) if existing else []
    if not isinstance(sugg_val, list):
        sugg_val = []

    rec = {
        "id": final_id,
        "nombre": nombre,
        "empresa": empresa,
        "familia": str(eq.get("familia") or (existing.get("familia") if existing else "Perforador (RIG)")),
        "estado": str(eq.get("estado") or (existing.get("estado") if existing else "activo")).lower(),
        "visible": bool(eq.get("visible", existing.get("visible", True) if existing else True)),
        "lat": new_lat,
        "lon": new_lon,
        "yacimiento": str(eq.get("yacimiento") if "yacimiento" in eq else (existing.get("yacimiento", "") if existing else "")).strip(),
        "operadora": str(eq.get("operadora") if "operadora" in eq else (existing.get("operadora", "") if existing else "")).strip(),
        "next_lat": _to_float_or_none(eq.get("next_lat") if "next_lat" in eq else (existing.get("next_lat") if existing else None)),
        "next_lon": _to_float_or_none(eq.get("next_lon") if "next_lon" in eq else (existing.get("next_lon") if existing else None)),
        "next_yacimiento": str(eq.get("next_yacimiento") if "next_yacimiento" in eq else (existing.get("next_yacimiento", "") if existing else "")).strip(),
        "next_operadora": str(eq.get("next_operadora") if "next_operadora" in eq else (existing.get("next_operadora", "") if existing else "")).strip(),
        "next_label": str(eq.get("next_label") if "next_label" in eq else (existing.get("next_label", "") if existing else "")).strip(),
        "next_start_date": str(eq.get("next_start_date") if "next_start_date" in eq else (existing.get("next_start_date", "") if existing else "")).strip(),
        "extras": extras_val,
        "suggestions": sugg_val,
        "detalles": str(eq.get("detalles") if "detalles" in eq else (existing.get("detalles", "") if existing else "")).strip(),
        "source": str(eq.get("source") or (existing.get("source") if existing else "manual")),
        "autor": str(autor or eq.get("autor") or (existing.get("autor") if existing else "Sistema")),
        "autor_avatar": str(eq.get("autor_avatar") if "autor_avatar" in eq else (existing.get("autor_avatar", "") if existing else "")).strip(),
        "autor_color": str(eq.get("autor_color") if "autor_color" in eq else (existing.get("autor_color", "") if existing else "")).strip(),
        "location_updated_at": loc_updated_at,
        "updated_at": now,
    }

    all_eq = [x for x in all_eq if x.get("id") != final_id]
    all_eq.append(rec)
    all_eq.sort(key=lambda x: (str(x.get("empresa", "")).lower(), str(x.get("nombre", "")).lower()))
    _write_local_json(_FILE_EQUIPMENT, all_eq)

    sb_url, headers = _sb_config()
    if sb_url and headers:
        try:
            r_sb = requests.post(f"{sb_url}/rest/v1/pm_equipment?on_conflict=id", headers=headers, json=[rec], timeout=5)
            if r_sb.status_code >= 400:
                rec_compat = {k: v for k, v in rec.items() if k not in ("autor_avatar", "autor_color", "suggestions", "next_start_date")}
                requests.post(f"{sb_url}/rest/v1/pm_equipment?on_conflict=id", headers=headers, json=[rec_compat], timeout=5)
        except Exception:
            pass
    return rec


def bulk_upsert_equipment(records: List[Dict[str, Any]], autor: str = "Sistema") -> int:
    """Actualiza/inserta varios equipos eficientemente preservando location_updated_at si no cambiaron de lugar."""
    if not records:
        return 0
    count = 0
    for r in records:
        upsert_equipment(r, autor=r.get("autor") or autor)
        count += 1
    return count


def promote_equipment_next_to_current(eq_id: str, autor: str = "Sistema") -> Optional[Dict[str, Any]]:
    """Confirma el DTM: pasa la próxima locación (NEW) a ubicación actual y reinicia la fecha de permanencia."""
    all_eq = load_equipment()
    target = next((x for x in all_eq if x.get("id") == eq_id), None)
    if not target or target.get("next_lat") is None or target.get("next_lon") is None:
        return None
    target["lat"] = float(target["next_lat"])
    target["lon"] = float(target["next_lon"])
    target["yacimiento"] = str(target.get("next_yacimiento") or target.get("yacimiento") or "")
    target["operadora"] = str(target.get("next_operadora") or target.get("operadora") or "")
    target["next_lat"] = None
    target["next_lon"] = None
    target["next_yacimiento"] = ""
    target["next_operadora"] = ""
    target["next_label"] = ""
    target["estado"] = "activo"
    target["location_updated_at"] = _now_iso()
    return upsert_equipment(target, autor=autor)


def delete_equipment(eq_id: str) -> None:
    all_eq = [x for x in load_equipment() if x.get("id") != eq_id]
    _write_local_json(_FILE_EQUIPMENT, all_eq)
    sb_url, headers = _sb_config()
    if sb_url and headers:
        try:
            requests.delete(f"{sb_url}/rest/v1/pm_equipment?id=eq.{eq_id}", headers=headers, timeout=5)
        except Exception:
            pass


# ==============================================================================
# BASES SULLAIR ARGENTINA (Todo el país, separables por capa Cuenca NQN vs País)
# ==============================================================================
DEFAULT_SULLAIR_BASES_ALL: List[Dict[str, Any]] = [
    {"id": "base_neuquen", "nombre": "Base Sullair Neuquén", "categoria": "Base Central · Alquileres", "region": "Cuenca Neuquina", "direccion": "Industriales Neuquinos 2920, Neuquén", "lat": -38.903778, "lon": -68.086028, "coords_raw": "38°54'13.6\"S 68°05'09.7\"W", "color": "#009639"},
    {"id": "base_anelo", "nombre": "Base Sullair Añelo", "categoria": "Base Operativa · Alquileres", "region": "Cuenca Neuquina", "direccion": "Parque Industrial Municipal de Añelo, Neuquén", "lat": -38.339444, "lon": -68.821639, "coords_raw": "38°20'22.0\"S 68°49'17.9\"W", "color": "#009639"},
    {"id": "base_caba_central", "nombre": "Sullair CABA — Oficina Central", "categoria": "Administración y Ventas", "region": "Resto del País", "direccion": "Gonçalves Días 1145, CABA", "lat": -34.651200, "lon": -58.382100, "coords_raw": "34°39'04.3\"S 58°22'55.6\"W", "color": "#009639"},
    {"id": "base_caba_alquiler", "nombre": "Sullair CABA — Oficina Alquiler", "categoria": "Alquileres", "region": "Resto del País", "direccion": "Pedro de Luján 2415, CABA", "lat": -34.655800, "lon": -58.390500, "coords_raw": "34°39'20.9\"S 58°23'25.8\"W", "color": "#009639"},
    {"id": "base_panamericana", "nombre": "Base Sullair Panamericana", "categoria": "Alquileres", "region": "Resto del País", "direccion": "Colectora Este esq. España, GBA", "lat": -34.482900, "lon": -58.617400, "coords_raw": "34°28'58.4\"S 58°37'02.6\"W", "color": "#009639"},
    {"id": "base_comodoro", "nombre": "Base Sullair Comodoro Rivadavia", "categoria": "Alquileres", "region": "Resto del País", "direccion": "Ruta 26 km 1.11, Chubut", "lat": -45.887800, "lon": -67.532200, "coords_raw": "45°53'16.1\"S 67°31'55.9\"W", "color": "#009639"},
    {"id": "base_bahia_blanca", "nombre": "Base Sullair Bahía Blanca", "categoria": "Alquileres", "region": "Resto del País", "direccion": "Félix Frías 245, Buenos Aires", "lat": -38.742100, "lon": -62.256800, "coords_raw": "38°44'31.6\"S 62°15'24.5\"W", "color": "#009639"},
    {"id": "base_mendoza", "nombre": "Base Sullair Mendoza", "categoria": "Alquileres", "region": "Resto del País", "direccion": "Carril Rodríguez Peña 4457, Maipú, Mendoza", "lat": -32.948200, "lon": -68.789600, "coords_raw": "32°56'53.5\"S 68°47'22.6\"W", "color": "#009639"},
    {"id": "base_cordoba", "nombre": "Base Sullair Córdoba", "categoria": "Alquileres y Ventas", "region": "Resto del País", "direccion": "Av. Circunvalación Colectora Sur, Córdoba", "lat": -31.464800, "lon": -64.173100, "coords_raw": "31°27'53.3\"S 64°10'23.2\"W", "color": "#009639"},
    {"id": "base_salta", "nombre": "Base Sullair Salta", "categoria": "Alquileres y Ventas", "region": "Resto del País", "direccion": "Av. J. F. Kennedy, Ruta Nac. 51 km 2.5, Salta", "lat": -24.842400, "lon": -65.454700, "coords_raw": "24°50'32.6\"S 65°27'16.9\"W", "color": "#009639"},
    {"id": "base_san_juan", "nombre": "Base Sullair San Juan", "categoria": "Alquileres", "region": "Resto del País", "direccion": "Ruta 40 y Calle 8 Lateral Oeste, San Juan", "lat": -31.653100, "lon": -68.558200, "coords_raw": "31°39'11.2\"S 68°33'29.5\"W", "color": "#009639"},
    {"id": "base_tucuman", "nombre": "Base Sullair Tucumán", "categoria": "Alquileres", "region": "Resto del País", "direccion": "Ruta Nacional 9 km 1286, Tucumán", "lat": -26.866500, "lon": -65.174300, "coords_raw": "26°51'59.4\"S 65°10'27.5\"W", "color": "#009639"},
    {"id": "base_mar_del_plata", "nombre": "Base Sullair Mar del Plata", "categoria": "Alquileres", "region": "Resto del País", "direccion": "Ruta Nacional 226 km 7.5, Mar del Plata", "lat": -37.962400, "lon": -57.648900, "coords_raw": "37°57'44.6\"S 57°38'56.0\"W", "color": "#009639"},
    {"id": "base_olavarria", "nombre": "Base Sullair Olavarría", "categoria": "Alquileres", "region": "Resto del País", "direccion": "Ruta 226 km 291, Buenos Aires", "lat": -36.874200, "lon": -60.292100, "coords_raw": "36°52'27.1\"S 60°17'31.6\"W", "color": "#009639"},
]


def load_all_sullair_bases() -> List[Dict[str, Any]]:
    """Carga las bases de Sullair combinando puntos_fijos.json (personalizaciones) con el catálogo nacional completo."""
    saved = _read_local_json(_FILE_BASES, [])
    by_id: Dict[str, Dict[str, Any]] = {}
    for b in DEFAULT_SULLAIR_BASES_ALL:
        by_id[b["id"]] = dict(b)
    if isinstance(saved, list):
        for b in saved:
            bid = str(b.get("id") or _slugify(b.get("nombre", "base")))
            merged = dict(by_id.get(bid, {}))
            merged.update(b)
            merged.setdefault("region", "Cuenca Neuquina" if ("neuqu" in bid or "anelo" in bid) else "Resto del País")
            by_id[bid] = merged
    return list(by_id.values())


def save_sullair_bases(bases: List[Dict[str, Any]]) -> None:
    _write_local_json(_FILE_BASES, bases)
    sb_url, headers = _sb_config()
    if sb_url and headers:
        try:
            now = _now_iso()
            payload = [
                {
                    "id": str(b.get("id") or _slugify(b.get("nombre", "base"))),
                    "nombre": str(b.get("nombre", "")),
                    "coords_raw": str(b.get("coords_raw", "")),
                    "lat": float(b.get("lat")),
                    "lon": float(b.get("lon")),
                    "categoria": str(b.get("categoria", "Base Operativa")),
                    "color": str(b.get("color", "#009639")),
                    "updated_at": now,
                }
                for b in bases
            ]
            requests.post(f"{sb_url}/rest/v1/pm_sullair_bases?on_conflict=id", headers=headers, json=payload, timeout=5)
        except Exception:
            pass


# ==============================================================================
# PLANTAS FIJAS / INSTALACIONES OPERATIVAS (PTC, PTG, CPF, EPF, Satélite, Bases)
# ==============================================================================
def load_fixed_facilities() -> List[Dict[str, Any]]:
    sb_url, headers = _sb_config()
    if sb_url and headers:
        try:
            resp = requests.get(f"{sb_url}/rest/v1/pm_fixed_facilities?select=*&order=tipo.asc,nombre.asc", headers=headers, timeout=4)
            if resp.status_code == 200:
                rows = resp.json()
                if isinstance(rows, list):
                    _write_local_json(_FILE_FIXED_FACILITIES, rows)
                    return rows
        except Exception:
            pass
    local = _read_local_json(_FILE_FIXED_FACILITIES, [])
    return local if isinstance(local, list) else []


def upsert_fixed_facility(fac: Dict[str, Any], autor: str = "Sistema") -> Dict[str, Any]:
    nombre = str(fac.get("nombre") or "").strip()
    if not nombre:
        raise ValueError("El nombre de la planta o instalación fija es obligatorio.")
    lat = _to_float_or_none(fac.get("lat"))
    lon = _to_float_or_none(fac.get("lon"))
    if lat is None or lon is None:
        raise ValueError("Las coordenadas (lat, lon) son obligatorias para registrar una planta fija.")

    all_fac = load_fixed_facilities()
    fac_id = str(fac.get("id") or "").strip()
    existing = next((x for x in all_fac if x.get("id") == fac_id), None) if fac_id else None
    if existing is None:
        existing = next((x for x in all_fac if str(x.get("nombre", "")).strip().lower() == nombre.lower()), None)
    final_id = fac_id or (existing["id"] if existing else f"fac_{_slugify(nombre)}")

    raw_tipo = str(fac.get("tipo") or (existing.get("tipo") if existing else "")).strip()
    detalles_clean = str(fac.get("detalles") if "detalles" in fac else (existing.get("detalles", "") if existing else "")).strip()
    tipo_final = classify_fixed_facility_type(nombre, detalles_clean, raw_tipo)
    gms_str = str(fac.get("coordenadas_gms") or "").strip() or decimal_to_gms(lat, lon)
    fuente_datos = str(fac.get("fuente_datos") or (existing.get("fuente_datos") if existing else "manual") or "manual").strip().lower()
    external_id = str(fac.get("external_id") if "external_id" in fac else (existing.get("external_id", "") if existing else "")).strip()
    ultima_sync = fac.get("ultima_sincronizacion") if "ultima_sincronizacion" in fac else (existing.get("ultima_sincronizacion") if existing else None)

    rec = {
        "id": final_id,
        "nombre": nombre,
        "tipo": tipo_final,
        "empresa": str(fac.get("empresa") or (existing.get("empresa", "") if existing else "")).strip(),
        "lat": lat,
        "lon": lon,
        "coordenadas_gms": gms_str,
        "yacimiento": str(fac.get("yacimiento") or (existing.get("yacimiento", "") if existing else "")).strip(),
        "operadora": str(fac.get("operadora") or (existing.get("operadora", "") if existing else "")).strip(),
        "detalles": detalles_clean,
        "extras": fac.get("extras") if isinstance(fac.get("extras"), list) else (existing.get("extras", []) if existing else []),
        "suggestions": fac.get("suggestions") if isinstance(fac.get("suggestions"), list) else (existing.get("suggestions", []) if existing else []),
        "visible": bool(fac.get("visible", existing.get("visible", True) if existing else True)),
        "fuente_datos": fuente_datos,
        "external_id": external_id,
        "ultima_sincronizacion": ultima_sync,
        "autor": str(autor or fac.get("autor") or (existing.get("autor") if existing else "Sistema")),
        "autor_avatar": str(fac.get("autor_avatar") if "autor_avatar" in fac else (existing.get("autor_avatar", "") if existing else "")).strip(),
        "autor_color": str(fac.get("autor_color") if "autor_color" in fac else (existing.get("autor_color", "") if existing else "")).strip(),
        "updated_at": str(fac.get("updated_at") or _now_iso()),
    }

    all_fac = [x for x in all_fac if x.get("id") != final_id]
    all_fac.append(rec)
    all_fac.sort(key=lambda x: (str(x.get("tipo", "")).lower(), str(x.get("nombre", "")).lower()))
    _write_local_json(_FILE_FIXED_FACILITIES, all_fac)

    sb_url, headers = _sb_config()
    if sb_url and headers:
        try:
            r_sb = requests.post(f"{sb_url}/rest/v1/pm_fixed_facilities?on_conflict=id", headers=headers, json=[rec], timeout=5)
            if r_sb.status_code >= 400:
                rec_compat = {
                    k: v
                    for k, v in rec.items()
                    if k not in ("autor_avatar", "autor_color", "extras", "suggestions", "coordenadas_gms", "fuente_datos", "external_id", "ultima_sincronizacion")
                }
                requests.post(f"{sb_url}/rest/v1/pm_fixed_facilities?on_conflict=id", headers=headers, json=[rec_compat], timeout=5)
        except Exception:
            pass
    return rec


def migrate_and_classify_fixed_facilities() -> Dict[str, int]:
    """
    Migración idempotente:
    1. Mueve registros de `pm_equipment` con familia 'Planta / Instalación Fija',
       'Base / Logística' o 'Almacén' hacia `pm_fixed_facilities`, preservando todos
       sus atributos y clasificando su subtipo real.
    2. Normaliza y reclasifica registros existentes en `pm_fixed_facilities` que
       tengan tipo genérico ('Otra Instalación Fija', 'Base Operativa (Cliente)' o vacío)
       y completa `coordenadas_gms` y `fuente_datos`.
    """
    fixed_fams = {"planta / instalación fija", "planta / instalacion fija", "base / logística", "base / logistica", "almacén", "almacen"}
    migrated = 0
    reclassified = 0

    all_eq = load_equipment()
    for eq in list(all_eq):
        fam_low = str(eq.get("familia") or "").strip().lower()
        if fam_low not in fixed_fams:
            continue
        if eq.get("lat") is None or eq.get("lon") is None:
            continue
        inferred = classify_fixed_facility_type(
            str(eq.get("nombre") or ""),
            str(eq.get("detalles") or ""),
            "",
        )
        upsert_fixed_facility(
            {
                "nombre": eq.get("nombre", ""),
                "tipo": inferred,
                "empresa": eq.get("empresa", ""),
                "lat": float(eq["lat"]),
                "lon": float(eq["lon"]),
                "yacimiento": eq.get("yacimiento", ""),
                "operadora": eq.get("operadora", ""),
                "detalles": eq.get("detalles", ""),
                "extras": eq.get("extras") or [],
                "suggestions": eq.get("suggestions") or [],
                "visible": bool(eq.get("visible", True)),
                "fuente_datos": "manual",
                "autor": eq.get("autor", "Sistema"),
                "autor_avatar": eq.get("autor_avatar", ""),
                "autor_color": eq.get("autor_color", ""),
                "updated_at": eq.get("updated_at") or _now_iso(),
            },
            autor=str(eq.get("autor") or "Sistema"),
        )
        delete_equipment(str(eq.get("id")))
        migrated += 1

    all_fac = load_fixed_facilities()
    for fac in list(all_fac):
        old_tipo = str(fac.get("tipo") or "").strip()
        new_tipo = old_tipo
        if old_tipo in ("", "Otra Instalación Fija", "Base Operativa (Cliente)", "Planta / Instalación Fija", "Base / Logística"):
            raw_hint = "Base Operativa / Logística" if old_tipo in ("Base Operativa (Cliente)", "Base / Logística") else ""
            new_tipo = classify_fixed_facility_type(str(fac.get("nombre") or ""), str(fac.get("detalles") or ""), raw_hint)

        needs_gms = not str(fac.get("coordenadas_gms") or "").strip()
        needs_fuente = not str(fac.get("fuente_datos") or "").strip()
        if new_tipo != old_tipo or needs_gms or needs_fuente:
            fac["tipo"] = new_tipo
            if needs_gms and fac.get("lat") is not None and fac.get("lon") is not None:
                fac["coordenadas_gms"] = decimal_to_gms(float(fac["lat"]), float(fac["lon"]))
            if needs_fuente:
                fac["fuente_datos"] = "manual"
            upsert_fixed_facility(fac, autor=str(fac.get("autor") or "Sistema"))
            reclassified += 1

    return {"migrated_from_equipment": migrated, "reclassified": reclassified}


def delete_fixed_facility(fac_id: str) -> None:
    all_fac = [x for x in load_fixed_facilities() if x.get("id") != fac_id]
    _write_local_json(_FILE_FIXED_FACILITIES, all_fac)
    sb_url, headers = _sb_config()
    if sb_url and headers:
        try:
            requests.delete(f"{sb_url}/rest/v1/pm_fixed_facilities?id=eq.{fac_id}", headers=headers, timeout=5)
        except Exception:
            pass


# ==============================================================================
# SYNC METADATA (Estado del Bot H&P)
# ==============================================================================
def load_sync_meta(key: str = "hp_kml") -> Dict[str, Any]:
    sb_url, headers = _sb_config()
    if sb_url and headers:
        try:
            resp = requests.get(f"{sb_url}/rest/v1/pm_sync_meta?key=eq.{key}&select=*", headers=headers, timeout=4)
            if resp.status_code == 200:
                rows = resp.json()
                if isinstance(rows, list) and rows:
                    return rows[0].get("payload") or {}
        except Exception:
            pass
    all_meta = _read_local_json(_FILE_SYNC_META, {})
    return all_meta.get(key, {}) if isinstance(all_meta, dict) else {}


def save_sync_meta(payload: Dict[str, Any], key: str = "hp_kml") -> None:
    all_meta = _read_local_json(_FILE_SYNC_META, {})
    if not isinstance(all_meta, dict):
        all_meta = {}
    all_meta[key] = payload
    _write_local_json(_FILE_SYNC_META, all_meta)

    sb_url, headers = _sb_config()
    if sb_url and headers:
        try:
            requests.post(
                f"{sb_url}/rest/v1/pm_sync_meta?on_conflict=key",
                headers=headers,
                json=[{"key": key, "payload": payload, "updated_at": _now_iso()}],
                timeout=4,
            )
        except Exception:
            pass
