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
)

from services.fleet_store import load_equipment, load_fixed_facilities, load_sync_meta, migrate_and_classify_fixed_facilities
from services.hp_kml_sync import sync_hp_kml_to_store
from services.geo_helpers import FAMILY_NAMES, FIXED_FACILITY_TYPES, MOBILE_FAMILY_NAMES, compute_staleness_alerts
from services.gis_facilities_sync import WMS_NEUQUEN_LAYERS
from services.fleet_ui import (
    add_fleet_and_bases_layers_to_map,
    filter_fleet_and_facilities,
    find_pin_by_coords,
    render_admin_fleet_tab,
    render_alerts_tab,
    render_collaborative_tab,
    render_header_summary_popovers,
    render_icon_legend_strip,
    render_interactive_family_bar,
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

# Paleta de colores corporativa / ejecutiva (tonos sobrios, profesionales y no chillones)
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

    gdf = gdf[gdf.geometry.notnull() & ~gdf.geometry.is_empty].copy()
    try:
        gdf["geometry"] = gdf["geometry"].make_valid()
    except Exception:
        pass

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
        lat = row["lat_centro"] if pd.notna(row["lat_centro"]) else None
        lon = row["lon_centro"] if pd.notna(row["lon_centro"]) else None
        lookup_areas[nombre] = {
            "operador": operador,
            "lat": float(lat) if lat is not None else None,
            "lon": float(lon) if lon is not None else None,
            "gms": decimal_a_gms(lat, lon) if (lat is not None and lon is not None) else "",
        }

    gdf_simplificado = gdf.copy()
    try:
        gdf_simplificado["geometry"] = gdf.geometry.simplify(tolerance=0.0005, preserve_topology=True)
    except Exception:
        pass

    minx, miny, maxx, maxy = gdf.total_bounds
    centro_inicial = [float((miny + maxy) / 2.0), float((minx + maxx) / 2.0)]

    return gdf_simplificado, gdf, lookup_areas, centro_inicial


try:
    gdf_simplificado, gdf_completo, lookup_areas, CENTRO_DEFECTO = cargar_datos()
    puntos_fijos = cargar_puntos_fijos()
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
    st.session_state.map_theme = "Claro (Mapa Corporativo)"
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
# 5. INTERCEPCIÓN DE CLICS EN EL MAPA (SIN RERUNS POR PAN/ZOOM PARA CERO PARPADEO)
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
            gms_clic = meta["gms"]
        else:
            try:
                geom = shape(dibujo_activo.get("geometry", {}))
                c = geom.centroid
                lat_clic, lon_clic = float(c.y), float(c.x)
                gms_clic = decimal_a_gms(lat_clic, lon_clic)
            except Exception:
                lat_clic, lon_clic, gms_clic = None, None, ""
            operador_clic = str(props.get(COL_OPERADORA, "Sin operadora"))

        if lat_clic is not None and lon_clic is not None:
            st.session_state.ultimas_coordenadas = (lat_clic, lon_clic)
            st.session_state.ultima_operadora = operador_clic
            st.session_state.ultimo_nombre_area = nombre_clic

        color_actual = st.session_state.get("color_activo_hex", "#2B5B84")
        modo_pintar_activo = st.session_state.get("modo_pintar_activo", False)
        modo_clic = st.session_state.get("modo_clic_mapa", "🖌️ Pintar / Recolorear")
        if nombre_clic:
            if not modo_pintar_activo:
                st.session_state.ultimo_toast = f"ℹ️ Área consultada: {nombre_clic} ({operador_clic})"
            elif modo_clic.startswith("🧹"):
                if nombre_clic in st.session_state.areas_pintadas:
                    del st.session_state.areas_pintadas[nombre_clic]
                    st.session_state._sync_multiselect_nonce += 1
                    st.session_state.ultimo_toast = f"🧹 Quitada del listado: {nombre_clic}"
            else:
                existente = st.session_state.areas_pintadas.get(nombre_clic)
                if existente:
                    color_prev = (existente.get("color") or "").lower()
                    if color_prev != color_actual.lower():
                        st.session_state.areas_pintadas[nombre_clic] = {
                            "color": color_actual,
                            "operadora": operador_clic,
                            "lat": lat_clic,
                            "lon": lon_clic,
                            "gms": gms_clic,
                        }
                        st.session_state.ultimo_toast = f"🔄 Color actualizado ({color_actual}) en {nombre_clic}"
                    else:
                        del st.session_state.areas_pintadas[nombre_clic]
                        st.session_state._sync_multiselect_nonce += 1
                        st.session_state.ultimo_toast = f"🗑️ Despintada: {nombre_clic}"
                else:
                    st.session_state.areas_pintadas[nombre_clic] = {
                        "color": color_actual,
                        "operadora": operador_clic,
                        "lat": lat_clic,
                        "lon": lon_clic,
                        "gms": gms_clic,
                    }
                    st.session_state._sync_multiselect_nonce += 1
                    st.session_state.ultimo_toast = f"🖌️ Pintada y agregada al listado: {nombre_clic}"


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
        else:
            st.session_state.ultima_operadora = None
            st.session_state.ultimo_nombre_area = None
            st.session_state.busqueda_estado = (
                "ok",
                f"✅ Coordenadas cargadas: {gms_res} (fuera de áreas catastradas)",
            )
    else:
        st.session_state.punto_buscado = None
        st.session_state.busqueda_estado = (
            "error",
            "❌ No se pudieron interpretar coordenadas o el enlace de Maps. Pegá un link válido o coordenadas GMS/decimales.",
        )


# ==============================================================================
# 7. EXPORTACIÓN DE MAPA A IMAGEN (PNG HD) Y REPORTE EJECUTIVO (PDF)
# ==============================================================================
def obtener_filas_exportacion() -> list[dict]:
    """
    Construye la lista normalizada de áreas/coordenadas seleccionadas para el cuadro
    del PDF y el CSV. Si hay áreas pintadas las incluye todas; si además hay un
    punto buscado o área iluminada no pintada, también lo incorpora.
    """
    filas = []
    vistas = set()

    for nombre, data in st.session_state.areas_pintadas.items():
        vistas.add(nombre)
        filas.append(
            {
                "color": data.get("color", "#2B5B84"),
                "area": nombre,
                "operadora": data.get("operadora", "Sin operadora"),
                "gms": data.get("gms", ""),
                "lat": data.get("lat"),
                "lon": data.get("lon"),
            }
        )

    if (
        st.session_state.area_elegida != "TODAS"
        and st.session_state.area_elegida not in vistas
        and st.session_state.area_elegida in lookup_areas
    ):
        area_f = st.session_state.area_elegida
        info_f = lookup_areas[area_f]
        vistas.add(area_f)
        filas.append(
            {
                "color": "#1B7A43",
                "area": area_f,
                "operadora": info_f.get("operador", "Sin operadora"),
                "gms": info_f.get("gms", ""),
                "lat": info_f.get("lat"),
                "lon": info_f.get("lon"),
            }
        )

    if st.session_state.ultimas_coordenadas and not filas:
        lat_u, lon_u = st.session_state.ultimas_coordenadas
        filas.append(
            {
                "color": "#006837",
                "area": st.session_state.ultimo_nombre_area or "Coordenada Seleccionada",
                "operadora": st.session_state.ultima_operadora or "Sullair Argentina",
                "gms": decimal_a_gms(lat_u, lon_u),
                "lat": lat_u,
                "lon": lon_u,
            }
        )

    return filas


def generar_imagen_mapa_png(
    gdf: gpd.GeoDataFrame,
    areas_pintadas: dict,
    area_elegida: str,
    operadora_elegida: str,
    puntos_fijos_list: list,
    punto_buscado: list | None,
    es_modo_oscuro: bool = False,
    encuadre: str = "Cuenca completa",
) -> bytes:
    """
    Renderiza el mapa estático en alta resolución (PNG) con todas las áreas pintadas,
    etiquetas de áreas seleccionadas, bases Sullair y leyenda ejecutiva.
    """
    bg_fig = "#0F172A" if es_modo_oscuro else "#F8FAFC"
    bg_ax = "#1E293B" if es_modo_oscuro else "#EEF2F6"
    text_main = "#F8FAFC" if es_modo_oscuro else "#0F172A"
    base_fill = "#334155" if es_modo_oscuro else "#DCE4EC"
    base_edge = "#64748B" if es_modo_oscuro else "#94A3B8"

    fig, ax = plt.subplots(figsize=(12, 8.2), dpi=200)
    fig.patch.set_facecolor(bg_fig)
    ax.set_facecolor(bg_ax)

    # 1. Capa base de todas las áreas hidrocarburíferas
    gdf.plot(
        ax=ax,
        color=base_fill,
        edgecolor=base_edge,
        linewidth=0.55,
        alpha=0.75,
    )

    # 2. Áreas iluminadas por filtro de Operadora o Área
    gdf_foco_list = []
    if operadora_elegida != "TODAS":
        sub_op = gdf[gdf[COL_OPERADORA].astype(str) == operadora_elegida]
        if not sub_op.empty:
            sub_op.plot(
                ax=ax,
                color="#1B7A43",
                edgecolor="#064E3B",
                linewidth=1.3,
                alpha=0.60,
            )
            gdf_foco_list.append(sub_op)

    if area_elegida != "TODAS":
        sub_ar = gdf[gdf[COL_NOMBRE].astype(str) == area_elegida]
        if not sub_ar.empty:
            sub_ar.plot(
                ax=ax,
                color="#1B7A43",
                edgecolor="#064E3B",
                linewidth=1.6,
                alpha=0.68,
            )
            gdf_foco_list.append(sub_ar)

    # 3. Áreas pintadas con sus colores personalizados y etiquetas
    patches_leyenda = []
    for nombre_area, info_p in areas_pintadas.items():
        color_hex = info_p.get("color", "#2B5B84") if isinstance(info_p, dict) else str(info_p)
        sub_p = gdf[gdf[COL_NOMBRE].astype(str) == nombre_area]
        if not sub_p.empty:
            sub_p.plot(
                ax=ax,
                color=color_hex,
                edgecolor="#FFFFFF" if es_modo_oscuro else "#0F172A",
                linewidth=1.5,
                alpha=0.82,
            )
            gdf_foco_list.append(sub_p)
            # Etiqueta en el centroide del polígono pintado
            for _, r_p in sub_p.iterrows():
                lat_c = r_p.get("lat_centro")
                lon_c = r_p.get("lon_centro")
                if pd.notna(lat_c) and pd.notna(lon_c):
                    ax.annotate(
                        str(nombre_area),
                        xy=( float(lon_c), float(lat_c) ),
                        xytext=(0, 2),
                        textcoords="offset points",
                        ha="center",
                        va="center",
                        fontsize=7.5,
                        fontweight="bold",
                        color="#FFFFFF" if es_modo_oscuro else "#0F172A",
                        bbox=dict(
                            boxstyle="round,pad=0.22",
                            fc=color_hex if es_modo_oscuro else "#FFFFFF",
                            ec=color_hex,
                            alpha=0.88,
                            lw=0.9,
                        ),
                        zorder=6,
                    )
            op_label = info_p.get("operadora", "") if isinstance(info_p, dict) else ""
            ley_txt = f"{nombre_area} ({op_label[:22]})" if op_label else str(nombre_area)
            patches_leyenda.append(mpatches.Patch(color=color_hex, label=ley_txt))

    # 4. Bases Fijas Sullair
    for pf in puntos_fijos_list:
        ax.scatter(
            pf["lon"],
            pf["lat"],
            color="#006837",
            edgecolors="#FFFFFF",
            s=75,
            marker="^",
            zorder=7,
        )
        ax.annotate(
            pf["nombre"],
            xy=(pf["lon"], pf["lat"]),
            xytext=(5, 4),
            textcoords="offset points",
            fontsize=7.5,
            fontweight="bold",
            color="#065F46" if not es_modo_oscuro else "#6EE7B7",
            bbox=dict(boxstyle="round,pad=0.18", fc="#ECFDF5" if not es_modo_oscuro else "#064E3B", ec="#006837", alpha=0.85, lw=0.7),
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

    # 6. Encuadre inteligente (Zoom a selección o Cuenca completa)
    if encuadre == "Ajustar a áreas seleccionadas" and gdf_foco_list:
        gdf_concat = pd.concat(gdf_foco_list, ignore_index=True)
        minx, miny, maxx, maxy = gdf_concat.total_bounds
        dx = max((maxx - minx) * 0.35, 0.18)
        dy = max((maxy - miny) * 0.35, 0.18)
        ax.set_xlim(minx - dx, maxx + dx)
        ax.set_ylim(miny - dy, maxy + dy)
    else:
        minx, miny, maxx, maxy = gdf.total_bounds
        dx = (maxx - minx) * 0.05
        dy = (maxy - miny) * 0.05
        ax.set_xlim(minx - dx, maxx + dx)
        ax.set_ylim(miny - dy, maxy + dy)

    ax.set_title(
        "SULLAIR ARGENTINA — PetroMaps GIS | Áreas Hidrocarburíferas",
        fontsize=12.5,
        fontweight="bold",
        color=text_main,
        pad=12,
    )
    ax.set_xlabel("Longitud (°O)", fontsize=8.5, color=text_main)
    ax.set_ylabel("Latitud (°S)", fontsize=8.5, color=text_main)
    ax.tick_params(colors=text_main, labelsize=8)
    ax.grid(True, linestyle="--", linewidth=0.45, alpha=0.4, color=base_edge)

    if patches_leyenda:
        leg = ax.legend(
            handles=patches_leyenda[:14],
            title="Áreas Pintadas",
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
) -> bytes:
    """
    Genera un reporte PDF profesional (A4) con encabezado Sullair Argentina,
    la imagen renderizada del mapa arriba y el cuadro detallado de coordenadas abajo.
    """
    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=14 * mm,
        rightMargin=14 * mm,
        topMargin=14 * mm,
        bottomMargin=14 * mm,
        title="Reporte PetroMaps - Sullair Argentina",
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
            f"Reporte Ejecutivo de Áreas Hidrocarburíferas y Coordenadas Seleccionadas &nbsp;|&nbsp; Generado: {fecha_str}",
            subtitle_style,
        )
    )

    # Imagen del mapa (ancho 182mm proporcional)
    img_stream = io.BytesIO(png_bytes)
    rl_img = RLImage(img_stream, width=182 * mm, height=124 * mm)
    story.append(rl_img)
    story.append(Spacer(1, 6 * mm))

    story.append(Paragraph(f"Detalle de Coordenadas y Áreas Seleccionadas ({len(filas_detalle)})", section_style))

    if filas_detalle:
        headers = ["Color", "Área / Concesión", "Empresa Operadora", "Coordenadas (GMS)", "Latitud / Longitud"]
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
                "No se pintaron áreas específicas en esta vista. Hacé clic sobre uno o más polígonos del mapa para incluirlos en el cuadro.",
                cell_style,
            )
        )

    doc.build(story)
    buf.seek(0)
    return buf.getvalue()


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
# 9. BARRA LATERAL (FILTROS, PINCEL, BASES SULLAIR, EXPORTACIÓN Y ADMIN)
# ==============================================================================
with st.sidebar:
    c_logo1, c_logo2 = st.columns([1.2, 1])
    with c_logo1:
        if os.path.exists(_SULLAIR_LOGO_PATH):
            st.image(_SULLAIR_LOGO_PATH, use_container_width=True)
    with c_logo2:
        if os.path.exists(_PETROMAPS_LOGO_PATH):
            st.image(_PETROMAPS_LOGO_PATH, width=74)

    # --- BOTÓN DE LIMPIEZA GLOBAL ---
    if st.button("🧹 Limpiar Mapa", type="primary", use_container_width=True):
        st.session_state.area_elegida = "TODAS"
        st.session_state.operadora_elegida = "TODAS"
        st.session_state.punto_buscado = None
        st.session_state.input_coords = ""
        st.session_state.busqueda_estado = None
        st.session_state.areas_pintadas = {}
        st.session_state.ultimo_dibujo_procesado = None
        st.session_state.ultimas_coordenadas = None
        st.session_state.ultima_operadora = None
        st.session_state.ultimo_nombre_area = None
        st.session_state.map_center = CENTRO_DEFECTO
        st.session_state.map_zoom = 7
        st.session_state._skip_viewport_sync = True
        st.session_state._sync_multiselect_nonce += 1
        st.rerun()

    st.divider()

    # --- 1. BÚSQUEDA DE COORDENADAS Y ENLACES (PRIORIDAD #1) ---
    st.markdown("### 📍 Buscar Link o Coordenadas")
    c_inp, c_go = st.columns([3.2, 1])
    with c_inp:
        st.text_input(
            "Link de Maps, GMS o Decimales:",
            key="input_coords",
            on_change=programar_busqueda,
            placeholder="Link de Google Maps o coordenadas",
        )
    with c_go:
        st.markdown("<div style='height:27px'></div>", unsafe_allow_html=True)
        if st.button("🔍", key="btn_buscar_coords", use_container_width=True, help="Buscar ubicación"):
            programar_busqueda()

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

    # --- 2. SELECCIÓN DE ÁREAS Y OPERADORAS (PRIORIDAD #2) ---
    st.markdown("### 🔎 Selección de Áreas")
    lista_areas = ["TODAS"] + sorted(gdf_completo[COL_NOMBRE].dropna().astype(str).unique().tolist())
    lista_operadoras = ["TODAS"] + sorted(gdf_completo[COL_OPERADORA].dropna().astype(str).unique().tolist())

    pending_area = st.session_state.pop("_pending_area_elegida", None)
    if pending_area and pending_area in lista_areas:
        st.session_state.area_elegida = pending_area
    pending_op = st.session_state.pop("_pending_operadora_elegida", None)
    if pending_op and pending_op in lista_operadoras:
        st.session_state.operadora_elegida = pending_op

    st.selectbox("Área específica:", lista_areas, key="area_elegida", on_change=on_area_change)
    st.selectbox("Empresa operadora:", lista_operadoras, key="operadora_elegida", on_change=on_operadora_change)

    # --- 2B. CAPAS DE FLOTAS, EQUIPOS Y BASES SULLAIR ---
    @st.cache_data(ttl=1800, show_spinner=False)
    def _auto_sync_hp_startup(_nonce: int = 0) -> dict:
        migrate_and_classify_fixed_facilities()
        return sync_hp_kml_to_store(gdf=gdf_completo, col_nombre=COL_NOMBRE, col_operadora=COL_OPERADORA)

    _hp_startup_meta = _auto_sync_hp_startup(st.session_state.get("_hp_sync_nonce", 0))
    equipment_all = load_equipment()
    fixed_facilities_all = load_fixed_facilities()
    alerts_live = compute_staleness_alerts(equipment_all)

    with st.expander("🧭 Filtros de Flota e Infraestructura", expanded=True):
        show_sullair_bases = st.toggle("🏢 Bases Sullair Argentina", value=True, key="tog_sullair_bases")
        show_fixed_facilities = st.toggle("🏭 Infraestructura Fija (Plantas)", value=True, key="tog_fixed_facilities")
        show_warehouses = st.toggle("📦 Almacenes", value=True, key="tog_warehouses")
        show_future_new = st.toggle("📌 Próximas Locaciones (NEW)", value=True, key="tog_future_new")
        show_inactive_base = st.toggle("🏠 Mostrar En Base / Inactivos", value=False, key="tog_show_inactive")

        # Universo completo de operadoras/empresas (equipos móviles + plantas fijas)
        all_emp_set = set()
        for e in equipment_all:
            if e.get("empresa"):
                all_emp_set.add(str(e["empresa"]).strip())
            if e.get("operadora"):
                all_emp_set.add(str(e["operadora"]).strip())
        for f in fixed_facilities_all:
            if f.get("empresa"):
                all_emp_set.add(str(f["empresa"]).strip())
            if f.get("operadora"):
                all_emp_set.add(str(f["operadora"]).strip())
        all_emp_opts = sorted(x for x in all_emp_set if x)

        flt_empresas = st.multiselect(
            "Operadora / Empresa:",
            options=all_emp_opts,
            default=[],
            placeholder="Todas las operadoras y empresas",
            key="flt_fleet_empresas",
        )

        # Yacimientos acotados dinámicamente si hay operadoras seleccionadas
        op_sel_low = {x.lower() for x in flt_empresas}
        all_yac_set = set()
        for rec_y in list(equipment_all) + list(fixed_facilities_all):
            yac_v = str(rec_y.get("yacimiento") or "").strip()
            if not yac_v:
                continue
            if op_sel_low:
                e_low = str(rec_y.get("empresa") or "").strip().lower()
                o_low = str(rec_y.get("operadora") or "").strip().lower()
                if e_low not in op_sel_low and o_low not in op_sel_low:
                    continue
            all_yac_set.add(yac_v)
        all_yac_opts = sorted(all_yac_set)

        flt_yacimientos = st.multiselect(
            "Yacimiento / Área:",
            options=all_yac_opts,
            default=[],
            placeholder="Todos los yacimientos",
            key="flt_fleet_yacs",
        )
        flt_familias = st.multiselect(
            "Familia de Equipo Móvil:",
            options=MOBILE_FAMILY_NAMES,
            default=[],
            placeholder="Todas las familias móviles",
            key="flt_fleet_familias",
        )

        if st.button("🔄 Sincronizar H&P", use_container_width=True, key="btn_sb_sync_hp"):
            with st.spinner("Sincronizando KML de Helmerich & Payne..."):
                res_hp = sync_hp_kml_to_store(gdf=gdf_completo, col_nombre=COL_NOMBRE, col_operadora=COL_OPERADORA)
                st.session_state["_hp_sync_nonce"] = st.session_state.get("_hp_sync_nonce", 0) + 1
            if res_hp.get("ok"):
                st.success(f"H&P actualizado: {res_hp.get('rigs_current', 0)} actuales, {res_hp.get('rigs_future', 0)} NEW.")
                st.rerun()
            else:
                st.warning(f"No se pudo sincronizar H&P: {res_hp.get('error', '')}")
        _hp_meta_disp = load_sync_meta("hp_kml") or _hp_startup_meta
        if _hp_meta_disp and _hp_meta_disp.get("last_sync"):
            st.caption(f"🤖 Sync H&P: `{str(_hp_meta_disp.get('last_sync'))[:16].replace('T', ' ')}` UTC")

    # Control granular por subtipo de Planta / Instalación Fija
    if "pm_fixed_subtypes_sel" not in st.session_state:
        st.session_state["pm_fixed_subtypes_sel"] = list(FIXED_FACILITY_TYPES)
    with st.expander("🏭 Subtipos de Infraestructura Fija", expanded=False):
        cs1, cs2 = st.columns(2)
        with cs1:
            if st.button("Seleccionar todo", key="btn_sub_all", use_container_width=True):
                st.session_state["pm_fixed_subtypes_sel"] = list(FIXED_FACILITY_TYPES)
                st.rerun()
        with cs2:
            if st.button("Limpiar", key="btn_sub_none", use_container_width=True):
                st.session_state["pm_fixed_subtypes_sel"] = []
                st.rerun()
        flt_fixed_subtypes = st.multiselect(
            "Subtipos visibles:",
            options=FIXED_FACILITY_TYPES,
            key="pm_fixed_subtypes_sel",
            placeholder="Ningún subtipo seleccionado",
        )

    # Capas WMS oficiales de Neuquén (livianas, apagadas por defecto)
    active_wms_layers = []
    with st.expander("🗺️ Capas WMS Neuquén (En vivo)", expanded=False):
        st.caption("Capas oficiales en tiempo real desde GeoServer Neuquén (apagadas por defecto para máxima velocidad).")
        for wms_cfg in WMS_NEUQUEN_LAYERS:
            if st.toggle(wms_cfg["label"], value=False, key=f"tog_{wms_cfg['key']}"):
                active_wms_layers.append(wms_cfg["layer"])

    # --- BOTÓN ACTIVAR / DESACTIVAR MODO PINTAR ---
    if "modo_pintar_activo" not in st.session_state:
        st.session_state.modo_pintar_activo = False

    pintar_on = st.session_state.modo_pintar_activo
    btn_pintar_label = "🎨 Pintar Áreas: ACTIVADO" if pintar_on else "ℹ️ Solo Info (Activar Pincel)"
    if st.button(
        btn_pintar_label,
        key="btn_toggle_pintar",
        use_container_width=True,
        type="primary" if pintar_on else "secondary",
        help="Activá para pintar/despintar áreas al hacer clic en el mapa. Desactivado = solo muestra información del área."
    ):
        st.session_state.modo_pintar_activo = not pintar_on
        st.rerun()

    if pintar_on:
        color_activo_actual = st.session_state.get("color_activo_hex", "#2B5B84")
        st.markdown(
            f"""
            <div class="pm-swatch-box">
                <span class="pm-swatch-dot" style="background:{color_activo_actual};"></span>
                <span>Pincel activo: <b>{color_activo_actual.upper()}</b></span>
            </div>
            """,
            unsafe_allow_html=True,
        )
    else:
        st.caption("ℹ️ Clic en el mapa = solo consulta info del área (sin pintar).")

    num_pintadas = len(st.session_state.areas_pintadas)
    if num_pintadas > 0:
        c_p1, c_p2 = st.columns([1.4, 1.6])
        with c_p1:
            st.caption(f"🖌️ Pintadas: **{num_pintadas}**")
        with c_p2:
            if st.button("🗑️ Limpiar pintadas", use_container_width=True):
                st.session_state.areas_pintadas = {}
                st.session_state._sync_multiselect_nonce += 1
                st.rerun()

    st.divider()

    # --- 3. INFORMACIÓN DEL POLÍGONO CLIQUEADO ---
    st.markdown("### 📄 Información del Área")
    info_placeholder = st.empty()
    if not estado_previo_mapa or not estado_previo_mapa.get("last_active_drawing"):
        info_placeholder.info("👈 Hacé clic en un área del mapa para ver toda su información acá.")
    else:
        props_clicked = estado_previo_mapa["last_active_drawing"].get("properties", {})
        items_str = [(str(k), str(v) if v is not None else "") for k, v in props_clicked.items()]
        df_props = pd.DataFrame(items_str, columns=["Dato", "Valor"])
        with info_placeholder.container():
            st.success(f"**{props_clicked.get(COL_NOMBRE, 'Área seleccionada')}**")
            st.dataframe(df_props, hide_index=True, use_container_width=True, height=210)

    st.divider()

    # --- 4. BASES SULLAIR (ACCESO RÁPIDO) ---
    with st.expander("🏢 Bases Sullair (Ir rápido)", expanded=False):
        for p in puntos_fijos:
            col_b1, col_b2 = st.columns([3, 1])
            with col_b1:
                st.write(f"🟢 **{p['nombre']}**")
            with col_b2:
                if st.button("📍 Ir", key=f"btn_ir_{p['id']}"):
                    st.session_state._skip_viewport_sync = True
                    st.session_state.map_center = [p["lat"], p["lon"]]
                    st.session_state.map_zoom = 13
                    st.session_state.ultimas_coordenadas = (p["lat"], p["lon"])
                    st.session_state.ultima_operadora = "Sullair Argentina"
                    st.session_state.ultimo_nombre_area = p["nombre"]
                    st.rerun()

    # --- 5. CONFIGURACIÓN (TEMA, COLOR DEL PINCEL, PALETA) ---
    with st.expander("⚙️ Configuración (Tema & Pincel)", expanded=False):
        st.markdown("**🌓 Tema Visual del Mapa**")
        MAP_THEME_OPTIONS = [
            "Claro (Mapa Corporativo)",
            "Oscuro (Noche Ejecutiva)",
            "Satélite Híbrido (Yacimientos & Rutas HD)",
            "Terreno & Relieve (Topográfico)",
        ]
        if st.session_state.get("map_theme") not in MAP_THEME_OPTIONS:
            st.session_state.map_theme = "Claro (Mapa Corporativo)"

        st.radio(
            "Capa base del mapa:",
            options=MAP_THEME_OPTIONS,
            key="map_theme",
            help="Capas cartográficas de alta resolución (hasta Zoom 20) sin límite de acercamiento.",
        )

        st.markdown("---")
        st.markdown("**🎨 Opciones de Pincel**")
        st.radio(
            "Acción cuando el pincel está activo:",
            options=["🖌️ Pintar / Recolorear", "🧹 Borrar con clic"],
            key="modo_clic_mapa",
            horizontal=True,
        )

        opciones_paleta = (
            list(PALETA_PROFESIONAL.keys())
            + list(st.session_state.paleta_personalizada.keys())
            + ["Color personalizado..."]
        )
        pending_preset = st.session_state.pop("_pending_preset_color", None)
        if pending_preset and pending_preset in opciones_paleta:
            st.session_state.preset_color_pincel = pending_preset
        if st.session_state.get("preset_color_pincel") not in opciones_paleta:
            st.session_state.preset_color_pincel = opciones_paleta[0]

        st.selectbox(
            "Tono profesional:",
            options=opciones_paleta,
            key="preset_color_pincel",
            on_change=on_preset_color_change,
            help="Colores ejecutivos calibrados para cartografía técnica y reportes PDF.",
        )

        if st.session_state.get("preset_color_pincel") == "Color personalizado...":
            cp_key = f"color_picker_pincel_{st.session_state.get('_cp_nonce', 0)}"
            picked_hex = st.color_picker(
                "Elegí tu color personalizado:",
                value=st.session_state.color_activo_hex,
                key=cp_key,
                on_change=on_custom_color_change,
            )
            if picked_hex:
                st.session_state.color_activo_hex = picked_hex

            c_save_n, c_save_b = st.columns([2, 1])
            with c_save_n:
                nombre_tono = st.text_input(
                    "Nombre opcional:",
                    placeholder="Ej: YPF Custom",
                    key="custom_tone_name",
                    label_visibility="collapsed",
                )
            with c_save_b:
                if st.button("💾 Guardar", key="btn_save_custom_tone", use_container_width=True):
                    hex_val = st.session_state.color_activo_hex.upper()
                    label_tono = (nombre_tono or "").strip() or f"Personalizado ({hex_val})"
                    etiqueta_final = label_tono if label_tono.startswith("★") else f"★ {label_tono} ({hex_val})"
                    st.session_state.paleta_personalizada[etiqueta_final] = hex_val
                    destino = _guardar_paleta_personalizada(
                        st.session_state.paleta_personalizada,
                        nuevo_nombre=etiqueta_final,
                        nuevo_hex=hex_val,
                    )
                    st.session_state._pending_preset_color = etiqueta_final
                    st.session_state.ultimo_toast = (
                        f"🎨 Tono guardado en Supabase: {etiqueta_final}"
                        if destino == "supabase"
                        else f"🎨 Tono guardado: {etiqueta_final}"
                    )
                    st.rerun()

    st.divider()

    # --- ADMINISTRACIÓN DE CARTOGRAFÍA (SOLO ADMIN) ---
    if st.session_state.usuario == "admin":
        st.sidebar.markdown("### 🗺️ Administración de Cartografía")
        col_upd, col_rbk = st.sidebar.columns(2)
        with col_upd:
            if st.button("🔄 Actualizar", use_container_width=True, help="Descarga la última versión oficial y guarda un backup"):
                actualizar_datos()
        with col_rbk:
            hay_backup = os.path.exists(BACKUP_DIR) and bool(os.listdir(BACKUP_DIR))
            if st.button("⏪ Rollback", use_container_width=True, disabled=not hay_backup, help="Restaura la versión anterior del mapa"):
                restaurar_backup()
        st.divider()

    st.caption("© 2026 - Desarrollado por Fede García Cendra para Sullair Argentina S.A.")
    st.caption("Consultas a: fcendra@sullair.com.ar")

    if st.button("Cerrar Sesión", use_container_width=True):
        st.session_state.usuario = None
        st.session_state.nombre_usuario = None
        clear_sullapps_sso()
        st.rerun()

