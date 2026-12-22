# 機動条件から飛行状態・加速度を計算するプログラム

Python 3.13 / 2026-12-22 / v1.0

このパッケージは、既存の航空機荷重計算（`src/loads/`）とは独立して、
高度・速度・全機空力係数DB・質量特性・機動条件から、迎角、横滑り角、舵角、
必要推力、姿勢角、角速度・角加速度、重心の実加速度、比力、重力などを計算します。
結果は飛行性能・飛行特性や、別途作成済みの荷重計算に利用できます。

**対象は定常・準定常の瞬間状態です。** 時間積分、非定常空力、舵面の時間応答、
突風応答、弾性変形、エンジン性能モデルは含みません。
指定した瞬間の角加速度はゼロとは限りません。実機の設計荷重や耐空性・強度を
本プログラム単独で保証するものではありません。添付のExcelは架空の検証用データです。

## 1. 最初に実行する

ZIPを展開し、`maneuver_program` を作業フォルダにします。

Windows PowerShell:

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m examples.run_examples
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

Linux / macOS:

```bash
python3.13 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m examples.run_examples
.venv/bin/python -m unittest discover -s tests -v
```

`examples/run_examples.py` はサンプルExcelを生成し、水平飛行、2G引き起こし、
30°バンクの水平協調旋回を計算します。
各ケースの結果は `examples/results/*.json` に保存されます。
自機の設定をまとめて変更する場合は `examples/user_template.py` を編集し、
`python -m examples.user_template` で実行します。こちらはDBを生成・上書きしません。
サンプルExcelを実機のファイルに置き換えるときは、サンプル生成を行わない自分用の実行ファイルを作ります。

既存のプロジェクトに移すときは、`src/maneuvers/` を既存の `src/` にコピーします。
`src/utils/` 内は今回同梱した既存の2ファイル（`interpolation.py`、`solvers.py`）を使用します。
既に同じ関数があるなら上書きする必要はありません。既存の荷重プログラムのファイルは変更していません。
実行環境はPython 3.13.5、numpy 2.3.5、scipy 1.17.0、pandas 2.2.3、openpyxl 3.1.5で検証しました。
別のバージョンやutilsを使用した場合はテストを再実行してください。

## 2. フォルダ構成と変更箇所

```text
maneuver_program/
├── README.md
├── requirements.txt
├── src/
│   ├── __init__.py
│   ├── utils/
│   │   ├── interpolation.py  # 既存の共通補間ユーティリティそのまま
│   │   └── solvers.py        # 既存の共通求根ユーティリティそのまま
│   └── maneuvers/
│       ├── __init__.py
│       ├── models.py         # 基準諸元・CG・慣性テンソル・エンジン推力
│       ├── atmosphere.py     # 大気・Mach/TAS/CAS/EAS変換の窓口
│       ├── aerodynamics.py   # DB列名・Excel読込・補間・レート補正・軸変換
│       ├── dynamics.py       # 運動方程式・座標変換・加速度
│       └── solver.py         # 機動条件・固定値/未知数/拘束・求解・出力
├── examples/
│   ├── make_demo_db.py
│   ├── demo_aero.xlsx
│   ├── run_examples.py
│   ├── user_template.py  # 自機用の入力ひな形
│   └── results/
└── tests/
    └── test_maneuvers.py
```

| 変更したいもの | 修正する場所 |
|---|---|
| Excel列名や舵角の種類 | 自分の実行ファイルの AeroConfig.inputs / outputs |
| Excelの読み方そのもの | aerodynamics.py |
| 動安定微係数・補間方式 | 自分の実行ファイルの AeroConfig |
| 大気クラス・速度変換 | atmosphere.py の provider接続（または実行側でproviderを渡す） |
| 機体諸元・推力作用点 | 実行ファイルの Aircraft / Engine / Thrust |
| 機動条件 | ManeuverCase の fixed / unknowns / targets |
| 連立方程式・座標変換のモデル | dynamics.py |
| 収束条件や新しい求解法 | solver.py |
| 共通補間・共通求根 | utils（今回の機動特有の処理は入れていない） |

### 処理フロー

```mermaid
flowchart TD
 A[高度と速度の指定] --> B[大気・速度変換 provider]
 C[機体諸元・質量特性] --> F
 D[Excelの空力係数DB] --> E[列名設定と補間器の一度だけ構築]
 G[固定状態・未知数初期値・目標条件] --> F
 H[推力設定・作用点・配分] --> F
 B --> F[現在の飛行状態]
 E --> F
 F --> I[空力6分力または縦3分力]
 I --> J[推力と重力を加えて運動方程式を評価]
 J --> K[目標値との残差]
 K --> L{許容残差内か}
 L -- いいえ --> M[未知数を更新]
 M --> F
 L -- はい --> N[全推力を含む実加速度を再評価]
 N --> O[統一JSON・荷重プログラム向けデータ]
```

## 3. 単位と座標系

計算は無風・剛体・局所水平NED座標系（North/East/Down）・定常または瞬間準定常を仮定。
機体軸 B は x 前方、y 右方、z 下方。全て右手系。位置は同じ機体座標原点から m で与えます。
FS/BL/WLと機体XYZが一致するとは限らないので、既存の荷重プログラムと同じ座標に変換してから入力します。

- 空力・姿勢・舵角の公開APIは deg。
- 角速度は内部状態として p_rad_s, q_rad_s, r_rad_s（rad/s）を指定する。
  deg/sの場合は `numpy.deg2rad(value)` で換算。出力には両単位がある。
