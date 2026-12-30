"""
PetroMaps — Iconografía SVG de Equipos, Cálculo de Distancias Haversine,
Tooltips Enriquecidos con Rutas Google Maps y Alertas de Permanencia.
"""

from __future__ import annotations

import base64
import html
import math
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

import folium
from shapely.geometry import Point

# ==============================================================================
# ICONOGRAFÍA DE EQUIPOS (Colores y siluetas según lámina oficial PetroMaps)
# ==============================================================================
EQUIPMENT_FAMILIES: Dict[str, Dict[str, Any]] = {
    "Perforador (RIG)": {
        "color": "#1E3A8A",
        "short": "RIG",
        "alert_days": 90,
        "svg_path": (
            '<path d="M12 4 L15 20 M12 4 L9 20 M8 20 L16 20 M10.2 14 L13.8 14 '
            'M10.8 10 L13.2 10 M9.6 17 L14.4 17 M12 4 L12 20" '
            'stroke="white" stroke-width="1.5" fill="none" stroke-linecap="round" stroke-linejoin="round"/>'
        ),
    },
    "Set de Fractura": {
        "color": "#DC2626",
        "short": "FRAC",
        "alert_days": 25,
        "svg_path": (
            '<rect x="5" y="12" width="9" height="5" rx="1" fill="none" stroke="white" stroke-width="1.4"/>'
            '<path d="M14 13.5 L18 13.5 L19.5 15.5 L19.5 17 L14 17 Z" fill="none" stroke="white" stroke-width="1.4"/>'
            '<rect x="14.5" y="5.5" width="3.5" height="6.5" rx="0.8" fill="none" stroke="white" stroke-width="1.3"/>'
            '<circle cx="8" cy="18.5" r="1.4" fill="white"/><circle cx="17" cy="18.5" r="1.4" fill="white"/>'
        ),
    },
    "Equipo de Pulling": {
        "color": "#D97706",
        "short": "PULL",
        "alert_days": 20,
        "svg_path": (
            '<path d="M7 17 L10 5 L12.5 17 M6 17 L19 17 L19 14 L15.5 14 L14.5 17" '
            'stroke="white" stroke-width="1.4" fill="none" stroke-linecap="round" stroke-linejoin="round"/>'
            '<circle cx="8.5" cy="18.5" r="1.4" fill="white"/><circle cx="16.5" cy="18.5" r="1.4" fill="white"/>'
        ),
    },
    "Coiled Tubing": {
        "color": "#0D9488",
        "short": "CT",
        "alert_days": 20,
        "svg_path": (
            '<circle cx="10.5" cy="11.5" r="3.6" fill="none" stroke="white" stroke-width="1.5"/>'
            '<circle cx="10.5" cy="11.5" r="1.2" fill="white"/>'
            '<path d="M5.5 16.5 L19 16.5 L19 13.5 L16 13.5 L15 16.5 M13.8 9.5 C16.5 8 17.5 10 17.5 12" '
            'stroke="white" stroke-width="1.4" fill="none" stroke-linecap="round"/>'
            '<circle cx="8" cy="18.3" r="1.3" fill="white"/><circle cx="16.5" cy="18.3" r="1.3" fill="white"/>'
        ),
    },
    "Wireline": {
        "color": "#7C3AED",
        "short": "WL",
        "alert_days": 15,
        "svg_path": (
            '<path d="M6 16.5 L18.5 16.5 L18.5 13.5 L15.5 13.5 L14.5 16.5 M8 14 L14.5 6.5 L16.5 8.5 L11.5 14" '
            'stroke="white" stroke-width="1.4" fill="none" stroke-linecap="round" stroke-linejoin="round"/>'
            '<circle cx="11.5" cy="13.5" r="1.8" fill="none" stroke="white" stroke-width="1.3"/>'
            '<circle cx="8" cy="18.3" r="1.3" fill="white"/><circle cx="16.5" cy="18.3" r="1.3" fill="white"/>'
        ),
    },
    "Workover": {
        "color": "#2563EB",
        "short": "WO",
        "alert_days": 45,
        "svg_path": (
            '<path d="M8.5 17 L9.5 4.5 L11.5 4.5 L12.5 17 M6 17 L19 17 L19 13.5 L15.5 13.5 L14.5 17" '
            'stroke="white" stroke-width="1.4" fill="none" stroke-linecap="round" stroke-linejoin="round"/>'
            '<path d="M9.2 9.5 L11.8 9.5 M8.9 13 L12.1 13" stroke="white" stroke-width="1.2"/>'
            '<circle cx="8.5" cy="18.4" r="1.3" fill="white"/><circle cx="16.8" cy="18.4" r="1.3" fill="white"/>'
        ),
    },
    "Set de MPD": {
        "color": "#C2410C",
        "short": "MPD",
        "alert_days": 60,
        "svg_path": (
            '<rect x="12.5" y="6.5" width="7" height="4.8" rx="0.8" fill="none" stroke="white" stroke-width="1.3"/>'
            '<path d="M16 6.5 V4.5 M14.6 5.2 C14.6 4.4 15.2 4 16 4 C16.8 4 17.4 4.4 17.4 5.2" stroke="white" stroke-width="1.1" fill="none" stroke-linecap="round"/>'
            '<path d="M4.5 17.5 H13.5 M5.5 17.5 V12.5 H12.5 V17.5 M7 12.5 V10.5 M11 12.5 V10.5" stroke="white" stroke-width="1.3" fill="none" stroke-linecap="round" stroke-linejoin="round"/>'
            '<circle cx="9" cy="9.5" r="1.5" fill="none" stroke="white" stroke-width="1.1"/>'
            '<path d="M16.5 13 V18 M15 14.5 H18 M15 16.5 H18 M13.5 15.5 H15" stroke="white" stroke-width="1.3" fill="none" stroke-linecap="round"/>'
        ),
    },
    "Equipo Sullair": {
        "color": "#059669",
        "short": "SUL",
        "alert_days": 120,
        "svg_path": (
            '<rect x="5.5" y="9" width="11" height="7" rx="1.2" fill="none" stroke="white" stroke-width="1.5"/>'
            '<path d="M8 11.5 L10.5 11.5 M8 13.5 L10.5 13.5 M16.5 15 L19.5 15" stroke="white" stroke-width="1.4" stroke-linecap="round"/>'
            '<circle cx="9" cy="17.8" r="1.4" fill="white"/><circle cx="13.5" cy="17.8" r="1.4" fill="white"/>'
        ),
    },
    "Base / Logística": {
        "color": "#065F46",
        "short": "BASE",
        "alert_days": 0,
        "svg_path": (
            '<path d="M5 12 L10 8.5 L15 12 V18 H5 Z M15 18 H19.5 V12.5 H15" '
            'stroke="white" stroke-width="1.4" fill="none" stroke-linejoin="round"/>'
            '<rect x="8.3" y="13.5" width="3.4" height="4.5" fill="none" stroke="white" stroke-width="1.2"/>'
            '<path d="M17.2 12.5 V7.5 M15.8 9.5 L18.6 9.5" stroke="#F59E0B" stroke-width="1.3" stroke-linecap="round"/>'
        ),
    },
    "Planta / Instalación Fija": {
        "color": "#334155",
        "short": "PLANTA",
        "alert_days": 0,
        "svg_path": (
            '<path d="M4.5 18 V11 L9 13.5 V11 L13.5 13.5 V8 H17.5 V18 Z" '
            'stroke="white" stroke-width="1.4" fill="none" stroke-linejoin="round"/>'
            '<path d="M15.5 8 V5.5 M18.5 18 V12.5 C18.5 11.7 19.8 11.7 19.8 12.5 V18" '
            'stroke="#38BDF8" stroke-width="1.3" fill="none" stroke-linecap="round"/>'
            '<line x1="7" y1="15.5" x2="11" y2="15.5" stroke="white" stroke-width="1.2"/>'
        ),
    },
    "Almacén": {
        "color": "#92400E",
        "short": "ALM",
        "alert_days": 0,
        "svg_path": (
            '<path d="M4.5 10.5 L12 6 L19.5 10.5 V18 H4.5 Z" '
            'stroke="white" stroke-width="1.4" fill="none" stroke-linejoin="round"/>'
            '<rect x="7.5" y="13" width="4" height="5" fill="none" stroke="white" stroke-width="1.2"/>'
            '<rect x="12.5" y="14.5" width="4" height="3.5" fill="none" stroke="#FCD34D" stroke-width="1.2"/>'
        ),
    },
}