# ==============================================================================
# 10. ESTILOS DINÁMICOS Y CONSTRUCCIÓN DEL MAPA FOLIUM
# ==============================================================================
tema_actual = st.session_state.get("map_theme", "Claro (Mapa Corporativo)")
es_modo_oscuro = "Oscuro" in tema_actual or "Satélite" in tema_actual


def estilo_iluminado(feature):
    props = feature.get("properties", {})
    nombre_area = str(props.get(COL_NOMBRE, ""))
    empresa = str(props.get(COL_OPERADORA, ""))

    # 1. Polígonos pintados manualmente (tonos profesionales con borde nítido)
    if nombre_area in st.session_state.areas_pintadas:
        info_pintada = st.session_state.areas_pintadas[nombre_area]
        color_guardado = info_pintada["color"] if isinstance(info_pintada, dict) else info_pintada
        return {
            "fillColor": color_guardado,
            "color": "#F8FAFC" if es_modo_oscuro else "#1E293B",
            "weight": 2.2,
            "fillOpacity": 0.68,
        }

    # 2. Polígonos filtrados o vista general sobria
    iluminar = False
    if st.session_state.area_elegida != "TODAS" and nombre_area == st.session_state.area_elegida:
        iluminar = True
    elif st.session_state.operadora_elegida != "TODAS" and empresa == st.session_state.operadora_elegida:
        iluminar = True
    elif st.session_state.area_elegida == "TODAS" and st.session_state.operadora_elegida == "TODAS":
        if es_modo_oscuro:
            return {"fillColor": "#3B6998", "color": "#7DA2C8", "weight": 1.1, "fillOpacity": 0.25}
        return {"fillColor": "#5B82A6", "color": "#334E68", "weight": 1.0, "fillOpacity": 0.24}

    if iluminar:
        if es_modo_oscuro:
            return {"fillColor": "#2E9E5B", "color": "#ECFDF5", "weight": 2.6, "fillOpacity": 0.62}
        return {"fillColor": "#1B7A43", "color": "#064E3B", "weight": 2.6, "fillOpacity": 0.60}
    else:
        if es_modo_oscuro:
            return {"fillColor": "#334155", "color": "#475569", "weight": 0.8, "fillOpacity": 0.14}
        return {"fillColor": "#CBD5E1", "color": "#94A3B8", "weight": 0.8, "fillOpacity": 0.12}