- 角加速度の目標は p_dot_rad_s2 等、または p_dot_deg_s2 等。
- 速度は m/s、長さ m、質量 kg、加速度 m/s²、力 N、モーメント Nm。
- I はCGまわりのテンソルで kg·m²。慣性乗積 Ixy=∫xy dm の定義の場合、行列の非対角は -Ixy。
- Mach と Re は無次元。g の既定値は 9.80665 m/s²。

## 4. 入力データの構成

### 4.1 機体諸元

```python
from src.maneuvers import Aircraft

ac = Aircraft(
    mass_kg=2200.0,
    cg_xyz_m=(0.0, 0.0, 0.0),
    inertia_kg_m2=[
        [9000.0, 0.0, -600.0],
        [0.0, 12000.0, 0.0],
        [-600.0, 0.0, 18000.0],
    ],
    S_ref_m2=16.0,
    b_ref_m=10.0,
    c_ref_m=1.6,
    aero_ref_xyz_m=(0.0, 0.0, 0.0),
)
```

| 引数 | 定義 |
|---|---|
| mass_kg | 全機質量（燃料、搭載部品等を含む） |
| cg_xyz_m | 重心の位置（構造荷重側と同じ機体座標） |
| inertia_kg_m2 | CGまわり、機体軸表示の慣性テンソル |
| S_ref_m2 | 使用する空力係数DBの基準面積 |
| b_ref_m | ロール・ヨーモーメント／p,r無次元化の基準翼幅 |
| c_ref_m | ピッチモーメント／q無次元化／Reの基準翼弦 |
| aero_ref_xyz_m | CFD空力モーメントの基準点。CGと異なってもよい |

左右対称の縦運動では Ixy、Iyz は0、空力基準点のy座標はCGと一致、推力の横力・ロール/ヨーモーメントが0である必要があります。I xz は非ゼロで問題ありません。
全機6DOFでは一般的な3×3慣性テンソルを使用します。

### 4.2 高度・速度

```python
from src.maneuvers import resolve_flight

flight = resolve_flight(1000.0, "Mach", 0.25)
# flight = resolve_flight(1000.0, "TAS", 75.0)
# flight = resolve_flight(1000.0, "CAS", 70.0)
# flight = resolve_flight(1000.0, "EAS", 70.0)
print(flight.Mach, flight.TAS_m_s, flight.CAS_m_s, flight.EAS_m_s)
print(flight.q_inf_Pa, flight.reynolds(ac.c_ref_m))
```

speed_kindはMach/TAS/CAS/EASのいずれかひとつ。高度[m]と速度[m/s]（Machのみ無次元）を与える。
Mach、TAS、CAS、EAS、温度、静圧、密度、音速、粘性係数、動圧、Reを計算。

既定の `StandardAtmosphere` は単体動作・テスト用の簡易標準大気です。
地衡高度0〜32 km、定重力、乾燥完全気体（比熱比1.4）を仮定し、CASはピトー総圧関係
（超音速では垂直衝撃波後の総圧）を使用します。計器誤差・位置誤差はモデル化していません。
指定する高度の定義が既存プロジェクトの大気モデルと異なる場合は変換が必要です。

### 4.3 既存utilsの大気計算・速度変換クラスを接続する

現在確認できたutilsに大気/速度変換クラス本体は含まれていなかったため、具体的なクラス名や関数名は仮定していません。
既存クラスを直接呼ぶのは、`atmosphere.py` または自分のアダプタだけにします。
例えば次のように、既存クラスから得た値を `FlightCondition` に詰めて返せばよいです。

```python
from src.maneuvers import FlightCondition, resolve_flight

class MyAtmosphereProvider:
    def __init__(self, existing_utils, convert_to_flight_condition):
        self.utils = existing_utils
        self.convert = convert_to_flight_condition

    def resolve(self, altitude_m, speed_kind, speed_value):
        # speed_kindは "MACH", "TAS", "CAS", "EAS" のいずれか
        # convert は実際のutilsのクラス関数に合わせて定義する。
        return self.convert(self.utils, altitude_m, speed_kind, speed_value)

# convert_to_flight_condition の返り値:
# FlightCondition(
#     altitude_m=h, Mach=M, TAS_m_s=V, CAS_m_s=CAS, EAS_m_s=EAS,
#     pressure_Pa=p, temperature_K=T, density_kg_m3=rho,
#     sound_speed_m_s=a, viscosity_Pa_s=mu, g_m_s2=g,
# )
#
# provider = MyAtmosphereProvider(your_utils_instance, your_convert_function)
# flight = resolve_flight(5000., "Mach", .3, provider=provider)
```

上記の既存クラス名などの部分は説明用の変数名であり、実際のutilsのAPIに合わせて実装してください。
大気クラスと速度変換クラスが別々なら、convert関数内でその2つを呼び出します。
`resolve_flight` は戻された高度と指定した速度種別の値が元の入力と一致するか検査します。
`FlightCondition` はMach×音速とTASの整合、有限値・正値を確認します。
動圧は q_inf=ρV²/2、Re=ρVc_ref/μ をこのモジュールで統一して算出します。
それ以外の機動ソルバー・空力DB処理を書き換える必要はありません。
大気モデルが既に別プログラムで得られているなら `FlightCondition` を直接生成して渡すことも可能です。

