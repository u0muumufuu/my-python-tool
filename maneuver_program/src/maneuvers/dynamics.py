"""準定常の剛体運動。時間積分なし。x前方、y右方、z下方。"""
import numpy as np
from .models import G0


def body_to_ned(phi_deg, theta_deg, psi_deg):
    phi, theta, psi = np.deg2rad([phi_deg, theta_deg, psi_deg])
    c, s = np.cos, np.sin
    Rx = np.array([[1,0,0], [0,c(phi),-s(phi)], [0,s(phi),c(phi)]])
    Ry = np.array([[c(theta),0,s(theta)], [0,1,0], [-s(theta),0,c(theta)]])
    Rz = np.array([[c(psi),-s(psi),0], [s(psi),c(psi),0], [0,0,1]])
    return Rz @ Ry @ Rx


def evaluate_motion(state, flight, aircraft, coeff, F_T, M_T, motion_mode):
    """全状態が与えられた瞬間の加速度などを計算。F_T/M_TはCGまわり。"""
    a, beta = np.deg2rad([state["alpha_deg"], state["beta_deg"]])
    phi, theta = np.deg2rad([state["phi_deg"], state["theta_deg"]])
    if abs(np.cos(beta)) < 1e-8 or abs(np.cos(theta)) < 1e-8:
        raise ValueError("beta/theta ±90°付近では角度変化率が特異")
    V = flight.TAS_m_s
    vel = V*np.array([np.cos(a)*np.cos(beta), np.sin(beta), np.sin(a)*np.cos(beta)])
    omega = np.array([state[k+"_rad_s"] for k in "pqr"])
    R = body_to_ned(state["phi_deg"], state["theta_deg"], state["psi_deg"])
    g_B = R.T @ np.array([0., 0., flight.g_m_s2])
    scale = flight.q_inf_Pa*aircraft.S_ref_m2
    F_A = scale*np.array([-coeff["CAB"], coeff["CYB"], -coeff["CNB"]])
    M_A_ref = scale*np.array([aircraft.b_ref_m*coeff["ClB"],
                              aircraft.c_ref_m*coeff["CmB"],
                              aircraft.b_ref_m*coeff["CnB"]])
    M_A = M_A_ref + np.cross(aircraft.aero_ref_xyz_m-aircraft.cg_xyz_m, F_A)
    if motion_mode == "longitudinal" and not np.allclose([M_A[0], M_A[2]], 0., atol=1e-7, rtol=0):
        raise ValueError("縦3自由度では空力モーメント参照点とCGの横位置を一致させる")
    # 加速度は慣性系の実加速度をB軸表示。速度成分の微分とは異なる。
    a_cg = (F_A+F_T)/aircraft.mass_kg + g_B
    vel_dot = a_cg-np.cross(omega, vel)
    J = aircraft.inertia_kg_m2
    omega_dot = np.linalg.solve(J, M_A+M_T-np.cross(omega, J@omega))
    n_B = (a_cg-g_B)/G0
    V_dot = float(vel @ vel_dot / V)
    alpha_dot = (vel[0]*vel_dot[2]-vel[2]*vel_dot[0])/(vel[0]**2+vel[2]**2)
    beta_dot = (vel_dot[1]-np.sin(beta)*V_dot)/(V*np.cos(beta))
    p,q,r = omega
    euler_dot = np.array([p+np.tan(theta)*(q*np.sin(phi)+r*np.cos(phi)),
                          q*np.cos(phi)-r*np.sin(phi),
                          (q*np.sin(phi)+r*np.cos(phi))/np.cos(theta)])
    ned_v = R@vel
    gamma = np.arctan2(-ned_v[2], np.linalg.norm(ned_v[:2]))
    out = dict(state, **flight.to_dict(aircraft.c_ref_m), **coeff)
    out.update(
        velocity_B_m_s=vel.tolist(), velocity_NED_m_s=ned_v.tolist(),
        velocity_dot_B_m_s2=vel_dot.tolist(), a_cg_B_m_s2=a_cg.tolist(),
        g_B_m_s2=g_B.tolist(), n_B=n_B.tolist(), omega_B_rad_s=omega.tolist(),
        omega_dot_B_rad_s2=omega_dot.tolist(), aero_force_B_N=F_A.tolist(),
        aero_moment_ref_B_Nm=M_A_ref.tolist(), aero_moment_CG_B_Nm=M_A.tolist(),
        gravity_force_B_N=(aircraft.mass_kg*g_B).tolist(),
        thrust_force_B_N=F_T.tolist(), thrust_moment_CG_B_Nm=M_T.tolist(),
        total_force_B_N=(F_A+F_T+aircraft.mass_kg*g_B).tolist(),
        total_moment_CG_B_Nm=(M_A+M_T).tolist(),
        gamma_deg=float(np.rad2deg(gamma)), V_dot_m_s2=V_dot,
        alpha_dot_deg_s=float(np.rad2deg(alpha_dot)),
        beta_dot_deg_s=float(np.rad2deg(beta_dot)),
        n_x=float(n_B[0]), n_y=float(n_B[1]), n_z=float(-n_B[2]))
    for i, axis in enumerate("xyz"):
        out[f"a_{axis}_m_s2"] = float(a_cg[i])
        out[f"g_{axis}_m_s2"] = float(g_B[i])
    for i, k in enumerate("uvw"):
        out[k+"_m_s"], out[k+"_dot_m_s2"] = float(vel[i]), float(vel_dot[i])
    for i, k in enumerate("pqr"):
        out[k+"_dot_rad_s2"] = float(omega_dot[i])
        out[k+"_deg_s"] = float(np.rad2deg(omega[i]))
        out[k+"_dot_deg_s2"] = float(np.rad2deg(omega_dot[i]))
    for i,k in enumerate(("phi", "theta", "psi")):
        out[k+"_dot_deg_s"] = float(np.rad2deg(euler_dot[i]))
    return out