# Capas cartográficas de alta resolución (Zoom 1 a 20 nativo sin "Map data not yet available")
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

# Mantener location/zoom_start estáticos en folium.Map para que streamlit-folium
# no regenere ni parpadee el iframe en cada rerun; los saltos programáticos
# (búsqueda, filtro o reset) se aplican vía center/zoom de st_folium.
# prefer_canvas=True mejora fluidez y compatibilidad en Android TV y Miracast.
mapa = folium.Map(
    location=CENTRO_DEFECTO,
    zoom_start=7,
    tiles=None,
    max_zoom=20,
    prefer_canvas=True,
)

# CSS global dentro de Leaflet: evitar desborde en tooltips y mejorar compatibilidad TV/Miracast
mapa.get_root().header.add_child(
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
).add_to(mapa)

if usar_filtro_oscuro_css:
    mapa.get_root().header.add_child(
        folium.Element(
            "<style>"
            ".leaflet-tile-pane { filter: invert(100%) hue-rotate(180deg) brightness(95%) contrast(90%); }"
            ".leaflet-container { background: #0f172a !important; }"
            "</style>"
        )
    )

folium.GeoJson(
    gdf_simplificado,
    name="Áreas Concesionadas",
    style_function=estilo_iluminado,
    tooltip=folium.GeoJsonTooltip(
        fields=[COL_NOMBRE, COL_OPERADORA],
        aliases=["🛢️ Área:", "🏢 Operadora:"],
        style=(
            "background-color: #0F172A; color: #F8FAFC; border: 1px solid #38BDF8; border-radius: 6px; padding: 6px 10px; font-family: sans-serif;"
            if es_modo_oscuro
            else "background-color: #FFFFFF; color: #1F2937; border: 1px solid #006837; border-radius: 6px; padding: 6px 10px; font-family: sans-serif;"
        ),
    ),
).add_to(mapa)

