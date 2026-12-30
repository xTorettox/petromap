# -*- coding: utf-8 -*-
"""
PetroMaps — Integración Flota Sullair en Vivo (dbSmartFleet)
=============================================================
- Configuración segura exclusiva desde `st.secrets` / variables de entorno:
    * DBSMARTFLEET_API_URL
    * DBSMARTFLEET_COOKIE (opcional)
    * DBSMARTFLEET_BEARER_TOKEN (opcional)
- Feature flag maestro `dbsmartfleet_enabled` persistido en Supabase/JSON vía `fleet_store.py`.
- Manejo graceful de 401/403/timeout sin romper la aplicación.
- Cruce espacial point-in-polygon contra áreas hidrocarburíferas + distancias a Base Neuquén y Añelo.
"""

from __future__ import annotations

import base64
import html
import json
import os
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import folium
from folium.plugins import MarkerCluster
import requests
import streamlit as st
from shapely.geometry import Point

from .fleet_store import load_sync_meta, save_sync_meta
from .geo_helpers import (
    DEFAULT_ANELO_COORDS,
    DEFAULT_NQN_COORDS,
    build_gmaps_directions_url,
    decimal_to_gms,
    haversine_km,
    normalize_company_name,
)

_DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
_SNAPSHOT_FILE = os.path.join(_DATA_DIR, "dbsmartfleet_snapshot.json")

_CONFIG_KEY = "dbsmartfleet_config"
_STATUS_KEY = "dbsmartfleet_status"

# Límites geográficos de Argentina y Cuenca Neuquina
_ARG_LAT_MIN, _ARG_LAT_MAX = -56.0, -21.0
_ARG_LON_MIN, _ARG_LON_MAX = -74.0, -53.0
_CUENCA_LAT_MIN, _CUENCA_LAT_MAX = -40.5, -36.0
_CUENCA_LON_MIN, _CUENCA_LON_MAX = -71.0, -67.0


def esc(val: Any) -> str:
    """Escapa texto para inyección segura en HTML/JS de Folium (sin saltos ni backticks)."""
    return (
        html.escape(str(val if val is not None else ""), quote=True)
        .replace("\r", " ")
        .replace("\n", " ")
        .replace("`", "'")
        .strip()
    )


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _get_secret(key: str) -> str:
    try:
        if key in st.secrets and st.secrets[key]:
            return str(st.secrets[key]).strip()
    except Exception:
        pass
    return str(os.environ.get(key, "")).strip()


def get_dbsmartfleet_credentials() -> Dict[str, str]:
    return {
        "api_url": _get_secret("DBSMARTFLEET_API_URL"),
        "cookie": _get_secret("DBSMARTFLEET_COOKIE"),
        "bearer_token": _get_secret("DBSMARTFLEET_BEARER_TOKEN"),
    }


def get_dbsmartfleet_config() -> Dict[str, Any]:
    cfg = load_sync_meta(_CONFIG_KEY) or {}
    return {
        "dbsmartfleet_enabled": bool(cfg.get("dbsmartfleet_enabled", False)),
        "keep_snapshot_on_auth_error": bool(cfg.get("keep_snapshot_on_auth_error", False)),
        "updated_at": cfg.get("updated_at", ""),
    }


def is_dbsmartfleet_enabled() -> bool:
    return bool(get_dbsmartfleet_config().get("dbsmartfleet_enabled", False))


def set_dbsmartfleet_config(
    enabled: bool,
    keep_snapshot_on_auth_error: Optional[bool] = None,
) -> Dict[str, Any]:
    cur = get_dbsmartfleet_config()
    new_cfg = {
        "dbsmartfleet_enabled": bool(enabled),
        "keep_snapshot_on_auth_error": (
            bool(keep_snapshot_on_auth_error)
            if keep_snapshot_on_auth_error is not None
            else bool(cur.get("keep_snapshot_on_auth_error", False))
        ),
        "updated_at": _now_iso(),
    }
    save_sync_meta(new_cfg, key=_CONFIG_KEY)
    return new_cfg


def load_dbsmartfleet_status() -> Dict[str, Any]:
    return load_sync_meta(_STATUS_KEY) or {}