## 5. 空力係数DB

### 5.1 Excelファイルの基本形式

.xlsx/.xlsm（既存ExcelInterpolatorの仕様）。1シートに連続した数値テーブルを置くこと。
ヘッダーをA1以外にする場合は AeroConfig.start_cell（例 D5）を指定。
ヘッダーは文字列、空の列や行を途中に入れない。一意の入力組合せを各行に置く。
数式列はExcelで計算・保存したキャッシュ値が必要です。

| Mach | ALPHA_deg | BETA_deg | ELEV_deg | AIL_deg | RUD_deg | CNB | CAB | CmB | CYB | ClB | CnB | CLS | CDS | CmS | CYS | ClS | CnS |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| … | … | … | … | … | … | … | … | … | … | … | … | … | … | … | … | … | … |

必要な列だけあればよい。縦3自由度では CNB/CAB/CmB または CLS/CDS/CmS だけを補間する。

### 5.2 列名の設定は1箇所

```python
from src.maneuvers import AeroConfig, AeroTable

config = AeroConfig(
    path="my_aero.xlsx",
    sheet="Clean",
    axis="body",
    inputs={
        "alpha_deg": "ALPHA_deg",
        "beta_deg": "BETA_deg",
        "Mach": "Mach",
        "elevator_deg": "ELEVATOR_deg",
        "aileron_deg": "AILERON_deg",
        "rudder_deg": "RUDDER_deg",
        # "flap_deg": "FLAP_deg",
        # "Re": "Reynolds",
    },
    outputs={},  # デフォルトでは "CNB", "CAB", ... と同名
    method="regular_grid",
    rate_mode="derivatives",
    derivatives={
        "CmB": {"q": -8.0},
        "ClB": {"p": -0.4},
        "CnB": {"r": -0.3},
    },
)

aero = AeroTable(config, motion_mode="full_6dof")
```

左側がプログラム内の変数名、右側が実際のExcelの列名です。
機体によって舵面が異なる場合、例えば `"elevon_left_deg": "ELV_L"` のように
新しいキーを追加するだけでよい。追加したキーは機動条件のfixedまたはunknownsに必ず指定します。
変数名は予約語（alpha_deg、theta_deg、Mach、p_rad_s、T_N 等）と重複させないでください。

係数列名が異なる場合もここで指定できます。

```python
outputs = {"CNB": "CN_body", "CAB": "CA_body", "CmB": "CM_body"}
```

縦3自由度なら横・方向の係数列が無くても可。舵角列も縦運動には必要なものだけmappingする。
ただし元のExcelに横舵角のスイープがあり、入力列から単に外すと入力組合せが重複します。
その場合、横舵角0など所定条件の縦用シートを作るか、横舵角列もmappingして0をfixedで指定してください。
横・方向の係数そのものは使用しません。

### 5.3 Machがスイープされていないとき

| ExcelのMach列 | 動作 |
|---|---|
| なし | Mach軸を補間から除外、空力係数はすべてのMachで同じと仮定 |
| 全行空欄 | 同上 |
| 全行0.3など1水準 | 同上 |
| 0.2、0.3、0.4などの複数水準 | Machも含めて補間 |
| 一部のみ空欄/非数値 | 入力エラー |

既定で `independent_axes=("Mach",)` としているため上記が自動判定されます。
Mach列が一定でも実際のTAS・密度・動圧・Re・無次元レートは飛行条件に応じて計算します。
「Machに依存しない」は空力係数DBのみの近似であり、実機の空力が全Machで同一である保証ではありません。

他の1水準列（例：舵角0°だけ）については、原則としてその座標だけが有効です。
Machのように全域一定とみなしてよい根拠がある場合にのみ `independent_axes=("Mach", "Re", ...)` を指定。
縦モードでBETA_deg列が無い場合は β=0 として使用。全機モードでは既定でBETA_deg列を要求します。
β非依存のモデルなどを意図するなら明示的にmappingから除く／independent_axesを指定してください。

### 5.4 補間方式

| method | 使用条件 |
|---|---|
| regular_grid | 全組み合わせが揃った矩形格子。既定・推奨 |
| linear_nd | 散在点、2次元以上。1次元なら線形格子へ変更 |
| rbf | 散在点・滑らかな近似（実データの分布と妥当性を要確認） |
| nearest_nd | 最近傍。トリム求解には不連続なので通常非推奨 |
| pchip | 1次元専用 |

補間器はAeroTable作成時に一度構築し、反復計算中に再生成しません。
既存ExcelInterpolatorを使用。各入力の範囲外はエラー。strict_hull=True（既定）は
散在点法の凸包外も禁止します。デフォルトで外挿をしない方針です。
ユーザーのデータに欠損・重複・格子不足・次元不足があれば明示的に修正してください。
今回のAeroTableは必要入力・必要出力に欠損を認めない仕様です。
全入力軸が一定のDBは1行であれば定数モデルとして使えます。

### 5.5 空力係数の符号（今回の入力規約）

| 機体軸 | 安定軸 | 正方向 |
|---|---|---|
| CNB | CLS | 上方（-z） |
| CAB | CDS | 後方（-x） |
| CYB | CYS | 右方（+y） |
| ClB | ClS | 右主翼下げ（+x軸まわり） |
| CmB | CmS | 機首上げ（+y軸まわり） |
| CnB | CnS | 機首右向き（+z軸まわり） |