_fam_toggles = st.session_state.get("pm_family_toggles") or {f: True for f in FAMILY_NAMES}
_effective_families = [f for f in MOBILE_FAMILY_NAMES if _fam_toggles.get(f, True)]
if flt_familias:
    _effective_families = [f for f in _effective_families if f in flt_familias]
_eff_show_bases = show_sullair_bases and bool(_fam_toggles.get("Base / Logística", True))
_eff_show_facs = show_fixed_facilities and bool(_fam_toggles.get("Planta / Instalación Fija", True))
_eff_show_wh = show_warehouses and bool(_fam_toggles.get("Almacén", True))

_pres_mode = bool(st.session_state.get("pm_presentation_mode", False))

# Filtrar en Python antes de dibujar en Folium (sincroniza mapa + resumen del header + alta performance)
filtered_equipment, filtered_facilities = filter_fleet_and_facilities(
    equipment_list=equipment_all,
    fixed_facilities=fixed_facilities_all,
    show_inactive_or_base=show_inactive_base,
    filter_operadoras=flt_empresas or None,
    filter_yacimientos=flt_yacimientos or None,
    filter_mobile_families=_effective_families,
    filter_fixed_subtypes=flt_fixed_subtypes,
    show_fixed_facilities=_eff_show_facs,
    show_warehouses=_eff_show_wh,
)

