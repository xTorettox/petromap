"""
PetroMaps — Componentes UI para Capas de Flotas, Mapa Colaborativo,
Alertas de Permanencia y Panel de Administración.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any, Callable, Dict, List, Optional

import folium
import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

from .fleet_store import (
    SUPABASE_SQL_SCHEMA,
    delete_company,
    delete_equipment,
    delete_fixed_facility,
    load_all_sullair_bases,
    load_companies,
    load_equipment,
    load_fixed_facilities,
    load_sync_meta,
    migrate_and_classify_fixed_facilities,
    promote_equipment_next_to_current,
    save_sullair_bases,
    upsert_company,
    upsert_equipment,
    upsert_fixed_facility,
)
from .geo_helpers import (
    EQUIPMENT_FAMILIES,
    FAMILY_NAMES,
    FIXED_FACILITY_TYPES,
    MOBILE_FAMILY_NAMES,
    build_author_avatar_html,
    build_gmaps_directions_url,
    build_pin_popup_html,
    build_pin_tooltip_html,
    build_svg_pin_icon,
    compute_staleness_alerts,
    get_base_coords_from_list,
    get_canonical_company_catalog,
    haversine_km,
    normalize_company_name,
    resolve_area_operadora,
)
from .gis_facilities_sync import (
    NACION_CONCESIONES_DIRECT_ZIP_URL,
    NACION_RES319_DIRECT_CSV_URL,
    WMS_NEUQUEN_LAYERS,
    WMS_NEUQUEN_URL,
    import_nacion_facilities_from_file,
    sanitize_all_stored_facilities,
    sync_gis_facilities,
    sync_national_areas_cuenca_neuquina,
)
from .hp_kml_sync import HP_KML_URL, sync_hp_kml_to_store
from .dbsmartfleet_sync import (
    _load_snapshot as _load_dbsf_snapshot,
    fetch_dbsmartfleet_vehicles,
    get_dbsmartfleet_config,
    get_dbsmartfleet_credentials,
    is_dbsmartfleet_enabled,
    load_dbsmartfleet_status,
    set_dbsmartfleet_config,
)
try:
    from sullapps_ui import track_sullapps_event
except Exception:
    def track_sullapps_event(*args, **kwargs):
        pass
from .salesforce_import import import_companies_from_salesforce_file
from .sullair_go import SullairGoConnector


def render_interactive_family_bar() -> Dict[str, bool]:
    """
    Bullets interactivos de referencia: permite activar/desactivar cada familia
    de ítems en el mapa con un solo clic.
    """
    if "pm_family_toggles" not in st.session_state:
        st.session_state["pm_family_toggles"] = {fam: True for fam in FAMILY_NAMES}
    toggles: Dict[str, bool] = st.session_state["pm_family_toggles"]
    for fam in FAMILY_NAMES:
        toggles.setdefault(fam, True)

    short_labels = {
        "Perforador (RIG)": "Perforador",
        "Set de Fractura": "Fractura",
        "Equipo de Pulling": "Pulling",
        "Coiled Tubing": "Coiled Tubing",
        "Wireline": "Wireline",
        "Workover": "Workover",
        "Equipo Sullair": "Sullair",
        "Base / Logística": "Bases",
        "Planta / Instalación Fija": "Plantas Fijas",
        "Almacén": "Almacenes",
    }
    dot_icons = {
        "Perforador (RIG)": "🔵",
        "Set de Fractura": "🔴",
        "Equipo de Pulling": "🟠",
        "Coiled Tubing": "🟢",
        "Wireline": "🟣",
        "Workover": "🔷",
        "Equipo Sullair": "🟩",
        "Base / Logística": "🏢",
        "Planta / Instalación Fija": "🏭",
        "Almacén": "📦",
    }

    cols = st.columns(len(FAMILY_NAMES))
    for idx, fam in enumerate(FAMILY_NAMES):
        is_on = bool(toggles.get(fam, True))
        lbl = f"{dot_icons.get(fam, '●') if is_on else '○'} {short_labels.get(fam, fam)}"
        with cols[idx]:
            if st.button(
                lbl,
                key=f"fam_bullet_{idx}",
                type="primary" if is_on else "secondary",
                use_container_width=True,
                help=f"Clic para {'ocultar' if is_on else 'mostrar'} {fam} en el mapa",
            ):
                toggles[fam] = not is_on
                st.session_state["pm_family_toggles"] = toggles
                st.rerun()
    return toggles


def render_icon_legend_strip() -> None:
    """Renderiza una leyenda compacta con los 8 tipos de equipo y sus colores oficiales."""
    chips = []
    for fam, meta in EQUIPMENT_FAMILIES.items():
        chips.append(
            f'<span style="display:inline-flex;align-items:center;gap:5px;padding:3px 9px;border-radius:999px;'
            f'background:{meta["color"]}18;border:1px solid {meta["color"]}66;font-size:0.74rem;font-weight:700;">'
            f'<span style="width:10px;height:10px;border-radius:50%;background:{meta["color"]};display:inline-block;"></span>'
            f'{fam}</span>'
        )
    st.markdown(
        '<div style="display:flex;flex-wrap:wrap;gap:6px;margin:4px 0 10px 0;">' + "".join(chips) + "</div>",
        unsafe_allow_html=True,
    )


def _resolve_live_author_avatar(autor: str, saved_avatar: str, saved_color: str) -> tuple[str, str]:
    """Si el registro no tiene avatar guardado pero pertenece al usuario activo en sesión SSO, usa su foto viva."""
    av = str(saved_avatar or "").strip()
    col = str(saved_color or "").strip()
    if av:
        return av, col
    sso_p = st.session_state.get("_sullapps_sso_payload") or {}
    curr_name = str(sso_p.get("display_name") or st.session_state.get("nombre_usuario") or "").strip().lower()
    if curr_name and str(autor or "").strip().lower() == curr_name:
        return str(sso_p.get("avatar_url") or ""), str(sso_p.get("avatar_color") or col)
    return av, col


def filter_fleet_and_facilities(
    equipment_list: List[Dict[str, Any]],
    fixed_facilities: List[Dict[str, Any]],
    show_mobile_fleet: bool = True,
    show_inactive_or_base: bool = False,
    filter_operadoras: Optional[List[str]] = None,
    filter_yacimientos: Optional[List[str]] = None,
    filter_mobile_families: Optional[List[str]] = None,
    filter_fixed_subtypes: Optional[List[str]] = None,
    show_fixed_manual: bool = True,
    show_fixed_gis: bool = False,
    area_provincia_map: Optional[Dict[str, str]] = None,
    filter_provincias: Optional[List[str]] = None,
) -> tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """
    Aplica todos los filtros activos en Python (antes de dibujar en Folium) para que
    tanto el mapa como los badges desglosables del header reflejen exactamente el mismo universo.
    Al abrir: Flota móvil ON, Instalaciones manuales ON, GIS masivo OFF (se activa si el usuario
    enciende el toggle o filtra explícitamente una operadora/yacimiento).
    """
    op_set = set()
    for s in (filter_operadoras or []):
        if s:
            op_set.add(s.strip().lower())
            cn = normalize_company_name(s).lower()
            if cn:
                op_set.add(cn)
    yac_set = {s.strip().lower() for s in (filter_yacimientos or []) if s}
    prov_set = {s.strip().lower() for s in (filter_provincias or []) if s}
    fam_set = set(filter_mobile_families) if filter_mobile_families is not None else None
    sub_set = set(filter_fixed_subtypes) if filter_fixed_subtypes is not None else None
    ap_map = area_provincia_map or {}

    def _matches_prov(rec: Dict[str, Any]) -> bool:
        if not prov_set:
            return True
        yac_k = str(rec.get("yacimiento") or "").strip().lower()
        p = str(ap_map.get(yac_k) or "").strip().lower()
        if p:
            return p in prov_set
        lat = rec.get("lat")
        lon = rec.get("lon")
        if lat is not None and lon is not None:
            lat_f, lon_f = float(lat), float(lon)
            if lat_f > -37.25:
                inferred = "mendoza" if lon_f < -68.4 else "la pampa"
            elif lon_f > -68.05 and lat_f < -37.5:
                inferred = "río negro"
            else:
                inferred = "neuquén"
            return inferred in prov_set
        return True

    filt_eq: List[Dict[str, Any]] = []
    if show_mobile_fleet:
        for eq in equipment_list or []:
            if not eq.get("visible", True):
                continue
            estado = str(eq.get("estado") or "activo").lower()
            if not show_inactive_or_base and estado in ("inactivo", "en_base"):
                continue
            fam = str(eq.get("familia") or "Perforador (RIG)").strip()
            if fam_set is not None and fam not in fam_set:
                continue
            emp_raw = str(eq.get("empresa") or "").strip()
            op_raw = str(eq.get("operadora") or "").strip()
            emp_low = emp_raw.lower()
            op_low = op_raw.lower()
            emp_can = normalize_company_name(emp_raw).lower()
            op_can = normalize_company_name(op_raw).lower()
            if op_set and (emp_low not in op_set and op_low not in op_set and emp_can not in op_set and op_can not in op_set):
                continue
            yac_low = str(eq.get("yacimiento") or "").strip().lower()
            if yac_set and yac_low not in yac_set:
                continue
            if not _matches_prov(eq):
                continue
            filt_eq.append(eq)

    # Si el usuario filtró explícitamente por operadora o yacimiento, incluir GIS aunque el toggle global esté apagado
    effective_gis = show_fixed_gis or bool(op_set) or bool(yac_set)

    filt_fac: List[Dict[str, Any]] = []
    for fac in fixed_facilities or []:
        if not fac.get("visible", True):
            continue
        if fac.get("lat") is None or fac.get("lon") is None:
            continue
        src = str(fac.get("fuente_datos") or "manual").strip().lower()
        is_manual = (src == "manual")
        if is_manual and not show_fixed_manual:
            continue
        if not is_manual and not effective_gis:
            continue
        ftipo = str(fac.get("tipo") or "Otra Instalación Fija").strip()
        if sub_set is not None and ftipo not in sub_set:
            continue
        emp_raw = str(fac.get("empresa") or "").strip()
        op_raw = str(fac.get("operadora") or "").strip()
        emp_low = emp_raw.lower()
        op_low = op_raw.lower()
        emp_can = normalize_company_name(emp_raw).lower()
        op_can = normalize_company_name(op_raw).lower()
        if op_set and (emp_low not in op_set and op_low not in op_set and emp_can not in op_set and op_can not in op_set):
            continue
        yac_low = str(fac.get("yacimiento") or "").strip().lower()
        if yac_set and yac_low not in yac_set:
            continue
        if not _matches_prov(fac):
            continue
        filt_fac.append(fac)

    return filt_eq, filt_fac


def render_header_summary_popovers(
    filtered_equipment: List[Dict[str, Any]],
    filtered_facilities: List[Dict[str, Any]],
    total_areas_activas: int,
    areas_pintadas_count: int,
    dbsmartfleet_vehicles: Optional[List[Dict[str, Any]]] = None,
) -> None:
    """
    Renderiza los indicadores limpios y desglosables del header:
    - 3 columnas cuando Flota Sullair está apagada/deshabilitada:
      1. Equipos activos registrados
      2. Infraestructura Fija
      3. Áreas
    - 4 columnas cuando Flota Sullair (dbSmartFleet) está activa, sumando su popover dedicado.
    """
    has_dbsf_col = dbsmartfleet_vehicles is not None
    if has_dbsf_col:
        c_b1, c_dbsf, c_b2, c_b3 = st.columns(4)
    else:
        c_b1, c_b2, c_b3 = st.columns(3)
        c_dbsf = None

    # 1. EQUIPOS ACTIVOS REGISTRADOS
    with c_b1:
        with st.popover(f"Equipos activos registrados: {len(filtered_equipment)}", use_container_width=True):
            st.markdown("**Desglose por tipo de equipo móvil**")
            if not filtered_equipment:
                st.caption("Sin equipos móviles visibles con los filtros actuales.")
            else:
                by_fam: Dict[str, int] = {}
                by_src = {"Manual / Colaborativo": 0, "H&P (KML)": 0}
                for e in filtered_equipment:
                    f = str(e.get("familia") or "Otro")
                    by_fam[f] = by_fam.get(f, 0) + 1
                    src = str(e.get("source") or "manual").lower()
                    if src == "hp_kml" or "helmerich" in str(e.get("empresa") or "").lower():
                        by_src["H&P (KML)"] += 1
                    else:
                        by_src["Manual / Colaborativo"] += 1
                for k, v in sorted(by_fam.items(), key=lambda x: (-x[1], x[0])):
                    st.markdown(f"- **{k}:** {v}")
                st.markdown("---")
                st.markdown("**Por origen**")
                for k, v in by_src.items():
                    if v > 0:
                        st.markdown(f"- {k}: **{v}**")

    # 1B. FLOTA SULLAIR (DEDICADO CUANDO ESTÁ ACTIVA)
    if has_dbsf_col and c_dbsf is not None:
        dbsf_list = dbsmartfleet_vehicles or []
        with c_dbsf:
            with st.popover(f"Flota Sullair: {len(dbsf_list)}", use_container_width=True):
                st.markdown("**Flota Sullair en Vivo (dbSmartFleet)**")
                if not dbsf_list:
                    st.caption("Sin equipos Sullair visibles con los filtros actuales.")
                else:
                    n_alq = sum(1 for v in dbsf_list if v.get("is_rented"))
                    n_disp = len(dbsf_list) - n_alq
                    n_on = sum(1 for v in dbsf_list if v.get("engine_on"))
                    n_off = len(dbsf_list) - n_on
                    n_alr = sum(1 for v in dbsf_list if v.get("service_alert"))

                    st.markdown("**Estado comercial**")
                    st.markdown(f"- Alquilados / Facturando: **{n_alq}**")
                    st.markdown(f"- Disponibles / Base: **{n_disp}**")

                    st.markdown("---")
                    st.markdown("**Estado operativo**")
                    st.markdown(f"- Motor ON: **{n_on}** · Motor OFF: **{n_off}**")
                    st.markdown(f"- Con alerta de service: **{n_alr}**")

                    by_cli: Dict[str, int] = {}
                    by_mod: Dict[str, int] = {}
                    for v in dbsf_list:
                        cli_v = str(v.get("client_canonical") or normalize_company_name(str(v.get("client_description") or ""))).strip()
                        if cli_v:
                            by_cli[cli_v] = by_cli.get(cli_v, 0) + 1
                        mod_v = f"{v.get('brand_description', '')} {v.get('model_name', '')}".strip()
                        if mod_v:
                            by_mod[mod_v] = by_mod.get(mod_v, 0) + 1

                    if by_cli:
                        st.markdown("---")
                        st.markdown("**Top clientes en vista**")
                        for k, cnt in sorted(by_cli.items(), key=lambda x: (-x[1], x[0]))[:5]:
                            st.markdown(f"- {k}: **{cnt}**")
                    if by_mod:
                        st.markdown("---")
                        st.markdown("**Top marcas / modelos**")
                        for k, cnt in sorted(by_mod.items(), key=lambda x: (-x[1], x[0]))[:5]:
                            st.markdown(f"- {k}: **{cnt}**")

    # 2. INFRAESTRUCTURA FIJA
    with c_b2:
        with st.popover(f"Infraestructura Fija: {len(filtered_facilities)}", use_container_width=True):
            st.markdown("**Desglose por subtipo de instalación**")
            if not filtered_facilities:
                st.caption("Sin instalaciones fijas visibles con los filtros actuales.")
            else:
                by_sub: Dict[str, int] = {}
                by_src = {"Manual": 0, "Neuquén GIS": 0, "Nación (CKAN / Res. 319)": 0}
                for f in filtered_facilities:
                    t = str(f.get("tipo") or "Otra Instalación Fija")
                    by_sub[t] = by_sub.get(t, 0) + 1
                    src = str(f.get("fuente_datos") or "manual").lower()
                    if src == "wfs_neuquen":
                        by_src["Neuquén GIS"] += 1
                    elif src in ("ckan_nacion", "wfs_nacion"):
                        by_src["Nación (CKAN / Res. 319)"] += 1
                    else:
                        by_src["Manual"] += 1
                for k, v in sorted(by_sub.items(), key=lambda x: (-x[1], x[0])):
                    st.markdown(f"- **{k}:** {v}")
                st.markdown("---")
                st.markdown("**Por origen**")
                for k, v in by_src.items():
                    if v > 0:
                        st.markdown(f"- {k}: **{v}**")

    # 3. ÁREAS
    with c_b3:
        with st.popover(f"Áreas: {total_areas_activas}", use_container_width=True):
            st.markdown("**Áreas hidrocarburíferas**")
            st.markdown(f"- Áreas en vista actual: **{total_areas_activas}**")
            st.markdown(f"- Áreas destacadas por selección: **{areas_pintadas_count}**")


def add_fleet_and_bases_layers_to_map(
    mapa: folium.Map,
    sullair_bases: List[Dict[str, Any]],
    equipment_list: List[Dict[str, Any]],
    gdf_completo=None,
    col_nombre: str = "nombre",
    col_operadora: str = "operador",
    show_sullair_bases: bool = True,
    show_sullair_nacional: bool = False,
    show_future_new: bool = False,
    show_inactive_or_base: bool = False,
    filter_companies: Optional[List[str]] = None,
    filter_families: Optional[List[str]] = None,
    filter_yacimientos: Optional[List[str]] = None,
    fixed_facilities: Optional[List[Dict[str, Any]]] = None,
    show_fixed_facilities: bool = True,
    show_warehouses: bool = True,
    active_wms_layers: Optional[List[str]] = None,
    layer_control_collapsed: bool = True,
    add_layer_control: bool = True,
) -> None:
    """
    Agrega al mapa Folium:
    1. Capas independientes de Bases Sullair: Cuenca Neuquina (ON) y Resto del País (OFF por defecto).
    2. Una capa por cada Empresa (tratando a H&P igual que a cualquier otra empresa).
    3. Capa independiente 'Próximas Locaciones (NEW)' con estilo visual diferenciado.
    4. Capas independientes de Plantas Fijas y Almacenes.
    5. Capas WMS oficiales de Neuquén (apagadas por defecto).
    6. LayerControl interactivo (se conserva 100% en la exportación HTML offline).
    """
    bases_nqn = [b for b in (sullair_bases or []) if str(b.get("region") or "Cuenca Neuquina") == "Cuenca Neuquina"]
    bases_pais = [b for b in (sullair_bases or []) if str(b.get("region") or "Cuenca Neuquina") != "Cuenca Neuquina"]

    def _add_base_marker(pf: Dict[str, Any], target_fg: folium.FeatureGroup) -> None:
        try:
            lat = float(pf["lat"])
            lon = float(pf["lon"])
        except (KeyError, TypeError, ValueError):
            return
        yac, op = resolve_area_operadora(lat, lon, gdf_completo, col_nombre, col_operadora)
        det = str(pf.get("direccion") or pf.get("coords_raw") or "")
        tt = build_pin_tooltip_html(
            title=str(pf.get("nombre", "Base Sullair")),
            empresa="Sullair Argentina",
            familia="Base / Logística",
            subtipo_display=str(pf.get("categoria", "Base Sullair")),
            lat=lat,
            lon=lon,
            sullair_bases=sullair_bases,
            estado="activo",
            yacimiento=yac or str(pf.get("region", "Argentina")),
            operadora=op or "Sullair Argentina S.A.",
            detalles=det,
        )
        pop = build_pin_popup_html(
            title=str(pf.get("nombre", "Base Sullair")),
            empresa="Sullair Argentina",
            familia="Base / Logística",
            subtipo_display=str(pf.get("categoria", "Base Sullair")),
            lat=lat,
            lon=lon,
            sullair_bases=sullair_bases,
            estado="activo",
            yacimiento=yac or str(pf.get("region", "Argentina")),
            operadora=op or "Sullair Argentina S.A.",
            detalles=det,
        )
        folium.Marker(
            location=[lat, lon],
            tooltip=folium.Tooltip(tt, sticky=True),
            popup=folium.Popup(pop, max_width=350),
            icon=build_svg_pin_icon("Base / Logística", is_future=False, estado="activo", label_badge=str(pf.get("nombre", ""))[:16]),
        ).add_to(target_fg)

    if bases_nqn:
        fg_sullair_nqn = folium.FeatureGroup(name=f"🏢 Bases Sullair — Cuenca Neuquina ({len(bases_nqn)})", show=show_sullair_bases)
        for pf in bases_nqn:
            _add_base_marker(pf, fg_sullair_nqn)
        fg_sullair_nqn.add_to(mapa)

    if bases_pais:
        fg_sullair_pais = folium.FeatureGroup(name=f"🇦🇷 Bases Sullair — Resto del País ({len(bases_pais)})", show=show_sullair_nacional)
        for pf in bases_pais:
            _add_base_marker(pf, fg_sullair_pais)
        fg_sullair_pais.add_to(mapa)

    # 2. Filtrar equipos según controles del sidebar
    comp_set = set(filter_companies) if filter_companies else None
    fam_set = set(filter_families) if filter_families else None
    yac_set = set(filter_yacimientos) if filter_yacimientos else None

    by_company: Dict[str, List[Dict[str, Any]]] = {}
    future_items: List[Dict[str, Any]] = []

    for eq in equipment_list or []:
        if not eq.get("visible", True):
            continue
        estado = str(eq.get("estado") or "activo").lower()
        if not show_inactive_or_base and estado in ("inactivo", "en_base"):
            continue

        empresa = str(eq.get("empresa") or "Sin Empresa").strip()
        familia = str(eq.get("familia") or "Perforador (RIG)").strip()
        yac = str(eq.get("yacimiento") or "").strip()

        if comp_set is not None and empresa not in comp_set:
            continue
        if fam_set is not None and familia not in fam_set:
            continue
        if yac_set is not None and yac not in yac_set:
            continue

        if eq.get("lat") is not None and eq.get("lon") is not None:
            by_company.setdefault(empresa, []).append(eq)

        if eq.get("next_lat") is not None and eq.get("next_lon") is not None:
            future_items.append(eq)

    # 3. Una capa FeatureGroup por cada Empresa (H&P idéntica a Nabors, Halliburton, etc.)
    for empresa in sorted(by_company.keys(), key=lambda s: s.lower()):
        fg_emp = folium.FeatureGroup(name=f"🛢️ {empresa} ({len(by_company[empresa])})", show=True)
        for eq in by_company[empresa]:
            lat = float(eq["lat"])
            lon = float(eq["lon"])
            yac = str(eq.get("yacimiento") or "").strip()
            op = str(eq.get("operadora") or "").strip()
            if not yac or not op:
                r_yac, r_op = resolve_area_operadora(lat, lon, gdf_completo, col_nombre, col_operadora)
                yac = yac or r_yac
                op = op or r_op

            familia = str(eq.get("familia") or "Perforador (RIG)")
            estado = str(eq.get("estado") or "activo")
            nombre = str(eq.get("nombre") or "Equipo")

            eq_autor = str(eq.get("autor") or "")
            eq_av, eq_col = _resolve_live_author_avatar(eq_autor, str(eq.get("autor_avatar") or ""), str(eq.get("autor_color") or ""))

            tt = build_pin_tooltip_html(
                title=nombre,
                empresa=empresa,
                familia=familia,
                lat=lat,
                lon=lon,
                sullair_bases=sullair_bases,
                estado=estado,
                is_future=False,
                yacimiento=yac,
                operadora=op,
                extras=eq.get("extras") or [],
                detalles=str(eq.get("detalles") or ""),
                autor=eq_autor,
                updated_at=str(eq.get("updated_at") or ""),
                autor_avatar=eq_av,
                autor_color=eq_col,
            )
            pop = build_pin_popup_html(
                title=nombre,
                empresa=empresa,
                familia=familia,
                lat=lat,
                lon=lon,
                sullair_bases=sullair_bases,
                estado=estado,
                is_future=False,
                yacimiento=yac,
                operadora=op,
                extras=eq.get("extras") or [],
                detalles=str(eq.get("detalles") or ""),
                autor=eq_autor,
                updated_at=str(eq.get("updated_at") or ""),
                autor_avatar=eq_av,
                autor_color=eq_col,
            )
            folium.Marker(
                location=[lat, lon],
                tooltip=folium.Tooltip(tt, sticky=True),
                popup=folium.Popup(pop, max_width=360),
                icon=build_svg_pin_icon(familia, is_future=False, estado=estado, label_badge=nombre),
            ).add_to(fg_emp)
        fg_emp.add_to(mapa)

    # 4. Capa independiente para Próximas Locaciones (NEW)
    if future_items:
        fg_new = folium.FeatureGroup(name=f"📌 Próximas Locaciones NEW ({len(future_items)})", show=show_future_new)
        for eq in future_items:
            nlat = float(eq["next_lat"])
            nlon = float(eq["next_lon"])
            nyac = str(eq.get("next_yacimiento") or "").strip()
            nop = str(eq.get("next_operadora") or "").strip()
            if not nyac or not nop:
                r_yac, r_op = resolve_area_operadora(nlat, nlon, gdf_completo, col_nombre, col_operadora)
                nyac = nyac or r_yac
                nop = nop or r_op

            familia = str(eq.get("familia") or "Perforador (RIG)")
            empresa = str(eq.get("empresa") or "Sin Empresa")
            title_new = str(eq.get("next_label") or f"{eq.get('nombre', 'Equipo')} - NEW")
            next_start = str(eq.get("next_start_date") or "").strip()

            tt = build_pin_tooltip_html(
                title=title_new,
                empresa=empresa,
                familia=familia,
                lat=nlat,
                lon=nlon,
                sullair_bases=sullair_bases,
                estado="activo",
                is_future=True,
                yacimiento=nyac,
                operadora=nop,
                extras=eq.get("extras") or [],
                detalles=str(eq.get("detalles") or ""),
                autor=str(eq.get("autor") or ""),
                updated_at=str(eq.get("updated_at") or ""),
                next_start_date=next_start,
            )
            pop = build_pin_popup_html(
                title=title_new,
                empresa=empresa,
                familia=familia,
                lat=nlat,
                lon=nlon,
                sullair_bases=sullair_bases,
                estado="activo",
                is_future=True,
                yacimiento=nyac,
                operadora=nop,
                extras=eq.get("extras") or [],
                detalles=str(eq.get("detalles") or ""),
                autor=str(eq.get("autor") or ""),
                updated_at=str(eq.get("updated_at") or ""),
                next_start_date=next_start,
            )
            folium.Marker(
                location=[nlat, nlon],
                tooltip=folium.Tooltip(tt, sticky=True),
                popup=folium.Popup(pop, max_width=360),
                icon=build_svg_pin_icon(familia, is_future=True, estado="activo"),
            ).add_to(fg_new)

            # Línea punteada conectando ubicación actual -> próxima locación NEW
            if eq.get("lat") is not None and eq.get("lon") is not None:
                dtm_lbl = f"Próximo DTM: {eq.get('nombre', '')} → NEW"
                if next_start:
                    try:
                        dtm_lbl += f" (est. {datetime.fromisoformat(next_start[:10]).strftime('%d/%m/%Y')})"
                    except Exception:
                        dtm_lbl += f" (est. {next_start})"
                folium.PolyLine(
                    locations=[[float(eq["lat"]), float(eq["lon"])], [nlat, nlon]],
                    color="#F59E0B",
                    weight=2.2,
                    opacity=0.8,
                    dash_array="6, 6",
                    tooltip=dtm_lbl,
                ).add_to(fg_new)
        fg_new.add_to(mapa)

    # 5. Capas independientes: Plantas Fijas e Instalaciones Operativas + Almacenes
    visible_facs = [f for f in (fixed_facilities or []) if f.get("visible", True) and f.get("lat") is not None and f.get("lon") is not None]
    warehouses = [f for f in visible_facs if str(f.get("tipo") or "").strip() == "Almacén"]
    other_facs = [f for f in visible_facs if str(f.get("tipo") or "").strip() != "Almacén"]

    def _add_fac_marker(fac: Dict[str, Any], target_fg: folium.FeatureGroup) -> None:
        flat = float(fac["lat"])
        flon = float(fac["lon"])
        fyac = str(fac.get("yacimiento") or "").strip()
        fop = str(fac.get("operadora") or "").strip()
        if not fyac or not fop:
            r_yac, r_op = resolve_area_operadora(flat, flon, gdf_completo, col_nombre, col_operadora)
            fyac = fyac or r_yac
            fop = fop or r_op

        ftipo = str(fac.get("tipo") or "Otra Instalación Fija").strip()
        femp = str(fac.get("empresa") or fop or "Operadora")
        fnom = str(fac.get("nombre") or "Instalación Fija")
        fac_autor = str(fac.get("autor") or "")
        fac_av, fac_col = _resolve_live_author_avatar(fac_autor, str(fac.get("autor_avatar") or ""), str(fac.get("autor_color") or ""))

        icon_fam = "Almacén" if ftipo == "Almacén" else ("Base / Logística" if ftipo == "Base Operativa / Logística" else "Planta / Instalación Fija")
        det_clean = str(fac.get("detalles") or "").strip()

        tt = build_pin_tooltip_html(
            title=fnom,
            empresa=femp,
            familia=icon_fam,
            subtipo_display=ftipo,
            lat=flat,
            lon=flon,
            sullair_bases=sullair_bases,
            estado="activo",
            is_future=False,
            yacimiento=fyac,
            operadora=fop or femp,
            extras=fac.get("extras") or [],
            detalles=det_clean,
            autor=fac_autor,
            updated_at=str(fac.get("updated_at") or ""),
            autor_avatar=fac_av,
            autor_color=fac_col,
        )
        pop = build_pin_popup_html(
            title=fnom,
            empresa=femp,
            familia=icon_fam,
            subtipo_display=ftipo,
            lat=flat,
            lon=flon,
            sullair_bases=sullair_bases,
            estado="activo",
            is_future=False,
            yacimiento=fyac,
            operadora=fop or femp,
            extras=fac.get("extras") or [],
            detalles=det_clean,
            autor=fac_autor,
            updated_at=str(fac.get("updated_at") or ""),
            autor_avatar=fac_av,
            autor_color=fac_col,
        )
        folium.Marker(
            location=[flat, flon],
            tooltip=folium.Tooltip(tt, sticky=True),
            popup=folium.Popup(pop, max_width=360),
            icon=build_svg_pin_icon(icon_fam, is_future=False, estado="activo", label_badge=fnom[:14]),
        ).add_to(target_fg)

    if other_facs:
        fg_fac = folium.FeatureGroup(name=f"🏭 Plantas Fijas / Instalaciones ({len(other_facs)})", show=show_fixed_facilities)
        for fac in other_facs:
            _add_fac_marker(fac, fg_fac)
        fg_fac.add_to(mapa)

    if warehouses:
        fg_alm = folium.FeatureGroup(name=f"📦 Almacenes ({len(warehouses)})", show=show_warehouses)
        for fac in warehouses:
            _add_fac_marker(fac, fg_alm)
        fg_alm.add_to(mapa)

    # 6. Capas opcionales livianas WMS de Neuquén (apagadas por defecto, transparent=True, PNG)
    selected_wms = set(active_wms_layers or [])
    for wms_cfg in WMS_NEUQUEN_LAYERS:
        is_on = wms_cfg["layer"] in selected_wms
        folium.WmsTileLayer(
            url=WMS_NEUQUEN_URL,
            name=f"WMS · {wms_cfg['label']}",
            layers=wms_cfg["layer"],
            fmt="image/png",
            transparent=True,
            overlay=True,
            control=True,
            show=is_on,
            attr="Subsecretaría de Hidrocarburos de Neuquén",
        ).add_to(mapa)

    if add_layer_control:
        folium.LayerControl(position="topright", collapsed=layer_control_collapsed).add_to(mapa)


def find_pin_by_coords(
    lat: float,
    lon: float,
    equipment_list: List[Dict[str, Any]],
    fixed_facilities: List[Dict[str, Any]],
    max_km: float = 0.08,
) -> Optional[Dict[str, Any]]:
    """Identifica qué equipo o planta fija corresponde al pin clickeado en el mapa."""
    best: Optional[Dict[str, Any]] = None
    best_dist = max_km

    for eq in equipment_list or []:
        if eq.get("lat") is not None and eq.get("lon") is not None:
            d = haversine_km(lat, lon, float(eq["lat"]), float(eq["lon"]))
            if d <= best_dist:
                best_dist = d
                best = {"kind": "equipment", "id": eq["id"], "is_future": False}
        if eq.get("next_lat") is not None and eq.get("next_lon") is not None:
            d_n = haversine_km(lat, lon, float(eq["next_lat"]), float(eq["next_lon"]))
            if d_n <= best_dist:
                best_dist = d_n
                best = {"kind": "equipment", "id": eq["id"], "is_future": True}

    for fac in fixed_facilities or []:
        if fac.get("lat") is not None and fac.get("lon") is not None:
            d_f = haversine_km(lat, lon, float(fac["lat"]), float(fac["lon"]))
            if d_f <= best_dist:
                best_dist = d_f
                best = {"kind": "facility", "id": fac["id"], "is_future": False}

    return best


def render_selected_pin_panel(
    pin_ref: Dict[str, Any],
    current_user_name: str,
    is_admin: bool,
    sullair_bases: List[Dict[str, Any]],
    gdf_completo,
    extraer_coordenadas_fn: Callable,
    col_nombre: str = "nombre",
    col_operadora: str = "operador",
) -> None:
    """
    Ficha completa interactiva al hacer clic sobre un pin del mapa:
    - Muestra detalle completo, distancias, otras empresas/servicios y autor con avatar.
    - Permite a cualquier usuario agregar servicios/empresas adicionales a la locación.
    - Permite editar directamente (o confirmar DTM NEW->Actual) si es propio o Admin,
      o enviar una sugerencia de cambio si pertenece a otro autor.
    """
    kind = pin_ref.get("kind")
    pid = pin_ref.get("id")
    item = None
    if kind == "equipment":
        item = next((x for x in load_equipment() if x.get("id") == pid), None)
    elif kind == "facility":
        item = next((x for x in load_fixed_facilities() if x.get("id") == pid), None)

    if not item:
        return

    is_future = bool(pin_ref.get("is_future")) and kind == "equipment"
    lat = float(item["next_lat"] if is_future and item.get("next_lat") is not None else item["lat"])
    lon = float(item["next_lon"] if is_future and item.get("next_lon") is not None else item["lon"])
    yac = str((item.get("next_yacimiento") if is_future else item.get("yacimiento")) or "").strip()
    op = str((item.get("next_operadora") if is_future else item.get("operadora")) or "").strip()
    if not yac or not op:
        r_y, r_o = resolve_area_operadora(lat, lon, gdf_completo, col_nombre, col_operadora)
        yac = yac or r_y
        op = op or r_o

    nqn, anelo = get_base_coords_from_list(sullair_bases)
    d_nqn = haversine_km(lat, lon, nqn[0], nqn[1])
    d_ane = haversine_km(lat, lon, anelo[0], anelo[1])
    url_nqn = build_gmaps_directions_url(nqn[0], nqn[1], lat, lon)
    url_ane = build_gmaps_directions_url(anelo[0], anelo[1], lat, lon)

    autor_str = str(item.get("autor") or "Sistema")
    is_owner = is_admin or (autor_str.strip().lower() == str(current_user_name or "").strip().lower())

    with st.container(border=True):
        h1, h2 = st.columns([4.5, 0.8])
        with h1:
            titulo_ficha = (
                f"{item.get('nombre', '')} — Próxima Locación (NEW)"
                if is_future
                else str(item.get("nombre", "Locación"))
            )
            sub_tipo = item.get("familia") if kind == "equipment" else item.get("tipo", "Instalación Fija")
            st.markdown(f"#### 📍 Ficha de Locación: **{titulo_ficha}**")
            p_av, p_col = _resolve_live_author_avatar(autor_str, str(item.get("autor_avatar") or ""), str(item.get("autor_color") or ""))
            av_html = build_author_avatar_html(autor_str, p_av, p_col, size=22)
            st.markdown(
                f'<div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;font-size:0.86rem;">'
                f'<span><b>Empresa:</b> {item.get("empresa") or "—"}</span> · '
                f'<span><b>Tipo:</b> {sub_tipo}</span> · '
                f'<span><b>Yacimiento:</b> {yac or "—"}</span> · '
                f'<span><b>Operadora:</b> {op or "—"}</span> · '
                f'<span style="display:inline-flex;align-items:center;gap:5px;">{av_html} <b>Autor:</b> {autor_str}</span>'
                f'</div>',
                unsafe_allow_html=True,
            )
        with h2:
            if st.button("✕ Cerrar", key="btn_close_pin_panel", use_container_width=True):
                st.session_state.pop("pm_selected_pin", None)
                st.rerun()

        m1, m2, m3 = st.columns(3)
        with m1:
            st.caption(f"📌 Coordenadas: `{lat:.6f}, {lon:.6f}`")
            if item.get("detalles"):
                st.caption(f"📝 Detalles: {item.get('detalles')}")
        with m2:
            st.markdown(f"📏 **Base Neuquén:** {d_nqn} km · [Cómo llegar ↗]({url_nqn})")
        with m3:
            st.markdown(f"📏 **Base Añelo:** {d_ane} km · [Cómo llegar ↗]({url_ane})")

        # Botón directo de Confirmar DTM (NEW -> Actual) si el equipo tiene próxima locación
        if kind == "equipment" and item.get("next_lat") is not None and item.get("next_lon") is not None and is_owner:
            if st.button("🚚 Confirmar DTM (Pasar Próxima NEW → Ubicación Actual)", type="primary", key=f"pin_dtm_{pid}"):
                promote_equipment_next_to_current(pid, autor=current_user_name)
                st.session_state["pm_selected_pin"] = {"kind": "equipment", "id": pid, "is_future": False}
                st.success("✅ DTM confirmado: la locación NEW pasó a ser la ubicación actual.")
                st.rerun()

        # Otras empresas / servicios en esta misma locación
        extras_list = item.get("extras") or []
        if extras_list:
            st.markdown("**🔧 Otras empresas / servicios presentes en esta locación:**")
            for ex in extras_list:
                if isinstance(ex, dict):
                    by_txt = f" *(aportado por {ex['autor']})*" if ex.get("autor") else ""
                    st.markdown(f"- **{ex.get('tipo', 'Servicio')}** · {ex.get('empresa', '—')} — {ex.get('detalle', '')}{by_txt}")

        # Sugerencias pendientes
        sugg_list = item.get("suggestions") or []
        if sugg_list:
            st.markdown("**💬 Sugerencias / comentarios de usuarios:**")
            for sg in sugg_list[-5:]:
                if isinstance(sg, dict):
                    st.markdown(f"- *{sg.get('fecha', '')[:10]}* **{sg.get('autor', 'Usuario')}**: {sg.get('texto', '')}")

        # Acciones interactivas en dos columnas
        col_add_srv, col_edit_or_sugg = st.columns(2)
        with col_add_srv:
            with st.expander("➕ Sumar empresa / servicio a esta locación", expanded=False):
                with st.form(f"form_pin_add_srv_{pid}"):
                    srv_tipo = st.selectbox("Tipo de servicio:", options=FAMILY_NAMES + ["Provisión de insumos", "Soporte operativo", "Otro servicio"])
                    srv_emp = st.text_input("Empresa:", placeholder="Nombre de la empresa")
                    srv_det = st.text_input("Detalle operativo:", placeholder="Descripción breve del servicio o modalidad")
                    if st.form_submit_button("Guardar servicio en locación", type="primary", use_container_width=True):
                        if not srv_emp.strip() and not srv_det.strip():
                            st.error("Completá al menos la empresa o el detalle del servicio.")
                        else:
                            new_ex = list(extras_list)
                            new_ex.append(
                                {
                                    "tipo": srv_tipo,
                                    "empresa": srv_emp.strip(),
                                    "detalle": srv_det.strip(),
                                    "autor": current_user_name,
                                }
                            )
                            item["extras"] = new_ex
                            if kind == "equipment":
                                upsert_equipment(item, autor=autor_str)
                            else:
                                upsert_fixed_facility(item, autor=autor_str)
                            st.success("✅ Servicio agregado a esta locación.")
                            st.rerun()

        with col_edit_or_sugg:
            if is_owner:
                with st.expander("✏️ Editar este punto", expanded=False):
                    with st.form(f"form_pin_edit_{pid}"):
                        ed_coords = st.text_input("Coordenadas actuales (o link Google Maps):", value=f"{item.get('lat', '')}, {item.get('lon', '')}")
                        ed_det = st.text_area("Detalles operativos:", value=str(item.get("detalles") or ""), height=65)
                        ed_est = item.get("estado", "activo")
                        if kind == "equipment":
                            est_opts = ["activo", "en_base", "inactivo"]
                            ed_est = st.selectbox("Estado:", options=est_opts, index=est_opts.index(ed_est) if ed_est in est_opts else 0)
                        if st.form_submit_button("💾 Guardar cambios", type="primary", use_container_width=True):
                            p_ed = extraer_coordenadas_fn(ed_coords.strip()) if ed_coords.strip() else None
                            if p_ed and p_ed[0] is not None:
                                item["lat"], item["lon"] = float(p_ed[0]), float(p_ed[1])
                                ry, ro = resolve_area_operadora(item["lat"], item["lon"], gdf_completo, col_nombre, col_operadora)
                                item["yacimiento"], item["operadora"] = ry, ro
                            item["detalles"] = ed_det.strip()
                            if kind == "equipment":
                                item["estado"] = ed_est
                                upsert_equipment(item, autor=current_user_name)
                            else:
                                upsert_fixed_facility(item, autor=current_user_name)
                            st.success("✅ Punto actualizado.")
                            st.rerun()
            else:
                with st.expander("💬 Sugerir cambio o corrección al autor", expanded=False):
                    with st.form(f"form_pin_suggest_{pid}"):
                        sg_txt = st.text_area("Sugerencia o novedad detectada en campo:", placeholder="Indicá el cambio sugerido o actualización observada", height=70)
                        if st.form_submit_button("Enviar sugerencia", type="primary", use_container_width=True):
                            if not sg_txt.strip():
                                st.error("Escribí una sugerencia antes de enviar.")
                            else:
                                new_sugg = list(sugg_list)
                                new_sugg.append(
                                    {
                                        "autor": current_user_name,
                                        "fecha": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                        "texto": sg_txt.strip(),
                                    }
                                )
                                item["suggestions"] = new_sugg
                                if kind == "equipment":
                                    upsert_equipment(item, autor=autor_str)
                                else:
                                    upsert_fixed_facility(item, autor=autor_str)
                                st.success("✅ Sugerencia registrada para el autor.")
                                st.rerun()


def render_gps_capture_widget() -> None:
    """Widget HTML5 Geolocation para capturar coordenadas GPS in situ desde el celular o navegador."""
    components.html(
        """
        <div style="font-family:system-ui,-apple-system,sans-serif;display:flex;align-items:center;gap:10px;flex-wrap:wrap;
                    background:#F0FDF4;border:1.5px solid #86EFAC;border-radius:12px;padding:10px 14px;">
            <button id="pmGpsBtn" type="button" style="background:#006837;color:#FFF;border:none;border-radius:9px;
                    padding:9px 14px;font-size:13px;font-weight:800;cursor:pointer;display:inline-flex;align-items:center;gap:6px;">
                📍 Capturar mi ubicación GPS actual (In Situ)
            </button>
            <div id="pmGpsOut" style="font-size:12.5px;color:#065F46;font-weight:600;flex:1;min-width:190px;">
                Tocá el botón estando en el campo para obtener tus coordenadas exactas y copiarlas automáticamente.
            </div>
            <button id="pmGpsCopy" type="button" style="display:none;background:#FFF;color:#006837;border:1.5px solid #006837;
                    border-radius:8px;padding:7px 11px;font-size:12px;font-weight:800;cursor:pointer;">
                📋 Copiar
            </button>
        </div>
        <script>
        (function(){
            var btn = document.getElementById('pmGpsBtn');
            var out = document.getElementById('pmGpsOut');
            var copyBtn = document.getElementById('pmGpsCopy');
            var lastCoords = '';
            btn.addEventListener('click', function(){
                if (!navigator.geolocation) {
                    out.style.color = '#B91C1C';
                    out.textContent = 'Tu navegador no soporta geolocalización GPS.';
                    return;
                }
                btn.disabled = true;
                btn.textContent = '📡 Obteniendo señal GPS...';
                out.style.color = '#1E40AF';
                out.textContent = 'Esperando precisión satelital del dispositivo...';
                navigator.geolocation.getCurrentPosition(
                    function(pos){
                        var lat = pos.coords.latitude.toFixed(6);
                        var lon = pos.coords.longitude.toFixed(6);
                        var acc = Math.round(pos.coords.accuracy || 0);
                        lastCoords = lat + ', ' + lon;
                        out.style.color = '#065F46';
                        out.innerHTML = '✅ <b>' + lastCoords + '</b> (precisión ±' + acc + ' m) — Pegalo en el campo de coordenadas abajo.';
                        copyBtn.style.display = 'inline-block';
                        if (navigator.clipboard && navigator.clipboard.writeText) {
                            navigator.clipboard.writeText(lastCoords).then(function(){
                                copyBtn.textContent = '✓ Copiado';
                            }).catch(function(){});
                        }
                        btn.disabled = false;
                        btn.textContent = '📍 Actualizar GPS';
                    },
                    function(err){
                        out.style.color = '#B91C1C';
                        out.textContent = 'No se pudo obtener GPS (' + (err.message || 'permiso denegado') + '). Verificá tener activada la ubicación.';
                        btn.disabled = false;
                        btn.textContent = '📍 Reintentar GPS';
                    },
                    { enableHighAccuracy: true, timeout: 15000, maximumAge: 0 }
                );
            });
            copyBtn.addEventListener('click', function(){
                if (!lastCoords) return;
                if (navigator.clipboard && navigator.clipboard.writeText) {
                    navigator.clipboard.writeText(lastCoords).then(function(){
                        copyBtn.textContent = '✓ Copiado';
                    });
                }
            });
        })();
        </script>
        """,
        height=76,
    )


def _find_company_bases(
    empresa_name: str,
    companies: List[Dict[str, Any]],
    fixed_facs: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Devuelve las bases operativas/instalaciones con coordenadas asociadas a una empresa."""
    target = normalize_company_name(empresa_name).lower()
    if not target:
        return []
    bases: List[Dict[str, Any]] = []
    seen_coords = set()

    if target == "sullair argentina":
        for sb in load_all_sullair_bases():
            if sb.get("lat") is not None and sb.get("lon") is not None:
                k = (round(float(sb["lat"]), 4), round(float(sb["lon"]), 4))
                if k not in seen_coords:
                    seen_coords.add(k)
                    bases.append({"nombre": str(sb.get("nombre") or "Base Sullair"), "lat": float(sb["lat"]), "lon": float(sb["lon"])})

    for c in companies or []:
        if normalize_company_name(str(c.get("nombre") or "")).lower() == target:
            if c.get("base_lat") is not None and c.get("base_lon") is not None:
                k = (round(float(c["base_lat"]), 4), round(float(c["base_lon"]), 4))
                if k not in seen_coords:
                    seen_coords.add(k)
                    b_lbl = str(c.get("base_nombre") or f"Base {c.get('nombre')}").strip()
                    bases.append({"nombre": b_lbl, "lat": float(c["base_lat"]), "lon": float(c["base_lon"])})

    for fac in fixed_facs or []:
        if fac.get("lat") is None or fac.get("lon") is None:
            continue
        f_emp = normalize_company_name(str(fac.get("empresa") or "")).lower()
        f_op = normalize_company_name(str(fac.get("operadora") or "")).lower()
        if f_emp != target and f_op != target:
            continue
        f_tipo = str(fac.get("tipo") or "").lower()
        f_nom = str(fac.get("nombre") or "").strip()
        if any(w in f_tipo for w in ("base", "logística", "logistica", "almacén", "almacen", "gerencia")) or "base" in f_nom.lower():
            k = (round(float(fac["lat"]), 4), round(float(fac["lon"]), 4))
            if k not in seen_coords:
                seen_coords.add(k)
                bases.append({"nombre": f"{f_nom} ({fac.get('tipo', 'Base')})", "lat": float(fac["lat"]), "lon": float(fac["lon"])})

    return bases


