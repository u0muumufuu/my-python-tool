"""空力DBの列名、補間、動安定微係数、座標変換をこのファイルに集約。"""
from dataclasses import dataclass, field
from pathlib import Path
import numpy as np
import pandas as pd
from openpyxl import load_workbook
from openpyxl.utils.cell import coordinate_to_tuple
from scipy.spatial import Delaunay, QhullError
from ..utils.interpolation import ExcelInterpolator

BODY = ("CNB", "CAB", "CmB", "CYB", "ClB", "CnB")
STABILITY = ("CLS", "CDS", "CmS", "CYS", "ClS", "CnS")
RATE_NAMES = {f"{k}_{suffix}" for k in "pqr" for suffix in ("rad_s", "deg_s", "hat")}
BASE_COORDS = {"alpha_deg", "beta_deg", "Mach", "Re"} | RATE_NAMES


class AeroDomainError(ValueError):
    """空力DBの有効範囲外、欠損、補間不能。"""


@dataclass
class AeroConfig:
    path: str | Path
    sheet: str = "Aero"
    axis: str = "body"                  # body / stability
    rate_mode: str = "derivatives"     # derivatives / table
    rate_axes: str = "body"             # 角速度・微係数の参照軸
    # キー=プログラム内の物理量、値=Excel列名。任意の舵角キーを追加可能。
    inputs: dict = field(default_factory=lambda: {
        "alpha_deg": "ALPHA_deg", "beta_deg": "BETA_deg", "Mach": "Mach"})
    # キー=標準係数名、値=Excel列名。未指定名は同名列を読む。
    outputs: dict = field(default_factory=dict)
    derivatives: dict = field(default_factory=dict)  # 例 {"CmB": {"q": -8.0}}
    independent_axes: tuple = ("Mach",)  # 欠落/一定列に対して全域一定と見なす軸
    method: str = "regular_grid"
    start_cell: str = "A1"
    strict_hull: bool = True

    def __post_init__(self):
        if self.axis not in {"body", "stability"} or self.rate_axes not in {"body", "stability"}:
            raise ValueError("axis/rate_axes は body または stability")
        if self.rate_mode not in {"derivatives", "table"}:
            raise ValueError("rate_mode が不正")
        if self.rate_mode == "derivatives" and RATE_NAMES.intersection(self.inputs):
            raise ValueError("derivativesモードではレート列を指定しない")
        if self.rate_mode == "table" and self.derivatives:
            raise ValueError("tableモードでは動安定微係数補正を重複加算しない")
        if len(set(self.inputs.values())) != len(self.inputs):
            raise ValueError("入力列名が重複")
        if set(self.outputs) - set(BODY + STABILITY):
            raise ValueError("不明な出力空力係数名")
        if set(self.derivatives) - set(BODY if self.axis == "body" else STABILITY):
            raise ValueError("指定した軸と微係数名が一致しません")
        for name, rates in self.derivatives.items():
            if set(rates) - set("pqr") or not np.isfinite(list(rates.values())).all():
                raise ValueError(f"{name} の動安定微係数が不正")
        for k in "pqr":
            if sum(f"{k}_{suffix}" in self.inputs for suffix in ("rad_s", "deg_s", "hat")) > 1:
                raise ValueError(f"{k} のレート列は単位を1種類だけ指定")


def stability_to_body(alpha_deg):
    """各状態の迎角で定義した安定軸S→機体軸Bの回転行列。"""
    a = np.deg2rad(alpha_deg)
    c, s = np.cos(a), np.sin(a)
    return np.array([[c, 0., -s], [0., 1., 0.], [s, 0., c]])


def read_table(config):
    """ExcelInterpolatorと同じ連続表（開始セルから空行まで）を点検用に読む。"""
    wb = load_workbook(config.path, data_only=True, read_only=True)
    try:
        row, col = coordinate_to_tuple(config.start_cell)
        rows = wb[config.sheet].iter_rows(min_row=row, min_col=col, values_only=True)
        headers = []
        for value in next(rows):
            if value is None or not str(value).strip():
                break
            headers.append(value)
        if not headers or len(headers) != len(set(headers)) or any(not isinstance(h, str) for h in headers):
            raise ValueError("Excelヘッダーが不正")
        values = []
        for r in rows:
            r = list(r[:len(headers)])
            if all(v is None or not str(v).strip() for v in r):
                break
            values.append(r)
        if not values:
            raise ValueError("空力DBにデータがありません")
        return pd.DataFrame(values, columns=headers)
    finally:
        wb.close()


