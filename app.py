import streamlit as st
import streamlit.components.v1 as components
import geopandas as gpd
import folium
from streamlit_folium import st_folium
import pandas as pd
import numpy as np
import re
import json
import os
import io
import base64
import shutil
import zipfile
import html
from datetime import datetime
from urllib.parse import unquote as url_unquote
from shapely.geometry import Point, shape
import requests

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.patches as mpatches

from reportlab.lib.pagesizes import A4
from reportlab.lib import colors as rl_colors
from reportlab.lib.units import mm
from reportlab.platypus import (
    SimpleDocTemplate,
    Paragraph,
    Spacer,
    Image as RLImage,
    Table,
    TableStyle,
)
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle

from sullapps_ui import (
    inject_custom_css,
    sullapps_spinner,
    celebrate_success,
    verify_sullapps_sso,
    clear_sullapps_sso,
    render_sullapps_portal_notice,
    track_sullapps_event,
)

from services.fleet_store import (
    load_all_sullair_bases,
    load_equipment,
    load_fixed_facilities,
    load_sync_meta,
    migrate_and_classify_fixed_facilities,
)
from services.hp_kml_sync import sync_hp_kml_to_store
from services.geo_helpers import (
    FAMILY_NAMES,
    FIXED_FACILITY_TYPES,
    MOBILE_FAMILY_NAMES,
    compute_staleness_alerts,
    normalize_company_name,
)
from services.gis_facilities_sync import FILE_AREAS_NACION_CUENCA, WMS_NEUQUEN_LAYERS, sanitize_all_stored_facilities
from services.dbsmartfleet_sync import (
    add_dbsmartfleet_layer_to_map,
    fetch_dbsmartfleet_vehicles,
    filter_dbsmartfleet_vehicles,
    is_dbsmartfleet_enabled,
)
from services.fleet_ui import (
    add_fleet_and_bases_layers_to_map,
    filter_fleet_and_facilities,
    find_pin_by_coords,
    render_admin_fleet_tab,
    render_alerts_tab,
    render_collaborative_tab,
    render_header_summary_popovers,
    render_icon_legend_strip,
    render_selected_pin_panel,
)

_PETROMAPS_DIR = os.path.dirname(os.path.abspath(__file__))
_PETROMAPS_LOGO_PATH = os.path.join(_PETROMAPS_DIR, "assets", "logo_petromaps.png")
_SULLAIR_LOGO_PATH = (
    os.path.join(_PETROMAPS_DIR, "assets", "logo_sullair.png")
    if os.path.exists(os.path.join(_PETROMAPS_DIR, "assets", "logo_sullair.png"))
    else os.path.join(_PETROMAPS_DIR, "Logo Sullair Verde.png")
)

st.set_page_config(
    page_title="PetroMaps | Áreas Hidrocarburíferas",
    page_icon=_PETROMAPS_LOGO_PATH if os.path.exists(_PETROMAPS_LOGO_PATH) else "🛢️",
    layout="wide",
    initial_sidebar_state="auto",
)
inject_custom_css()

st.markdown(
    """
    <style>
    .pm-header {
        display: flex;
        align-items: center;
        justify-content: space-between;
        gap: 14px;
        flex-wrap: wrap;
        background: linear-gradient(135deg, #FFFFFF 0%, #F4FAF6 100%);
        border: 1px solid #D1FAE5;
        border-left: 5px solid #006837;
        border-radius: 14px;
        padding: 10px 16px;
        margin-bottom: 12px;
        box-shadow: 0 3px 12px rgba(0, 104, 55, 0.07);
    }
    .pm-brand {
        display: flex;
        align-items: center;
        gap: 12px;
        min-width: 0;
    }
    .pm-brand img {
        height: 44px;
        width: auto;
        object-fit: contain;
        border-radius: 10px;
        flex-shrink: 0;
    }
    .pm-title-wrap {
        display: flex;
        flex-direction: column;
        min-width: 0;
    }
    .pm-brand-name {
        font-size: 1.08rem;
        font-weight: 800;
        color: #064E3B;
        line-height: 1.15;
        letter-spacing: -0.01em;
    }
    .pm-subtitle {
        font-size: 0.80rem;
        font-weight: 600;
        color: #4B5563;
        margin-top: 2px;
    }
    .pm-pill-chip {
        display: inline-flex;
        align-items: center;
        gap: 6px;
        background: #E6F4EA;
        color: #006837;
        border: 1px solid #BBF7D0;
        border-radius: 999px;
        padding: 4px 11px;
        font-size: 0.76rem;
        font-weight: 700;
        white-space: nowrap;
    }
    .pm-swatch-box {
        display: flex;
        align-items: center;
        gap: 8px;
        background: #F8FAFC;
        border: 1px solid #E2E8F0;
        border-radius: 8px;
        padding: 6px 10px;
        margin-top: 6px;
        margin-bottom: 6px;
        font-size: 0.80rem;
        color: #1E293B;
    }
    .pm-swatch-dot {
        width: 18px;
        height: 18px;
        border-radius: 50%;
        border: 1.5px solid #1E293B;
        flex-shrink: 0;
    }
    .pm-search-status {
        margin-top: 6px;
        padding: 8px 10px;
        border-radius: 8px;
        font-size: 0.80rem;
        font-weight: 600;
        line-height: 1.35;
        word-break: break-word;
    }
    .pm-search-ok {
        background: #ECFDF5;
        color: #065F46;
        border: 1px solid #A7F3D0;
    }
    .pm-search-err {
        background: #FEF2F2;
        color: #991B1B;
        border: 1px solid #FECACA;
    }
    .pm-search-loading {
        background: #EFF6FF;
        color: #1E40AF;
        border: 1px solid #BFDBFE;
    }
    @media (max-width: 768px) {
        .pm-header {
            padding: 9px 12px;
            gap: 8px;
            margin-bottom: 8px;
        }
        .pm-brand img {
            height: 36px;
        }
        .pm-brand-name {
            font-size: 0.96rem;
        }
        .pm-subtitle {
            font-size: 0.74rem;
        }
        iframe[title="streamlit_folium.st_folium"] {
            height: 410px !important;
            min-height: 350px !important;
        }
        div[data-testid="stButton"] button,
        div[data-testid="stDownloadButton"] button {
            min-height: 42px !important;
        }
    }
    </style>
    """,
    unsafe_allow_html=True,
)

# ==============================================================================
# 0. SISTEMA DE LOGIN UNIFICADO (SSO SULLAPPS + CONTROL DE ACCESO)
# ==============================================================================
if "usuario" not in st.session_state:
    st.session_state.usuario = None
if "nombre_usuario" not in st.session_state:
    st.session_state.nombre_usuario = None

# Verificar primero si viene autenticado desde el Hub SullApps (SSO firmado)
sso_identity = verify_sullapps_sso()
if sso_identity and not st.session_state.usuario:
    sso_user = sso_identity.get("username", "").lower()
    sso_role = sso_identity.get("role", "user").lower()
    if sso_role == "admin" or sso_user in ("fcendra", "admin"):
        st.session_state.usuario = "admin"
    else:
        st.session_state.usuario = "user"
    st.session_state.nombre_usuario = sso_identity.get("display_name") or sso_user


if not st.session_state.usuario:
    col1, col2, col3 = st.columns([1, 2, 1])
    with col2:
        try:
            st.image("Logo Sullair Verde.png", width=280)
        except Exception:
            st.title("SULLAIR ARGENTINA")

        render_sullapps_portal_notice(app_slug="petromaps")
    st.stop()

# ==============================================================================
# CONSTANTES DE DATOS Y PERSISTENCIA
# ==============================================================================
COL_NOMBRE = "nombre"
COL_OPERADORA = "operador"
RUTA_PUNTOS_FIJOS = "data/puntos_fijos.json"

# Paleta de colores calibrados para diferenciación automática de operadoras / yacimientos
PALETA_PROFESIONAL = {
    "Azul Petróleo (#2B5B84)": "#2B5B84",
    "Verde Sullair (#1B7A43)": "#1B7A43",
    "Ámbar Ocre (#C07A28)": "#C07A28",
    "Terracota Suave (#A84A3B)": "#A84A3B",
    "Pizarra Violeta (#5E4B8B)": "#5E4B8B",
    "Turquesa Austral (#237482)": "#237482",
    "Verde Salvia (#4E7A6B)": "#4E7A6B",
    "Gris Grafito (#4A5568)": "#4A5568",
}

SELECTION_COLORS = [
    "#10B981", "#F59E0B", "#EF4444", "#3B82F6", "#8B5CF6", "#EC4899",
    "#14B8A6", "#F97316", "#06B6D4", "#84CC16", "#E11D48", "#6366F1",
]

PROVINCE_BASE_COLORS = {
    "Neuquén": {"fill": "#64748B", "border": "#94A3B8"},
    "Río Negro": {"fill": "#4D7C6F", "border": "#6EE7B7"},
    "Mendoza": {"fill": "#8C6D46", "border": "#D6B588"},
    "La Pampa": {"fill": "#6B5B8A", "border": "#A78BFA"},
}

# Puntos fijos predeterminados (Bases Sullair)
PUNTOS_FIJOS_DEFAULT = [
    {
        "id": "base_anelo",
        "nombre": "Base Sullair Añelo",
        "coords_raw": "38°20'22.0\"S 68°49'17.9\"W",
        "lat": -38.339444,
        "lon": -68.821639,
        "categoria": "Base Operativa",
        "color": "#006837",
    },
    {
        "id": "base_neuquen",
        "nombre": "Base Sullair Neuquén",
        "coords_raw": "38°54'13.6\"S 68°05'09.7\"W",
        "lat": -38.903778,
        "lon": -68.086028,
        "categoria": "Base Central",
        "color": "#006837",
    },
]


