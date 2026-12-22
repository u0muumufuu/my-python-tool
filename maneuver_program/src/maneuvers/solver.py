"""機動条件：固定状態、未知状態、目標値を組み合わせた共通ソルバー。"""
from dataclasses import dataclass, field, asdict
import json
import math
import numpy as np
from scipy.optimize import least_squares
from ..utils.solvers import EquationSolver
from .aerodynamics import AeroDomainError
from .dynamics import evaluate_motion
from .models import Aircraft, Thrust, G0
from .atmosphere import FlightCondition


class TrimError(RuntimeError):
    """条件に合う有効な解を得られなかった。"""


@dataclass(frozen=True)
class Unknown:
    initial: float
    lower: float = -math.inf
    upper: float = math.inf

    def __post_init__(self):
        if not np.isfinite(self.initial) or np.isnan(self.lower) or np.isnan(self.upper) or not self.lower < self.upper or not self.lower <= self.initial <= self.upper:
            raise ValueError("未知数の初期値・上下限が不正")


@dataclass(frozen=True)
class Target:
    value: float
    scale: float = 1.0

    def __post_init__(self):
        if not np.isfinite(self.value) or not np.isfinite(self.scale) or self.scale <= 0:
            raise ValueError("目標値・残差スケールが不正")


@dataclass
class ManeuverCase:
    name: str
    fixed: dict[str, float]
    unknowns: dict[str, Unknown | float] = field(default_factory=dict)
    targets: dict[str, Target | float] = field(default_factory=dict)


@dataclass
class ManeuverResult:
    case: str
    motion_mode: str
    solver_method: str
    thrust_mode: str
    thrust_in_trim: str
    converged: bool
    trim: dict                   # トリムで実際に採用した力・モーメント
    physical: dict               # 全推力を復元した実加速度
    target_residuals: dict       # trim 値 - 目標値（元の単位）
    physical_target_residuals: dict
    scaled_residual_max: float
    engines: list[dict]
    ignored_aero_axes: list[str]
    warnings: list[str]
    loads_input: dict

    def to_dict(self):
        return asdict(self)

    def save_json(self, path):
        with open(path, "w", encoding="utf-8") as f:
            json.dump(self.to_dict(), f, ensure_ascii=False, indent=2, allow_nan=False)


LONG_ZERO = {"beta_deg", "phi_deg", "p_rad_s", "r_rad_s"}
STATE_KEYS = {"alpha_deg", "beta_deg", "phi_deg", "theta_deg", "psi_deg",
              "p_rad_s", "q_rad_s", "r_rad_s", "T_N"}


