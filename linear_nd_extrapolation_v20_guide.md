# v20 — `ExcelInterpolator(method="linear_nd")` の凸包外外挿

## 目的と互換性

v19までは、SciPyの`LinearNDInterpolator`が既知点の凸包の外でNaNを返し、
完全な出力列では`predict()`が`ValueError`を発生させていました。
v20では、**同じコードで凸包外を線形外挿**できるようにしました。
引数名、出力型、`predict(**coordinates)`、`reload()`、`output_status`などの
既存APIは維持しています。

注意：凸包外の従来の例外動作を使っている処理には**結果の挙動変更**があります。
そのような呼び出しでは `extrapolation="none"` を指定してください。
`check_bounds=True`（デフォルト）の各軸の範囲外チェックは変更していません。

## 使用方法

```python
from utils.interpolation import ExcelInterpolator

model = ExcelInterpolator(
    "aero.xlsx", "DB", ["alpha", "delta_e"], ["CL", "CD"],
    method="linear_nd", check_bounds=False,
    # extrapolation="linear",  # デフォルトなので省略可能
)
result = model.predict(alpha=12.0, delta_e=5.0)
```

- `extrapolation="linear"`（デフォルト）: 凸包境界の単体に隣接する
  Delaunay単体の区分線形関数を、凸包の外側へ延長します。
- `extrapolation="nearest"`: 凸包内は従来のLinearND、凸包外は最近傍観測点の値を返します。
- `extrapolation="rbf"`: 凸包内は従来のLinearND、凸包外は
  `scipy.interpolate.RBFInterpolator(kernel="thin_plate_spline", smoothing=0)` を使います。
- `extrapolation="none"`: v19と同じ凸包外の動作を保持します。
  欠損のない出力列では`ValueError`、欠損のある出力列では`NaN`になります。

`extrapolation` 引数は `method="linear_nd"` のみ対応です。未指定の場合、
他の方式(`rbf`, `regular_grid`, `nearest_nd`, `pchip`)の動作はv19から変わりません。

## 「外挿」の2種類の範囲を区別

1. **各軸の最小・最大値を超える**：`check_bounds=True`なら従来どおりエラー。
   このエラーを解除して外挿するには`check_bounds=False`が必要。
2. **各軸の範囲内だが、観測点の凸包の外にある**：
   `check_bounds=True`でも`linear_nd`の外挿を利用できます。

`check_bounds`は凸包内外の判定には使用しません。

## `linear` 外挿方式の定義

`LinearNDInterpolator`が凸包外と判定した座標に対し、元のDelaunay分割の
**境界面**を列挙します。境界面ごとに正規化済み座標での外向き単位法線を計算し、
評価点が境界面から外向きに離れた**符号付き距離が最大**となる境界面を選びます。
その境界面に接するDelaunay単体の重心座標を、凸包外にも適用して出力値を算出します。

- この「最大逸脱」ルールは外挿で使う単体を一意的に定める*実装上の選択*です。
  他の定義（境界面への最近距離、局所回帰など）も可能です。
- 境界面を切り替える位置で、外挿結果の勾配や値が不連続になる可能性があります。
- 正規化済みの入力座標を使うので、元の入力変数の単位による距離の偏りは低減します。
- 外挿は**物理モデルではなく幾何的な延長**です。外側ほど推定精度は保証されません。
- 凸包内は元のSciPy `LinearNDInterpolator`の補間結果を変更しません。
- 高次元の格子などでQhullが**退化単体**を生成した場合、非有限な変換行列を持つ
  境界面はスキップします。全境界面が使用不能なときのみ、全学習点に対する
  一次最小二乗回帰を凸包外のフォールバックとして使用します。

## 多次元・複数出力・欠損値

従来どおり次をサポートします。

- 2次元以上の`linear_nd` (Delaunayが構築可能であること)。
- `predict(alpha=np.array([...]), delta_e=...)` のような配列とbroadcast。
- 複数出力、出力ごとの`#N/A`/`=NA()`/`NaN`の除外。
- 入力値が`NaN`/`Inf`/`None`の評価点は全出力で`NaN`。
- 有効データが極端に少なく補間器を構築できない出力は、従来どおり`NaN`。

欠損している出力ごとに学習点が異なるため、**凸包も出力ごとに異なります**。
`regular_grid`の出力欠損に伴う内部`LinearNDInterpolator`へのフォールバックは
本変更の対象外です (`method="linear_nd"`を明示した場合のみ適用)。

## 試験例

入力点`(x,y,F) = (0,0,0), (1,0,1), (0,1,1)`では、
凸包内の線形補間式は `F=x+y` です。

- `predict(x=.2, y=.2)` → `F=0.4` (内部)
- `predict(x=.9, y=.9)` → `F=1.8` (各軸の範囲内だが凸包外)
- `predict(x=1.2, y=.1)` → `check_bounds=True`ならエラー、
  `check_bounds=False`なら`F=1.3`

## 外挿方式の選び方

|方式|特徴|注意点|
|---|---|---|
|`linear`|境界の勾配を延長。連続的な変化を仮定|大きく外へ行くと値が大きく発散する場合|
|`nearest`|既知点の値を返す。急激な発散を抑える|凸包境界で値が不連続になる場合|
|`rbf`|データ全体の傾向をもとに滑らかな値を予測|境界近くでも境界での連続性は保証されない|
|`none`|未観測領域を計算しない|外挿が必要な場合は結果が出ない|

SciPy参考：
- https://docs.scipy.org/doc/scipy/reference/generated/scipy.interpolate.LinearNDInterpolator.html
- https://docs.scipy.org/doc/scipy/reference/generated/scipy.spatial.Delaunay.html