def cargar_puntos_fijos():
    if os.path.exists(RUTA_PUNTOS_FIJOS):
        try:
            with open(RUTA_PUNTOS_FIJOS, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    try:
        os.makedirs(os.path.dirname(RUTA_PUNTOS_FIJOS), exist_ok=True)
        with open(RUTA_PUNTOS_FIJOS, "w", encoding="utf-8") as f:
            json.dump(PUNTOS_FIJOS_DEFAULT, f, indent=2, ensure_ascii=False)
    except Exception:
        pass
    return PUNTOS_FIJOS_DEFAULT


# ==============================================================================
# 1. ACTUALIZACIÓN DE DATOS Y GESTIÓN DE BACKUPS (ADMIN)
# ==============================================================================
DATA_DIR = "data"
BACKUP_DIR = "data_backup"
URL_AREAS_ZIP = (
    "https://portaldatosabiertos.neuquen.gov.ar/dataset/"
    "d726d6de-bf79-4302-bc5e-1f2b975fc9a3/resource/"
    "8750c10c-9ad9-473f-9862-a9b1dabaf7d4/download/areas_hidrocarburiferas.zip"
)


def _crear_backup():
    """Copia la carpeta data/ actual a data_backup/ si existe y tiene contenido."""
    if os.path.exists(DATA_DIR) and os.listdir(DATA_DIR):
        if os.path.exists(BACKUP_DIR):
            shutil.rmtree(BACKUP_DIR)
        shutil.copytree(DATA_DIR, BACKUP_DIR)
        return True
    return False


def restaurar_backup():
    """Restaura el mapa desde la copia de seguridad previa."""
    try:
        if not os.path.exists(BACKUP_DIR) or not os.listdir(BACKUP_DIR):
            st.sidebar.warning("No hay ninguna copia de seguridad guardada para restaurar.")
            return

        with sullapps_spinner("general"):
            if os.path.exists(DATA_DIR):
                shutil.rmtree(DATA_DIR)
            shutil.copytree(BACKUP_DIR, DATA_DIR)

        celebrate_success("¡Copia de seguridad restaurada correctamente!")
        st.cache_data.clear()
        st.rerun()
    except Exception as e:
        st.sidebar.error(f"Error al restaurar el backup: {e}")


def actualizar_datos():
    """Descarga la capa oficial de áreas, genera backup y actualiza data/."""
    try:
        with sullapps_spinner("general"):
            # 1. Descarga del paquete
            r = requests.get(URL_AREAS_ZIP, timeout=45)
            r.raise_for_status()

            # 2. Validación en memoria del archivo ZIP
            z = zipfile.ZipFile(io.BytesIO(r.content))
            test_zip = z.testzip()
            if test_zip is not None:
                raise ValueError(f"El archivo ZIP descargado está corrupto (falló en {test_zip}).")

            # 3. Resguardo del mapa actual funcional
            hubo_backup = _crear_backup()

            # 4. Descompresión atómica
            os.makedirs(DATA_DIR, exist_ok=True)
            z.extractall(DATA_DIR)

        msg = "¡Datos geográficos actualizados correctamente desde el portal de Neuquén!"
        if hubo_backup:
            msg += " Se guardó un backup del mapa anterior."
        celebrate_success(msg)

        st.cache_data.clear()
        st.rerun()

    except Exception as e:
        # En caso de fallo crítico durante la actualización, intenta recuperar el backup
        if os.path.exists(BACKUP_DIR) and os.listdir(BACKUP_DIR):
            try:
                if os.path.exists(DATA_DIR):
                    shutil.rmtree(DATA_DIR)
                shutil.copytree(BACKUP_DIR, DATA_DIR)
                st.sidebar.error(f"Falló la actualización ({e}). Se restauró automáticamente el mapa anterior.")
                return
            except Exception as rb_err:
                st.sidebar.error(f"Falla crítica: no se pudo actualizar ni restaurar backup: {rb_err}")
                return
        st.sidebar.error(f"Falló la descarga o actualización de datos: {e}")


# ==============================================================================
# 2. TRANSFORMACIONES DE COORDENADAS (ULTRA ROBUSTO)
# ==============================================================================
def decimal_a_gms(lat, lon):
    """
    Convierte coordenadas en grados decimales (DD) a formato Grados, Minutos y Segundos (GMS).
    Ejemplo: (-38.9516, -68.0591) -> 38°57'05.76"S, 68°03'32.76"O
    """
    if lat is None or lon is None:
        return ""
    try:
        if pd.isna(lat) or pd.isna(lon) or np.isnan(lat) or np.isnan(lon):
            return ""

        lat_f = float(lat)
        lon_f = float(lon)

        # Latitud
        lat_dir = "S" if lat_f < 0 else "N"
        abs_lat = abs(lat_f)
        lat_deg = int(abs_lat)
        lat_min_float = (abs_lat - lat_deg) * 60.0
        lat_min = int(lat_min_float)
        lat_sec = (lat_min_float - lat_min) * 60.0
        lat_gms = f"{lat_deg:02d}°{lat_min:02d}'{lat_sec:05.2f}\"{lat_dir}"

        # Longitud
        lon_dir = "O" if lon_f < 0 else "E"
        abs_lon = abs(lon_f)
        lon_deg = int(abs_lon)
        lon_min_float = (abs_lon - lon_deg) * 60.0
        lon_min = int(lon_min_float)
        lon_sec = (lon_min_float - lon_min) * 60.0
        lon_gms = f"{lon_deg:02d}°{lon_min:02d}'{lon_sec:05.2f}\"{lon_dir}"

        return f"{lat_gms}, {lon_gms}"
    except Exception:
        return ""


def _validar_y_ajustar_lat_lon(lat, lon):
    """
    Verifica que las coordenadas sean válidas y corrige inversión accidental (Lon, Lat).
    En Argentina / Cuenca Neuquina, Latitud ~ [-30, -56] y Longitud ~ [-56, -76].
    """
    if lat is None or lon is None:
        return None, None
    try:
        lat = float(lat)
        lon = float(lon)
        if abs(lat) > 90 and abs(lon) <= 90:
            lat, lon = lon, lat
        elif abs(lat) > 56 and abs(lon) <= 56:
            lat, lon = lon, lat
        if -90 <= lat <= 90 and -180 <= lon <= 180:
            return lat, lon
    except Exception:
        pass
    return None, None


def _parse_dms_component(deg_s, min_s, sec_s, dir_s):
    val = float(deg_s) + float(min_s) / 60.0 + float(str(sec_s).replace(",", ".")) / 3600.0
    d = (dir_s or "").upper()
    if d in ("S", "W", "O") or str(deg_s).strip().startswith("-"):
        val = -abs(val)
    return val


def extraer_coordenadas(texto):
    """
    Parser ultra-robusto de coordenadas para cualquier formato de link de Google Maps
    (corto maps.app.goo.gl, largo con pin !3d!4d, search query, protobuf !1d!2d, @viewport),
    GMS (Grados, Minutos, Segundos en cualquier orden) o Grados Decimales.
    """
    if not texto or not isinstance(texto, str):
        return None, None

    texto_original = texto.strip()
    url_candidate = texto_original

    # 1. Si el usuario pegó texto compartido desde el celular ("Ubicación X https://maps.app.goo.gl/...")
    m_http = re.search(r"(https?://\S+)", texto_original)
    if m_http:
        url_candidate = m_http.group(1).strip()

    # 2. Resolver links cortos de Google Maps siguiendo redirecciones con User-Agent de navegador
    if any(k in url_candidate.lower() for k in ("maps.app.goo.gl", "goo.gl/maps", "g.co/maps", "maps.google.")):
        try:
            headers = {
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
                )
            }
            r = requests.get(url_candidate, allow_redirects=True, timeout=8, headers=headers)
            resolved_url = url_unquote(r.url)
            # Si Google devuelve una página intermedia con el link real en el HTML, extraerlo
            if "google.com/maps" not in resolved_url and r.text:
                m_body_url = re.search(r"https?://(?:www\.)?google\.[a-z.]+/maps[^\s\"'<>]+", r.text)
                if m_body_url:
                    resolved_url = url_unquote(m_body_url.group(0))
            url_candidate = resolved_url
        except Exception:
            url_candidate = url_unquote(url_candidate)
    else:
        url_candidate = url_unquote(url_candidate)

    # 3.Si es una URL de Maps, priorizar SIEMPRE la coordenada exacta del PIN (!3d = Lat, !4d = Lon)
    # sobre la cámara (@lat,lon), ya que el panel lateral de Google Maps desplaza el @centro ~1.7 km.
    matches_pin_3d4d = re.findall(r"!3d(-?\d{1,2}\.\d+)!4d(-?\d{1,3}\.\d+)", url_candidate)
    if matches_pin_3d4d:
        lat_str, lon_str = matches_pin_3d4d[-1]
        return _validar_y_ajustar_lat_lon(float(lat_str), float(lon_str))

    # 4. Parámetros explícitos de búsqueda/ubicación en URL (?q=, ?query=, ?ll=, /maps/search/, /maps/place/)
    match_query_coords = re.search(
        r"(?:[?&](?:q|query|ll|center|daddr|saddr|destination|origin)=|/maps/(?:search|place|dir)/)"
        r"[^0-9-]*(-?\d{1,3}\.\d+)\s*(?:,|%2C|\+|\s)+\s*([-+]?\d{1,3}\.\d+)",
        url_candidate,
        re.IGNORECASE,
    )
    if match_query_coords:
        lat, lon = float(match_query_coords.group(1)), float(match_query_coords.group(2))
        return _validar_y_ajustar_lat_lon(lat, lon)

    # 5. Protobuf invertido en links de rutas/embed (!1d = Longitud, !2d = Latitud)
    matches_1d2d = re.findall(r"!1d(-?\d{1,3}\.\d+)!2d(-?\d{1,2}\.\d+)", url_candidate)
    if matches_1d2d:
        lon_str, lat_str = matches_1d2d[-1]
        return _validar_y_ajustar_lat_lon(float(lat_str), float(lon_str))

    # 6. Normalizar comillas para buscar GMS (dentro de la URL resuelta o en el texto plano)
    for fuente in (url_candidate, texto_original):
        t = (
            fuente.replace("”", '"')
            .replace("“", '"')
            .replace("’", "'")
            .replace("‘", "'")
            .replace("″", '"')
            .replace("′", "'")
            .replace("´", "'")
            .replace("+", " ")
        )

        # GMS con letra cardinal al final (ej: 38°12'05.6"S 68°36'07.7"O o invertido E/W primero)
        dms_tokens = re.findall(
            r"(\d{1,3})\s*[°º]\s*(\d{1,2})\s*['′]\s*(\d{1,2}(?:[\.,]\d+)?)\s*[\"″]?\s*([NSnsEWOewo])",
            t,
        )
        if len(dms_tokens) >= 2:
            c1 = _parse_dms_component(*dms_tokens[0])
            d1 = dms_tokens[0][3].upper()
            c2 = _parse_dms_component(*dms_tokens[1])
            d2 = dms_tokens[1][3].upper()
            if d1 in ("E", "W", "O") and d2 in ("N", "S"):
                return _validar_y_ajustar_lat_lon(c2, c1)
            return _validar_y_ajustar_lat_lon(c1, c2)

        # GMS con letra cardinal al principio (ej: S 38°12'05.6", W 68°36'07.7")
        dms_tokens_inv = re.findall(
            r"([NSnsEWOewo])\s*(\d{1,3})\s*[°º]\s*(\d{1,2})\s*['′]\s*(\d{1,2}(?:[\.,]\d+)?)\s*[\"″]?",
            t,
        )
        if len(dms_tokens_inv) >= 2:
            d1, deg1, min1, sec1 = dms_tokens_inv[0]
            d2, deg2, min2, sec2 = dms_tokens_inv[1]
            c1 = _parse_dms_component(deg1, min1, sec1, d1)
            c2 = _parse_dms_component(deg2, min2, sec2, d2)
            if d1.upper() in ("E", "W", "O") and d2.upper() in ("N", "S"):
                return _validar_y_ajustar_lat_lon(c2, c1)
            return _validar_y_ajustar_lat_lon(c1, c2)

    # 7. Fallback en URL: centro de cámara @lat,lon (solo cuando el link no trae pin !3d!4d ni DMS)
    match_at = re.search(r"@(-?\d{1,2}\.\d+),(-?\d{1,3}\.\d+)", url_candidate)
    if match_at:
        lat, lon = float(match_at.group(1)), float(match_at.group(2))
        return _validar_y_ajustar_lat_lon(lat, lon)

    # 8. Coordenadas decimales directas en texto (ej: "-38.201548, -68.602144" o "-38,201548 -68,602144")
    t_clean = re.sub(r"https?://\S+", " ", texto_original)
    # Si se usa coma como separador decimal (ej: -38,201548; -68,602144), convertir a punto
    t_dec = re.sub(r"(-?\d{1,3}),(\d{3,})", r"\1.\2", t_clean)
    floats = re.findall(r"[-+]?\d{1,3}\.\d+", t_dec)
    if len(floats) >= 2:
        lat, lon = float(floats[0]), float(floats[1])
        return _validar_y_ajustar_lat_lon(lat, lon)

    return None, None


# ==============================================================================
# 3. CARGA Y PROCESAMIENTO DE GEODATOS (ULTRA OPTIMIZADO)
# ==============================================================================
@st.cache_data
def cargar_datos():
    ruta_archivo = "data/areas_hidrocarburiferas.shp"
    gdf = gpd.read_file(ruta_archivo)
    gdf = gdf.to_crs(epsg=4326)
    gdf["provincia"] = "Neuquén"

    # Integrar áreas nacionales de la Cuenca Neuquina fuera de Neuquén (Río Negro, La Pampa, Mendoza)
    if os.path.exists(FILE_AREAS_NACION_CUENCA):
        try:
            gdf_nac = gpd.read_file(FILE_AREAS_NACION_CUENCA)
            if gdf_nac.crs and gdf_nac.crs.to_epsg() != 4326:
                gdf_nac = gdf_nac.to_crs(epsg=4326)
            if not gdf_nac.empty:
                for req_c in (COL_NOMBRE, COL_OPERADORA, "provincia"):
                    if req_c not in gdf_nac.columns:
                        gdf_nac[req_c] = ""
                gdf = pd.concat([gdf, gdf_nac[[COL_NOMBRE, COL_OPERADORA, "provincia", "geometry"]]], ignore_index=True)
                gdf = gpd.GeoDataFrame(gdf, geometry="geometry", crs="EPSG:4326")
        except Exception:
            pass

    def _ensure_polygonal_geom(geom):
        if geom is None or geom.is_empty:
            return None
        gtype = getattr(geom, "geom_type", "")
        if gtype in ("Polygon", "MultiPolygon"):
            return geom
        if gtype == "GeometryCollection":
            polys = []
            for sub in getattr(geom, "geoms", []):
                if sub.geom_type == "Polygon" and not sub.is_empty:
                    polys.append(sub)
                elif sub.geom_type == "MultiPolygon" and not sub.is_empty:
                    polys.extend([p for p in sub.geoms if not p.is_empty])
            if not polys:
                return None
            if len(polys) == 1:
                return polys[0]
            from shapely.geometry import MultiPolygon
            return MultiPolygon(polys)
        return None

    gdf = gdf[gdf.geometry.notnull() & ~gdf.geometry.is_empty].copy()
    try:
        gdf["geometry"] = gdf["geometry"].make_valid()
    except Exception:
        pass
    gdf["geometry"] = gdf["geometry"].apply(_ensure_polygonal_geom)
    gdf = gdf[gdf.geometry.notnull() & ~gdf.geometry.is_empty].copy()

    for col in gdf.columns:
        if pd.api.types.is_datetime64_any_dtype(gdf[col]):
            gdf[col] = gdf[col].astype(str)

    try:
        centroids_4326 = gdf.to_crs(epsg=3857).geometry.centroid.to_crs(epsg=4326)
        gdf["lat_centro"] = centroids_4326.y
        gdf["lon_centro"] = centroids_4326.x
    except Exception:
        centroids = gdf.geometry.centroid
        gdf["lat_centro"] = centroids.y
        gdf["lon_centro"] = centroids.x

    lookup_areas = {}
    for _, row in gdf.iterrows():
        nombre = str(row[COL_NOMBRE])
        operador = str(row[COL_OPERADORA]) if pd.notna(row[COL_OPERADORA]) else "Sin operadora"
        prov = str(row.get("provincia", "Neuquén")) if pd.notna(row.get("provincia", "Neuquén")) else "Neuquén"
        lat = row["lat_centro"] if pd.notna(row["lat_centro"]) else None
        lon = row["lon_centro"] if pd.notna(row["lon_centro"]) else None
        lookup_areas[nombre] = {
            "operador": operador,
            "provincia": prov,
            "lat": float(lat) if lat is not None else None,
            "lon": float(lon) if lon is not None else None,
            "gms": decimal_a_gms(lat, lon) if (lat is not None and lon is not None) else "",
        }

    gdf_simplificado = gdf.copy()
    try:
        gdf_simplificado["geometry"] = gdf.geometry.simplify(tolerance=0.0005, preserve_topology=True)
        gdf_simplificado["geometry"] = gdf_simplificado["geometry"].apply(_ensure_polygonal_geom)
        gdf_simplificado = gdf_simplificado[gdf_simplificado.geometry.notnull() & ~gdf_simplificado.geometry.is_empty].copy()
    except Exception:
        pass

    minx, miny, maxx, maxy = gdf.total_bounds
    centro_inicial = [float((miny + maxy) / 2.0), float((minx + maxx) / 2.0)]

    return gdf_simplificado, gdf, lookup_areas, centro_inicial


