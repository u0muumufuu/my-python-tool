"""迎角・横滑り角SweepのCSVに局所・代表空力微係数 [/rad] を追記する。"""
import csv
import io
import os
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd

# =============================================================
# 設定（通常はここだけ変更する）
# =============================================================
BASE_DIR = Path(__file__).resolve().parent
input_file_path = BASE_DIR / "aero_sweep_sample.csv"
output_file_path = BASE_DIR / "aero_sweep_sample_result.csv"
SWEEP = "alpha"  # "alpha": 迎角、"beta": 横滑り角
FIT_MIN_DEG = -2.0
FIT_MAX_DEG = 8.0
ADDITIONAL_COMMENT = ""  # 42行目への任意コメント
CSV_ENCODING = "utf-8"  # Shift-JIS系なら "cp932"

COEFFICIENTS = ["CNB", "CAB", "CmB", "CYB", "ClB", "CnB",
                "CLS", "CDS", "CmS", "CYS", "ClS", "CnS"]


def add_comment(row, text):
    """42行目の最後のコメントの1列右に追記する。同じコメントは重複させない。"""
    if text and text not in row:
        i = max((i for i, v in enumerate(row) if v.strip()), default=-1) + 1
        row[i:i+1] = [text]


def calculate_derivatives(df, sweep, fit_min, fit_max):
    """係数ごとに欠損点を除外し、元の行順で微係数を返す。"""
    if sweep not in ("alpha", "beta"):
        raise ValueError('SWEEPは "alpha" または "beta" を指定してください。')
    if not np.isfinite([fit_min, fit_max]).all() or fit_min >= fit_max:
        raise ValueError("近似範囲を正しく指定してください。")

    # 計算用の表だけ数値化する。元のCSVの値・桁数は変更しない。
    required = ["alpha_deg", "beta_deg", *COEFFICIENTS]
    data = df[required].apply(pd.to_numeric, errors="coerce")
    data = data.replace([np.inf, -np.inf], np.nan)
    angle = data[f"{sweep}_deg"]
    fixed = data["beta_deg" if sweep == "alpha" else "alpha_deg"]
    valid_angles = angle.notna() & fixed.notna()
    fixed_valid = fixed[valid_angles].to_numpy()
    if len(fixed_valid) and not np.allclose(fixed_valid, fixed_valid[0], rtol=0, atol=1e-8):
        raise ValueError("Sweep対象でない角度が一定ではありません。")
    if angle[valid_angles].duplicated().any():
        raise ValueError("Sweep角度に重複があります。")

    result = pd.DataFrame(index=df.index)
    representative, fit_counts = {}, {}
    for name in COEFFICIENTS:
        # この係数と両角度が有効な行だけ使用し、角度順に並べる。
        valid = valid_angles & data[name].notna()
        idx = angle[valid].sort_values().index
        x = np.deg2rad(angle.loc[idx].to_numpy())
        y = data.loc[idx, name].to_numpy(dtype=float)
        local_col, rep_col = f"{name}_{sweep}_local", f"{name}_{sweep}_rep"
        result[local_col] = result[rep_col] = np.nan
        # 欠損点を飛ばして不等間隔の2次精度差分を計算する。
        if len(idx) >= 3:
            with np.errstate(over="ignore", divide="ignore", invalid="ignore"):
                result.loc[idx, local_col] = np.gradient(y, x, edge_order=2)
        # 代表値は指定範囲内の有効点のみで最小二乗直線近似する。
        mask = angle.loc[idx].between(fit_min, fit_max).to_numpy()
        fit_counts[name] = int(mask.sum())
        slope = np.nan
        if fit_counts[name] >= 3:
            try:
                slope = np.polyfit(x[mask], y[mask], 1)[0]
            except np.linalg.LinAlgError:
                pass  # この係数の代表値のみ算出不能とする。
        representative[name] = slope if np.isfinite(slope) else np.nan
        result.loc[idx, rep_col] = representative[name]
    return result.replace([np.inf, -np.inf], np.nan), representative, fit_counts