add_fleet_and_bases_layers_to_map(
    mapa=mapa,
    sullair_bases=puntos_fijos,
    equipment_list=filtered_equipment,
    gdf_completo=gdf_completo,
    col_nombre=COL_NOMBRE,
    col_operadora=COL_OPERADORA,
    show_sullair_bases=_eff_show_bases,
    show_future_new=show_future_new,
    show_inactive_or_base=True,
    filter_companies=None,
    filter_families=None,
    filter_yacimientos=None,
    fixed_facilities=filtered_facilities,
    show_fixed_facilities=_eff_show_facs,
    show_warehouses=_eff_show_wh,
    active_wms_layers=active_wms_layers,
    layer_control_collapsed=(not _pres_mode),
)

if st.session_state.punto_buscado:
    folium.Marker(
        st.session_state.punto_buscado,
        popup="📍 Punto Buscado",
        icon=folium.Icon(color="red", icon="info-sign"),
    ).add_to(mapa)

ruta_activa = None
if ruta_activa:
    agregar_capa_ruta_logistica(mapa, ruta_activa, nombre="Ruta de Abastecimiento")

# ==============================================================================
# 11. RENDERIZADO, HEADER BRANDING, DISPLAY GMS MÓVIL Y MAPA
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
    f'<img src="data:image/png;base64,{_pm_logo_b64}" alt="PetroMaps" style="height:40px;width:auto;max-height:40px;object-fit:contain;border-radius:8px;flex-shrink:0;" />'
    if _pm_logo_b64
    else '<span style="font-size:1.75rem;">🛢️</span>'
)