try:
    gdf_simplificado, gdf_completo, lookup_areas, CENTRO_DEFECTO = cargar_datos()
    puntos_fijos = load_all_sullair_bases()
except Exception as e:
    st.error(f"Error al cargar el mapa de áreas. Detalle: {e}")
    st.stop()

# ==============================================================================
# 4. MANEJO DE ESTADOS (SESSION STATE) Y CÁMARA
# ==============================================================================
if "area_elegida" not in st.session_state:
    st.session_state.area_elegida = "TODAS"
if "operadora_elegida" not in st.session_state:
    st.session_state.operadora_elegida = "TODAS"
if "punto_buscado" not in st.session_state:
    st.session_state.punto_buscado = None
if "areas_pintadas" not in st.session_state:
    st.session_state.areas_pintadas = {}
if "ultimo_dibujo_procesado" not in st.session_state:
    st.session_state.ultimo_dibujo_procesado = None
if "ultimas_coordenadas" not in st.session_state:
    st.session_state.ultimas_coordenadas = None
if "ultima_operadora" not in st.session_state:
    st.session_state.ultima_operadora = None
if "ultimo_nombre_area" not in st.session_state:
    st.session_state.ultimo_nombre_area = None
if "map_center" not in st.session_state:
    st.session_state.map_center = CENTRO_DEFECTO
if "map_zoom" not in st.session_state:
    st.session_state.map_zoom = 7
if "map_theme" not in st.session_state:
    st.session_state.map_theme = "Satélite Híbrido (Yacimientos y Rutas HD)"
# Paleta persistente (Supabase REST si está configurado + respaldo JSON local)
_RUTA_PALETA_LOCAL = os.path.join(_PETROMAPS_DIR, "custom_colors.json")


def _supabase_rest_headers():
    try:
        sb_url = str(st.secrets.get("SUPABASE_URL", "")).strip().rstrip("/")
        sb_key = str(st.secrets.get("SUPABASE_KEY", "")).strip()
        if sb_url and sb_key:
            return sb_url, {
                "apikey": sb_key,
                "Authorization": f"Bearer {sb_key}",
                "Content-Type": "application/json",
            }
    except Exception:
        pass
    return None, None


def _cargar_paleta_personalizada() -> dict:
    sb_url, sb_headers = _supabase_rest_headers()
    if sb_url and sb_headers:
        try:
            r = requests.get(
                f"{sb_url}/rest/v1/petromaps_colores?select=nombre,hex_color&order=id.asc",
                headers=sb_headers,
                timeout=4,
            )
            if r.status_code == 200:
                rows = r.json()
                if isinstance(rows, list):
                    return {
                        str(row["nombre"]): str(row["hex_color"]).upper()
                        for row in rows
                        if row.get("nombre") and row.get("hex_color")
                    }
        except Exception:
            pass

    if os.path.exists(_RUTA_PALETA_LOCAL):
        try:
            with open(_RUTA_PALETA_LOCAL, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    return {str(k): str(v).upper() for k, v in data.items()}
        except Exception:
            pass
    return {}


def _guardar_paleta_personalizada(paleta: dict, nuevo_nombre: str = "", nuevo_hex: str = "") -> str:
    # 1. Intentar persistir en Supabase si está configurado en Secrets
    sb_url, sb_headers = _supabase_rest_headers()
    if sb_url and sb_headers and nuevo_nombre and nuevo_hex:
        try:
            headers_upsert = dict(sb_headers)
            headers_upsert["Prefer"] = "resolution=merge-duplicates,return=minimal"
            resp = requests.post(
                f"{sb_url}/rest/v1/petromaps_colores",
                headers=headers_upsert,
                json={"nombre": nuevo_nombre, "hex_color": nuevo_hex.upper()},
                timeout=5,
            )
            if resp.status_code in (200, 201, 204):
                return "supabase"
        except Exception:
            pass

    # 2. Respaldo en archivo JSON local
    try:
        with open(_RUTA_PALETA_LOCAL, "w", encoding="utf-8") as f:
            json.dump(paleta, f, indent=2, ensure_ascii=False)
        return "local"
    except Exception:
        return "session"


if "color_activo_hex" not in st.session_state:
    st.session_state.color_activo_hex = "#2B5B84"
if "preset_color_pincel" not in st.session_state:
    st.session_state.preset_color_pincel = "Azul Petróleo (#2B5B84)"
if "paleta_personalizada" not in st.session_state:
    st.session_state.paleta_personalizada = _cargar_paleta_personalizada()
if "_pending_preset_color" not in st.session_state:
    st.session_state._pending_preset_color = None
if "_pending_area_elegida" not in st.session_state:
    st.session_state._pending_area_elegida = None
if "_pending_operadora_elegida" not in st.session_state:
    st.session_state._pending_operadora_elegida = None
if "_cp_nonce" not in st.session_state:
    st.session_state._cp_nonce = 0
if "modo_clic_mapa" not in st.session_state:
    st.session_state.modo_clic_mapa = "🖌️ Pintar / Recolorear"
if "busqueda_estado" not in st.session_state:
    st.session_state.busqueda_estado = None
if "_pending_search_run" not in st.session_state:
    st.session_state._pending_search_run = False
if "_skip_viewport_sync" not in st.session_state:
    st.session_state._skip_viewport_sync = False
if "_sync_multiselect_nonce" not in st.session_state:
    st.session_state._sync_multiselect_nonce = 0
if "ultimo_toast" not in st.session_state:
    st.session_state.ultimo_toast = None

# ==============================================================================
# 5. INTERCEPCIÓN DE CLICS EN EL MAPA (SOLO CONSULTA, SIN RERUNS POR PAN/ZOOM)
# ==============================================================================
estado_previo_mapa = st.session_state.get("mapa_folium")

if estado_previo_mapa and estado_previo_mapa.get("last_active_drawing"):
    dibujo_activo = estado_previo_mapa["last_active_drawing"]
    props = dibujo_activo.get("properties", {})
    nombre_clic = str(props.get(COL_NOMBRE, ""))
    lc = estado_previo_mapa.get("last_clicked") or {}
    lc_lat = f"{float(lc['lat']):.6f}" if isinstance(lc, dict) and lc.get("lat") is not None else ""
    lc_lng = f"{float(lc['lng']):.6f}" if isinstance(lc, dict) and lc.get("lng") is not None else ""

    firma_clic = f"{nombre_clic}|{dibujo_activo.get('id', '')}|{lc_lat}|{lc_lng}"

    if firma_clic != st.session_state.ultimo_dibujo_procesado:
        st.session_state.ultimo_dibujo_procesado = firma_clic

        meta = lookup_areas.get(nombre_clic)
        if meta:
            operador_clic = meta["operador"]
            lat_clic, lon_clic = meta["lat"], meta["lon"]
        else:
            try:
                geom = shape(dibujo_activo.get("geometry", {}))
                c = geom.centroid
                lat_clic, lon_clic = float(c.y), float(c.x)
            except Exception:
                lat_clic, lon_clic = None, None
            operador_clic = str(props.get(COL_OPERADORA, "Sin operadora"))

        if lat_clic is not None and lon_clic is not None:
            st.session_state.ultimas_coordenadas = (lat_clic, lon_clic)
            st.session_state.ultima_operadora = operador_clic
            st.session_state.ultimo_nombre_area = nombre_clic

        if nombre_clic:
            st.session_state.ultimo_toast = f"ℹ️ Área consultada: {nombre_clic} ({operador_clic})"


# ==============================================================================
# 6. MANEJADORES DE FILTROS, PALETA Y BÚSQUEDA
# ==============================================================================
def _todas_las_paletas() -> dict:
    combinada = dict(PALETA_PROFESIONAL)
    combinada.update(st.session_state.get("paleta_personalizada", {}))
    return combinada


def on_preset_color_change():
    seleccion = st.session_state.get("preset_color_pincel")
    paletas = _todas_las_paletas()
    if seleccion in paletas:
        st.session_state.color_activo_hex = paletas[seleccion]
        st.session_state._cp_nonce = st.session_state.get("_cp_nonce", 0) + 1


def on_custom_color_change():
    cp_key = f"color_picker_pincel_{st.session_state.get('_cp_nonce', 0)}"
    nuevo_hex = st.session_state.get(cp_key)
    if nuevo_hex:
        st.session_state.color_activo_hex = nuevo_hex


def on_area_change():
    st.session_state.operadora_elegida = "TODAS"
    st.session_state._skip_viewport_sync = True
    area_sel = st.session_state.area_elegida
    if area_sel != "TODAS" and area_sel in lookup_areas:
        info = lookup_areas[area_sel]
        if info["lat"] is not None and info["lon"] is not None:
            st.session_state.map_center = [info["lat"], info["lon"]]
            st.session_state.map_zoom = 10
            st.session_state.ultimas_coordenadas = (info["lat"], info["lon"])
        st.session_state.ultima_operadora = info["operador"]
        st.session_state.ultimo_nombre_area = area_sel


def on_operadora_change():
    st.session_state.area_elegida = "TODAS"


def programar_busqueda():
    st.session_state._pending_search_run = True


def procesar_busqueda():
    texto = (st.session_state.get("input_coords", "") or "").strip()
    if not texto:
        st.session_state.punto_buscado = None
        st.session_state.busqueda_estado = None
        return

    lat, lon = extraer_coordenadas(texto)

    if lat is not None and lon is not None:
        st.session_state._skip_viewport_sync = True
        st.session_state.punto_buscado = [lat, lon]
        st.session_state.ultimas_coordenadas = (lat, lon)
        st.session_state.map_center = [lat, lon]
        st.session_state.map_zoom = 14
        gms_res = decimal_a_gms(lat, lon)

        punto = Point(lon, lat)
        area_encontrada = gdf_completo[gdf_completo.geometry.contains(punto)]

        if not area_encontrada.empty:
            nombre = str(area_encontrada.iloc[0][COL_NOMBRE])
            operador = str(area_encontrada.iloc[0][COL_OPERADORA])
            st.session_state._pending_area_elegida = nombre
            st.session_state._pending_operadora_elegida = "TODAS"
            st.session_state.ultima_operadora = operador
            st.session_state.ultimo_nombre_area = nombre
            st.session_state.busqueda_estado = (
                "ok",
                f"✅ Ubicación cargada en {nombre} ({operador}) · {gms_res}",
            )
            track_sullapps_event(
                "petromaps",
                (st.session_state.get("_sullapps_sso_payload") or {}).get("username", ""),
                "coord_search",
                event_label=nombre,
                meta={"operadora": operador, "source": "google_maps_link" if "http" in texto.lower() else "coords"},
            )
        else:
            st.session_state.ultima_operadora = None
            st.session_state.ultimo_nombre_area = None
            st.session_state.busqueda_estado = (
                "ok",
                f"✅ Coordenadas cargadas: {gms_res} (fuera de áreas catastradas)",
            )
            track_sullapps_event(
                "petromaps",
                (st.session_state.get("_sullapps_sso_payload") or {}).get("username", ""),
                "coord_search",
                event_label=gms_res,
                meta={"operadora": "", "source": "google_maps_link" if "http" in texto.lower() else "coords"},
            )
    else:
        st.session_state.punto_buscado = None
        st.session_state.busqueda_estado = (
            "error",
            "❌ No se pudieron interpretar coordenadas o el enlace de Maps. Pegá un link válido o coordenadas GMS/decimales.",
        )


# ==============================================================================
# 7. EXPORTACIÓN DE MAPA A IMAGEN (PNG HD), REPORTE (PDF) Y VISTA IMPRIMIBLE
# ==============================================================================
def obtener_filas_exportacion(auto_area_colors: dict[str, str] | None = None) -> list[dict]:
    """
    Construye la lista normalizada de áreas/coordenadas seleccionadas para el cuadro
    del PDF, la vista previa imprimible y el CSV/Excel.
    """
    filas = []
    vistas = set()

    if auto_area_colors:
        for nombre, color_hex in auto_area_colors.items():
            if nombre in vistas:
                continue
            vistas.add(nombre)
            info_a = lookup_areas.get(nombre, {})
            filas.append(
                {
                    "color": color_hex,
                    "area": nombre,
                    "operadora": info_a.get("operador", "Sin operadora"),
                    "provincia": info_a.get("provincia", "Neuquén"),
                    "gms": info_a.get("gms", ""),
                    "lat": info_a.get("lat"),
                    "lon": info_a.get("lon"),
                }
            )

    if st.session_state.ultimas_coordenadas and not filas:
        lat_u, lon_u = st.session_state.ultimas_coordenadas
        filas.append(
            {
                "color": "#006837",
                "area": st.session_state.ultimo_nombre_area or "Coordenada Seleccionada",
                "operadora": st.session_state.ultima_operadora or "Sullair Argentina",
                "provincia": "Cuenca Neuquina",
                "gms": decimal_a_gms(lat_u, lon_u),
                "lat": lat_u,
                "lon": lon_u,
            }
        )

    return filas


def generar_imagen_mapa_png(
    gdf: gpd.GeoDataFrame,
    auto_area_colors: dict[str, str],
    auto_legend: list[tuple[str, str]],
    puntos_fijos_list: list,
    punto_buscado: list | None,
    es_modo_oscuro: bool = False,
    encuadre: str = "Cuenca completa",
    filter_provincias: list[str] | None = None,
    dbsf_vehicles_export: list | None = None,
) -> bytes:
    """
    Renderiza el mapa estático en alta resolución (PNG) con colores base suaves por provincia,
    selecciones destacadas automáticamente, bases Sullair de la cuenca y leyenda de referencias.
    """
    bg_fig = "#0F172A" if es_modo_oscuro else "#F8FAFC"
    bg_ax = "#1E293B" if es_modo_oscuro else "#EEF2F6"
    text_main = "#F8FAFC" if es_modo_oscuro else "#0F172A"
    base_edge = "#64748B" if es_modo_oscuro else "#94A3B8"

    gdf_plot = gdf
    if filter_provincias and "provincia" in gdf.columns:
        sub_prov = gdf[gdf["provincia"].isin(filter_provincias)]
        if not sub_prov.empty:
            gdf_plot = sub_prov

    fig, ax = plt.subplots(figsize=(12, 8.0), dpi=200)
    fig.patch.set_facecolor(bg_fig)
    ax.set_facecolor(bg_ax)

    # 1. Capa base diferenciada suavemente por provincia
    if "provincia" in gdf_plot.columns:
        for prov_name, grp in gdf_plot.groupby("provincia"):
            p_style = PROVINCE_BASE_COLORS.get(str(prov_name), PROVINCE_BASE_COLORS["Neuquén"])
            grp.plot(
                ax=ax,
                color=p_style["fill"],
                edgecolor=p_style["border"],
                linewidth=0.55,
                alpha=0.55 if not es_modo_oscuro else 0.35,
            )
    else:
        gdf_plot.plot(
            ax=ax,
            color="#334155" if es_modo_oscuro else "#DCE4EC",
            edgecolor=base_edge,
            linewidth=0.55,
            alpha=0.65,
        )

    # 2. Áreas seleccionadas con color automático de alto contraste
    gdf_foco_list = []
    for nombre_area, color_hex in (auto_area_colors or {}).items():
        sub_p = gdf_plot[gdf_plot[COL_NOMBRE].astype(str) == nombre_area]
        if not sub_p.empty:
            sub_p.plot(
                ax=ax,
                color=color_hex,
                edgecolor="#FFFFFF" if es_modo_oscuro else "#0F172A",
                linewidth=1.45,
                alpha=0.80,
            )
            gdf_foco_list.append(sub_p)
            if len(auto_area_colors) <= 22:
                for _, r_p in sub_p.iterrows():
                    lat_c = r_p.get("lat_centro")
                    lon_c = r_p.get("lon_centro")
                    if pd.notna(lat_c) and pd.notna(lon_c):
                        ax.annotate(
                            str(nombre_area),
                            xy=(float(lon_c), float(lat_c)),
                            xytext=(0, 2),
                            textcoords="offset points",
                            ha="center",
                            va="center",
                            fontsize=7.2,
                            fontweight="bold",
                            color="#FFFFFF" if es_modo_oscuro else "#0F172A",
                            bbox=dict(
                                boxstyle="round,pad=0.20",
                                fc=color_hex if es_modo_oscuro else "#FFFFFF",
                                ec=color_hex,
                                alpha=0.88,
                                lw=0.9,
                            ),
                            zorder=6,
                        )

    # 3. Encuadre (Cuenca completa o Ajustar a selección)
    if encuadre == "Ajustar a selección" and gdf_foco_list:
        gdf_concat = pd.concat(gdf_foco_list, ignore_index=True)
        minx, miny, maxx, maxy = gdf_concat.total_bounds
        dx = max((maxx - minx) * 0.35, 0.20)
        dy = max((maxy - miny) * 0.35, 0.20)
    else:
        minx, miny, maxx, maxy = gdf_plot.total_bounds
        dx = (maxx - minx) * 0.05
        dy = (maxy - miny) * 0.05

    xlim_min, xlim_max = minx - dx, maxx + dx
    ylim_min, ylim_max = miny - dy, maxy + dy
    ax.set_xlim(xlim_min, xlim_max)
    ax.set_ylim(ylim_min, ylim_max)

    # 4. Bases Sullair visibles dentro del encuadre (evita desarmar el encuadre con bases de otras provincias)
    for pf in puntos_fijos_list:
        p_lon = float(pf["lon"])
        p_lat = float(pf["lat"])
        if xlim_min <= p_lon <= xlim_max and ylim_min <= p_lat <= ylim_max:
            ax.scatter(
                p_lon,
                p_lat,
                color="#006837",
                edgecolors="#FFFFFF",
                s=75,
                marker="^",
                zorder=7,
            )
            ax.annotate(
                pf["nombre"],
                xy=(p_lon, p_lat),
                xytext=(5, 4),
                textcoords="offset points",
                fontsize=7.5,
                fontweight="bold",
                color="#065F46" if not es_modo_oscuro else "#6EE7B7",
                bbox=dict(
                    boxstyle="round,pad=0.18",
                    fc="#ECFDF5" if not es_modo_oscuro else "#064E3B",
                    ec="#006837",
                    alpha=0.88,
                    lw=0.7,
                ),
                zorder=8,
            )

    # 5. Punto buscado activo
    if punto_buscado and len(punto_buscado) == 2:
        ax.scatter(
            punto_buscado[1],
            punto_buscado[0],
            color="#DC2626",
            edgecolors="#FFFFFF",
            s=90,
            marker="o",
            zorder=9,
        )

    # 5B. Flota Sullair en Vivo (solo cuando el usuario tilda explícitamente uso interno en exportación)
    if dbsf_vehicles_export:
        for dv in dbsf_vehicles_export:
            d_lon, d_lat = float(dv["lon"]), float(dv["lat"])
            if xlim_min <= d_lon <= xlim_max and ylim_min <= d_lat <= ylim_max:
                d_col = "#DC2626" if (dv.get("days_to_service") is not None and dv.get("days_to_service") <= 5) else ("#EA580C" if dv.get("service_alert") else ("#007A33" if dv.get("is_rented") else "#64748B"))
                ax.scatter(d_lon, d_lat, color=d_col, edgecolors="#FFFFFF", s=55, marker="s", zorder=8)
                if len(dbsf_vehicles_export) <= 25:
                    ax.annotate(
                        str(dv.get("local_id") or ""),
                        xy=(d_lon, d_lat),
                        xytext=(4, 3),
                        textcoords="offset points",
                        fontsize=6.5,
                        fontweight="bold",
                        color="#FFFFFF" if es_modo_oscuro else "#064E3B",
                        zorder=9,
                    )

    ax.set_title(
        "SULLAIR ARGENTINA — PetroMaps GIS | Cuenca Neuquina",
        fontsize=12.5,
        fontweight="bold",
        color=text_main,
        pad=12,
    )
    ax.set_xlabel("Longitud (°O)", fontsize=8.5, color=text_main)
    ax.set_ylabel("Latitud (°S)", fontsize=8.5, color=text_main)
    ax.tick_params(colors=text_main, labelsize=8)
    ax.grid(True, linestyle="--", linewidth=0.45, alpha=0.4, color=base_edge)

    patches_leyenda = [mpatches.Patch(color=c_hex, label=lbl[:32]) for lbl, c_hex in (auto_legend or [])[:14]]
    if patches_leyenda:
        leg = ax.legend(
            handles=patches_leyenda,
            title="Referencias",
            loc="lower right",
            fontsize=7.5,
            title_fontsize=8,
            framealpha=0.92,
        )
        leg.get_frame().set_edgecolor("#CBD5E1")

    plt.tight_layout()
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=200, facecolor=fig.get_facecolor())
    plt.close(fig)
    buf.seek(0)
    return buf.getvalue()


