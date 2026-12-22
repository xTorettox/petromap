"""
PetroMaps — Módulo Stub para Futura Integración con Sullair Go (Telemetría de Flota).
URL objetivo: https://www.go.sullairargentina.com/administracion/mapa-comercial

Este módulo queda desacoplado para conectar a futuro la flota propia de Sullair
(generadores, compresores, torres, plataformas) vía API autenticada o worker Playwright,
mapeando cada equipo directamente al esquema estándar de `services.fleet_store`.
"""

from __future__ import annotations

from typing import Any, Dict, List

SULLAIR_GO_MAPA_COMERCIAL_URL = "https://www.go.sullairargentina.com/administracion/mapa-comercial"


class SullairGoConnector:
    """Conector desacoplado (stub) para futura ingesta de telemetría desde Sullair Go."""

    def __init__(self, username: str = "", password: str = "", api_token: str = "") -> None:
        self.username = username
        self.password = password
        self.api_token = api_token
        self.base_url = SULLAIR_GO_MAPA_COMERCIAL_URL

    def is_configured(self) -> bool:
        return bool(self.api_token or (self.username and self.password))

    def fetch_live_fleet(self) -> List[Dict[str, Any]]:
        """
        Retorna una lista de equipos normalizados al esquema de `pm_equipment`
        (`familia="Equipo Sullair"`, `empresa="Sullair Argentina"`, `source="sullair_go"`).

        TODO (Próxima fase):
        1. Autenticar sesión contra Sullair Go (API REST o Playwright headless).
        2. Extraer coordenadas GPS, horómetro, cliente asignado y estado operativo.
        3. Devolver registros listos para `fleet_store.bulk_upsert_equipment(...)`.
        """
        return []

    def get_status(self) -> Dict[str, Any]:
        return {
            "configured": self.is_configured(),
            "enabled": False,
            "target_url": self.base_url,
            "message": "Módulo Sullair Go listo para integración futura (API / Playwright).",
        }