Digital DATCOM等で同じ記号が異なる意味（CNBが横滑り微係数等）を指す場合がある。
またCFDの座標軸・符号がこの規約と異なる場合、あらかじめ変換してからDBに格納してください。

`axis="body"` または `axis="stability"` で読み込む係数系を選ぶ。
両方の6係数を1つのDBに持っていても、計算時には指定した一方を読み取り、他方は座標変換で出力する。
この版は両方の実測列を自動比較する機能は持たない。

安定軸は「現在の迎角に応じて機体y軸まわりに回す」定義。
R_BS = [[cosα,0,-sinα],[0,1,0],[sinα,0,cosα]]。
F_B=R_BS F_S、M_B=R_BS M_S。同じ基準点、基準面積・基準長を使用する。
したがって CNB=CLS cosα+CDS sinα、CAB=CDS cosα-CLS sinα。
ClB=ClS cosα-CnS sinα、CnB=ClS sinα+CnS cosα。
横滑り角が非ゼロでも、この変換は安定軸であって風軸ではありません。
風軸のCL/CDを入力している場合は、横滑り角も含む風軸→安定軸変換が別途必要です。

### 5.6 固定の動安定微係数を使用

```python
config.rate_mode = "derivatives"
config.derivatives = {
    "CNB": {"q": 4.0},
    "CmB": {"q": -8.0},
    "ClB": {"p": -.4, "r": .05},
    "CYB": {"p": -.02, "r": .1},
    "CnB": {"r": -.3, "p": -.02},
}
```

完全な6×3の微係数を設定できる。未指定成分は0と仮定します（必要な微係数が無い場合は要確認）。
係数ごとに C=C_static+C_p*p_hat+C_q*q_hat+C_r*r_hat を計算します。
p_hat=p b_ref/(2V)、q_hat=q c_ref/(2V)、r_hat=r b_ref/(2V)。
微係数はこの無次元レートに関するもの（per rad/sやper deg/sの係数ではない）。
`rate_axes="body"` は機体軸レート、`"stability"` は安定軸レート R_BS.T @ omega_B を使用。
微係数の係数軸は `axis` と対応する名称（bodyならCmB、stabilityならCmSなど）で設定。
静的DBはp=q=r=0の基準を表すものとし、レート列をmappingしない。

### 5.7 レートごとの全空力係数DBを使用

Excelに実際のレートや無次元レートの列がある場合、例えば：

```python
config = AeroConfig(
    "my_rate_table.xlsx", sheet="Aero", axis="body", rate_mode="table",
    inputs={
        "alpha_deg":"ALPHA_deg", "beta_deg":"BETA_deg", "Mach":"Mach",
        "elevator_deg":"ELEV_deg", "aileron_deg":"AIL_deg", "rudder_deg":"RUD_deg",
        "p_hat":"P_HAT", "q_hat":"Q_HAT", "r_hat":"R_HAT",
    },
)
```

入力キーは p_hat/q_hat/r_hat または p_rad_s/q_rad_s/r_rad_s、p_deg_s/q_deg_s/r_deg_s から
各独立レートにつき1種類選択。DBの単位に合わせる（全機6DOFならp,q,rの3つ、縦モードならqが必要）。
tableモードではderivativesを空にする。全空力係数にレート寄与が含まれるため、二重加算しません。
無次元レートやS軸レートの範囲は状態に依存するので、未知数の上下限を保守的に指定します。

## 6. 運動モード

```python
aero = AeroTable(config, "longitudinal")  # 縦3自由度
# aero = AeroTable(config, "full_6dof")  # 全機6自由度
```

| 事項 | longitudinal | full_6dof |
|---|---|---|
| 縦/横の空力係数 | 縦の3係数のみ | 6係数 |
| 並進加速度 | x,z | x,y,z |
| 角速度・角加速度 | q、q_dot | p,q,r、p_dot,q_dot,r_dot |
| beta、phi、p、r | 0に固定 | 指定または未知数 |
| 用途 | 水平飛行、上昇降下、対称引き起こし | 旋回、ロール、ヨー、左右非対称、複合機動 |

縦モードは「機体・質量・推力・機動の左右対称性」をユーザーが仮定する縮約モデルです。
全機6DOFで同じ対称飛行を計算することもできます。
対称形状でも旋回や片発停止などは6DOFへ切り替える。
横舵面もmappingしている場合、縦モードで横・方向効果を無視してよいことをユーザーが確認し、
通常は横舵角を0固定します。プログラムは任意の舵角名から対称性を自動判別しません。

## 7. 推力の扱い

```python
from src.maneuvers import Engine, Thrust

thrust = Thrust(
    engines=[
        Engine("L", xyz_m=(0.,-2.,0.), direction_B=(1.,0.,0.), fraction=.5),
        Engine("R", xyz_m=(0., 2.,0.), direction_B=(1.,0.,0.), fraction=.5),
    ],
    magnitude_mode="required",  # required / fixed
    in_trim="force_and_moment",  # force_and_moment / force_only / exclude
)
```

xyz_mは作用点、direction_Bは機体軸の単位ベクトル、fractionは総推力T_Nの配分。
各エンジンの推力は T_i=fraction_i*T_N、fractionの合計1。逆向き推力はdirection_Bで指定し
T_N自体は非負。必要なら反トルク等を `couple_per_N_m=(Mx/T,My/T,Mz/T)`（Nm/N）として入力。
推力起因モーメントは Σ[(r_i-r_CG)×F_i+M_couple_i]。
複数エンジンに対応するが、エンジンごとの独立未知推力は本版の対象外。配分は指定値とする。
エンジン無し／0推力は、便宜上CGに単位方向のEngineを1基設定して固定T_N=0とする。