_html_export_bytes = mapa.get_root().render().encode("utf-8")

if _pres_mode:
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
                    <div style="font-size:0.78rem;opacity:0.78;">Cuenca Neuquina · Flota en Campo: {len(filtered_equipment)} · Infraestructura Fija: {len(filtered_facilities)}</div>
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )
    with cp2:
        st.download_button(
            "🌐 Descargar HTML",
            data=_html_export_bytes,
            file_name="petromaps_interactivo_sullair.html",
            mime="text/html",
            use_container_width=True,
            key="pres_dl_html",
        )
    with cp3:
        if st.button("✕ Salir", type="primary", use_container_width=True, key="btn_exit_pres"):
            st.session_state["pm_presentation_mode"] = False
            st.rerun()

    render_interactive_family_bar()
    # Render directo vía HTML Canvas (sin puente st_folium) para máxima compatibilidad en Android TV y Miracast
    components.html(_html_export_bytes.decode("utf-8"), height=740, scrolling=False)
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
    total_areas_activas=len(gdf_simplificado),
    areas_pintadas_count=len(st.session_state.areas_pintadas),
)

_nav_options = [
    "🗺️ Mapa Operativo",
    "🤝 Aportar al Mapa",
    f"⚠️ Alertas ({len(alerts_live)})",
]
if st.session_state.usuario == "admin":
    _nav_options.append("⚙️ Administración de Flotas")

_col_nav, _col_pres_btn, _col_html_btn = st.columns([3.4, 1.15, 1.15])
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
with _col_html_btn:
    st.download_button(
        "🌐 Bajar HTML",
        data=_html_export_bytes,
        file_name="petromaps_interactivo_sullair.html",
        mime="text/html",
        use_container_width=True,
        key="top_dl_html",
        help="Descargar mapa interactivo autocontenido con capas offline",
    )

if _active_view == "🤝 Aportar al Mapa":
    render_collaborative_tab(
        current_user_name=st.session_state.get("nombre_usuario") or "Usuario SullApps",
        gdf_completo=gdf_completo,
        extraer_coordenadas_fn=extraer_coordenadas,
        col_nombre=COL_NOMBRE,
        col_operadora=COL_OPERADORA,
    )
    st.stop()