def generar_reporte_mapa_pdf(
    png_bytes: bytes,
    filas_detalle: list[dict],
    auto_legend: list[tuple[str, str]] | None = None,
) -> bytes:
    """
    Genera un reporte PDF (A4) con encabezado Sullair Argentina,
    la imagen renderizada del mapa, leyenda y cuadro detallado de coordenadas.
    """
    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=14 * mm,
        rightMargin=14 * mm,
        topMargin=14 * mm,
        bottomMargin=14 * mm,
        title="PetroMaps - Reporte de Áreas y Coordenadas",
    )

    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "SullairTitle",
        parent=styles["Heading1"],
        fontName="Helvetica-Bold",
        fontSize=15,
        leading=18,
        textColor=rl_colors.HexColor("#006837"),
        spaceAfter=2,
    )
    subtitle_style = ParagraphStyle(
        "SullairSub",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=9,
        leading=12,
        textColor=rl_colors.HexColor("#4B5563"),
        spaceAfter=8,
    )
    section_style = ParagraphStyle(
        "SullairSec",
        parent=styles["Heading2"],
        fontName="Helvetica-Bold",
        fontSize=11.5,
        leading=14,
        textColor=rl_colors.HexColor("#1F2937"),
        spaceBefore=8,
        spaceAfter=6,
    )
    cell_style = ParagraphStyle(
        "CellText",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=8.2,
        leading=10.5,
        textColor=rl_colors.HexColor("#1F2937"),
    )
    cell_bold = ParagraphStyle(
        "CellBold",
        parent=cell_style,
        fontName="Helvetica-Bold",
    )

    story = []
    fecha_str = datetime.now().strftime("%d/%m/%Y %H:%M")
    story.append(Paragraph("SULLAIR ARGENTINA S.A. — PetroMaps GIS", title_style))
    story.append(
        Paragraph(
            f"Reporte de Áreas y Coordenadas &nbsp;|&nbsp; Generado: {fecha_str}",
            subtitle_style,
        )
    )

    img_stream = io.BytesIO(png_bytes)
    rl_img = RLImage(img_stream, width=182 * mm, height=121 * mm)
    story.append(rl_img)
    story.append(Spacer(1, 5 * mm))

    if auto_legend:
        leg_items = " &nbsp;·&nbsp; ".join(
            f'<font color="{c_hex}">&#9632;</font> {html.escape(lbl)}'
            for lbl, c_hex in auto_legend[:16]
        )
        story.append(Paragraph(f"<b>Referencias:</b> {leg_items}", subtitle_style))

    story.append(Paragraph(f"Detalle de Áreas y Coordenadas ({len(filas_detalle)})", section_style))

    if filas_detalle:
        headers = ["Color", "Área / Concesión", "Operadora", "Coordenadas (GMS)", "Lat / Lon"]
        table_data = [headers]
        row_styles = [
            ("BACKGROUND", (0, 0), (-1, 0), rl_colors.HexColor("#006837")),
            ("TEXTCOLOR", (0, 0), (-1, 0), rl_colors.white),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, 0), 8.5),
            ("ALIGN", (0, 0), (-1, 0), "LEFT"),
            ("ALIGN", (0, 0), (0, -1), "CENTER"),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("GRID", (0, 0), (-1, -1), 0.5, rl_colors.HexColor("#CBD5E1")),
            ("TOPPADDING", (0, 0), (-1, -1), 5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ("LEFTPADDING", (0, 0), (-1, -1), 6),
            ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ]

        for idx, item in enumerate(filas_detalle, start=1):
            c_hex = item.get("color", "#2B5B84")
            lat_v = item.get("lat")
            lon_v = item.get("lon")
            dec_str = (
                f"{float(lat_v):.5f}, {float(lon_v):.5f}"
                if (lat_v is not None and lon_v is not None and not pd.isna(lat_v) and not pd.isna(lon_v))
                else "-"
            )
            table_data.append(
                [
                    "",
                    Paragraph(html.escape(str(item.get("area", ""))), cell_bold),
                    Paragraph(html.escape(str(item.get("operadora", ""))), cell_style),
                    Paragraph(html.escape(str(item.get("gms", ""))), cell_style),
                    Paragraph(dec_str, cell_style),
                ]
            )
            try:
                row_styles.append(("BACKGROUND", (0, idx), (0, idx), rl_colors.HexColor(c_hex)))
            except Exception:
                row_styles.append(("BACKGROUND", (0, idx), (0, idx), rl_colors.HexColor("#2B5B84")))
            if idx % 2 == 0:
                row_styles.append(("BACKGROUND", (1, idx), (-1, idx), rl_colors.HexColor("#F8FAFC")))

        tbl = Table(
            table_data,
            colWidths=[13 * mm, 46 * mm, 47 * mm, 44 * mm, 32 * mm],
            repeatRows=1,
        )
        tbl.setStyle(TableStyle(row_styles))
        story.append(tbl)
    else:
        story.append(
            Paragraph(
                "Vista general de Cuenca Neuquina sin filtros específicos de operadora o yacimiento.",
                cell_style,
            )
        )

    doc.build(story)
    buf.seek(0)
    return buf.getvalue()