def update_csv(input_file_path, output_file_path, sweep, fit_min, fit_max,
               comment="", encoding="utf-8"):
    """入力CSVを変更せず、微係数とコメントを追加したCSVを別のパスに保存する。"""
    input_file_path = Path(input_file_path)
    output_file_path = Path(output_file_path)
    # 同じファイル（相対パス・絶対パス・リンクによる別名も含む）への上書きを防止する。
    if (input_file_path.resolve() == output_file_path.resolve()
            or (output_file_path.exists() and input_file_path.exists()
                and input_file_path.samefile(output_file_path))):
        raise ValueError("入力CSVと出力CSVには異なるファイルを指定してください。")
    if "\n" in comment or "\r" in comment:
        raise ValueError("追加コメントには改行を含めないでください。")
    raw = input_file_path.read_bytes()
    if encoding.lower().replace("_", "-") in ("utf-8", "utf-8-sig"):
        encoding = "utf-8-sig" if raw.startswith(b"\xef\xbb\xbf") else "utf-8"
    lines = io.StringIO(raw.decode(encoding), newline="").readlines()
    if len(lines) < 42:
        raise ValueError("CSVには少なくとも42行必要です。")

    # コメント行を除いた表だけDataFrame化。csv.readerで列数も検証する。
    header, *rows = csv.reader(lines[1:40], strict=True)
    names = [name.strip() for name in header]
    if len(rows) != 38 or any(len(row) != len(header) for row in rows):
        raise ValueError("3～40行目の行数または列数が不正です。")
    if len(set(names)) != len(names):
        raise ValueError("ヘッダーの列名が重複しています。")
    df = pd.DataFrame(rows, columns=names)
    missing = set(["alpha_deg", "beta_deg", *COEFFICIENTS]) - set(df.columns)
    if missing:
        raise ValueError(f"必須列がありません: {sorted(missing)}")

    result, representative, counts = calculate_derivatives(df, sweep, fit_min, fit_max)
    # 同名列は更新、新しい列は右端に追加。元の文字列は維持する。
    df[result.columns] = result
    df.rename(columns=dict(zip(names, header)), inplace=True)
    # Pandasで表をCSV化。NaNは空欄、元の物理行の改行形式を維持する。
    table_lines = io.StringIO(df.to_csv(index=False, na_rep="", float_format="%.17g",
                                       lineterminator="\r\n"), newline="").readlines()
    if len(table_lines) != 39:
        raise ValueError("表内の改行を含むセルには対応していません。")
    for i, line in enumerate(table_lines, 1):
        ending = "\r\n" if lines[i].endswith("\r\n") else lines[i][-1:]
        lines[i] = line[:-2] + ending

    # 42行目の既存コメントを保持し、任意コメント・計算条件を追記する。
    old = next(csv.reader([lines[41]], strict=True))
    row = old.copy()
    add_comment(row, comment)
    add_comment(row, f"{sweep} derivatives [1/rad]; local=gradient(edge_order=2); "
                     f"rep=least squares; fit=[{fit_min:g},{fit_max:g}] deg; "
                     f"missing=skip per coefficient; fit n: " + ", ".join(f"{k}={v}" for k,v in counts.items()))
    if row != old:
        buffer = io.StringIO(newline="")
        csv.writer(buffer, lineterminator="\r\n").writerow(row)
        ending = "\r\n" if lines[41].endswith("\r\n") else (
            lines[41][-1:] if lines[41].endswith(("\r", "\n")) else "")
        lines[41] = buffer.getvalue()[:-2] + ending

    # 入力には書き込まず、出力先と同じフォルダの一時ファイルから置き換える。
    output = "".join(lines).encode(encoding)
    with tempfile.NamedTemporaryFile(dir=output_file_path.parent, delete=False) as tmp:
        temp_path = Path(tmp.name)
    try:
        temp_path.write_bytes(output)
        os.replace(temp_path, output_file_path)
    finally:
        temp_path.unlink(missing_ok=True)
    return representative


if __name__ == "__main__":
    result = update_csv(input_file_path, output_file_path, SWEEP,
                        FIT_MIN_DEG, FIT_MAX_DEG, ADDITIONAL_COMMENT, CSV_ENCODING)
    print(f"出力完了: {output_file_path}")
    for name, value in result.items():
        print(f"{name}_{SWEEP} [1/rad]: {value:.8g}" if np.isfinite(value)
              else f"{name}_{SWEEP} [1/rad]: 算出不可")