class ManeuverSolver:
    def __init__(self, aircraft: Aircraft, aero, thrust: Thrust,
                 flight: FlightCondition, *, residual_tol=1e-7,
                 max_evaluations=1000, solver_method="auto"):
        if solver_method not in {"auto", "root", "bounded"}:
            raise ValueError("solver_method は auto/root/bounded")
        self.aircraft, self.aero, self.thrust, self.flight = aircraft, aero, thrust, flight
        self.mode = aero.mode
        self.method = solver_method
        self.residual_tol = float(residual_tol)
        self.max_evaluations = int(max_evaluations)
        if self.residual_tol <= 0 or not np.isfinite(self.residual_tol) or self.max_evaluations < 1:
            raise ValueError("収束条件が不正")
        if self.mode == "longitudinal":
            if not np.isclose(aircraft.aero_ref_xyz_m[1], aircraft.cg_xyz_m[1], atol=1e-9, rtol=0):
                raise ValueError("縦3自由度では空力基準点とCGのy座標を一致させる")
            J = aircraft.inertia_kg_m2
            if not np.allclose([J[0,1], J[1,2]], 0, atol=1e-9, rtol=0):
                raise ValueError("縦3自由度では Ixy,Iyz=0 が必要")
            F, M, _ = thrust.resultants(1., aircraft.cg_xyz_m)
            if not np.allclose([F[1], M[0], M[2]], 0, atol=1e-8, rtol=0):
                raise ValueError("縦3自由度では推力の横・方向成分がないことが必要")

    def _prepare(self, case):
        fixed = dict(case.fixed)
        unknown = {k: (v if isinstance(v, Unknown) else Unknown(float(v))) for k,v in case.unknowns.items()}
        targets = {k: (v if isinstance(v, Target) else Target(float(v))) for k,v in case.targets.items()}
        if set(fixed) & set(unknown):
            raise ValueError("固定値と未知数が重複")
        if set(self.aero.control_names) & STATE_KEYS:
            raise ValueError("舵角キーに予約済み状態名を使用できません")
        if self.mode == "longitudinal":
            for key in LONG_ZERO:
                if key in unknown or key in fixed and fixed[key] != 0:
                    raise ValueError(f"縦3自由度モードでは {key}=0")
                fixed[key] = 0.
        if "psi_deg" not in fixed and "psi_deg" not in unknown:
            fixed["psi_deg"] = 0.  # 方位角は無風・均一大気では任意
        required = STATE_KEYS | set(self.aero.control_names)
        post = self.thrust.magnitude_mode == "required" and self.thrust.in_trim == "exclude"
        if post:
            required = required - {"T_N"}
            if "T_N" in fixed or "T_N" in unknown:
                raise ValueError("required+exclude はT_Nを後処理するため指定しない")
            fixed["T_N"] = 0.
        elif self.thrust.magnitude_mode == "required" and "T_N" not in unknown:
            raise ValueError("required は T_N を未知数に設定してください")
        elif self.thrust.magnitude_mode == "fixed" and "T_N" not in fixed:
            raise ValueError("fixed は T_N を固定値に設定してください")
        named = set(fixed) | set(unknown)
        if required - named or named - (required | {"T_N"}):
            raise ValueError(f"状態指定: 不足={sorted(required-named)}, 未知の項目={sorted(named-(required|{'T_N'}))}")
        fixed = {k: float(v) for k,v in fixed.items()}
        if not np.isfinite(list(fixed.values())).all() or fixed.get("T_N", 0.) < 0:
            raise ValueError("固定値が不正")
        for angle in ("theta_deg", "beta_deg"):
            if angle in fixed and not -90. < fixed[angle] < 90.:
                raise ValueError(f"{angle} は -90～90°の開区間")
        if unknown and len(unknown) != len(targets):
            raise ValueError(f"未知数 {len(unknown)} 個と目標条件 {len(targets)} 本が一致しません")
        # DBの直接軸について探索範囲を自動制限。Mach/Reは飛行条件で固定。
        corrected = {}
        for key, u in unknown.items():
            lo, hi = u.lower, u.upper
            if key == "T_N":
                lo = max(lo, 0.)
            if key in {"theta_deg", "beta_deg"}:
                lo, hi = max(lo, -89.999999), min(hi, 89.999999)
            if key in self.aero.fixed_axes and key not in {"p_rad_s", "q_rad_s", "r_rad_s"}:
                raise ValueError(f"{key}: 1水準DBの軸は未知数にできません")
            # rate_axesがSならB軸p/rとDB軸が直接一致しない。
            direct = not (key in {"p_rad_s", "q_rad_s", "r_rad_s"} and self.aero.config.rate_axes != "body")
            if direct and key in self.aero.bounds:
                a,b = self.aero.bounds[key]
                lo, hi = max(lo,a), min(hi,b)
            corrected[key] = Unknown(u.initial, lo, hi)
        return fixed, corrected, targets, post

    def solve(self, case: ManeuverCase):
        fixed, unknown, targets, post = self._prepare(case)
        names = list(unknown)
        x0 = np.array([unknown[k].initial for k in names])
        lower = np.array([unknown[k].lower for k in names])
        upper = np.array([unknown[k].upper for k in names])

        def evaluate(x, physical=False):
            state = fixed | dict(zip(names, map(float, x)))
            if state["T_N"] < 0:
                raise AeroDomainError("負の推力")
            coeff = self.aero.coefficients(state, self.flight, self.aircraft)
            F, M, engines = self.thrust.resultants(state["T_N"], self.aircraft.cg_xyz_m)
            if not physical:
                if self.thrust.in_trim == "exclude":
                    F, M = np.zeros(3), np.zeros(3)
                elif self.thrust.in_trim == "force_only":
                    M = np.zeros(3)
            return state, coeff, evaluate_motion(state, self.flight, self.aircraft,
                                                  coeff, F, M, self.mode), engines

        def raw_residual(values):
            out = []
            for key, t in targets.items():
                if key not in values or not np.isscalar(values[key]):
                    raise ValueError(f"目標値に指定できない出力: {key}")
                out.append(float(values[key])-t.value)
            return np.asarray(out)

        scales = np.array([t.scale for t in targets.values()])
        def residual(x):
            if not np.isfinite(x).all() or np.any(x < lower) or np.any(x > upper):
                raise AeroDomainError("未知数の探索範囲外")
            return raw_residual(evaluate(x)[2])/scales

        # 入力不備をソルバーの「未収束」で隠さない。
        residual(x0)
        solver_used = "snapshot"
        x = x0
        if names:
            result = None
            if self.method in {"auto", "root"}:
                def root_residual(v):
                    try:
                        values = residual(np.asarray(v).reshape(-1))
                        return float(values[0]) if len(names) == 1 else values
                    except AeroDomainError:
                        return float("nan") if len(names) == 1 else np.full(len(targets), np.nan)
                result = EquationSolver(residual_tol=self.residual_tol,
                    root_options={"maxfev": self.max_evaluations}).solve(root_residual, x0=x0)
                if result.converged:
                    x = np.asarray(result.x).reshape(-1)
                    solver_used = "EquationSolver"
                elif self.method == "root":
                    raise TrimError(f"EquationSolver未収束: {result.message}")
            if result is None or not result.converged:
                try:
                    ls = least_squares(residual, x0, bounds=(lower,upper),
                        x_scale=np.maximum(np.abs(x0), 1.), max_nfev=self.max_evaluations,
                        ftol=1e-12, xtol=1e-12, gtol=1e-12)
                except AeroDomainError as exc:
                    raise TrimError(f"探索中にDB有効範囲外: {exc}。初期値・制約・DBを見直してください") from exc
                x = ls.x
                solver_used = "scipy.least_squares"
                if not ls.success:
                    raise TrimError(f"有界求解失敗: {ls.message}")
            # 局所ヤコビアンを検査（尺度は残差scaleおよび未知数の大きさ）。
            # 物理的に識別不能な解を成功扱いしない。
            f0 = residual(x)
            cols = []
            for i, xi in enumerate(x):
                h = 1e-5*max(1., abs(xi))
                col = None
                for sign in (1., -1.):
                    dx = sign*h
                    xx = x.copy()
                    xx[i] = np.clip(xi+dx, lower[i], upper[i])
                    if xx[i] == xi:
                        continue
                    try:
                        col = (residual(xx)-f0)/(xx[i]-xi)*max(1., abs(xi))
                    except AeroDomainError:
                        continue
                    break
                if col is None:
                    raise TrimError(f"{names[i]} の局所独立性を検査できません。DBの範囲を確認")
                cols.append(col)
            jac = np.column_stack(cols)
            if np.linalg.matrix_rank(jac, tol=1e-9*max(1., np.linalg.norm(jac,2))) < len(names):
                raise TrimError("目標条件の局所ヤコビアンが特異です。重複・不足した拘束条件を見直してください")
        res = residual(x)
        max_err = float(np.max(np.abs(res))) if len(res) else 0.
        if not np.isfinite(max_err) or max_err > self.residual_tol:
            raise TrimError(f"目標値に未到達: 最大正規化残差={max_err:.6g}")
        state, coeff, trim_out, engines = evaluate(x)
        warnings = []
        if post:
            # 無推力で求めた状態に対し、速度ベクトル方向の必要推力だけ後処理。
            unit_F, _, _ = self.thrust.resultants(1., self.aircraft.cg_xyz_m)
            direction = np.asarray(trim_out["velocity_B_m_s"])/self.flight.TAS_m_s
            effectiveness = float(unit_F@direction)
            if effectiveness <= 1e-8:
                raise TrimError("推力方向が速度方向の必要推力計算に適していません")
            T_N = self.aircraft.mass_kg*(self.thrust.postprocess_V_dot_m_s2-trim_out["V_dot_m_s2"])/effectiveness
            if T_N < -1e-8:
                raise TrimError("後処理の必要推力が負。機動の成立条件・推力方向を確認")
            state["T_N"] = max(0., T_N)
            warnings.append("推力はトリム後の速度方向の力の釣合いから計算。全自由度の再トリムではありません。")
        F, M, engines = self.thrust.resultants(state["T_N"], self.aircraft.cg_xyz_m)
        physical = evaluate_motion(state, self.flight, self.aircraft, coeff, F, M, self.mode)
        if self.thrust.in_trim != "force_and_moment":
            warnings.append("physical は全推力を含む実加速度、trim は指定の省略モデル。両者の目標残差を確認。")
        if self.aero.ignored_axes:
            warnings.append("空力DBで独立/欠落軸として扱った項目: "+", ".join(self.aero.ignored_axes))
        r_trim = dict(zip(targets, map(float, raw_residual(trim_out))))
        r_phys = dict(zip(targets, map(float, raw_residual(physical))))
        if post:
            r_phys["postprocess_V_dot_m_s2"] = float(
                physical["V_dot_m_s2"] - self.thrust.postprocess_V_dot_m_s2)
        loads = {
            "cg_xyz": self.aircraft.cg_xyz_m.tolist(),
            "a_cg": physical["a_cg_B_m_s2"],
            "omega": physical["omega_B_rad_s"],
            "omega_dot": physical["omega_dot_B_rad_s2"],
            "g_B": physical["g_B_m_s2"],
            "n_B": physical["n_B"],
            "Mach": self.flight.Mach, "q_inf_Pa": self.flight.q_inf_Pa,
            "alpha_deg": state["alpha_deg"], "beta_deg": state["beta_deg"],
            "controls": {k: state[k] for k in self.aero.control_names},
            "engines": engines,
        }
        return ManeuverResult(case.name, self.mode, solver_used, self.thrust.magnitude_mode,
            self.thrust.in_trim, True,
            trim_out, physical, r_trim, r_phys, max_err, engines,
            list(self.aero.ignored_axes), warnings, loads)