def generar_html_vista_imprimible(
    png_bytes: bytes,
    filas_detalle: list[dict],
    auto_legend: list[tuple[str, str]],
    resumen_texto: str,
) -> str:
    """Genera un HTML limpio y autocontenido listo para abrir en una nueva pestaña e imprimir."""
    png_b64 = base64.b64encode(png_bytes).decode("ascii")
    fecha_str = datetime.now().strftime("%d/%m/%Y %H:%M")

    legend_html = ""
    if auto_legend:
        chips = "".join(
            f'<span style="display:inline-flex;align-items:center;gap:6px;padding:4px 10px;'
            f'border-radius:999px;background:#f8fafc;border:1px solid #cbd5e1;font-size:12px;font-weight:600;">'
            f'<span style="width:11px;height:11px;border-radius:3px;background:{c_hex};display:inline-block;"></span>'
            f'{html.escape(lbl)}</span>'
            for lbl, c_hex in auto_legend
        )
        legend_html = f'<div style="display:flex;flex-wrap:wrap;gap:8px;margin:12px 0;">{chips}</div>'

    rows_html = ""
    for r in filas_detalle:
        lat_v = r.get("lat")
        lon_v = r.get("lon")
        dec_str = (
            f"{float(lat_v):.5f}, {float(lon_v):.5f}"
            if (lat_v is not None and lon_v is not None and not pd.isna(lat_v) and not pd.isna(lon_v))
            else "-"
        )
        rows_html += (
            f"<tr>"
            f'<td style="text-align:center;"><span style="display:inline-block;width:14px;height:14px;border-radius:4px;background:{r.get("color","#2B5B84")};"></span></td>'
            f'<td><b>{html.escape(str(r.get("area","")))}</b></td>'
            f'<td>{html.escape(str(r.get("operadora","")))}</td>'
            f'<td>{html.escape(str(r.get("provincia","")))}</td>'
            f'<td><code>{html.escape(str(r.get("gms","")))}</code></td>'
            f'<td><code>{dec_str}</code></td>'
            f"</tr>"
        )

    table_block = (
        f"""
        <table>
            <thead>
                <tr><th>Color</th><th>Área / Yacimiento</th><th>Operadora</th><th>Provincia</th><th>GMS</th><th>Lat / Lon</th></tr>
            </thead>
            <tbody>{rows_html}</tbody>
        </table>
        """
        if rows_html
        else '<p style="color:#64748b;font-size:13px;">Vista general sin selección puntual de áreas.</p>'
    )

    return f"""<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="utf-8" />
<title>PetroMaps — Reporte de Áreas y Coordenadas</title>
<style>
  body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; margin: 24px; color: #0f172a; background: #ffffff; }}
  .top {{ display:flex; justify-content:space-between; align-items:center; border-bottom:2px solid #006837; padding-bottom:10px; margin-bottom:14px; }}
  .title {{ font-size:20px; font-weight:800; color:#006837; margin:0; }}
  .sub {{ font-size:12.5px; color:#475569; margin-top:3px; }}
  .btn-print {{ background:#006837; color:#fff; border:none; border-radius:8px; padding:9px 16px; font-weight:700; cursor:pointer; font-size:13px; }}
  .map-img {{ width:100%; max-height:72vh; object-fit:contain; border:1px solid #cbd5e1; border-radius:10px; }}
  table {{ width:100%; border-collapse:collapse; margin-top:14px; font-size:12.5px; }}
  th {{ background:#006837; color:#fff; text-align:left; padding:8px 10px; }}
  td {{ border-bottom:1px solid #e2e8f0; padding:7px 10px; }}
  tr:nth-child(even) td {{ background:#f8fafc; }}
  @media print {{ .no-print {{ display:none !important; }} body {{ margin: 8mm; }} }}
</style>
</head>
<body>
  <div class="top">
    <div>
      <h1 class="title">SULLAIR ARGENTINA S.A. — PetroMaps GIS</h1>
      <div class="sub">Reporte de Áreas y Coordenadas · {fecha_str} · {html.escape(resumen_texto)}</div>
    </div>
    <button class="btn-print no-print" onclick="window.print()">🖨️ Imprimir / Guardar PDF</button>
  </div>
  <img class="map-img" src="data:image/png;base64,{png_b64}" alt="Mapa PetroMaps" />
  {legend_html}
  {table_block}
</body>
</html>"""


# ==============================================================================
# 8. SCAFFOLDING PARA RUTAS LOGÍSTICAS (OPENROUTESERVICE)
# ==============================================================================
def calcular_ruta_logistica(origen, destino, api_key=None, perfil="driving-hgv"):
    if not api_key or not origen or not destino:
        return None
    return None


def agregar_capa_ruta_logistica(mapa_folium, puntos_ruta, nombre="Ruta Logística", color="#FF5722", peso=5):
    if puntos_ruta and len(puntos_ruta) >= 2:
        folium.PolyLine(
            locations=puntos_ruta,
            color=color,
            weight=peso,
            opacity=0.85,
            tooltip=nombre,
            dash_array="6, 8",
        ).add_to(mapa_folium)


# ==============================================================================
# 9. BARRA LATERAL (FILTROS ESTILO POWER BI, CAPAS Y ACCESOS RÁPIDOS)
# ==============================================================================
@st.cache_data(ttl=1800, show_spinner=False)
def _auto_sync_hp_startup(_nonce: int = 0) -> dict:
    migrate_and_classify_fixed_facilities()
    sanitize_all_stored_facilities()
    return sync_hp_kml_to_store(gdf=gdf_completo, col_nombre=COL_NOMBRE, col_operadora=COL_OPERADORA)


_hp_startup_meta = _auto_sync_hp_startup(st.session_state.get("_hp_sync_nonce", 0))
equipment_all = load_equipment()
fixed_facilities_all = load_fixed_facilities()
alerts_live = compute_staleness_alerts(equipment_all)

# Mapa normalizado Área -> Provincia para sincronizar filtros provinciales en flota y plantas
area_provincia_map = {
    str(row[COL_NOMBRE]).strip().upper(): str(row.get("provincia", "Neuquén")).strip()
    for _, row in gdf_completo.iterrows()
    if pd.notna(row.get(COL_NOMBRE))
}
provincias_disponibles = sorted(
    {str(p).strip() for p in gdf_completo.get("provincia", pd.Series(["Neuquén"])).dropna().tolist() if str(p).strip()}
)

if "pm_fixed_subtypes_sel" not in st.session_state:
    st.session_state["pm_fixed_subtypes_sel"] = list(FIXED_FACILITY_TYPES)

