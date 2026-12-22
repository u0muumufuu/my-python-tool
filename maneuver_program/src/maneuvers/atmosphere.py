"""大気・速度変換の接続窓口。既存utilsクラスとの変換はここだけでよい。"""
from dataclasses import dataclass, asdict
from typing import Protocol
import math
import numpy as np
from scipy.optimize import brentq
from .models import G0

R = 287.05287
GAMMA = 1.4
P0 = 101325.0
T0 = 288.15
RHO0 = P0 / (R * T0)
A0 = math.sqrt(GAMMA * R * T0)


@dataclass(frozen=True)
class FlightCondition:
    altitude_m: float
    Mach: float
    TAS_m_s: float
    CAS_m_s: float
    EAS_m_s: float
    pressure_Pa: float
    temperature_K: float
    density_kg_m3: float
    sound_speed_m_s: float
    viscosity_Pa_s: float
    g_m_s2: float = G0

    def __post_init__(self):
        for k, v in asdict(self).items():
            if not np.isfinite(v) or (k != "altitude_m" and v <= 0):
                raise ValueError(f"FlightCondition.{k}: 不正な値")
        if not np.isclose(self.TAS_m_s, self.Mach * self.sound_speed_m_s, rtol=1e-5):
            raise ValueError("Mach、TAS、音速が整合しません")

    @property
    def q_inf_Pa(self):
        return 0.5 * self.density_kg_m3 * self.TAS_m_s**2

    def reynolds(self, length_m):
        return self.density_kg_m3 * self.TAS_m_s * length_m / self.viscosity_Pa_s

    def to_dict(self, length_m):
        return dict(asdict(self), q_inf_Pa=self.q_inf_Pa, Re=self.reynolds(length_m))


class AtmosphereProvider(Protocol):
    def resolve(self, altitude_m: float, speed_kind: str,
                speed_value: float) -> FlightCondition: ...


def resolve_flight(altitude_m, speed_kind, speed_value, provider=None):
    """本体が呼ぶ唯一の窓口。providerに既存utilsのアダプタを渡す。"""
    kind = speed_kind.upper()
    if kind not in {"MACH", "TAS", "CAS", "EAS"}:
        raise ValueError("speed_kind は Mach/TAS/CAS/EAS")
    if not np.isfinite(altitude_m) or not np.isfinite(speed_value) or speed_value <= 0:
        raise ValueError("高度と速度の入力が不正")
    provider = StandardAtmosphere() if provider is None else provider
    result = provider.resolve(float(altitude_m), kind, float(speed_value))
    if not isinstance(result, FlightCondition):
        raise TypeError("provider.resolve は FlightCondition を返してください")
    value = {"MACH": result.Mach, "TAS": result.TAS_m_s,
             "CAS": result.CAS_m_s, "EAS": result.EAS_m_s}[kind]
    if not np.isclose(value, speed_value, rtol=1e-6) or not np.isclose(result.altitude_m, altitude_m):
        raise ValueError("大気アダプタが指定高度・速度と異なる値を返しました")
    return result


def pitot_ratio(M):
    """完全気体のピトー総圧/静圧。超音速は垂直衝撃波後の総圧。"""
    k = GAMMA
    if M <= 1:
        return (1 + (k - 1) / 2 * M*M)**(k/(k-1))
    return (((k+1)**2 * M*M / (4*k*M*M - 2*(k-1)))**(k/(k-1))
            * (1-k+2*k*M*M)/(k+1))


def mach_from_impact(impact_Pa, static_Pa):
    ratio = 1 + impact_Pa/static_Pa
    high = 1.0
    while pitot_ratio(high) < ratio:
        high *= 2
        if high > 128:
            raise ValueError("速度が標準モデルの想定を超えています")
    return brentq(lambda m: pitot_ratio(m)-ratio, 0.0, high)


class StandardAtmosphere:
    """単体動作/テスト用の簡易1976標準大気（地衡高度0～32 km、定重力）。
    既存プロジェクトの大気クラスがあればproviderとして差し替える。
    """
    def resolve(self, altitude_m, speed_kind, speed_value):
        h = altitude_m
        if not 0 <= h <= 32000:
            raise ValueError("簡易大気の高度範囲は0～32000 m")
        T, p, base = T0, P0, 0.0
        for top, lapse in [(11000., -0.0065), (20000., 0.), (32000., 0.001)]:
            dh = min(h, top)-base
            if lapse == 0:
                p *= math.exp(-G0*dh/(R*T))
            else:
                new_T = T + lapse*dh
                p *= (new_T/T)**(-G0/(R*lapse))
                T = new_T
            base = top
            if h <= top:
                break
        rho = p/(R*T)
        a = math.sqrt(GAMMA*R*T)
        if speed_kind == "MACH":
            M = speed_value
        elif speed_kind == "TAS":
            M = speed_value/a
        elif speed_kind == "EAS":
            M = speed_value*math.sqrt(RHO0/rho)/a
        elif speed_kind == "CAS":
            impact = P0*(pitot_ratio(speed_value/A0)-1)
            M = mach_from_impact(impact, p)
        else:
            raise ValueError("速度種別が不正")
        V = M*a
        cas = A0*mach_from_impact(p*(pitot_ratio(M)-1), P0)
        mu = 1.458e-6*T**1.5/(T+110.4)
        return FlightCondition(h, M, V, cas, V*math.sqrt(rho/RHO0), p, T,
                               rho, a, mu)
