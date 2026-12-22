"""機体質量特性と推力作用点。すべて機体軸、SI単位。"""
from dataclasses import dataclass, field
import numpy as np

G0 = 9.80665


def vector3(value, name):
    v = np.asarray(value, dtype=float)
    if v.shape != (3,) or not np.isfinite(v).all():
        raise ValueError(f"{name}: 有限な3成分が必要")
    return v.copy()


@dataclass
class Aircraft:
    mass_kg: float
    cg_xyz_m: tuple
    inertia_kg_m2: object    # CGまわりの3x3慣性テンソル（非対角成分も符号付き）
    S_ref_m2: float
    b_ref_m: float
    c_ref_m: float
    aero_ref_xyz_m: tuple

    def __post_init__(self):
        for name in ("mass_kg", "S_ref_m2", "b_ref_m", "c_ref_m"):
            value = float(getattr(self, name))
            if not np.isfinite(value) or value <= 0:
                raise ValueError(f"{name} は正の有限値")
            setattr(self, name, value)
        self.cg_xyz_m = vector3(self.cg_xyz_m, "cg_xyz_m")
        self.aero_ref_xyz_m = vector3(self.aero_ref_xyz_m, "aero_ref_xyz_m")
        J = np.asarray(self.inertia_kg_m2, dtype=float)
        if J.shape != (3, 3) or not np.isfinite(J).all() or not np.allclose(J, J.T, rtol=0, atol=1e-10):
            raise ValueError("慣性テンソルは有限な対称3x3行列")
        eig = np.linalg.eigvalsh(J)
        if eig[0] <= 0 or eig[-1] > eig[0] + eig[1] + 1e-9 * eig[-1]:
            raise ValueError("慣性テンソルが物理的な主慣性モーメントを持ちません")
        self.inertia_kg_m2 = J.copy()


@dataclass
class Engine:
    name: str
    xyz_m: tuple
    direction_B: tuple = (1., 0., 0.)
    fraction: float = 1.0
    couple_per_N_m: tuple = (0., 0., 0.)  # 推力1 Nあたりの付加モーメント Nm/N

    def __post_init__(self):
        self.xyz_m = vector3(self.xyz_m, "engine.xyz_m")
        self.direction_B = vector3(self.direction_B, "engine.direction_B")
        if not np.isclose(np.linalg.norm(self.direction_B), 1., atol=1e-8, rtol=0):
            raise ValueError("推力方向は単位ベクトル")
        self.couple_per_N_m = vector3(self.couple_per_N_m, "couple_per_N_m")
        if not self.name or not np.isfinite(self.fraction) or self.fraction < 0:
            raise ValueError("エンジン名・推力配分が不正")


@dataclass
class Thrust:
    engines: list[Engine] = field(default_factory=list)
    magnitude_mode: str = "required"          # required / fixed
    in_trim: str = "force_and_moment"         # force_and_moment / force_only / exclude
    postprocess_V_dot_m_s2: float = 0.0        # required + exclude のみ

    def __post_init__(self):
        if self.magnitude_mode not in {"required", "fixed"}:
            raise ValueError("magnitude_mode が不正")
        if self.in_trim not in {"force_and_moment", "force_only", "exclude"}:
            raise ValueError("in_trim が不正")
        if not self.engines or len({e.name for e in self.engines}) != len(self.engines):
            raise ValueError("一意のエンジン名を持つ1基以上の設定が必要（無推力はT_N=0）")
        if not np.isclose(sum(e.fraction for e in self.engines), 1., rtol=0, atol=1e-9):
            raise ValueError("エンジン推力配分の合計は1")
        if not np.isfinite(self.postprocess_V_dot_m_s2):
            raise ValueError("後処理の目標速度変化率は有限値")

    def resultants(self, T_N, cg_xyz_m):
        """総推力スカラーT_Nから各作用点・合力・CGまわりモーメント。"""
        if not np.isfinite(T_N) or T_N < 0:
            raise ValueError("T_N は非負の有限値（逆推力は別方向で表現）")
        F, M, rows = np.zeros(3), np.zeros(3), []
        for e in self.engines:
            t = T_N * e.fraction
            f = t * e.direction_B
            couple = t * e.couple_per_N_m
            F += f
            M += np.cross(e.xyz_m - cg_xyz_m, f) + couple
            rows.append(dict(name=e.name, xyz_m=e.xyz_m.tolist(),
                             force_B_N=f.tolist(), direction_B=e.direction_B.tolist(),
                             applied_couple_B_Nm=couple.tolist(),
                             thrust_N=float(t)))
        return F, M, rows