with st.sidebar:
    c_logo1, c_logo2 = st.columns([1.2, 1])
    with c_logo1:
        if os.path.exists(_SULLAIR_LOGO_PATH):
            st.image(_SULLAIR_LOGO_PATH, use_container_width=True)
    with c_logo2:
        if os.path.exists(_PETROMAPS_LOGO_PATH):
            st.image(_PETROMAPS_LOGO_PATH, width=72)

    st.divider()

    # --- 1. BÚSQUEDA DE LINK O COORDENADAS (PROTAGÓNICO) ---
    def _limpiar_busqueda_coords():
        st.session_state["input_coords"] = ""
        st.session_state["punto_buscado"] = None
        st.session_state["busqueda_estado"] = None
        st.session_state["ultimas_coordenadas"] = None
        st.session_state["ultima_operadora"] = None
        st.session_state["ultimo_nombre_area"] = None

    st.markdown("### 📍 Buscar Link o Coordenadas")
    st.text_input(
        "Link de Maps, GMS o Decimales:",
        key="input_coords",
        on_change=programar_busqueda,
        placeholder="Link de Google Maps, GMS o Decimal",
        label_visibility="collapsed",
    )
    c_go, c_clr = st.columns(2)
    with c_go:
        if st.button("🔍 Buscar", type="primary", use_container_width=True, key="btn_buscar_coords"):
            programar_busqueda()
    with c_clr:
        st.button(
            "✕ Limpiar",
            use_container_width=True,
            key="btn_limpiar_coords",
            on_click=_limpiar_busqueda_coords,
            help="Limpiar solo la coordenada buscada",
        )

    search_status_slot = st.empty()
    if st.session_state.pop("_pending_search_run", False):
        search_status_slot.markdown(
            '<div class="pm-search-status pm-search-loading">⏳ Procesando enlace y buscando coordenadas...</div>',
            unsafe_allow_html=True,
        )
        procesar_busqueda()
        st.rerun()

    estado_busq = st.session_state.get("busqueda_estado")
    if isinstance(estado_busq, tuple) and len(estado_busq) == 2:
        tipo_b, msg_b = estado_busq
        css_cls = "pm-search-ok" if tipo_b == "ok" else "pm-search-err"
        search_status_slot.markdown(
            f'<div class="pm-search-status {css_cls}">{html.escape(msg_b)}</div>',
            unsafe_allow_html=True,
        )

    st.divider()

    # --- 2. SEGMENTADORES Y CAPAS (ESTILO POWER BI) ---
    st.markdown("### 🧭 Filtros y Capas")

    flt_provincias = st.multiselect(
        "Región / Provincia:",
        options=provincias_disponibles,
        default=[],
        placeholder="Todas (Cuenca Neuquina)",
        key="flt_provincias",
    )

    # Acotar polígonos según provincia para poblar operadoras y yacimientos en cascada
    gdf_scope_prov = (
        gdf_completo[gdf_completo["provincia"].isin(flt_provincias)]
        if flt_provincias and "provincia" in gdf_completo.columns
        else gdf_completo
    )

    # Pre-chequeo de dbSmartFleet (si está activo) para incluir sus clientes normalizados en el selector maestro
    dbsf_enabled = is_dbsmartfleet_enabled()
    _dbsf_live_prefetched = None
    dbsf_vehicles_all = []
    if dbsf_enabled and bool(st.session_state.get("tog_dbsf_live", False)):
        _dbsf_live_prefetched = fetch_dbsmartfleet_vehicles(
            gdf=gdf_completo,
            col_nombre=COL_NOMBRE,
            col_operadora=COL_OPERADORA,
            force_refresh=False,
        )
        dbsf_vehicles_all = _dbsf_live_prefetched.get("vehicles") or []

    all_emp_set = set()
    for raw_op in gdf_scope_prov[COL_OPERADORA].dropna().astype(str).tolist():
        cn = normalize_company_name(raw_op)
        if cn:
            all_emp_set.add(cn)
    for e in equipment_all:
        for field_k in ("empresa", "operadora"):
            cn = normalize_company_name(str(e.get(field_k) or ""))
            if cn:
                all_emp_set.add(cn)
    for f in fixed_facilities_all:
        for field_k in ("empresa", "operadora"):
            cn = normalize_company_name(str(f.get(field_k) or ""))
            if cn:
                all_emp_set.add(cn)
    for v_sf in dbsf_vehicles_all:
        cn = str(v_sf.get("client_canonical") or normalize_company_name(str(v_sf.get("client_description") or ""))).strip()
        if cn:
            all_emp_set.add(cn)
    all_emp_opts = sorted(all_emp_set)

    flt_empresas = st.multiselect(
        "Operadora / Empresa:",
        options=all_emp_opts,
        default=[],
        placeholder="Todas las operadoras y empresas",
        key="flt_fleet_empresas",
    )

    # Yacimientos / Áreas acotados dinámicamente por Provincia + Operadora (comparación canónica)
    op_sel_low = {normalize_company_name(x).lower() for x in flt_empresas if x} | {x.strip().lower() for x in flt_empresas if x}
    if op_sel_low:
        gdf_scope_yac = gdf_scope_prov[
            gdf_scope_prov[COL_OPERADORA].astype(str).apply(lambda s: normalize_company_name(s).lower()).isin(op_sel_low)
        ]
    else:
        gdf_scope_yac = gdf_scope_prov

    all_yac_set = set(gdf_scope_yac[COL_NOMBRE].dropna().astype(str).str.strip().tolist())
    for rec_y in list(equipment_all) + list(fixed_facilities_all):
        yac_v = str(rec_y.get("yacimiento") or "").strip()
        if not yac_v:
            continue
        if op_sel_low:
            e_can = normalize_company_name(str(rec_y.get("empresa") or "")).lower()
            o_can = normalize_company_name(str(rec_y.get("operadora") or "")).lower()
            if e_can not in op_sel_low and o_can not in op_sel_low:
                continue
        all_yac_set.add(yac_v)
    all_yac_opts = sorted(x for x in all_yac_set if x and x.lower() not in ("nan", "none"))

    flt_yacimientos = st.multiselect(
        "Yacimiento / Área:",
        options=all_yac_opts,
        default=[],
        placeholder="Todos los yacimientos / áreas",
        key="flt_fleet_yacs",
    )

    # Bloque A: Equipos activos registrados (Móviles — ON por defecto)
    with st.expander("Equipos activos registrados", expanded=True):
        show_mobile_fleet = st.toggle("Mostrar Equipos activos registrados", value=True, key="tog_mobile_fleet")
        flt_familias = st.multiselect(
            "Familias móviles:",
            options=MOBILE_FAMILY_NAMES,
            default=[],
            placeholder="Todas las familias móviles",
            key="flt_fleet_familias",
            disabled=not show_mobile_fleet,
        )
        show_future_new = st.toggle("📌 Próximas Locaciones (NEW)", value=False, key="tog_future_new", disabled=not show_mobile_fleet)
        show_inactive_base = st.toggle("🏠 En Base / Inactivos", value=False, key="tog_show_inactive", disabled=not show_mobile_fleet)

    # Bloque B: Infraestructura Fija (Manual ON por defecto, GIS masivo OFF por defecto)
    with st.expander("Infraestructura Fija", expanded=False):
        show_fixed_manual = st.toggle("🏗️ Cargas Manuales", value=True, key="tog_fixed_manual")
        show_fixed_gis = st.toggle(
            "🛰️ GIS Neuquén y Nación",
            value=False,
            key="tog_fixed_gis",
            help="Apagado por defecto para carga rápida. Se activa automáticamente al filtrar por Operadora o Yacimiento.",
        )
        def _set_subtypes_all():
            st.session_state["pm_fixed_subtypes_sel"] = list(FIXED_FACILITY_TYPES)

        def _set_subtypes_none():
            st.session_state["pm_fixed_subtypes_sel"] = []

        cs1, cs2 = st.columns(2)
        with cs1:
            st.button("Todo", key="btn_sub_all", use_container_width=True, on_click=_set_subtypes_all)
        with cs2:
            st.button("Limpiar", key="btn_sub_none", use_container_width=True, on_click=_set_subtypes_none)
        flt_fixed_subtypes = st.multiselect(
            "Subtipos visibles:",
            options=FIXED_FACILITY_TYPES,
            key="pm_fixed_subtypes_sel",
            placeholder="Ningún subtipo seleccionado",
        )

    # Bloque C: Flota Sullair en Vivo (dbSmartFleet — solo visible si el feature flag en Admin está ON)
    show_dbsf_live = False
    dbsf_only_cuenca = True
    dbsf_commercial_mode = "Solo Alquilados (ALQ / Facturando)"
    dbsf_flt_clients = []
    dbsf_flt_branches = []
    dbsf_flt_models = []
    dbsf_search_id = ""
    if dbsf_enabled:
        with st.expander("🚛 Flota Sullair (dbSmartFleet)", expanded=False):
            show_dbsf_live = st.toggle(
                "Mostrar Flota Sullair en Vivo",
                value=False,
                key="tog_dbsf_live",
                help="Apagado por defecto para carga rápida. Activalo para ver la ubicación GPS de la flota Sullair.",
            )
            if show_dbsf_live:
                _dbsf_res = _dbsf_live_prefetched or fetch_dbsmartfleet_vehicles(
                    gdf=gdf_completo,
                    col_nombre=COL_NOMBRE,
                    col_operadora=COL_OPERADORA,
                    force_refresh=False,
                )
                dbsf_vehicles_all = _dbsf_res.get("vehicles") or []
                if not _dbsf_res.get("ok"):
                    if _dbsf_res.get("used_snapshot"):
                        st.caption("⚠️ Sin conexión directa; mostrando último snapshot cacheado.")
                    else:
                        st.caption("⚠️ Sin datos disponibles de dbSmartFleet en este momento.")

                dbsf_only_cuenca = st.checkbox(
                    "Solo Cuenca Neuquina",
                    value=True,
                    key="chk_dbsf_only_cuenca",
                    help="Filtra estrictamente por coordenadas reales dentro de la Cuenca Neuquina (-40.5 a -36.0 / -71.0 a -67.0).",
                )
                dbsf_commercial_mode = st.radio(
                    "Estado comercial:",
                    options=["Solo Alquilados (ALQ / Facturando)", "Todos"],
                    index=0,
                    key="rad_dbsf_commercial",
                )

                _dbsf_cli_opts = sorted(
                    {
                        str(v.get("client_canonical") or normalize_company_name(str(v.get("client_description") or ""))).strip()
                        for v in dbsf_vehicles_all
                        if v.get("client_description") or v.get("client_canonical")
                    }
                )
                _dbsf_br_opts = sorted(
                    {
                        str(x).strip()
                        for v in dbsf_vehicles_all
                        for x in (v.get("branch_description"), v.get("department_description"))
                        if x
                    }
                )
                _dbsf_mod_opts = sorted(
                    {
                        f"{v.get('brand_description', '')} {v.get('model_name', '')}".strip()
                        for v in dbsf_vehicles_all
                        if v.get("brand_description") or v.get("model_name")
                    }
                )
                dbsf_flt_clients = st.multiselect("Cliente:", options=_dbsf_cli_opts, default=[], placeholder="Todos los clientes", key="flt_dbsf_clients")
                dbsf_flt_branches = st.multiselect("Sucursal / Departamento:", options=_dbsf_br_opts, default=[], placeholder="Todas las sucursales", key="flt_dbsf_branches")
                dbsf_flt_models = st.multiselect("Marca / Modelo:", options=_dbsf_mod_opts, default=[], placeholder="Todos los modelos", key="flt_dbsf_models")

                dbsf_search_id = st.text_input(
                    "Buscar por Interno:",
                    value="",
                    placeholder="Ej. E062122",
                    key="inp_dbsf_local_id",
                ).strip()
                if dbsf_search_id and dbsf_vehicles_all:
                    _match_eq = next(
                        (v for v in dbsf_vehicles_all if dbsf_search_id.lower() in str(v.get("local_id") or "").lower()),
                        None,
                    )
                    if _match_eq and st.button(f"📍 Ir a {_match_eq['local_id']}", key="btn_dbsf_jump", use_container_width=True):
                        st.session_state._skip_viewport_sync = True
                        st.session_state.map_center = [float(_match_eq["lat"]), float(_match_eq["lon"])]
                        st.session_state.map_zoom = 14
                        st.session_state.ultimas_coordenadas = (float(_match_eq["lat"]), float(_match_eq["lon"]))
                        st.session_state.ultima_operadora = _match_eq.get("operadora_detectada") or _match_eq.get("client_description") or "Sullair Argentina"
                        st.session_state.ultimo_nombre_area = f"{_match_eq['local_id']} ({_match_eq.get('yacimiento_detectado') or _match_eq.get('zone_description') or 'GPS'})"
                        st.rerun()

    # Bloque D: Capas de Referencia (Bases Sullair + WMS Neuquén)
    active_wms_layers = []
    with st.expander("Capas de Referencia", expanded=False):
        show_sullair_bases = st.toggle("🏢 Bases Sullair — Cuenca Neuquina", value=True, key="tog_sullair_bases")
        show_sullair_nacional = st.toggle("🇦🇷 Bases Sullair — Resto del País", value=False, key="tog_sullair_nacional")
        st.markdown("---")
        st.caption("Capas WMS Neuquén (en vivo, apagadas por defecto):")
        for wms_cfg in WMS_NEUQUEN_LAYERS:
            if st.toggle(wms_cfg["label"], value=False, key=f"tog_{wms_cfg['key']}"):
                active_wms_layers.append(wms_cfg["layer"])

    # Callback seguro para limpiar filtros (evita StreamlitWidgetAlreadyInstantiatedError)
    def _reset_filtros_sidebar():
        for k_clr in ["flt_provincias", "flt_fleet_empresas", "flt_fleet_yacs", "flt_fleet_familias", "flt_dbsf_clients", "flt_dbsf_branches", "flt_dbsf_models"]:
            st.session_state[k_clr] = []
        st.session_state["pm_fixed_subtypes_sel"] = list(FIXED_FACILITY_TYPES)
        st.session_state["tog_mobile_fleet"] = True
        st.session_state["tog_fixed_manual"] = True
        st.session_state["tog_fixed_gis"] = False
        st.session_state["tog_future_new"] = False
        st.session_state["tog_show_inactive"] = False
        st.session_state["tog_sullair_bases"] = True
        st.session_state["tog_sullair_nacional"] = False
        if "tog_dbsf_live" in st.session_state:
            st.session_state["tog_dbsf_live"] = False
        if "inp_dbsf_local_id" in st.session_state:
            st.session_state["inp_dbsf_local_id"] = ""
        st.session_state.map_center = CENTRO_DEFECTO
        st.session_state.map_zoom = 7
        st.session_state._skip_viewport_sync = True

    st.button(
        "↺ Limpiar filtros",
        key="btn_reset_filters_only",
        use_container_width=True,
        on_click=_reset_filtros_sidebar,
    )

    st.divider()

    # --- 3. MAPA Y ACCESOS RÁPIDOS (COLAPSADO) ---
    with st.expander("⚙️ Mapa y Accesos Rápidos", expanded=False):
        st.markdown("**Tema Visual del Mapa**")
        MAP_THEME_OPTIONS = [
            "Satélite Híbrido (Yacimientos y Rutas HD)",
            "Claro",
            "Oscuro",
            "Terreno",
        ]
        if st.session_state.get("map_theme") not in MAP_THEME_OPTIONS:
            st.session_state.map_theme = "Satélite Híbrido (Yacimientos y Rutas HD)"

        st.radio(
            "Capa base:",
            options=MAP_THEME_OPTIONS,
            key="map_theme",
            label_visibility="collapsed",
        )

        st.markdown("---")
        st.markdown("**Ir rápido a Bases Sullair**")
        for p in puntos_fijos:
            col_b1, col_b2 = st.columns([3.1, 1])
            with col_b1:
                tag_reg = "🟢" if p.get("region") == "Cuenca Neuquina" else "📍"
                st.markdown(f"{tag_reg} **{p['nombre']}**")
            with col_b2:
                if st.button("Ir", key=f"btn_ir_{p['id']}", use_container_width=True):
                    st.session_state._skip_viewport_sync = True
                    st.session_state.map_center = [p["lat"], p["lon"]]
                    st.session_state.map_zoom = 13
                    st.session_state.ultimas_coordenadas = (p["lat"], p["lon"])
                    st.session_state.ultima_operadora = "Sullair Argentina"
                    st.session_state.ultimo_nombre_area = p["nombre"]
                    st.rerun()

    st.divider()
    st.caption("© 2026 - Sullair Argentina S.A.")

    if st.button("Cerrar Sesión", use_container_width=True):
        st.session_state.usuario = None
        st.session_state.nombre_usuario = None
        clear_sullapps_sso()
        st.rerun()

# ==============================================================================
# 10. COLOREADO AUTOMÁTICO DE SELECCIONES Y CONSTRUCCIÓN DEL MAPA FOLIUM
# ==============================================================================
tema_actual = st.session_state.get("map_theme", "Satélite Híbrido (Yacimientos y Rutas HD)")
es_modo_oscuro = "Oscuro" in tema_actual or "Satélite" in tema_actual

# Construir asignación automática de colores de alto contraste para selecciones activas
auto_area_colors: dict[str, str] = {}
auto_legend: list[tuple[str, str]] = []

if flt_yacimientos:
    for idx_y, yac_name in enumerate(flt_yacimientos):
        c_hex = SELECTION_COLORS[idx_y % len(SELECTION_COLORS)]
        auto_area_colors[yac_name] = c_hex
        op_lbl = lookup_areas.get(yac_name, {}).get("operador", "")
        leg_lbl = f"{yac_name} ({op_lbl})" if op_lbl and op_lbl != "Sin operadora" else yac_name
        auto_legend.append((leg_lbl, c_hex))
elif flt_empresas:
    op_color_map = {
        normalize_company_name(op_name).lower(): SELECTION_COLORS[idx_o % len(SELECTION_COLORS)]
        for idx_o, op_name in enumerate(flt_empresas)
    }
    for idx_o, op_name in enumerate(flt_empresas):
        auto_legend.append((op_name, SELECTION_COLORS[idx_o % len(SELECTION_COLORS)]))
    for _, row_a in gdf_scope_prov.iterrows():
        a_nom = str(row_a.get(COL_NOMBRE, "")).strip()
        a_op_can = normalize_company_name(str(row_a.get(COL_OPERADORA, "")).strip()).lower()
        if a_op_can in op_color_map and a_nom:
            auto_area_colors[a_nom] = op_color_map[a_op_can]

# Filtrar polígonos visibles por provincia (si se eligieron provincias)
gdf_mapa_visible = (
    gdf_simplificado[gdf_simplificado["provincia"].isin(flt_provincias)]
    if flt_provincias and "provincia" in gdf_simplificado.columns
    else gdf_simplificado
)

hay_seleccion_areas = bool(auto_area_colors)


def estilo_iluminado(feature):
    props = feature.get("properties", {})
    nombre_area = str(props.get(COL_NOMBRE, "")).strip()
    prov = str(props.get("provincia", "Neuquén")).strip()

    # 1. Área destacada por selección de Yacimiento u Operadora (color automático contrastado)
    if nombre_area in auto_area_colors:
        c_sel = auto_area_colors[nombre_area]
        return {
            "fillColor": c_sel,
            "color": "#FFFFFF" if es_modo_oscuro else "#0F172A",
            "weight": 2.4,
            "fillOpacity": 0.62,
        }

    # 2. Áreas base suaves por provincia (más tenues aún cuando hay una selección activa)
    p_style = PROVINCE_BASE_COLORS.get(prov, PROVINCE_BASE_COLORS["Neuquén"])
    if hay_seleccion_areas:
        return {
            "fillColor": p_style["fill"],
            "color": p_style["border"],
            "weight": 0.75,
            "fillOpacity": 0.08 if es_modo_oscuro else 0.12,
        }
    return {
        "fillColor": p_style["fill"],
        "color": p_style["border"],
        "weight": 1.0,
        "fillOpacity": 0.16 if es_modo_oscuro else 0.22,
    }