class AeroTable:
    def __init__(self, config: AeroConfig, motion_mode: str):
        if motion_mode not in {"longitudinal", "full_6dof"}:
            raise ValueError("motion_mode が不正")
        self.config = config
        self.mode = motion_mode
        self.coefficient_names = (BODY if config.axis == "body" else STABILITY)
        if motion_mode == "longitudinal":
            self.coefficient_names = self.coefficient_names[:3]
        self.output_cols = [config.outputs.get(k, k) for k in self.coefficient_names]
        if len(set(self.output_cols)) != len(self.output_cols):
            raise ValueError("係数の列名重複")
        df = read_table(config)
        missing = set(self.output_cols) - set(df.columns)
        if missing:
            raise ValueError(f"必要な空力係数列がありません: {sorted(missing)}")
        if config.rate_mode == "table":
            for k in ("q" if motion_mode == "longitudinal" else "pqr"):
                if not any(f"{k}_{s}" in config.inputs for s in ("rad_s", "deg_s", "hat")):
                    raise ValueError(f"tableモードでは {k} の列指定が必要")
        self.control_names = tuple(k for k in config.inputs if k not in BASE_COORDS)
        self.active = {}          # 変化する軸
        self.fixed_axes = {}      # 一定列では同じ座標のみ許容
        self.ignored_axes = []    # Machなし/1水準など、全域一定と仮定
        self.bounds = {}
        for key, col in config.inputs.items():
            optional = key in config.independent_axes or (
                motion_mode == "longitudinal" and (key == "beta_deg" or key.startswith(("p_", "r_")) and key in RATE_NAMES))
            if col not in df.columns or df[col].isna().all():
                if optional:
                    self.ignored_axes.append(key)
                    continue
                raise ValueError(f"入力列 {col} がありません（{key}）")
            numeric = pd.to_numeric(df[col], errors="coerce").to_numpy(float)
            if not np.isfinite(numeric).all():
                raise ValueError(f"{col}: 入力値の欠損・非数値")
            lo, hi = float(numeric.min()), float(numeric.max())
            if lo == hi:
                if key in config.independent_axes:
                    self.ignored_axes.append(key)
                else:
                    self.fixed_axes[key] = lo
            else:
                self.active[key] = col
                self.bounds[key] = (lo, hi)
        for col in self.output_cols:
            numeric = pd.to_numeric(df[col], errors="coerce").to_numpy(float)
            if not np.isfinite(numeric).all():
                raise ValueError(f"必要な出力列 {col} に欠損・非数値")
        if not self.active:
            if len(df) != 1:
                raise ValueError("全入力軸が一定ですが複数行あります。重複条件を整理してください")
            self.constant = {name: float(df[col].iloc[0])
                             for name, col in zip(self.coefficient_names, self.output_cols)}
            self.interpolator = None
            self.hull = None
            return
        # 不変なMach等は入力列から外して既存ExcelInterpolatorを使用する。
        method = config.method
        grid_method = "linear"
        if len(self.active) == 1 and method in {"linear_nd", "nearest_nd"}:
            grid_method = "nearest" if method == "nearest_nd" else "linear"
            method = "regular_grid"
        self.interpolator = ExcelInterpolator(config.path, config.sheet,
            list(self.active.values()), self.output_cols, method=method,
            start_cell=config.start_cell, check_bounds=True, grid_method=grid_method)
        self.hull = None
        if config.strict_hull and method in {"rbf", "linear_nd", "nearest_nd"} and len(self.active) > 1:
            lo = np.array([self.bounds[k][0] for k in self.active])
            scale = np.array([self.bounds[k][1]-self.bounds[k][0] for k in self.active])
            points = df[list(self.active.values())].to_numpy(float)
            try:
                self.hull = Delaunay((points-lo)/scale)
            except QhullError as exc:
                raise ValueError("散在点が指定入力次元を張っていません。独立な入力軸を見直してください") from exc
            self.hull_lo, self.hull_scale = lo, scale

    def coefficients(self, state, flight, aircraft):
        alpha = state["alpha_deg"]
        R = stability_to_body(alpha)
        omega = np.array([state[k+"_rad_s"] for k in "pqr"])
        if self.config.rate_axes == "stability":
            omega = R.T @ omega
        hats = omega * np.array([aircraft.b_ref_m, aircraft.c_ref_m, aircraft.b_ref_m]) / (2*flight.TAS_m_s)
        coords = dict(state, Mach=flight.Mach, Re=flight.reynolds(aircraft.c_ref_m))
        for k, val, hat in zip("pqr", omega, hats):
            coords.update({k+"_rad_s": val, k+"_deg_s": np.rad2deg(val), k+"_hat": hat})
        for key, expected in self.fixed_axes.items():
            if not np.isclose(coords[key], expected, atol=1e-8, rtol=0):
                raise AeroDomainError(f"{key}: 1水準DBは {expected} のみ（{coords[key]}）")
        for key, (lo, hi) in self.bounds.items():
            if not lo-1e-10 <= coords[key] <= hi+1e-10:
                raise AeroDomainError(f"{key}={coords[key]} はDB範囲 [{lo}, {hi}] 外")
        if self.hull is not None:
            pt = np.array([coords[k] for k in self.active])
            if self.hull.find_simplex((pt-self.hull_lo)/self.hull_scale, tol=1e-9) < 0:
                raise AeroDomainError("空力DBの凸包外")
        if self.interpolator is None:
            result = self.constant.copy()
        else:
            query = {col: float(np.clip(coords[k], *self.bounds[k])) for k, col in self.active.items()}
            values = self.interpolator.predict(**query)
            result = {k: float(values[col]) for k, col in zip(self.coefficient_names, self.output_cols)}
        if self.config.rate_mode == "derivatives":
            for name in result:
                result[name] += sum(self.config.derivatives.get(name, {}).get(k, 0.)*h
                                    for k, h in zip("pqr", hats))
        if not np.isfinite(list(result.values())).all():
            raise AeroDomainError("空力係数の補間結果が有限ではありません")
        # 全係数を同一符号規約・同一モーメント基準点で機体軸に換算。
        if self.config.axis == "body":
            F_B = np.array([-result["CAB"], result.get("CYB", 0.), -result["CNB"]])
            M_B = np.array([result.get("ClB", 0.), result["CmB"], result.get("CnB", 0.)])
            F_S, M_S = R.T @ F_B, R.T @ M_B
        else:
            F_S = np.array([-result["CDS"], result.get("CYS", 0.), -result["CLS"]])
            M_S = np.array([result.get("ClS", 0.), result["CmS"], result.get("CnS", 0.)])
            F_B, M_B = R @ F_S, R @ M_S
        return dict(zip(BODY, [-F_B[2], -F_B[0], M_B[1], F_B[1], M_B[0], M_B[2]])) | dict(
            zip(STABILITY, [-F_S[2], -F_S[0], M_S[1], F_S[1], M_S[0], M_S[2]]))
