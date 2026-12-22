"""プロジェクトルートで python -m examples.run_examples"""
from pathlib import Path
from src.maneuvers import (
    Aircraft, Engine, Thrust, AeroConfig, AeroTable, ManeuverCase,
    ManeuverSolver, Unknown, Target, resolve_flight,
)
from .make_demo_db import make_db

HERE = Path(__file__).resolve().parent


def aircraft():
    return Aircraft(2200., (0.,0.,0.), [[9000,0,-600],[0,12000,0],[-600,0,18000]],
                    16., 10., 1.6, (0.,0.,0.))


def long_config(path):
    return AeroConfig(path, "Longitudinal", inputs={
        "alpha_deg":"ALPHA_deg", "beta_deg":"BETA_deg", "Mach":"Mach",
        "elevator_deg":"ELEV_deg"}, derivatives={"CmB":{"q":-8.}})


def full_config(path):
    return AeroConfig(path, "Full", inputs={
        "alpha_deg":"ALPHA_deg", "beta_deg":"BETA_deg", "Mach":"Mach",
        "elevator_deg":"ELEV_deg","aileron_deg":"AIL_deg","rudder_deg":"RUD_deg"},
        derivatives={"CmB":{"q":-8.}, "ClB":{"p":-.4}, "CnB":{"r":-.3}})


def create_solvers(path):
    ac = aircraft()
    flight = resolve_flight(1000., "TAS", 75.)
    # 二基の推力配分と作用点。左右対称、CGと同じ高さの例。
    thrust = Thrust([Engine("L", (0.,-2.,0.), fraction=.5),
                     Engine("R", (0.,2.,0.), fraction=.5)])
    return (ManeuverSolver(ac, AeroTable(long_config(path), "longitudinal"), thrust, flight),
            ManeuverSolver(ac, AeroTable(full_config(path), "full_6dof"), thrust, flight))


def level_case():
    return ManeuverCase("水平定常", fixed={"q_rad_s":0.}, unknowns={
        "alpha_deg":3., "theta_deg":3., "elevator_deg":-1., "T_N":Unknown(2000.,0.,20000.)},
        targets={"gamma_deg":0., "V_dot_m_s2":0., "alpha_dot_deg_s":0., "q_dot_rad_s2":0.})


def pullup_case():
    return ManeuverCase("対称引き起こし（瞬間）", fixed={}, unknowns={
        "alpha_deg":8., "theta_deg":8., "elevator_deg":-3.,
        "q_rad_s":.15, "T_N":Unknown(2000.,0.,20000.)},
        targets={"gamma_deg":0., "V_dot_m_s2":0., "alpha_dot_deg_s":0.,
                 "q_dot_rad_s2":0., "n_z":2.})


def turn_case():
    return ManeuverCase("30度バンク水平協調旋回", fixed={"beta_deg":0., "phi_deg":30.},
        unknowns={"alpha_deg":4., "theta_deg":3.5, "elevator_deg":-1.,
                  "aileron_deg":0., "rudder_deg":0., "p_rad_s":-.003,
                  "q_rad_s":.04, "r_rad_s":.07, "T_N":Unknown(2000.,0.,20000.)},
        targets={"gamma_deg":0., "V_dot_m_s2":0., "alpha_dot_deg_s":0.,
                 "beta_dot_deg_s":0., "phi_dot_deg_s":0., "theta_dot_deg_s":0.,
                 "p_dot_rad_s2":0., "q_dot_rad_s2":0., "r_dot_rad_s2":0.})


def main():
    path = make_db()
    long, full = create_solvers(path)
    output = HERE/"results"
    output.mkdir(exist_ok=True)
    for solver, case, name in [(long,level_case(),"level"),(long,pullup_case(),"pullup"),
                               (full,turn_case(),"turn")]:
        result = solver.solve(case)
        result.save_json(output/f"{name}.json")
        s = result.physical
        print(f"{case.name}: alpha={s['alpha_deg']:.3f} deg, nz={s['n_z']:.4f}, "
              f"T={s['T_N']:.2f} N, solver={result.solver_method}, residual={result.scaled_residual_max:.2e}")


if __name__ == "__main__":
    main()