| magnitude_mode | in_trim | 説明 |
|---|---|---|
| required | force_and_moment | T_Nを未知数、全推力・全モーメントを使用 |
| fixed | force_and_moment | T_Nを固定、全推力・全モーメントを使用 |
| required | force_only | T_Nを未知数、推力の力のみを残差に含める |
| fixed | force_only | T_Nを固定、推力の力のみを残差に含める |
| required | exclude | トリムから推力を外す。後処理として必要推力を求める |
| fixed | exclude | T_Nを固定するがトリムから推力とモーメントを外す |

required+exclude の場合は T_N をfixed/unknownsに書かない。
`postprocess_V_dot_m_s2=0.0`（既定）など、後処理で満足させたい速度方向加速度を指定。
無推力で解いた状態のa、b、姿勢などを保持し、速度方向に投影した合推力から

T_N = m*(V_dot_target - V_dot_no_thrust) / (v_hat・F_T_per_N)

を算出する（T_Nが負、推力有効成分がゼロ以下の場合は失敗）。これは全自由度の再トリムではない。

全パターンで結果は `result.trim` と `result.physical` の2種類を計算します。
trimは指定した省略モデルでの解、physicalはその状態に実際の全推力とモーメントを戻した結果。
力/モーメント省略時は、physicalの機動条件残差がゼロとは限りません。
荷重用は原則としてphysicalを使用し、目的の機動の条件を満たすか残差を確認します。
推力利用可能上限をエンジン性能から求める機能は無いので、必要ならUnknown.upper等で入力する。

## 8. 機動条件の設定（最も重要）

指定する物理量は、以下3種類に分けます。

| 種類 | 型 | 意味 |
|---|---|---|
| fixed | dict[str,float] | 既知の状態値 |
| unknowns | dict[str,Unknown または float] | 方程式を解いて求める状態。floatは初期値 |
| targets | dict[str,Target または float] | 得られる出力が満たすべき拘束条件。floatは目標値 |

例えば unknowns={"alpha_deg":3.0} は「初期推定3°で迎角を解く」意味。
targets={"n_z":2.0} は「計算で得られる荷重倍数が2になるように解く」意味。
加速度、荷重倍数、角加速度、飛行経路角はfixedではなくtargetsで指定する（運動方程式から派生するため）。
未知数n個に対して互いに独立な目標条件n本を指定。
fixedとunknownsで同じキーを指定しないこと。未知数を指定しないスナップショットも可能。
スナップショットにtargetsを指定した場合は、その目標値を満たすかだけ検査します。

### 8.1 状態変数として指定可能なもの

| キー | 単位・物理量 | 補足 |
|---|---|---|
| alpha_deg | 迎角 deg | 固定/未知 |
| beta_deg | 横滑り角 deg | 縦では0 |
| phi_deg | ロール姿勢角 deg | 縦では0 |
| theta_deg | ピッチ姿勢角 deg | 固定/未知 |
| psi_deg | ヨー姿勢角 deg | 既定0、無風・均一大気では方位任意 |
| p_rad_s | ロール角速度 rad/s | 縦では0 |
| q_rad_s | ピッチ角速度 rad/s | 固定/未知 |
| r_rad_s | ヨー角速度 rad/s | 縦では0 |
| 任意の制御変数名 | AeroConfigで指定した単位（舵角はdeg推奨） | fixed/unknownsで指定 |
| T_N | 各エンジン推力スカラーの合計 N | fixed/requiredによる |

phiとpは別、thetaとqは別、psiとrも別。
角速度p,q,rは機体軸表示で、オイラー角の時間変化率とは一般に同一ではありません。
psiは通常飛行状態のみでは決まらないので、未知数にしても独立条件が無い場合は失敗します。
速度・高度は機動ケースとは独立したFlightConditionとして与え、今回の未知数とはしない。

### 8.2 代表的な目標条件として指定可能なもの

| キー | 意味 |
|---|---|
| gamma_deg | 地面に対する飛行経路角、上昇を正 |
| V_dot_m_s2 | 速度の大きさの時間変化率 |
| alpha_dot_deg_s | 迎角の時間微分 |
| beta_dot_deg_s | 横滑り角の時間微分 |
| u_dot_m_s2, v_dot_m_s2, w_dot_m_s2 | 機体軸速度成分の微分 |
| a_x_m_s2, a_y_m_s2, a_z_m_s2 | CGの実加速度を機体軸表示 |
| n_x, n_y, n_z | 荷重倍数（n_zは機体上向き正） |
| p_dot_rad_s2, q_dot_rad_s2, r_dot_rad_s2 | 機体軸角加速度 |
| p_dot_deg_s2, q_dot_deg_s2, r_dot_deg_s2 | 同上 deg/s² |
| phi_dot_deg_s, theta_dot_deg_s, psi_dot_deg_s | オイラー角時間微分 |
| 上記8.1の変数名 | 状態自体を目標として拘束する（独立性に注意） |