def _build_unified_company_options(
    gdf_completo,
    col_operadora: str,
    companies: List[Dict[str, Any]],
    equipment: List[Dict[str, Any]],
    fixed_facs: List[Dict[str, Any]],
) -> List[str]:
    """Construye la lista unificada y normalizada de empresas/operadoras de todas las fuentes."""
    names = set(get_canonical_company_catalog())
    for c in companies or []:
        cn = normalize_company_name(str(c.get("nombre") or ""))
        if cn:
            names.add(cn)
    if gdf_completo is not None and not getattr(gdf_completo, "empty", True) and col_operadora in gdf_completo.columns:
        for raw_op in gdf_completo[col_operadora].dropna().astype(str).tolist():
            cn = normalize_company_name(raw_op)
            if cn:
                names.add(cn)
    for rec in list(equipment or []) + list(fixed_facs or []):
        for k in ("empresa", "operadora"):
            cn = normalize_company_name(str(rec.get(k) or ""))
            if cn:
                names.add(cn)
    if is_dbsmartfleet_enabled():
        for v in _load_dbsf_snapshot():
            cn = str(v.get("client_canonical") or normalize_company_name(str(v.get("client_description") or ""))).strip()
            if cn:
                names.add(cn)
    return sorted(names)


def render_collaborative_tab(
    current_user_name: str,
    gdf_completo,
    extraer_coordenadas_fn: Callable,
    col_nombre: str = "nombre",
    col_operadora: str = "operador",
) -> None:
    """Pestaña colaborativa para que cualquier usuario aporte equipos móviles o plantas fijas (incluso con GPS in situ)."""
    st.markdown("### 🤝 Mapa Colaborativo — Aportar o Actualizar Locación")
    st.caption(
        "Usá **🚜 Equipo / Locación Móvil** únicamente para activos móviles (perforadores, fractura, pulling, coiled tubing, wireline, workover, equipos Sullair). "
        "Cualquier **planta fija, base operativa, oficina o almacén** se carga y edita exclusivamente en **🏭 Planta Fija / Base / Almacén**."
    )
    render_gps_capture_widget()
    render_icon_legend_strip()

    tab_col_eq, tab_col_fac = st.tabs([
        "🚜 Equipo / Locación Móvil",
        "🏭 Planta Fija / Base / Almacén",
    ])

    companies = load_companies()
    equipment = load_equipment()
    fixed_facs_all = load_fixed_facilities()
    company_names = _build_unified_company_options(gdf_completo, col_operadora, companies, equipment, fixed_facs_all)

    with tab_col_eq:
        mode = st.radio(
            "¿Qué querés hacer?",
            options=["➕ Cargar nuevo equipo / locación", "✏️ Enriquecer o mover un equipo existente"],
            horizontal=True,
            key="colab_mode_radio",
        )

        selected_eq: Optional[Dict[str, Any]] = None
        if "existente" in mode and equipment:
            eq_labels = {f"{e['empresa']} — {e['nombre']} ({e['familia']})": e for e in equipment}
            sel_lbl = st.selectbox("Seleccionar equipo a actualizar:", options=list(eq_labels.keys()), key="colab_sel_eq")
            selected_eq = eq_labels[sel_lbl]

        # Empresa Principal y Estado fuera del form para habilitar el selector reactivo de Base cuando Estado == "En Base"
        c_pre1, c_pre2 = st.columns([1.6, 1.0])
        with c_pre1:
            emp_opts = company_names + ["➕ Otra empresa..."]
            sel_emp_norm = normalize_company_name(str(selected_eq.get("empresa") or "")) if selected_eq else ""
            if sel_emp_norm and sel_emp_norm in emp_opts:
                def_emp_idx = emp_opts.index(sel_emp_norm)
            elif selected_eq and selected_eq.get("empresa") in emp_opts:
                def_emp_idx = emp_opts.index(selected_eq["empresa"])
            else:
                def_emp_idx = 0
            emp_sel = st.selectbox("Empresa Principal *", options=emp_opts, index=def_emp_idx, key="colab_emp_sel")
            emp_other = ""
            if emp_sel == "➕ Otra empresa...":
                emp_other = st.text_input("Escribí el nombre de la nueva empresa:", value="", key="colab_emp_other")
        with c_pre2:
            est_opts = ["activo", "en_base", "inactivo"]
            def_est_idx = est_opts.index(selected_eq.get("estado", "activo")) if (selected_eq and selected_eq.get("estado") in est_opts) else 0
            est_sel = st.selectbox(
                "Estado *",
                options=est_opts,
                index=def_est_idx,
                format_func=lambda s: {"activo": "Operativo Actual", "en_base": "En Base", "inactivo": "Inactivo"}.get(s, s),
                key="colab_est_sel",
            )

        selected_base_coords: Optional[tuple] = None
        if est_sel == "en_base":
            _eff_emp_base = emp_other.strip() if emp_sel == "➕ Otra empresa..." else emp_sel
            comp_bases = _find_company_bases(_eff_emp_base, companies, fixed_facs_all)
            if comp_bases:
                base_map = {f"🏢 {b['nombre']} ({b['lat']:.5f}, {b['lon']:.5f})": b for b in comp_bases}
                base_choice = st.selectbox(
                    f"Seleccionar base registrada de {_eff_emp_base} (ubicación actual):",
                    options=list(base_map.keys()) + ["Ingresar coordenadas manualmente..."],
                    key="colab_sel_company_base",
                )
                if base_choice in base_map:
                    b_sel = base_map[base_choice]
                    selected_base_coords = (b_sel["lat"], b_sel["lon"])
            else:
                st.caption(f"ℹ️ No hay bases registradas para **{_eff_emp_base}** todavía. Podés ingresar las coordenadas abajo o cargar su base en la pestaña *Planta Fija / Base / Almacén*.")

        with st.form("form_colab_aporte", clear_on_submit=False):
            c2, c3 = st.columns([1.4, 1.2])
            with c2:
                eq_name = st.text_input(
                    "Nombre / Interno del Equipo Principal *",
                    value=selected_eq.get("nombre", "") if selected_eq else "",
                    placeholder="Código o nombre del equipo",
                )
            with c3:
                def_fam_idx = MOBILE_FAMILY_NAMES.index(selected_eq["familia"]) if (selected_eq and selected_eq.get("familia") in MOBILE_FAMILY_NAMES) else 0
                fam_sel = st.selectbox("Familia / Tipo de Equipo Móvil *", options=MOBILE_FAMILY_NAMES, index=def_fam_idx)

            default_coords_str = ""
            if selected_base_coords is not None:
                default_coords_str = f"{selected_base_coords[0]:.6f}, {selected_base_coords[1]:.6f}"
            elif selected_eq and selected_eq.get("lat") is not None and selected_eq.get("lon") is not None:
                default_coords_str = f"{selected_eq['lat']}, {selected_eq['lon']}"
            elif st.session_state.get("ultimas_coordenadas"):
                lat_u, lon_u = st.session_state["ultimas_coordenadas"]
                default_coords_str = f"{lat_u:.6f}, {lon_u:.6f}"
            coords_txt = st.text_input(
                "Ubicación Actual (Base elegida, GPS copiado, Link de Google Maps o Coordenadas Decimal / GMS):",
                value=default_coords_str,
                placeholder="Latitud, Longitud o link de Google Maps",
            )

            cn1, cn2 = st.columns([2.0, 1.0])
            with cn1:
                next_coords_txt = st.text_input(
                    "Próxima Locación / NEW (opcional — Link Google Maps o Coordenadas):",
                    value=(
                        f"{selected_eq['next_lat']}, {selected_eq['next_lon']}"
                        if (selected_eq and selected_eq.get("next_lat") is not None and selected_eq.get("next_lon") is not None)
                        else ""
                    ),
                    placeholder="Dejar vacío si no tiene próxima locación definida",
                )
            with cn2:
                _def_start_date = None
                if selected_eq and selected_eq.get("next_start_date"):
                    try:
                        _def_start_date = date.fromisoformat(str(selected_eq["next_start_date"])[:10])
                    except Exception:
                        _def_start_date = None
                next_start_date_val = st.date_input(
                    "📅 Fecha estimada de inicio (NEW, opcional):",
                    value=_def_start_date,
                    format="DD/MM/YYYY",
                )

            st.markdown("##### 🔧 Equipos / Empresas Adicionales y Detalles de la Locación")
            existing_extras = (selected_eq.get("extras") or []) if selected_eq else []
            df_extras_init = (
                pd.DataFrame(existing_extras)
                if existing_extras
                else pd.DataFrame([{"tipo": "Wireline", "empresa": "", "detalle": ""}])
            )
            for col_req in ("tipo", "empresa", "detalle"):
                if col_req not in df_extras_init.columns:
                    df_extras_init[col_req] = ""
            edited_extras = st.data_editor(
                df_extras_init[["tipo", "empresa", "detalle"]],
                num_rows="dynamic",
                use_container_width=True,
                column_config={
                    "tipo": st.column_config.SelectboxColumn("Tipo / Servicio Adicional", options=FAMILY_NAMES + ["Provisión de insumos", "Soporte operativo", "Otro Servicio"], default="Wireline"),
                    "empresa": st.column_config.TextColumn("Empresa Adicional"),
                    "detalle": st.column_config.TextColumn("Detalle del servicio o modalidad"),
                },
                key="colab_extras_editor",
            )

            detalles_txt = st.text_area(
                "Notas / Detalles Operativos de la Locación:",
                value=selected_eq.get("detalles", "") if selected_eq else "",
                placeholder="Notas operativas, modalidad de trabajo o referencias de acceso",
                height=75,
            )

            submitted = st.form_submit_button("💾 Guardar Aporte en el Mapa Colaborativo", type="primary", use_container_width=True)
            if submitted:
                final_emp = emp_other.strip() if emp_sel == "➕ Otra empresa..." else emp_sel
                if not final_emp or not eq_name.strip():
                    st.error("Completá Empresa Principal y Nombre del Equipo.")
                else:
                    if final_emp not in company_names:
                        upsert_company({"nombre": final_emp}, autor=current_user_name)

                    lat_v, lon_v = None, None
                    if coords_txt.strip():
                        parsed = extraer_coordenadas_fn(coords_txt.strip())
                        if parsed and parsed[0] is not None:
                            lat_v, lon_v = float(parsed[0]), float(parsed[1])
                        else:
                            st.error("No se pudieron interpretar las coordenadas o el link de Google Maps de ubicación actual.")
                            return

                    nlat_v, nlon_v = None, None
                    if next_coords_txt.strip():
                        parsed_n = extraer_coordenadas_fn(next_coords_txt.strip())
                        if parsed_n and parsed_n[0] is not None:
                            nlat_v, nlon_v = float(parsed_n[0]), float(parsed_n[1])

                    yac, op = resolve_area_operadora(lat_v, lon_v, gdf_completo, col_nombre, col_operadora) if (lat_v is not None and lon_v is not None) else ("", "")
                    nyac, nop = resolve_area_operadora(nlat_v, nlon_v, gdf_completo, col_nombre, col_operadora) if (nlat_v is not None and nlon_v is not None) else ("", "")

                    clean_extras = []
                    for r in edited_extras.to_dict(orient="records"):
                        if str(r.get("empresa") or "").strip() or str(r.get("detalle") or "").strip():
                            clean_extras.append(
                                {
                                    "tipo": str(r.get("tipo") or "Adicional").strip(),
                                    "empresa": str(r.get("empresa") or "").strip(),
                                    "detalle": str(r.get("detalle") or "").strip(),
                                }
                            )

                    _sso_p = st.session_state.get("_sullapps_sso_payload") or {}
                    payload = {
                        "id": selected_eq["id"] if selected_eq else "",
                        "nombre": eq_name.strip(),
                        "empresa": final_emp,
                        "familia": fam_sel,
                        "estado": est_sel,
                        "visible": True,
                        "lat": lat_v,
                        "lon": lon_v,
                        "yacimiento": yac,
                        "operadora": op,
                        "next_lat": nlat_v,
                        "next_lon": nlon_v,
                        "next_yacimiento": nyac,
                        "next_operadora": nop,
                        "next_label": f"{eq_name.strip()} - NEW" if nlat_v is not None else "",
                        "next_start_date": next_start_date_val.isoformat() if next_start_date_val else "",
                        "extras": clean_extras,
                        "detalles": detalles_txt.strip(),
                        "source": "colaborativo",
                        "autor_avatar": str(_sso_p.get("avatar_url") or ""),
                        "autor_color": str(_sso_p.get("avatar_color") or ""),
                    }
                    upsert_equipment(payload, autor=current_user_name)
                    track_sullapps_event(
                        "petromaps",
                        str(_sso_p.get("username") or ""),
                        "pin_created",
                        event_label=f"{final_emp} - {eq_name.strip()}",
                        meta={"kind": "equipment", "tipo": fam_sel},
                    )
                    st.success(f"✅ Aporte guardado por **{current_user_name}** para **{final_emp} — {eq_name.strip()}**.")
                    st.rerun()

        st.markdown("---")
        st.markdown("#### 📋 Últimos Aportes y Equipos Registrados")
        if equipment:
            rows_view = []
            for e in sorted(equipment, key=lambda x: str(x.get("updated_at") or ""), reverse=True):
                ex_txt = ", ".join(f"{x.get('tipo','')}: {x.get('empresa','')} {x.get('detalle','')}".strip() for x in (e.get("extras") or []) if isinstance(x, dict))
                rows_view.append(
                    {
                        "Empresa": e.get("empresa", ""),
                        "Equipo": e.get("nombre", ""),
                        "Familia": e.get("familia", ""),
                        "Estado": e.get("estado", ""),
                        "Yacimiento": e.get("yacimiento", "") or "—",
                        "Operadora": e.get("operadora", "") or "—",
                        "Adicionales": ex_txt or "—",
                        "Detalles": e.get("detalles", "") or "—",
                        "Autor": e.get("autor", "Sistema"),
                        "Actualizado": str(e.get("updated_at") or "")[:16].replace("T", " "),
                    }
                )
            st.dataframe(pd.DataFrame(rows_view), use_container_width=True, hide_index=True)

    # ------------------------------------------------------------------
    # SUB-TAB COLABORATIVO 2: PLANTAS FIJAS / BASES / ALMACENES (ALTA + EDICIÓN)
    # ------------------------------------------------------------------
    with tab_col_fac:
        st.markdown("#### 🏭 Planta Fija / Base / Almacén")
        st.caption(
            "Registrá o editá cualquier instalación fija de la cuenca (PTC, PTG, CPF, EPF, Satélite, Compresora, "
            "Inyección, Almacén, Base Operativa, Gerencia o Refinería). Se muestran en capas independientes y no disparan alertas de permanencia."
        )
        fixed_facs = load_fixed_facilities()

        fac_mode = st.radio(
            "¿Qué querés hacer?",
            options=["➕ Cargar nueva instalación fija", "✏️ Editar / Enriquecer instalación fija existente"],
            horizontal=True,
            key="colab_fac_mode_radio",
        )
        selected_fac: Optional[Dict[str, Any]] = None
        if "existente" in fac_mode and fixed_facs:
            fac_labels = {f"{f.get('nombre', '')} — {f.get('tipo', '')} ({f.get('empresa') or f.get('operadora') or '—'})": f for f in fixed_facs}
            sel_fac_lbl = st.selectbox("Seleccionar instalación fija a editar:", options=list(fac_labels.keys()), key="colab_sel_fac")
            selected_fac = fac_labels[sel_fac_lbl]

        with st.form("form_colab_planta_fija", clear_on_submit=False):
            fc1, fc2, fc3 = st.columns([1.4, 1.4, 1.2])
            with fc1:
                fac_name = st.text_input(
                    "Nombre de la Planta / Base / Almacén *",
                    value=selected_fac.get("nombre", "") if selected_fac else "",
                    placeholder="Nombre o código de la instalación",
                )
            with fc2:
                def_ft_idx = FIXED_FACILITY_TYPES.index(selected_fac["tipo"]) if (selected_fac and selected_fac.get("tipo") in FIXED_FACILITY_TYPES) else 0
                fac_type = st.selectbox("Tipo de Instalación Fija *", options=FIXED_FACILITY_TYPES, index=def_ft_idx)
            with fc3:
                fac_emp_opts = ["(Detectar por yacimiento)"] + company_names + ["➕ Otra empresa..."]
                cur_fac_emp = normalize_company_name(str((selected_fac.get("empresa") or selected_fac.get("operadora") or "") if selected_fac else ""))
                def_fe_idx = fac_emp_opts.index(cur_fac_emp) if cur_fac_emp in fac_emp_opts else 0
                fac_emp_sel = st.selectbox("Operadora / Empresa", options=fac_emp_opts, index=def_fe_idx)
                fac_emp_other = st.text_input("Si elegiste 'Otra empresa':", value="", key="colab_fac_emp_other")
                fac_emp = fac_emp_other.strip() if fac_emp_sel == "➕ Otra empresa..." else ("" if fac_emp_sel == "(Detectar por yacimiento)" else fac_emp_sel)

            def_fac_coords = ""
            if selected_fac and selected_fac.get("lat") is not None and selected_fac.get("lon") is not None:
                def_fac_coords = f"{selected_fac['lat']}, {selected_fac['lon']}"
            elif st.session_state.get("ultimas_coordenadas"):
                def_fac_coords = f"{st.session_state['ultimas_coordenadas'][0]:.6f}, {st.session_state['ultimas_coordenadas'][1]:.6f}"

            fac_coords = st.text_input(
                "Ubicación (GPS In Situ, Link Google Maps o Decimal/GMS) *:",
                value=def_fac_coords,
                placeholder="Latitud, Longitud o link de Google Maps",
            )
            fac_det = st.text_area(
                "Detalles / Referencias de acceso / Equipos en sitio:",
                value=selected_fac.get("detalles", "") if selected_fac else "",
                placeholder="Referencias de acceso, observaciones o servicios en sitio",
                height=70,
            )
            if st.form_submit_button("💾 Guardar Instalación Fija en el Mapa", type="primary", use_container_width=True):
                if not fac_name.strip() or not fac_coords.strip():
                    st.error("Completá el nombre y las coordenadas de la instalación.")
                else:
                    p_fac = extraer_coordenadas_fn(fac_coords.strip())
                    if not p_fac or p_fac[0] is None:
                        st.error("No se pudieron interpretar las coordenadas o el link de Google Maps.")
                    else:
                        flat_v, flon_v = float(p_fac[0]), float(p_fac[1])
                        fyac, fop = resolve_area_operadora(flat_v, flon_v, gdf_completo, col_nombre, col_operadora)
                        _sso_p = st.session_state.get("_sullapps_sso_payload") or {}
                        upsert_fixed_facility(
                            {
                                "id": selected_fac["id"] if selected_fac else "",
                                "nombre": fac_name.strip(),
                                "tipo": fac_type,
                                "empresa": fac_emp.strip() or fop,
                                "lat": flat_v,
                                "lon": flon_v,
                                "yacimiento": fyac,
                                "operadora": fop or fac_emp.strip(),
                                "detalles": fac_det.strip(),
                                "visible": True,
                                "fuente_datos": "manual",
                                "autor_avatar": str(_sso_p.get("avatar_url") or ""),
                                "autor_color": str(_sso_p.get("avatar_color") or ""),
                            },
                            autor=current_user_name,
                        )
                        track_sullapps_event(
                            "petromaps",
                            str(_sso_p.get("username") or ""),
                            "pin_created",
                            event_label=f"{fac_name.strip()} ({fac_type})",
                            meta={"kind": "fixed_facility", "tipo": fac_type},
                        )
                        st.success(f"✅ Instalación fija **{fac_name.strip()}** ({fac_type}) guardada por **{current_user_name}**.")
                        st.rerun()

        if fixed_facs:
            st.markdown("##### 📋 Plantas, Bases y Almacenes Registrados")
            df_ff = pd.DataFrame(fixed_facs)
            show_ff_cols = [c for c in ["nombre", "tipo", "empresa", "yacimiento", "operadora", "coordenadas_gms", "fuente_datos", "detalles", "autor"] if c in df_ff.columns]
            st.dataframe(df_ff[show_ff_cols], use_container_width=True, hide_index=True)


