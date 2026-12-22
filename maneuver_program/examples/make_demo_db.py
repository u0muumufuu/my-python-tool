"""架空の係数DB。実機設計や適合証明には使用しない。"""
from itertools import product
from pathlib import Path
import pandas as pd

HERE = Path(__file__).resolve().parent


def body_coeff(a, e, beta=0., da=0., dr=0.):
    return dict(CNB=.20+.075*a+.004*e, CAB=.030+.0015*a,
                CmB=.040-.018*a-.045*e, CYB=-.015*beta+.010*dr,
                ClB=-.005*beta+.020*da, CnB=.008*beta+.018*dr)


def make_db(path=HERE/"demo_aero.xlsx"):
    long = []
    long_rate = []
    full = []
    for a,e in product([-10.,0.,10.,20.], [-15.,0.,15.]):
        c = body_coeff(a,e)
        row = dict(ALPHA_deg=a,ELEV_deg=e,Mach=.3, **{k:c[k] for k in ("CNB","CAB","CmB")})
        long.append(row)
        for qhat in [-.1,0.,.1]:
            long_rate.append(row | {"Q_HAT":qhat,"CmB":c["CmB"]-8*qhat})
    for a,e,b,da,dr in product([-10.,0.,10.,20.],[-15.,0.,15.],
                                 [-10.,0.,10.],[-15.,0.,15.],[-15.,0.,15.]):
        full.append(dict(ALPHA_deg=a,ELEV_deg=e,BETA_deg=b,AIL_deg=da,RUD_deg=dr,
                         **body_coeff(a,e,b,da,dr)))
    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        pd.DataFrame(long).to_excel(writer, sheet_name="Longitudinal", index=False)
        pd.DataFrame(long_rate).to_excel(writer, sheet_name="LongRate", index=False)
        pd.DataFrame(full).to_excel(writer, sheet_name="Full", index=False)
    return path


if __name__ == "__main__":
    print(make_db())