usar_filtro_oscuro_css = False
if "Oscuro" in tema_actual:
    tile_url = "https://mt1.google.com/vt/lyrs=m&hl=es&x={x}&y={y}&z={z}"
    tile_attr = "Cartografía HD &copy; Google Maps / SullApps GIS"
    usar_filtro_oscuro_css = True
elif "Satélite" in tema_actual:
    tile_url = "https://mt1.google.com/vt/lyrs=y&hl=es&x={x}&y={y}&z={z}"
    tile_attr = "Imágenes Satelitales Híbridas HD &copy; Google / Maxar"
elif "Terreno" in tema_actual:
    tile_url = "https://mt1.google.com/vt/lyrs=p&hl=es&x={x}&y={y}&z={z}"
    tile_attr = "Relieve & Topografía HD &copy; Google Maps"
else:
    tile_url = "https://mt1.google.com/vt/lyrs=m&hl=es&x={x}&y={y}&z={z}"
    tile_attr = "Cartografía HD &copy; Google Maps / SullApps GIS"

tooltip_fields = [COL_NOMBRE, COL_OPERADORA, "provincia"] if "provincia" in gdf_mapa_visible.columns else [COL_NOMBRE, COL_OPERADORA]
tooltip_aliases = ["Área:", "Operadora:", "Prov.:"] if "provincia" in gdf_mapa_visible.columns else ["Área:", "Operadora:"]

_pres_mode = bool(st.session_state.get("pm_presentation_mode", False))

# Si el usuario filtró explícitamente por Operadora o Yacimiento, activar GIS oficial para que aparezcan sus plantas
_eff_show_fixed_gis = show_fixed_gis or bool(flt_empresas) or bool(flt_yacimientos)

filtered_equipment, filtered_facilities = filter_fleet_and_facilities(
    equipment_list=equipment_all,
    fixed_facilities=fixed_facilities_all,
    show_inactive_or_base=show_inactive_base,
    filter_operadoras=flt_empresas or None,
    filter_yacimientos=flt_yacimientos or None,
    filter_mobile_families=flt_familias or None,
    filter_fixed_subtypes=flt_fixed_subtypes,
    show_mobile_fleet=show_mobile_fleet,
    show_fixed_manual=show_fixed_manual,
    show_fixed_gis=_eff_show_fixed_gis,
    filter_provincias=flt_provincias or None,
    area_provincia_map=area_provincia_map,
)

filtered_dbsf = []
if dbsf_enabled and show_dbsf_live and dbsf_vehicles_all:
    filtered_dbsf = filter_dbsmartfleet_vehicles(
        dbsf_vehicles_all,
        only_cuenca=dbsf_only_cuenca,
        commercial_mode=dbsf_commercial_mode,
        filter_clients=dbsf_flt_clients or None,
        filter_branches=dbsf_flt_branches or None,
        filter_models=dbsf_flt_models or None,
        search_local_id=dbsf_search_id,
        filter_operadoras=flt_empresas or None,
        filter_yacimientos=flt_yacimientos or None,
        filter_provincias=flt_provincias or None,
    )


def _construir_mapa_folium(include_dbsf: bool = False) -> folium.Map:
    """
    Construye una instancia fresca de `folium.Map` con todas las capas y `LayerControl` al final.
    Nunca se llama `.get_root().render()` sobre la instancia que se entrega a `st_folium()`.
    """
    m = folium.Map(
        location=CENTRO_DEFECTO,
        zoom_start=7,
        tiles=None,
        max_zoom=20,
        prefer_canvas=True,
    )
    m.get_root().header.add_child(
        folium.Element(
            "<style>"
            ".leaflet-tooltip { white-space: normal !important; max-width: 335px !important; "
            "word-wrap: break-word !important; overflow-wrap: break-word !important; "
            "padding: 8px 10px !important; border-radius: 10px !important; box-shadow: 0 8px 22px rgba(15,23,42,0.18) !important; }"
            ".leaflet-popup-content { margin: 10px 12px !important; }"
            "</style>"
        )
    )
    folium.TileLayer(
        tiles=tile_url,
        attr=tile_attr,
        name=tema_actual,
        max_zoom=20,
        max_native_zoom=20,
        control=False,
    ).add_to(m)

    if usar_filtro_oscuro_css:
        m.get_root().header.add_child(
            folium.Element(
                "<style>"
                ".leaflet-tile-pane { filter: invert(100%) hue-rotate(180deg) brightness(95%) contrast(90%); }"
                ".leaflet-container { background: #0f172a !important; }"
                "</style>"
            )
        )

    folium.GeoJson(
        gdf_mapa_visible,
        name="Áreas Concesionadas",
        style_function=estilo_iluminado,
        tooltip=folium.GeoJsonTooltip(
            fields=tooltip_fields,
            aliases=tooltip_aliases,
            sticky=True,
            opacity=0.9,
            style=(
                "background-color: rgba(15, 23, 42, 0.72); color: #F8FAFC; border: 1px solid rgba(56, 189, 248, 0.45); "
                "backdrop-filter: blur(4px); -webkit-backdrop-filter: blur(4px); border-radius: 6px; "
                "padding: 4px 8px; font-size: 11px; line-height: 1.25; max-width: 220px; font-family: system-ui, -apple-system, sans-serif;"
                if es_modo_oscuro
                else "background-color: rgba(255, 255, 255, 0.80); color: #0F172A; border: 1px solid rgba(0, 104, 55, 0.35); "
                "backdrop-filter: blur(4px); -webkit-backdrop-filter: blur(4px); border-radius: 6px; "
                "padding: 4px 8px; font-size: 11px; line-height: 1.25; max-width: 220px; font-family: system-ui, -apple-system, sans-serif;"
            ),
        ),
    ).add_to(m)

    add_fleet_and_bases_layers_to_map(
        mapa=m,
        sullair_bases=puntos_fijos,
        equipment_list=filtered_equipment,
        gdf_completo=gdf_completo,
        col_nombre=COL_NOMBRE,
        col_operadora=COL_OPERADORA,
        show_sullair_bases=show_sullair_bases,
        show_sullair_nacional=show_sullair_nacional,
        show_future_new=show_future_new,
        show_inactive_or_base=True,
        filter_companies=None,
        filter_families=None,
        filter_yacimientos=None,
        fixed_facilities=filtered_facilities,
        show_fixed_facilities=(show_fixed_manual or _eff_show_fixed_gis),
        show_warehouses=(show_fixed_manual or _eff_show_fixed_gis),
        active_wms_layers=active_wms_layers,
        layer_control_collapsed=(not _pres_mode),
        add_layer_control=False,
    )

    if st.session_state.punto_buscado:
        folium.Marker(
            st.session_state.punto_buscado,
            popup="📍 Punto Buscado",
            icon=folium.Icon(color="red", icon="info-sign"),
        ).add_to(m)

    if include_dbsf and filtered_dbsf:
        add_dbsmartfleet_layer_to_map(m, filtered_dbsf, show=True)

    folium.LayerControl(position="topright", collapsed=(not _pres_mode)).add_to(m)
    return m


mapa = _construir_mapa_folium(include_dbsf=bool(dbsf_enabled and show_dbsf_live and filtered_dbsf))


def _render_selection_legend_strip(legend_items: list[tuple[str, str]]) -> None:
    if not legend_items:
        return
    pills = "".join(
        f'<span style="display:inline-flex;align-items:center;gap:6px;padding:3px 10px;'
        f'border-radius:999px;background:rgba(15,23,42,0.06);border:1px solid rgba(100,116,139,0.28);'
        f'font-size:0.78rem;font-weight:600;white-space:nowrap;">'
        f'<span style="width:10px;height:10px;border-radius:3px;background:{c_hex};display:inline-block;flex-shrink:0;"></span>'
        f'{html.escape(lbl)}</span>'
        for lbl, c_hex in legend_items[:18]
    )
    st.markdown(
        f'<div style="display:flex;flex-wrap:wrap;align-items:center;gap:6px;margin:4px 0 8px 0;">'
        f'<span style="font-size:0.76rem;font-weight:700;opacity:0.75;margin-right:2px;">Referencias:</span>'
        f'{pills}</div>',
        unsafe_allow_html=True,
    )


# ==============================================================================
# 11. MODAL DE EXPORTACIÓN / IMPRESIÓN CON VISTA PREVIA Y NUEVA PESTAÑA
# ==============================================================================
@st.dialog("📤 Exportar / Imprimir Mapa", width="large")
def _open_export_modal():
    encuadre_modal = st.radio(
        "Encuadre:",
        options=["Cuenca completa", "Ajustar a selección"],
        horizontal=True,
        key="modal_encuadre_export",
    )

    include_dbsf_export = False
    if dbsf_enabled and filtered_dbsf:
        include_dbsf_export = st.checkbox(
            f"Incluir Flota Sullair (solo uso interno · {len(filtered_dbsf)} equipos)",
            value=False,
            key="modal_chk_include_dbsf",
            help="Desactivado por defecto para no exponer internos ni clientes en reportes externos.",
        )

    filas_exp = obtener_filas_exportacion(auto_area_colors=auto_area_colors)
    png_bytes = generar_imagen_mapa_png(
        gdf=gdf_completo,
        auto_area_colors=auto_area_colors,
        auto_legend=auto_legend,
        puntos_fijos_list=puntos_fijos,
        punto_buscado=st.session_state.punto_buscado,
        es_modo_oscuro=es_modo_oscuro,
        encuadre=encuadre_modal,
        filter_provincias=flt_provincias or None,
        dbsf_vehicles_export=(filtered_dbsf if include_dbsf_export else None),
    )
    pdf_bytes = generar_reporte_mapa_pdf(
        png_bytes=png_bytes,
        filas_detalle=filas_exp,
        auto_legend=auto_legend,
    )
    resumen_str = (
        f"Equipos activos registrados: {len(filtered_equipment)} · "
        f"Infraestructura Fija: {len(filtered_facilities)} · "
        f"Áreas visibles: {len(gdf_mapa_visible)}"
        + (f" · Flota Sullair (interno): {len(filtered_dbsf)}" if include_dbsf_export else "")
    )
    printable_html = generar_html_vista_imprimible(
        png_bytes=png_bytes,
        filas_detalle=filas_exp,
        auto_legend=auto_legend,
        resumen_texto=resumen_str,
    )
    mapa_export = _construir_mapa_folium(include_dbsf=bool(include_dbsf_export))
    html_interactive_bytes = mapa_export.get_root().render().encode("utf-8")

    st.caption(resumen_str)
    st.image(png_bytes, use_container_width=True)
    _render_selection_legend_strip(auto_legend)

    # Botón para abrir vista previa ampliada en nueva pestaña (HTML limpio imprimible)
    printable_b64 = base64.b64encode(printable_html.encode("utf-8")).decode("ascii")
    components.html(
        f"""
        <div style="display:flex;justify-content:flex-end;margin:2px 0 6px 0;">
          <button id="btnOpenNewTab" type="button" style="
            background:#006837;color:#fff;border:none;border-radius:8px;padding:8px 14px;
            font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;
            font-size:13px;font-weight:700;cursor:pointer;box-shadow:0 2px 6px rgba(0,0,0,0.12);
          ">🔍 Abrir vista previa ampliada en nueva pestaña (Imprimir)</button>
        </div>
        <script>
          document.getElementById('btnOpenNewTab').addEventListener('click', function() {{
            const bytes = Uint8Array.from(atob("{printable_b64}"), c => c.charCodeAt(0));
            const blob = new Blob([bytes], {{ type: 'text/html;charset=utf-8' }});
            const url = URL.createObjectURL(blob);
            window.open(url, '_blank', 'noopener');
          }});
        </script>
        """,
        height=44,
    )

    df_exp = pd.DataFrame(
        [
            {
                "Color_Hex": item.get("color", ""),
                "Area": item.get("area", ""),
                "Operadora": item.get("operadora", ""),
                "Provincia": item.get("provincia", ""),
                "Coordenadas_GMS": item.get("gms", ""),
                "Latitud": item.get("lat"),
                "Longitud": item.get("lon"),
            }
            for item in filas_exp
        ]
    )
    csv_bytes = df_exp.to_csv(index=False).encode("utf-8-sig")

    _ev_user = (st.session_state.get("_sullapps_sso_payload") or {}).get("username", "")

    def _log_export(fmt: str):
        track_sullapps_event("petromaps", _ev_user, "export_report", event_label=fmt.upper(), meta={"format": fmt})

    c_d1, c_d2, c_d3, c_d4 = st.columns(4)
    with c_d1:
        st.download_button(
            "📄 PDF",
            data=pdf_bytes,
            file_name="reporte_petromaps_sullair.pdf",
            mime="application/pdf",
            use_container_width=True,
            type="primary",
            key="modal_dl_pdf",
            on_click=_log_export,
            args=("pdf",),
        )
    with c_d2:
        st.download_button(
            "🖼️ PNG",
            data=png_bytes,
            file_name="petromaps_sullair.png",
            mime="image/png",
            use_container_width=True,
            key="modal_dl_png",
            on_click=_log_export,
            args=("png",),
        )
    with c_d3:
        st.download_button(
            "🌐 HTML",
            data=html_interactive_bytes,
            file_name="petromaps_interactivo_sullair.html",
            mime="text/html",
            use_container_width=True,
            key="modal_dl_html",
            on_click=_log_export,
            args=("html",),
        )
    with c_d4:
        st.download_button(
            "📊 CSV / Excel",
            data=csv_bytes,
            file_name="petromaps_areas_sullair.csv",
            mime="text/csv",
            use_container_width=True,
            key="modal_dl_csv",
            on_click=_log_export,
            args=("csv",),
        )