def _save_snapshot(vehicles: List[Dict[str, Any]]) -> None:
    try:
        os.makedirs(_DATA_DIR, exist_ok=True)
        with open(_SNAPSHOT_FILE, "w", encoding="utf-8") as f:
            json.dump({"saved_at": _now_iso(), "vehicles": vehicles}, f, ensure_ascii=False)
    except Exception:
        pass


def _load_snapshot() -> List[Dict[str, Any]]:
    if not os.path.isfile(_SNAPSHOT_FILE):
        return []
    try:
        with open(_SNAPSHOT_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and isinstance(data.get("vehicles"), list):
            return data["vehicles"]
    except Exception:
        pass
    return []


def _to_float(val: Any) -> Optional[float]:
    if val is None or val == "":
        return None
    try:
        f = float(val)
        return f if (f == f) else None
    except Exception:
        return None


def _to_int(val: Any) -> Optional[int]:
    f = _to_float(val)
    return int(round(f)) if f is not None else None


def _to_bool(val: Any) -> bool:
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return val != 0
    s = str(val or "").strip().lower()
    return s in ("true", "1", "yes", "si", "sí", "on")


def _normalize_vehicle(raw: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict):
        return None

    gps = raw.get("gps_data") if isinstance(raw.get("gps_data"), dict) else {}
    lat = _to_float(raw.get("location_latitude"))
    if lat is None:
        lat = _to_float(gps.get("latitude"))
    lon = _to_float(raw.get("location_longitude"))
    if lon is None:
        lon = _to_float(gps.get("longitude"))

    # Descartar silenciosamente coordenadas inválidas, (0, 0) o fuera de Argentina
    if lat is None or lon is None:
        return None
    if abs(lat) < 0.0001 and abs(lon) < 0.0001:
        return None
    if not (_ARG_LAT_MIN <= lat <= _ARG_LAT_MAX and _ARG_LON_MIN <= lon <= _ARG_LON_MAX):
        return None

    local_id = str(raw.get("local_id") or "").strip()
    eq_status_code = str(raw.get("equipment_status_code") or "").strip().upper()
    billing_status = _to_bool(raw.get("billing_status"))
    is_rented = billing_status or eq_status_code == "ALQ"

    days_srv = _to_int(raw.get("days_to_service"))
    eam_status = str(raw.get("eam_status") or "").strip()
    service_alert = (days_srv is not None and days_srv <= 15) or any(
        w in eam_status.lower() for w in ("alerta", "vencid", "falla", "crit", "urg")
    )

    branch_desc = str(raw.get("branch_description") or "").strip()
    dept_desc = str(raw.get("department_description") or "").strip()
    zone_desc = str(raw.get("zone_description") or "").strip()
    hours_val = _to_float(raw.get("cumulative_operational_hours"))

    dist_nqn = round(haversine_km(lat, lon, DEFAULT_NQN_COORDS[0], DEFAULT_NQN_COORDS[1]), 1)
    dist_ane = round(haversine_km(lat, lon, DEFAULT_ANELO_COORDS[0], DEFAULT_ANELO_COORDS[1]), 1)

    in_cuenca_bbox = _CUENCA_LAT_MIN <= lat <= _CUENCA_LAT_MAX and _CUENCA_LON_MIN <= lon <= _CUENCA_LON_MAX

    return {
        "id": str(raw.get("id") or local_id or ""),
        "local_id": local_id or str(raw.get("id") or "S/D"),
        "serial_number": str(raw.get("serial_number") or "").strip(),
        "brand_description": str(raw.get("brand_description") or "").strip(),
        "model_name": str(raw.get("model_name") or "").strip(),
        "model_description": str(raw.get("model_description") or "").strip(),
        "branch_description": branch_desc,
        "department_description": dept_desc,
        "zone_description": zone_desc,
        "client_id": str(raw.get("client_id") or "").strip(),
        "client_description": str(raw.get("client_description") or "").strip(),
        "client_canonical": normalize_company_name(str(raw.get("client_description") or "")),
        "billing_status": billing_status,
        "is_rented": is_rented,
        "equipment_status_code": eq_status_code,
        "eam_status": eam_status,
        "contract_type_description": str(raw.get("contract_type_description") or "").strip(),
        "engine_on": _to_bool(raw.get("engine_on")),
        "status": _to_bool(raw.get("status")),
        "cumulative_operational_hours": round(hours_val, 1) if hours_val is not None else None,
        "fechahoras": str(raw.get("fechahoras") or "").strip(),
        "next_service": str(raw.get("next_service") or "").strip(),
        "days_to_service": days_srv,
        "service_alert": service_alert,
        "lat": round(lat, 6),
        "lon": round(lon, 6),
        "coordenadas_gms": decimal_to_gms(lat, lon),
        "location_date": str(raw.get("location_date") or "").strip(),
        "dist_neuquen_km": dist_nqn,
        "dist_anelo_km": dist_ane,
        "yacimiento_detectado": "",
        "operadora_detectada": "",
        "operadora_detectada_canonical": "",
        "provincia_detectada": "",
        "in_cuenca_neuquina": bool(in_cuenca_bbox),
    }


def _enrich_with_areas(
    vehicles: List[Dict[str, Any]],
    gdf=None,
    col_nombre: str = "nombre",
    col_operadora: str = "operador",
) -> List[Dict[str, Any]]:
    if not vehicles or gdf is None or getattr(gdf, "empty", True):
        return vehicles

    try:
        sindex = gdf.sindex
    except Exception:
        sindex = None

    has_prov = "provincia" in getattr(gdf, "columns", [])
    for v in vehicles:
        pt = Point(float(v["lon"]), float(v["lat"]))
        try:
            if sindex is not None:
                cand_idx = list(sindex.intersection(pt.bounds))
                if not cand_idx:
                    continue
                sub = gdf.iloc[cand_idx]
            else:
                sub = gdf
            matches = sub[sub.geometry.contains(pt)]
            if not matches.empty:
                row = matches.iloc[0]
                v["yacimiento_detectado"] = str(row.get(col_nombre) or "").strip()
                v["operadora_detectada"] = str(row.get(col_operadora) or "").strip()
                v["operadora_detectada_canonical"] = normalize_company_name(v["operadora_detectada"])
                if has_prov:
                    v["provincia_detectada"] = str(row.get("provincia") or "").strip()
                v["in_cuenca_neuquina"] = True
        except Exception:
            continue

    return vehicles


@st.cache_data(ttl=600, show_spinner=False)
def _fetch_dbsmartfleet_raw_cached(_nonce: int, api_url: str, cookie: str, bearer: str) -> Dict[str, Any]:
    if not api_url:
        return {
            "ok": False,
            "auth_error": False,
            "http_status": 0,
            "error": "No se configuró DBSMARTFLEET_API_URL en secrets.toml.",
            "vehicles": [],
        }

    headers = {
        "Accept": "application/json",
        "User-Agent": "PetroMaps-SullApps/1.0",
    }
    if cookie:
        headers["Cookie"] = cookie
    if bearer:
        headers["Authorization"] = f"Bearer {bearer}"

    try:
        resp = requests.get(api_url, headers=headers, timeout=15)
        if resp.status_code in (401, 403):
            return {
                "ok": False,
                "auth_error": True,
                "http_status": resp.status_code,
                "error": (
                    f"El endpoint requiere autenticación (HTTP {resp.status_code}); "
                    "cargá credenciales en secrets (DBSMARTFLEET_COOKIE o DBSMARTFLEET_BEARER_TOKEN) "
                    "o desactivá el toggle."
                ),
                "vehicles": [],
            }
        resp.raise_for_status()
        payload = resp.json()
    except requests.Timeout:
        return {
            "ok": False,
            "auth_error": False,
            "http_status": 0,
            "error": "Timeout al conectar con dbSmartFleet (>15s).",
            "vehicles": [],
        }
    except Exception as exc:
        return {
            "ok": False,
            "auth_error": False,
            "http_status": 0,
            "error": f"Error consultando dbSmartFleet: {exc}",
            "vehicles": [],
        }

    raw_list = payload.get("vehicles") if isinstance(payload, dict) else (payload if isinstance(payload, list) else [])
    if not isinstance(raw_list, list):
        return {
            "ok": False,
            "auth_error": False,
            "http_status": resp.status_code,
            "error": "Formato JSON inesperado en respuesta de dbSmartFleet (se esperaba 'vehicles').",
            "vehicles": [],
        }

    normalized: List[Dict[str, Any]] = []
    for item in raw_list:
        nv = _normalize_vehicle(item)
        if nv is not None:
            normalized.append(nv)

    return {
        "ok": True,
        "auth_error": False,
        "http_status": resp.status_code,
        "error": "",
        "vehicles": normalized,
    }


def _summarize_vehicles(vehicles: List[Dict[str, Any]]) -> Dict[str, int]:
    return {
        "total": len(vehicles),
        "cuenca_neuquina": sum(1 for v in vehicles if v.get("in_cuenca_neuquina")),
        "alquilados": sum(1 for v in vehicles if v.get("is_rented")),
        "service_alerts": sum(1 for v in vehicles if v.get("service_alert")),
    }


def fetch_dbsmartfleet_vehicles(
    gdf=None,
    col_nombre: str = "nombre",
    col_operadora: str = "operador",
    force_refresh: bool = False,
) -> Dict[str, Any]:
    """
    Obtiene los equipos de dbSmartFleet (respetando feature flag, caché 10 min y fallback opcional).
    Si `dbsmartfleet_enabled` está en OFF, retorna vacío sin hacer ningún request externo.
    """
    cfg = get_dbsmartfleet_config()
    if not cfg["dbsmartfleet_enabled"] and not force_refresh:
        return {"ok": False, "disabled": True, "auth_error": False, "error": "", "vehicles": [], "stats": {}}

    if force_refresh:
        st.session_state["_dbsf_sync_nonce"] = int(st.session_state.get("_dbsf_sync_nonce", 0)) + 1

    nonce = int(st.session_state.get("_dbsf_sync_nonce", 0))
    creds = get_dbsmartfleet_credentials()
    res = _fetch_dbsmartfleet_raw_cached(nonce, creds["api_url"], creds["cookie"], creds["bearer_token"])

    if res.get("ok"):
        vehicles = [dict(v) for v in res.get("vehicles", [])]
        vehicles = _enrich_with_areas(vehicles, gdf=gdf, col_nombre=col_nombre, col_operadora=col_operadora)
        stats = _summarize_vehicles(vehicles)
        _save_snapshot(vehicles)
        status_meta = {
            "last_sync": _now_iso(),
            "ok": True,
            "auth_error": False,
            "error": "",
            "used_snapshot": False,
            **stats,
        }
        save_sync_meta(status_meta, key=_STATUS_KEY)
        return {**status_meta, "vehicles": vehicles, "stats": stats}

    # Error (401/403 o red): evaluar si se mantiene snapshot cacheado
    fallback_vehicles: List[Dict[str, Any]] = []
    used_snapshot = False
    if cfg.get("keep_snapshot_on_auth_error"):
        snap = _load_snapshot()
        if snap:
            fallback_vehicles = _enrich_with_areas(snap, gdf=gdf, col_nombre=col_nombre, col_operadora=col_operadora)
            used_snapshot = True

    stats = _summarize_vehicles(fallback_vehicles)
    status_meta = {
        "last_sync": _now_iso(),
        "ok": False,
        "auth_error": bool(res.get("auth_error")),
        "http_status": int(res.get("http_status", 0)),
        "error": str(res.get("error") or "Error desconocido"),
        "used_snapshot": used_snapshot,
        **stats,
    }
    save_sync_meta(status_meta, key=_STATUS_KEY)
    return {**status_meta, "vehicles": fallback_vehicles, "stats": stats}


def filter_dbsmartfleet_vehicles(
    vehicles: List[Dict[str, Any]],
    only_cuenca: bool = True,
    commercial_mode: str = "Todos",
    filter_clients: Optional[List[str]] = None,
    filter_branches: Optional[List[str]] = None,
    filter_models: Optional[List[str]] = None,
    search_local_id: str = "",
    filter_operadoras: Optional[List[str]] = None,
    filter_yacimientos: Optional[List[str]] = None,
    filter_provincias: Optional[List[str]] = None,
) -> List[Dict[str, Any]]:
    cli_set = set()
    for x in (filter_clients or []):
        if x:
            cli_set.add(x.strip().lower())
            cn = normalize_company_name(x).lower()
            if cn:
                cli_set.add(cn)
    br_set = {x.strip().lower() for x in (filter_branches or []) if x}
    mod_set = {x.strip().lower() for x in (filter_models or []) if x}
    op_set = set()
    for x in (filter_operadoras or []):
        if x:
            op_set.add(x.strip().lower())
            cn = normalize_company_name(x).lower()
            if cn:
                op_set.add(cn)
    yac_set = {x.strip().lower() for x in (filter_yacimientos or []) if x}
    prov_set = {x.strip().lower() for x in (filter_provincias or []) if x}
    q_id = (search_local_id or "").strip().lower()

    out: List[Dict[str, Any]] = []
    for v in vehicles:
        if q_id:
            if q_id not in str(v.get("local_id") or "").lower() and q_id not in str(v.get("serial_number") or "").lower():
                continue
        else:
            if only_cuenca:
                lat_v = float(v.get("lat") or 0.0)
                lon_v = float(v.get("lon") or 0.0)
                if not (_CUENCA_LAT_MIN <= lat_v <= _CUENCA_LAT_MAX and _CUENCA_LON_MIN <= lon_v <= _CUENCA_LON_MAX):
                    continue

        if commercial_mode.startswith("Solo Alquilados") and not v.get("is_rented"):
            continue

        cli_raw_low = str(v.get("client_description") or "").strip().lower()
        cli_can_low = str(v.get("client_canonical") or normalize_company_name(cli_raw_low)).strip().lower()
        if cli_set and cli_raw_low not in cli_set and cli_can_low not in cli_set:
            continue

        if br_set:
            b1 = str(v.get("branch_description") or "").strip().lower()
            b2 = str(v.get("department_description") or "").strip().lower()
            if b1 not in br_set and b2 not in br_set:
                continue

        if mod_set:
            m_lbl = f"{v.get('brand_description', '')} {v.get('model_name', '')}".strip().lower()
            if m_lbl not in mod_set and str(v.get("brand_description") or "").strip().lower() not in mod_set:
                continue

        if op_set:
            op_det = str(v.get("operadora_detectada") or "").strip().lower()
            op_can = str(v.get("operadora_detectada_canonical") or normalize_company_name(op_det)).strip().lower()
            if (
                op_det not in op_set
                and op_can not in op_set
                and cli_raw_low not in op_set
                and cli_can_low not in op_set
            ):
                continue

        if yac_set:
            if str(v.get("yacimiento_detectado") or "").strip().lower() not in yac_set:
                continue

        if prov_set:
            p_det = str(v.get("provincia_detectada") or "").strip().lower()
            if p_det and p_det not in prov_set:
                continue

        out.append(v)
    return out


def _dbsf_pin_color(v: Dict[str, Any]) -> str:
    days_srv = v.get("days_to_service")
    if days_srv is not None and days_srv <= 5:
        return "#DC2626"  # Rojo: service vencido o inminente
    if v.get("service_alert"):
        return "#EA580C"  # Naranja: próximo service / alerta
    if v.get("is_rented"):
        return "#007A33"  # Verde Sullair: Alquilado / Facturando
    return "#64748B"      # Gris: No alquilado / Base


def _build_dbsf_pin_icon(local_id: str, color_hex: str, engine_on: bool) -> folium.CustomIcon:
    safe_id = esc(str(local_id or "S/D")[:12])
    pill_w = max(44, min(88, len(safe_id) * 6 + 12))
    svg_w = max(40, pill_w + 6)
    svg_h = 52
    cx = svg_w / 2.0
    pill_x = cx - (pill_w / 2.0)
    eng_dot = (
        f'<circle cx="{cx + 10:.1f}" cy="7" r="4.5" fill="#22C55E" stroke="#FFFFFF" stroke-width="1.5"/>'
        if engine_on
        else ""
    )
    svg_str = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{svg_w}" height="{svg_h}" viewBox="0 0 {svg_w} {svg_h}">'
        f'<g transform="translate({cx - 14:.1f}, 2)">'
        f'<path d="M14 1 C6.8 1 1 6.8 1 13.8 C1 23 14 34 14 34 C14 34 27 23 27 13.8 C27 6.8 21.2 1 14 1 Z" '
        f'fill="{color_hex}" stroke="#FFFFFF" stroke-width="1.8"/>'
        f'<text x="14" y="18" text-anchor="middle" font-family="Arial,sans-serif" font-size="11.5" font-weight="900" fill="#FFFFFF">S</text>'
        f'</g>'
        f'{eng_dot}'
        f'<rect x="{pill_x:.1f}" y="37" width="{pill_w}" height="14" rx="4" fill="#0F172A" fill-opacity="0.92" stroke="{color_hex}" stroke-width="1"/>'
        f'<text x="{cx:.1f}" y="47" text-anchor="middle" font-family="Arial,sans-serif" font-size="9" font-weight="700" fill="#FFFFFF">{safe_id}</text>'
        f'</svg>'
    )
    b64_svg = base64.b64encode(svg_str.encode("utf-8")).decode("ascii")
    return folium.CustomIcon(
        icon_image=f"data:image/svg+xml;base64,{b64_svg}",
        icon_size=(svg_w, svg_h),
        icon_anchor=(int(round(cx)), 36),
        popup_anchor=(0, -34),
    )