FAMILY_NAMES = list(EQUIPMENT_FAMILIES.keys())

# Exclusivamente activos móviles (usado en la pestaña 'Equipo / Locación Móvil')
MOBILE_FAMILY_NAMES: List[str] = [
    "Perforador (RIG)",
    "Set de Fractura",
    "Equipo de Pulling",
    "Coiled Tubing",
    "Wireline",
    "Workover",
    "Set de MPD",
    "Equipo Sullair",
]

# Catálogo normalizado de subtipos de instalaciones fijas
FIXED_FACILITY_TYPES: List[str] = [
    "PTC (Planta de Tratamiento de Crudo)",
    "PTG (Planta de Tratamiento de Gas)",
    "CPF (Central Processing Facility)",
    "EPF (Early Production Facility)",
    "Satélite / Batería",
    "Planta Compresora / Bombeo",
    "Planta de Inyección / Agua",
    "Almacén",
    "Base Operativa / Logística",
    "Gerencia / Oficinas",
    "Refinería / Planta de Separación",
    "Otra Instalación Fija",
]


def _strip_accents_lower(text: str) -> str:
    s = unicodedata.normalize("NFKD", str(text or ""))
    return "".join(ch for ch in s if not unicodedata.combining(ch)).lower().strip()


_COMPANY_ALIAS_RULES: List[Tuple[Tuple[str, ...], str]] = [
    (("ypf",), "YPF"),
    (("vista energy", "vista oil", "vista"), "Vista"),
    (("pan american energy", "panamerican", "pae"), "Pan American Energy"),
    (("pluspetrol",), "Pluspetrol"),
    (("tecpetrol",), "Tecpetrol"),
    (("pampa energia", "pampa"), "Pampa Energía"),
    (("shell",), "Shell"),
    (("total austral", "totalenergies", "total energies"), "TotalEnergies"),
    (("chevron",), "Chevron"),
    (("phoenix global",), "Phoenix Global Resources"),
    (("geopark",), "GeoPark"),
    (("techint",), "Techint"),
    (("pecom",), "Pecom"),
    (("sacde",), "SACDE"),
    (("chediack",), "Chediack"),
    (("halliburton",), "Halliburton"),
    (("schlumberger", "slb"), "SLB"),
    (("helmerich", "h&p", "h & p"), "H&P"),
    (("nabors",), "Nabors"),
    (("san antonio internacional", "san antonio", "sai"), "San Antonio Internacional"),
    (("weatherford",), "Weatherford"),
    (("baker hughes",), "Baker Hughes"),
    (("calfrac",), "Calfrac"),
    (("tenaris",), "Tenaris"),
    (("aesa", "a-evangelista", "evangelista"), "AESA"),
    (("sullair",), "Sullair Argentina"),
    (("expro",), "Expro"),
    (("dls archer", "dls"), "DLS"),
    (("gas y petroleo", "gyp"), "GyP"),
    (("capex",), "Capex"),
    (("compania general de combustibles", "cgc"), "CGC"),
    (("tango energy", "aconcagua"), "TanGo Energy"),
    (("medanito",), "Medanito"),
    (("entre lomas",), "Entre Lomas"),
    (("exxonmobil", "exxon"), "ExxonMobil"),
    (("equinor",), "Equinor"),
    (("wintershall",), "Wintershall"),
    (("petronas",), "Petronas"),
    (("ocasa",), "OCASA"),
]

