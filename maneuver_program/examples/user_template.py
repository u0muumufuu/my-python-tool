"""自分の機体の設定に書き換えるためのひな形。
実行: python -m examples.user_template
既定は同梱済みの架空DB（ファイルを書き換えません）。
"""
from pathlib import Path
from src.maneuvers import (
    Aircraft, Engine, Thrust, AeroConfig, AeroTable, resolve_flight,
    ManeuverCase, ManeuverSolver, Unknown,
)

HERE = Path(__file__).resolve().parent


def main():
    # 1. 機体諸元（実機の諸元へ変更）
    aircraft = Aircraft(
        mass_kg=2200.,
        cg_xyz_m=(0.,0.,0.),
        inertia_kg_m2=[[9000.,0.,-600.],[0.,12000.,0.],[-600.,0.,18000.]],
        S_ref_m2=16., b_ref_m=10., c_ref_m=1.6,
        aero_ref_xyz_m=(0.,0.,0.),
    )
    # 2. 飛行条件（provider=既存utilsアダプタ で差し替え可能）
    flight = resolve_flight(altitude_m=1000., speed_kind="TAS", speed_value=75.)
    # 3. 空力テーブルのパス、入力列名、出力列名を合わせる
    aero_config = AeroConfig(
        path=HERE/"demo_aero.xlsx",  # 例: Path("CFD_database.xlsx")
        sheet="Longitudinal",
        axis="body",
        inputs={"alpha_deg":"ALPHA_deg", "beta_deg":"BETA_deg", "Mach":"Mach",
                "elevator_deg":"ELEV_deg"},
        outputs={},  # 係数列名が異なるときだけmappingを追加
        rate_mode="derivatives",
        derivatives={"CmB":{"q":-8.}},
        method="regular_grid",
    )
    aero = AeroTable(aero_config, motion_mode="longitudinal")
    # 4. 推力
    thrust = Thrust([Engine("L",(0.,-2.,0.), fraction=.5),
                     Engine("R",(0.,2.,0.), fraction=.5)],
                    magnitude_mode="required", in_trim="force_and_moment")
    # 5. 機動条件（目標値と未知数を同数・独立にする）
    case = ManeuverCase(
        "level_custom",
        fixed={"q_rad_s":0.},
        unknowns={"alpha_deg":3., "theta_deg":3., "elevator_deg":-1.,
                  "T_N":Unknown(2000.,0.,20000.)},
        targets={"gamma_deg":0., "V_dot_m_s2":0., "alpha_dot_deg_s":0., "q_dot_rad_s2":0.},
    )
    # 6. 求解、結果出力
    result = ManeuverSolver(aircraft, aero, thrust, flight).solve(case)
    print("迎角:", result.physical["alpha_deg"], "deg")
    print("必要推力:", result.physical["T_N"], "N")
    print("CG実加速度:",result.loads_input["a_cg"],"m/s²")
    print("機体軸角速度:",result.loads_input["omega"],"rad/s")
    print("機体軸角加速度:",result.loads_input["omega_dot"],"rad/s²")
    print("残差:",result.physical_target_residuals)
    result.save_json(HERE/"custom_result.json")


if __name__=="__main__":
    main()