def _build_dbsf_short_tooltip(v: Dict[str, Any]) -> str:
    color_hex = _dbsf_pin_color(v)
    lid = esc(v.get("local_id") or "S/D")
    brand_mod = esc(f"{v.get('brand_description', '')} {v.get('model_name', '')}".strip() or v.get("model_description") or "Equipo Sullair")
    code = esc(v.get("equipment_status_code") or ("ALQ" if v.get("is_rented") else "DISP"))
    eng_txt = "MOTOR ON" if v.get("engine_on") else "MOTOR OFF"
    eng_style = "background:#DCFCE7;color:#166534;border:1px solid #4ADE80;" if v.get("engine_on") else "background:#F1F5F9;color:#475569;border:1px solid #CBD5E1;"
    code_style = "background:#DCFCE7;color:#006837;border:1px solid #86EFAC;" if v.get("is_rented") else "background:#E2E8F0;color:#334155;border:1px solid #CBD5E1;"

    cli = esc(v.get("client_description") or "Sin cliente asignado")
    yac = esc(v.get("yacimiento_detectado") or "")
    op = esc(v.get("operadora_detectada") or "")
    zona = esc(v.get("zone_description") or v.get("branch_description") or "—")
    loc_line = (
        f'<div><b>Yacimiento:</b> {yac or "Sin datos"} | <b>Operadora:</b> {op or "Sin datos"}</div>'
        if (yac or op)
        else f'<div><b>Zona / Sucursal:</b> {zona}</div>'
    )

    hrs = v.get("cumulative_operational_hours")
    hrs_str = esc(f"{hrs:,.1f} hs".replace(",", ".")) if hrs is not None else "S/D"
    next_srv = esc(v.get("next_service") or "—")
    days_srv = v.get("days_to_service")
    srv_extra = esc(f" ({days_srv} d)") if days_srv is not None else ""

    lat = float(v["lat"])
    lon = float(v["lon"])
    gms = esc(v.get("coordenadas_gms") or decimal_to_gms(lat, lon))
    d_nqn = esc(v.get("dist_neuquen_km", "-"))
    d_ane = esc(v.get("dist_anelo_km", "-"))

    return (
        f'<div style="font-family:system-ui,-apple-system,sans-serif;font-size:12px;line-height:1.38;min-width:230px;max-width:305px;width:100%;white-space:normal;word-wrap:break-word;overflow-wrap:break-word;box-sizing:border-box;color:#0F172A;">'
        f'<div style="display:flex;align-items:center;justify-content:space-between;gap:6px;flex-wrap:wrap;border-bottom:2px solid {color_hex};padding-bottom:4px;margin-bottom:5px;">'
        f'<strong style="font-size:13px;color:{color_hex};">{lid}</strong>'
        f'<span style="display:inline-flex;gap:4px;flex-wrap:wrap;">'
        f'<span style="{code_style}padding:1px 6px;border-radius:999px;font-size:9.5px;font-weight:800;">{code}</span>'
        f'<span style="{eng_style}padding:1px 6px;border-radius:999px;font-size:9.5px;font-weight:800;">{eng_txt}</span>'
        f'</span></div>'
        f'<div><b>Equipo:</b> {brand_mod}</div>'
        f'<div><b>Cliente:</b> {cli}</div>'
        f'{loc_line}'
        f'<div style="margin-top:3px;color:#334155;"><b>Horómetro:</b> {hrs_str} · <b>Próx. service:</b> {next_srv}{srv_extra}</div>'
        f'<div style="margin-top:4px;font-family:monospace;font-size:10.8px;color:#334155;">📍 {lat:.5f}, {lon:.5f}<br><span style="color:#64748B;">GMS: {gms}</span></div>'
        f'<div style="margin-top:4px;padding-top:4px;border-top:1px dashed #CBD5E1;font-size:11.5px;"><b>Dist. Base Neuquén:</b> {d_nqn} km &nbsp;|&nbsp; <b>Base Añelo:</b> {d_ane} km</div>'
        f'<div style="margin-top:3px;font-size:10px;color:#059669;font-weight:700;">Clic en el pin para abrir/copiar &quot;Cómo llegar&quot;</div>'
        f'</div>'
    )


