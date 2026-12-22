"""
PetroMaps — Componentes UI para Capas de Flotas, Mapa Colaborativo,
Alertas de Permanencia y Panel de Administración.
"""

from __future__ import annotations

from datetime import datetime, timezone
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
    load_companies,
    load_equipment,
    load_fixed_facilities,
    load_sync_meta,
    save_sullair_bases,
    upsert_company,
    upsert_equipment,
    upsert_fixed_facility,
)
from .geo_helpers import (
    EQUIPMENT_FAMILIES,
    FAMILY_NAMES,
    FIXED_FACILITY_TYPES,
    build_pin_popup_html,
    build_pin_tooltip_html,
    build_svg_pin_icon,
    compute_staleness_alerts,
    resolve_area_operadora,
)
from .hp_kml_sync import HP_KML_URL, sync_hp_kml_to_store
from .salesforce_import import import_companies_from_salesforce_file
from .sullair_go import SullairGoConnector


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


def add_fleet_and_bases_layers_to_map(
    mapa: folium.Map,
    sullair_bases: List[Dict[str, Any]],
    equipment_list: List[Dict[str, Any]],
    gdf_completo=None,
    col_nombre: str = "nombre",
    col_operadora: str = "operador",
    show_sullair_bases: bool = True,
    show_future_new: bool = True,
    show_inactive_or_base: bool = False,
    filter_companies: Optional[List[str]] = None,
    filter_families: Optional[List[str]] = None,
    filter_yacimientos: Optional[List[str]] = None,
    fixed_facilities: Optional[List[Dict[str, Any]]] = None,
    show_fixed_facilities: bool = True,
    layer_control_collapsed: bool = True,
) -> None:
    """
    Agrega al mapa Folium:
    1. Capa independiente 'Bases Sullair Argentina' (prendible/apagable).
    2. Una capa por cada Empresa (tratando a H&P igual que a cualquier otra empresa).
    3. Capa independiente 'Próximas Locaciones (NEW)' con estilo visual diferenciado.
    4. LayerControl interactivo (se conserva 100% en la exportación HTML offline).
    """
    # 1. Capa independiente: Bases Sullair Argentina
    fg_sullair = folium.FeatureGroup(name="🏢 Bases Sullair Argentina", show=show_sullair_bases)
    for pf in sullair_bases or []:
        try:
            lat = float(pf["lat"])
            lon = float(pf["lon"])
        except (KeyError, TypeError, ValueError):
            continue
        yac, op = resolve_area_operadora(lat, lon, gdf_completo, col_nombre, col_operadora)
        tt = build_pin_tooltip_html(
            title=str(pf.get("nombre", "Base Sullair")),
            empresa="Sullair Argentina",
            familia="Base / Logística",
            lat=lat,
            lon=lon,
            sullair_bases=sullair_bases,
            estado="activo",
            yacimiento=yac or str(pf.get("categoria", "Base Sullair")),
            operadora=op or "Sullair Argentina S.A.",
            detalles=str(pf.get("coords_raw", "")),
        )
        pop = build_pin_popup_html(
            title=str(pf.get("nombre", "Base Sullair")),
            empresa="Sullair Argentina",
            familia="Base / Logística",
            lat=lat,
            lon=lon,
            sullair_bases=sullair_bases,
            estado="activo",
            yacimiento=yac or str(pf.get("categoria", "Base Sullair")),
            operadora=op or "Sullair Argentina S.A.",
            detalles=str(pf.get("coords_raw", "")),
        )
        folium.Marker(
            location=[lat, lon],
            tooltip=folium.Tooltip(tt, sticky=True),
            popup=folium.Popup(pop, max_width=350),
            icon=build_svg_pin_icon("Base / Logística", is_future=False, estado="activo", label_badge=str(pf.get("nombre", ""))[:14]),
        ).add_to(fg_sullair)
    fg_sullair.add_to(mapa)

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
                autor=str(eq.get("autor") or ""),
                updated_at=str(eq.get("updated_at") or ""),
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
                autor=str(eq.get("autor") or ""),
                updated_at=str(eq.get("updated_at") or ""),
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
            )
            folium.Marker(
                location=[nlat, nlon],
                tooltip=folium.Tooltip(tt, sticky=True),
                popup=folium.Popup(pop, max_width=360),
                icon=build_svg_pin_icon(familia, is_future=True, estado="activo"),
            ).add_to(fg_new)

            # Línea punteada conectando ubicación actual -> próxima locación NEW
            if eq.get("lat") is not None and eq.get("lon") is not None:
                folium.PolyLine(
                    locations=[[float(eq["lat"]), float(eq["lon"])], [nlat, nlon]],
                    color="#F59E0B",
                    weight=2.2,
                    opacity=0.8,
                    dash_array="6, 6",
                    tooltip=f"Próximo DTM: {eq.get('nombre', '')} → NEW",
                ).add_to(fg_new)
        fg_new.add_to(mapa)

    # 5. Capa independiente: Plantas Fijas e Instalaciones Operativas (PTC, PTG, CPF, EPF, Satélite, Bases)
    visible_facs = [f for f in (fixed_facilities or []) if f.get("visible", True) and f.get("lat") is not None and f.get("lon") is not None]
    if visible_facs:
        fg_fac = folium.FeatureGroup(name=f"🏭 Plantas Fijas / Instalaciones ({len(visible_facs)})", show=show_fixed_facilities)
        for fac in visible_facs:
            flat = float(fac["lat"])
            flon = float(fac["lon"])
            fyac = str(fac.get("yacimiento") or "").strip()
            fop = str(fac.get("operadora") or "").strip()
            if not fyac or not fop:
                r_yac, r_op = resolve_area_operadora(flat, flon, gdf_completo, col_nombre, col_operadora)
                fyac = fyac or r_yac
                fop = fop or r_op

            ftipo = str(fac.get("tipo") or "Planta Fija")
            femp = str(fac.get("empresa") or fop or "Operadora")
            fnom = str(fac.get("nombre") or "Instalación Fija")

            tt = build_pin_tooltip_html(
                title=fnom,
                empresa=femp,
                familia="Planta / Instalación Fija",
                lat=flat,
                lon=flon,
                sullair_bases=sullair_bases,
                estado="activo",
                is_future=False,
                yacimiento=fyac,
                operadora=fop or femp,
                detalles=f"{ftipo}" + (f" — {fac.get('detalles')}" if fac.get("detalles") else ""),
                autor=str(fac.get("autor") or ""),
                updated_at=str(fac.get("updated_at") or ""),
            )
            pop = build_pin_popup_html(
                title=fnom,
                empresa=femp,
                familia="Planta / Instalación Fija",
                lat=flat,
                lon=flon,
                sullair_bases=sullair_bases,
                estado="activo",
                is_future=False,
                yacimiento=fyac,
                operadora=fop or femp,
                detalles=f"{ftipo}" + (f" — {fac.get('detalles')}" if fac.get("detalles") else ""),
                autor=str(fac.get("autor") or ""),
                updated_at=str(fac.get("updated_at") or ""),
            )
            folium.Marker(
                location=[flat, flon],
                tooltip=folium.Tooltip(tt, sticky=True),
                popup=folium.Popup(pop, max_width=360),
                icon=build_svg_pin_icon("Planta / Instalación Fija", is_future=False, estado="activo", label_badge=fnom[:14]),
            ).add_to(fg_fac)
        fg_fac.add_to(mapa)

    folium.LayerControl(position="topright", collapsed=layer_control_collapsed).add_to(mapa)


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
        "Cualquier usuario de SullApps puede cargar un equipo móvil, enriquecer una locación existente "
        "(ej. Set de Fractura + Wireline + arena a granel/cajas) o registrar una **Planta Fija** (PTC, PTG, CPF, EPF, Satélite) "
        "incluso usando el **GPS del teléfono in situ**. Cada aporte queda firmado con tu nombre."
    )
    render_gps_capture_widget()
    render_icon_legend_strip()

    tab_col_eq, tab_col_fac = st.tabs([
        "🚜 Equipo / Locación Móvil",
        "🏭 Planta Fija / Base Operativa (PTC, PTG, CPF, EPF, Satélite)",
    ])

    companies = load_companies()
    company_names = [c["nombre"] for c in companies]
    equipment = load_equipment()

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

        with st.form("form_colab_aporte", clear_on_submit=False):
            c1, c2, c3 = st.columns([1.4, 1.4, 1.2])
            with c1:
                emp_opts = company_names + ["➕ Otra empresa..."]
                def_emp_idx = emp_opts.index(selected_eq["empresa"]) if (selected_eq and selected_eq.get("empresa") in emp_opts) else 0
                emp_sel = st.selectbox("Empresa Principal *", options=emp_opts, index=def_emp_idx)
                emp_other = st.text_input("Si elegiste 'Otra empresa', escribila acá:", value="")
            with c2:
                eq_name = st.text_input(
                    "Nombre / Interno del Equipo Principal *",
                    value=selected_eq.get("nombre", "") if selected_eq else "",
                    placeholder="Ej: F10, Set Frac 04, CT-12",
                )
            with c3:
                def_fam_idx = FAMILY_NAMES.index(selected_eq["familia"]) if (selected_eq and selected_eq.get("familia") in FAMILY_NAMES) else 0
                fam_sel = st.selectbox("Familia / Tipo de Equipo *", options=FAMILY_NAMES, index=def_fam_idx)

            c4, c5 = st.columns([2, 1])
            with c4:
                default_coords_str = ""
                if selected_eq and selected_eq.get("lat") is not None and selected_eq.get("lon") is not None:
                    default_coords_str = f"{selected_eq['lat']}, {selected_eq['lon']}"
                elif st.session_state.get("ultimas_coordenadas"):
                    lat_u, lon_u = st.session_state["ultimas_coordenadas"]
                    default_coords_str = f"{lat_u:.6f}, {lon_u:.6f}"
                coords_txt = st.text_input(
                    "Ubicación Actual (GPS copiado, Link de Google Maps o Coordenadas Decimal / GMS):",
                    value=default_coords_str,
                    placeholder="Ej: -38.3412, -68.8123 o pegá un link de Google Maps",
                )
            with c5:
                est_opts = ["activo", "en_base", "inactivo"]
                def_est_idx = est_opts.index(selected_eq.get("estado", "activo")) if (selected_eq and selected_eq.get("estado") in est_opts) else 0
                est_sel = st.selectbox("Estado:", options=est_opts, index=def_est_idx, format_func=lambda s: {"activo": "Operativo Actual", "en_base": "En Base", "inactivo": "Inactivo"}.get(s, s))

            next_coords_txt = st.text_input(
                "Próxima Locación / NEW (opcional — Link Google Maps o Coordenadas):",
                value=(
                    f"{selected_eq['next_lat']}, {selected_eq['next_lon']}"
                    if (selected_eq and selected_eq.get("next_lat") is not None and selected_eq.get("next_lon") is not None)
                    else ""
                ),
                placeholder="Dejar vacío si no tiene próxima locación definida",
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
                    "tipo": st.column_config.SelectboxColumn("Tipo / Servicio Adicional", options=FAMILY_NAMES + ["Arena / Proppant", "Agua / Bombas", "Otro Servicio"], default="Wireline"),
                    "empresa": st.column_config.TextColumn("Empresa Adicional (ej: SLB, Halliburton)"),
                    "detalle": st.column_config.TextColumn("Detalle (ej: Arena en cajas, A granel, Perfilaje)"),
                },
                key="colab_extras_editor",
            )

            detalles_txt = st.text_area(
                "Notas / Detalles Operativos de la Locación:",
                value=selected_eq.get("detalles", "") if selected_eq else "",
                placeholder="Ej: Operando con arena a granel, 2 generadores Sullair de soporte, acceso por RP 17...",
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
                        "extras": clean_extras,
                        "detalles": detalles_txt.strip(),
                        "source": "colaborativo",
                    }
                    upsert_equipment(payload, autor=current_user_name)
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
    # SUB-TAB COLABORATIVO 2: PLANTAS FIJAS / INSTALACIONES OPERATIVAS
    # ------------------------------------------------------------------
    with tab_col_fac:
        st.markdown("#### 🏭 Registrar Planta Fija o Base Operativa (PTC, PTG, CPF, EPF, Satélite)")
        st.caption("Las instalaciones fijas se muestran en su propia capa del mapa y no generan alertas de permanencia.")
        fixed_facs = load_fixed_facilities()

        with st.form("form_colab_planta_fija", clear_on_submit=False):
            fc1, fc2, fc3 = st.columns([1.4, 1.4, 1.2])
            with fc1:
                fac_name = st.text_input("Nombre de la Planta / Instalación *", placeholder="Ej: PTC Loma Campana, EPF Bajada del Palo")
            with fc2:
                fac_type = st.selectbox("Tipo de Instalación Fija *", options=FIXED_FACILITY_TYPES)
            with fc3:
                fac_emp = st.text_input("Operadora / Empresa", placeholder="Ej: YPF, Vista, Pluspetrol, PAE")

            fac_coords = st.text_input(
                "Ubicación (Pegá las coordenadas del botón GPS In Situ, Link Google Maps o Decimal/GMS) *:",
                value=(
                    f"{st.session_state['ultimas_coordenadas'][0]:.6f}, {st.session_state['ultimas_coordenadas'][1]:.6f}"
                    if st.session_state.get("ultimas_coordenadas")
                    else ""
                ),
                placeholder="Ej: -38.341250, -68.812340",
            )
            fac_det = st.text_area(
                "Detalles / Referencias de acceso / Equipos en sitio:",
                placeholder="Ej: Ingreso por RP 17 km 42, requiere inducción en portería, 3 generadores Sullair instalados...",
                height=70,
            )
            if st.form_submit_button("💾 Guardar Planta Fija en el Mapa", type="primary", use_container_width=True):
                if not fac_name.strip() or not fac_coords.strip():
                    st.error("Completá el nombre y las coordenadas de la instalación.")
                else:
                    p_fac = extraer_coordenadas_fn(fac_coords.strip())
                    if not p_fac or p_fac[0] is None:
                        st.error("No se pudieron interpretar las coordenadas o el link de Google Maps.")
                    else:
                        flat_v, flon_v = float(p_fac[0]), float(p_fac[1])
                        fyac, fop = resolve_area_operadora(flat_v, flon_v, gdf_completo, col_nombre, col_operadora)
                        upsert_fixed_facility(
                            {
                                "nombre": fac_name.strip(),
                                "tipo": fac_type,
                                "empresa": fac_emp.strip() or fop,
                                "lat": flat_v,
                                "lon": flon_v,
                                "yacimiento": fyac,
                                "operadora": fop or fac_emp.strip(),
                                "detalles": fac_det.strip(),
                                "visible": True,
                            },
                            autor=current_user_name,
                        )
                        st.success(f"✅ Planta fija **{fac_name.strip()}** guardada por **{current_user_name}**.")
                        st.rerun()

        if fixed_facs:
            st.markdown("##### 📋 Plantas e Instalaciones Fijas Registradas")
            st.dataframe(
                pd.DataFrame(fixed_facs)[["nombre", "tipo", "empresa", "yacimiento", "operadora", "detalles", "autor", "updated_at"]],
                use_container_width=True,
                hide_index=True,
            )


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
                c_nom = st.text_input("Nombre de Empresa *", placeholder="Ej: Nabors")
                c_base = st.text_input("Nombre de Base", placeholder="Ej: Base Nabors Neuquén")
            with cc2:
                c_coords = st.text_input("Coordenadas de Base (Link Maps o Lat, Lon)", placeholder="-38.9125, -68.0985")
                c_notas = st.text_input("Notas / Rubro", placeholder="Perforación / Fractura")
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
            st.dataframe(
                pd.DataFrame(companies)[["nombre", "base_nombre", "base_lat", "base_lon", "salesforce_id", "notas"]],
                use_container_width=True,
                hide_index=True,
            )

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
                st.success(f"✅ Sincronizados {res.get('rigs_synced', 0)} RIGs ({res.get('rigs_current', 0)} actuales, {res.get('rigs_future', 0)} NEW).")
                st.rerun()
            else:
                st.error(f"Error al sincronizar H&P: {res.get('error')}")

        st.markdown("---")
        st.markdown("#### 🛰️ Futura Integración: Sullair Go")
        sg_status = SullairGoConnector().get_status()
        st.caption(f"Endpoint preparado: `{sg_status['target_url']}` — {sg_status['message']}")

        with st.expander("🗄️ Script SQL para habilitar persistencia en Supabase (ejecutar 1 vez)", expanded=False):
            st.code(SUPABASE_SQL_SCHEMA, language="sql")
