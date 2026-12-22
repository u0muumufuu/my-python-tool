"""機動物理量計算パッケージ。時間積分、荷重積分、エンジンモデルとは独立。"""
from .models import Aircraft, Engine, Thrust, G0
from .atmosphere import FlightCondition, AtmosphereProvider, StandardAtmosphere, resolve_flight
from .aerodynamics import AeroConfig, AeroTable, AeroDomainError
from .solver import ManeuverCase, ManeuverSolver, ManeuverResult, Unknown, Target, TrimError

__all__ = [
    "Aircraft", "Engine", "Thrust", "G0", "FlightCondition", "AtmosphereProvider",
    "StandardAtmosphere", "resolve_flight", "AeroConfig", "AeroTable", "AeroDomainError",
    "ManeuverCase", "ManeuverSolver", "ManeuverResult", "Unknown", "Target", "TrimError",
]