他のスカラー出力も原理上targetsのキーに使用できます。
例えば `Unknown(3., -5., 15.)` で初期値と制限を設定、`Target(0., scale=10.)` で
残差を10で割って無次元化します。標準のTarget.scaleは1。単位・値の大きさに応じて設定します。
制限は物理的な舵面上限、空力データの範囲、推力上限などを設定。

### 8.3 実行例：水平定常飛行（縦3自由度、必要推力）

```python
from src.maneuvers import ManeuverSolver, ManeuverCase, Unknown

solver = ManeuverSolver(ac, aero, thrust, flight)
case = ManeuverCase(
    name="Level_flight",
    fixed={"q_rad_s": 0.},
    unknowns={
        "alpha_deg": Unknown(3., -8., 15.),
        "theta_deg": 3.,
        "elevator_deg": Unknown(-1., -15., 15.),
        "T_N": Unknown(2000., 0., 20000.),
    },
    targets={
        "gamma_deg": 0.,
        "V_dot_m_s2": 0.,
        "alpha_dot_deg_s": 0.,
        "q_dot_rad_s2": 0.,
    },
)
result = solver.solve(case)
print(result.physical["alpha_deg"])
print(result.physical["T_N"])
result.save_json("level.json")
```

上の例はaeroが縦3自由度、舵角キーがelevator_deg、推力がrequiredの場合です。
水平飛行であっても迎角が非ゼロなら機体z軸方向の比力によるn_zは厳密に1とは限らない。
水平・速度一定・経路角一定を直接拘束することで、CGの実加速度が0となる状態を求める。

### 8.4 対称2G引き起こし（準定常の瞬間）

```python
case = ManeuverCase(
    "pull_up_2G", fixed={},
    unknowns={"alpha_deg":8., "theta_deg":8., "elevator_deg":-3.,
              "q_rad_s":.15, "T_N":Unknown(2000.,0.,20000.)},
    targets={"gamma_deg":0., "V_dot_m_s2":0., "alpha_dot_deg_s":0.,
             "n_z":2., "q_dot_rad_s2":0.},
)
result = solver.solve(case)
```

速度一定、水平方向の飛行経路を通過する瞬間、迎角一定・ピッチ角加速度0の条件例。
qは0ではなく、必要なピッチレートが運動方程式から求まる。
n_zはCGの機体z方向の比力であり、経路法線方向のGを指定したい場合は別途その量へ変換する。

### 8.5 定常協調旋回（全6DOF、30°バンク）

```python
case = ManeuverCase(
    "Coordinated_turn", fixed={"beta_deg":0., "phi_deg":30.},
    unknowns={"alpha_deg":4., "theta_deg":3.5, "elevator_deg":-1.,
              "aileron_deg":0., "rudder_deg":0., "p_rad_s":-.003,
              "q_rad_s":.04, "r_rad_s":.07, "T_N":Unknown(2000.,0.,20000.)},
    targets={"gamma_deg":0., "V_dot_m_s2":0., "alpha_dot_deg_s":0.,
             "beta_dot_deg_s":0., "phi_dot_deg_s":0., "theta_dot_deg_s":0.,
             "p_dot_rad_s2":0., "q_dot_rad_s2":0., "r_dot_rad_s2":0.}
)
```

全6DOF用DBとエルロン・ラダーのmappingを使用する。
指定したphiではなくn_zを指定したい場合、phi_degをunknownsに移し、n_z目標を追加する。
独立な拘束条件9本と未知数9個の例。回転レートp,q,rを全て未知数にするため、旋回時の連成を保持。

### 8.6 ロール、ラダーキック、固定推力

指定ロールレートでの必要舵角、逆に固定舵角に対するロールレート、どちらも可能。
例：現在の状態を固定し、エルロン5°を指定、p_dot=0を満足するpを1未知数として解く。

```python
# full_6dof、fixed thrust のsolverを使用
case = ManeuverCase(
    "Roll_rate",
    fixed={"alpha_deg":4., "beta_deg":0., "phi_deg":0., "theta_deg":4.,
           "q_rad_s":0., "r_rad_s":0., "elevator_deg":-1.,
           "aileron_deg":5., "rudder_deg":0., "T_N":2000.},
    unknowns={"p_rad_s":1.},
    targets={"p_dot_rad_s2":0.},
)
```

この例は「指定状態でロール角加速度だけが0」の局所計算であり、
その他全ての加速度がゼロの定常飛行を要求するものではない。
ロール切り返しは切り返し前のpと切り返した舵角をfixedに入れ、targets無しで各角加速度を計算。
ラダーキックでは指定時点のbeta、r、舵角等をfixedに入れて角加速度を計算する。
最大横滑り角などはMIL-SPEC等の指定値または別解析の値として与える。
時間履歴、実際の最大横滑り角、切り返し所要時間、オーバーシュートの発生を今回の準定常モデルで予測しない。

固定推力で水平飛行の姿勢・迎角・舵角を解く例は8.3のT_Nをfixedに移し、
例えばV_dot目標を除く（解いた状態の速度加速度が結果として求まる）。
速度一定・経路・G・固定推力・舵角等を全て任意に指定できるわけではない。
数式本数を合わせても独立条件でなければ一意に求まらない。

## 9. 内部計算式

### 9.1 空気力・空力モーメント

機体軸の空力係数に統一したあと、

```text
F_A,B = q_inf S_ref [-CAB, CYB, -CNB]^T
M_A,ref,B = q_inf S_ref [b_ref ClB, c_ref CmB, b_ref CnB]^T

M_A,CG,B = M_A,ref,B + (r_ref - r_CG) × F_A,B
```

