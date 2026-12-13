"""迎角SweepのMach別CSVに局所・代表中立点を追記する。

入力: 1行目コメント、2行目ヘッダー、3～40行目データ、41・42行目コメント。
座標: 機首原点、xは機尾方向正、zは上方向正。
係数: CABは機尾方向正、CNBは上方向正、CmBは機首上げ正。
依存ライブラリ: numpy, pandas
"""
import csv
import io
import os
import re
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd

# =============================================================
# 設定（通常はここだけ変更する）
# =============================================================
BASE_DIR = Path(__file__).resolve().parent
INPUT_DIR = BASE_DIR / "aero_csv"
OUTPUT_DIR = BASE_DIR / "aero_csv_np"
FILE_GLOB = "*.csv"  # 必要なら "*alpha*.csv" 等に絞る

# モーメント基準点と中立点の評価高さ [m]
X_REF = 0.25
Z_REF = 0.0
Z_NP = 0.05

# MACの25%位置・MAC長・Cmの基準長・胴体長 [m]
X_MAC_25 = 0.25
C_MAC = 1.0
C_CM = C_MAC
L_FUSELAGE = 5.0

# 代表中立点の近似迎角範囲 [deg]（両端を含む）
FIT_ALPHA_MIN_DEG = -2.0
FIT_ALPHA_MAX_DEG = 8.0
MIN_ABS_CN_ALPHA = 1e-3  # CNの迎角微係数の下限 [1/rad]
ADDITIONAL_COMMENT = ""
CSV_ENCODING = "utf-8"  # Shift-JIS系の場合は cp932

# CSVの物理行番号に対応（固定42行形式）
DATA_LAST_ROW = 40
MACH_PATTERN = re.compile(r"(?:^|[_-])Mach(\d+(?:\.\d+)?)(?=[_.-]|$)", re.I)
REQUIRED = ["alpha_deg", "beta_deg", "CAB", "CNB", "CmB"]
NP_COLUMNS = ["x_np_m", "h_np", "x_np_over_L"]


