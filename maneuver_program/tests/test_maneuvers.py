"""架空データと独立した解析式を使ったPython 3.13回帰試験。"""
import json
import tempfile
import unittest
from pathlib import Path
import numpy as np
import pandas as pd

from src.maneuvers import *
from src.maneuvers.aerodynamics import stability_to_body
from src.maneuvers.dynamics import body_to_ned
from examples.make_demo_db import make_db, body_coeff
from examples.run_examples import (aircraft, create_solvers, long_config, full_config,
                                  level_case, pullup_case, turn_case)


class TestManeuvers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temp.name)
        cls.path = make_db(cls.root/"demo.xlsx")
        cls.long, cls.full = create_solvers(cls.path)
        cls.ac = aircraft()

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def snapshot(self, **updates):
        return ManeuverCase("snapshot", dict(alpha_deg=3., theta_deg=4.,
            elevator_deg=-1., q_rad_s=.2, T_N=2000.) | updates)

    def long_fixed(self, mode="force_and_moment", engines=None, method="auto"):
        return ManeuverSolver(self.ac, AeroTable(long_config(self.path),"longitudinal"),
            Thrust(engines or [Engine("engine",(0.,0.,.5))], "fixed", mode),
            self.long.flight, solver_method=method)

    def test_level(self):
        r = self.long.solve(level_case())
        self.assertTrue(r.converged)
        self.assertEqual(r.solver_method,"EquationSolver")
        self.assertAlmostEqual(r.physical["gamma_deg"],0.,places=8)
        np.testing.assert_allclose(r.physical["a_cg_B_m_s2"],0.,atol=1e-7)
        self.assertAlmostEqual(r.physical["n_z"],np.cos(np.deg2rad(r.physical["theta_deg"])),places=8)

    def test_pullup(self):
        r = self.long.solve(pullup_case())
        self.assertAlmostEqual(r.physical["n_z"],2.,places=8)
        self.assertGreater(r.physical["q_rad_s"],0.)
        self.assertAlmostEqual(r.physical["q_dot_rad_s2"],0.,places=8)
        self.assertGreater(np.linalg.norm(r.loads_input["a_cg"]),9.)

    def test_turn(self):
        r = self.full.solve(turn_case())
        self.assertAlmostEqual(r.physical["gamma_deg"],0.,places=8)
        self.assertAlmostEqual(r.physical["beta_dot_deg_s"],0.,places=8)
        self.assertAlmostEqual(r.physical["phi_dot_deg_s"],0.,places=8)
        self.assertAlmostEqual(r.physical["theta_dot_deg_s"],0.,places=8)
        self.assertGreater(r.physical["r_rad_s"],0.)
        np.testing.assert_allclose(r.physical["omega_dot_B_rad_s2"],0.,atol=1e-8)

    def test_component_acceleration(self):
        r = self.long_fixed().solve(self.snapshot())
        s = r.physical
        a = np.asarray(s["a_cg_B_m_s2"])
        self.assertAlmostEqual(s["g_x_m_s2"],-G0*np.sin(np.deg2rad(4)),places=10)
        np.testing.assert_allclose(a, np.asarray(s["total_force_B_N"])/self.ac.mass_kg)
        np.testing.assert_allclose(s["velocity_dot_B_m_s2"],
            a-np.cross(s["omega_B_rad_s"],s["velocity_B_m_s"]))
        np.testing.assert_allclose(s["omega_dot_B_rad_s2"],np.linalg.solve(
            self.ac.inertia_kg_m2,np.asarray(s["total_moment_CG_B_Nm"])-
            np.cross(s["omega_B_rad_s"],self.ac.inertia_kg_m2@np.asarray(s["omega_B_rad_s"]))))

    def test_thrust_force_only(self):
        r = self.long_fixed("force_only").solve(self.snapshot())
        self.assertEqual(r.trim["thrust_moment_CG_B_Nm"],[0.,0.,0.])
        self.assertEqual(r.physical["thrust_moment_CG_B_Nm"],[0.,1000.,0.])
        self.assertAlmostEqual(r.physical["q_dot_rad_s2"]-r.trim["q_dot_rad_s2"],1000./12000.)

    def test_required_force_only(self):
        solver = ManeuverSolver(self.ac,self.long.aero,
            Thrust([Engine("e",(0.,0.,.4))],"required","force_only"),self.long.flight)
        r=solver.solve(level_case())
        self.assertGreater(r.physical["T_N"],0.)
        self.assertAlmostEqual(r.trim["q_dot_rad_s2"],0.)
        self.assertAlmostEqual(r.physical["q_dot_rad_s2"],r.physical["T_N"]*.4/12000.)

    def test_fixed_exclude(self):
        r = self.long_fixed("exclude").solve(self.snapshot())
        self.assertEqual(r.trim["thrust_force_B_N"],[0.,0.,0.])
        self.assertAlmostEqual(r.physical["a_x_m_s2"]-r.trim["a_x_m_s2"],2000./2200.)

    def test_required_exclude(self):
        solver = ManeuverSolver(self.ac,self.long.aero,Thrust([Engine("e",(0,0,0))],
            "required","exclude"),self.long.flight)
        c = self.snapshot()
        del c.fixed["T_N"]
        r = solver.solve(c)
        self.assertGreater(r.physical["T_N"],0.)
        self.assertAlmostEqual(r.physical["V_dot_m_s2"],0.,places=9)
        self.assertEqual(r.trim["thrust_force_B_N"],[0.,0.,0.])

    def test_fixed_thrust_solve(self):
        case = level_case()
        del case.unknowns["T_N"]
        del case.targets["V_dot_m_s2"]
        case.fixed["T_N"] = 2500.
        r = self.long_fixed().solve(case)
        self.assertEqual(r.physical["T_N"],2500.)
        self.assertNotAlmostEqual(r.physical["V_dot_m_s2"],0.)

    def test_bounded_solver(self):
        solver = ManeuverSolver(self.ac,self.long.aero,self.long.thrust,self.long.flight,
                                solver_method="bounded")
        r = solver.solve(level_case())
        self.assertEqual(r.solver_method,"scipy.least_squares")
        self.assertLess(r.scaled_residual_max,1e-7)

    def test_roll_reversal_snapshot(self):
        state = dict(alpha_deg=4.,beta_deg=0.,phi_deg=15.,theta_deg=4.,
                     p_rad_s=.5,q_rad_s=.05,r_rad_s=.06,elevator_deg=-1.,
                     aileron_deg=-10.,rudder_deg=0.,T_N=2000.)
        solver = ManeuverSolver(self.ac,self.full.aero,Thrust([Engine("e",(0,0,0))],"fixed"),
                                self.full.flight)
        r = solver.solve(ManeuverCase("切り返し",state))
        self.assertLess(r.physical["p_dot_rad_s2"],0.)
        self.assertEqual(r.physical["p_rad_s"],.5)

    def test_single_unknown_roll_rate(self):
        state = dict(alpha_deg=4.,beta_deg=0.,phi_deg=0.,theta_deg=4.,
                     q_rad_s=0.,r_rad_s=0.,elevator_deg=-1.,
                     aileron_deg=5.,rudder_deg=0.,T_N=2000.)
        solver = ManeuverSolver(self.ac,self.full.aero,Thrust([Engine("e",(0,0,0))],"fixed"),
                                self.full.flight)
        r=solver.solve(ManeuverCase("rate",state,{"p_rad_s":1.},
                                   {"p_dot_rad_s2":0.}))
        self.assertAlmostEqual(r.physical["p_rad_s"],3.75,places=8)
        self.assertEqual(r.solver_method,"EquationSolver")

    def test_asymmetric_engine(self):
        solver = ManeuverSolver(self.ac,self.full.aero,
            Thrust([Engine("right",(0,2,0))],"fixed"),self.full.flight)
        r = solver.solve(ManeuverCase("片発",dict(alpha_deg=3.,beta_deg=0.,phi_deg=0.,
            theta_deg=3.,p_rad_s=0.,q_rad_s=0.,r_rad_s=0.,elevator_deg=0.,
            aileron_deg=0.,rudder_deg=0.,T_N=2000.)))
        self.assertAlmostEqual(r.physical["thrust_moment_CG_B_Nm"][2],-4000.)
        self.assertLess(r.physical["r_dot_rad_s2"],0.)

    def test_lon_reject_asymmetry(self):
        with self.assertRaisesRegex(ValueError,"推力"):
            self.long_fixed(engines=[Engine("offset",(0,1,0))])
        c = self.snapshot(beta_deg=1.)
        with self.assertRaisesRegex(ValueError,"beta_deg"):
            self.long_fixed().solve(c)

    def test_mach_absent_and_single(self):
        self.assertIn("Mach",self.long.aero.ignored_axes)
        self.assertIn("Mach",self.full.aero.ignored_axes)
        state = dict(alpha_deg=3.,beta_deg=0.,elevator_deg=-1.,
                     p_rad_s=0.,q_rad_s=0.,r_rad_s=0.)
        c1 = self.long.aero.coefficients(state,resolve_flight(0.,"Mach",.2),self.ac)
        c2 = self.long.aero.coefficients(state,resolve_flight(0.,"Mach",.8),self.ac)
        self.assertEqual(c1,c2)

    def test_mach_sweep(self):
        path = self.root/"mach_sweep.xlsx"
        pd.DataFrame([dict(ALPHA_deg=a,Mach=m,CNB=a*.1+m,CAB=.02,CmB=-.01*a)
            for a in (0.,10.) for m in (.2,.6)]).to_excel(path,index=False,sheet_name="Aero")
        aero = AeroTable(AeroConfig(path),"longitudinal")
        state=dict(alpha_deg=5.,beta_deg=0.,p_rad_s=0.,q_rad_s=0.,r_rad_s=0.)
        self.assertAlmostEqual(aero.coefficients(state,resolve_flight(0.,"Mach",.4),self.ac)["CNB"],.9)
        with self.assertRaises(AeroDomainError):
            aero.coefficients(state,resolve_flight(0.,"Mach",.8),self.ac)

    def test_rate_table_no_double_count(self):
        a = AeroTable(AeroConfig(self.path,"LongRate",rate_mode="table",
            inputs={"alpha_deg":"ALPHA_deg","Mach":"Mach","elevator_deg":"ELEV_deg",
                    "q_hat":"Q_HAT"}),"longitudinal")
        state = dict(alpha_deg=3.,beta_deg=0.,elevator_deg=-1.,
                     p_rad_s=0.,q_rad_s=.2,r_rad_s=0.)
        f = self.long.flight
        c = a.coefficients(state,f,self.ac)
        expected = body_coeff(3.,-1.)["CmB"]-8*.2*self.ac.c_ref_m/(2*f.TAS_m_s)
        self.assertAlmostEqual(c["CmB"],expected)
        with self.assertRaises(ValueError):
            AeroConfig(self.path,rate_mode="table",derivatives={"CmB":{"q":-1.}})

    def test_stability_transformation(self):
        path = self.root/"stability.xlsx"
        pd.DataFrame([dict(ALPHA_deg=a, CLS=.5, CDS=.1,CmS=.02,CYS=.03,ClS=.04,CnS=.05)
                      for a in (0.,20.)]).to_excel(path,sheet_name="Aero",index=False)
        a = AeroTable(AeroConfig(path,axis="stability",inputs={"alpha_deg":"ALPHA_deg"}),"full_6dof")
        state = dict(alpha_deg=10.,beta_deg=4.,p_rad_s=0.,q_rad_s=0.,r_rad_s=0.)
        c=a.coefficients(state,self.full.flight,self.ac)
        R=stability_to_body(10.)
        np.testing.assert_allclose([-c["CAB"],c["CYB"],-c["CNB"]],R@[-.1,.03,-.5])
        np.testing.assert_allclose([c["ClB"],c["CmB"],c["CnB"]],R@[.04,.02,.05])

    def test_only_required_columns(self):
        self.assertEqual(self.long.aero.output_cols,["CNB","CAB","CmB"])
        with self.assertRaisesRegex(ValueError,"係数列"):
            AeroTable(long_config(self.path),"full_6dof")

    def test_constant_control_reject(self):
        path=self.root/"constant.xlsx"
        pd.DataFrame([dict(ALPHA_deg=a,ELEV_deg=0.,CNB=.1*a,CAB=.03,CmB=-.01*a)
                      for a in [-5,5]]).to_excel(path,sheet_name="Aero",index=False)
        a=AeroTable(AeroConfig(path,inputs={"alpha_deg":"ALPHA_deg","elevator_deg":"ELEV_deg"}),"longitudinal")
        with self.assertRaises(AeroDomainError):
            a.coefficients(dict(alpha_deg=1.,beta_deg=0.,elevator_deg=1.,
                                p_rad_s=0.,q_rad_s=0.,r_rad_s=0.),self.long.flight,self.ac)

    def test_bad_target_counts(self):
        c=level_case()
        del c.targets["V_dot_m_s2"]
        with self.assertRaisesRegex(ValueError,"一致"):
            self.long.solve(c)

    def test_rank_and_infeasible(self):
        c=level_case()
        c.targets["gamma_deg"]=80.
        with self.assertRaises((TrimError,ValueError)):
            self.long.solve(c)

    def test_redundant_unobservable_heading(self):
        solver=self.long_fixed()
        c=self.snapshot()
        gamma=solver.solve(c).physical["gamma_deg"]
        c.unknowns["psi_deg"]=0.
        c.targets["gamma_deg"]=gamma
        with self.assertRaisesRegex(TrimError,"特異"):
            solver.solve(c)

    def test_full_rate_table(self):
        from itertools import product
        path = self.root/"rates_full.xlsx"
        pd.DataFrame([dict(ALPHA_deg=a,P=p,Q=q,R=r,CNB=.2+.1*a,CAB=.1,
                     CmB=q*-2.,CYB=.1*r,ClB=p*-3.,CnB=r*-4.)
                     for a,p,q,r in product([0.,10.],[-.1,.1],[-.1,.1],[-.1,.1])]
                     ).to_excel(path,sheet_name="Aero",index=False)
        aero=AeroTable(AeroConfig(path,rate_mode="table",inputs={
            "alpha_deg":"ALPHA_deg","p_hat":"P","q_hat":"Q","r_hat":"R"}),"full_6dof")
        f=self.full.flight
        s=dict(alpha_deg=5.,beta_deg=3.,p_rad_s=.2,q_rad_s=.3,r_rad_s=.4)
        c=aero.coefficients(s,f,self.ac)
        self.assertAlmostEqual(c["ClB"],-3*.2*self.ac.b_ref_m/(2*f.TAS_m_s))
        self.assertAlmostEqual(c["CmB"],-2*.3*self.ac.c_ref_m/(2*f.TAS_m_s))
        self.assertAlmostEqual(c["CnB"],-4*.4*self.ac.b_ref_m/(2*f.TAS_m_s))

    def test_json_and_loads(self):
        r=self.long.solve(pullup_case())
        path=self.root/"result.json"
        r.save_json(path)
        out=json.loads(path.read_text())
        np.testing.assert_allclose(out["loads_input"]["a_cg"],
                                   out["physical"]["a_cg_B_m_s2"])
        a=np.array(out["loads_input"]["a_cg"])
        g=np.array(out["loads_input"]["g_B"])
        np.testing.assert_allclose((a-g)/G0,out["loads_input"]["n_B"])

    def test_atmosphere_roundtrip(self):
        for Mach in (.2,.85,1.5):
            first=resolve_flight(10000.,"Mach",Mach)
            for k,v in [("TAS",first.TAS_m_s),("CAS",first.CAS_m_s),("EAS",first.EAS_m_s)]:
                second=resolve_flight(10000.,k,v)
                self.assertAlmostEqual(second.Mach,Mach,places=9)

    def test_external_provider(self):
        class MyProvider:
            def resolve(self,h,kind,v):
                return StandardAtmosphere().resolve(h,kind,v)
        f=resolve_flight(8000.,"Mach",.5,MyProvider())
        self.assertAlmostEqual(f.Mach,.5)

    def test_gravity_transform(self):
        R=body_to_ned(30.,20.,47.)
        np.testing.assert_allclose(R.T@R,np.eye(3),atol=1e-12)
        np.testing.assert_allclose(R.T@[0.,0.,G0],
            G0*np.array([-np.sin(np.deg2rad(20)),np.sin(np.deg2rad(30))*np.cos(np.deg2rad(20)),
                         np.cos(np.deg2rad(30))*np.cos(np.deg2rad(20))]))


if __name__=="__main__":
    unittest.main()