_LEGAL_SUFFIX_RE = re.compile(
    r"\b("
    r"s\.?\s*a\.?\s*c\.?\s*i\.?\s*f\.?\s*i\.?\s*a\.?|"
    r"s\.?\s*a\.?\s*c\.?\s*i\.?\s*f\.?|"
    r"s\.?\s*a\.?\s*i\.?\s*c\.?\s*a\.?|"
    r"s\.?\s*a\.?\s*c\.?\s*e\.?\s*i\.?|"
    r"s\.?\s*a\.?\s*c\.?\s*i\.?|"
    r"s\.?\s*a\.?\s*u\.?|"
    r"s\.?\s*r\.?\s*l\.?|"
    r"s\.?\s*a\.?|"
    r"s\.?\s*l\.?|"
    r"s\.?\s*h\.?|"
    r"cia\.?|"
    r"sucursal\s+argentina"
    r")\b",
    flags=re.IGNORECASE,
)


def normalize_company_name(raw_name: str) -> str:
    """
    Unifica razones sociales fiscales y variantes de escritura hacia un nombre canónico limpio.
    """
    s = str(raw_name or "").strip()
    if not s or s.lower() in ("nan", "none", "null", "sin operadora", "-"):
        return ""

    norm = _strip_accents_lower(s)
    norm_clean = re.sub(r"[^a-z0-9&\s]", " ", norm)
    norm_clean = re.sub(r"\s+", " ", norm_clean).strip()

    for keywords, canonical in _COMPANY_ALIAS_RULES:
        for kw in keywords:
            if len(kw) <= 3:
                if re.search(rf"\b{re.escape(kw)}\b", norm_clean):
                    return canonical
            elif kw in norm_clean:
                return canonical

    cleaned = _LEGAL_SUFFIX_RE.sub(" ", s)
    cleaned = re.sub(r"[.,;]+", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" -/")
    if not cleaned:
        cleaned = s

    words = []
    for w in cleaned.split():
        if len(w) <= 4 and w.isupper() and w.isalpha():
            words.append(w)
        else:
            words.append(w.capitalize())
    return " ".join(words)


def get_canonical_company_catalog() -> List[str]:
    """Devuelve la lista ordenada de nombres canónicos conocidos de empresas y operadoras."""
    return sorted({canonical for _, canonical in _COMPANY_ALIAS_RULES})


def classify_fixed_facility_type(nombre: str, detalle: str = "", raw_tipo: str = "") -> str:
    """
    Clasifica de forma determinística e idempotente el subtipo de una instalación fija
    evaluando raw_tipo + nombre + detalle (case-insensitive, ignorando tildes)
    según el orden de prioridad definido para PetroMaps.
    """
    # Si ya coincide exactamente con un tipo canónico distinto de "Otra Instalación Fija", respetarlo
    rt = str(raw_tipo or "").strip()
    if rt in FIXED_FACILITY_TYPES and rt != "Otra Instalación Fija":
        return rt

    haystack = _strip_accents_lower(f"{rt} {nombre} {detalle}")

    rules = [
        (("almacen", "deposito"), "Almacén"),
        (("cpf",), "CPF (Central Processing Facility)"),
        (("epf",), "EPF (Early Production Facility)"),
        (("ptc", "tratamiento de crudo"), "PTC (Planta de Tratamiento de Crudo)"),
        (("ptg", "tratamiento de gas", "turbo expander"), "PTG (Planta de Tratamiento de Gas)"),
        (("bateria", "bat ", "satelite"), "Satélite / Batería"),
        (("compresor", "bombeo", "e.b.", "usp"), "Planta Compresora / Bombeo"),
        (("inyeccion", "pias", "piad", "captacion", "agua"), "Planta de Inyección / Agua"),
        (("base", "campamento", "logistica"), "Base Operativa / Logística"),
        (("gerencia", "oficina", "edificio"), "Gerencia / Oficinas"),
        (("refineria", "destileria", "separadora", "acondicionamiento"), "Refinería / Planta de Separación"),
    ]
    for keywords, target_type in rules:
        if any(kw in haystack for kw in keywords):
            return target_type
    return "Otra Instalación Fija"