def render_alerts_tab(current_user_name: str) -> None:
    """Pestaña de Alertas de Permanencia en la misma locación."""
    st.markdown("### ⚠️ Alertas de Permanencia en Locación")
    st.caption(
        "Detecta equipos operativos que llevan más días de lo esperado en la misma ubicación "
        "(útil para validar si ya realizaron DTM y requieren actualización en el mapa)."
    )

    with st.expander("⚙️ Configurar Umbrales de Alerta (días por tipo de equipo)", expanded=False):
        cols = st.columns(3)
        custom_thr: Dict[str, int] = {}
        for idx, fam in enumerate(FAMILY_NAMES):
            if EQUIPMENT_FAMILIES[fam]["alert_days"] <= 0:
                continue
            with cols[idx % 3]:
                custom_thr[fam] = int(
                    st.number_input(
                        f"{fam} (días):",
                        min_value=1,
                        max_value=365,
                        value=int(st.session_state.get(f"thr_{fam}", EQUIPMENT_FAMILIES[fam]["alert_days"])),
                        key=f"thr_{fam}",
                    )
                )

    equipment = load_equipment()
    alerts = compute_staleness_alerts(equipment, custom_thresholds=custom_thr if "custom_thr" in locals() else None)

    if not alerts:
        st.success("✅ Todos los equipos operativos están dentro del tiempo esperado en su locación actual.")
        return

    st.warning(f"Se detectaron **{len(alerts)} equipo(s)** que superan el tiempo esperado en la misma ubicación.")
    st.dataframe(
        pd.DataFrame(alerts)[["equipo", "empresa", "familia", "yacimiento", "dias_en_locacion", "umbral_dias", "exceso_dias", "ultima_actualizacion", "autor"]],
        use_container_width=True,
        hide_index=True,
        column_config={
            "equipo": "Equipo",
            "empresa": "Empresa",
            "familia": "Familia",
            "yacimiento": "Yacimiento",
            "dias_en_locacion": "Días en locación",
            "umbral_dias": "Umbral (días)",
            "exceso_dias": "Exceso (días)",
            "ultima_actualizacion": "Desde",
            "autor": "Último Autor",
        },
    )

    st.markdown("##### Acción rápida sobre alerta")
    alert_map = {f"{a['empresa']} — {a['equipo']} ({a['dias_en_locacion']} días)": a for a in alerts}
    sel_a = st.selectbox("Elegir equipo en alerta:", options=list(alert_map.keys()), key="alert_sel_eq")
    c_a1, c_a2 = st.columns(2)
    with c_a1:
        if st.button("✅ Confirmar que sigue allí (renovar fecha)", use_container_width=True):
            eq_obj = next((x for x in equipment if x.get("id") == alert_map[sel_a]["id"]), None)
            if eq_obj:
                eq_obj["location_updated_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
                upsert_equipment(eq_obj, autor=current_user_name)
                st.success("Fecha renovada.")
                st.rerun()
    with c_a2:
        if st.button("🏠 Pasar a 'En Base' / Inactivo", use_container_width=True):
            eq_obj = next((x for x in equipment if x.get("id") == alert_map[sel_a]["id"]), None)
            if eq_obj:
                eq_obj["estado"] = "en_base"
                eq_obj["location_updated_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
                upsert_equipment(eq_obj, autor=current_user_name)
                st.success("Equipo pasado a En Base.")
                st.rerun()


def render_admin_fleet_tab(
    current_user_name: str,
    sullair_bases: List[Dict[str, Any]],
    gdf_completo,
    extraer_coordenadas_fn: Callable,
    col_nombre: str = "nombre",
    col_operadora: str = "operador",
    actualizar_datos_fn: Optional[Callable] = None,
    restaurar_backup_fn: Optional[Callable] = None,
) -> None:
    """Panel de Administración completo: Equipos, Empresas (+Salesforce), Bases Sullair y Sync H&P."""
    st.markdown("### ⚙️ Panel de Administración de Flotas y Cartografía")
    t_eq, t_fac, t_emp, t_bases, t_bots = st.tabs([
        "🚜 Equipos y Flotas",
        "🏭 Plantas Fijas",
        "🏢 Empresas (+ Salesforce)",
        "📍 Bases Sullair",
        "🤖 Bot H&P, Sullair Go & BD",
    ])

    companies = load_companies()
    comp_map = {c["nombre"]: c for c in companies}
    equipment = load_equipment()

    # ------------------------------------------------------------------
    # SUB-TAB 1: EQUIPOS Y FLOTAS (Switch rápido + Mover a Base + ABM)
    # ------------------------------------------------------------------
    with t_eq:
        st.markdown("#### Control Rápido de Equipos (Persistencia Permanente)")
        f_emp = st.selectbox("Filtrar por Empresa:", options=["TODAS"] + sorted(comp_map.keys()), key="adm_eq_f_emp")
        filtered_eq = [e for e in equipment if f_emp == "TODAS" or e.get("empresa") == f_emp]

        for eq in filtered_eq:
            col_i, col_st, col_vis, col_base, col_del = st.columns([2.4, 1.2, 1.0, 1.3, 0.6])
            with col_i:
                st.markdown(
                    f"**{eq.get('nombre')}** · {eq.get('empresa')} "
                    f"<span style='font-size:0.78rem;color:#64748B;'>({eq.get('familia')} · {eq.get('yacimiento') or 'Sin área'})</span>",
                    unsafe_allow_html=True,
                )
            with col_st:
                is_active = str(eq.get("estado", "activo")).lower() == "activo"
                new_active = st.toggle("Activo", value=is_active, key=f"adm_tog_act_{eq['id']}")
                if new_active != is_active:
                    eq["estado"] = "activo" if new_active else "inactivo"
                    upsert_equipment(eq, autor=current_user_name)
                    st.rerun()
            with col_vis:
                is_vis = bool(eq.get("visible", True))
                new_vis = st.toggle("Visible", value=is_vis, key=f"adm_tog_vis_{eq['id']}")
                if new_vis != is_vis:
                    eq["visible"] = new_vis
                    upsert_equipment(eq, autor=current_user_name)
                    st.rerun()
            with col_base:
                if st.button("🏠 Mover a base", key=f"adm_mvb_{eq['id']}", use_container_width=True):
                    c_info = comp_map.get(eq.get("empresa", ""), {})
                    eq["estado"] = "en_base"
                    if c_info.get("base_lat") is not None and c_info.get("base_lon") is not None:
                        eq["lat"] = float(c_info["base_lat"])
                        eq["lon"] = float(c_info["base_lon"])
                    eq["yacimiento"] = ""
                    eq["operadora"] = ""
                    eq["detalles"] = f"En {c_info.get('base_nombre') or 'base operativa'}"
                    upsert_equipment(eq, autor=current_user_name)
                    st.success(f"{eq.get('nombre')} movido a base.")
                    st.rerun()
            with col_del:
                if st.button("🗑️", key=f"adm_del_eq_{eq['id']}", help="Eliminar equipo"):
                    delete_equipment(eq["id"])
                    st.rerun()

    # ------------------------------------------------------------------
    # SUB-TAB 1B: PLANTAS FIJAS / INSTALACIONES OPERATIVAS
    # ------------------------------------------------------------------
    with t_fac:
        st.markdown("#### 🏭 Gestión de Plantas Fijas (PTC, PTG, CPF, EPF, Satélite, Bases)")
        facs_adm = load_fixed_facilities()
        if not facs_adm:
            st.info("Todavía no hay plantas fijas cargadas. Podés sumarlas desde la pestaña '🤝 Aportar al Mapa → 🏭 Planta Fija'.")
        else:
            for fac in facs_adm:
                cf1, cf2, cf3 = st.columns([3.5, 1.0, 0.6])
                with cf1:
                    st.markdown(
                        f"**{fac.get('nombre')}** · {fac.get('tipo')} "
                        f"<span style='font-size:0.78rem;color:#64748B;'>({fac.get('empresa') or fac.get('operadora') or '—'} · {fac.get('yacimiento') or 'Sin área'} · Autor: {fac.get('autor', 'Sistema')})</span>",
                        unsafe_allow_html=True,
                    )
                with cf2:
                    fvis = bool(fac.get("visible", True))
                    nvis = st.toggle("Visible", value=fvis, key=f"adm_fac_vis_{fac['id']}")
                    if nvis != fvis:
                        fac["visible"] = nvis
                        upsert_fixed_facility(fac, autor=current_user_name)
                        st.rerun()
                with cf3:
                    if st.button("🗑️", key=f"adm_fac_del_{fac['id']}", help="Eliminar planta fija"):
                        delete_fixed_facility(fac["id"])
                        st.rerun()

    # ------------------------------------------------------------------
    # SUB-TAB 2: EMPRESAS + IMPORTADOR SALESFORCE CSV/EXCEL
    # ------------------------------------------------------------------
    with t_emp:
        st.markdown("#### 📥 Importar Empresas desde Salesforce (CSV / Excel — Upsert)")
        sf_file = st.file_uploader("Subí el export de cuentas de Salesforce (.csv o .xlsx):", type=["csv", "xlsx", "xls"], key="adm_sf_upload")
        if sf_file is not None:
            if st.button("🚀 Procesar Importación Salesforce (Upsert)", type="primary"):
                res = import_companies_from_salesforce_file(sf_file.getvalue(), sf_file.name, autor=current_user_name)
                if res["ok"]:
                    st.success(f"✅ Importación completada: **{res['created']} creadas**, **{res['updated']} actualizadas** ({res['skipped']} omitidas).")
                    st.rerun()
                else:
                    st.error(res["error"])

        st.markdown("---")
        st.markdown("#### ➕ Alta / Edición Manual de Empresa y Base")
        with st.form("adm_form_company"):
            cc1, cc2 = st.columns(2)
            with cc1:
                c_nom = st.text_input("Nombre de Empresa *", placeholder="Nombre de la empresa")
                c_base = st.text_input("Nombre de Base", placeholder="Nombre o referencia de la base")
            with cc2:
                c_coords = st.text_input("Coordenadas de Base (Link Maps o Lat, Lon)", placeholder="Latitud, Longitud o link de Google Maps")
                c_notas = st.text_input("Notas / Rubro", placeholder="Rubro o observaciones")
            if st.form_submit_button("💾 Guardar Empresa", type="primary"):
                if not c_nom.strip():
                    st.error("Ingresá el nombre de la empresa.")
                else:
                    blat, blon = None, None
                    if c_coords.strip():
                        p = extraer_coordenadas_fn(c_coords.strip())
                        if p and p[0] is not None:
                            blat, blon = float(p[0]), float(p[1])
                    upsert_company({"nombre": c_nom.strip(), "base_nombre": c_base.strip(), "base_lat": blat, "base_lon": blon, "notas": c_notas.strip()}, autor=current_user_name)
                    st.success(f"Empresa '{c_nom.strip()}' guardada.")
                    st.rerun()

        if companies:
            st.markdown("##### 📋 Empresas Registradas")
            for comp in companies:
                ce1, ce2 = st.columns([4.5, 0.6])
                with ce1:
                    st.markdown(
                        f"**{comp.get('nombre')}** "
                        f"<span style='font-size:0.78rem;color:#64748B;'>· {comp.get('base_nombre') or 'Sin base'} · {comp.get('notas') or ''}</span>",
                        unsafe_allow_html=True,
                    )
                with ce2:
                    if st.button("🗑️", key=f"adm_del_comp_{comp['id']}", help="Eliminar empresa"):
                        delete_company(comp["id"])
                        st.rerun()

    # ------------------------------------------------------------------
    # SUB-TAB 3: BASES SULLAIR ARGENTINA
    # ------------------------------------------------------------------
    with t_bases:
        st.markdown("#### 📍 Configuración de Bases Sullair Argentina")
        st.caption("Estas coordenadas se muestran en la capa 'Bases Sullair' y se usan en tiempo real para calcular las distancias Haversine y rutas Google Maps.")
        df_b = pd.DataFrame(sullair_bases) if sullair_bases else pd.DataFrame(columns=["id", "nombre", "categoria", "lat", "lon", "coords_raw"])
        edited_b = st.data_editor(
            df_b[["id", "nombre", "categoria", "lat", "lon", "coords_raw"]],
            num_rows="dynamic",
            use_container_width=True,
            key="adm_bases_editor",
        )
        if st.button("💾 Guardar Bases Sullair", type="primary"):
            new_bases = []
            for r in edited_b.to_dict(orient="records"):
                if not str(r.get("nombre") or "").strip():
                    continue
                try:
                    lat_b = float(r["lat"])
                    lon_b = float(r["lon"])
                except (KeyError, TypeError, ValueError):
                    continue
                new_bases.append(
                    {
                        "id": str(r.get("id") or f"base_{len(new_bases)+1}").strip(),
                        "nombre": str(r["nombre"]).strip(),
                        "categoria": str(r.get("categoria") or "Base Operativa").strip(),
                        "lat": lat_b,
                        "lon": lon_b,
                        "coords_raw": str(r.get("coords_raw") or f"{lat_b:.6f}, {lon_b:.6f}").strip(),
                        "color": "#009639",
                    }
                )
            save_sullair_bases(new_bases)
            st.success("✅ Bases Sullair actualizadas correctamente.")
            st.rerun()

    # ------------------------------------------------------------------
    # SUB-TAB 4: BOT H&P, SULLAIR GO & SUPABASE SQL
    # ------------------------------------------------------------------
    with t_bots:
        st.markdown("#### 🤖 Sincronización Automática KML — Helmerich & Payne (H&P)")
        meta = load_sync_meta("hp_kml")
        if meta:
            st.info(
                f"**Última sincronización:** `{meta.get('last_sync', 'Nunca')}` | "
                f"**Estado:** {'✅ OK' if meta.get('ok') else '❌ Error: ' + str(meta.get('error', ''))} | "
                f"**RIGs actuales:** {meta.get('rigs_current', 0)} | **Próximas (NEW):** {meta.get('rigs_future', 0)}"
            )
        else:
            st.info("Aún no se ejecutó ninguna sincronización manual o automática de H&P.")

        st.caption(f"URL KML configurada: `{HP_KML_URL}`")
        if st.button("🔄 Sincronizar H&P ahora", type="primary", key="adm_btn_sync_hp"):
            with st.spinner("Descargando y procesando KML de H&P..."):
                res = sync_hp_kml_to_store(gdf=gdf_completo, col_nombre=col_nombre, col_operadora=col_operadora)
            if res.get("ok"):
                _sso_adm = st.session_state.get("_sullapps_sso_payload") or {}
                track_sullapps_event(
                    "petromaps",
                    str(_sso_adm.get("username") or ""),
                    "gis_sync",
                    event_label="H&P KML",
                    meta={"source": "hp_kml", "rigs": res.get("rigs_synced", 0)},
                )
                st.success(f"✅ Sincronizados {res.get('rigs_synced', 0)} RIGs ({res.get('rigs_current', 0)} actuales, {res.get('rigs_future', 0)} NEW).")
                st.rerun()
            else:
                st.error(f"Error al sincronizar H&P: {res.get('error')}")

        st.markdown("---")
        st.markdown("#### 🌍 Sincronización Automática GIS — Instalaciones Fijas (Neuquén + Nación)")
        gis_meta = load_sync_meta("gis_facilities")
        if gis_meta:
            st.info(
                f"**Última sync GIS:** `{gis_meta.get('last_sync', 'Nunca')}` | "
                f"**Nuevas:** {gis_meta.get('inserted', 0)} | **Actualizadas:** {gis_meta.get('updated', 0)} | "
                f"**Omitidas (duplicado/manual):** {gis_meta.get('skipped_dup', 0)} | **Total:** {gis_meta.get('total_facilities', 0)}"
            )
            srcs = gis_meta.get("sources") or {}
            for s_key, s_info in srcs.items():
                lbl_s = "Neuquén (GeoServer WFS)" if s_key == "wfs_neuquen" else "Nación (CKAN Res. 319/93)"
                if s_info.get("ok"):
                    st.caption(f"✅ {lbl_s}: {s_info.get('fetched', 0)} instalaciones leídas")
                else:
                    st.caption(f"⚠️ {lbl_s}: {s_info.get('error', 'Sin respuesta')}")

        cg1, cg2 = st.columns(2)
        with cg1:
            chk_sync_nqn = st.checkbox("Incluir Neuquén (GeoServer WFS)", value=True, key="adm_chk_gis_nqn")
        with cg2:
            chk_sync_nac = st.checkbox("Incluir Nación (CKAN datos.gob.ar · Res. 319/93)", value=True, key="adm_chk_gis_nac")

        cb_gis1, cb_gis2, cb_gis3 = st.columns(3)
        with cb_gis1:
            if st.button("🔄 Sincronizar Instalaciones GIS", type="primary", use_container_width=True, key="adm_btn_sync_gis"):
                with st.spinner("Consultando Neuquén WFS y Nación CKAN (respetando registros manuales)..."):
                    res_gis = sync_gis_facilities(sync_neuquen=chk_sync_nqn, sync_nacion=chk_sync_nac)
                if res_gis.get("ok"):
                    _sso_adm = st.session_state.get("_sullapps_sso_payload") or {}
                    track_sullapps_event(
                        "petromaps",
                        str(_sso_adm.get("username") or ""),
                        "gis_sync",
                        event_label="GIS Instalaciones",
                        meta={"inserted": res_gis.get("inserted", 0), "updated": res_gis.get("updated", 0)},
                    )
                    st.success(
                        f"✅ Sync GIS finalizada: **{res_gis['inserted']} nuevas**, **{res_gis['updated']} actualizadas**, "
                        f"**{res_gis['skipped_dup']} omitidas**."
                    )
                    st.rerun()
                else:
                    st.warning("No se pudo conectar con ninguna fuente GIS en este momento. Revisá el estado por fuente arriba.")
        with cb_gis2:
            if st.button("🧹 Migrar y Reclasificar Fijas", use_container_width=True, key="adm_btn_migrate_fac"):
                m_res = migrate_and_classify_fixed_facilities()
                st.success(
                    f"✅ Migración completada: **{m_res['migrated_from_equipment']} migradas**, **{m_res['reclassified']} reclasificadas**."
                )
                st.rerun()
        with cb_gis3:
            if st.button("✨ Sanear Tildes / Mojibake", use_container_width=True, key="adm_btn_sanitize_utf8"):
                s_res = sanitize_all_stored_facilities()
                st.success(f"✅ Saneamiento finalizado: **{s_res['fixed']} registros corregidos** de {s_res['checked']} revisados.")
                st.rerun()

        st.markdown("---")
        st.markdown("#### 🗺️ Áreas Hidrocarburíferas Nacionales (Río Negro, La Pampa y Sur de Mendoza)")
        st.caption("Complementa el shapefile provincial de Neuquén con las concesiones nacionales de la Cuenca Neuquina.")
        ca_n1, ca_n2 = st.columns(2)
        with ca_n1:
            if st.button("🌍 Sincronizar Áreas Nacionales (CKAN)", use_container_width=True, key="adm_btn_sync_areas_nac"):
                with st.spinner("Descargando concesiones de explotación de la Cuenca Neuquina..."):
                    res_an = sync_national_areas_cuenca_neuquina()
                if res_an.get("ok"):
                    st.success(f"✅ Cargadas **{res_an['count']} áreas** fuera de Neuquén: {res_an.get('by_provincia', {})}.")
                    st.cache_data.clear()
                    st.rerun()
                else:
                    st.warning(f"⚠️ {res_an.get('error', 'No se pudo descargar.')}")
        with ca_n2:
            st.markdown(f"[⬇️ Descargar ZIP oficial Concesiones]({NACION_CONCESIONES_DIRECT_ZIP_URL})")
            up_an = st.file_uploader("O subir ZIP de Concesiones manualmente:", type=["zip"], key="adm_up_areas_nac")
            if up_an is not None and st.button("Procesar ZIP de Áreas Nacionales", key="adm_btn_proc_an"):
                res_an_m = sync_national_areas_cuenca_neuquina(file_bytes=up_an.getvalue())
                if res_an_m.get("ok"):
                    st.success(f"✅ Cargadas **{res_an_m['count']} áreas**: {res_an_m.get('by_provincia', {})}.")
                    st.cache_data.clear()
                    st.rerun()
                else:
                    st.error(res_an_m.get("error", "Error procesando ZIP."))

        with st.expander("📤 Respaldo manual: Subir CSV o ZIP-SHP de Nación (Res. 319/93)", expanded=True):
            st.markdown(
                f"Si el servidor de Energía Nación bloquea la IP de Streamlit Cloud, descargá el CSV oficial desde tu navegador "
                f"([⬇️ Descargar CSV oficial Res. 319/93]({NACION_RES319_DIRECT_CSV_URL})) y subilo acá abajo:"
            )
            nac_file = st.file_uploader("Archivo CSV o ZIP (Shapefile) de Nación:", type=["csv", "zip"], key="adm_nac_manual_file")
            if nac_file is not None and st.button("Importar archivo de Nación (con deduplicación)", key="adm_btn_imp_nac_file"):
                with st.spinner("Procesando archivo de Nación..."):
                    res_man = import_nacion_facilities_from_file(nac_file.getvalue(), nac_file.name)
                if res_man.get("ok"):
                    st.success(f"✅ Importación manual completada: **{res_man['inserted']} nuevas**, **{res_man['updated']} actualizadas**, **{res_man['skipped_dup']} omitidas**.")
                    st.rerun()
                else:
                    st.error(res_man.get("error", "Error al procesar el archivo."))

        if actualizar_datos_fn or restaurar_backup_fn:
            st.markdown("---")
            st.markdown("#### 🗺️ Cartografía Provincial Neuquén (Backup y Restauración)")
            ccart1, ccart2 = st.columns(2)
            with ccart1:
                if actualizar_datos_fn and st.button("🔄 Actualizar Shapefile Neuquén", use_container_width=True, key="adm_btn_upd_shp"):
                    actualizar_datos_fn()
            with ccart2:
                if restaurar_backup_fn and st.button("↩️ Restaurar Backup Anterior", use_container_width=True, key="adm_btn_rbk_shp"):
                    restaurar_backup_fn()

        st.markdown("---")
        st.markdown("#### 📡 Integración dbSmartFleet (Flota Sullair en Vivo)")
        dbsf_cfg = get_dbsmartfleet_config()
        dbsf_creds = get_dbsmartfleet_credentials()
        dbsf_stat = load_dbsmartfleet_status()

        c_db1, c_db2 = st.columns([2, 1.4])
        with c_db1:
            new_dbsf_enabled = st.toggle(
                "Habilitar capa Flota Sullair en Vivo",
                value=bool(dbsf_cfg.get("dbsmartfleet_enabled", False)),
                key="adm_tog_dbsmartfleet_enabled",
                help="Si está en OFF, la capa desaparece del mapa, filtros y header para todos los usuarios y no se consulta el endpoint.",
            )
            new_keep_snap = st.checkbox(
                "Mantener último snapshot cacheado si falla autenticación (401/403)",
                value=bool(dbsf_cfg.get("keep_snapshot_on_auth_error", False)),
                key="adm_chk_dbsf_keep_snap",
            )
            if (
                new_dbsf_enabled != bool(dbsf_cfg.get("dbsmartfleet_enabled", False))
                or new_keep_snap != bool(dbsf_cfg.get("keep_snapshot_on_auth_error", False))
            ):
                set_dbsmartfleet_config(new_dbsf_enabled, keep_snapshot_on_auth_error=new_keep_snap)
                st.toast("Configuración de dbSmartFleet guardada.")
                st.rerun()

        with c_db2:
            if not dbsf_creds.get("api_url"):
                st.warning("Falta `DBSMARTFLEET_API_URL` en `secrets.toml`.")
            else:
                auth_info = []
                if dbsf_creds.get("bearer_token"):
                    auth_info.append("Bearer")
                if dbsf_creds.get("cookie"):
                    auth_info.append("Cookie")
                st.caption(
                    f"Endpoint configurado en secrets · Auth opcional: {', '.join(auth_info) if auth_info else 'Ninguna'}"
                )
            if st.button("🔄 Sincronizar ahora", type="primary", use_container_width=True, key="adm_btn_sync_dbsf"):
                with st.spinner("Consultando telemetría de dbSmartFleet..."):
                    res_db = fetch_dbsmartfleet_vehicles(
                        gdf=gdf_completo,
                        col_nombre=col_nombre,
                        col_operadora=col_operadora,
                        force_refresh=True,
                    )
                if res_db.get("ok"):
                    st.success(
                        f"✅ Sincronizados **{res_db.get('total', 0)} equipos** "
                        f"({res_db.get('cuenca_neuquina', 0)} en Cuenca Neuquina, "
                        f"{res_db.get('alquilados', 0)} alquilados, "
                        f"{res_db.get('service_alerts', 0)} con alerta/próx. service)."
                    )
                    st.rerun()
                elif res_db.get("auth_error"):
                    st.error(f"🔐 {res_db.get('error')}")
                else:
                    st.warning(f"⚠️ {res_db.get('error')}")

        if dbsf_stat:
            if dbsf_stat.get("auth_error"):
                st.error(
                    f"🔐 **Último estado ({str(dbsf_stat.get('last_sync', ''))[:16]}):** "
                    f"{dbsf_stat.get('error', 'El endpoint requiere autenticación; cargá credenciales en secrets o desactivá el toggle.')}"
                )
            elif not dbsf_stat.get("ok") and dbsf_stat.get("error"):
                st.warning(
                    f"⚠️ **Último estado ({str(dbsf_stat.get('last_sync', ''))[:16]}):** {dbsf_stat.get('error')}"
                )
            else:
                st.info(
                    f"**Última sync dbSmartFleet:** `{str(dbsf_stat.get('last_sync', 'Nunca'))[:19]}` | "
                    f"**Total:** {dbsf_stat.get('total', 0)} | "
                    f"**Cuenca Neuquina:** {dbsf_stat.get('cuenca_neuquina', 0)} | "
                    f"**Alquilados:** {dbsf_stat.get('alquilados', 0)} | "
                    f"**Próx. service / alerta:** {dbsf_stat.get('service_alerts', 0)}"
                )

        st.markdown("---")
        st.markdown("#### 🛰️ Futura Integración: Sullair Go")
        sg_status = SullairGoConnector().get_status()
        st.caption(f"Endpoint preparado: `{sg_status['target_url']}` — {sg_status['message']}")

        with st.expander("🗄️ Script SQL para habilitar persistencia en Supabase (ejecutar 1 vez)", expanded=False):
            st.code(SUPABASE_SQL_SCHEMA, language="sql")