elif _active_view.startswith("⚠️ Alertas"):
    render_alerts_tab(current_user_name=st.session_state.get("nombre_usuario") or "Usuario SullApps")
    st.stop()
elif _active_view == "⚙️ Administración de Flotas" and st.session_state.usuario == "admin":
    render_admin_fleet_tab(
        current_user_name=st.session_state.get("nombre_usuario") or "Admin",
        sullair_bases=puntos_fijos,
        gdf_completo=gdf_completo,
        extraer_coordenadas_fn=extraer_coordenadas,
        col_nombre=COL_NOMBRE,
        col_operadora=COL_OPERADORA,
    )
    st.stop()

render_interactive_family_bar()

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
        f"&nbsp;|&nbsp; 🏢 <b>Operadora:</b> <b>{op}</b> &nbsp;|&nbsp; 🛢️ <b>Área:</b> <b>{area}</b>"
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
        body {{
            margin: 0;
            padding: 0;
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif;
            background: transparent;
            overflow: hidden;
        }}
        .banner {{
            background-color: {bg_color};
            color: {text_color};
            padding: 8px 14px;
            border-radius: 8px;
            border: 1px solid {border_color};
            display: flex;
            align-items: center;
            justify-content: space-between;
            box-sizing: border-box;
            height: 44px;
            gap: 10px;
        }}
        .info-text {{
            font-size: 13.5px;
            line-height: 1.4;
            display: flex;
            align-items: center;
            flex-wrap: nowrap;
            gap: 6px;
            white-space: nowrap;
            overflow: hidden;
            text-overflow: ellipsis;
        }}
        .coords-code {{
            background: rgba(0,0,0,0.07);
            padding: 2px 7px;
            border-radius: 4px;
            font-weight: 600;
            font-size: 13px;
            font-family: monospace;
        }}
        .actions-group {{
            display: flex;
            align-items: center;
            gap: 6px;
            flex-shrink: 0;
        }}
        .btn-copy {{
            background-color: {btn_color};
            color: white;
            border: none;
            padding: 6px 11px;
            border-radius: 6px;
            cursor: pointer;
            font-size: 12.5px;
            font-weight: 600;
            white-space: nowrap;
            transition: all 0.2s ease;
            box-shadow: 0 1px 3px rgba(0,0,0,0.12);
            outline: none;
            text-decoration: none;
            display: inline-flex;
            align-items: center;
            gap: 4px;
        }}
        .btn-copy.secondary {{
            background-color: #ffffff;
            color: {text_color};
            border: 1px solid {border_color};
        }}
        .btn-copy:hover {{
            opacity: 0.92;
            transform: translateY(-1px);
        }}
        @media (max-width: 640px) {{
            .banner {{
                flex-direction: column;
                align-items: flex-start;
                height: auto;
                padding: 8px 10px;
                gap: 6px;
            }}
            .info-text {{
                white-space: normal;
                flex-wrap: wrap;
                font-size: 12.2px;
                line-height: 1.3;
            }}
            .actions-group {{
                width: 100%;
                flex-wrap: wrap;
                gap: 5px;
            }}
            .btn-copy {{
                padding: 5px 9px;
                font-size: 11.8px;
            }}
        }}
    </style>
    </head>
    <body>
    <div class="banner">
        <div class="info-text">
            <span>📍 <b>Coordenadas Activas (GMS):</b></span>
            <span class="coords-code">{gms_texto}</span>
            <span>{info_detalle}</span>
        </div>
        <div class="actions-group">
            <button id="btnCopy" class="btn-copy" type="button" onclick="copyText({gms_json}, 'btnCopy', '📋 Copiar GMS')">
                📋 Copiar GMS
            </button>
            <button id="btnCopyLink" class="btn-copy secondary" type="button" onclick="copyText({gmaps_json}, 'btnCopyLink', '🔗 Link Maps')">
                🔗 Link Maps
            </button>
            <a href="{gmaps_pin_url}" target="_blank" rel="noopener" class="btn-copy secondary" title="Abrir pin exacto en Google Maps">
                🗺️ Maps ↗
            </a>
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
            textarea.style.left = '0';
            textarea.style.top = '0';
            textarea.style.opacity = '0';
            document.body.appendChild(textarea);
            textarea.focus();
            textarea.select();
            textarea.setSelectionRange(0, textarea.value.length);
            success = document.execCommand('copy');
            document.body.removeChild(textarea);
        }} catch (e) {{
            success = false;
        }}
        if (!success && navigator.clipboard && window.isSecureContext) {{
            navigator.clipboard.writeText(text).then(function() {{
                showSuccess(btnId, originalLabel);
            }}).catch(function(err) {{
                console.warn('Clipboard API:', err);
            }});
        }} else if (success) {{
            showSuccess(btnId, originalLabel);
        }}
    }};

    function showSuccess(btnId, originalLabel) {{
        const btn = document.getElementById(btnId);
        if (btn) {{
            btn.innerText = '✅ ¡Copiado!';
            setTimeout(function() {{
                btn.innerText = originalLabel;
            }}, 2000);
        }}
    }}
    </script>
    </body>
    </html>
    """
    components.html(banner_html, height=78)
else:
    st.info(
        "📍 **Coordenadas Activas:** Tocá un área en el mapa, usá el listado rápido inferior o buscá por enlace/coordenadas en el menú lateral."
    )

# Renderizado de Folium sin parpadeo: NO pedir center/zoom en returned_objects
# evita que cada pan o zoom dispare un rerun de Streamlit. Solo enviamos center/zoom
# explícitamente cuando hubo una búsqueda, selección o reset programático.
_folium_kwargs = {
    "key": "mapa_folium",
    "width": None,
    "use_container_width": True,
    "height": 600,
    "returned_objects": ["last_active_drawing", "last_clicked", "last_object_clicked"],
}
if st.session_state.get("_skip_viewport_sync", False):
    _folium_kwargs["center"] = st.session_state.map_center
    _folium_kwargs["zoom"] = st.session_state.map_zoom

_map_ret = st_folium(mapa, **_folium_kwargs)
st.session_state._skip_viewport_sync = False

# Detectar clic sobre cualquier pin de equipo o planta fija para abrir su ficha completa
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

# ==============================================================================
# 12. CONSTRUCTOR INTUITIVO DE LISTADO + EXPORTACIÓN (PNG, PDF, CSV)
# ==============================================================================
st.markdown("---")

todas_areas_catalogo = [a for a in lista_areas if a != "TODAS"]
seleccion_actual_nombres = [a for a in st.session_state.areas_pintadas.keys() if a in todas_areas_catalogo]
multiselect_key = f"ms_listado_areas_{st.session_state.get('_sync_multiselect_nonce', 0)}"

with st.expander(f"📋 Armar Listado de Áreas para Imprimir / Exportar ({len(st.session_state.areas_pintadas)} seleccionadas)", expanded=True):
    st.caption(
        "Elegí áreas directamente desde esta lista (ideal en celular o zonas chicas) o tocá polígonos en el mapa. "
        "Todo lo tildado acá se pinta en el mapa y sale en el reporte PDF/CSV."
    )
    elegidas_ms = st.multiselect(
        "Áreas incluidas en el listado:",
        options=todas_areas_catalogo,
        default=seleccion_actual_nombres,
        key=multiselect_key,
        placeholder="Buscá y tildá áreas para sumar o quitar del listado...",
    )

    if set(elegidas_ms) != set(seleccion_actual_nombres):
        nuevo_dic = {
            k: v for k, v in st.session_state.areas_pintadas.items() if k not in todas_areas_catalogo
        }
        color_pincel_act = st.session_state.get("color_activo_hex", "#2B5B84")
        for nom_a in elegidas_ms:
            if nom_a in st.session_state.areas_pintadas:
                nuevo_dic[nom_a] = st.session_state.areas_pintadas[nom_a]
            else:
                info_a = lookup_areas.get(nom_a, {})
                nuevo_dic[nom_a] = {
                    "color": color_pincel_act,
                    "operadora": info_a.get("operador", "Sin operadora"),
                    "lat": info_a.get("lat"),
                    "lon": info_a.get("lon"),
                    "gms": info_a.get("gms", ""),
                }
        st.session_state.areas_pintadas = nuevo_dic
        st.rerun()

    if st.session_state.areas_pintadas:
        c_list_info, c_list_clr = st.columns([3, 1])
        with c_list_info:
            st.caption("💡 Tip: Para eliminar un área puntual sin usar el mapa, hacé clic en la **×** de su etiqueta arriba.")
        with c_list_clr:
            if st.button("🧹 Vaciar listado", key="btn_vaciar_listado_export", use_container_width=True):
                st.session_state.areas_pintadas = {}
                st.session_state._sync_multiselect_nonce += 1
                st.rerun()

col_exp_title, col_exp_zoom = st.columns([2.2, 1.8])
with col_exp_title:
    st.subheader(f"📥 Exportar Mapa y Reporte ({len(st.session_state.areas_pintadas)} áreas)")
with col_exp_zoom:
    encuadre_export = st.radio(
        "Encuadre al exportar imagen/PDF:",
        options=["Cuenca completa", "Ajustar a áreas seleccionadas"],
        horizontal=True,
        key="radio_encuadre_export",
    )

filas_export = obtener_filas_exportacion()
png_mapa_bytes = generar_imagen_mapa_png(
    gdf=gdf_completo,
    areas_pintadas=st.session_state.areas_pintadas,
    area_elegida=st.session_state.area_elegida,
    operadora_elegida=st.session_state.operadora_elegida,
    puntos_fijos_list=puntos_fijos,
    punto_buscado=st.session_state.punto_buscado,
    es_modo_oscuro=es_modo_oscuro,
    encuadre=encuadre_export,
)
pdf_reporte_bytes = generar_reporte_mapa_pdf(
    png_bytes=png_mapa_bytes,
    filas_detalle=filas_export,
)

# Reutilizar el HTML autocontenido ya renderizado arriba (con LayerControl y tooltips)
c_dl1, c_dl2, c_dl3, c_dl4 = st.columns(4)
with c_dl1:
    st.download_button(
        "🌐 Descargar Mapa Interactivo (HTML)",
        data=_html_export_bytes,
        file_name="petromaps_interactivo_sullair.html",
        mime="text/html",
        use_container_width=True,
        type="primary",
    )
with c_dl2:
    st.download_button(
        "🖼️ Imagen (PNG)",
        data=png_mapa_bytes,
        file_name="petromaps_areas_sullair.png",
        mime="image/png",
        use_container_width=True,
    )
with c_dl3:
    st.download_button(
        "📄 Reporte (PDF)",
        data=pdf_reporte_bytes,
        file_name="reporte_petromaps_sullair.pdf",
        mime="application/pdf",
        use_container_width=True,
    )
with c_dl4:
    df_export = pd.DataFrame(
        [
            {
                "Color_Hex": item.get("color", ""),
                "Area": item.get("area", ""),
                "Operadora": item.get("operadora", ""),
                "Coordenadas_GMS": item.get("gms", ""),
                "Latitud": item.get("lat"),
                "Longitud": item.get("lon"),
            }
            for item in filas_export
        ]
    )
    csv_data = df_export.to_csv(index=False).encode("utf-8")
    st.download_button(
        "📥 Cuadro (CSV)",
        data=csv_data,
        file_name="detalle_areas_seleccionadas.csv",
        mime="text/csv",
        use_container_width=True,
    )

if st.session_state.areas_pintadas:
    filas_html = []
    for nombre, data in st.session_state.areas_pintadas.items():
        color_hex = data.get("color", "#2B5B84")
        operadora = data.get("operadora", "Sin operadora")
        gms = data.get("gms", "")
        lat_val = data.get("lat")
        lon_val = data.get("lon")
        lat_str = f"{float(lat_val):.5f}" if (lat_val is not None and not pd.isna(lat_val)) else "-"
        lon_str = f"{float(lon_val):.5f}" if (lon_val is not None and not pd.isna(lon_val)) else "-"

        color_badge = (
            f'<span style="display:inline-block; width:18px; height:18px; border-radius:50%; '
            f'background-color:{color_hex}; border:1.5px solid #222; vertical-align:middle; '
            f'box-shadow: 0 0 3px rgba(0,0,0,0.3);" title="{color_hex}"></span>'
        )

        filas_html.append(
            {
                "Color": color_badge,
                "Área / Locación": f"<b>{nombre}</b>",
                "Operadora": operadora,
                "Coordenadas (GMS)": f"<code>{gms}</code>",
                "Latitud": lat_str,
                "Longitud": lon_str,
            }
        )

    df_html = pd.DataFrame(filas_html)
    raw_html_table = df_html.to_html(escape=False, index=False)

    styled_table = f"""
    <div style="overflow-x: auto; border: 1px solid rgba(128, 128, 128, 0.2); border-radius: 8px; margin-top: 12px; margin-bottom: 20px;">
        <style>
            .tabla-detalle {{
                width: 100%;
                border-collapse: collapse;
                font-family: inherit;
                font-size: 0.95rem;
            }}
            .tabla-detalle th {{
                background-color: rgba(0, 104, 55, 0.10);
                padding: 10px 14px;
                text-align: left;
                border-bottom: 2px solid rgba(0, 104, 55, 0.25);
                font-weight: 600;
            }}
            .tabla-detalle td {{
                padding: 10px 14px;
                border-bottom: 1px solid rgba(128, 128, 128, 0.15);
                vertical-align: middle;
            }}
            .tabla-detalle tr:hover {{
                background-color: rgba(0, 104, 55, 0.04);
            }}
        </style>
        {raw_html_table.replace('<table border="1" class="dataframe">', '<table class="tabla-detalle">')}
    </div>
    """
    st.markdown(styled_table, unsafe_allow_html=True)