def decimal_to_gms(lat: float, lon: float) -> str:
    """Convierte coordenadas decimales (lat, lon) a formato GMS: DD°MM'SS.S\"S, DD°MM'SS.S\"W."""
    def _conv(val: float, pos: str, neg: str) -> str:
        hemi = pos if val >= 0 else neg
        av = abs(float(val))
        deg = int(av)
        rem = (av - deg) * 60.0
        mins = int(rem)
        secs = (rem - mins) * 60.0
        return f"{deg:02d}°{mins:02d}'{secs:04.1f}\"{hemi}"

    return f"{_conv(lat, 'N', 'S')}, {_conv(lon, 'E', 'W')}"

DEFAULT_NQN_COORDS = (-38.903778, -68.086028)
DEFAULT_ANELO_COORDS = (-38.339444, -68.821639)


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Calcula distancia geodésica Haversine en kilómetros entre dos puntos WGS84."""
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2.0) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2.0) ** 2
    return round(2.0 * r * math.asin(min(1.0, math.sqrt(a))), 1)


def get_base_coords_from_list(sullair_bases: List[Dict[str, Any]]) -> Tuple[Tuple[float, float], Tuple[float, float]]:
    """Resuelve coordenadas vivas de Base Neuquén y Base Añelo desde la lista de bases Sullair."""
    nqn = DEFAULT_NQN_COORDS
    anelo = DEFAULT_ANELO_COORDS
    for b in sullair_bases or []:
        name = str(b.get("nombre") or "").lower()
        bid = str(b.get("id") or "").lower()
        try:
            lat = float(b.get("lat"))
            lon = float(b.get("lon"))
        except (TypeError, ValueError):
            continue
        if "neuqu" in name or "nqn" in bid or "neuquen" in bid:
            nqn = (lat, lon)
        elif "añelo" in name or "anelo" in name or "anelo" in bid:
            anelo = (lat, lon)
    return nqn, anelo


def build_gmaps_directions_url(orig_lat: float, orig_lon: float, dest_lat: float, dest_lon: float) -> str:
    """Genera link directo de Google Maps Directions (Cómo llegar) entre origen y destino."""
    return (
        f"https://www.google.com/maps/dir/?api=1"
        f"&origin={orig_lat:.6f},{orig_lon:.6f}"
        f"&destination={dest_lat:.6f},{dest_lon:.6f}"
        f"&travelmode=driving"
    )


def resolve_area_operadora(lat: float, lon: float, gdf, col_nombre: str = "nombre", col_operadora: str = "operador") -> Tuple[str, str]:
    """Busca qué yacimiento y operadora contienen las coordenadas (lat, lon) en el GeoDataFrame."""
    if gdf is None or gdf.empty:
        return "", ""
    try:
        pt = Point(float(lon), float(lat))
        matches = gdf[gdf.geometry.contains(pt)]
        if not matches.empty:
            row = matches.iloc[0]
            return str(row.get(col_nombre, "") or "").strip(), str(row.get(col_operadora, "") or "").strip()
    except Exception:
        pass
    return "", ""


def build_svg_pin_icon(
    familia: str,
    is_future: bool = False,
    estado: str = "activo",
    label_badge: str = "",
) -> folium.CustomIcon:
    """
    Construye un CustomIcon vectorial SVG embebido en base64 (100% compatible con todas
    las versiones de Folium, streamlit-folium, MarkerCluster y exportación HTML offline).
    - Actual: pin sólido con color e ícono de la familia.
    - Futuro (NEW): borde dorado punteado + etiqueta NEW.
    - En Base / Inactivo: borde gris y menor opacidad.
    """
    fam_meta = EQUIPMENT_FAMILIES.get(familia, EQUIPMENT_FAMILIES["Perforador (RIG)"])
    color = fam_meta["color"]
    svg_inner = fam_meta["svg_path"]

    opacity = "0.68" if estado in ("inactivo", "en_base") and not is_future else "1.0"
    stroke_col = "#F59E0B" if is_future else ("#94A3B8" if estado in ("inactivo", "en_base") else "#FFFFFF")
    stroke_dash = 'stroke-dasharray="3 2"' if is_future else ""
    stroke_w = "2.4" if is_future else "1.8"

    if is_future:
        svg_w, svg_h = 52, 46
        anchor_x, anchor_y = 20, 44
        svg_str = (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{svg_w}" height="{svg_h}" viewBox="0 0 {svg_w} {svg_h}">'
            f'<g opacity="{opacity}" transform="translate(3, 4)">'
            f'<path d="M17 1 C8.2 1 1.5 7.7 1.5 16.2 C1.5 27.3 17 40.5 17 40.5 C17 40.5 32.5 27.3 32.5 16.2 C32.5 7.7 25.8 1 17 1 Z" '
            f'fill="{color}" stroke="{stroke_col}" stroke-width="{stroke_w}" {stroke_dash}/>'
            f'<g transform="translate(5, 4.5)">{svg_inner}</g>'
            f'</g>'
            f'<rect x="24" y="1" width="27" height="13" rx="4" fill="#F59E0B" stroke="#FFFFFF" stroke-width="1"/>'
            f'<text x="37.5" y="10.5" text-anchor="middle" font-family="Arial,sans-serif" font-size="8.5" font-weight="900" fill="#111827">NEW</text>'
            f'</svg>'
        )
    elif label_badge:
        safe_lbl = html.escape(str(label_badge).strip()[:13])
        pill_w = max(44, min(94, len(safe_lbl) * 6 + 12))
        svg_w = max(44, pill_w + 6)
        svg_h = 58
        cx = svg_w / 2.0
        pin_x = cx - 17.0
        pill_x = cx - (pill_w / 2.0)
        anchor_x, anchor_y = int(round(cx)), 42
        svg_str = (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{svg_w}" height="{svg_h}" viewBox="0 0 {svg_w} {svg_h}">'
            f'<g opacity="{opacity}" transform="translate({pin_x:.1f}, 1)">'
            f'<path d="M17 1 C8.2 1 1.5 7.7 1.5 16.2 C1.5 27.3 17 40.5 17 40.5 C17 40.5 32.5 27.3 32.5 16.2 C32.5 7.7 25.8 1 17 1 Z" '
            f'fill="{color}" stroke="{stroke_col}" stroke-width="{stroke_w}" {stroke_dash}/>'
            f'<g transform="translate(5, 4.5)">{svg_inner}</g>'
            f'</g>'
            f'<rect x="{pill_x:.1f}" y="43" width="{pill_w}" height="14" rx="4" fill="#0F172A" fill-opacity="0.9" stroke="#FFFFFF" stroke-opacity="0.35" stroke-width="0.9"/>'
            f'<text x="{cx:.1f}" y="53" text-anchor="middle" font-family="Arial,sans-serif" font-size="9" font-weight="700" fill="#F8FAFC">{safe_lbl}</text>'
            f'</svg>'
        )
    else:
        svg_w, svg_h = 36, 44
        anchor_x, anchor_y = 18, 42
        svg_str = (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{svg_w}" height="{svg_h}" viewBox="0 0 {svg_w} {svg_h}">'
            f'<g opacity="{opacity}" transform="translate(1, 1)">'
            f'<path d="M17 1 C8.2 1 1.5 7.7 1.5 16.2 C1.5 27.3 17 40.5 17 40.5 C17 40.5 32.5 27.3 32.5 16.2 C32.5 7.7 25.8 1 17 1 Z" '
            f'fill="{color}" stroke="{stroke_col}" stroke-width="{stroke_w}" {stroke_dash}/>'
            f'<g transform="translate(5, 4.5)">{svg_inner}</g>'
            f'</g>'
            f'</svg>'
        )

    b64_svg = base64.b64encode(svg_str.encode("utf-8")).decode("ascii")
    return folium.CustomIcon(
        icon_image=f"data:image/svg+xml;base64,{b64_svg}",
        icon_size=(svg_w, svg_h),
        icon_anchor=(anchor_x, anchor_y),
        popup_anchor=(0, -38),
    )


def _format_estado_badge(estado: str, is_future: bool = False) -> str:
    if is_future:
        return '<span style="background:#FEF3C7;color:#92400E;border:1px solid #F59E0B;padding:1px 6px;border-radius:999px;font-size:10px;font-weight:800;">PRÓXIMA LOCACIÓN (NEW)</span>'
    est = (estado or "activo").lower()
    if est == "en_base":
        return '<span style="background:#E0F2FE;color:#075985;border:1px solid #38BDF8;padding:1px 6px;border-radius:999px;font-size:10px;font-weight:800;">EN BASE</span>'
    if est == "inactivo":
        return '<span style="background:#F1F5F9;color:#475569;border:1px solid #CBD5E1;padding:1px 6px;border-radius:999px;font-size:10px;font-weight:800;">INACTIVO</span>'
    return '<span style="background:#DCFCE7;color:#166534;border:1px solid #4ADE80;padding:1px 6px;border-radius:999px;font-size:10px;font-weight:800;">OPERATIVO ACTUAL</span>'


def _format_arg_dt(ts_raw: str, with_time: bool = False) -> str:
    """Convierte un timestamp ISO UTC a hora Argentina (UTC-3) en formato DD/MM/AAAA [HH:MM]."""
    s = str(ts_raw or "").strip()
    if not s:
        return ""
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        dt_arg = dt.astimezone(timezone(timedelta(hours=-3)))
        return dt_arg.strftime("%d/%m/%Y %H:%M") if with_time else dt_arg.strftime("%d/%m/%Y")
    except ValueError:
        return s[:16].replace("T", " ") if with_time else s[:10]


def _author_initials(name: str) -> str:
    parts = [p for p in str(name or "").replace("(", " ").replace(")", " ").split() if p]
    if len(parts) >= 2:
        return (parts[0][0] + parts[-1][0]).upper()
    if parts:
        return parts[0][:2].upper()
    return "US"


def _author_color(name: str, custom_color: str = "") -> str:
    if custom_color and custom_color.startswith("#") and len(custom_color) in (4, 7):
        return custom_color
    palette = ["#006837", "#1E3A8A", "#0D9488", "#7C3AED", "#D97706", "#2563EB", "#B45309", "#0F766E"]
    h = sum(ord(c) for c in str(name or "user"))
    return palette[h % len(palette)]


def build_author_avatar_html(autor: str, avatar_url: str = "", avatar_color: str = "", size: int = 20) -> str:
    """Genera un mini avatar circular (foto del usuario o iniciales con color consistente)."""
    ini = html.escape(_author_initials(autor))
    bg = html.escape(_author_color(autor, avatar_color))
    fallback_span = (
        f'<span style="display:{{disp}};align-items:center;justify-content:center;width:{size}px;height:{size}px;'
        f'border-radius:50%;background:{bg};color:#FFFFFF;font-size:{max(9, size // 2 - 1)}px;font-weight:800;'
        f'flex-shrink:0;border:1px solid rgba(0,0,0,0.12);">{ini}</span>'
    )
    if avatar_url and str(avatar_url).startswith(("http://", "https://", "data:image/")):
        safe_src = html.escape(str(avatar_url), quote=True)
        return (
            f'<img src="{safe_src}" alt="{ini}" width="{size}" height="{size}" '
            f'style="width:{size}px;height:{size}px;border-radius:50%;object-fit:cover;flex-shrink:0;border:1px solid rgba(0,0,0,0.15);" '
            f'onerror="this.style.display=\'none\';if(this.nextElementSibling)this.nextElementSibling.style.display=\'inline-flex\';">'
            + fallback_span.format(disp="none")
        )
    return fallback_span.format(disp="inline-flex")


def _format_short_date_ar(date_str: str) -> str:
    s = str(date_str or "").strip()
    if not s:
        return ""
    try:
        dt = datetime.fromisoformat(s[:10])
        return dt.strftime("%d/%m/%Y")
    except Exception:
        return s


def build_pin_tooltip_html(
    title: str,
    empresa: str,
    familia: str,
    lat: float,
    lon: float,
    sullair_bases: List[Dict[str, Any]],
    estado: str = "activo",
    is_future: bool = False,
    yacimiento: str = "",
    operadora: str = "",
    extras: Optional[List[Dict[str, Any]]] = None,
    detalles: str = "",
    autor: str = "",
    updated_at: str = "",
    autor_avatar: str = "",
    autor_color: str = "",
    subtipo_display: str = "",
    next_start_date: str = "",
) -> str:
    """Tooltip compacto (hover) que incluye yacimiento, operadora, subtipo real, decimal+GMS y distancias NQN/Añelo."""
    nqn, anelo = get_base_coords_from_list(sullair_bases)
    d_nqn = haversine_km(lat, lon, nqn[0], nqn[1])
    d_ane = haversine_km(lat, lon, anelo[0], anelo[1])
    gms_str = decimal_to_gms(lat, lon)

    fam_color = EQUIPMENT_FAMILIES.get(familia, EQUIPMENT_FAMILIES["Perforador (RIG)"])["color"]
    badge = _format_estado_badge(estado, is_future)
    tipo_label = subtipo_display.strip() if subtipo_display else familia

    lines = [
        f'<div style="font-family:system-ui,-apple-system,sans-serif;font-size:12px;line-height:1.38;min-width:230px;max-width:305px;width:100%;white-space:normal;word-wrap:break-word;overflow-wrap:break-word;box-sizing:border-box;color:#0F172A;">',
        f'  <div style="display:flex;align-items:center;justify-content:space-between;gap:6px;flex-wrap:wrap;border-bottom:2px solid {fam_color};padding-bottom:4px;margin-bottom:5px;">',
        f'    <strong style="font-size:13px;color:{fam_color};">{html.escape(title)}</strong>',
        f'    {badge}',
        f'  </div>',
        f'  <div><b>Empresa:</b> {html.escape(empresa or "—")} · <span style="color:#475569;">{html.escape(tipo_label)}</span></div>',
    ]
    if yacimiento or operadora:
        lines.append(
            f'  <div><b>Yacimiento:</b> {html.escape(yacimiento or "Sin datos")} | <b>Operadora:</b> {html.escape(operadora or "Sin datos")}</div>'
        )
    if next_start_date:
        lines.append(
            f'  <div style="margin-top:2px;color:#B45309;font-weight:700;">📅 Inicio estimado: {html.escape(_format_short_date_ar(next_start_date))}</div>'
        )
    if extras:
        ex_rows = []
        for e in extras[:4]:
            if not isinstance(e, dict):
                continue
            t_ex = html.escape(str(e.get("tipo") or "Servicio"))
            emp_ex = html.escape(str(e.get("empresa") or ""))
            det_ex = html.escape(str(e.get("detalle") or ""))
            line_txt = f"<b>{t_ex}</b>"
            if emp_ex:
                line_txt += f" · {emp_ex}"
            if det_ex:
                line_txt += f" <span style='color:#64748B;'>({det_ex[:45]})</span>"
            ex_rows.append(f"<div style='padding-left:6px;'>• {line_txt}</div>")
        if len(extras) > 4:
            ex_rows.append(f"<div style='padding-left:6px;color:#64748B;'>+ {len(extras) - 4} servicio(s) más...</div>")
        if ex_rows:
            lines.append(
                '<div style="margin-top:4px;padding:4px 6px;background:#F8FAFC;border-left:2.5px solid #94A3B8;border-radius:4px;font-size:11px;color:#1E293B;">'
                '<div style="font-weight:700;color:#475569;margin-bottom:2px;">Otras empresas / servicios en locación:</div>'
                + "".join(ex_rows)
                + "</div>"
            )
    if detalles:
        lines.append(f'  <div style="margin-top:2px;color:#475569;"><b>Detalle:</b> {html.escape(detalles[:110])}</div>')
    lines.append(
        f'  <div style="margin-top:4px;font-family:monospace;font-size:10.8px;color:#334155;">'
        f'📍 {lat:.5f}, {lon:.5f}<br><span style="color:#64748B;">GMS: {html.escape(gms_str)}</span></div>'
    )
    lines.append(
        f'  <div style="margin-top:4px;padding-top:4px;border-top:1px dashed #CBD5E1;font-size:11.5px;">'
        f'    <b>Dist. Base Neuquén:</b> {d_nqn} km &nbsp;|&nbsp; <b>Base Añelo:</b> {d_ane} km'
        f'  </div>'
    )
    if autor:
        upd_short = _format_arg_dt(updated_at, with_time=False)
        av_html = build_author_avatar_html(autor, autor_avatar, autor_color, size=18)
        lines.append(
            f'  <div style="margin-top:4px;font-size:10.5px;color:#64748B;display:flex;align-items:center;gap:5px;">'
            f'{av_html}<span>Aporte: <b>{html.escape(autor)}</b>'
            + (f' ({html.escape(upd_short)})' if upd_short else '')
            + '</span></div>'
        )
    lines.append('  <div style="margin-top:3px;font-size:10px;color:#059669;font-weight:700;">Clic en el pin para abrir/copiar "Cómo llegar"</div>')
    lines.append("</div>")
    return "\n".join(lines)


def build_pin_popup_html(
    title: str,
    empresa: str,
    familia: str,
    lat: float,
    lon: float,
    sullair_bases: List[Dict[str, Any]],
    estado: str = "activo",
    is_future: bool = False,
    yacimiento: str = "",
    operadora: str = "",
    extras: Optional[List[Dict[str, Any]]] = None,
    detalles: str = "",
    autor: str = "",
    updated_at: str = "",
    autor_avatar: str = "",
    autor_color: str = "",
    subtipo_display: str = "",
    next_start_date: str = "",
) -> str:
    """Popup completo (clic) con distancias Haversine, decimal+GMS, enlaces 'Cómo llegar' y botón de copiar link."""
    nqn, anelo = get_base_coords_from_list(sullair_bases)
    d_nqn = haversine_km(lat, lon, nqn[0], nqn[1])
    d_ane = haversine_km(lat, lon, anelo[0], anelo[1])
    gms_str = decimal_to_gms(lat, lon)

    url_nqn = build_gmaps_directions_url(nqn[0], nqn[1], lat, lon)
    url_ane = build_gmaps_directions_url(anelo[0], anelo[1], lat, lon)

    fam_color = EQUIPMENT_FAMILIES.get(familia, EQUIPMENT_FAMILIES["Perforador (RIG)"])["color"]
    badge = _format_estado_badge(estado, is_future)
    tipo_label = subtipo_display.strip() if subtipo_display else familia

    extras_html = ""
    if extras:
        items_li = []
        for ex in extras:
            if not isinstance(ex, dict):
                continue
            t = html.escape(str(ex.get("tipo") or "Adicional"))
            emp = html.escape(str(ex.get("empresa") or ""))
            det = html.escape(str(ex.get("detalle") or ""))
            parts = [p for p in [emp, det] if p]
            items_li.append(f"<li><b>{t}:</b> {' — '.join(parts) if parts else 'Presente'}</li>")
        if items_li:
            extras_html = (
                '<div style="margin-top:6px;background:#F8FAFC;border:1px solid #E2E8F0;border-radius:6px;padding:5px 8px;">'
                '<div style="font-size:11px;font-weight:800;color:#334155;margin-bottom:2px;">Equipos / Servicios Adicionales:</div>'
                f'<ul style="margin:0;padding-left:15px;font-size:11.5px;color:#1E293B;">{"".join(items_li)}</ul>'
                "</div>"
            )

    detalles_html = ""
    if next_start_date:
        detalles_html += (
            f'<div style="margin-top:5px;padding:4px 7px;background:#FEF3C7;border:1px solid #F59E0B;border-radius:6px;font-size:11.5px;color:#92400E;font-weight:700;">'
            f'📅 Inicio estimado: {html.escape(_format_short_date_ar(next_start_date))}</div>'
        )
    if detalles:
        detalles_html += (
            f'<div style="margin-top:5px;font-size:11.5px;color:#334155;">'
            f'<b>Notas operativas:</b> {html.escape(detalles)}</div>'
        )

    autor_html = ""
    if autor:
        upd_short = _format_arg_dt(updated_at, with_time=True)
        av_html = build_author_avatar_html(autor, autor_avatar, autor_color, size=22)
        autor_html = (
            f'<div style="margin-top:7px;padding-top:5px;border-top:1px solid #E2E8F0;font-size:11px;color:#64748B;display:flex;align-items:center;gap:6px;">'
            f'{av_html}<span><b>Aportado por:</b> {html.escape(autor)}'
            + (f' · {html.escape(upd_short)}' if upd_short else '')
            + "</span></div>"
        )

    safe_url_nqn_js = html.escape(url_nqn, quote=True)
    safe_url_ane_js = html.escape(url_ane, quote=True)

    return f"""
    <div style="font-family:system-ui,-apple-system,sans-serif;font-size:12px;line-height:1.4;min-width:265px;max-width:330px;color:#0F172A;">
        <div style="display:flex;align-items:center;justify-content:space-between;gap:6px;border-bottom:2.5px solid {fam_color};padding-bottom:5px;margin-bottom:6px;">
            <strong style="font-size:13.5px;color:{fam_color};">{html.escape(title)}</strong>
            {badge}
        </div>
        <div><b>Empresa:</b> {html.escape(empresa or "—")}</div>
        <div><b>Tipo:</b> {html.escape(tipo_label)}</div>
        <div><b>Yacimiento:</b> {html.escape(yacimiento or "Fuera de área / Sin datos")}</div>
        <div><b>Operadora:</b> {html.escape(operadora or "Sin datos")}</div>
        <div style="margin-top:3px;font-family:monospace;font-size:10.8px;color:#334155;">📍 {lat:.6f}, {lon:.6f}<br><span style="color:#64748B;">GMS: {html.escape(gms_str)}</span></div>
        {extras_html}
        {detalles_html}
        <div style="margin-top:7px;padding:6px 8px;background:#F0FDF4;border:1px solid #BBF7D0;border-radius:8px;">
            <div style="font-size:11px;font-weight:800;color:#065F46;margin-bottom:4px;">📏 Distancias y Rutas Google Maps</div>
            <div style="display:flex;align-items:center;justify-content:space-between;gap:6px;margin-bottom:4px;">
                <span><b>Base Neuquén:</b> {d_nqn} km</span>
                <span style="display:inline-flex;gap:4px;">
                    <a href="{safe_url_nqn_js}" target="_blank" rel="noopener" style="background:#006837;color:#FFF;text-decoration:none;padding:2px 7px;border-radius:5px;font-size:10.5px;font-weight:700;">Ir ↗</a>
                    <button type="button" onclick="navigator.clipboard&&navigator.clipboard.writeText('{safe_url_nqn_js}');this.innerText='✓';" style="background:#FFF;color:#006837;border:1px solid #006837;padding:2px 6px;border-radius:5px;font-size:10.5px;font-weight:700;cursor:pointer;" title="Copiar link Cómo llegar desde Neuquén">Copiar</button>
                </span>
            </div>
            <div style="display:flex;align-items:center;justify-content:space-between;gap:6px;">
                <span><b>Base Añelo:</b> {d_ane} km</span>
                <span style="display:inline-flex;gap:4px;">
                    <a href="{safe_url_ane_js}" target="_blank" rel="noopener" style="background:#006837;color:#FFF;text-decoration:none;padding:2px 7px;border-radius:5px;font-size:10.5px;font-weight:700;">Ir ↗</a>
                    <button type="button" onclick="navigator.clipboard&&navigator.clipboard.writeText('{safe_url_ane_js}');this.innerText='✓';" style="background:#FFF;color:#006837;border:1px solid #006837;padding:2px 6px;border-radius:5px;font-size:10.5px;font-weight:700;cursor:pointer;" title="Copiar link Cómo llegar desde Añelo">Copiar</button>
                </span>
            </div>
        </div>
        {autor_html}
    </div>
    """


def compute_staleness_alerts(
    equipment_list: List[Dict[str, Any]],
    custom_thresholds: Optional[Dict[str, int]] = None,
) -> List[Dict[str, Any]]:
    """
    Detecta equipos activos que llevan más días de lo esperado en la misma locación.
    """
    now = datetime.now(timezone.utc)
    alerts: List[Dict[str, Any]] = []
    thresholds = {k: int(v.get("alert_days", 60)) for k, v in EQUIPMENT_FAMILIES.items()}
    if custom_thresholds:
        thresholds.update(custom_thresholds)

    for eq in equipment_list or []:
        estado = str(eq.get("estado") or "activo").lower()
        if estado != "activo":
            continue
        fam = str(eq.get("familia") or "Perforador (RIG)")
        limit_days = int(thresholds.get(fam, 60))
        if limit_days <= 0:
            continue
        ts_raw = str(eq.get("location_updated_at") or eq.get("updated_at") or "").strip()
        if not ts_raw:
            continue
        try:
            dt = datetime.fromisoformat(ts_raw.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
        except ValueError:
            continue
        days_here = (now - dt).days
        if days_here >= limit_days:
            alerts.append(
                {
                    "id": eq.get("id"),
                    "equipo": eq.get("nombre", ""),
                    "empresa": eq.get("empresa", ""),
                    "familia": fam,
                    "yacimiento": eq.get("yacimiento", "") or "—",
                    "dias_en_locacion": days_here,
                    "umbral_dias": limit_days,
                    "exceso_dias": days_here - limit_days,
                    "ultima_actualizacion": ts_raw[:10],
                    "autor": eq.get("autor", "") or "Sistema",
                }
            )
    alerts.sort(key=lambda x: x["exceso_dias"], reverse=True)
    return alerts