def calculate_neutral_points(df, fit_min=FIT_ALPHA_MIN_DEG,
                             fit_max=FIT_ALPHA_MAX_DEG):
    """1つの迎角Sweep表から中立点6列と代表値・近似点数を返す。

    幾何諸元は冒頭の設定を使用する。入力表の値・行順は変更しない。
    局所・代表とも、必要係数がそろった共通の有効点を使用する。
    """
    if not np.isfinite([X_REF, Z_REF, Z_NP, X_MAC_25]).all():
        raise ValueError("基準点座標は有限値にしてください。")
    if not all(np.isfinite(v) and v > 0 for v in
               (C_MAC, C_CM, L_FUSELAGE, MIN_ABS_CN_ALPHA)):
        raise ValueError("基準長・胴体長・微係数下限は有限の正の値にしてください。")
    if not np.isfinite([fit_min, fit_max]).all() or fit_min >= fit_max:
        raise ValueError("代表中立点の近似範囲が不正です。")
    missing = set(REQUIRED) - set(df.columns)
    if missing:
        raise ValueError(f"必須列がありません: {sorted(missing)}")

    # 計算用の表のみ数値化する。NaN・無限大・非数値は欠損扱い。
    data = df[REQUIRED].apply(pd.to_numeric, errors="coerce")
    data = data.replace([np.inf, -np.inf], np.nan)
    alpha = data["alpha_deg"]
    valid_angles = data[["alpha_deg", "beta_deg"]].notna().all(axis=1)
    beta = data.loc[valid_angles, "beta_deg"].to_numpy()
    if len(beta) and not np.allclose(beta, beta[0], rtol=0, atol=1e-8):
        raise ValueError("beta_degが一定ではありません。迎角Sweepを指定してください。")
    if alpha[valid_angles].duplicated().any():
        raise ValueError("迎角に重複があります。1ファイルに1つの迎角Sweepを指定してください。")

    # Cmを指定の中立点高さへ移す。高さが同じ場合はCABの値は不要。
    dz = Z_NP - Z_REF
    with np.errstate(over="ignore", invalid="ignore"):
        cm_new = data["CmB"] if dz == 0 else data["CmB"] - dz / C_CM * data["CAB"]
    valid = valid_angles & data["CNB"].notna() & np.isfinite(cm_new)
    idx = alpha[valid].sort_values().index
    x = np.deg2rad(alpha.loc[idx].to_numpy(dtype=float))
    # CNBと変換後Cmを同一の角度点で微分・近似する。
    y = np.column_stack([data.loc[idx, "CNB"], cm_new.loc[idx]])

    def position(slopes):
        """傾き [CN_alpha, Cm_new_alpha] からx_NPを計算する。"""
        cn_a, cm_a = np.asarray(slopes).T
        with np.errstate(divide="ignore", invalid="ignore", over="ignore"):
            xp = X_REF - C_CM * cm_a / cn_a
        return np.where(np.isfinite(cn_a) & np.isfinite(cm_a) &
                        (np.abs(cn_a) >= MIN_ABS_CN_ALPHA) & np.isfinite(xp), xp, np.nan)

    def normalized(xp):
        """x座標[m]、MAC基準、胴体長基準の3種類を返す。"""
        with np.errstate(over="ignore", invalid="ignore"):
            return np.column_stack([np.atleast_1d(xp),
                np.atleast_1d(0.25 + (xp - X_MAC_25) / C_MAC),
                np.atleast_1d(xp / L_FUSELAGE)])

    local_cols = [f"{c}_local" for c in NP_COLUMNS]
    rep_cols = [f"{c}_rep" for c in NP_COLUMNS]
    result = pd.DataFrame(np.nan, index=df.index, columns=local_cols + rep_cols)
    # 局所値: 欠損点を飛ばして、残りの点で2次精度差分。
    if len(idx) >= 3:
        with np.errstate(over="ignore", divide="ignore", invalid="ignore"):
            slopes = np.gradient(y, x, axis=0, edge_order=2)
        result.loc[idx, local_cols] = normalized(position(slopes))

    # 代表値: 指定範囲内の共通有効点で最小二乗直線近似。
    mask = alpha.loc[idx].between(fit_min, fit_max).to_numpy()
    n_fit = int(mask.sum())
    xp_rep = np.nan
    if n_fit >= 3:
        try:
            xp_rep = float(position(np.polyfit(x[mask], y[mask], 1)[0]))
        except np.linalg.LinAlgError:
            pass  # 代表値だけ算出不能にする。局所値は維持。
    rep = normalized(xp_rep)[0]
    rep[~np.isfinite(rep)] = np.nan
    result.loc[idx, rep_cols] = rep
    return result.replace([np.inf, -np.inf], np.nan), dict(zip(NP_COLUMNS, rep)), n_fit


def add_comment(row, text):
    """最後の非空白コメントの右隣に追記する。"""
    if text and text not in row:
        i = max((i for i, v in enumerate(row) if v.strip()), default=-1) + 1
        row[i:i+1] = [text]


def line_ending(line):
    """元の改行形式を取得する。"""
    return "\r\n" if line.endswith("\r\n") else line[-1:] if line.endswith(("\r", "\n")) else ""


