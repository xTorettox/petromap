"""
PetroMaps — Importador de Empresas desde archivos CSV / Excel exportados de Salesforce.
Aplica lógica upsert (crea si es nueva, actualiza si ya existe).
"""

from __future__ import annotations

import io
from typing import Any, Dict, Tuple

import pandas as pd

from .fleet_store import load_companies, upsert_company


def _find_col(df: pd.DataFrame, candidates: Tuple[str, ...]) -> str:
    norm_map = {str(c).strip().lower(): c for c in df.columns}
    for cand in candidates:
        if cand in norm_map:
            return norm_map[cand]
    for cand in candidates:
        for norm_k, orig in norm_map.items():
            if cand in norm_k:
                return orig
    return ""


def import_companies_from_salesforce_file(file_bytes: bytes, filename: str, autor: str = "Admin") -> Dict[str, Any]:
    """
    Lee un CSV o XLSX de Salesforce y realiza upsert en `pm_companies`.
    Devuelve resumen: {ok, created, updated, skipped, total, error}.
    """
    ext = (filename or "").lower().rsplit(".", 1)[-1]
    try:
        if ext in ("xlsx", "xls"):
            df = pd.read_excel(io.BytesIO(file_bytes))
        else:
            # Detectar separador automáticamente (, o ;) y encoding UTF-8 / Latin-1
            try:
                text = file_bytes.decode("utf-8-sig")
            except UnicodeDecodeError:
                text = file_bytes.decode("latin-1")
            sep = ";" if text.count(";") > text.count(",") else ","
            df = pd.read_csv(io.StringIO(text), sep=sep)
    except Exception as exc:
        return {"ok": False, "error": f"No se pudo leer el archivo: {exc}", "created": 0, "updated": 0, "skipped": 0, "total": 0}

    if df.empty:
        return {"ok": False, "error": "El archivo está vacío.", "created": 0, "updated": 0, "skipped": 0, "total": 0}

    col_name = _find_col(df, ("account name", "nombre de la cuenta", "razon social", "razón social", "empresa", "nombre", "cliente", "account"))
    if not col_name:
        return {
            "ok": False,
            "error": "No se encontró una columna de nombre de empresa (ej: 'Account Name', 'Nombre de la cuenta' o 'Empresa').",
            "created": 0,
            "updated": 0,
            "skipped": 0,
            "total": 0,
        }

    col_sfid = _find_col(df, ("account id", "salesforce_id", "id de cuenta", "id"))
    col_base = _find_col(df, ("base", "billing city", "ciudad", "localidad", "sucursal", "base_nombre"))
    col_lat = _find_col(df, ("base_lat", "latitud", "latitude", "lat"))
    col_lon = _find_col(df, ("base_lon", "longitud", "longitude", "lon", "lng"))
    col_notes = _find_col(df, ("description", "descripcion", "descripción", "industry", "industria", "sector", "notas", "rubro"))

    existing_names = {str(c.get("nombre", "")).strip().lower() for c in load_companies()}
    created = 0
    updated = 0
    skipped = 0

    for _, row in df.iterrows():
        raw_name = row.get(col_name)
        if pd.isna(raw_name) or not str(raw_name).strip():
            skipped += 1
            continue
        name = str(raw_name).strip()
        is_existing = name.lower() in existing_names

        payload: Dict[str, Any] = {"nombre": name}
        if col_sfid and not pd.isna(row.get(col_sfid)):
            payload["salesforce_id"] = str(row.get(col_sfid)).strip()
        if col_base and not pd.isna(row.get(col_base)):
            payload["base_nombre"] = str(row.get(col_base)).strip()
        if col_lat and not pd.isna(row.get(col_lat)):
            payload["base_lat"] = row.get(col_lat)
        if col_lon and not pd.isna(row.get(col_lon)):
            payload["base_lon"] = row.get(col_lon)
        if col_notes and not pd.isna(row.get(col_notes)):
            payload["notas"] = str(row.get(col_notes)).strip()

        upsert_company(payload, autor=f"{autor} (Salesforce)")
        if is_existing:
            updated += 1
        else:
            created += 1
            existing_names.add(name.lower())

    return {
        "ok": True,
        "error": "",
        "created": created,
        "updated": updated,
        "skipped": skipped,
        "total": created + updated,
    }