### 9.2 重力、速度、実加速度

```text
V_B = V [cos(alpha)cos(beta), sin(beta), sin(alpha)cos(beta)]^T
omega_B = [p, q, r]^T

g_B = g [-sin(theta), sin(phi)cos(theta), cos(phi)cos(theta)]^T

a_CG,B = (F_A,B + F_T,B)/m + g_B
V_dot_B = a_CG,B - omega_B × V_B

n_B = (a_CG,B - g_B)/g0
n_x = n_Bx, n_y = n_By, n_z = -n_Bz
```

ここで a_CG は慣性空間のCG実加速度をB軸表示したものであり、V_dot_B=[u_dot,v_dot,w_dot]とは異なる。
速度の大きさの時間変化率は (V_B・V_dot_B)/V。
alpha_dot=(u*w_dot-w*u_dot)/(u²+w²)、
beta_dot=(v_dot - V_dot*sin(beta))/(V*cos(beta))。出力は deg/s。
gamma_degは B→NED に変換した速度ベクトルから算出。オイラー角の微分も出力する。
thetaまたはbetaが±90°の特異点近傍は対象外。

### 9.3 角加速度

```text
I_CG omega_dot_B = M_A,CG,B + M_T,CG,B - omega_B × (I_CG omega_B)
```

縦のときはx/z方向の並進、y軸まわりの回転に縮約し、
beta=phi=p=r=0、かつ横・方向の力とモーメントを0と仮定。
同じ共通ベクトル式で評価し、未知数には横・方向を含めない。

### 9.4 数値解法

- 既存の `EquationSolver`（SciPy root）をまず使用する。
- autoモードで求根失敗の場合は有界 `scipy.optimize.least_squares` へフォールバック。
- solver_method="root" または "bounded" でどちらかに固定可能。
- 初期点、探索境界、空力DB範囲、必要な係数の有限性、目標値と未知数の数を検査する。
- 目標との差をTarget.scaleで割り、全成分の絶対値の最大を収束判定に使う。
- 近傍の数値ヤコビアンの局所ランクを検査。特異な解は失敗扱い（有限差分検査であり大域的一意性を保証しない）。
- 終了しただけでは成功にしない。目標残差最大値がresidual_tol（既定1e-7）以内であること。
- DBの凸包外、目標の矛盾、過不足、初期値依存、舵角・推力上限未達は解が得られない原因となる。
- DBの不正や入力ミスはValueError/AeroDomainError、解が得られない数値上の問題はTrimError。
  複数の解が存在する場合があるため、初期値を変えた確認が有用。非物理的な解を自動的に選ばない保証はない。

## 10. 結果の形式と既存荷重計算への引渡し

```python
result = solver.solve(case)
print(result.converged)
print(result.solver_method)
print(result.target_residuals)
print(result.physical_target_residuals)
print(result.warnings)
result.save_json("maneuver_result.json")
```

`result.physical` の主なキー：

| 分類 | キー |
|---|---|
| 飛行条件 | altitude_m, Mach, TAS_m_s, CAS_m_s, EAS_m_s |
| 大気特性 | pressure_Pa, temperature_K, density_kg_m3, sound_speed_m_s, viscosity_Pa_s, g_m_s2, q_inf_Pa, Re |
| 状態 | alpha_deg, beta_deg, 各舵角キー, phi_deg, theta_deg, psi_deg, T_N |
| 空力係数 | CNB,CAB,CmB,CYB,ClB,CnB,CLS,CDS,CmS,CYS,ClS,CnS |
| 速度 | velocity_B_m_s, velocity_NED_m_s, u_m_s,v_m_s,w_m_s |
| 速度変化 | velocity_dot_B_m_s2, u_dot_m_s2,v_dot_m_s2,w_dot_m_s2,V_dot_m_s2 |
| CG実加速度 | a_cg_B_m_s2, a_x_m_s2,a_y_m_s2,a_z_m_s2 |
| 比力・荷重倍数 | n_B, n_x,n_y,n_z |
| 重力加速度 | g_B_m_s2, g_x_m_s2,g_y_m_s2,g_z_m_s2 |
| 角速度 | omega_B_rad_s, p_rad_s,q_rad_s,r_rad_s,p_deg_s,q_deg_s,r_deg_s |
| 角加速度 | omega_dot_B_rad_s2,p_dot_rad_s2,q_dot_rad_s2,r_dot_rad_s2, 各deg/s² |
| 飛行経路・姿勢変化 | gamma_deg,alpha_dot_deg_s,beta_dot_deg_s,phi_dot_deg_s,theta_dot_deg_s,psi_dot_deg_s |
| 空気力・モーメント | aero_force_B_N,aero_moment_ref_B_Nm,aero_moment_CG_B_Nm |
| 推力・重力 | thrust_force_B_N,thrust_moment_CG_B_Nm,gravity_force_B_N |
| 全外力・全モーメント | total_force_B_N,total_moment_CG_B_Nm |

縦3自由度でも同じ形式で出力する（横・方向成分は0）。
`result.trim` はトリム時の省略モデルの同じキー、`result.physical` は全推力を復元した値。
`result.target_residuals` は目標値との差（元の単位）、`scaled_residual_max` は最大正規化残差。

### 10.1 慣性荷重・重力荷重