# ==============================================================================
# 12. RENDERIZADO PRINCIPAL, NAVEGACIÓN, MODO PRESENTACIÓN Y MAPA
# ==============================================================================
if st.session_state.get("ultimo_toast"):
    try:
        st.toast(st.session_state.ultimo_toast)
    except Exception:
        pass
    st.session_state.ultimo_toast = None

_pm_logo_b64 = ""
if os.path.exists(_PETROMAPS_LOGO_PATH):
    try:
        with open(_PETROMAPS_LOGO_PATH, "rb") as _f_pm:
            _pm_logo_b64 = base64.b64encode(_f_pm.read()).decode("ascii")
    except Exception:
        _pm_logo_b64 = ""

_logo_img_tag = (
    f'<img src="data:image/png;base64,{_pm_logo_b64}" alt="PetroMaps" style="height:38px;width:auto;max-height:38px;object-fit:contain;border-radius:8px;flex-shrink:0;" />'
    if _pm_logo_b64
    else '<span style="font-size:1.7rem;">🛢️</span>'
)

if _pres_mode:
    _mapa_pres = _construir_mapa_folium(include_dbsf=bool(dbsf_enabled and show_dbsf_live and filtered_dbsf))
    _html_pres_bytes = _mapa_pres.get_root().render().encode("utf-8")
    st.markdown(
        """
        <style>
        section[data-testid="stSidebar"],
        [data-testid="collapsedControl"],
        [data-testid="stSidebarCollapsedControl"],
        [data-testid="stExpandSidebarButton"] {
            display: none !important;
        }
        .block-container {
            padding-top: 0.65rem !important;
            padding-left: 1rem !important;
            padding-right: 1rem !important;
            padding-bottom: 0.65rem !important;
            max-width: 100% !important;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )
    cp1, cp2, cp3 = st.columns([3.2, 1.3, 1.1])
    with cp1:
        st.markdown(
            f"""
            <div style="display:flex;align-items:center;gap:10px;padding:4px 0;">
                {_logo_img_tag}
                <div>
                    <div style="font-size:1.05rem;font-weight:800;line-height:1.1;">PetroMaps · Modo Presentación</div>
                    <div style="font-size:0.78rem;opacity:0.78;">Cuenca Neuquina · Equipos activos registrados: {len(filtered_equipment)} · Infraestructura Fija: {len(filtered_facilities)}</div>
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )
    with cp2:
        st.download_button(
            "🌐 Descargar HTML",
            data=_html_pres_bytes,
            file_name="petromaps_interactivo_sullair.html",
            mime="text/html",
            use_container_width=True,
            key="pres_dl_html",
        )
    with cp3:
        if st.button("✕ Salir", type="primary", use_container_width=True, key="btn_exit_pres"):
            st.session_state["pm_presentation_mode"] = False
            st.rerun()

    _render_selection_legend_strip(auto_legend)
    components.html(_html_pres_bytes.decode("utf-8"), height=740, scrolling=False)
    st.stop()

st.markdown(
    f"""
    <div class="pm-header">
        <div class="pm-brand">
            {_logo_img_tag}
            <div class="pm-title-wrap">
                <div class="pm-brand-name">PetroMaps</div>
                <div class="pm-subtitle">Visor de Áreas Hidrocarburíferas, Flota e Infraestructura</div>
            </div>
        </div>
    </div>
    """,
    unsafe_allow_html=True,
)

# 3 Indicadores limpios y desglosables reactivos a todos los filtros activos
render_header_summary_popovers(
    filtered_equipment=filtered_equipment,
    filtered_facilities=filtered_facilities,
    total_areas_activas=len(gdf_mapa_visible),
    areas_pintadas_count=len(auto_area_colors),
    dbsmartfleet_vehicles=filtered_dbsf if (dbsf_enabled and show_dbsf_live) else None,
)

_nav_options = [
    "🗺️ Mapa",
    "➕ Cargar / Editar",
    f"🔔 Alertas ({len(alerts_live)})",
]
if st.session_state.usuario == "admin":
    _nav_options.append("⚙️ Administración")

_col_nav, _col_pres_btn, _col_exp_btn = st.columns([3.3, 1.15, 1.35])
with _col_nav:
    _active_view = st.radio(
        "Vista PetroMaps:",
        options=_nav_options,
        horizontal=True,
        label_visibility="collapsed",
        key="pm_main_view_radio",
    )
with _col_pres_btn:
    if st.button("🖥️ Presentación", use_container_width=True, key="btn_enter_pres", help="Vista limpia a pantalla completa para TV / Proyector"):
        st.session_state["pm_presentation_mode"] = True
        st.rerun()
with _col_exp_btn:
    if st.button("📤 Exportar / Imprimir", use_container_width=True, key="btn_open_export_modal", help="Vista previa, impresión y descarga en PDF, PNG, HTML o CSV"):
        _open_export_modal()

if _active_view == "➕ Cargar / Editar":
    render_collaborative_tab(
        current_user_name=st.session_state.get("nombre_usuario") or "Usuario SullApps",
        gdf_completo=gdf_completo,
        extraer_coordenadas_fn=extraer_coordenadas,
        col_nombre=COL_NOMBRE,
        col_operadora=COL_OPERADORA,
    )
    st.stop()
elif _active_view.startswith("🔔 Alertas"):
    render_alerts_tab(current_user_name=st.session_state.get("nombre_usuario") or "Usuario SullApps")
    st.stop()
elif _active_view == "⚙️ Administración" and st.session_state.usuario == "admin":
    render_admin_fleet_tab(
        current_user_name=st.session_state.get("nombre_usuario") or "Admin",
        sullair_bases=puntos_fijos,
        gdf_completo=gdf_completo,
        extraer_coordenadas_fn=extraer_coordenadas,
        col_nombre=COL_NOMBRE,
        col_operadora=COL_OPERADORA,
        actualizar_datos_fn=actualizar_datos,
        restaurar_backup_fn=restaurar_backup,
    )
    st.stop()

# Leyenda de colores automática cuando hay operadoras o yacimientos filtrados
_render_selection_legend_strip(auto_legend)

if st.session_state.ultimas_coordenadas:
    lat_act, lon_act = st.session_state.ultimas_coordenadas
    gms_texto = decimal_a_gms(lat_act, lon_act)
    gmaps_pin_url = f"https://www.google.com/maps/search/?api=1&query={float(lat_act):.6f},{float(lon_act):.6f}"
    op = st.session_state.ultima_operadora or "Sin operadora"
    area = st.session_state.ultimo_nombre_area or "No especificada"
    tiene_op = bool(st.session_state.ultima_operadora and st.session_state.ultima_operadora not in ["None", "nan", ""])

    bg_color = "#e8f5e9" if tiene_op else "#e1f5fe"
    text_color = "#1b5e20" if tiene_op else "#01579b"
    border_color = "#c8e6c9" if tiene_op else "#b3e5fc"
    btn_color = "#006837" if tiene_op else "#0288d1"

    info_detalle = (
        f"&nbsp;|&nbsp; 🏢 <b>Operadora:</b> <b>{html.escape(str(op))}</b> &nbsp;|&nbsp; 🛢️ <b>Área:</b> <b>{html.escape(str(area))}</b>"
        if tiene_op
        else "&nbsp;|&nbsp; ℹ️ <i>Punto fuera de áreas catastradas</i>"
    )

    gms_json = json.dumps(gms_texto)
    gmaps_json = json.dumps(gmaps_pin_url)

    banner_html = f"""
    <!DOCTYPE html>
    <html>
    <head>
    <meta charset="utf-8">
    <style>
        body {{ margin: 0; padding: 0; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif; background: transparent; overflow: hidden; }}
        .banner {{ background-color: {bg_color}; color: {text_color}; padding: 8px 14px; border-radius: 8px; border: 1px solid {border_color}; display: flex; align-items: center; justify-content: space-between; box-sizing: border-box; height: 44px; gap: 10px; }}
        .info-text {{ font-size: 13px; line-height: 1.4; display: flex; align-items: center; flex-wrap: nowrap; gap: 6px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
        .coords-code {{ background: rgba(0,0,0,0.07); padding: 2px 7px; border-radius: 4px; font-weight: 600; font-size: 12.5px; font-family: monospace; }}
        .actions-group {{ display: flex; align-items: center; gap: 6px; flex-shrink: 0; }}
        .btn-copy {{ background-color: {btn_color}; color: white; border: none; padding: 5px 10px; border-radius: 6px; cursor: pointer; font-size: 12px; font-weight: 600; white-space: nowrap; text-decoration: none; display: inline-flex; align-items: center; gap: 4px; }}
        .btn-copy.secondary {{ background-color: #ffffff; color: {text_color}; border: 1px solid {border_color}; }}
        @media (max-width: 640px) {{
            .banner {{ flex-direction: column; align-items: flex-start; height: auto; padding: 8px 10px; gap: 6px; }}
            .info-text {{ white-space: normal; flex-wrap: wrap; font-size: 12px; }}
            .actions-group {{ width: 100%; flex-wrap: wrap; }}
        }}
    </style>
    </head>
    <body>
    <div class="banner">
        <div class="info-text">
            <span>📍 <b>Coordenadas (GMS):</b></span>
            <span class="coords-code">{gms_texto}</span>
            <span>{info_detalle}</span>
        </div>
        <div class="actions-group">
            <button id="btnCopy" class="btn-copy" type="button" onclick="copyText({gms_json}, 'btnCopy', '📋 Copiar GMS')">📋 Copiar GMS</button>
            <button id="btnCopyLink" class="btn-copy secondary" type="button" onclick="copyText({gmaps_json}, 'btnCopyLink', '🔗 Link Maps')">🔗 Link Maps</button>
            <a href="{gmaps_pin_url}" target="_blank" rel="noopener" class="btn-copy secondary">🗺️ Maps ↗</a>
        </div>
    </div>
    <script>
    window.copyText = function(text, btnId, originalLabel) {{
        let success = false;
        try {{
            const textarea = document.createElement('textarea');
            textarea.value = text;
            textarea.setAttribute('readonly', '');
            textarea.style.position = 'fixed';
            textarea.style.opacity = '0';
            document.body.appendChild(textarea);
            textarea.select();
            success = document.execCommand('copy');
            document.body.removeChild(textarea);
        }} catch (e) {{ success = false; }}
        if (!success && navigator.clipboard && window.isSecureContext) {{
            navigator.clipboard.writeText(text).then(() => showSuccess(btnId, originalLabel));
        }} else if (success) {{ showSuccess(btnId, originalLabel); }}
    }};
    function showSuccess(btnId, originalLabel) {{
        const btn = document.getElementById(btnId);
        if (btn) {{ btn.innerText = '✅ ¡Copiado!'; setTimeout(() => {{ btn.innerText = originalLabel; }}, 2000); }}
    }}
    </script>
    </body>
    </html>
    """
    components.html(banner_html, height=74)

_folium_kwargs = {
    "key": "mapa_folium",
    "width": None,
    "use_container_width": True,
    "height": 630,
    "returned_objects": ["last_object_clicked"],
}
if st.session_state.get("_skip_viewport_sync", False):
    _folium_kwargs["center"] = st.session_state.map_center
    _folium_kwargs["zoom"] = st.session_state.map_zoom

_map_ret = st_folium(mapa, **_folium_kwargs)
st.session_state._skip_viewport_sync = False

if isinstance(_map_ret, dict):
    _obj_clk = _map_ret.get("last_object_clicked")
    if isinstance(_obj_clk, dict) and _obj_clk.get("lat") is not None and _obj_clk.get("lng") is not None:
        _clk_sig = (round(float(_obj_clk["lat"]), 6), round(float(_obj_clk["lng"]), 6))
        if _clk_sig != st.session_state.get("_last_pin_click_sig"):
            _matched_pin = find_pin_by_coords(
                float(_obj_clk["lat"]),
                float(_obj_clk["lng"]),
                equipment_all,
                fixed_facilities_all,
            )
            if _matched_pin:
                st.session_state["_last_pin_click_sig"] = _clk_sig
                st.session_state["pm_selected_pin"] = _matched_pin

if st.session_state.get("pm_selected_pin"):
    render_selected_pin_panel(
        pin_ref=st.session_state["pm_selected_pin"],
        current_user_name=st.session_state.get("nombre_usuario") or "Usuario SullApps",
        is_admin=(st.session_state.usuario == "admin"),
        sullair_bases=puntos_fijos,
        gdf_completo=gdf_completo,
        extraer_coordenadas_fn=extraer_coordenadas,
        col_nombre=COL_NOMBRE,
        col_operadora=COL_OPERADORA,
    )