def update_csv(input_file_path, output_file_path, fit_min=FIT_ALPHA_MIN_DEG,
               fit_max=FIT_ALPHA_MAX_DEG, comment="", encoding=CSV_ENCODING):
    """1ファイルの中立点を計算し、別のCSVへ保存。代表値の辞書を返す。"""
    src, dst = Path(input_file_path), Path(output_file_path)
    if src.resolve() == dst.resolve() or (dst.exists() and src.samefile(dst)):
        raise ValueError("入力と出力は別ファイルを指定してください。")
    if "\n" in comment or "\r" in comment:
        raise ValueError("追加コメントに改行は使用できません。")
    raw = src.read_bytes()
    if encoding.lower().replace("_", "-") in ("utf-8", "utf-8-sig"):
        encoding = "utf-8-sig" if raw.startswith(b"\xef\xbb\xbf") else "utf-8"
    lines = io.StringIO(raw.decode(encoding), newline="").readlines()
    if len(lines) < DATA_LAST_ROW + 2:
        raise ValueError("CSVには少なくとも42行必要です。")

    # 2～40行目だけDataFrame化する。元データは文字列として保持。
    header, *rows = csv.reader(lines[1:DATA_LAST_ROW], strict=True)
    names = [v.strip() for v in header]
    if len(rows) != DATA_LAST_ROW - 2 or any(len(r) != len(header) for r in rows):
        raise ValueError("データの行数または列数が不正です。")
    if len(set(names)) != len(names):
        raise ValueError("列名が重複しています。")
    df = pd.DataFrame(rows, columns=names)
    result, representative, n_fit = calculate_neutral_points(df, fit_min, fit_max)
    # 新規列は右端へ追加。同名列があれば更新する。
    df[result.columns] = result
    df.rename(columns=dict(zip(names, header)), inplace=True)
    table = df.to_csv(index=False, na_rep="", float_format="%.17g", lineterminator="\r\n")
    table_lines = io.StringIO(table, newline="").readlines()
    if len(table_lines) != DATA_LAST_ROW - 1:
        raise ValueError("表内に改行を含むセルは非対応です。")
    for i, line in enumerate(table_lines, 1):
        lines[i] = line[:-2] + line_ending(lines[i])

    # 1・41行目、43行目以降は変更しない。42行目のみ追記する。
    i = DATA_LAST_ROW + 1
    row = next(csv.reader([lines[i]], strict=True))
    add_comment(row, comment)
    add_comment(row, f"NP; local=gradient(edge_order=2); rep=least squares; "
                     f"fit=[{fit_min:g},{fit_max:g}] deg; n_fit={n_fit}; "
                     f"x_ref={X_REF:g}; z_ref={Z_REF:g}; z_np={Z_NP:g}; "
                     f"x_mac25={X_MAC_25:g}; c_mac={C_MAC:g}; c_cm={C_CM:g}; "
                     f"L={L_FUSELAGE:g} [m]; min_abs_CN_alpha={MIN_ABS_CN_ALPHA:g} [1/rad]")
    buf = io.StringIO(newline="")
    csv.writer(buf, lineterminator="\r\n").writerow(row)
    lines[i] = buf.getvalue()[:-2] + line_ending(lines[i])

    # 書き込みが完了してから出力先を置き換える。入力は変更しない。
    output = "".join(lines).encode(encoding)
    dst.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=dst.parent, delete=False) as tmp:
        temp_path = Path(tmp.name)
    try:
        temp_path.write_bytes(output)
        os.replace(temp_path, dst)
    finally:
        temp_path.unlink(missing_ok=True)
    return representative


def main():
    """入力フォルダ内のMach付きCSVをMach昇順で個別処理する。"""
    if not INPUT_DIR.is_dir():
        raise FileNotFoundError(f"入力フォルダがありません: {INPUT_DIR}")
    if INPUT_DIR.resolve() == OUTPUT_DIR.resolve():
        raise ValueError("入力・出力フォルダを分けてください。")
    files = [p for p in INPUT_DIR.glob(FILE_GLOB)
             if p.is_file() and MACH_PATTERN.search(p.stem)]
    files.sort(key=lambda p: (float(MACH_PATTERN.search(p.stem).group(1)), p.name))
    if not files:
        raise FileNotFoundError(f"Mach付きCSVがありません: {INPUT_DIR}")
    failed = 0
    for path in files:
        try:
            rep = update_csv(path, OUTPUT_DIR / path.name,
                             FIT_ALPHA_MIN_DEG, FIT_ALPHA_MAX_DEG,
                             ADDITIONAL_COMMENT, CSV_ENCODING)
            print(f"{path.name}: x_NP_rep = {rep['x_np_m']:.8g} m")
        except (ValueError, OSError, csv.Error) as exc:
            failed += 1
            print(f"{path.name}: エラー: {exc}")
    print(f"完了: {len(files)-failed}/{len(files)} ファイル → {OUTPUT_DIR}")
    return failed


if __name__ == "__main__":
    raise SystemExit(1 if main() else 0)