```python
d = result.loads_input
# 既存の荷重プログラムのsrc/loadsが同じプロジェクトに存在する場合のみ利用
from src.loads import RigidBodyState
state = RigidBodyState(
    cg_xyz=d["cg_xyz"], a_cg=d["a_cg"],
    omega=d["omega"], omega_dot=d["omega_dot"]
)
g_B = d["g_B"]
```

d["a_cg"] は実加速度（重力を除いた比力ではない）。
既存の慣性荷重プログラムの定義と対応している（各位置の剛体加速度と逆符号の慣性力）。
重力は別荷重源 g_B として与える。
d["n_B"] は機体z下向き正の比力ベクトル/G0であり、便宜的なn_zは上向き正。
慣性荷重と重力荷重を個別に計算するなら、比力を使った合算荷重を重複入力しない。

### 10.2 空力荷重

d["Mach"], d["q_inf_Pa"], d["alpha_deg"], d["beta_deg"], d["controls"], d["omega"] を使用。
荷重プログラムv4のflight.jsonの `conditions` は実際のstrip DBの列名と揃えます。
`q_inf_pa`（小文字pa）には d["q_inf_Pa"] を、角速度には omega_rad_s を渡せます。
`conditions` にMachやレートを含めるかは、strip DBがどの状態軸を持つかによります。
静的strip DBしかない場合に全機レート補正だけで荷重分布を厳密再現できるとは限りません。

### 10.3 推力荷重

d["engines"] は各エンジンを1行として保持：
name、xyz_m、direction_B、thrust_N、force_B_N、applied_couple_B_Nm。
既存のthrust.csvの engine_id、x/y/z_m、ex/ey/ez、thrust_N、Mx/My/Mz_Nmへ対応。
component_id（例えば翼や胴体）、等価取付点、荷重伝達経路は別途荷重モデル側で定義する。
CFDに推力の寄与を含む場合は二重加算を避ける。

### 10.4 荷重と機動の整合性

後段の全機合力・モーメント（外力＋慣性力）をチェックしてください。
トリム計算の全機質量、重心、慣性テンソルと、構造荷重プログラムの質量分布から得る
全機質量特性が一致している必要があります。全機空力DBとCFD strip DBの分力定義・基準も揃えてください。
今回のプログラムは圧力/せん断応力、strip DB、MASTを作るプログラムではありません。

## 11. 検証と制限

Python 3.13.5で28件の回帰試験を実行し全件成功。実行ログは tests/test_report.txt。テストは標準大気の速度丸め戻し、Mach列無し/1水準/スイープ、
列名指定、必要列のみ、機体軸/安定軸変換、レート補正/レートDB、縦/全6DOF、
水平飛行、2G、協調旋回、ロール単一未知数、切り返しスナップショット、非対称推力、
6種類の推力考慮組み合わせ、目標条件の矛盾や特異性、既存荷重向けJSONを含みます。
実機のCFDデータ・大気utilsクラスは提供されていないため、実データとの照合は未実施。
MIL-SPECにある機動パラメータを自動で生成する規格適用モジュールではありません。
MIL-SPECの適用条件、機体区分、速度、荷重倍数、舵角制限等は、設計に適用される要件から指定してください。

## 12. 参照資料・採用箇所

本プロジェクト添付資料から、以下を主に参照した。実装は本文の考え方に沿った独自の汎用コードであり、
文献の簡略式や規格の機動ケースをそのまま転記したものではない。

| 資料 | 参照箇所 | 目的 |
|---|---|---|
| Wright & Cooper, Introduction to Aircraft Aeroelasticity and Loads（2nd ed.; project_sources/20-IntroAircraftAeroelasticityLoads.pdf） | Chapter 12、§13.5.2–13.6、Chapter 23 §23.2 | 定常/機動の荷重条件、一般剛体運動方程式、空力・推力・重力、ピッチ・ロール・ヨー |
| Etkin & Reid, Dynamics of Flight（project_sources/18-dynamics_of_flight_by_etkins.pdf） | Chapter 4（General Equations of Unsteady Motion）、Choice of Body Axes（pp.101–103付近） | 機体軸の6自由度式、慣性テンソル、機体軸/安定軸の定義 |
| Digital DATCOM User's Manual（project_sources/24-Digital_Datcom_Users_Manual_1.4.pdf） | §6.1.3、§6.1.4 | 静的縦・横方向係数、動安定微係数と軸の取り扱い。本コードの符号・名称は上記の独自規約 |
| MIL-A-8861B（添付） | §3.2.1、§3.3.1、§3.3.3 | 対称引き起こし、ロール、横滑り/ヨー機動条件の考え方。規格の自動認定計算はしない |
| NASA, Force Balance Coordinates | https://www.nasa.gov/aeronautics/aeronautics-stem/bga/force-balance/ | 空力の座標系間変換の考え方 |
| U.S. Standard Atmosphere, 1976（NASA-TM-X-74335） | https://ntrs.nasa.gov/citations/19770009539, Part 1–2 | 簡易大気モデルの層構造・物理定数 |
| NASA NTRS, airspeed relation | https://ntrs.nasa.gov/api/citations/19740005969/downloads/19740005969.pdf, p.10（PDF） | CASと衝撃圧の関係 |
| SciPy least_squares公式資料 | https://docs.scipy.org/doc/scipy/reference/generated/scipy.optimize.least_squares.html | 既存ソルバーに対する上下限付きの補助求解 |

以上。