def _build_dbsf_popup_html(v: Dict[str, Any]) -> str:
    color_hex = _dbsf_pin_color(v)
    lid = esc(v.get("local_id") or "S/D")
    brand_mod = esc(f"{v.get('brand_description', '')} {v.get('model_name', '')}".strip() or "Equipo Sullair")
    mod_desc = esc(v.get("model_description") or "")
    code = esc(v.get("equipment_status_code") or ("ALQ" if v.get("is_rented") else "DISP"))
    eng_txt = "MOTOR ON" if v.get("engine_on") else "MOTOR OFF"
    eng_style = "background:#DCFCE7;color:#166534;border:1px solid #4ADE80;" if v.get("engine_on") else "background:#F1F5F9;color:#475569;border:1px solid #CBD5E1;"
    code_style = "background:#DCFCE7;color:#006837;border:1px solid #86EFAC;" if v.get("is_rented") else "background:#E2E8F0;color:#334155;border:1px solid #CBD5E1;"

    cli = esc(v.get("client_description") or "Sin cliente asignado")
    ct = esc(v.get("contract_type_description") or "—")
    branch = esc(v.get("branch_description") or "—")

    yac = esc(v.get("yacimiento_detectado") or "")
    op = esc(v.get("operadora_detectada") or "")
    zona = esc(v.get("zone_description") or branch)
    if yac or op:
        loc_line = f'<div><b>Yacimiento:</b> {yac or "—"} | <b>Operadora:</b> {op or "—"}</div><div><b>Zona:</b> {zona}</div>'
    else:
        loc_line = f'<div><b>Zona / Sucursal:</b> {zona} ({branch})</div>'

    hrs = v.get("cumulative_operational_hours")
    hrs_str = esc(f"{hrs:,.1f} hs".replace(",", ".")) if hrs is not None else "S/D"
    loc_date = esc(v.get("location_date") or "—")
    next_srv = esc(v.get("next_service") or "—")
    days_srv = v.get("days_to_service")
    srv_extra = esc(f" ({days_srv} d)") if days_srv is not None else ""

    lat = float(v["lat"])
    lon = float(v["lon"])
    gms = esc(v.get("coordenadas_gms") or decimal_to_gms(lat, lon))
    d_nqn = esc(v.get("dist_neuquen_km", "-"))
    d_ane = esc(v.get("dist_anelo_km", "-"))

    url_nqn = html.escape(build_gmaps_directions_url(DEFAULT_NQN_COORDS[0], DEFAULT_NQN_COORDS[1], lat, lon), quote=True)
    url_ane = html.escape(build_gmaps_directions_url(DEFAULT_ANELO_COORDS[0], DEFAULT_ANELO_COORDS[1], lat, lon), quote=True)
    mod_sub = f'<div style="font-size:11px;color:#475569;margin-bottom:4px;">{mod_desc}</div>' if mod_desc else ""

    return (
        f'<div style="font-family:system-ui,-apple-system,sans-serif;font-size:12px;line-height:1.4;min-width:265px;max-width:330px;color:#0F172A;">'
        f'<div style="display:flex;align-items:center;justify-content:space-between;gap:6px;flex-wrap:wrap;border-bottom:2.5px solid {color_hex};padding-bottom:5px;margin-bottom:6px;">'
        f'<strong style="font-size:13.5px;color:{color_hex};">{lid} — {brand_mod}</strong>'
        f'<span style="display:inline-flex;gap:4px;">'
        f'<span style="{code_style}padding:1px 6px;border-radius:999px;font-size:9.5px;font-weight:800;">{code}</span>'
        f'<span style="{eng_style}padding:1px 6px;border-radius:999px;font-size:9.5px;font-weight:800;">{eng_txt}</span>'
        f'</span></div>'
        f'{mod_sub}'
        f'<div><b>Cliente:</b> {cli} · <b>Contrato:</b> {ct}</div>'
        f'{loc_line}'
        f'<div style="margin-top:5px;padding:5px 7px;background:#F8FAFC;border:1px solid #E2E8F0;border-radius:6px;font-size:11.5px;">'
        f'<b>Horómetro:</b> {hrs_str} · <b>Último GPS:</b> {loc_date}<br/>'
        f'<b>Próx. service:</b> {next_srv}{srv_extra}'
        f'</div>'
        f'<div style="margin-top:4px;font-family:monospace;font-size:10.8px;color:#334155;">📍 {lat:.6f}, {lon:.6f}<br><span style="color:#64748B;">GMS: {gms}</span></div>'
        f'<div style="margin-top:7px;padding:6px 8px;background:#F0FDF4;border:1px solid #BBF7D0;border-radius:8px;">'
        f'<div style="font-size:11px;font-weight:800;color:#065F46;margin-bottom:4px;">📏 Distancias y Rutas Google Maps</div>'
        f'<div style="display:flex;align-items:center;justify-content:space-between;gap:6px;margin-bottom:4px;">'
        f'<span><b>Base Neuquén:</b> {d_nqn} km</span>'
        f'<span style="display:inline-flex;gap:4px;">'
        f'<a href="{url_nqn}" target="_blank" rel="noopener" style="background:#006837;color:#FFF;text-decoration:none;padding:2px 7px;border-radius:5px;font-size:10.5px;font-weight:700;">Ir ↗</a>'
        f'<button type="button" onclick="navigator.clipboard&&navigator.clipboard.writeText(\'{url_nqn}\');this.innerText=\'✓\';" style="background:#FFF;color:#006837;border:1px solid #006837;padding:2px 6px;border-radius:5px;font-size:10.5px;font-weight:700;cursor:pointer;" title="Copiar link Cómo llegar desde Neuquén">Copiar</button>'
        f'</span></div>'
        f'<div style="display:flex;align-items:center;justify-content:space-between;gap:6px;">'
        f'<span><b>Base Añelo:</b> {d_ane} km</span>'
        f'<span style="display:inline-flex;gap:4px;">'
        f'<a href="{url_ane}" target="_blank" rel="noopener" style="background:#006837;color:#FFF;text-decoration:none;padding:2px 7px;border-radius:5px;font-size:10.5px;font-weight:700;">Ir ↗</a>'
        f'<button type="button" onclick="navigator.clipboard&&navigator.clipboard.writeText(\'{url_ane}\');this.innerText=\'✓\';" style="background:#FFF;color:#006837;border:1px solid #006837;padding:2px 6px;border-radius:5px;font-size:10.5px;font-weight:700;cursor:pointer;" title="Copiar link Cómo llegar desde Añelo">Copiar</button>'
        f'</span></div></div></div>'
    )


def add_dbsmartfleet_layer_to_map(
    mapa: folium.Map,
    vehicles: List[Dict[str, Any]],
    layer_name: str = "🚛 Flota Sullair (dbSmartFleet)",
    show: bool = True,
) -> None:
    if not vehicles:
        return
    cluster = MarkerCluster(
        name=layer_name,
        show=show,
        options={"disableClusteringAtZoom": 12, "maxClusterRadius": 45},
    )
    for v in vehicles:
        color_hex = _dbsf_pin_color(v)
        icon = _build_dbsf_pin_icon(str(v.get("local_id") or "S/D"), color_hex, bool(v.get("engine_on")))
        folium.Marker(
            location=[float(v["lat"]), float(v["lon"])],
            icon=icon,
            tooltip=folium.Tooltip(_build_dbsf_short_tooltip(v), sticky=True),
            popup=folium.Popup(_build_dbsf_popup_html(v), max_width=340),
        ).add_to(cluster)
    cluster.add_to(mapa)
