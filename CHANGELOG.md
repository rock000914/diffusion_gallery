# CHANGELOG

PNG/画像メタデータビューア (PySide6版) — 更新履歴

---

## [v2.43.51] 2026-12-09  （FIX_PROMPT_V41）

**ライン波紋Q残件の根本修正／重複画像を検出・LoRA使用率分析の改修／設定とツールの分離＋設定ダイアログ6タブ再編／サムネイルキャッシュWebP化／メニュー・ツールバー再編**

- **#0 ライン波紋Qの残件**: 全スイート内でのみ ratio=0.079/silent=1.127 になる原因は、遅いGL環境でフレーム時間Governorがテスト途中に降格（Lv2=内部0.75倍）し、基準フレームとの再サンプリング差が「残像」に見えていたこと（予算フックで再現: silent=1.125/ratio=0.0780/level=2、数値が報告値と一致）。テスト側で `set_quality_mode("high")` 固定によりLv0描画を決定的化（エフェクト挙動・0.30秒リリース設計は不変）。同一環境の全スイート連続実行で ratio=0.0018 を4回連続確認。
- **#1 重複画像を検出**: 類似候補をハミングしきい値バンディング（pigeonhole、帯域境界またぎでも必ず比較）＋union-find連結成分（連鎖も1グループ）へ変更。保持既定は最大ファイルサイズ（同点時は高解像度→名前順）で、先頭に表示。avg_hashをメタキャッシュへ保存（サイズ＋mtime_nsで同一性判定、再実行時は再計算なし）。しきい値は実行前にUI調整可能（0〜15、初期5、新キー `dup_similarity_threshold`。類似画像を探すと同じ設定・初期値に統一）。結果キャッシュはフォルダ＋枚数＋サイズ/mtime合計の指紋で判定し同枚数差し替えでも旧結果を出さない。
- **#2 LoRA使用率分析**: パス単位管理に変更し別サブフォルダの同名LoRAを両方表示（サブフォルダ名で区別）。マッチング安全化（完全一致優先・部分一致は最長一致かつ両方4文字以上・曖昧時は付けず未照合として一覧化）。集計範囲を「キャッシュ済み画像N枚」と明示し、削除時に未走査画像への警告を追加。メタデータに重みがあれば平均重み列を表示（A1111 `<lora:name:w>` とComfy `strength_model` を解析、無い形式は「—」）。不在LoRAを別タブに一覧表示（参照回数・最終使用日つき）。サイズ列とチェック済み合計サイズ表示を追加。.previewが無いLoRAは最新使用画像をサムネイルに代替。
- **#3 設定とツールの分離**: パネル幅（左右スピンボックス）・ロゴ/タグ連動・サムネキャッシュ保存先と使用量を環境設定ダイアログへ移設（独立ダイアログとツール項目は廃止。保存キーは従来どおり `pane_left`/`pane_right`/`thumb_cache_dir`）。設定側のキャッシュクリアボタンを廃止し削除操作をツール側に一本化。名称を「サムネイルを圧縮生成」「サムネイルキャッシュを減らす（古い順に削除）」「サムネイルキャッシュを全部削除」へ統一。環境設定ダイアログを **一般／エフェクト／🎵 音楽・音声／LoRA／ロゴ／キャッシュ** の6タブへ再編（設定キー・保存形式は不変）。
- **#4 サムネイルキャッシュWebP化**: 保存形式をWebP（quality=80、method=4、アルファ保持）へ変更。`.fmt_version` を3へ上げ旧.rawは自動一掃。整理・情報・クリアの対象拡張子に `.webp` を含めた。WebPが使えない環境では従来の.rawへフォールバックし読み書き両対応。実測（1,200件・170px）: 総容量 78.0MB→4.13MB（平均 65,035B→3,441B、約1/19）、主に共通オーバーヘッドのため thumb_disk 平均は raw 7.0ms→webp 7.2ms と同程度（WebP復号自体は0.15ms実測）。
- **#5 メニューバー再編**: 環境設定をファイルメニュー末尾（終了の上）へ移動し設定メニューを廃止。表示はサブフォルダ/ツールバー/パネル切替のみに絞り、全選択は新設「編集」へ、類似画像検索はツールへ移動。ショートカットは不変。
- **#6 ツールバー再編**: 目的別グループに整理（場所＝アドレスバー先頭伸縮／検索・絞り込み＝検索・詳細・AND・モデル系統・レーティング・並び替え（ツールバー表示を追加しメニューと同期）／表示＝レイアウト／パネル＝ログボタン右端固定）。1行目=場所＋検索・絞り込み、2行目=表示の2行構成とし、狭幅時はグループ単位で折り返し（3行化）。レイアウト切替の表示名のみ変更（A右パネル／Bプレビュー左／Cプレビュー右／Dプレビュー上／Eグリッド全画面、ID・動作・ツールチップは不変、プルダウン幅を拡大）。
- **テスト**: 新規 `tests/test_v41.py` 11件（WebP往復・フォールバック、バンディング性質・境界/連鎖・保持選択・ハッシュキャッシュ・指紋、LoRA安全マッチング・重み・未照合、メニュー/ツールバー/6タブ・移設設定の保存）。実行環境: Windows 11 Pro / Python 3.10.6 / PySide6 6.11.0。offscreen: run=419 fail=0 err=0 skip=4、windows（実GL、kick_sync除く）: run=417 で完全合格を2回連続確認（#0のratio=0.0018は4回連続で不変）、終了コード0。kick_sync 2件はVOL27全曲解析のため別実行で両方OK（76515フレームでv2.43.45とのscale差分>0.02は0件）。なお `test_async_suppression` 等のタイミング系テストは高負荷時に不安定化することがあるが、単独・再実行では合格し、v2.43.49ベースラインでも同じフレークを確認済み（本変更起因ではない）。

## [v2.43.50] 2026-12-09  （FIX_PROMPT_V38 第5部）

**エフェクトのカテゴリー分け（同種同時表示なし）／カテゴリー見出し付きUI／全体の強さスライダー**

- **R カテゴリー分け**: 全39種を10カテゴリー（拡大・パルス／歪み・変形／色・干渉／発光・輪郭／波形・リング／光線／粒子／残像・時間／空間・分割／雰囲気）に分類し、`hmv/contracts.py` の単一定義（`EFFECT_CATEGORIES`）からローテーション・DJモード・設定UI・FXプルダウンがすべて参照。ローテーション（通常3〜5種）とDJモード（ピーク時の5〜7種含む）の選択は「同じカテゴリー最大1種」を厳守（カテゴリー数が表示数より少ない場合は1種ずつでよい）。常時オーラ表示時はそのカテゴリー枠を占有する。長時間実行テストで655回（通常）＋428回（DJ）の選択に同カテゴリー同時表示0件を確認。
- **S カテゴリー表記**: 設定ウィンドウのエフェクト一覧とFX鑑賞プルダウンをカテゴリー見出し（無効化した見出し行）でグループ表示。
- **T 全体の強さ**: 設定に全体倍率スライダー（0〜200%、初期100%、パーセント表示、新キー `ss_overall_strength` に保存）を追加。各エフェクトの最終強さ = 個別設定 × 全体倍率（×従来の強さ係数）。戻せば元どおりで個別設定は不変。CPU／GPU／FX鑑賞のすべてに効く（`EffectContext.overall_strength` で一元適用）。実測: GPU bloom_str は 50%→0.405 / 100%→0.810 / 200%→0.950、CPU glow opacity は 0.627 / 0.767 / 0.805 と単調に変化。証拠フレームは `V38P5_*.png`（Drive直下）。
- **テスト**: 新規 `tests/test_v38_part5.py` 9件（カテゴリー網羅・長時間ローテーション×2・部分的プール上限・全体強さの文脈/CPU/GPU/0%）＋設定スライダー保存1件。カテゴリー化に伴う追随: グリッド行数検査2か所（見出し行込み32行）、小プール全件表示の期待を「カテゴリーごと1種」へ更新。実行環境: Windows 11 Pro / Python 3.10.6 / PySide6 6.11.0。offscreen: run=408 fail=0 err=0 skip=4、windows（実GL）: run=406（kick_sync除く）fail=0 err=0 skip=0、終了コード0。kick_sync 2件はVOL27全曲解析（27分）のため別実行で両方OK（76515フレームでv2.43.45とのscale差分>0.02は0件）。なお `test_async_suppression`／ネオン応答性テストは高負荷時に不安定化することがあるが、単独・再実行で合格し、v2.43.49ベースラインでも同じフレークを確認済み（本変更起因ではない）。

## [v2.43.49] 2026-12-09  （FIX_PROMPT_V38 全項目）

**音声スペクトラムのサンプル再現（第1部）／実機所感に基づく演出修正（第2部 A〜K）／ビューアUI変更（第3部 L〜O）／ライン波紋テスト2件の決定的修正（第4部 P・Q）― 全39種**

- **第1部 spectrum 差し替え**: 画面幅いっぱいの縦バー64本（24帯域の実測レベルを補間、ダミー波形なし）、色は横位置固定の虹（マゼンタ→赤→橙→黄→緑→シアン→青→紫）、明るい芯＋グロー＋上向きの滲み＋丸い上端、基線下に床の鏡像反射（暗く減衰、画像領域内のみ）。無音ではバーも反射も消える。CPU `_SpectrumItem` と GPU composite の両経路で同一ジオメトリ。
- **A smoke 全面修正**: CPU はローブ状スプライト＋回転・揺らぎ・2倍成長、GPU はドメインワープした billow fbm。白い閃光ではなく体積のある煙として漂う／湧き上がる（上限透明度で写真は読める）。
- **B moving_light**: 光源を画面端の固定フィクスチャ（ランプヘッド表示）に固定し、照射方向だけが揺れる（CPU・GPU）。
- **C laser_curtain**: 10本→7本（縦横とも）。**D kaleidoscope 削除**（EFFECT_SPECS／GPU対応表／UI／DJプール／テストから除去し40→39種）。**E pixel_sort**: 4行バンド共有＋長ラン（170）＋大シフトの粗いブロック化。**F color_liquid**: サンプリング位置のうねりワープ＋移動する色ブロブで変化を目視可能に。**G motion_echo**: 過去画像を全面・通常アルファで重ねる残像（画像切替直後に形が読める。glow と区別可能）。**H audio_ring**: 基底半径を縮小し全周が画像内に収まる＋太いバーで音反応を表示。**I time_stop**: 発動中はレイヤ時計を凍結して全演出が静止し、収縮リング＋彩度低下のベールで停止が伝わり、拍で再開（クールダウン6秒維持）。**J spark_shower**: 上部から落ちる細い火花流（暖色・高速落下・明滅・線状スプライト）でパーティクルと差別化。**K 色数**: 衝撃波・エネルギーリング・走査線（HSV系でゆっくり色相回転）、アーク（青白↔紫）、ワイヤーフレーム（深度で青→紫）、レーザーカーテン（ビームごと色相）、ムービングライト（フィクスチャごと色相）、プラズマ（全色相）、オーディオリング（帯域ごとの虹）へ拡張。spectrum の位置固定虹は第1部仕様どおり時間回転なし。
- **L 設定ウィンドウ**: 初期サイズを縦最大92%（上限1040px、最小高560px）へ拡大し主要項目を一望可能に。**M FX鑑賞プルダウン**: 全39種から選べるコンボを追加し即時切替、◀/▶ボタンも維持（ボタンの選択に連動追従）。**N エフェクト名表示**: 固定幅化し名前が変わってもボタン位置が動かない。**O 最小化復帰位置**: 最小化時に通常ジオメトリ（normalGeometry）を保存し復元時に同モニター・同位置へ戻す（FullViewer＋メインウィンドウ）。
- **P `test_line_ripple_settles_in_silence`**: 既に無音120フレーム駆動の形（GPU: `line_flow[1] < 0.01`、CPU: `strength < 0.01`）であり、0.30秒リリースのエンベロープ設計を維持したまま両経路で合格を確認。
- **Q `test_line_ripple_fades_in_silence`**: クラス共有viewのFBO残留（motion_echo履歴／ブルームの前テスト干渉）が疑われた不安定失敗に対し、テスト毎に新規ShaderEffectViewへ分離して決定的化。同一環境で3回連続実行し ratio=0.0018（< 0.05）を3回とも確認。
- **テスト**: 新規V38検証4件（spectrum反射・無音消去、time_stop凍結、spark落下方向、moving_light光源固定）＋FXプルダウン/固定幅/設定縦幅3件。万華鏡削除に伴い件数検査4か所（40→39）とNEW_KEYS（15→14）を追随。実行環境: Windows 11 Pro / Python 3.10.6 / PySide6 6.11.0。offscreen: run=399 fail=0 err=0 skip=4（kick_sync 2件はVOL27全曲解析のため別実行。76515フレームで v2.43.45 アダプタとの scale 差分>0.02 は0件、2回パルス・上限超過はいずれも0件）。windows（実GL、kick_sync除く）: run=397 fail=0 err=0 skip=0。いずれも終了コード0。証拠フレームは V38_*.png（Drive直下）。

## [v2.43.48] 2026-12-09  （FIX_PROMPT_V37）

**解析キャッシュの残存欠陥（reference 経路・beat cache）／ライン波紋の無音時残像**

- **#1 `detect_bpm_reference` のキャッシュが自分で書いたエントリを再利用できない**: 保存側が `{version, mtime_ns, size, bpm, beats}` のみで digest を含まず、検証側は digest を要求していたため、reference が書いたエントリは次回必ず弾かれ BPM プローブのサブプロセスが毎回再実行されていた。保存形式を `detect_bpm_details` と統一（`version, digest, size, bpm, beats`、mtime_ns は保存しない）。
- **#2 beat cache の `_audio_entry_valid`**: `mtime` 照合を size＋内容ダイジェスト（`_file_content_digest`）照合へ置換し、`detect_audio_features` の保存エントリにも digest を追加。
- **#3 ライン波紋の無音時残像**: strength に 0.30 秒リリースの音声エンベロープを適用し、無音で完全にフェードアウト（CPU・GPU 両経路）。有音時は本数20・青→シアン→マゼンタ・位相の流れを変更なし。
- **#4 記録**: テスト数値は実行環境（OS／QT_QPA_PLATFORM／GLの有無）を併記する。

- **テスト**: 新規 `tests/test_png_viewer_cache_v37.py` 4件（reference 経路・beat cache 経路の mtime 耐性）、実GL計測 `tests/test_gl_readback_v35.py::test_line_ripple_fades_in_silence`。実GL: 無音120フレーム後の平均|diff| 0.026（有音 14.26 の 0.18%、完了条件 5% 未満）。全件（実行環境: Windows 11 Pro 10.0.26300 / Python 3.13.5 / PySide6 6.11.0 / QT_QPA_PLATFORM=offscreen・GLなし）: `TOTAL run=392 fail=0 err=0 skip=4`、終了コード 0。

## [v2.43.47] 2026-12-08  （FIX_PROMPT_V32 全項目）

**ライン波紋のサンプル再現／新規15種／DJモード（最終形 全40種）**

- **#1 ライン波紋（line_ripple）を SAMPLE_line_ripple に合わせて再設計**: 中心から広がるリングを廃止し、細く発光する波状ライン20本（青→シアン→マゼンタ）を横方向へ流す描画に変更。位相は 0.85 rad/s で進行し、振幅・明るさは中高域に反応（無音では強さ 0.06 まで沈む）。GPU は合成シェーダ内の手続き描画、CPU は `_LineRippleItem` のパス描画。実描画フレームを `LINE_RIPPLE_v2.43.47_frame.png` として Drive に保存（`SAMPLE_line_ripple.png` と並べて確認可能）。
- **#2 新規エフェクト15種**（EFFECT_SPECS に追加、合計40種）:
  - moving_light（4光源が周回・ビーム回転）、laser_curtain（縦横の細レーザーが波打ち走査）、kaleidoscope（極座標ミラー折り、4/6/8分割）、flare_burst（拍・ドロップで星形フレア）、liquid_metal（fbm 歪み＋虹色光沢）、pixel_sort（輝度依存の横スミア近似）、color_liquid（ノイズで色相混合）、motion_echo（フレーム履歴リング、DROP のみ 1.6 秒クールダウンでリセット）、confetti（紙吹雪、キックで放出・回転落下）、spark_shower（火花、重力落下）、wireframe_space（遠近グリッド）、plasma_burst（膨張するノイズリング）、audio_ring（円形スペクトラム、低音は外・高音は内）、time_stop（ドロップで静止リング＋クールダウン）、beat_shock（キックで方向性のある帯状押し出し）。
  - GPU は変位／合成／パーティクル各パスの手続き描画（追加パスは motion_echo の履歴1パスのみ、合計6パスで予算12以内）。CPU は `_VjOverlayItem` / `_VjTransformItem` / `_EchoItem` と粒子プールで同等表現。pixel_sort は近似実装（輝度しきい値＋行単位の横スミア）。
- **#3 DJモード**: 設定「エフェクトの出し方」で従来のランダムローテーションと切替（既定は従来）。`DjRotation` が解析セクションに応じてプールを変更（Break=スモーク/エコー/発光/オーラ、Buildup=レーザー系/走査線/ズーム、Drop=プラズマ/万華鏡/ビートショック/コンフェッティ、Peak=複数同時）。セクション遷移ログをテストで確認。

- **テスト**: 新規 `tests/test_v32_v35.py` 4件、`tests/test_gl_readback_v35.py`（実GL）2件、`tests/test_kick_sync_v35.py` 2件（VOL27）。全件（実行環境: **Windows 11 Pro 10.0.26300 / Python 3.13.5 / PySide6 6.11.0 / QT_QPA_PLATFORM=offscreen・GLなし**）: `TOTAL run=387 fail=0 err=0 skip=3`（skip は offscreen で実GLが使えない3件、理由表示あり）、終了コード 0。実GL側は同機の実デスクトップ（NVIDIA RTX 5070 Ti / OpenGL 3.3）で別途実行し `Ran 2 tests / OK`。※環境が異なれば件数・結果は変わる（Linux 等での差はドライブ文字テスト・llvmpipe・タイミング依存テストによる）。

## [v2.43.46] 2026-12-08  （FIX_PROMPT_V31 全7項）

**発光・輪郭・走査線・スポットライト・画面分割・スモーク・解析キャッシュ**

- **#1 発光（glow）の実効化**: ブルーム抽出の閾値を `smoothstep(0.55,1.0)` → `smoothstep(0.30,0.85)` に下げ、合成の加算ゲインを 1.6 倍、CPU グロウはぼかし半径を短辺3.0%（4〜14px）に広げてアルファを増幅（gain 12）。中間調テスト画像・強さ100で、ハロー帯平均輝度差が修正前 0.23 → 1.22（×5.3、CPU実測）、中間調(luma 0.5)の抽出重みは 0 → 0.301（解析値）。無音時は CPU 不透明度 0.03 まで落ち、強さ0では非表示。
- **#2 輪郭（outline）の最小値を0**: `(0.42 + 0.36*energy + 0.12*beat) * (0.65 + 0.35*response)` の床を外し `(0.36*energy + 0.12*beat) * response` に。無音6フレームの不透明度は CPU/GPU とも 0.0、音が入ると最大 0.39/0.34 まで立ち上がる（テスト実測）。
- **#3 走査線のキック演出**: GPU は `u_scan_kick`/`u_scan_seed` を追加し、行ごとの横ずれ・欠落・ノイズ粒をキック減衰（exp(-t/0.12)）で描画。CPU は同じ効果をタイル再生成で実装。スクロール固定(dt=0)で、通常フレーム間の変化 0px に対しキック後 24,229px の差分（テスト実測）。
- **#4 スポットライト**: 光源から画像上の焦点へ向くコーン3本に変更。向きは設定「スポットライトの向き」（上から／下から／上下から、既定は上から）。焦点はゆっくり移動し拍で切替。輝度重心は 上から 0.308／下から 0.650／上下から 0.405（0=上端、テスト実測）。
- **#5 新規エフェクト「画面分割」（screen_split）**: 拍ごとに縦2／横2／4分割／鏡像4分割の4パターンを切替、拍位相でずらし量が変化（強さ比例）。GPU は変位シェーダの UV 再マップ、CPU はピース描画。4パターンすべてで 91,845〜95,238px の描画差分（テスト実測）。
- **#6 新規エフェクト「スモーク」（smoke）**: 噴出／漂い／両方を設定「スモークの動き」で切替。GPU は合成パス内の手続きノイズ（追加パスなし）、CPU はソフトスプライト。キック直後の下部帯平均輝度 +1.56、無音の漂いは不透明度 0.045〜0.067 で持続、噴出は2.4秒後に全消滅（テスト実測）。不透明度上限 0.38。
- **#7 解析キャッシュ**: 原因はキャッシュキーが `mtime_ns` を含んでいたこと。Google Drive 同期が mtime を更新するため毎回失効していた。サイズ＋内容ダイジェスト（4MiB以下は全文、超過分は先頭・中央・末尾1MiBの SHA-256）に置換し、`hmv/audio.py`（フォーマット6）と BPM キャッシュ（バージョン3）の両方へ適用。6秒ファイルで初回 1.49s → 再起動相当＋mtime変更後 0.016s（from_cache=True、テスト実測）。

- **テスト**: 新規 `tests/test_v31_v35.py` 9件、`tests/run_all_tests.py` 追加。全件: `TOTAL run=379 fail=0 err=0 skip=1`（skip は offscreen で実GLが使えない `test_gpu_particles_gl_v23` の1件のみ）、終了コード 0。

## [v2.43.45] 2026-12-08

**変更：ビューアの右クリックによる画像送りを解除**
- `FullViewer.eventFilter` で右クリック押下時に次画像へ進めていた処理を削除。右クリックは通常のコンテキストメニュー（`Ctrl+右クリック`／中クリックと同じメニュー）に戻る。
- 左クリック（画面左半分＝前へ／右半分＝次へ）、ホイール・キー操作の画像送りは従来どおり。
- 既存テスト全件通過、`py_compile` 通過。

## [v2.43.44] 2026-12-08  （FIX_PROMPT_V30）

**症状：ギャラリーから画像をダブルクリックで開くと、読み込み中に白い四角が出る**

- **原因**: `FullViewer._init_window` がシーンに何も入れないまま `show()` していたため、初回描画が終わるまでの間、未描画のビューポート（Windows では既定で白）が表示されていた。サムネイルのプレースホルダは show 後の `_show_image`（+30ms）以降でしか効かず、フィルタ有効時はジオメトリ未確定のまま早期 `show()` する分岐もあった。
- **修正**:
  - `_prime_scene_before_show()` を追加し、`show()` 前にシーンへ必ず暗い内容を入れる。優先順位は「表示中の画像 > メインウィンドウのサムネイルキャッシュ（PNG でも効く QPixmap 経路）> 暗色プレースホルダ」。
  - `QGraphicsView` の viewport とビューア窓のパレット背景を黒に固定し、OS の消去段階でも白くならないようにした。
  - 安全フィルタ有効時の早期 `show()` 分岐を廃止し、ジオメトリ確定後に 1 回だけ `show()`。フィルタ済みプレイリストの適用は `show()` 後に移動。
- **検証**: 54.5MB・6000×4000 の PNG をギャラリーから開き、+40ms 時点でサムネイル／プレースホルダ（300×200）が表示され、+150ms でフル画像（6000×4000）へ差し替わることを実測。全フレームで純白領域 0（16px 格子サンプリング）を確認。
- **テスト**: 全テストモジュール通過（`test_hmv_audio` 24 を含む 370 件・1 skip）。`py_compile` 通過。

## [v2.43.38] 2026-12-06  （FEATURE_PROMPT_V24 一部）

**変更1：エフェクトの出現を「ランダムローテーション」に**
- 旧「全部同時(all)」/「順番に切り替え(sequence)」を廃止。有効化エフェクトから **3〜5個（有効数が上限なら全部）をランダム同時表示**。**4拍/8拍（その都度ランダム）の拍境界でのみ**入れ替え。**直前とまったく同じ組み合わせは他に候補がある限り選ばない**。拍は `snapshot.beat_index`（V22 `same_beat` と同じ情報源）。キックパルス等の拍そのものへの反応（エンベロープ）はローテーション対象外。**ローテーションで選ばれていないエフェクトは「無効」と同じ扱い（イベントで発火しない）**。スライド/曲が変わっても破綻しない（`_hmv_rotation.reset()` + beat 再同期）。
- 設定 `ss_effect_order_mode` と FX パネル・環境設定のモードコンボを撤去。**旧設定値が残っていても無視**。実装 `hmv/rotation.py::RandomRotation`（`EffectContext.effect_enabled` の `enabled` に適用、`sequence_mode` は常に False）。
- **`ss_effect_order_mode` を撤去したため既存 `test_render_snapshot_preserves_sequence_mode` を `test_render_snapshot_ignores_removed_sequence_mode` に更新**（前方互換のない変更であるが V24 の要求による）。

**変更2：演出中の強弱（モジュレーション）**
- 表示中の各エフェクトの強さに **0.75〜1.15倍のなめらかな変動**。エフェクトごとに位相の違う **LFO（4〜8秒周期、非拍同期）+ 緩やかなランダムウォーク**。数秒スケールの揺らぎ、**0に落ちて消えない**。**安全フラッシュ上限 0.12 とキック発火判定には影響させない**（見た目の強さのみ）。`RandomRotation.modulation()`。

**個別エフェクト**
- **パーティクル/バースト**: 出現ごとに中心点を変える。端を避け**中央70%×70%からランダム**。**GPU（`_spawn_particles`）+ CPU（`_spawn_particles`）両経路**。v2.43.37 のレーザー風光 + GL復元は維持。
- **プリズム歪み**: 最大変位と色収差を **1.6〜2倍**へ。`min(2.0,scaled)`→`min(3.6,scaled)`, `_clamp(...,2.0)`, シェーダ `*0.012`→`*0.022`, CPU offset/opacity↑。強度100%で明確に大きく歪むが破綻しない。
- **渦**: 「左回転して戻る」→**左右に振る**。ねじれ角 `_VORTEX_MAX_TWIST × sin(phase)` で正負対称（右→左→右）。**上限0.85rad・強度スケール `_VORTEX_STRENGTH_SCALE`・画像切替時の位相リセット（`reset_vortex`）維持**。符号反転テスト追加。
- **スポットライトレーザー（新規 `spotlight_laser`, key=`ss_reactive_spotlight_laser`, 既定OFF）**: 画面上部の**ランダムx**から**下へ広がる扇形（コーン）**、ゆっくり首を振る/拍で位置変わる。**GPU（`GpuFxParams.spotlight_*` + `u_spotlight_*` + 合成シェーダ）+ CPU（`_spotlight_item` + `_update_spotlight`）両経路**。`EFFECT_SPECS` **22→23**。FXパネル・強さ設定・ローテーション候補に自然に入る。**エフェクト総数を数えるテストを23へ追随**。

**守る既存仕様（不変）**: V22 キック1拍1回ルール、v2.43.27 glUniform1i（u_scene=0/u_bloom=1/u_tex=0）、V23 fitted原点スナップ + パーティクルGL状態復元、**安全フラッシュ上限 0.12**、レーザー風パーティクル、CPU/GPU同一見え方。

**テスト**: `tests/test_hmv_rotation_v24.py` 新規11件。既存340→**340 passed,1 skipped +11 = 351系**（実行は offscreen。実GLは V23 環境）。**64拍分のローテーションログ**は `RandomRotation.log`（テストで64拍を生成、結果は報告参照）。

> ⚠ 以下は本バージョンで**未完**（報告で明示）：ネオン輪郭の色巡回+広がって消えるエコー、発光(glow)の呼吸+色相ドリフト、レーザースイープの上から降りる+xランダム、アーク放電の横方向レーザー風+y/角度ランダム、拍フラッシュの拍ごと色、エネルギーオーラの色変化+常時表示設定。これらは次バージョン。

## [v2.43.37] 2026-12-06  （FIX_PROMPT_V23）

**症状1：パーティクル / バーストが表示されない**
- `hmv/gpu_effects.py` Pass 6 で `gl.glBlendFunc(_GL_SRC_ALPHA, _GL_ONE)` を使っていたが **`_GL_ONE` が未定義**だったため、パーティクルが1つでもあるフレームで `paintGL` が **NameError** → そのフレームの描画が中断し、`particles` / `particle_burst`（同じ Pass 6）が出ていなかった。**`_GL_ONE = 0x0001`**（GL_ONE）を定義。
- **回帰テスト `tests/test_gpu_particles_gl_v23.py`** を追加。パーティクル入り `GpuFxParams` で実際に `paintGL` を回し、例外なく描画 + 30 回繰り返し安定 + 復元を確認。**実 windows プラットフォーム + 実GL**（NVIDIA RTX 2080 Ti, PySide6 6.8.3, **Python 3.10.6**）で `QT_QPA_PLATFORM=windows pythonw -m pytest` 実行し 6 件通過。オフスクリーンでは QOpenGLWidget が動かないため実機実行で担保（offscreen では当該 GL テストのみ skip）。使用 Python の指定 `C:\Python313\python.exe` は**本環境に存在しない**ため、環境内の `C:\Users\nemot\AppData\Local\Programs\Python\Python310\pythonw.exe` で実行。

**症状2（症状1と一体）：パーティクル表示中に画面全体が際限なく白くなる / 復元しない**
- 機序：Pass 6 が触る **GL ステート（ブレンド有効・ブレンド関数・プログラム・VAO・VBO・`_GL_PROGRAM_POINT_SIZE`）** が後続パス／次フレームの **Pass 1 へ漏れ、Pass 1 が fbo_scene をクリアせず全面描画**しているため、毎フレーム加算されて白化・不可逆。
- 修正（防御を**2重**に）：
  1. **Pass 6 の前後で保存→復元**：`glIsEnabled` / `glGetIntegerv` で `_GL_BLEND`, `_GL_BLEND_SRC`, `_GL_BLEND_DST`, `_GL_VERTEX_ARRAY_BINDING`, `_GL_ARRAY_BUFFER_BINDING`, `_GL_CURRENT_PROGRAM`, `_GL_PROGRAM_POINT_SIZE` を読み、`finally` で **`glBlendFunc(prev_src,prev_dst)`, `_prev_blend`, `_prev_psize`, `glBindVertexArray`, `glBindBuffer`, `glUseProgram`** を復元（`_gl_is_enabled/_gl_get_int/_gl_restore` で安全化）。`prog.release()`/`vao.release()`/`vbo.release()` の順序も整理。
  2. **Pass 1 を `gl.glDisable(_GL_BLEND)` + `glClearColor(u_bg) + gl.glClear(_GL_COLOR_BUFFER_BIT)`** でクリア。加算が蓄積しない作り。
- **加算ブレンド（レーザースイープ風）自体は維持**。
- 完了条件の実測（実 NVIDIA GL・暗い一様画像・パーティクル48個・**paint 30回**）：**平均輝度 spread = 0.00（±2以内）、パーティクルを消した後 diff = 0.000（原画へ完全復元）、`NameError` なし、GL ステート不変**。あわせて「エフェクトを入れていないのにビュアー全体が若干白くなる」も、この加算蓄積が残る主因の一つとして解消を確認。本修正と無関係な白化が残る場合は GPU/CPU・HMV on/off・ソース/EXE・バージョンを別件で報告。
- **守る既存修正は不変**: V22 キック1拍1回ルール（ONSET 合流の拍単位抑止・キック拍で毎拍パルス休止・フォールバック抑止）、v2.43.27 のサンプラ割り当て（`initializeGL` raw `glUniform1i` で `u_scene=0/u_bloom=1/u_tex=0`）。回帰テストで確認。

**症状3：スライド再生時、画像が右下に1ドットほどずれる**
- 原因：CPU レイヤー（`hmv/effects.py::_rebuild_source`）で `fitted` **サイズは整数化されるが原点が float**（`presentation.center() - fitted_size/2`、実測 `(34.5,0,867x650)`）。通常表示（整数位置）と半ピクセルずれ、パリティで右下に約1ドット。
- 修正1：**fitted 原点 x/y をデバイスピクセル整数へ `round` スナップ**（実測 `(34,0,867x650)`）。`_layout_items` の配置は通常表示と一致。パリティ変動は `_fitted` サイズ整数化で吸収。
- 修正2：GPU の aspect-fit（シェーダ `letterbox` + `fbo_scene` 全面描画）に半ピクセル/半テクセルずれが無いことを確認。`fbo_scene` に `glClear`、Pass1 でブレンド無効。実機でのピクセル一致は別途計測推奨（本環境は CPU スナップで実測、GPU はコード確認）。
- 完了条件の実測（オフスクリーンCPU、白枠2px+中央グレー検証画像）：`_fitted` 原点 `int_origin=True`、**偶×偶 / 奇×偶 / 偶×奇** で整数、サイズ整数。（従来 `fitted x=34.5` → `34`。）
- 回帰テスト `FittedSnapTests`（パリティ別 `_fitted` 整数 + 34.5→34）。

## [v2.43.36] 2026-12-06

**停止/再開**
- 停止ボタン（`_stop_ss`）を押すと**スライドショーが最初に戻る**問題を修正。画像は**最初に戻らず、その場で停止**し、▶ 再生で**停止したところから再開**する。`_idx` を保持し、`_hmv_paused=True` にして `_start_ss` の再開経路へ入れ、`_hmv_random_cycle_initialized` を保ったまま**再シャッフルしない**。`_zoom`/`_at_end` も戻さない。（従来は `_idx=0` + `_show_image()` + 再シャッフル経路）
- **音楽は最初から**: 停止時に BGM/音声を `_stop_audio_playback()` + `setPosition(0)` し、再開時 `_resume_audio_playback()` で最初から鳴らす。（ポーズ ⏸/▶ は従来どおり停止位置から再開）

**パーティクル / バーストの光をレーザースイープ風に**
- GPU `PARTICLE_FRAG` を **レーザースイープと同じ光**に変更：外側は色のソフトグロー（`exp(-pow(d/0.62,2))*(115/255)`）+ 中心は白く芯（`vec3(0.80392,0.98824,1.0)*core`, `core=exp(-pow(d/0.22,2))*(225/255)`）+ `smoothstep` の代わりに `clamp(glow+core)`。
- パーティクル描画のブレンドを `_GL_SRC_ALPHA,_GL_ONE_MINUS_SRC_ALPHA` → **`_GL_SRC_ALPHA,_GL_ONE`（加算発光）**に。
- `particles` / `particle_burst` の GPU/CPU 両経路に適用。CPU フォールバック用 `_GlowParticleItem`（外側グロー + 白芯 + `QPainter::CompositionMode_Plus`）を追加し、`QGraphicsEllipseItem` から置き換え。

**「適用されるが動かない」症状の対処（調査）**
- `_reactive_step` が、一瞬 `PlayingState` でなくなっただけで `_reactive_timer.stop()` + `_reset_reactive_frame()` し、**再開契機を逃して適用済みのまま止まる**問題に対処。判定を分離：
  - 本当に無効（非再生・音楽OFF・エフェクト無効・非表示・絞り込み中）→ `stop` + reset
  - **一時的に `PlayingState` でない（バッファリング等）→ タイマーを生かしてこの tick だけスキップ**
- `_hmv_render_snapshot` のトランジション中ガードは reset のみで `_reactive_timer` を止めない（従来）。`_sync_reactive_timer` が再開時に再起動。詳細は `_reactive_step` の `inactive`/transient 分離を参照。

## [v2.43.35] 2026-12-06

- 起動直後から「SFW のみ + 系統=illustrious」など一部の画像しか出ないとき、その理由に気づけない問題への対処。保存された絞り込みが効いているときは、常時ステータスバーに **🔎 絞り込み中: 条件… ✕ 全解除** バッジを表示する。有効な条件（検索／モデル／シード／系統／評価／AI評価／表示順／SFW・NSFW／詳細検索）を併記し、ツールチップでも説明する。
- バッジをクリックすると **すべての絞り込みを解除して全件表示に戻す**（`_clear_all_filters`：検索・モデル・シード・系統・評価・AI評価・詳細検索をクリアし、保存された `hmv_safety_mode` を `all` に戻して保存、再フィルター）。
- FullViewer 側の絞り込みバッジ（v2.43.34）と併用。フルビューアを開いても MainWindow 側の状態は維持される。

---

## [v2.43.33] 2026-12-06

- HMV ON → ▶ スライドの初回開始が 5〜6 秒固まる問題を修正。`_sync_hmv_slide_plan()` が毎回 41,000 枚分の `SlideSource` を `image_safety()` + メタデータ付きで組み立てていたのが原因（実測 6.4 秒）。UI が固まる間に押されたクリックが後から溜めて処理され、ON/OFF が交互に走ってスライドが止まったままになっていた。
- 計画生成を軽量化し、パス→`SlideSource` のキャッシュ（`_hmv_slide_sources`）を導入。フィルター無効時は安全分類を計算しない（実行時の送りには未使用）。実測 **6.4 秒 → 0.68 秒**、2 回目以降は 0.01 秒。
- フィルター有効時（安全分類が必要なとき）は `SlideSourceBuildWorker` が裏スレッドで `image_safety` を計算し、キャッシュを差し替える。仮 source でも再生動作は変わらない。
- ▶ 押下中は `_ss_busy` で連打を無視し、ボタンを一時的に無効化。開始直後 0.8 秒は停止クリックを無視して「動かないと思って連打 → 止まる」を防止。
- 待機中（プレイリスト準備中）はボタン表示を「⏳ 準備中」にして、押しても反応しない理由が分かるようにした。
- 回帰テスト `tests/test_hmv_slide_plan_cache_17.py` を追加（フィルター無効時に安全分類を走らせない／2回目はキャッシュ再利用／フィルター時はワーカーへ委譲／パス不変なら再構築しない／開始中のクリック破棄／開始直後の停止クリック無視／意図的な停止は効く）。全テスト 327 件 + 8 件が通過。

---

## [v2.43.32] 2026-12-06

- 渦（`vortex`）が時間とともに強くなり、スライドを流し続けると最終的に画像が崩れて見える問題を修正。GPU 経路の `GpuFxAdapter` が `_vortex_angle += dt * 1.7` と角度を加算し続けていたため、シェーダの回転角が上限なく増大していた（1分で約100rad、画像全体が破綻）。
- 角度の加算をやめ、位相を 0..2π で循環させて `ramp = 0.5 - 0.5*cos(phase)` を掛ける方式に変更。中心の最大ねじれ角を `_VORTEX_MAX_TWIST = 0.85rad`、強度を `_VORTEX_STRENGTH_SCALE = 0.55` に固定し、実効ねじれ角は最大でも約0.47rad（27°）に収まるようにした。
- `GpuFxAdapter.reset_vortex()` を追加し、画像が切り替わったとき（`_hmv_prepare_image` でパス変化を検出）に渦の位相を0へ戻すようにした。前の画像の巻きを次のスライドへ引き継がない。
- 渦を無効化したフレームでは位相を0へ戻し、再度有効化したときに0から始まるようにした。
- 回帰テスト `tests/test_hmv_vortex_bound_16.py` を追加（36秒連続更新で実効ねじれ角が上限以下、位相が動き続ける、`reset_vortex()` で0に戻る、無効→有効で0から始まる、強度が低減されている）。既存の GPU アダプタ系テストと合わせて 39 件通過。

## [v2.43.31] 2026-12-06

- 音声解析スタック（`soundfile` / `librosa`）が未導入のとき、設定画面のトグルが理由表示なしでグレーアウトするだけだった問題に対処。未導入を起動時ステータス・コンソールログ（WARN）・環境設定 🎵 HMV タブ先頭のバナーで明示するようにした。
- バナーの **「インストール...」** から `AudioSetupDialog` を開き、不足パッケージだけを `pip install soundfile==0.13.1 librosa==0.11.0` で後入れできるようにした（`QProcess` の非同期実行なので GUI は止まらず、pip 出力をそのまま表示）。完了後は再起動を確認し、`pythonw.exe`（または EXE 自身）を `startDetached` で起動し直す。
- 未導入時の影響（リアクティブ効果・波形同期・BPM自動検出・音量100%超の増幅）を README（日英中韓）に表で明記。EXE 版は `png_viewer.spec` で同梱済みであること、古い EXE は再ビルドが必要なことも追記。
- 検証: オフスクリーン環境で `AudioSetupDialog` の pip 実行（QProcess）が終了コード 0 で完了し `installed=True` になること、ログ末尾に「インストールが完了しました」が出ること、未導入を偽装したときバナーが生成されることを確認。`py_compile` 通過。

## [v2.43.30] 2026-12-06

- 起動直後に検索が使えるまでの待ち時間を短縮。`MetaCache._MAX_META_ENTRIES` を 50,000 → 120,000 件へ引き上げ、4万枚超のフォルダ＋他フォルダを合わせても上限に達しないようにした。従来は上限到達ごとに挿入順の先頭から 10,000 件を捨てていたため、起動のたびに約 6,500 件（実測）が未キャッシュに戻り、`PreloadWorker` が直列で再解析していた（10.5 ms/件 → 約 69 秒）。
- `PreloadWorker` のメタ先読みを直列（1本）から既定 4 並列へ変更（`_META_PRELOAD_WORKERS`）。ヘッダ読み中心の軽い I/O のため並列化してもサムネイルのデコードを圧迫せず、実測 400 件で 0.67 秒 → 0.38 秒（1.7 ms/件 → 0.9 ms/件）。キャッシュが全件残る 2 回目以降の起動は先読みが実質ゼロになる。
- 実測（このPC）: フォルダスキャン 41,262 枚 3.5 秒、未キャッシュ 6,528 件、`meta_cache.json` 43,477 件 109.9MB を読込 0.56 秒 / 保存 0.29 秒。120,000 件でも読込・保存のコストは起動・終了を妨げない範囲に収まる見込み。
- 既定の検索スコープは「タグ＋ファイル名」のため、メタ未読込の画像がある間はタグ検索が待たされる。先読み並列化と上限拡大でこの待ちを短縮する（検索優先モードは未実装）。

## [v2.43.29] 2026-12-05

- キックパルスが実機で1拍に2〜3回打つ問題を、実音源の再測定から修正。v2.43.28 の ONSET 不応期だけでは足りず、実機には3つの独立した多重化があった。(1) `_beat_pulse_step` の毎拍パルスと KICK/ONSET エンベロープが同じ拍で別々の山を作る、(2) 同一拍内で KICK の後に来る ONSET が 200ms を超えると再びキック扱いになる、(3) イベント KICK 後のフォールバック KICK 合成が拍末尾で再発火する。
- 対策: ONSET をキック扱いにする合流だけを「1拍1回」に制限（KICK イベントは常時・即時、トリガ時刻は不変）。キックがある拍では毎拍パルスと beat_zoom の拍ズームを休止し、フォールバック KICK も拍単位で抑止。GPU アダプタ／CPU レイヤー／旧リアクティブ経路を同じ規則に揃えた。
- VOL27 の 30〜150 秒を16ms駆動で実測: FXキック GPU 175/293拍 → 0/292拍、FXキック CPU 175/293 → 0/292、リアクティブ GPU 169/281 → 0/292、CPU 174/293 → 0/292。EDM MIX 2026 は 0/288、2027 は 0/293、89分メドレーは 0/255（各曲の混雑区間）。85分付近（5085〜5160秒）も実測し、拍帰属の生カウントでは2件出るが、いずれも次拍の KICK が拍境界時刻と一致した計測上の境界ずれ（KICK 間隔414ms、実イベントは別拍で1拍1回）。同期ずれは中央値 8.5ms／p90 38.1ms（+beatpulse）、7.9ms／14.9ms（beatpulseなし）。VOL27 の拍グリッドとのズレ中央値は修正前 37〜41ms → 修正後 32〜33ms（p90 は 195〜200ms で横ばい）。既存テスト 325 件を実機 Python 3.13 で実行して全件通過。
- 初回解析時にワーカースレッドの BPM 参照検出（librosa／numba）が GIL を約4秒握り、GUI が 100〜190ms 止まることがあった問題を修正。BPM 参照検出を子プロセスへ分離し、GUI スレッドを塞がないようにした（BPM キャッシュ済みの曲は従来どおり即時）。PyInstaller 版でも同じ分離が働くよう `--hmv-bpm-probe` の子プロセス入口を追加。50ms ハートビートの再測定で、解析フェーズ最大停止 109.6ms（100ms 超 1 回、`_calibrate_hmv_result`／`detect_bpm_details` と重複）→ 75.6ms（100ms 超 0 回）。起動直後の Qt 初回描画は実行間で揺らぎ、90.1ms〜123.7ms（要注記）。\n- 同一曲で解析workerが二重に開始され、`_retire_hmv_analysis_worker()` が `wait(2000)` で GUI を約2秒止める問題を修正。同一曲workerの重複開始をしないようにし、`_retire_hmv_analysis_worker`／`_retire_beat_worker` は GUI を `wait(2000)` で止めず `_retain_detached_worker` に委ねる（内部workerのキャンセル動作は従来どおり）。実操作シナリオで `load-analysis` の100ms超が消えていることを確認。10分ソークでは `soak` 最大90.9ms。

## [v2.43.28] 2026-12-04

- キックパルスが1拍に2〜3回打つ問題を修正。第12弾の ONSET 共有（強い ONSET をキック扱い）により、キック検出の約170〜190ms後に来る打撃音が減衰途中のエンベロープを叩き直していた（VOL27 実測で146拍中67拍が多重発火。KICK 検出自体は1拍1回で正常）。キック系トリガの発火後200msは ONSET をキック扱いにしない不応期を追加（KICK イベント自体は常時発火）。GPU アダプタと CPU レイヤーの両方に適用。実測では多重発火が67拍→12拍に減少。

## [v2.43.27] 2026-12-04

- GPU描画で画像全体が白飛びする不具合を修正。合成シェーダのブルーム用サンプラ（u_bloom）へのユニフォーム設定が PySide6 では黙って効かず（setUniformValue の int 指定がサンプラに届かない）、ブルームの代わりにシーン画像そのものがスクリーン合成されていたため、エフェクトの有無にかかわらず GPU 経路で中間調が持ち上がり highlight が飛んでいた。サンプラユニフォーム（u_scene=0 / u_bloom=1 / u_tex=0）を initializeGL で glUniform1i により直接割り当てるよう変更。検証では階調カーブが入力＝出力で一致し、白飛び画素 0% を確認。

## [v2.43.26] 2026-12-03

### Performance
- 起動を高速化。(1) hmv.audio の scipy.signal / scipy.ndimage の import（起動時間の大半、実測で import 全体 3.5 秒のうち約 2.5 秒）を、音声解析の入口で初回だけ読み込む遅延化に変更。(2) librosa の存在チェックを find_spec に変更し、本体 import を起動時に行わない（実 import は従来どおり使用箇所で遅延実行）。(3) python.exe で起動した場合の pythonw.exe への再起動判定を、重い import より前のモジュール先頭へ移動し、import の二重払いを解消。実測で import png_viewer が約 3.5 秒→約 0.8 秒（検証環境）に短縮。音声解析の結果は従来と同一（テスト24件・実ファイル解析で確認）。

## [v2.43.25] 2026-12-03

### Fixed
- 起動後の初回だけ、画像を開くとアプリの全ウィンドウが一度消えて開き直す問題を修正。原因は GPU エフェクト用 QOpenGLWidget (ShaderEffectView) の初回生成が、プロセス内の全トップレベルウィンドウの再構成 (Hide→Show) を一度だけ引き起こすことだった（ビューア構築時にメインウィンドウへ Hide/Show が飛ぶことを実測で確認）。対策として、メインウィンドウ表示前の起動時点で ShaderEffectView を隠した子ウィジェットとして1つ生成し、再構成のコストを画面に何も出ていない間に払うようにした。以後のビューア構築では再構成は発生しない。

## [v2.43.24] 2026-12-03

### ビューア: 起動直後の初回オープンでビューアが表示されない問題を修正
- 起動直後、スキャンで画像が見つかっていてもビューア用プレイリスト（グリッドの表示元リスト）がまだ空の時間帯があり、その間に画像を開くと空のリストでビューアが作られ、表示処理が途中で止まって画面に出てこなかった（裏に表示されないビューアが残り、次に開いたときに作り直されて初めて表示されるため、「一度すべて閉じて開き直される」ように見えた）。
- 開く側のリスト選択を見直し、フィルター未確定の間に加えて、グリッドのリストが空の場合と開く対象がそのリストに含まれていない場合も、全走査パスを仮のプレイリストとして渡すようにした。表示対象が1件もない場合はビューアを作らない。

## [v2.43.23] 2026-12-02

### GPU エフェクト: 分かりにくい効果の強化
- 実シェーダでの効果別撮影（強度100%／200%）で分かりにくかった6効果を強化。particles／particle_burst はスプライトを大きく・明るく、outline はサンプリング幅を広げて輪郭を太く、laser_sweep と electric_arc は線幅と発光帯を拡大、line_ripple は線幅を拡大、distortion_ripple は変位量を増やして強度スライダーへ比例させた。
- glow は土台の強度を下げて上限を引き上げ、大きな音の場面でも上限に張り付かずスライダーが 200% まで効くようにした。ブルーム抽出の閾値は 0.55〜1.0 に緩和（スクリーン合成のため明るい写真の白飛びは再発しない）。
- spectrum はバーの高さが強度に比例するようになり、不透明度の上限も引き上げた。

## [v2.43.22] 2026-12-02

### GPU エフェクト: 明るい画像での白飛びを修正
- glow（ブルーム）が明るい写真で画面全体を光らせ、白飛びする問題を修正。ブルーム抽出の閾値を 0.45〜0.85 から 0.62〜1.0 へ引き上げ、強度の上限を 0.90 から 0.45 へ下げた。
- 合成パスでブルームとビートフラッシュを加算からスクリーン合成へ変更し、明るい部分が純白に潰れないようにした（安全フラッシュは従来どおり加算、上限 0.12 のまま）。
- glow の強度をスライダー設定へ比例する形に変更し、強度を下げると見た目にも比例して弱まるようにした（従来は飽和曲線で下げても効きにくかった）。
- 走査線など他のエフェクト自体に変更はない（白飛びの主因はブルーム側だった）。

## [v2.43.21] 2026-12-02

### GPU エフェクト: 自動デグレード（fx_quality）
- 描画時間の実測で品質を自動調整する QualityGovernor を追加。ラダー: Lv0 フル（ブルーム 1/4）→ Lv1 ブルーム 1/8 → Lv2 内部解像度 0.75 倍＋ブルームなし → Lv3 内部解像度 0.55 倍＋ブルームなし。30 フレーム平均が 5.0ms を超えると降格、十分に速い評価が 4 回続くと復帰（滞留 1.5 秒のヒステリシス付き）。
- 設定に「エフェクト品質」（自動／高／中／低）を追加。自動が既定。高 = Lv0・中 = Lv1・低 = Lv2 に固定。
- 軽量化中はツールバー表示が「描画: GPU（軽量化 Lv{n}）」になる。
- テスト 325 件（品質ガバナの単体テスト 10 件を追加）。

## [v2.43.20] 2026-12-02

### 追加（GPUエフェクト描画・Phase 3）
- GPU 対応エフェクトを19種から22種へ拡大し、全エフェクトが GPU 対応になった（Phase 3A で実装した残り3種をアプリへ有効化）: パーティクル／パーティクルバースト／放電アーク
  - CPU フォールバックは、描画設定が CPU の場合・ソフトウェア GL の場合・GL 初期化に失敗した場合のみになった

### 検証
- python -m unittest discover -s tests → 315 件全件通過
- Phase 3 実験アプリの回帰計測（.tmp/gpu_phase3/main.py --auto）で Phase 3A 基準を維持
- EXE での GPU 表示（全22種有効時も「描画: GPU」）・CPU 設定は実画面での最終確認をユーザー側で実施

## [v2.43.19] 2026-12-02

### 追加（GPUエフェクト描画・Phase 2）
- GPU 対応エフェクトを11種から19種へ拡大（Phase 2A で実装した図形系8種をアプリへ有効化）: ネオン輪郭／ライン波紋／低域衝撃波／音声スペクトラム／レーザースイープ／エネルギーリング／走査線／エネルギーオーラ
  - 残る未対応は Phase 3 の3種（パーティクル／パーティクルバースト／放電アーク）のみ。有効な間は CPU 描画へフォールバックする
  - CPU フォールバックの理由表示を、有効な未対応エフェクトをすべて列挙する形に変更（従来は最初の1件のみ）

### 検証
- python -m unittest discover -s tests → 303 件（アダプタ系22件を含む）全件通過
- Phase 2 実験アプリの回帰計測（.tmp/gpu_phase2/main.py --auto、Phase 2A アメンドメント適用済み）で Phase 2A 基準を維持
- EXE での GPU 表示・フォールバック（理由の複数表示を含む）・CPU 設定は実画面での最終確認をユーザー側で実施

## [v2.43.18] 2026-12-01

### 追加（GPUエフェクト描画・Phase 1）
- エフェクト描画に GPU（OpenGL シェーダー）経路を追加。スライドショー設定に「エフェクト描画」（自動／GPU／CPU、既定は自動）を追加
  - GPU 対応は11種: Kick同期パルス／拍ズーム／歪み波紋／渦／ワープトンネル／RGBグリッチ／プリズム歪み／EDMカラー切替／発光／安全フラッシュ／拍フラッシュ
  - 未対応エフェクトが有効な間、OpenGL が使えない環境、自動設定でソフトウェア描画の場合のいずれも CPU 描画へ自動フォールバックし、理由をツールバーに表示
  - エンベロープ計算は CPU 版と同一の数式を hmv/gpu_adapter.py に複製し、同じイベントで同じタイミングに反応する

### 検証
- python -m unittest discover -s tests → 291 件（既存281＋新規 GPU アダプタ10）全件通過
- Phase 1B 仕様アメンドメント第1回（A1〜A6）適用後に再確認。新規テスト10件を含む全291件通過
- GPU 経路の切替/状態表示/フォールバック判定は `_gpu_path_decision`/`_gpu_set_active` の数値確認（実 GPU 環境の目視最終確認はユーザー側で実施）
- EXE（PyInstaller png_viewer.spec）ビルド成功。hmv.gpu_effects/hmv.gpu_adapter はトップレベル import で自動収集。EXE 内での GPU 表示は実画面での最終目視確認をユーザー側で実施（本モデルは画像を表示できない）

## [v2.43.17] 2026-12-01

### 改善（エフェクト視認性の強化）

- 実機で「ほぼ見えない」と報告されたエフェクト群の強さを、実測（単独ON・強さ100での画素変化率）に基づき全面的に見直し
  - 線エフェクトのペン幅を表示サイズ（短辺）連動に変更: ライン波紋 1.25px固定→短辺×0.0072（1080pで約7.8px）、低域衝撃波 3.2px→×0.0093、エネルギーリング 2.0/1.2px→×0.0083/×0.0050、放電アーク 1.6px→×0.0074（＋グロー帯を追加）、渦 1.3px→×0.0056、レーザー core 1.4px→×0.0050・glow 9px/alpha32→×0.028/alpha80、ワープトンネル 1.15px→×0.0030
  - 波紋に外側の副リング（強さ45%・半径+3.5%）を追加し、二重リングとして視認性を確保
  - 走査線は描画方式を変更: 高さ1pxの線14本→画面全体を覆う密な横縞パターン（ピッチ短辺×0.006、パターンpixmap＋ブラシオフセットでスクロール）
  - 不透明度の上限・係数を引き上げ: 波紋 ×0.76→×1.0 / 衝撃波 ×0.64→×0.95、発光 (0.18+0.40bass+0.16mid) 上限0.75→(0.30+0.55bass+0.22mid) 上限0.90、EDMカラー切替 上限0.24→0.45、歪み波紋シフト 1.1%→2.2%（上限3.0%）、ワープトンネル 上限0.50→0.80、プリズム歪み 実効0.32→0.55、拍フラッシュ 上限0.16→0.38
  - パーティクル／バースト: 粒サイズ 短辺×0.004〜0.010→×0.012〜0.026、生成数 4/13→16/28、上限個数 64→96、不透明度係数 ×0.86→×1.0。あわせて粒の描画順を生成順で固定し、プール再利用で合成順が変わらないようにした（フレームレート独立性テストの42px差分を解消）
  - 変更しないもの: 安全フラッシュ（上限0.12は光過敏配慮の安全設計）、Kick同期パルス／ネオン輪郭／RGBグリッチ／音声スペクトラム／エネルギーオーラ（視認できている5種）、拍ズーム（実測で画面の65%が変化しており本弾では据え置き）
  - テスト: 拍フラッシュ上限の期待値を 0.16→0.38 に更新。強化エフェクトの画素変化量を assert する恒久テストを追加。全280件＋新規1件が通過

## [v2.43.16] 2026-11-30

### 修正（ONSETキック・無音拍・FX鑑賞・既存ビュアー）
- 第12弾：ONSETイベントのstrengthが0.30以上の場合をキック相当として`_kick_env`とkick共通トリガへ参加。ONSET受理時もフォールバックをdisarmし、第10弾のre-arm条件・閾値は維持。
- 第13弾：FX鑑賞中のスライドボタンを無効化せず、スライド開始時は鑑賞モードを解除して通常送りへ復帰。解析結果のない曲は鑑賞モード入場時に解析を開始し、ツールバー名に「（解析中…）」を表示。部分解析結果の投入後も解析完了まで表示を維持し、完了後はモードを再入力せず描画へ反映。
- 第14弾：解析済みスナップショットのenergyが0.05未満の間、毎拍パルスとBEAT／DOWNBEAT由来の効果発火を停止。解析結果のないグリッド代替経路と画像送りタイミングは従来どおり。
- 第15弾：表示中のFullViewerへ再度開く要求があった場合は最小化から復元して前面へ出し、クリック画像がリスト内ならその画像へ移動。非表示の残存参照は破棄し、destroyed時は現在の参照と同一なビュアーだけをクリア。

### 検証
- 追加した第12〜15弾の回帰テストを含め、最終コードはWindows実Qt **280件成功**（59.456秒）、offscreen **280件成功**（83.282秒）。Windows click smokeは21 cycles・最大224.93ms、neon smokeは最大build 293.59ms・最大GUI gap 115.82ms、watchdogいずれも0。
- 第12弾の数値acceptanceは**未達**（A: 32/32だが余分30、B: 63/64、C: 82/128）。VOL27の実KICK27窓は各1山、fallback 1回、最大`_kick_env` 0.9104135483503342で従来値一致。ユーザー決定により実装は現状維持とし、仕様緩和・解析側変更は行っていない。
- 第14弾のレイヤー検証は解析済み無音のBEAT/DOWNBEAT rising fire 0、未解析グリッド59回、解析済み演奏59回。証跡：`.tmp/evidence_v24316/numeric_summary.json`。
- 第15弾の最終EXE検証は、前面化・最小化復元のみ成功。画像1への移動と直後の再オープンは失敗し、10回開閉は画像1を選択できず中断した。プローブ側のクリック座標・選択操作とアプリ側の動作が未切り分けのため、全成功とは扱わない。証跡：`.tmp/evidence_v24316/exe_result.json`。
- 第13弾の最終EXE検証は、解析中ラベルまでのソース側確認に対し、実EXEの反応差分0・スライド遷移失敗のため未達。第14弾の最終EXE検証は無音区間の最大差分7.817/255で静止条件未達。証跡：`.tmp/evidence_v24316_fx13_real/`、`.tmp/evidence_v24316_fx14_real/`。
- 配布EXEは未更新。最終ビルドは`.tmp/fx_view_12_15_final_dist/png_viewer.exe`、185,168,183 bytes、SHA256 `a43e4600fece5286a025786d7158eeae3c07853d5fcbab8f59316d0267c58728`。実機未達のため`dist/png_viewer.exe`へは上書きしていない。

---

## [v2.43.15] 2026-11-30

### 追加（デバッグ用FX鑑賞モード）
- FullViewerツールバーにチェック可能な「FX鑑賞」ボタンと、◀／▶・エフェクト名表示を追加。実行時専用フラグで管理し、設定ファイルには保存しない。
- 鑑賞モード中は通常タイマー・拍同期・波形同期による画像送りを停止し、手動送りとBGM/HMV描画は継続。停止状態から入った場合はBGMを開始し、終了時に入る前のスライドショー実行／停止状態へ復元する。自身が開始したBGMだけを停止する。
- `EFFECT_SPECS` 全22種を巡回でき、選択中の1エフェクトのみを実行時の有効集合で有効化。強さ設定とsequenceモードの通常動作は変更しない。

### 修正（アニメーションプール行）
- 設定ダイアログのランダムアニメーションプール行を、種類が「ランダム」のときだけ表示するよう変更。チェック状態と保存処理は従来どおり保持する。

### 検証
- 回帰テスト4件を追加し、Windows実Qt **261件成功**（95.462秒）、offscreen **261件成功**（78.753秒）。watchdogファイルはいずれも0。
- Windows click smoke：21 cycles・最大214.63ms、neon smoke：async builds 1・最大build 370.95ms・最大GUI gap 108.56ms。offscreenは各最大149.94ms／270.89ms／60.24ms。
- ログ：`.tmp/fx_view_11_tests_windows.log`、`.tmp/fx_view_11_tests_offscreen.log`、`.tmp/evidence_fx_view_11_real_v24315/pytest_all.txt`。

### 配布ビルド・実EXE検証
- 最終`dist/png_viewer.exe`を更新：サイズ **219,684,164 bytes**、SHA256 `4bee444953af3bcec2e35b5dc11b19ea0cf82b6f67705cde900cc32096b2749e`。
- 隔離設定の実EXEでFX鑑賞UI、BGM再生（音声セッションstate=1・peak 0.10758）と全viewport差分の15ピーク一致を確認。**62.578秒間IMAGE 0固定**、全22効果の個別選択・一周、OFF時のスライドショー実行状態復元、再起動時OFF・FX設定キー非保存を確認。
- 設定ダイアログは「ランダム（毎回くじ）」でプール行と6チェックボックスを表示し、「フェード」では行全体を非表示とすることを確認。証跡：`.tmp/evidence_fx_view_11_real_v24315/result.json`、`05_fx_fixed_start.png`、`06_fx_fixed_62s.png`、`07_fx_off_restored.png`、`08b_settings_fullviewer_random.png`、`08c_settings_fullviewer_fixed.png`。
- 音声セッションAPIは再生stateとpeakのみ取得でき、再生positionは未確認（`position_seconds=null`）。これは再生否定ではなく計測APIの制約。

---

## [v2.43.14] 2026-11-30

### 修正（キックパルス二度打ち・re-arm）
- `HmvEffectLayer._process_events`のフォールバックキックをre-arm方式へ変更。本物／フォールバック問わずキック受理後は disarm し、`max(sub_bass, bass)`が0.20未満になるまで再発火しない。既存閾値・最小間隔0.18秒・本物KICKイベントの即時発火は維持。
- 回帰テスト4件を追加。VOL27の143.55BPM帯30秒窓（実KICK27回）では全27件の−16〜+240ms窓がちょうど1山、非実フォールバック山は初期1回のみ（上限10以内）。
- 新規120BPMグリッド音源でA=4分音符32／C=16分音符128を検証し、各打点±48ms内にちょうど1山、余分山0、125ms間隔の実イベント抑制なし。
- 隔離実EXE（219,684,460 bytes、SHA256 `3560d43fa4ad1e9aa015aba2307cd52fe002a2ab7c12a0fda267f3a02bafd120`）でVOL27のHMVパルスを8秒・151サンプル観測。0.125–0.16秒級の短間隔ピークは観測されず。証跡：`.tmp/evidence_kick_rearm_10/summary.json`、`VOL27_results.json`、`kick_grid_results.json`、`exe/exe_visual.json`。

### 修正（連続クリックでの即時skip）
- 実EXE検証で、同じ位置への連続クリックの2回目がQtの`MouseButtonDblClick`へ変わり、`MouseButtonPress`だけを処理していたためskipされない経路を確認。viewportの`MouseButtonDblClick`も同じ手動送り・one-shot抑制処理へ渡すよう修正。
- ダブルクリックイベントの回帰テストを追加し、単一クリックとダブルクリックの双方で遷移中index 2への即時skip、`_anim_state=None`、suppression token解除を検証。

### 検証（Windows実Qt・offscreen）
- 全スイート **253件成功**：Windows実Qt **52.276秒**、offscreen **66.474秒**。Windows click smokeは21 cycles・最大180.35ms・watchdog 0、neon smokeはopen 227.58ms・async builds 2・最大build 229.43ms・最大GUI gap 55.21ms・watchdog 0。offscreenの各最大値は130.33ms／307.80ms／302.48ms／96.77ms、いずれもwatchdog 0。
- 実EXEのHMV配置probeで、2048×1536画像のstatic表示とslideshow表示の特徴中心差は **[-0.026500, 0.047079]px**、サイズ差 **[-1, -1]px**。白画面0、`PrintWindow(PW_RENDERFULLCONTENT=2)`成功。
- 同EXEで3,000ms fade中に連続クリックし、クリックからキャプチャ完了まで **240.661ms**、即時画像と3.4秒後の静止画像の平均差分 **0.0**を確認。次の通常prevでは遷移中画面が第三画像とも第二静止画像とも異なり、one-shot抑制が残っていないことを確認（差分6.006484／76.526005）。
- 証拠：`.tmp/exe_regression_evidence_20261130_v24314/evidence.json`、`hmv_slideshow.png`、`click_skipped_immediate.png`、`click_third_settled.png`、`one_shot_transition_mid.png`。

### 配布ビルド・実EXE検証
- 最終`dist/png_viewer.exe`を更新：サイズ **224,490,830 bytes**、SHA256 `1d43846cbd01cc9a6bfed7e03312e38bfbaa24b99a4b352254487c2830521ab4`、更新 **2026-11-30 04:10:14 +09:00**。旧v2.43.12は`.tmp/png_viewer-v2.43.12-backup.exe`へ保存。ビルドログ：`.tmp/build-v2.43.14-isolated.log`。
- CArchive直接検証は`latest_explicit`／`timing_final`の2レコードとも合格。内部`APP_VERSION=v2.43.14`、`ANALYZER_VERSION=hmv-audio-15`、埋め込みコードSHA256一致、音声モジュール8種、soundfile／llvmlite DLLとVC runtime収録・実ロード成功、UPX無効を確認。証拠：`.tmp/exe_audio_package_v24314.json`、`.tmp/exe_audio_package_v24314_final_dist.json`。
- 隔離設定で実EXEを起動し、音声解析・HMV・slideshow・pause・resume・stop・通常closeのautomated gate **15/15合格**。82.6875秒のNPZは`complete=true`・201拍・BPM 144.927536・local anchor 14/14、pause／stopは通常pixmapとcontent delta 0.0、resumeでHMV演出再開、終了コード0。証拠：`.tmp/evidence_20261130_v24314_audio/analysis_evidence.json`。
- 実EXEの手動右送り・左送り差分はともに **81.532173**、通常終了コード **0**。証拠：`.tmp/evidence_20261130_v24314/exe_smoke.json`、`exe_0.png`〜`exe_3.png`。

---

## [v2.43.13] 2026-11-30

### 修正（スライドショー左上ズレ・クリックスキップ）
- `HmvEffectLayer._layout_items()`のsource／distortion／glitch／outline／glowを、transform origin周りのscaleによる左上への伸びを相殺する位置へ変更。2048×1536画像ではdisplay 896×672・`_image_scale=2.2857142857142856`でも、各itemのscene rectを`[0,0,2048,1536]`に維持。
- 遷移中のviewportクリックで現在の遷移を即時確定し、その操作で新しく開始した画像要求だけ次の遷移を抑制。抑制tokenを`(path, rot, request_id)`に限定し、同期cache・非同期decode・placeholder・stale result・decode失敗・別要求への取り消しで安全に消費または解除。

### 検証（Windows実Qt・offscreen）
- 回帰テスト4件を追加し、全スイート **252件成功**：Windows実Qt **49.024秒**、offscreen **46.584秒**。Windows click smokeは21 cycles・最大140.13ms・watchdog 0、neon smokeはopen 211.04ms・async builds 2・最大build 206.17ms・最大GUI gap 53.1ms・watchdog 0。offscreenの各最大値は100.79ms／242.56ms／37.93ms、いずれもwatchdog 0。
- Windows実Qtの独立probeで2048×1536のHMV source 5 itemがすべて`_fitted`と一致し、viewport中心誤差は最大 **1px**。`PrintWindow(PW_RENDERFULLCONTENT=2)`成功・白画面0。
- 同probeで3,000msのfade遷移中に左クリックし、**9.717ms**で`_anim_state=None`・次画像index 2・suppression token解除を確認。次の通常prevでは遷移が再開し、one-shot限定を確認。証拠：`.tmp/regression_evidence_20261130.json`、`.tmp/regression_20261130_hmv_layout.png`、`.tmp/regression_20261130_click_before.png`、`.tmp/regression_20261130_click_after.png`。

---

## [v2.43.12] 2026-11-30

### 修正（表示・操作応答・HMV限定）
- FullViewerのWindows実Qt viewportをrasterへ統一し、`QOpenGLWidget`経由の未描画白画面を排除。fit decodeは`QImageReader.setScaledSize()`へ渡す寸法を`KeepAspectRatio`で計算し、viewport比率による画像の横伸びを防止。
- 遷移中resizeで旧view transformが残り、画像が左上へ欠ける経路を修正。遷移中も現在のviewportからfit scaleと中心を即時再適用し、横長→縦長の切替後も中央配置を維持。
- HMV source可視化・reactive timer・beat pulse・effect snapshotをslideshow実行中だけへ限定。手動送りでは通常pixmapを表示し、slideshow開始時にsourceを再登録、pause／stopで通常pixmapへ復帰。
- metadata適用中の手動next／prev／seekを応答可能に変更。strict safetyでは新playlist確定まで旧一覧への手動遷移を禁止し、条件変更・再適用中も適用済み判定だけでは許可しない。`all`では従来どおり手動操作を許可。
- 新画像確定時にreactive prepareとtimer再準備へ明示的な新pathを渡し、同尺寸画像切替で旧pathのネオンassetが混ざる経路を防止。
- 破棄済みHMV effect layerへ遅延neon resultが到達する経路を遮断。pending loaderを追跡して`ready.disconnect()`し、stale keyとdisposed状態を両方で拒否。
- pause時に`_sync_reactive_timer()`を再評価し、再生中に始まっていたbeat pulse timerを停止。全22効果の実画面stressでpause後のpulse timer残存を検出して修正。

### 検証（Windows実Qt・offscreen）
- 全スイート **248件成功**：Windows実Qt **43.129秒**、offscreen **41.239秒**。Windows click smokeは21 cycles・最大154.87ms・watchdog 0、neon smokeはopen 202.77ms・async builds 2・最大build 198.73ms・最大GUI gap 54.83ms・watchdog 0。offscreenの各最大値は103.48ms／229.66ms／35.89ms、いずれもwatchdog 0。
- Windows実Qtの独立visual probeで手動next 12回・最大14.057ms、反復next 30回・最大10.892ms、freeze 0。手動状態のHMV source可視0・HMV表示item 0・reactive timer OFF、slideshow開始でHMV source可視、pause／stopで通常pixmap復帰を確認。
- 4 Windowサイズで表示aspect ratio **1.2857142857142858**、中心ずれ最大1px、白画面0。横長1152×896→縦896×1152の遷移中resize 3ケース・即時resize 9回＋settled 3回の全12観測でscale誤差 **0.0**、中心ずれ最大 **1px**、可視率最小 **0.9976798143851509**、白画面0、`PrintWindow(PW_RENDERFULLCONTENT=2)`全成功。
- 証拠：`.tmp/visual_evidence_20261129.json`、`.tmp/visual_probe_20261129_manual_initial.png`、`.tmp/visual_probe_20261129_transition_2_resize_1.png`。
- 全22効果を強度140で有効にした実音声stressは35.021秒・自動送り12回・reactive 2,124回・pulse 2,140回・render 2,146回。heartbeat最大532.177ms、freeze watchdog 0、18キャプチャ中白画面0・blank 0。pauseでreactive／pulse／slide timer全て停止、resumeで再始動、stopでも通常pixmapとtimer停止を確認。Working Set 256.32→780.63MB・ピーク817.75MB、Private 1,211.07→1,702.02MB・ピーク1,740.47MB。証拠：`.tmp/hmv_full_effect_stress_20261130.json`。

### 配布ビルド・実EXE検証
- 最終`dist/png_viewer.exe`を更新：サイズ **224,490,715 bytes**、SHA256 `22bdd3652b20cf1cb3a9f55bea184e949e656ad9cc6807d8d8b0982f0b06adb2`、更新 **2026-11-30 02:32:03 +09:00**。旧v2.43.11は`.tmp/png_viewer-v2.43.11-stale.exe`へ保存。ビルドログ：`.tmp/build-v2.43.12-isolated.log`。
- CArchive直接検証は`latest_explicit`／`timing_final`の2レコードとも合格。内部`APP_VERSION=v2.43.12`、`ANALYZER_VERSION=hmv-audio-15`、埋め込みコードSHA256一致、音声モジュール8種、soundfile／llvmlite DLLとVC runtime収録・実ロード成功、UPX無効を確認。証拠：`.tmp/exe_audio_package_v24312.json`。
- 隔離設定で実EXEを起動し、音声解析・HMV・slideshow・pause・resume・stop・通常closeのautomated gate **15/15合格**。82.6875秒のNPZは`complete=true`・201拍・BPM 144.927536・local anchor 14/14。pause／stopは通常pixmapとcontent delta 0.0、resumeでHMV演出再開、終了コード0。証拠：`.tmp/evidence_20261130_v24312_audio/analysis_evidence.json`とpause／resume／stop PNG。
- `PrintWindow(PW_RENDERFULLCONTENT=2)`による実EXE表示probeも合格。手動右送り・左送りの差分はともに **81.532173**、対象ウィンドウ内キャプチャ4枚、正常終了コード **0**。証拠：`.tmp/evidence_20261130_v24312/exe_smoke.json`、`exe_0.png`〜`exe_3.png`。

---

## [v2.43.11] 2026-11-29

### 修正（HMV同期・回帰統合）
- HMV解析結果の受諾判定をreactive offset込みの再生位置へ変更し、期待される通常進行とseekを区別して再優先解析。古い音声エラーで複数曲を送る経路をsource generation・path・errorごとに1回へ限定。
- BGMなしのpause/resumeでは波形同期のone-shot timer再開前にHMV schedulerを再設定し、pause前のdeadlineを破棄して再開時刻から再アンカー。
- FullViewer close時に解析結果・画像cache・表示Pixmap・overlayを解放し、既存のworker cancel/wait/deleteLater経路を維持。
- 局所beat trackingの戻り打ち数が想定上限を超えた場合は空グリッドを返すガードを追加し、解析方式を`hmv-audio-15`へ更新。STFT読込中にpriority rangeへ到達した時点で、読込済みprefixだけを平滑化・tempo推定・局所timeline構築して`complete=False`でcallback/cache。未解析frameを正規化やcache対象に含めず、その後STFT状態を維持して最終global解析を継続。
- PySide6ランタイムの`msvcp140.dll`、`msvcp140_1.dll`、`msvcp140_2.dll`、`vcruntime140.dll`、`vcruntime140_1.dll`を配布EXEのルートへ明示収録。

### 検証（実メドレー・同一独立参照）
- 89分実メドレーを最終コードの`hmv-audio-15`でcache無し再解析し、旧キャッシュ（region 525・11,198拍）と同一のlibrosa／transient参照で比較。長さ5,348.285秒・解析364.046秒・global BPM 130.4734・region 144・11,638拍。priority 1500秒の部分結果は69.126秒で`complete=False`として到達し、最終結果は`passed=true`。
- 1500秒：librosa中央誤差188.322→29.853ms（**84.15%減**）、p95 226.263→145.468ms（35.71%減）、50ms以内6/40→31/38（15.00%→81.58%）。transient中央61.417→122.029ms（98.69%増）、p95 209.127→214.042ms、50ms以内17/40→5/38。
- 3120秒：librosa中央誤差117.914→25.249ms（**78.59%減**）、p95 220.499→140.599ms（36.24%減）、50ms以内12/41→33/39（29.27%→84.62%）。transient中央106.712→110.034ms（3.11%増）、p95 257.959→262.193ms、50ms以内13/41→10/39。
- 5100秒（85分境界）：librosa中央誤差26.168→11.780ms（**54.98%減**）、p95 196.179→55.834ms（71.54%減）、50ms以内31/46→41/44（67.39%→93.18%）。transient中央353.050→403.424ms（14.27%増）、p95 2780.731→2762.518ms、50ms以内5/46→13/44。`snapshot()`は5099〜5105秒で旧134.167→157.197BPMへ遷移する一方、現行144.951〜144.831BPMを維持。5100秒は137.703→144.761BPMで、旧解析の境界遅延は解消。
- transient単独参照は半拍ずれ・取りこぼしを含むため、1500秒と3120秒のtransient悪化を保留事項として併記。安易な位相snapは採用せず、回帰テストと独立librosa参照を優先。
- 音声解析Aの回帰テスト24件・部分結果3件成功。P0/P1統合テストはoffscreen／Windows実Qtの双方で8件成功。全スイートはoffscreen **234件成功（40.387秒）**、Windows実Qt **234件成功（51.455秒）**。Windows click smokeは21 cycles・最大630.77ms・neon builds 0・watchdump 0、neon smokeはopen 376.92ms・最大build 227.98ms・最大GUI gap 197.06ms・watchdump 0。
- BGMなしpause/resumeを実Windows Qtで再検証。親MainWindow相当の設定済み`QWidget`・4枚の隔離画像・固定250ms間隔を使用し、開始1.25秒後`idx=2`、pause直後／pause後1.25秒／resume直後／resume後100msはすべて`idx=2`、resume後1.15秒は`idx=0`。timerはpause中停止、resumeで即時再始動し、`scheduler.mode=TIMER`・interval 250msを維持。`passed=true`。証拠：`.tmp/evidence_20261128/pause_resume_real.json`、`pause_resume_paused.png`、`pause_resume_resumed.png`。

### 配布ビルド
- 最終`dist/png_viewer.exe`を更新：サイズ **224,489,699 bytes**、SHA256 `1e8734c4f924af98320f61c35658d52ef035cf5e6528e5992f96d16e89b8cb79`、更新 **2026-11-29 15:39:03 +09:00**。CArchive直接確認で内部`APP_VERSION=v2.43.11`、VC runtime 5 DLLはEXEルート収録・元DLLとのSHA256完全一致。ビルドログ：`.tmp/build-v2.43.11-final.log`。
- 隔離環境で実EXEを起動し、automated gate **12/12合格**、通常`WM_CLOSE`、アプリ終了コード **0** を確認。82.6875秒の音声NPZは`complete=true`・201拍・BPM 144.9275・RMS 0.18565〜0.77950・onset最大1.0・local anchor 14/14、`import_diagnostics.log`空。波形同期・音声リアクティブは有効で、HMV作動後の静止画差分最大46.4032・変化サンプル128。証拠：`.tmp/evidence_20261129_final_exe/analysis_evidence.json`、`carchive_verification.json`、MainWindow／FullViewer／設定／再生後FullViewerのPNG。
- probeラッパーのstdoutをUTF-8へ変更し、cp932絵文字エラーは解消。最小化復元と50%未満の縮小guardも追加したが、再実行では`1218×972→199×34`への縮小をguardが検出して安全停止（アプリ終了0・probe終了1）。初回の12ゲート合格を主証拠とし、再実行の45秒反復キャプチャ・slideshow判定・通常クローズ判定は未確認として保留。証拠：`.tmp/evidence_20261129_final_exe_repeat/repeat_verification.json`。波形同期の拍タイミング厳密成立は静止画差分からは主張しない。

---

## [v2.43.10] 2026-11-29

### 修正（追加指示 第9弾）
- BGM／voiceの既定フォルダをアプリ直下に自動作成し、未指定・空はそこへ解決。存在しない設定パスは音楽なしとして静かに扱い、BPM自動検出やHMV開始時のエラーダイアログを防止。
- 音楽同期パルスの拡大起点をcenter／top／bottom／left／rightから選択可能に変更。既定はcenterとし、FullViewerの画像確定時とHMVの演出適用時に原点を再設定。
- 配布EXEの音声解析import失敗を握りつぶさず、`import_diagnostics.log`へ例外内容とtracebackを記録。`soundfile`、`_soundfile_data`、`llvmlite`のDLLを明示収録し、UPXを無効化。解析calibrationでNumPyを参照前にimportする順序も修正。
- メドレーの固定BPM外挿を局所tempo／phase mapへ置換し、曲境界の再アンカーと局所kick gridを追加。15秒の前文脈＋120秒の先行範囲をseek優先解析し、解析範囲をキャッシュ。EOFまで読んでから1回返す方式を改め、優先範囲の特徴量と拍グリッドを部分結果としてGUIへ先行供給。部分結果でも最終結果を保持して置き換え、再生位置が実際の特徴量カバレッジから外れたseekは再優先解析する。再解析中は前回グリッドをフォールバックとして使用。
- FullViewer表示中のメタデータ先読みを再開し、待機理由と処理件数を表示。先読み完了結果を保持してフィルター済み playlist を再適用し、voice増幅処理をGUIスレッドから分離。

---

## [v2.43.9] 2026-11-28

### 修正（追加指示 統合版・第7弾＋第8弾）
- BPM自動検出とHMV解析に方式版を持たせて旧キャッシュを無効化し、librosa参照テンポからHMVの拍グリッドを補正。
- 明示的なSFWタグがない画像は未分類へ統一し、SFWのみ・NSFWのみ・交互の各経路から除外。「すべて」は従来どおり未分類も含めて表示。FullViewerとメインウィンドウのグリッドへ即時反映。
- 切り替えパルスを35msで1.100、その後τ=90msで減衰する決定曲線へ変更。切り替え以外の毎拍にも同じ曲線を適用するON/OFFを追加し、遷移中の二重掛けを防止。
- EDMのキック／拍ズーム、応答曲線、glow、カラー切替を強化し、読みやすさガードの下限を0.8へ変更。エフェクトを全部同時またはスライドごとに1つずつ順番へ切り替えるモードを追加。

### 修正（追加指示第7弾・未適用指摘の棚卸し）
- ランダム音声は新規スキャン時と連続再start時にcycleを進め、1サイクル内の重複と隣接リピートを防止。実4曲・20スキャンで初曲4種類、隣接リピート0件を確認。
- 画像領域のホバー説明・シーン説明・ボタンツールチップが0件であることを実画面で確認。音声解析の黒い初期化ボックスは生成・表示されず、進捗は画像外ステータス欄へ表示。
- エフェクト設定を2列11行のcompact gridへ変更し、「全てON」「全てOFF」を追加。実クリックで0件→22件、強度保持を確認。EDMカラー切替とEDM強化のtoggleを分離し、旧設定を新キーへ移行。
- グリッドはセル高をthumbnail+30、配置間隔を4pxとして行間を確保。実フォルダ39,358件・DPR1.25・5列で先頭／中間／末尾のoverlap 0件を確認。
- 波形同期中の遷移を「通常の長さ」「最大80msへ短縮」「アニメなし」から選択可能にし、設定を永続化。再生速度変更時のmedia clock再アンカーと拍timerの速度補正を追加。
- 遷移中はHMV effect layerとP2 rendererの描画をsuspendして旧画像側を隠し、終了後に新sourceを即時描画。連続フレームで遷移中のeffect source不在、完了後の新source復帰を確認。

### 修正（BPM推定）
- 長尺EDMで低速な低域energy modulationを拍と誤認し、実テンポの半分へ落ちる問題を修正。onset間隔の最頻クラスターをBPM候補へ追加し、短い合成音声では従来推定へフォールバック。
- onset間隔候補が選ばれた場合は低域ピークのmedian周期補正で上書きしないよう変更。`ANALYZER_VERSION`を`hmv-audio-5`へ更新。
- 実曲4曲の補正後BPMは143.5547／143.5547／143.5547／129.1992、整数は144／144／144／129で、独立参照librosa値と一致。補正前HMVは144.9275／144.9275／144.9275／130.4734だった。v2.43.8の「実音声78.83BPM、config 79、送り間隔3037ms」は誤りで、v2.43.9で訂正する。

### 検証
- 実曲VOL27の20〜110秒、波形同期／EDMの4条件を統合再測定。波形同期ON（80ms設定）はEDM OFFが遷移7回・completion平均112.190ms／最大164.334ms、EDM ONが平均140.237ms／最大197.839ms。波形同期OFF（350ms設定）はEDM OFFが平均392.262ms／最大426.307ms、EDM ONが平均396.575ms／最大427.372ms。EDM ONは検出kick 19件のうちeligible 16件を全て描画し、fallbackは21件。波形同期OFFのEDM ONはeligible 12件を全て描画し、fallbackは16件。
- 同一画像・遷移外ROIのフレーム差分平均は、波形同期ONがEDM OFF 7.166055／EDM ON 9.568556、波形同期OFFがEDM OFF 9.118927／EDM ON 10.065235。scale peakはEDM ONが1.178329／1.173544。EDM有効時は意図した効果差分が増えるため、この数値だけで背景漏れの有無を判定しない。
- エフェクト順番モードはkick_pulse→glow→beat_zoom→kick_pulseのactiveが1つずつ。scaleは1.076017→1.000000→1.057013→1.076017、隣接画面差分は32.450462／26.114658／11.229485、0→3の差分は0.000000。毎拍pulse、遷移中拍、4拍送り、二重掛け防止は回帰テストで確認。
- SFW／NSFW厳格フィルターを実PNG6枚（SFW2／NSFW2／unknown2）で検証。再起動時・即時切替・grid・4回ループ選出で対向区分・未分類の混入は0件。「すべて」は未分類2枚を含む6件を維持。
- `requirements.txt`固定のPython 3.10.6一時venvで全185件成功：offscreen 13.133秒、Windows実Qt 25.343秒。Windows click smokeは21 cycles、最大1111.74ms、neon builds 0、watchdog 0件。offscreenは最大139.34ms。ネオン有効smokeはWindowsがopen 505.53ms／最大build 248.05ms／最大GUI gap 270.13ms、offscreenがopen 248.70ms／最大build 235.61ms／最大GUI gap 28.82msで、いずれもwatchdog 0件。Windowsの最大値は既知の外れ値として残す。
- 実UI証拠：grid overlap 0、tooltip 0、effect controls 22・11行・2列、全OFF/全ON 0/22、ランダム初曲4種類、未解析曲の解析中7フレームで初期化ボックス0件。
- `python -m py_compile`、`pip check`、`git diff --check`を通過。アクティブな変更・未追跡16 Pythonファイルへの直接セキュリティスキャンはfindings 0件。
- 最終EXEはEDM有効・波形同期有効・pulse 350msで、隔離`LOCALAPPDATA`／`APPDATA`／BGM／画像フォルダから実起動。FullViewerとMainWindowを`PrintWindow`で連続キャプチャし、JSON manifest参照分は各160フレーム、実測サンプリング6.6412fps（目標80ms間隔）、HMVボタン差分2.649078を記録。FullViewer→MainWindowの順に通常`WM_CLOSE`し、終了コード0。共有frameディレクトリには前回runの未参照ファイルが残るため、集計はmanifest参照分のみを使用。
- EDM ONの背景漏れ、kick／beat_zoom／glowの見え方、350ms決定曲線の知覚は自動数値で合格判定しない。ユーザーによるコンタクトシート・実画面の目視判断を最終ゲートとして残す。

### 配布ビルド
- 公開`dist/png_viewer.exe`をv2.43.9へ更新。CArchive entry名 `png_viewer`、marshalコード長 **1,506,838 bytes**、内部版 **v2.43.9**、サイズ **186,479,985 bytes**、SHA256 `c30b66d01d993807c2d0472726266197a0867852452e6d81029712c1afed099b`。CArchiveの実行時はPython 3.13.12で、コード検証も同じPython 3.13.12で実施。
- 隔離した`LOCALAPPDATA`／`APPDATA`／画像フォルダでMainWindowとFullViewerを起動し、EDM／波形同期連続キャプチャ、HMV作動、通常クローズ終了コード **0** を確認。旧v2.43.8 EXEは`final_build/png_viewer_v2.43.8_before_v2439.exe`へバックアップ済み。

---

## [v2.43.8] 2026-11-27

### 修正（スライドショー激重対策）
- 実Windows Qtの画像viewportを`QOpenGLWidget`へ変更し、offscreenテストでは従来のraster viewportを維持。OpenGL import不可時もrasterへ戻る。
- HMV effect layerとP2 rendererへsource pixmapとrectを同時設定し、スライドごとに発生していた効果再生成を118回から59回へ削減。
- ネオン輪郭・発光をGUIスレッド外の`QThread`で生成。workerは`QPixmap`を作らず`QImage`を生成・LRUキャッシュ・通知し、GUIで`QPixmap.fromImage()`へ変換する方式へ変更。同一assetのpending重複を抑制し、stale resultを拒否、終了時はcancel/waitする。
- 次画像のフル解像度decode、ネオン、オーバーレイ合成を先読み。前方slideshowでは次画像だけを先読みし、遷移中は先読みを遷移終了50ms後へ遅延して描画・texture upload・workerの競合を低減。
- レビュー修正として、オーバーレイsignatureへファイルrevisionと評価状態を追加し、合成済みオーバーレイを使うネオン先読みのidentityを修正。固定フィルターのループ端、逆再生端、ランダムサイクル端の先読み漏れを解消し、クローズ時のprefetch／anim／reactive timerを停止する。
- スライドショーreactive intervalを33msから16msへ変更。非stripe遷移の旧画像canvasは長辺1600pxへ制限し、4K全寸canvasの繰り返し生成を回避。
- 実測で効果解像度640/768、distortion bands32/48、`DeviceCoordinateCache`、`FullViewportUpdate`、base変換の高速化は有意な改善がないため採用せず、既存の画質設定を維持。

### 修正（遷移実時間・ビート同期）
- `_anim_step()`の公称timer interval加算を`time.perf_counter()`の実経過時間へ変更。350ms設定の遷移はレビュー後180秒測定で平均360.706ms、最大574.197msとなり、59回中56回が±20%範囲内。3回の範囲外は残存事象として報告する。
- `_schedule_next_beat_slide()`のHMV解析時returnを削除。波形同期ONなら解析済みの実ビート時刻からone-shot timerを送り、デコード・効果・オーバーレイは先読みで完了させる。
- beat同期timerを`PreciseTimer`へ変更し、早期発火時はdue-timeで再スケジュールして二重送信を防止。
- `QMediaPlayer.position()`の生値へmonotonic補間とplayback rateを加え、再生速度・pause・seek後の音声時計を補正。
- BPM固定モードでは検出BPMをconfigへ自動反映し、実行中のslideshowを再同期。実音声78.83BPMがconfig 79、送り間隔3037msへ反映されることを確認。

### 修正（全パラメーターのマウスホイール無効化）
- `QSpinBox`、`QDoubleSpinBox`、`QSlider`、`QComboBox`を対象とするアプリ共通event filterを追加。wheel値を変更せず、親`QScrollArea`の縦／横scrollbarへ渡す。クリック・キーボード・コンボ候補listのスクロールは維持し、画像ビュアーのwheel zoomは対象外。
- 実画面在庫はMainWindow（Spin 4／Double 4／Slider 1／Combo 4）、SettingsDialog（4／2／22／3）、FullViewer（1／0／1／0）、HmvVolumeEffectPopup（0／2／25／2）、DetailedSearchPopup（4／4／0／0）、PanelWidthDialog（2／0／0／0）、LogoAdjustDialog（0／3／4／0）。全画面・全4種を回帰テスト。

### 検証
- `python -m unittest discover -s tests -p "test_*.py" -v`：offscreen **158件成功（11.547秒）**、Windows実Qt **158件成功（17.399秒）**。初回Windows全テストでは`test_animated_toggle_supports_mouse_keyboard_focus_and_animation`が1件だけ`animation position=0.0`で失敗したが、単独実行と全スイート再実行で成功した。
- Windows実Qtのクリックsmokeは21 cycles、最大639.69ms、ネオン生成0回、watchdog 0件。offscreenは21 cycles、最大133.53ms、ネオン生成0回、watchdog 0件。ネオン有効smokeはWindowsでopen 427.6ms／最大build 244.0ms／最大GUI gap 202.46ms、offscreenでopen 181.23ms／最大build 166.28ms／最大GUI gap 23.92ms、いずれもwatchdog 0件。
- レビュー後・最終precise heartbeat 180秒：実効FPS **62.25**、reactive FPS **58.65**、最大GUI停止 **393.77ms**、watchdog dump **7件**。59枚・11,205 paints、view paint平均1.335ms／p95 1.736ms／最大81.577ms、効果再生成59回（平均12.318ms）、ネオンworker 52回（平均249.513ms／最大370.169ms）。
- 遷移実時間は平均 **360.706ms**／最大 **574.197ms**、59回中56回が280〜420ms以内、3回が範囲外。拍→送りは平均 **42.092ms**／最大 **232.509ms**、拍→遷移開始は平均 **43.575ms**／最大 **230.58ms**。RSS最大1049.18MB、private bytes最大1555.83MB、threads最大53、scene items最大107。残存する最大停止・watchdog・3外れ値はA/B双方に同種のnative stallがあり、レビュー修正で増えたものではない。
- 固定BPM最終20秒：検出78.83BPM→設定79BPM、実効FPS 62.79、reactive FPS 60.34、最大GUI停止137.06ms、watchdog 0件。遷移7回は平均350.549ms／最小340.789ms／最大353.014ms。
- 同一シーンの実画面Capture比較：OpenGL/rasterとも1200×888。midpointの平均channel差 **0.372814/255**（p95=1、16超比0.00422767、最大116）、settledは **0.198325/255**（p95=0、16超比0.00422579、最大116）。大きな色・縦横比差なし。
- `python -m py_compile`、`pip check`、`git diff --check`を通過。アクティブな変更15 Pythonファイルへ直接適用したセキュリティスキャンはfindings **0**、全26 Pythonファイルの広義走査もfindings **0**。

### 配布ビルド
- 初回ビルドは不要なML依存まで収録され、CArchive TOCの4 GiB offset上限を超えて失敗。`png_viewer.spec`で`torch`、`torchvision`、`torchaudio`、`transformers`、`tensorflow`、`onnxruntime`、`bitsandbytes`を除外して再ビルドした。`librosa`、`soundfile`、`scipy`、`sklearn`、`numba`、`soxr`、`audioread`と合成音声のBPM解析は収録後も成功。
- 公開`dist/png_viewer.exe`を更新。内部版 **v2.43.8**、埋め込みfilename `png_viewer.py`、CArchiveのmarshalコード検証成功、サイズ **186,467,013 bytes**、SHA256 `905dcd7c66f8cc66e256509e78ae25a0b117a145c2a806586f3212a613926eaa`。
- 隔離した`LOCALAPPDATA`／`APPDATA`／画像フォルダでMainWindowとFullViewerを起動し、Right移動の平均画素差 **67.515245**、Left戻り差分 **0.000000**、応答停止0回、通常クローズ終了コード **0** を確認。

---

## [v2.43.7] 2026-11-27

### 修正（画像上表示の排除・音声連動・ランダム再生）
- 音声解析の進捗を画像中央の`InitializationWidget`からシークバー下のステータス欄へ移し、読み込み中・読込失敗・メタデータ待機・終端・音量表示も画像領域外へ分離。FullViewer内のシーン説明とボタンのツールチップを除去。
- `_sync_reactive_timer()`と`_reactive_step()`を解析結果への依存から切り離し、解析未完了中もmedia positionからbeat/bar/phaseを生成するfallbackで演出を継続。実解析結果への移行時に一時効果とdirectorをreset。
- `_stop_ss()`でのBGM/音声indexとrandom cycleの破棄をやめ、再start時は前回pathと同じならcycleを1曲進めるよう変更。同一FullViewer内の連続再再生で毎回同じ曲へ戻る経路を解消。
- `EffectControl`をtoggle＋強度値の1行目、strength sliderの2行目へ再構成。config key、信号、強度範囲、操作は変更なし。

### 検証
- 実BGM 4曲を各120秒へ切り出し、Windows実Qtで解析前後の描画を計測。解析中もreactive timerがactiveでsource scaleが12サンプルすべて変化、解析後は12フレームすべて異なる描画hash。解析時間**1.386秒**、キャッシュmiss。
- 同一FullViewerでstop→startを5回実行し、選曲は4曲すべてが出現、連続同一曲**0回**。シーンツールチップ・ボタンツールチップとも**0件**、EffectControlは`QVBoxLayout`の2行（toggle y=10、slider y=48）。
- `python -m unittest discover -s tests -v`：offscreenで**127件成功**。Windows実Qtのクリックsmokeは21 cycles、最大**318.48ms**、watchdog**0件**。ネオン有効時の初回表示**393.11ms**、最大生成**206.60ms**。
- `.tmp/smoke_v2430_integration.py`：Windows実Qtで全項目成功。実解析からのKick/Beat、24帯域spectrum、24フレームの描画変化、Drop複合効果、3周分のランダム音声、解析失敗後の継続・再試行を確認。
- 公開`dist/png_viewer.exe`をv2.43.7へ更新。実画像2枚のFullViewer往復、画像外への解析ステータス、音声連動24フレームすべての描画変化、応答停止0回、正常終了を確認。内部版**v2.43.7**、サイズ**167,541,718 bytes**、SHA256 `4f8e90c1e764d66b037ac7acca217c4536c9c7accaa3e2504c1739eb4aaab5e8`。

---

## [v2.43.6] 2026-11-26

### 修正（ネオン両方有効時の応答性・回帰テスト）
- ネオン輪郭・発光を両方有効にした実画像でGUI停止を再現し、停止経路は`_build_neon_pixmaps()`内のpixel mask、blur、4フレームtintの同期生成であった。
- `_neon_mask()`の4近傍判定と`_blur_alpha()`のseparable box blurをNumPyへ移し、`_tint_mask_series()`で4フレームの色付けを一括生成。輪郭のみ／発光のみの選択生成は維持。
- `OverlayManager`を`QObject`化し、オーバーレイ保存を250msのsingle-shot timerへ集約。`_lock_settings()`の待機上限を3秒へ短縮し、`_PixmapLoader.run()`の不要な`QImage.copy()`を除去。
- FullViewer遷移の現行実装は既に`KeepAspectRatio＋中央寄せ`であり、旧版候補の`IgnoreAspectRatio`は存在しなかった。サイズ差のある実画像往復を恒久テストへ追加し、遷移コードは不要に変更しない方針とした。

### 検証
- 実プロファイル設定の複製＋ローカル実画像（512×768、1024×1024、768×512）をWindows実Qtで実行。ネオン両方有効の初回表示**308.983ms**、生成**184.103ms**、GUI heartbeat gap最大**581.247ms**、watchdog**0件**。
- 512×768と1024×1024をfade 350msで4往復。アニメーション中・終了後のitem rectと旧画像canvasの比率がすべて正常で、伸びの再現**0回**。
- `python -m unittest discover -s tests -p "test_*.py"`：Windows実Qt／offscreen双方で**125件成功**。候補1〜5、H-4、H-6、品質キャッシュ移行、ネオン有効応答性、遷移比率を恒久化。
- `.tmp/smoke_v238.py`と`.tmp/smoke_v238_6.py`〜`9.py`：Windows／offscreen双方で全項目成功。`py_compile`、`security_check.py`、`pip check`も通過。
- 公開`dist/png_viewer.exe`をv2.43.6へ更新。実プロファイル設定の複製＋ローカル実画像2枚でネオン輪郭・発光両方有効、fade 350msの前後移動を実行し、応答なし**0回**、正常終了コード**0**を確認。内部版**v2.43.6**、サイズ**167,545,741 bytes**、SHA256 `798ec31d33129cb67b2f0532fe4e99f18fc8c57a30cc52c5fc7c20f489de7c7a`。

---

## [v2.43.5] 2026-11-26

### 修正（FullViewerフリーズ・残指摘）
- 実プロファイル／キャッシュの複製、39,386枚の実フォルダ、実対象画像のダブルクリックでフリーズを再現。全スレッドstackの停止先は`hmv/effects.py::_tint_mask()`から`_build_neon_pixmaps()`へ至るGUIスレッドの同期描画であった。
- 輪郭・発光の設定を`HmvEffectLayer`へ先に渡し、両方無効ならネオンpixel mapを生成しないよう変更。輪郭のみ／発光のみも選択生成。`_tint_mask()`はNumPyへ置き換え、従来の色とalphaを維持。
- LoRA統計の内側ループへキャンセル確認を追加し、古い解析が長い照合処理を続けないよう変更。
- detached loaderの保持・自然終了後の削除を共通helperへ統一し、click prefetchの二重後始末を防止。
- 品質キャッシュの名前変更・移動時はディスクとメモリを合流してからold keyをnew keyへ移行し、unrelated項目と旧キー残りを解消。

### 検証
- 同一実プロファイル・キャッシュ・画像でのダブルクリック：修正前は表示まで**16,273.58ms**、watchdogは**3.037秒**で`_tint_mask()`を捕獲。修正後は10回すべて成功し、初回**266.06ms**、cycle最大**266.06ms**、cycle内GUI gap最大**166.61ms**、ネオン生成**0回**、watchdog**0件**。
- `python -m unittest discover -s tests -p "test_*.py"`：Windows実Qt／offscreen双方で**114件成功**。
- 恒久`tests/test_click_freeze_smoke.py`：初回シングルクリック、同一4K画像へのダブルクリック20回、フォルダ切替直後を検証。Windows／offscreen双方で21 cycles成功、最大**476.56ms／449.30ms**、ネオン生成0回、watchdog 0件。
- `.tmp/smoke_v238.py`と`.tmp/smoke_v238_6.py`〜`9.py`：Windows／offscreen双方で全項目成功。
- C-1／H-1〜H-6／Mediumの最終probe、lifecycle smoke、thumbnail／preview staleness、MetaCache peek、`py_compile`、`security_check.py`、`pip check`を通過。
- 公開`dist/png_viewer.exe`をv2.43.5へ更新。実プロファイル複製＋39,386枚の実フォルダでWindows実Qtのダブルクリック20回を実行し、全20回成功、hung判定0件、最大表示**1,369.14ms**、最大安定**2,336.75ms**、正常終了を確認。内部版**v2.43.5**、サイズ**167,543,685 bytes**、SHA256 `d979bc377fd091407768e03a896c8a772edef13544f0afb43c1f3b8e98f9a142`。

---

## [v2.43.4] 2026-11-26

### 修正（データ消失・同名上書き）
- ファイル名変更・切り取り移動で評価、品質キャッシュ、オーバーレイ設定のパスキーを移行。
- 変更後の名前をbasenameへ正規化し、同名ファイルの上書きを拒否。
- クリップボード貼り付けとオーバーレイ一括出力で同名ファイルを連番化し、既存ファイルを保持。
- 破損した評価・品質キャッシュは空辞書へ戻す前に`.corrupt`ファイルとして保存。

### 検証
- Medium再現probe：修正前 v2.43.0 は0/10件、修正後は10/10件成功。

---

## [v2.43.3] 2026-11-26

### 修正（ワーカー終了・所有権）
- SettingsDialogのBPMワーカーは3秒待っても終了しなければdetachして保持し、Running QThreadの`deleteLater()`を避ける。
- LoRA統計の再解析は実行中の多重起動を禁止し、世代番号とキャンセルフラグで古い結果を破棄。
- MainWindow終了時は主要ワーカーの終了を上限付きで待ち、MetaCacheの保存と解放を安全化。
- FullViewerのdecodeワーカーは`terminate()`を使わず、キャンセル＋引退＋自然終了後の削除へ統一。

---

## [v2.43.2] 2026-11-26

### 修正（キャッシュ読み込みの安全性・PNGメタデータ）
- 旧`meta_cache.pkl`をunpickleせず`.pkl.disabled`へ退避し、`pickle`依存を除去。
- PNGの`zTXt`／`iTXt`展開を最大16MBに制限。途中で切れたデータや上限超過は空のテキストとして扱う。
- `parameters`をUTF-8の`iTXt`として保存し、日本語のround-tripを保持。

---

## [v2.43.1] 2026-11-26

### 修正（画像クリックの応答性・キャッシュ整合性）
- 画像キャッシュをファイルサイズとミリ秒以下の更新時刻で識別し、差し替え後のサムネイル・プレビュー・FullViewerキャッシュが古い画像を返さないよう変更。
- クリック時のプレビューとFullViewer先読みで発生していた二重デコードを整理し、選択変更ごとの世代ガードで古い読み込み結果が新しい選択を上書きしないよう変更。
- MetaCacheの保存時はロック内でスナップショットだけを取り、シリアライズとアトミック書き込みをロック外へ移動。
- サムネイル一括生成をキャンセル可能な1タスクへまとめ、クリック読み込みを優先できるよう変更。キャッシュ整理の`processEvents()`を除去。

---

## [v2.43.0] 2026-11-26

### 大改修（HMV — Cyber Intense Music-Driven Enhancement）
- 曲全体をストリーミングFFTで事前解析し、`QMediaPlayer.position()`を基準に Kick／Sub Bass／Bass／Mid／High／Onset／Beat／BPM／Bar／Build-up／Drop／Breakdownを補間。再生速度・seek・pause中も媒体位置と同期。
- Audio Spectrumは実FFTから対数周波数の24帯域を抽出し、解析結果・ディスクキャッシュ・スナップショへ保持。未解析時のみ従来の集約帯域fallbackを使用。
- Drop判定をエネルギー変化、低域上昇、Onset密度、拍位置、持続時間、ヒステリシス、クールダウンの組み合わせへ変更。単発音量ピークだけではDropにしない。
- 全22効果へ独立したON／OFFと0–200%強度を追加。Bass Shockwave、RGB Glitch、Audio Spectrum、Particle Burst、Laser Sweep、Warp Tunnel、Energy Ring、Electric Arc、Prism Distortion、Vortex、Scanline、Energy Aura、Beat Flashを実装。
- Kick同期パルスと遷移パルス、Line RippleとDistortion Rippleを分離。通常再生の反応、Dropの複合発火、可読性guard、フラッシュ16%上限、画像縦横比維持を調整。
- 音量ポップアップと設定タブへ22効果controlを統合。アニメーション付きトグルはキーボード・フォーカス・アクセシビリティ対応、複数選択は通常チェックボックスを維持。旧ripple設定は両効果へ独立移行。
- 実処理量のみで進捗を更新する7段階の初期化へ変更。音声、解析、効果、メタデータ、現画像、先読み、再生の完了・失敗を個別表示。
- Beat／Bar同期とtimer fallback、先読み、load／display分離、seek再基準化を実装。画像・音声のランダム周回を1周内で重複なしへ変更。
- 左右クリック、左右矢印キー、前へ／次へボタンによる画像移動を追加。Ctrl／中クリック右クリックで従来コンテキストメニューを利用可能。
- 再生位置カーソルで重複イベントとseek burstを防止し、逆行seek・曲変更・解析失敗後の再試行・ワーカー解放を安全化。P2の画像生成は最長896pxに制限しつつ、表示サイズと縦横比は維持。

### 検証
- `python -m unittest discover -s tests -p "test_*.py"`：105件成功。
- `.tmp/smoke_v2430_integration.py`：Windows／offscreen双方で全項目通過。実音声解析、24帯域FFT、Drop複合効果、可読性、600フレームの描画安定性（平均 **25.52ms／24.81ms**、描画アイテムは有界）、初期化、失敗後再試行、移動、ランダム周回、縦横比を確認。
- `.tmp/smoke_v2425_reactive.py`：Windows／offscreen双方で全項目通過。従来の音量・音声・preset・tag・glow・outline・warp・ripple・flashを確認。
- `.tmp/v223_regression.py`：Windowsで25件成功・既存skip 1。offscreenは全画面復元後のX座標に2px差が出る既存2件のみ失敗・skip 2で、新規回帰はなし。
- `python -m py_compile`、`python -m pip check`、`security_check.py`、`git diff --check`：通過。

---

## [v2.42.16] 2026-11-26

### 修正（HMV大改修前の安全性・堅牢性）
- HMVタグ候補ワーカーはダイアログ終了後に参照しないよう、所有権と完了時の後始末を分離。途中でダイアログを閉じてもワーカーを安全に終了・解放できるように変更。
- HMV条件で0件になった場合、タグ条件だけを解除し、SFW／NSFW安全性モードは維持するように変更。安全性条件だけでは0件の場合も、フィルターを緩めず待機・エラー表示へ移行。
- 有効な現在の `settings.json` では、削除済みの `language`／`thumb_cache_dir` を旧設定から復元しないように変更。破損時の復元は従来どおり継続。

### 検証
- `tests/test_pre_hmv_fixes.py` を追加し、設定削除の尊重、破損時の復元、ワーカー後始末、安全性モード保持を確認。

---

## [v2.42.15] 2026-11-26

### 修正（設定消失の最終競合対策）
- 移行完了後の有効な `settings.json` は現在値を正とし、直前排・legacy を常時再マージしないように変更。他プロセスやユーザーが削除したトップレベル／ネストキーを起動時に復活させない。
- 起動時 snapshot の更新時刻を記録し、現在設定の破損・欠落時は snapshot を土台に、直前排が snapshot より新しい場合だけ復元元を重ねるよう変更。古い直前排による保存済みお気に入りの消失・削除項目の復活を防止。
- `favorites` は snapshot または現在値にキーがなくても3方向合流。外部削除を観測する前の新規追加、キー不在状態での複数プロセス並行追加でも、削除済み項目を復活させず新規追加を両方保持。
- `MainWindow._favorites` は `_cfg` の最新リストを直接参照する property へ統一。外部追加・削除の再同期後も UI 操作が古いリストを参照しない。

### 検証
- `.tmp/smoke_v238.py` に、有効な現在設定の削除尊重、外部追加リストの参照同期、favoritesキー削除後の新規追加、削除未観測時の新規追加、キー不在baselineの並行追加、古い直前排との保存済み追加／削除を追加し、offscreen／Windows双方で全件通過。
- 既存のHMV・音声・安全性回帰を最終コードで再実行。HMV／音声／EDMはoffscreen／Windows双方、安全性A/Bは双方で全項目通過。実MP3／WAVの同時再生とWindows既定出力のpeak **0.586178**、一時停止・再開・停止も確認。
- `.tmp/v223_regression.py` はWindowsで25成功・既存skip 1。offscreenは全画面復元後のX座標に2px差が出る既存2件が失敗するが、修正前の v2.42.12 バックアップでも同一差分を確認済み。今回の設定変更による回帰ではない。
- FullViewerの保護対象 `_build_ui`・`_update_music_button`・`_toggle_music`・`_stop_music` はAST比較で変更なし。
- 最終コードレビューで「新たな重大問題なし」。`python -m py_compile`、`python -m pip check`、`security_check.py`、`git diff --check` 通過。
- 配布 `dist/png_viewer.exe` を v2.42.15 へ更新。内部版数 **v2.42.15**、サイズ **167,386,189 bytes**、SHA256 `fb806487ca36da94f448c48ff57d052e6dc7c77fb943d81358670c122b2569b5`、MD5 `ea08c36ffd78e9bf2b235f95f754f4c6` を確認。隔離起動、legacy設定移行、BGM 4曲（193,858,016 bytes）／voice 1件（690,280 bytes）のポータブルパス移行も通過。

---

## [v2.42.10] 2026-11-26

### 修正（設定の3方向合流）
- フル設定の保存は、現在値への欠落トップレベル事前補完をやめ、起動時スナップショットからのローカル差分だけを適用。他プロセスが後から削除した未変更キーを復活させない。
- 現在の `settings.json` が破損・欠落した場合は、起動時スナップショットを土台に legacy・直前排の新しい値を重ね、最後にローカル差分だけを適用。古いスナップショットが新しい復元元値を上書きしない。
- `favorites` は現在値・起動時値・ローカル値の3方向で合流し、複数プロセスが別々に追加したお気に入りを両方保持。ローカルで削除した項目は復活させない。

### 検証
- `.tmp/smoke_v238.py` に、外部トップレベル削除の保持、current欠落時の新しい復元元値保持、同一baselineの2プロセスによるお気に入り並行追加を追加し、offscreen／Windows双方で全件通過。
- 既存のHMV・音声・安全性回帰をoffscreen／Windows双方で再実行し、全項目通過。実MP3／WAVの同時再生とWindows既定出力のpeak **0.573180**、一時停止・再開・停止も確認。`.tmp/v223_regression.py` は25成功・既存skip 1。
- FullViewerの保護対象 `_build_ui`・`_update_music_button`・`_toggle_music`・`_stop_music` はAST比較で変更なし。
- `python -m py_compile`、`python -m pip check`、`security_check.py`、`git diff --check` 通過。

---

## [v2.42.9] 2026-11-26

### 修正（設定保存の最終競合対策）
- 合流・移行の書き込み失敗時の保留状態を、失敗時点の現在設定と目標設定の差分へ変更。再保存時に他プロセスが後から削除・変更したネスト値を復活させず、失敗時に不足していたキーだけを補完する。
- 現在の `settings.json` が欠落している状態での部分保存も、legacy・直前排のネスト辞書を再帰的に保持するように変更。
- 起動時に存在しなかった新規ネスト辞書へ、複数プロセスが別々のサブキーを追加した場合も、後保存側が先保存側のサブキーを上書きしないように変更。

### 検証
- `.tmp/smoke_v238.py` に、合流失敗後の外部ネスト削除保持、current欠落時の部分ネスト保存、baselineに存在しない新規ネスト辞書の2プロセス並行追加を追加し、offscreen／Windows双方で全件通過。2プロセス競合はさらに3回繰り返して全件通過。
- 既存のHMV・音声・安全性回帰をoffscreen／Windows双方で再実行し、全項目通過。実MP3／WAVの同時再生とWindows既定出力のpeak **0.586178**、一時停止・再開・停止も確認。`.tmp/v223_regression.py` は25成功・既存skip 1。
- FullViewerの保護対象 `_build_ui`・`_update_music_button`・`_toggle_music`・`_stop_music` はAST比較で変更なし。
- `python -m py_compile`、`python -m pip check`、`security_check.py`、`git diff --check` 通過。

---

## [v2.42.8] 2026-11-26

### 修正（設定復元の耐性）
- 読込後に `settings.json` が破損・欠落した場合も、フル設定の再保存で保持していた全キーを復元。トップレベルキーが欠けた有効なJSONからも、起動時スナップショットの欠落キーを補完する。
- legacy・直前排・現在設定の合流をネスト辞書まで再帰的に実施し、同じプリセット／系統辞書内のサブキーを復元元ごとに失わないようにした。現在設定の値を最優先する。
- 合流または音声パス移行の書き込み失敗時は、不足キーだけを次回保存で補完する保留状態を持たせた。再保存時に他プロセスの更新値を古いスナップショットで上書きしない。

### 検証
- `.tmp/smoke_v238.py` に、読込後破損・ファイル欠落・トップレベル欠落の復元、合流書き込み失敗後の外部値保持、復元元のネスト合流、同一baselineを持つ2プロセスの別々のネストキー保存を追加し、offscreen／Windows双方で全件通過。
- 既存のHMV・音声・安全性回帰をoffscreen／Windows双方で再実行し、全項目通過。実MP3／WAVの同時再生とWindows既定出力のpeak **0.574947**、一時停止・再開・停止も確認。
- `python -m py_compile`、`python -m pip check`、`security_check.py`、`git diff --check` 通過。

---

## [v2.42.7] 2026-11-26

### 修正（設定保存の競合）
- `save_cfg()` に起動時スナップショットとの差分合成を追加。別プロセスが先に保存した未変更キーを古い `_cfg` 全体で上書きせず、ローカル変更だけを現在値へ適用する。
- ネストした辞書もキー単位で差分合成し、他プロセスのプリセット追加・系統変更を保持したまま、ローカスのプリセット削除や項目変更を反映できるようにした。保存後は起動時スナップショットへ最新値を同期する。

### 検証
- `.tmp/smoke_v238.py` に、古いスナップショットの未変更キー保持、ネスト設定の外部変更とローカル削除の合流、保存後の外部値同期、変更のないフル保存での外部値保持を追加。

---

## [v2.42.6] 2026-11-26

### 修正（設定消失の再発防止）
- 旧 `png_viewer` から `diffusion_gallery` への移行は、移行先 `settings.json` が既に存在しても欠落キーを旧設定から補完するよう変更。移行済みマーカーで一度だけ実行し、既存の新しい値を上書きしない。
- `save_cfg()` は既存のトップレベルキーを保持してから更新するように変更。部分的な辞書だけが渡されても、お気に入り・表示・HMV・音声設定が一括で消えないようにした。
- 設定保存前に直前状態を `settings.json.bak` へ原子保存。読込時にJSON破損またはキー欠落を検出した場合は、このバックアップと旧 `png_viewer/settings.json` から自動復旧する。
- 破損した設定原文は `settings.json.corrupt`、移行前の部分設定は `settings.json.pre_migration` に保持。復元可能な状態を残す。
- 表示言語とサムネキャッシュ先も、現在設定・バックアップ・旧設定の順に探すよう変更。
- 設定の読込から保存まで `QLockFile` で直列化し、複数プロセスが同時保存しても新規キーを失わないようにした。読込拒否時は復元・保存を中止し、破損時は旧設定と直前排の全キーを合流する。

### 調査
- 12項目への縮小は、旧 `save_cfg()` の辞書全置換と、不完全な移行先設定を補完しなかった旧移行処理の組み合わせで発生し得る経路。2026-11-26 01:39:27 の実書き込み主体を示すログは残っておらず、実行単位の特定は未確認。

### 検証
- `.tmp/smoke_v238.py` に部分設定の移行補完・部分保存時の既存キー保持・直前バックアップ・欠落設定の自動復旧・壊れたJSONの自動復旧・読込拒否・複数復元元の合流・2プロセス同時保存を追加し、offscreen／Windows双方で全件通過。
- 既存回帰 `.tmp/smoke_v240_2.py`、`.tmp/smoke_v242_audio.py`、`.tmp/smoke_v2425_reactive.py`、`.tmp/smoke_safety_v242_a.py` / `_b.py` をoffscreen／Windows双方で再実行し、全項目通過。
- 実MP3／WAVの同時再生、Windows既定出力のpeak **0.586178**、一時停止・再開・停止、起動時HMV OFF・手動Armを `.tmp/smoke_real_audio_v243.py` で確認。
- `python -m py_compile`、`python -m pip check`、`security_check.py`、`git diff --check` 通過。

---

## [v2.42.5] 2026-11-26

### 修正（起動挙動・HMVスイッチ）
- FullViewer起動時のHMV絞り込みを廃止し、クリックした画像を即座に表示開始。HMVフィルタはスライド開始時にだけ非同期適用した（「ビュアーが開くのが遅い」「HMV適用中の文字で待たされる」への対応）。
- HMVを起動時に自動ONしないよう変更。🎵HMVボタンでArmした場合だけ再生するようにした。
- 起動直後の連続resizeEventが同一画像のデコードを再依頼して打ち消し合う問題を防止（`_load_pending_key` / `_load_pending_seq` で進行中リクエストを追跡し、完了・失敗・取り消しで解消）。
- 効果OFF時は輪郭・発光・波紋warpの重い生成をスキップするようにした。
- 輪郭色付けの `QPainter.CompositionMode` 綴り誤り（存在しない `CompositionMode.SourceIn`）を修正。アクティブなQPainterのまま破棄されていたため、アプリがネイティブ異常終了する原因になっていた。

### 変更（HMVエフェクト）
- パルス設定をスライド切替アニメからHMV効果へ移した（新設定 `ss_reactive_pulse`、既定ON。`ss_anim_pulse_beats` は未使用化）。切替中もリアクティブタイマーを止めないため、4拍なら4拍ともキック毎にパルス・波紋が動く。
- EDM波紋に画面歪みを追加（`_ReactiveRippleWarpItem` が横28帯のバンドシフトで実描画を歪める。paint の `drawPixmap` 引数誤りも修正）。
- フラッシュを不透明白から半透明へ変更。セーフモード時は不透明度16%以下、オフでも28%以下で、映像が透ける。
- 拍ズームとパルスの係数を減衰させ、合算拡大率を約2.7%以内に抑制（画面が振動して見えていた対策）。
- 発光を強化（静止時の不透明度を底上げし、低周波成分で強調）。
- 輪郭・発光・波紋・パーティクルの色を6色パレットのランダムローテーションへ変更（キック検出时每拍色替え）。

### 検証
- 新テスト `.tmp/smoke_v2425_reactive.py`（音量ポップアップ全コントロールの実クリック、実音声同時再生、220%増幅WAVへのライブ切替と位置維持、4拍毎の波紋・パルス・色切替、warp実描画差分、フラッシュ透過、6色パレットのピクセル一致）を作成し、offscreen／Windows実Qtで全項目通過。
- 既存回帰 `.tmp/smoke_v240_2.py`、`.tmp/smoke_v242_audio.py` をoffscreen／Windows実Qtで再実行して全項目通過。
- 安全性回帰は1プロセス内で6件目のFullViewer生成後にPySide6 6.11側のeventFilteroverride異常（TypeError／セグメンテーション）が間欠発生したため、`.tmp/smoke_safety_v242_a.py` / `_b.py` へ分割。分割後はoffscreen／Windows実Qtとも全項目通過。

### 注記
- `APP_VERSION` を v2.42.4 → **v2.42.5**。

---

## [v2.42.4] 2026-11-25

### 修正
- 保存済みHMVフィルタで開いた際、非同期プレイリスト構築が初回の30ms表示待機より長くかかると、待機表示のまま画像が表示されない不具合を修正。初期リクエストの完了時に画像を再描画し、初期化前のリサイズで未フィルタ画像を読み込まないようにした。
- BGM／音声の有効・無効やフォルダ変更後、警告が解消されてもHMVボタンのツールチップが古いまま残る不具合を修正。

### 検証
- 初回表示の遅延再現テストと音声警告ツールチップ更新テストを追加し、`.tmp/smoke_safety_v242.py`、`.tmp/smoke_v242_audio.py` をWindows実Qt／offscreenで実行して全項目通過。
- `.tmp/smoke_v240.py`、`.tmp/smoke_toolbar_music_20261125.py` をWindows実Qt／offscreenで実行して全項目通過。`.tmp/v223_regression.py` はWindows実Qtで25成功・1既存skip。
- 実MP3 1曲と実WAV 1件を同時再生し、Windows既定出力のpeak **0.542958**、一時停止、再開、停止、`NoError` を再確認。
- `python -m py_compile`、`python -m pip check`、`security_check.py`、`git diff --check` 通過。
- PyInstaller 6.19.0の隔離環境で `dist/png_viewer.exe` を再ビルドし、内部version **v2.42.4**、隔離起動・終了コード0、EXE隣接の `dist/bgm`／`dist/voice` への旧設定移行を確認（83,005,078 bytes、MD5: `7885e927a50c4dd404da809aa9f1846c`、SHA256: `544a754c2f519e784869c05a591a3e428847a9738d36f7a4adba741d88386d05`）。旧EXEは `.tmp/backup_20261125_234500_png_viewer_v2423.exe` に保存。

### 注記
- `APP_VERSION` を v2.42.3 → **v2.42.4**。

---

## [v2.42.3] 2026-11-25

### 修正（BGM・音声の再生不能）
- 実設定が旧 `N:` ドライブの `bgm` / `voice` を参照し、移動先にファイルがない状態で無音化していた。旧パスが不存在で、実行場所のEXE／スクリプト隣接に同名フォルダがある場合だけ自動移行し、設定を永続化するようにした。実設定もバックアップ後に `L:` 側へ移行した。
- BGM・音声のフォルダ未設定、フォルダ不存在、空キュー、出力デバイス0台、再生エラーをHMVボタンのツールチップへ警告表示。ON時に再生可能なソースがない場合は警告ダイアログを表示する。
- `QAudioOutput` の既定出力が未設定の場合、有効なWindows出力デバイスを明示的に割り当てるようにした。

### 変更（HMV表示・タグ選択・安全性タイル）
- FullViewerの音楽ボタンを「🎵 スライド音楽」から「🎵 HMV ON／OFF」へ変更。スライド再生ボタンの直後、青色ON状態、設定ボタン右端の配置は維持した。
- 全ユニークタグの `QTreeWidgetItem` 生成を廃止し、タグ選択を検索・カンマ／改行区切り入力・最近使ったタグ履歴へ変更。検索結果は最大80件、履歴は最大30件とし、LoRA名内のカンマと保存済みキーを保持するようにした。
- タグカタログとHMVプレイリスト構築を `QThread` へ非同期化。リクエスト番号で古い結果を破棄し、実行中ワーカーの置換・キャンセル・終了待機に対応した。プレイリストは1画像1回のタグ抽出へ統合した。
- SFW／NSFWのセルバッジを廃止し、タイル背景と通常時の枠だけを淡い緑／赤で色分け。未分類は無着色、選択時枠は従来どおり強調する。

### 検証
- 実MP3 1曲と実WAV 1件をFullViewer経由で同時再生し、Windows既定出力のpeak **0.542958**、再生位置の進行、一時停止、再開、停止、`NoError` を確認。
- `.tmp/smoke_v240.py`、`.tmp/smoke_v240_2.py`、`.tmp/smoke_v242_audio.py`、`.tmp/smoke_safety_v242.py`、`.tmp/smoke_toolbar_music_20261125.py` をWindows実Qt／offscreenで実行し、全項目通過。`.tmp/smoke_real_audio_v243.py` はWindows実Qtで全項目通過。
- `.tmp/smoke_v239.py`、`.tmp/smoke_v240_1.py` をWindows実Qt／offscreenで実行し、全項目通過。`.tmp/v223_regression.py` はWindows実Qtで25成功・1既存skip。offscreenはFullViewer全画面往復のx座標2px差2件と最大化時scale差1件が残存し、v2.41.1基準でも再現する既存platform差として扱う。
- 4万タグ相当のカタログで、検索候補最大80件、ダイアログ生成約0.005〜0.008秒、検索約0.018〜0.020秒を確認。Windows実画面で新タグUI、淡色安全性グリッド、HMVボタンを目視確認した。
- `python -m py_compile`、`python -m pip check`、`security_check.py`、`git diff --check` 通過。
- PyInstaller 6.19.0の隔離環境で `dist/png_viewer.exe` を再ビルドし、内部version **v2.42.3**、実設定を隔離したメインウィンドウ表示・終了コード0を確認（83,004,485 bytes、MD5: `056dafd6747b002033e667aee0572408`、SHA256: `fd271215831cb39e0e44b161711498e1b22ae89a308fe5b37fe53d884998ee37`）。`dist/bgm` に4曲、`dist/voice` に1件を配置し、`.tmp/smoke_exe_portable_audio_v243.py` で旧 `N:` 設定がEXE隣接フォルダへ自動移行されることも確認。旧EXEは `.tmp/backup_20261125_214655_png_viewer.exe` に保存。

### 注記
- `APP_VERSION` を v2.42.2 → **v2.42.3**。

---

## [v2.42.2] 2026-11-25

### 修正（BGM・音声の初期状態）
- BGMまたは音声が有効で、対応フォルダに再生可能なファイルがある場合、FullViewer起動時に🎵を自動でONへ初期化するようにした。▶スライドショーだけの開始でもBGM・音声が再生される。🎵を手動でOFFにした場合は、その後のスライド開始で自動ONへ上書きしない。

### 検証
- 一時WAVを使った実QMediaPlayer回帰 `.tmp/smoke_v242_audio.py` をoffscreen Qt／Windows実Qtで実行し、起動時の自動ON、BGM・音声の同時再生、別ソース・別出力、120%音声の増幅、再生位置の進行、一時停止／再開、停止、手動OFF、両無効設定の全項目が通過。
- `.tmp/smoke_v240.py`、`.tmp/smoke_v240_2.py`、`.tmp/smoke_v239.py`、`.tmp/smoke_v240_1.py`、`.tmp/smoke_toolbar_music_20261125.py` をoffscreen Qt／Windows実Qtで実行し、全項目通過。
- `python -m py_compile`、`python -m pip check`、`git diff --check` 通過。
- 検証時点ではWindows／Qtとも有効な出力デバイスが0台だったため、Qtの再生状態・ソース・位置・出力音量は確認済みだが、実スピーカー／イヤホンからの音声録音は未実施。

### 注記
- `APP_VERSION` を v2.42.1 → **v2.42.2**。PyInstaller exeの再ビルド・起動確認は未実施。

---

## [v2.42.1] 2026-11-25

### 修正（表示モードの保存と音声・メタデータ処理）
- **FullViewerのfit／原寸**: 通常ウィンドウの初期化で原寸表示へ強制する処理を撤去し、`fullviewer_fit_mode`を保存・復元するようにした。fit／原寸の切替は即時保存し、没入モード中の一時的なfit変更はユーザーの選択を上書きしない。ズームリセットボタンの表示を「1:1」から「100%」へ変更した。
- **ComfyUI workflow**: 接続link IDが`0`の場合も有効なリンクとして解決するよう修正した。
- **音声特徴量のプレビュー**: 30秒窓ごとに異なる正規化係数を使わず、最初の解析窓の係数をプレビュー全体で共有するようにした。曲末尾以降の特徴量サンプリングは0へ戻し、解析失敗時は部分プレビュー・拍時刻・波形同期状態を掃除するようにした。
- **実行中の音声設定**: BGM／音声フォルダの変更、有効／無効の切替を即時反映するようにした。一時停止中のフォルダ変更は新しいソースを読み込むだけで再生せず、再開時にソースを再設定しない。

### 検証
- offscreen Qt／Windows実Qtで `.tmp/smoke_v240.py`、`.tmp/smoke_v240_2.py`、`.tmp/smoke_v239.py`、`.tmp/smoke_v240_1.py` を実行し、全項目通過。
- offscreen Qtで `.tmp/smoke_v241_1.py`、`.tmp/smoke_safety_v242.py`、`.tmp/smoke_toolbar_music_20261125.py`、v2.34〜v2.38系スモークテストを実行し、全項目通過。
- `python -m py_compile`、`python -m pip check`、`git diff --check` 通過。PyInstaller exeの再ビルド・起動確認は未実施。

### 注記
- v2.40〜v2.42.0の版履歴は別PC側で検証済みの作業を復元。v2.42.1以降はこのPCでの追加修正。
- `APP_VERSION` を v2.42.0 → **v2.42.1**。

---

## [v2.42.0] 2026-11-25

### 追加（SFW／NSFW表示・HMV安全性フィルター）
- **自動判定**: PositiveプロンプトからSFW／NSFWを判定。NSFWタグがあればNSFWを優先し、プロンプトはあるが判定タグがない画像はSFW、プロンプトがない画像は「未分類」とした。Negativeプロンプトは判定に使用しない。
- **手動上書き**: グリッドとFullViewerの右クリックメニューから、選択画像を一括で「自動判定／SFW／NSFW」へ変更可能。上書き内容は `safety_overrides.json` に保存し、自動判定へ戻すと削除する。
- **可視化**: 系統バッジとは別に、セル右上へSFW（緑）／NSFW（赤）／未分類（灰）バッジを表示。FullViewerの情報ラベル先頭にも安全性を表示し、高DPIに応じた物理寸法で描画する。
- **HMV安全性フィルター**: 🔊ポップアップへ「すべて（未分類を含む）／SFWのみ／NSFWのみ／SFW＋NSFWを交互」を追加。単独表示と交互表示では未分類画像を除外する。
- **ブロック交互再生**: 「SFW＋NSFWを交互」はSFW／NSFWをそれぞれ最大6枚のランダムブロックへ分け、SFW→NSFWを交互に再生。選択タグがある場合はキャラクター／作品LoRAなどのタグごとに交互順を維持し、タグ未選択でも全画像をグローバルに交互再生する。
- **プリセット**: 安全性モードをスライドプリセットへ保存・復元。不正な保存値は「すべて」へフォールバックする。

### コードレビュー修正
- **フィルター整合**: タグ選別OFF時は過去の選択タグを無視し、安全性モードだけで選別するよう修正。タグ・安全性の変更、空交集、プリセット適用後はUI表示と保存設定を同期する。
- **起動時処理**: メタデータ未読中は保存済みフィルターを消さず保持し、画像表示・前後移動・シーク・スライド開始を待機させる。Preload完了後に現在画像を維持して再適用し、適用先が0件の場合は「すべて」へ戻す。
- **右クリック処理**: メニューを開いた時点のパスを固定し、開いている間に画像が進んでも別画像を変更しないよう修正。分類変更でプレイリストが空になった場合も設定・UI・一覧を整合させる。
- **上書き追従**: 名前変更、リスト削除、切り取り・貼り付けに手動安全性上書きを追従させ、クリップボードの `/` 区切りパスもWindowsの正規パスへ揃える。
- **非同期読込**: リクエスト番号で古いローダー結果を破棄し、A→B→Aや回転直後でも現在の読込結果だけを採用。画像情報ラベルは切替直後・読込失敗時・Preload完了時も現在画像の内容を維持する。
- **バッジ描画**: DPR変更時にサムネイル・名前・系統・安全性・セル合成キャッシュを再生成。狭い60pxセルでは系統バッジと重ならないよう下へ移動し、英語「Unclassified」も縮小・省略して文字切れを防ぐ。
- **Preloadライフサイクル**: `done` シグナルがQThread終了前に届くraceを完了フラグで解消。AI品質判定でPreloadを中断した場合は未読メタデータを待機状態として扱い、AI失敗時もPreloadを再起動して保存済み安全性フィルターを適用する。
- **先読みスレッド後始末**: 送り順変更・回転でキャンセルした先読みloaderも引退済み一覧へ追跡し、FullViewer終了時に必ず終了待機できるよう修正。

### 検証
- `.tmp/smoke_safety_v242.py` をWindows実Qt（実測DPR 1.25）とoffscreen（DPR 1.0）で実行し、全項目通過。自動判定の優先順位、手動上書きと永続化、未分類の除外、単一／複数タグのブロック交互、最大6枚、グローバル交互、4モードUI、プリセット復元、起動時の保存フィルター適用、メタデータ待機中の表示・ナビ・スライド抑止、切り取り・貼り付け、A→B→Aのstale callback、DPR 1.0→2.0、狭いセルでのバッジ重なり・英語文字切れに加え、Preload終了前の完了シグナル、AI中断・失敗時の再起動、破棄した先読みloaderの終了待機を確認。
- 交互再生の欠落・重複・タグ内の交互順を500シードで検証し、全件通過。
- Windows実画面で安全性バッジ付きグリッドとHMV設定ポップアップを撮影し、SFW／NSFW／未分類の文字と「SFW＋NSFWを交互」の収まりを目視確認。
- 既存の `.tmp/smoke_v240_2.py`、`.tmp/smoke_toolbar_music_20261125.py`、`.tmp/smoke_v241_1.py`、`.tmp/smoke_v238_7.py` をWindows実Qt／offscreenで実行し、全項目通過。
- `.tmp/v223_regression.py` はWindows実Qtで25成功・1既存skip。offscreenは20成功・3失敗・2既存skipで、FullViewer全画面往復のx座標2px差2件と最大化時のscale差1件が残存。scale差はv2.41.1基準の単独実行でも再現したため、今回の変更による回帰ではない既存のplatform差として扱う。
- `python -m py_compile`、作業ツリーに対する `security_check.py` ルール適用（0件）、`git diff --check` 成功。
- 固定依存の隔離環境で `dist/png_viewer.exe` を再ビルドし、実設定を隔離してメインウィンドウ表示・終了コード0を確認。EXE内のversion定数も **v2.42.0** を確認（167,366,878 bytes、MD5: `bb0d14595af4a640718ba7d041b896a0`、SHA256: `db2c817f51cf47b53ca761c1477f14913f65b38c0ed47669ab6a6bade5cbbc0f`）。旧EXEは `.tmp/backup_20261125_045033_png_viewer.exe` に保存。
- `APP_VERSION` を v2.41.1 → **v2.42.0**。

---

## [v2.41.1] 2026-11-25

### 修正（高DPIサムネイル・系統バッジ）
- **原因**: v2.40.3のセル事前合成が論理寸法のQPixmapをDPR 1.0で生成していたため、WindowsのDPR 1.25環境でサムネイル・ファイル名・系統バッジが拡大され、粗く見えていた。
- **サムネイル**: デコード目標を物理ピクセル寸法へ変更し、メモリキャッシュは論理サイズ＋DPR別、RAWXディスクキャッシュは物理寸法別に分離。QImage／QPixmapのDPRを保持してセルへ渡す。
- **セル描画**: ファイル名・系統バッジ・通常／選択／複数選択のセル全体を物理寸法で事前合成し、DPR付きQPixmapとして描画。高DPIのQPainterは論理座標を自動変換するため、二重scaleによる文字切れを防止。
- **系統バッジ**: フォントを7ptから8ptへ拡大し、バッジ本体もDPRに合わせて生成。選択時の再描画判定も物理寸法へ統一。
- **関連経路**: ロゴ・評価バッジのオーバーレイ合成、FullViewerのサムネイル仮表示、プレビュー、一括サムネイル生成、削除確認・類似画像のサムネイルを同じ高DPI規則へ統一。

### 検証
- `.tmp/smoke_v241_1.py` をWindows実Qt（DPR 1.25／1.875／2.5）とoffscreenで実行し、全項目通過。物理寸法、DPR継承、キャッシュキー分離、透過画像、高DPIロゴ合成、実グリッドのスクリーンショット保存を確認。
- DPR 1.25の系統バッジ文字は修正前 **7×5px・白色11px** から **16×10px・白色34px** へ改善し、実スクリーンショットで `ani` を目視確認。
- `.tmp/smoke_v238_7.py` をWindows実Qt／offscreenで実行し、全項目通過。通常・単一選択・複数選択の事前合成を参照描画と一致比較。
- `.tmp/v223_regression.py` はWindows実Qtで24成功・1既存skip。offscreenは21成功・2既存skip、FullViewer全画面往復のx座標2px差2件が残存。
- `python -m py_compile`、`security_check.py`、`git diff --check` 成功。
- 固定依存の隔離環境で `dist/png_viewer.exe` を再ビルド。実設定を隔離してメインウィンドウを表示し、終了コード0を確認。EXE内のversion定数も **v2.41.1** を確認（167,354,475 bytes、MD5: `c870beeb111bb0f9362ad890ebf55ecc`）。旧EXEは `.tmp/backup_20261125_042612_png_viewer.exe` に保存。
- `APP_VERSION` を v2.41.0 → **v2.41.1**。

---

## [v2.41.0] 2026-11-25

### 改善（HMV操作性・ComfyUI・EDM・サイドメニュー）
- **FullViewerツールバー**: 1行・38pxへ集約し、スライド再生／停止／設定ボタンを隣接配置。送り間隔の単位を `F` から **フレーム** へ変更。
- **スライド切替アニメーション**: プレースホルダー表示やfit版の先行デコードが遷移を完了させてしまう問題を修正。全6種類が切替途中で維持され、ランダム選択時はチェックした種類だけを使用。0件の保存は拒否。
- **ComfyUIメタデータ**: API形式の `prompt` とUI形式の `workflow` を解析し、Positive／Negative、モデル、LoRA、Steps、CFG、Sampler、Scheduler、Seed、解像度を抽出。WebUI `parameters` との併存時はWebUIのプロンプトを優先し、不正な `prompt` から有効な `workflow` へフォールバック。
- **HMVタグ**: プロンプト欄の複数選択と画像の右クリックメニューからタグを追加可能に変更。ACT／作品LoRA／キャラクター・一般タグを分類し、重み付きタグを正規化。
- **HMVタグ順**: 複数タグを各3〜6枚程度のランダムな塊へ分割し、塊順も揺らして連続表示。タグ数が偏っている場合は小さいタグも細かく分け、同じタグの長い連続を抑制。
- **EDM強化**: 拍ズーム・輪郭・波紋・粒子を強化し、EDM設定をHMVプリセットへ永続化。輪郭キャッシュキーへEDM状態を追加し、切替後の古い輪郭再利用を防止。フラッシュ安全上限3.5%／8%は維持。
- **サイドメニュー**: メインビュアー左側に開閉可能なクイックメニューを追加。全画面ビューア、HMV設定、各パネル、表示レイアウトへアクセス可能で、Resizeに追従。
- **環境設定タブ**: `HMV → FullViewer → LoRA → 拡張子 → ロゴ → キャッシュ → 言語` の順へ変更。HMV／LoRAタブへの直接フォーカスを修正。

### 検証
- `.tmp/smoke_v240_2.py` を offscreen / Windows実Qtで実行し、全項目通過。指定ComfyUI画像、API／UIワークフロー、WebUI併存・fallback、タグ正規化、偏ったタグ数、全6アニメ、EDMキャッシュ、設定タブ、クイックメニュー、HMVタグ追加入力、プロンプト複数選択を確認。
- `.tmp/smoke_v234.py`、`.tmp/smoke_v239.py`、`.tmp/smoke_v240.py`、`.tmp/smoke_v240_1.py` を offscreen / Windows実Qtで実行し、全項目通過。実音声解析、輪郭・発光、波形同期、一時停止／再開、曲切替を確認。
- `.tmp/v223_regression.py` はWindows実Qtで24成功・1既存skip。全画面復元ジオメトリ、検索・選択・ダブルクリック、レイアウト、ワーカ後始末を確認。
- 新規UI文言の日本語・英語・中国語・韓国語翻訳、`python -m py_compile`、`security_check.py`、`git diff --check` 成功。
- 固定依存の隔離環境で `dist/png_viewer.exe` を再ビルド。実設定を隔離して起動し、`Diffusion Gallery` メインウィンドウ表示と終了コード0を確認。EXE内のversion定数も `v2.41.0` を確認（167,351,237 bytes、MD5: `6c551125aba9fdfa176387655e9506cd`）。
- `APP_VERSION` を v2.40.4 → **v2.41.0**。

---

## [v2.40.4] 2026-11-25

### 修正（クローズ重複・HMVパルス過多）
- **ツールバー**: OSタイトルバーの✕とツールバー内の✕が二重に見える問題を解消。ツールバー内のクローズボタンを削除し、既存の2行構成・68px高さは維持。
- **バスビート同期**: 30秒窓のオンセットから生成していた仮拍を廃止。最終ビート検出前は低域オンセットで描画を継続し、検出後は実際のビート列だけで波紋・パーティクルを発火させるよう変更。
- **拍の減衰**: v2.40.2で強めた拍envelope・キック・拍ズーム・輪郭パルスの振幅を従来のバスビート同期値へ戻し、拍と拍の間は速く減衰。輪郭芯・グロー・休止時opacityの見え方改善は維持。

### 検証
- `.tmp/smoke_v240_2.py`（14 check）を offscreen / Windows実Qtで実行し、全項目通過。ツールバー2行・カスタムクローズ0個・拍グリッド0.5/1.0/1.5秒以外に波紋が増えないこと・拍間のキック減衰を確認。
- `.tmp/smoke_v240_1.py`（18 check）を offscreen / Windows実Qtで実行し、全項目通過。実音声解析、仮拍を作らない先行描画、輪郭・発光、一時停止/再開、曲切替を確認。
- 既存 `.tmp/smoke_v239.py`（EDM 34 check）、`.tmp/smoke_v240.py`（HMV 34 check）を offscreen / Windows実Qtで実行し、全項目通過。
- 既存 `.tmp/v223_regression.py` はWindows実Qtで24成功・1既存skip、offscreenで23成功・2既存skip。
- 39,346件のパスを使ったWindows実Qt計測で、`[perf] クリック→ハイライト描画` は60回すべて3ms未満。平均 **0.37ms**、最大 **1.48ms**、p95 **0.53ms**。
- 固定依存の隔離環境で `dist/png_viewer.exe` を再ビルド。実設定を隔離して起動し、`Diffusion Gallery` メインウィンドウ表示と終了コード0を確認。EXE内のversion定数も `v2.40.4` を確認（167,333,606 bytes、MD5: `6b6b8bbc2b09391162f689167d4fc0a9`）。
- `python -m py_compile`、`security_check.py`、`git diff --check` 成功。
- `APP_VERSION` を v2.40.3 → **v2.40.4**。

---

## [v2.40.3] 2026-11-25

### 修正（サムネイル選択ハイライトの高速化）
- **セル描画の一元化**: `_ThumbCell` を `QFrame`＋子 `QLabel` から単一 `QWidget` へ変更し、画像・ファイル名・系統バッジ・選択枠を `QPainter` で直接描画。QSSと子ウィジェットの再スタイルが選択時に走る経路を除去。
- **事前合成**: ファイル名とバッジをQPixmapへ事前描画し、さらに通常・単一選択・複数選択のセル全体を事前合成。クリック時の再描画は状態に対応する1枚のQPixmapを描くだけへ短縮し、初回グリフ生成や枠描画のコストを選択経路から移動。
- **選択更新の整理**: 選択中セルを先に更新し、通常選択時の可視セル走査を1回へ削減。重複していた選択色更新とプレビュー更新を整理し、プレビューは16ms後に遅延して連打を集約。
- **透明画像・非正方形画像**: 選択背景の変化が見えるよう、画像領域も再描画対象に含める。

### 検証
- 39,346件のパスを使ったWindows実Qt計測で、`[perf] クリック→ハイライト描画` は60回すべて平均 **0.35ms**、最大 **0.76ms**、p95 **0.50ms**。旧実測の491〜539msから改善。
- `.tmp/smoke_v238_7.py` を offscreen / Windows実Qtで実行し、全項目通過。通常・単一選択・複数選択の事前合成を参照描画と一致比較し、長いファイル名、透明画像、非正方形画像、バッジ、ドラッグ用Pixmap、再描画通知を確認。
- 既存 `.tmp/v223_regression.py` はWindows実Qtで24成功・1既存skip、offscreenで23成功・2既存skip。全画面復帰、検索・選択・ダブルクリック、レイアウト、ワーカ後始末を確認。
- `.tmp/smoke_v239.py`（EDM 34 check）、`.tmp/smoke_v240.py`（HMV 34 check）、`.tmp/smoke_v240_2.py`（レイアウト・プリセット 12 check）を offscreen / Windows実Qtで実行し、全項目通過。
- `python -m py_compile` 成功。実Qtで選択枠・白いファイル名・系統バッジ・透明背景の最終スクリーンショットを目視確認。
- 固定依存の隔離環境で `dist/png_viewer.exe` を再ビルド。実設定を隔離して起動し、`Diffusion Gallery` メインウィンドウ表示と終了コード0を確認。EXE内のversion定数も `v2.40.3` を確認（MD5: `c71c3fffc721bf54cd0adb3b8f6e75c9`）。
- `APP_VERSION` を v2.40.2 → **v2.40.3**。

---

## [v2.40.2] 2026-11-25

### 改善（スライド操作・プリセット・効果見え方）
- **ビュアーレイアウト**: ツールバーを2段組へ再構成。上段に情報・音楽・設定・閉じる、下段にスライド操作と表示操作を配置。再生ボタン表記を「スライド」へ変更し、小さい画面でも収まるようボタン幅と情報ラベルを調整。
- **スライドプリセット**: 🔊ポップアップへ名前付きプリセットを追加。間隔、切替アニメ、BPM／波形同期、曲順、リアクティブ効果、タグ選別を保存・適用・削除可能。
- **クリック計装**: `_ThumbCell.repaintFinished` を追加し、`[perf] クリック→ハイライト描画` が再び記録されるよう修正。
- **クリック応答**: 音声解析ワーカの優先度を下げ、リアクティブのビューtransformが実質変化しない場合は再設定を省略してUI競合を軽減。
- **効果強化**: 30秒窓ごとの仮拍を供給し、最終ビート検出前から輪郭・発光を強化。輪郭芯を太く、グローを集中させ、opacity・拍ズーム・パルス振幅を調整。フラッシュ上限3.5%／8%は維持。
- **輪郭描画**: エッジ閾値、芯のMaxFilter、グロー半径／濃度を調整し、実画像で輪郭・発光が認識しやすいよう改善。

### 検証
- `.tmp/smoke_v240_1.py`（18 check）を offscreen Qt と Windows 実Qtウィンドウの両方で実行し、全項目通過。仮拍、輪郭中心、実viewport描画差分、一時停止・再開、曲切替を確認。
- `.tmp/smoke_v240_2.py`（12 check）を offscreen / Windows実Qtで実行し、全項目通過。2段組配置、スライド表記、プリセット保存／適用／削除、repaint計装、休止時輪郭opacityを確認。
- 既存 `.tmp/smoke_v239.py`（34 check）、`.tmp/smoke_v240.py`（34 check）を offscreen / Windows実Qtで実行し、全項目通過。
- 既存 `.tmp/smoke_v238_1/3/4/5.py` 通過。
- 既存 `.tmp/v223_regression.py` の全画面復元ジオメトリを含めて回帰確認。
- 隔離した固定依存環境で `dist/png_viewer.exe` を再ビルド。旧EXEは `.tmp/backup_20261124_234928_png_viewer.exe` として保存。
- `APP_VERSION` を v2.40.1 → **v2.40.2**。

---

## [v2.40.1] 2026-11-25

### 修正（輪郭・発光が出ない問題）
- **長尺曲の描画開始遅延**: 音声特徴量が曲全体の解析完了まで `None` のままで、リアクティブtimerが起動しない問題を修正。30秒窓の解析ごとに正規化済み特徴量を先行通知し、描画をすぐ開始。最終結果では曲全体正規化の特徴量へ置き換える。波形同期は従来どおり最終ビート列を待つ。
- **輪郭パルスの変形中心**: `QGraphicsPixmapItem.setTransform()` は `transformOriginPoint` を適用しないため、1280px制限で縮小した輪郭と拍パルスの中心が原画像からずれていた。原画像中心を基準にした平行移動・非等比スケールへ統一。
- **解析ワーカの後始末**: 部分特徴量signalが未接続のワーカでも、残りのsignalを確実に切り離すよう変更。

### 検証
- 新規 `.tmp/smoke_v240_1.py`（17 check）を offscreen Qt と Windows 実Qtウィンドウの両方で実行し、全項目通過。
- 合成65秒WAV・12秒WAVと実 `QMediaPlayer` を使用し、非同期fit/full読込、段階的音声解析、波形同期、timer、輪郭・発光の実viewport描画、中央位置、一時停止・再開、曲切替を確認。
- 輪郭表示時の描画差分は offscreen 72,015px、Windows 実Qt 605,036px。テスト用一時領域は `send2trash` でゴミ箱行き。
- 既存 `.tmp/smoke_v239.py`（34 check）、`.tmp/smoke_v240.py`（34 check）を再実行し、全項目通過。`py_compile` 成功。
- 隔離の固定依存環境で `dist/png_viewer.exe` を再ビルド。旧EXEは `.tmp/backup_20261124_215253_png_viewer.exe` として保存。
- `APP_VERSION` を v2.40.0 → **v2.40.1**。

---

## [v2.40.0] 2026-11-24

### 追加（HMV: Hype Music Video）
- **名称統一**: 音楽・音声・スライドショー機能を **HMV（Hype Music Video）** として表記。FullViewerツールバー、音量ポップアップ、環境設定タブ、ヘルプを更新。
- **再生 / 一時停止 / 停止**: HMVボタンは再生と一時停止を切り替え、一時停止時は画像・BGM・音声の位置を保持。別の停止ボタンはHMVを停止して画像・音声を先頭へ戻す。波形同期中も位置を保持して再開。
- **曲順シャッフル**: 既存のランダム再生を環境設定のHMVタブにも追加。OFFはファイル名順、実行中の曲は先頭固定のまま切替可能。
- **スライドタグ選別**: プロンプトからACT（`paizuri` / `fellatio` など）、作品LoRA、キャラクター・一般タグを抽出する選択ダイアログを追加。選択タグに一致する画像だけでHMVを再生。
- **タグ連続表示**: 複数タグ選択時は既定でタグごとの画像を連続表示し、タグ群と群内の画像をシャッフル。完全ランダムへ切り替えることも可能。選択結果・グループ設定は永続化。
- **設定UI**: 設定ダイアログを画面サイズに応じて拡大。数値スピンボックス上のホイールは値を変更せず、HMVタブのスクロールへ誘導。

### 修正
- 音声プレーヤー未初期化時に実行中でリアクティブ効果をONにしても輪郭・発光が準備されるよう修正。
- 画像切替・全解像度デコード失敗時に旧波紋・パーティクル・輪郭・フラッシュが残らないよう変更。
- 輪郭の縦横比を保持し、キャッシュキーにPixmap解像度・identityを追加。低解像度輪郭の再利用を防止。
- プレースホルダ表示後のfitデコードが2枚目以降でスキップされる問題を修正。
- 音声解析ワーカにキャンセルチェックを追加し、ビューア終了時は安全に切り離して終了後解放。通常終了時もdeleteLater。
- 不正なビートキャッシュは例外にせず再解析へフォールバック。特徴量の有限性・0〜1範囲も検証。
- ループ停止モードで最後／最初の画像に達した際、HMV・音声・リアクティブ描画を停止。

### 検証
- `.tmp/smoke_v240.py`（34 check）を offscreen Qt と Windows実Qtウィンドウの両方で実行し、全項目通過。
- 既存 `.tmp/smoke_v239.py`（34 check）を offscreen / Windows実Qtウィンドウで再実行し、全項目通過。
- `.tmp/smoke_v238_1.py`、`.tmp/smoke_v238_3.py`、`.tmp/smoke_v238_4.py`、`.tmp/smoke_v238_5.py` 通過。
- 実 `QMediaPlayer` で再生→一時停止→位置保持→再再生を確認。`py_compile` 成功。
- `APP_VERSION` を v2.39.0 → **v2.40.0**。

---

## [v2.39.0] 2026-11-24

### 追加（EDM に同期する音声リアクティブ効果）
- **音声特徴量**: 既存の librosa 解析を拡張し、RMS・低域（180Hz未満）・中域（180〜2500Hz）・高域（2500Hz以上）・オンセット強度を約43.1fpsで抽出。Float32 5チャンネルを zlib+base64 で `beat_cache.json` に保存し、初回解析後は再利用する。旧ビート専用キャッシュはビート同期では引き続き使用し、リアクティブ用には再解析する。
- **描画**: `QMediaPlayer.position()` に同期した約30fpsの軽量描画で、拍ズーム、輪郭パルス/発光、波紋、パーティクル、任意のフラッシュを追加。原寸画像を毎フレーム合成せず、輪郭は最大1280pxの透明Pixmapとしてキャッシュする。
- **輪郭パルス**: 画像内部を変更せず、輪郭だけを拍で拡縮・発光させるEDM-PV風効果。既存の `_anim_step()` のスライド切替パルスとは別設定・別アイテム・別描画処理として分離した。
- **設定**: ミュージックタブに「音声リアクティブ効果（EDM）」を追加。マスター・輪郭・拍ズーム・波紋・発光・パーティクル・フラッシュ・安全フラッシュ・強度・同期オフセットを個別設定可能（音楽タブはスクロール対応）。マスターとフラッシュは既定無効。
- **安全/性能**: フラッシュは安全設定で不透明度3.5%以下（安全設定OFFでも8%以下）、波紋は同時5個・パーティクルは同時20個に制限し、期限切れの波紋/パーティクルはプール再利用する。一時停止・停止・シーク・曲変更・切替アニメ・リサイズ・終了時に描画状態を解除し、再生中の大きなシーク後は描画を再開する。
- **依存**: `requirements.txt` に librosa / numpy / soundfile / scipy の固定版を追加。

### 検証
- `.tmp/smoke_v239.py`（34 check）を offscreen Qt と Windows 実Qtウィンドウの両方で実行し、全項目通過。既存の v2.35〜v2.38 系回帰テストも通過（N:固定パスのテストはG:へ読み替えて実行）。
- 実EDM曲の60秒区間で `detect_audio_features()` を検証し、2584フレーム・5チャンネル・129拍・値域0〜1・キャッシュ再利用を確認。89分曲の全曲解析は完了しなかったため未検証。
- PyInstaller 6.14.1 による exe ビルドは、G: の空き容量が約0.5GBで Torch 等の依存を含む中間生成物が約483MBに達したため中止し、生成物を削除した。exe の起動確認は未実施。
- `APP_VERSION` を v2.38.10 → **v2.39.0**。

---

## [v2.38.10] 2026-11-21

### 変更（ハイライト・タブルクリックの遅延を直す）
- **背景**: `PERF_遅延調査.md` 結果で `dbl→初回画像表示` 169ms〜793ms が唯一の大項目（フルPNG初回デコード）、実機合成負荷の第2位に `setStyleSheet枠線`(セル・ハイライト時の毎回スタイル再計算)があった。両方に対してコード側の改善を落とし込んだ。
- **タブルクリック（v2.38.10-A）**: フルデコード到着までビューアは真っ白だった。[png_viewer.py:`FullViewer._load_pixmap_async` 付近]
  - フル版(`_PixmapLoader`)に加え、fit版ローダー(`_PixmapLoader(fit_size=...)` / `_read_fit` / `FullViewer._on_fit_loaded`)を**並列起動**。fit 版は `QImageReader.setScaledSize`(Qt) → Pillow `draft`+`thumbnail` の順で viewport サイズに縮小デコードし、`FullViewer._commit_new` で**即座に表示**する（`_cur_path` 設定のためぼかし防止のスキップも解消）。
  - フル到着時は `_on_pixmap_loaded` の**静かな差し替え**(`_cur_path` 同一のため `_commit_new`)でビューア維持。fit 版経由でも `__fv__` メモリキャッシュ(`_mem`)には入らない（フル版のみ格納）。
  - 画像操作順を変えるときのみ fit/full ローダーをキャンセル（`_load_pixmap_async` 先頭・`closeEvent`）。
  - `_show_thumb_placeholder`(v2.38.9)の `fit_mode != "fit"` ガードを**すべてのモードで有効化**。原寸(actual)モードでもサムネ先行表示（ぼかしは数百ms以内に鮮明化）。
- **ハイライト（v2.38.10-B）**: `_ThumbCell` の各セル・ハイライト時の `setStyleSheet`(frame 背景+枠線・name label 色)を**`paintEvent`(自前描画)+`setPalette`(name color)に置き換え**。QSS の再計算(実機合成負荷)を消す。
  - `set_selected` は状態変化時だけ `update()`（色は従来どおり sel/sel_dim/accent/bg3/fg2 を流用）。
- `APP_VERSION` を v2.38.9 → **v2.38.10**。

---

## [v2.38.9] 2026-11-21

### 改善（デコード待ちの間サムネイルを即時表示し、ビュアーを真っ白にしない）
- **実測**: 39,166枚のメタは全キャッシュ済みで `メタ読込完了` まで 0.5秒（＝インデックスは非原因）。一方 `dbl→初回画像表示` は **169ms〜793ms** と大きく振れる。＝**大きいPNGの初回フルデコード**が主因（Qt の PNG はスケールデコード不可のため毎回フル展開、解像度依存で数百ms）。
- **v2.38.8 の先読みの限界**: ダブルクリックは1回目のリリースでも選択を発火するため先読み開始が「開く瞬間」とほぼ同時になり、**直接ダブルクリックでは先読みが間に合わない**。先読みは事前にクリック/キーボードで選択済み＆待機した画像にだけ効く。
- **対応**: `_load_pixmap_async` のキャッシュミス分岐で `_show_thumb_placeholder(path)` を追加 [png_viewer.py:5309 付近]。**既にデコード済みのグリッド・サムネイル**（`_grid._pixmap_cache[path` または `_mem["{path}:{thumb_size}"]`）を即座に `fit` 表示し、フル解像度が届き次第 `_on_pixmap_loaded` が同じパス前提（`_cur_path=path`）で無トランジションに差し替える。→ 開いた瞬間からぼやけても画像が見え、数100ms後に鮮明化する。**原寸/ズーム時(`_fit_mode!="fit"`)は粗い拡大を避けて placeholder しない**。
- `APP_VERSION` を v2.38.8 → **v2.38.9**。

### 検証
- `.tmp/smoke_v238_9.py`（**6 check**）: fit＋サムネあり→`_pix_item` に乗る＆`_cur_path` 設定、原寸モード→しない、サムネ無し→no-op、`_load_pixmap_async` cold 分岐で呼ぶこと。回帰 smoke v2.38.6/7/8 通過、`py_compile` OK。
- **要再ビルド**: ユーザーの前回ログは旧ビルドの可能性が高い。v2.38.8/9 を反映したものを起動し、①事前にクリックして待ってからダブルクリック（先読みが効く）②直接ダブルクリック（placeholder が効く）で体感と `[perf] dbl→初回画像表示` を確認。

---



### 改善（選択時にフル解像度を先読みし、ビュアー初回表示を高速化）
- **実測根拠**: v2.38.7 の `[perf]` 数値で、クリック系は全て高速（`クリック→メタ/プレビュー反映` **4〜10ms**、`ビュアー構築` **11ms**）。唯一の遅延は **`dbl→初回画像表示` 169ms** ＝フル解像度PNGの初回デコード（`_PixmapLoader` の `QImage(path)`）。コード内コメントどおり cold デコード中央値 208ms・キャッシュヒット 41ms。
- **修正**: `_sel_image_deferred` 末尾で `_prefetch_full_for_open(path)` を呼び、**クリックした瞬間から裏でその画像をフルデコード**して `_mem["__fv__{path}:0"]` を満たす。ダブルクリックで `FullViewer._load_pixmap_async` がキャッシュヒット → 169ms が ~40ms 級へ短縮。
  - 直前の未完プレフェッチは `_path` 一致かつ進行中なら待機、別画像なら `cancel()` して1件のみ維持（`_click_prefetch` / `_clear_click_prefetch` で台帳管理）。キャッシュ済みなら no-op。
  - `_open_full` で進行中の `_click_prefetch` を `FullViewer._prefetch[path]` へ**引き継ぎ**、既存の隣接先読み再利用経路と同じく二重デコードを回避。
- **副作用**: クリック毎にバックグラウンドで1枚デコードが走る（QThread、1件制限・取消可）。グローバルなサムネプールとは別スレッドなので UI はブロックしない。
- `APP_VERSION` を v2.38.7 → **v2.38.8**。

### 検証
- `.tmp/smoke_v238_8.py`（**10 check**）: 無効パスで例外化しない、fixture 画像で `_prefetch_full_for_open` が `rot=0` の `_PixmapLoader` を起動 → 完了後 `__fv__` に格納 → 2回目は no-op、`_clear_click_prefetch` が台帳を戻す、`_sel_image_deferred`/`_open_full` の接続と引き継ぎコード存在。回帰 v2.38.6/7 通過、`py_compile` OK。

---



### 変更（大量表示時の遅延箇所を実機で特定する一時計装）
- **背景**: v2.38.6 のスクロールスロットル後も「いつまでも遅い」との報告。offscreen では実ペイント／磁盘I/O を再現できず、原因（巨大キャンバスの Qt 合成か、初回メタ/サムネの I/O・キュー滞留か、高解像度画像のデコード）を私側で確定できない。**ユーザーの PC で正確なミリ秒を測り、次の修正対象を確定する**ため、処理時間をコンソールに出す計装を追加。
- **計装点**（`MainWindow._perf(label, ms)` 経由で `[perf] …ms` をアクティビティログへ）:
  - `クリック→ハイライト描画` … `_on_cell_click` で押下セルの `repaintFinished` を単発接続し、クリックから実際に再描画完了までの実時間を測定 [png_viewer.py:4522 付近]。
  - `クリック→メタ/プレビュー反映` … `_sel_image_deferred` の同期処理（show_meta＋`_update_preview`）の所要時間。
  - `クリック→META読込(非同期)` … キャッシュミス時に QThreadPool 経由で META が返るまでの待ち時間（=`_on_meta_loaded` 到着）。磁盘 I/O とスレッド枯渇を見る。
  - `ビュアー構築` / ` dbl→初回画像表示` … `_open_full` の `FullViewer` 構築時間と、ダブルクリックから初回画像が実際に描画されるまでの合計時間（デコード 208ms 級が乗る）。
- **ON/OFF**: 環境設定キー `perf_log`（既定 **True**）。`False` にすると全 `[perf]` 行が消える。各計装は `try/except` と `hasattr` で保護し、本体動作へ影響なし。
- `APP_VERSION` を v2.38.6 → **v2.38.7**。

### 検証
- `.tmp/smoke_v238_7.py`（**9 check**）: `_perf` のフォーマット（12.7→"13ms"）と `perf_log` によるゲーティング・既定有効、可視セル無しで `_on_cell_click` が落ちない、`_open_t0`/`_shown_logged` 初期化、各計装文字列の存在。回帰 smoke v2.38.1/3/4/5/6 全通過。`py_compile` OK。
- **使い方**: 該当フォルダを開いて普通にクリック／ダブルクリック → コンソール（📋 横のログ）の `[perf]` 行の数字を共有。**特に「クリック→ハイライト描画」と「 dbl→初回画像表示」／「クリック→META読込(非同期)」のどれが大きいか**で、次の最適化（Qt合成側／I/O・スレッド優先度側／デコード側）を確定する。

---



### 変更（スクロール再描画のスロットル化＝大量表示時のUIスレッド負荷軽減）
- **背景**: 「3万9千枚（Hドライブ・ローカル）でカードのハイライト／ビュアー表示が遅い」との報告。offscreen で全クリック／オープン処理を計測した結果、Python 側は 39000 件でも 0〜5ms（`_on_cell_click` 0.2ms / `FullViewer` 構築 4.4ms / `_init_window` の `QImageReader(path).size()` はヘッダ読取のみ）で、コードに O(N) の詰まりは無し。残る負荷要因として、スクロール時に `_on_scroll_value` が **valueChanged ごとに `_render_visible()` を即実行し、さらに停止後 40ms のデバウンスで二度目を実行**していた点を特定。高速スクロール中はセル生成/破棄・`setStyleSheet`・スレッドプール投入が毎ピクセル走り、イベントループ（クリック後のハイライト描画や `show()`）を圧迫していた。
- **修正**: `_on_scroll_value` をスロットル化 [png_viewer.py:4369 付近]。`_last_render_ts`（`_render_visible` 冒頭で更新）を持ち、前回の実際描画から `_SCROLL_DEBOUNCE`(40ms) 未満の連続スクロールでは `_render_visible` を呼ばず、`_render_timer.start()` だけで停止後の最終描画を保証。描画は毎秒 25 回上限に抑えられ、見た目の追従性は維持しつつUIスレッドの無駄を削減。
- **スコープ**: この変更はスクロール起因のイベントループ詰まりを対象にする。クリック→ハイライト／ダブルクリック→表示の体感遅延は、**初回のメタ/サムネ生成（PreloadWorker・ThumbLoader）によるディスクI/O＋キュー滞留**、または実機だけの Qt 合成負荷が主因の可能性が高い（offscreen は実ペイントをしないため非計測）。次の切り分けは以下の確認に委ねる（下方の「残課題」）。
- `APP_VERSION` を v2.38.5 → **v2.38.6**。

### 検証
- `.tmp/smoke_v238_6.py`（**check**）: `_render_visible` が `_last_render_ts` を更新すること、直後の `_on_scroll_value` は描画をスキップし `_render_timer` のみ起動すること、`_SCROLL_DEBOUNCE` 経過後は描画を走らせることをモックで実測。既存 smoke（v2.38.1〜5）で回帰確認、`py_compile` OK。

---



### 新機能（🔊 ポップアップにトラックのランダム再生トグル）
- **要望**: トラックのランダム再生を ON/OFF できるチェックボタンを 🔊 ポップアップに追加。
- **設定キー**: `ss_audio_random`（既定 **True** で従来どおりシャッフル再生を維持）。OFF にすると同じフォルダ内をファイル名順（大文字小文字区別なし）でループ。
- **スキャン**: `_scan_audio_folder` が `ss_audio_random` を読むよう変更 [png_viewer.py:5862 付近]。並び替えは `_order_paths(paths, randomize)`（staticmethod）に集約。
- **実行中切替**: `_set_audio_random(flag)` を追加 [png_viewer.py:6120 付近]。cfg 保存 + BGM/音声 両キューを `_reorder_queue` で再整列。**現在再生中の曲は先頭（idx=0）に固定**するので再生は途切れず、次の曲送りから新しい順序が適用される。
- **UI**: 音声グループの下に `🔀 トラックをランダム再生` チェックボックス（`_pop_random`）を新設、`stateChanged → _set_audio_random`。ポップアップを開くたびに cfg からチェック状態を再反映。
- **i18n**: 新規ラベル/ツールチップ 2 キーを `_I18N_TABLE` に ja/en/zh/ko 登録。
- `APP_VERSION` を v2.38.4 → **v2.38.5**。

### 検証
- `.tmp/smoke_v238_5.py`（**15 check**）: `_order_paths` の OFF=名順/ON=同一集合、`_reorder_queue` が再生中を先頭固定＆残りを並び替え、空キュー無変更、`_scan` の cfg 参照、ポップアップの checkbox 生成と接続・開時リフレッシュ、i18n 2キー×3言語、既定 True。加えて offscreen で `_build_volume_popup` 生成とトグル→cfg、実キューでの `_set_audio_random` 動作（再生中=先頭維持・要素保存・playing_path と idx 一致）を実測 PASS。既存 smoke（v2.38.1〜4）も回帰。`py_compile` OK。

---

## [v2.38.4] 2026-11-21

### 変更（環境設定の音量スライダーを廃止）
- **背景**: 音量はスライドショー中の 🔊 ポップアップでいつでも調整でき、環境設定にも音量欄があると重複して意味が無い、という指摘。🔊 側へ一本化。
- **UI 削除**: 音楽タブの BGM 音量スライダー（`_ss_bgm_volume`）と 音声 音量スライダー（`_ss_voice_volume`）の作成・`addRow` を削除 [png_viewer.py:7680 付近 / 7739 付近]。`_save` からも 2 つの音量代入を削除（設定が音量を上書きしない＝値は起動時／🔊 で保存されたものが維持される）。
- **導線**: 音楽タブの注記の下に「※ 音量はスライドショー中の 🔊 ボタン（ポップアップ）で調整します。」を追加し、`_I18N_TABLE` に ja/en/zh/ko を登録。
- **影響なし**: cfg の `ss_bgm_volume`/`ss_voice_volume` キーと 🔊 ポップアップ・`_set_volume`/`apply_audio_settings` の動作はそのまま。音量の永続化と実行中反映は従来どおり。
- `APP_VERSION` を v2.38.3 → **v2.38.4**。

### 検証
- `.tmp/smoke_v238_4.py`: `SettingsDialog` 内に `_ss_bgm_volume`/`_ss_voice_volume` が存在しない／`_save` に音量代入が無い／🔊 ポップアップの音量スライダーと `_set_volume` は維持／注記と i18n キーが登録済み／`py_compile` OK。既存 smoke（v2.38.1/2/3）も回帰 PASS。

---

## [v2.38.3] 2026-11-21

### バグ修正（スライドショー開始の2秒待ち／環境設定から BGM 速度が音声に効かない）
- **症状**: ①▶ SS を押しても約2秒してから動き始める。②環境設定で BGM の再生速度を変えるとスライドの間隔だけ変わり、音楽のテンポが旧速度のまま（「速度調整が効かない」）。
- **①原因**: `_kick_beat_detect` が検出 worker 生存時に `self._beat_worker.wait(3000)` で **UI スレッドを同期ブロック**していた（[png_viewer.py:6287](file:///N:/マイドライブ/png_viwer/png_viewer.py#L6287)）。前の SS の librosa 検出が残っていると ▶ が最大3秒止まる。
- **①非同期化**: 同一曲の検出が進行中なら張り替えず完了を待ち、別曲に変わった場合のみ旧 worker を `cancel()` + `finished→deleteLater` して**待たずに**新 worker を起動。`wait(3000)` を削除し UI ブロックを解消。結果は既存の `_on_beat_detected` の path ガードで古いものを破棄するため正しさは維持。
- **②原因**: `_ensure_audio_players` は音量・速度を **初回のみ**プレイヤーへ適用（`_audio_ready` ガード）。設定ダイアログ確定後は `fv._resync_ss()` だけでスライド間隔は新速度になるが、`_bgm_player.setPlaybackRate()` を再適用しておらず音声テンポが古いままだった。
- **② `apply_audio_settings()` 追加**: 実行中プレイヤーへ設定の音量/速度を再適用するメソッドを新設（[png_viewer.py:5900](file:///N:/マイドライブ/png_viwer/png_viewer.py#L5900)）。MainWindow の設定確定処理で `fv._resync_ss()` の前に呼び（[png_viewer.py:13113](file:///N:/マイドライブ/png_viwer/png_viewer.py#L13113)）、音声テンポもスライド間隔も即反映。🔊 ポップアップの `_set_speed` は従来どおり即時適用。
- `APP_VERSION` を v2.38.2 → **v2.38.3**。

### 検証
- `.tmp/smoke_v238_3.py`: `_kick_beat_detect` が `wait(3000)` を持たない／同一曲 worker 生存中は再 spawn しない／`apply_audio_settings` が `_audio_ready` 時のみ `setPlaybackRate(cfg)` を呼ぶ／MainWindow 確定処理が `apply_audio_settings()` を `_resync_ss()` より前に呼ぶ。既存 smoke（v2.38.1/v2.38.2）も回帰 PASS。`py_compile` OK。

---

## [v2.38.2] 2026-11-21

### 新機能（ボイス音量を 100% 超に増幅）
- **症状と原因**: 「音声だけ小さい」報告。実測で元ボイスが BGM より約 **14.6dB 低い**（voice RMS −26.2dBFS・peak 0.24 / BGM RMS −11.6dBFS）。voice 音量設定は既に 100% だったが、`QAudioOutput.setVolume` は 1.0 超を内部で 1.0 にクランプするため（probe 実測）、スライダーを上げてもこれ以上大きくならなかった。
- **再生前 PCM 増幅で解決**: `_prepare_voice_source()` を追加（[png_viewer.py:5949](file:///N:/マイドライブ/png_viwer/png_viewer.py#L5949)）。voice 音量が 100% 超のとき `soundfile`+`numpy` で元音声を gain 倍→クリップし、`%LOCALAPPDATA%\diffusion_gallery\voice_boost\boost_<hash>.wav` の temp を再生（`_play_voice_current` から呼ぶ [png_viewer.py:5939](file:///N:/マイドライブ/png_viwer/png_viewer.py#L5939)）。100% 以下／非依存環境／読み込み失敗は元パスへ退避。temp 名は 元 path+mtime+size 由来なので音量を変えても同じ tmp を上書きし増殖しない。同一音量は dict キャッシュで再計算しない。
- **voice 音量上限 400%**: 定数 `VOLUME_MAX = 400`（[png_viewer.py:229](file:///N:/マイドライブ/png_viwer/png_viewer.py#L229)）。`_set_volume` は kind 別上限（voice=400 / bgm=100）で、QAudioOutput には常に `min(1.0)` を当て超分は temp 側で掛ける（[png_viewer.py:6044](file:///N:/マイドライブ/png_viwer/png_viewer.py#L6044)）。環境設定と 🔊 ポップアップの voice スライダーも 0〜400%（[png_viewer.py:7712](file:///N:/マイドライブ/png_viwer/png_viewer.py#L7712) / [png_viewer.py:6216](file:///N:/マイドライブ/png_viwer/png_viewer.py#L6216)）。peak 0.24 のため 400% でも無クリップ。
- **依存の optional 化**: `HAS_NUMPY` / `HAS_SOUNDFILE`（[png_viewer.py:215](file:///N:/マイドライブ/png_viwer/png_viewer.py#L215)）。soundfile が無い配布環境では自動で 100% クランプへ退避（既存 `HAS_LIBROSA` と同じ方針）。
- **反映タイミング**: temp 増幅は再生前に適用するため、再生中に 100% 超へ変えると次の音声再生から効く。
- `APP_VERSION` を v2.38.1 → **v2.38.2**。

### 検証
- `.tmp/smoke_v238_2.py`（**10 check**）: 100% 以下は元パス／temp を作らない、300% で temp 生成・**RMS 約3.00x(+9.5dB)**・peak 0.72 で無クリップ・`APP_DIR/voice_boost` 内、同一音量はキャッシュ hit、400% も無クリップ、読み込み失敗は元パス退避。実測 元 rms=0.0488 → 300% rms=0.1465。既存 smoke（v2.38.1/v2.38/v2.37/v2.36）も回帰 PASS。`py_compile` OK。

---

## [v2.38.1] 2026-11-21

### バグ修正（スライドショー再生ボタンの連打で FullViewer だけ落ち・音楽だけ残り再生される）
- **症状**: ▶ SS を連打するとスライドショーのウィンドウ（FullViewer）だけが落ち、その後 BGM だけが再生され続けた。
- **原因**: 停止→再生が高速に交互へ走ると、同一曲でも毎回 `QMediaPlayer.stop(); setSource(); play()` を実行していた（[png_viewer.py:5886](file:///N:/マイドライブ/png_viwer/png_viewer.py#L5886)）。QtMultimedia の `setSource` 連発はネイティブ層で不安定化しやすく、FullViewer のウィンドウが失われても音声は別スレッドで鳴り続け `closeEvent` 経由で止まらない、という状態になる。
- **同一曲は `setSource` しない**: `_play_bgm_current` に `_bgm_playing_path` を導入。同じ曲の再生／再開は `play()` だけで済ませ、`setSource` の多重呼び出しを排除。曲送り（`advance=True`）のみ `setSource` する [png_viewer.py:5880-5892](file:///N:/マイドライブ/png_viwer/png_viewer.py#L5880-L5892)。
- **連打のデバウンス**: `_toggle_ss` で 300ms 未満の連続トグルを無視し、ボタンの見かけを実状態へ戻す。多重な開始／停止そのものを防ぐ [png_viewer.py:6304-6312](file:///N:/マイドライブ/png_viwer/png_viewer.py#L6304-L6312)。
- **終了順序の安全化**: `FullViewer.closeEvent` の最頭で `_stop_beat_sync()` / `_ss_job.stop()` / `_stop_audio_playback()` を呼び、送り・アニメ・ビートのタイマーと音声を先に止めてから後始末する順序へ変更。閉じた後もコールバックが消えた scene へ触れるのと、音楽だけ残り続けるのを防ぐ [png_viewer.py:5687-5701](file:///N:/マイドライブ/png_viwer/png_viewer.py#L5687-L5701)。
- `APP_VERSION` を v2.38 → **v2.38.1** へ [png_viewer.py:213](file:///N:/マイドライブ/png_viwer/png_viewer.py#L213)。

### 検証
- `.tmp/smoke_v238_1.py`（**10 check**）: 初回のみ `setSource`／再生中の連打で増えない／停止後の再開は `play()` のみ／曲送りは `setSource` 実行／`_toggle_ss` 3 連打で `_start_ss` は 1 回・0.3s 経過後は受理／`closeEvent` が `_stop_beat_sync` を最頭で呼ぶ／`APP_VERSION=v2.38.1`。全て PASS。`py_compile` OK。

---

## [v2.38] 2026-11-21

### 変更（アプリ名の正式決定: PNG Metadata Viewer → Diffusion Gallery）
- **表示名を変更**: `APP_NAME` を `"PNG Metadata Viewer"` → **`"Diffusion Gallery"`** に [png_viewer.py:214](file:///N:/マイドライブ/png_viwer/png_viewer.py#L214)。ウィンドウタイトル（`setWindowTitle`）・バージョン情報ダイアログ・`QApplication.setApplicationName`・Windows の AppUserModelID（タスクバー/Alt+Tab）へ自動反映 [png_viewer.py:1000](file:///N:/マイドライブ/png_viwer/png_viewer.py#L1000) / [png_viewer.py:14205](file:///N:/マイドライブ/png_viwer/png_viewer.py#L14205)。ヘッダ docstring と [README.md](file:///N:/マイドライブ/png_viwer/README.md) の見出しも更新。
- **データフォルダを改名＋自動移行**: 既定のデータ置き場を `AppData\Local\png_viewer` → **`AppData\Local\diffusion_gallery`** へ変更 [png_viewer.py:220-222](file:///N:/マイドライブ/png_viwer/png_viewer.py#L220-L222)。`_migrate_legacy_app_dir()` を追加し、**初回起動時**に旧フォルダから `settings.json` / `ratings.json` / `overlay_settings.json` / `bpm_cache.json` / `beat_cache.json` / `meta_cache.json` / `.meta_cache_version` / `thumbs/` / `logo/` を 1 度だけコピーする [png_viewer.py:960-989](file:///N:/マイドライブ/png_viwer/png_viewer.py#L960-L989)。
  - **ガード**: 新しい `settings.json` が既にあれば移行しない（＝起動中の旧プロセスが後から `png_viewer` を上書きしても、新しい実体は最初に一度だけ取り込めば以降は新フォルダが正）。
  - **除外**: 一時ファイル（`tmp*`）・バックアップ（`*.bak*` / `*backup*`）・再生成可能な `meta_cache.pkl` / `debug.log` は引き継がない。
  - **非破壊**: 旧フォルダは削除せずそのまま保持（移行後にユーザーがゴミ箱行きで整理可能）。`thumb_cache_dir` を绝对パスで別ドライブへ移している設定は、`settings.json` ごと引継ぐため追加作業は不要。
  - **反映の順序**: 実行中のビューアは旧コード・旧フォルダに書き続けるため、**全インスタンスを閉じてから新版を起動**するとその起動時に自動移行される（起動時に数百 MB の `meta_cache`/`thumbs` を 1 度コピーするため初回だけ数十秒かかる場合あり）。
- **GitHub リポジトリを改名**: `rock000914/png_viwer` → **`rock000914/diffusion_gallery`**（GitHub REST API で owner 側リネーム）。ローカル `origin` の fetch/push URL を新名へ更新し、`AGENTS.md` / `SECURITY.md` のリポジトリ参照も追随。GitHub は旧名→新名へ自動リダイレクトするため既存の star/fork/issue/リンクは維持される。
- **未変更**: 物理ファイル名 `png_viewer.py` / `png_viewer.spec`、**ローカルフォルダ名** `マイドライブ\png_viwer`、環境変数 `PNG_VIEWER_DEFAULT_FOLDER` は据え置き（コードの file:// 参照やワークスペースパスに影響するため）。旧 `png_viewer` 名義のデータフォルダは `AppData\Local\png_viewer_cache`（現行コードから参照されない遺跡）として残置。
- **README をグローバル化**: 本体 [README.md](README.md)（日本語）を母語のまま最上部に言語ナビ（🌐 English · 日本語 · 简体中文 · 한국어）を置き、翻訳版 [README.en.md](README.en.md) / [README.zh-CN.md](README.zh-CN.md) / [README.ko.md](README.ko.md) を追加。アプリの UI 対応言語（ja/en/zh-CN/ko）と同じ 4 言語で構成・節見出し・コマンドを統一。相互リンクと UTF-8 を検証済み。
- **README を最新機能へ更新（標準粒度）**: 記載が v2.20 頃のまま古くなっていた Highlights / Tech Points / 冒頭本文に、v2.27〜v2.38 で追加した目玉機能を追記。具体に **モデル系統の 17 系統自動判定**（モデル名・生成環境指紋・LoRA 名由来、バッジ/フィルタ/手動タグ付け）、**スライドショー & 🎵BGM 連動**（拍・フレーム数・速度、フェード/スライド/ズーム/パルス等の切替アニメ）、**波形同期・ビート検出・BPM 拍同期**、**ロゴオーバーレイ**、Tech Points に **`librosa`（窓分割で低メモリ）/ `QMediaPlayer` / `QGraphicsScene`+`QTimer` トゥイーン** を反映。4 言語すべてに同期追記し、`##` 見出し 4・言語ナビ・UTF-8・各言語キーワードの存在を検証（ALL GOOD）。

### 検証
- `.tmp/smoke_v238.py`（**22 check**）: `APP_NAME`/`APP_DIR`/`LEGACY_APP_DIR`/`SETTINGS_FILE` の命名、源码の `png_viewer` リテラルがレガシー定数のみ、`_migrate_legacy_app_dir` が設定・各種キャッシュ・`thumbs/`・`logo/` を移行し `meta_cache.pkl`/`debug.log`/`tmp*`/`.bak`/`*backup*` を除外、旧フォルダ保持、**2 回目はガードで上書きしない**、旧フォルダ無しは no-op。**テストは `LOCALAPPDATA` を一時へ退避して実行し、実 AppData に `diffusion_gallery` を作らないことを確認**。既存 `smoke_v236`(79)/`smoke_v237`(25) も `LOCALAPPDATA` 退避で回帰 ALL PASS。`py_compile` OK。

---

## [v2.37] 2026-11-21

### 変更（モデル欄・アドレス欄の横幅と並び替えの配置）
- **モデル選択欄を拡大**: ツールバーのモデル欄 `model_wrap` を 150→**250px**、`_model_cb` を 124→**228px** に拡張し、チェックポイント名が見切れにくくなった [png_viewer.py:9212](file:///N:/マイドライブ/png_viwer/png_viewer.py#L9212) / [png_viewer.py:9218](file:///N:/マイドライブ/png_viwer/png_viewer.py#L9218)。
- **プルダウン内の文字を省略しない**: `_on_model_list_done_guarded` で一覧生成時、`fontMetrics` の最長モデル名幅＋余白を `view().setMinimumWidth()` に設定。ポップアップでは省略記号（…）無く全名称が表示される [png_viewer.py:11194-11198](file:///N:/マイドライブ/png_viwer/png_viewer.py#L11194-L11198)。
- **アドレス欄を短縮**: アドレスグループの `stretch` を 3→**1** に下げ、モデル欄ぶん余白を確保 [png_viewer.py:9302](file:///N:/マイドライブ/png_viwer/png_viewer.py#L9302)。

### 追加（メニューバーに「並び替え」）
- **`並び替え(&R)` メニュー**: メニューバーの表示とツールの間に新設。`SORT_KEYS`（名前/更新日時/作成日時/サイズ/画像サイズ/フォルダー/ランダム）を排他チェック式アクションにし、その下に区切り線と**「↑昇順 / ↓降順」の排他トグル**を追加 [png_viewer.py:8932-8950](file:///N:/マイドライブ/png_viwer/png_viewer.py#L8932-L8950)。単一の「逆順」だと何の逆か分かりにくいとの指摘から、昇順/降順を明示した 2 択にした。
- **ツールバーの並び替え控件は廃止（状態は維持）**: `_sort_cb`/`_sort_dir_btn` はツールバーへ `add_w` せず生成のみ（非表示）にし、メニューから操作。既存の `_apply_filter` は同じ widget を読むためロジック不変 [png_viewer.py:9184-9199](file:///N:/マイドライブ/png_viwer/png_viewer.py#L9184-L9199)。
- **双方向同期**: `_select_sort_key`（メニュー→combo）、`_select_sort_dir`（メニューの昇順/降順→ボタン）、`_sync_sort_menu`（combo/ボタン→メニュー）を追加。combo の `currentIndexChanged` と `_toggle_sort_dir` から同期を発火させ、どの経路で変えてもメニューのチェックが追従する [png_viewer.py:11265-11295](file:///N:/マイドライブ/png_viwer/png_viewer.py#L11265-L11295)。`QActionGroup`（QtGui）を import に追加。
- **I18N**: `並び替え(&R)` を en/zh/ko 登録。昇順/降順は既存の `↑昇順`/`↓降順` キーを流用。

### 削除（Civitai 検索機能）
- **使えない検索を撤去**: 「civitai の検索機能がほとんど機能していない」とのことで、関連 UI とロジックを全削除。
  - 中核 `civitai_open_lora()` / `get_civitai_api_key()` / 定数 `CIVITAI_API_KEY_ENV` を削除 [png_viewer.py:1048](file:///N:/マイドライブ/png_viwer/png_viewer.py#L1048)。
  - MetaPanel のモデル欄🌐ボタン・LoRA 行の🌐ボタン、`with_civ`/`_meta_civ_btns`、未使用シグナル `civitai_requested` を削除。
  - LoRA 使用率分析ダイアログの「🌐 Civitai」ボタン・右クリック「🌐 Civitai で開く」・`_civitai_selected()` を削除。
  - 環境設定の「※ LoRA名クリック時のCivitai検索と連携します」注記と、上記で失われた I18N キー（`Civitaiで検索`/`🌐 Civitai で開く`/`※ LoRA…`）を削除。LoRA 名クリック→タグ絞り込み自体（`tag_search_requested`）は維持。
- 源码中の "Civitai/civitai" 語はヘッダの歴史コメント 1 箇所のみ（実装からは消滅）。

### 検証
- `.tmp/smoke_v237.py`（**25 check**）: メニューに「並び替え」が生成され `SORT_KEYS` 分＋昇順/降順 2 択が存在／`_sort_rev_act` 廃止／`_sort_cb`・`_sort_dir_btn` はツールバー非表示／`_model_cb` 幅 220px 以上／メニュー→combo・combo→メニュー・メニュー→ボタン（昇順/降順）→ボタン→メニュー（click）の双方向同期／未知キーで例外なし。**Civitai 撤去 5 項目**（`civitai_open_lora` 無し／`civitai_requested` 無し／`_meta_civ_btns` 無し／源码に `_civitai_selected`・`_civitai_btn` 無し／"Civitai" 語が歴史コメント 1 のみ）。既存 `smoke_v236`（79 check）と v2.33〜v2.35 系も回帰 PASS。`py_compile` OK。

---

## [v2.36] 2026-11-21

### 追加（モデル系統の大幅拡充）
- **対応系統を 17 系統へ拡張**: `sd / sdxl(xl) / pony / illustrious / noobai / flux / klein / krea / qwen / lumina / anima / minimax / wan / zit / ernie / pid / moss` を系統ドロップダウン・バッジ・フィルタで判別可能に。`BASE_MODEL_GROUPS` と `LINEAGE_BADGES` に対応 ID・略称・色を追加 [png_viewer.py:1069-1160](file:///N:/マイドライブ/png_viwer/png_viewer.py#L1069-L1160)。
- **`classify_base_model()` を優先順位付きキーワード表へ書き換え** [png_viewer.py:1097-1149](file:///N:/マイドライブ/png_viwer/png_viewer.py#L1097-L1149)。個別モデル名を列挙せず、ベースモデルの語（モデル名）で系統を判定する `_LINEAGE_NAME_RULES`（先勝ち順）。新系統は表に1行追加するだけ。
- **短語・多義語の誤爆防止**: 既定は部分一致だが、`anima→animal` / `xl→excellent` / `wan→swan` / `pid→rapid` / `moss→mossy` などを招く語（`sd xl zit pid moss wan2 anima 1.5 14`）は `_LINEAGE_BOUND_TOKENS` で**単語境界照合**に切替。`sdxl` は `xl` より先に評価し SD への誤爆を防止。複合（`sd-xl`/`sd_xl`）、`z-image`/`zimage`、`wan2.1/2.2` にも対応。

### 修正（Anima 生成環境指紋）
- **リネーム済み Anima 派生が「その他(etc)」になる**: `nova3DCGAM_v20` のように名前に "anima" を含まない Anima 派生（Civitai 上の Nova 3DCG AM 等）が `other` → バッジ "etc" に落ちていた。名前で系統が決まらない場合のみ、Anima が Forge Neo / ComfyUI で使う **Qwen3-0.6B TE（`qwen_3_06b`）** を生メタから補完判定 [png_viewer.py:1146-1149](file:///N:/マイドライブ/png_viwer/png_viewer.py#L1146-L1149)。純正 Qwen-Image は別 TE のため `qwen` と混同しない。プロンプト本文からの語検索は誤爆のため行わない（`qwen_3_06b` は模块名由来で本文に現れない）。
- **系統算出をワーカーへ移譲**: `ModelListWorker` は生メタ込みで系統集合と モデル名→系統 対応表を算出し `finished(list, list, dict)`（モデル名一覧＋系統一覧＋対応表）として emit [png_viewer.py:3645-3672](file:///N:/マイドライブ/png_viwer/png_viewer.py#L3645-L3672)。名称だけ渡された後方互換呼び出しは `resolve_lineage(name)` へフォールバック。

### 追加（モデル名→系統の永続レジストリ）
- **`model_lineage` 対応表**: 自動判定で割れない／誤爆するモデルを一度覚えると次回以降も再現する仕組み。`settings.json` の `"model_lineage": {"<モデル名>": "<系統ID>"}` に保存し、同ファイルを直接編集して手動で追加/修正/削除できる。モジュール関数 `set_lineage_overrides()/get_lineage_overrides()/resolve_lineage()` を追加 [png_viewer.py:1174-1204](file:///N:/マイドライブ/png_viwer/png_viewer.py#L1174-L1204)。
- **判定の単入口 `resolve_lineage(name, raw)`**: 保存対応を最優先に引き、無ければ `classify_base_model()` にフォールバック。バッジ・系統フィルタ・モデルフィルタ・系統ドロップダウンの全経路を `classify_base_model` → `resolve_lineage` に統一し、1つのモデル名の系統がどの画面でも一致する（=「モデルで絞り込んでも反映される」）[png_viewer.py:3561](file:///N:/マイドライブ/png_viwer/png_viewer.py#L3561) / [png_viewer.py:3664](file:///N:/マイドライブ/png_viwer/png_viewer.py#L3664) / [png_viewer.py:4320](file:///N:/マイドライブ/png_viwer/png_viewer.py#L4320)。
- **自動保存の方針**: `ModelListWorker` が モデル名→系統 の対応表も emit（`finished(list, list, dict)`）し、`_persist_lineage_overrides()` が settings へマージ。既存キー（手動編集の可能性）は上書きせず、`other`（未分類）は保存しない（将来の判定改善で再評価される余地を残す）。変更時だけ `save_cfg` + バッジ再描画 [png_viewer.py:11038-11066](file:///N:/マイドライブ/png_viwer/png_viewer.py#L11038-L11066)。起動時は MainWindow で `set_lineage_overrides(cfg["model_lineage"])` を復元 [png_viewer.py:8487](file:///N:/マイドライブ/png_viwer/png_viewer.py#L8487)。

### 修正（判定順序バグ：Illustrious 等が SDXL に吸収される）
- **`sdxl` を最優先にした不具合**: 初版の `_LINEAGE_NAME_RULES` で汎用 `sdxl` を先頭に置いたため、Illustrious/Pony/NoobAI（SDXL ベースで名前に "SDXL/XL" を併記することが多い）が `sdxl` に誤判定され系統が乱れた。順序を「**特定系統（anima/illustrious/pony/noobai/…）→ 汎用（sdxl複合 → sd → 単独 xl）は最後**」に再配置 [png_viewer.py:1097-1128](file:///N:/マイドライブ/png_viwer/png_viewer.py#L1097-L1128)。`AnimagineXL` 等は従来どおり `xl` 境界で `sdxl`、`illustriousSDXL` 系は `illustrious` に戻る。
- **既存 `model_lineage` の修復**: バグ中に自動保存された誤エントリへ反映。`resolve_lineage` は保存値を優先するため、**汎用(sd/sdxl/other)→特定系統への昇格のみ**を名前再判定で検出し 4 件を修正（`waiIllustriousSDXL_v150/160/170`→illustrious、`autismmixSDXL_autismmixPony`→pony）。raw 指紋由来の anima 等は name 再判定で other に落ちるため非対象（保持）。作業前に `settings.json` を同フォルダへバックアップ済み。
- **再判定の案内**: 判定を今後改良したら、`settings.json` の `model_lineage` 該当キー（または全体）を削除して再スキャンで付け直せる（スキャンは raw を持つので anima 指紋も復元）。手動確定の値は残す。

### 追加（LoRA 名による補助判定）
- **ベース名の薄いモデルを LoRA 名で救う**: `pornmasterAnime_ilV5` のようにチェックポイント名に系統語が薄く `other` になるモデルは、併用 LoRA 名（例 `*-illustriousxl-lora`）がベース系統を示す点を利用。`resolve_lineage(model, raw, loras)` に拡張し、**名前が other のときだけ** LoRA 名から `illustrious / pony / noobai / flux / qwen / lumina / minimax / krea / klein / wan / zit / ernie / moss` を補助判定。異種 LoRA での誤爆を防ぐため `anima` と汎用 `sd/xl` は補助候補から除外し、名前が既に `sdxl` 等のときは発動しない。badge/フィルタ/ワーカー/系統ドロップダウンの全経路が `m["loras"]` を渡す。 [png_viewer.py:1207-1244](file:///N:/マイドライブ/png_viwer/png_viewer.py#L1207-L1244)
- **手がかりゼロのモデルはレジストリで確定**: `spicymix_v2` は名前・LoRA・生成環境すべてに系統語が無く自動判定不能。`model_lineage` に `"spicymix_v2":"sdxl"` を追記して確定（作成前に settings.json をバックアップ）。同種の既知別名モデルも同じ要領で1行追加できる。

### 追加（ComfyUI-Manager の `.cm-info.json` を系統シードに）
- **オフラインで権威値を取り込む**: ComfyUI-Manager がダウンロード時にモデル横へ書く `<name>.cm-info.json` の `BaseModel`（例 `Illustrious / Anima / Pony / NoobAI / SD 1.5 / SDXL 1.0 / Flux.1 D / Qwen / MOSS Image / MiniMax H3 / Krea 2 …`）は、Civitai が著者が宣言した系統を記録した権威データ。ネットワークも API も使わず、ローカル走査だけで系統が確定できる。チェックポイント名（=PNG の `Model:` = safetensors の stem）で `model_lineage` に反映する harvest を実施（`.tmp/cm_harvest.py`、再実行で追補可能）。`Unknown`/`Other`・VAE 誤ラベル（`sdxl_vae` 等）は除外。
- **今回の実データ反映（H:\StabilityMatrix\Models、checkpoint sidecar 31 件中 30 件を系統化）**: 追加 7（`One obsession_Matureanima29B`→anima, `animeCollection_v20`→illustrious, `beautifulRealistic_v7`→sd, `novaMatureAM_v2029B`→anima, `pornmasterAnime_ilV5`→illustrious, `realBeautifulAsian_v10`→sd, `v1-5-pruned-emaonly`→sd）／上書き 4（`waiIllustriousSDXL_v160/170`: sdxl→illustrious, `dogepointNAI_dogenaiBETAEPS`: anima→illustrious, `pornmasterPro_noobV1VAE`: noobai→illustrious）。作成前に settings.json をバックアップ（`*.bak_*_pre_cmharvest`）。registry は 109→116 件。
- **設計方針**: ランタイムに cm-info を読む仕組み（モデル root 設定＋毎画像 IO）は重いので不採用。registry を唯一の真実ソースとし、オフライン harvest と自動保存・手動編集で維持する。sidecar の無い rename 系（`spicymix_v2` 等）は従来どおり registry 1 行で確定。

### 修正（起動時にレジストリの残骸を自己修復）
- **症状**: `waiIllustriousSDXL_v170` 等が `sdxl` 表示のまま `illustrious` に戻らない。分類器自体は正しい（illustrious）が、**判定順序バグの時期に `model_lineage` へ誤値 `sdxl` が凍結**され、override が最優先で上書きしていた。
- **ファイル編集が効かない理由**: 起動中のビューアが起動時の古いメモリを `save_cfg` で丸ごと settings.json に再書き込みするため、外部からの直接編集（harvest 含む）は次の保存で潰れる（実測: 116→clobber→140、wai は sdxl に逆戻り、`spicymix` も別値へ変化）。**恒久策はアプリ側のコード修正のみ**。
- **`reconcile_lineage_overrides()`（[png_viewer.py:1201-1220](file:///N:/マイドライブ/png_viwer/png_viewer.py#L1201-L1220)）**: 起動時に `model_lineage` を読み込んだ直後、**保存値が汎用 `sd`/`sdxl` のキーだけ**を現 `classify_base_model(name)` が弾く**特定系統へ再昇格**し、変更があれば即 `save_cfg` で永続化 [png_viewer.py:8548-8557](file:///N:/マイドライブ/png_viwer/png_viewer.py#L8548-L8557)。`other`（=分類不能）は触らないので、`spicymix` の様な手動確定値や `nova*` の anima/raw 指紋・cm-info 由来の具体値は保持される。以後スキャンの `_persist` は既存キーを新規追加で上書きしないので修復値は維持される。
- **反映にはビューアの再起動が必要**（起動中プロセスは修正前のコード）。

### 追加（系統の手動タグ付け UI）
- **判定できないモデルは右クリックで直接タグ付け**: 詳細パネルのモデル欄を右クリックすると系統メニュー（illustrious / pony / noobai / flux / klein / krea / qwen / lumina / anima / minimax / wan / zit / ernie / pid / moss / その他）が出て、選んだ系統を `model_lineage` に保存する。Civitai API 等を用意しなくても、`etc` になった既知モデルをその場で確定できる。 [png_viewer.py:8316-8337](file:///N:/マイドライブ/png_viwer/png_viewer.py#L8316-L8337)
- **データフロー**: MetaPanel が `lineage_set_requested(model, family|None)` を emit → MainWindow `_set_model_lineage` が registry へ書込（`None`=解除で自動判定復帰）→ `save_cfg` → 可視セルのバッジ更新・系統/モデルのドロップダウン再生成・絞り込み再評価 → ステータスバー表示。override 最優先なので既存の自動判定より勝り、以後の経路（badge/フィルタ/一覧）に即反映される。 [png_viewer.py:7846](file:///N:/マイドライブ/png_viwer/png_viewer.py#L7846) [png_viewer.py:11122-11150](file:///N:/マイドライブ/png_viwer/png_viewer.py#L11122-L11150)
- **モデル欄のツールチップ**に現在適用中の系統表示と右クリックの案内を追加。

### 検証
- `.tmp/smoke_v236.py`（**79 check**）: 17 系統それぞれの名称→系統、`sdxl` が `xl`/`sd` より優先、単語境界ガード（swan/rapid/animal/excellent/mossy 等で誤爆しない）、実画像相当 raw→anima・名称のみ→other、pony が指紋より優先、`GROUP` と `BADGE` のキー一致。**判定順序回帰（illust/pony + SDXL 併記で特定系統が勝つ／純正 sdxl・単独 xl は sdxl）**。**LoRA 補助 9 項目（illustriousxl/pony/noobai 救済・`anima` は補助不採用・名前優先・`sdxl` 時は非発動・手がかり無し→other）**。レジストリは保存対応が自動を上書き／不正系統IDは除外／`other` 非保存／既存キー非上書き／新規のみ追加／変更時だけ再描画。実 PNG `00159-2971785256.png` の end-to-end 判別 = `anima`（手動 override で `other` に変更可）。既存 smoke（v2.33〜v2.35.2）も回帰 PASS。cm-info harvest は権威 `BaseModel` 分布・VAE 誤ラベル除外・`--apply` 前後の差分表示と invalid-value 0 件を実測確認。**reconcile 起動修復 8 項目（wai/autismmix の sdxl→特定へ昇格・手動 flux/分類 other の sdxl/anima 具体値は保持・変無なら None）**。**手動タグ付け 9 項目（`_set_model_lineage` が registry 書込→resolve 反映／一覧・フィルタ・バッジ更新／不正系統は無視／解除で自動復帰、と配線の存在確認）**。実 PNG `00101-3639050915.png`（`waiIllustriousSDXL_v170`）の registry 誤値 `sdxl` が reconcile で `illustrious` へ修復されることを実データで確認。

---

## [v2.35.3] 2026-11-21

### 新機能（パルス拍数）
- **パルスのドクン回数を 1/2/3 から選択**: 「パルスが2拍でスライドする。1拍にしたいが2拍・3拍も残したい」に対応。環境設定 > FullViewer のアニメグループに「パルス拍数（ドクン回数）」コンボ（1拍/2拍/3拍、既定 **1拍**）を追加し `ss_anim_pulse_beats` に保存 [png_viewer.py:7364-7375](file:///N:/マイドライブ/png_viwer/png_viewer.py#L7364-L7375)。`_anim_step` の pulse は `1.0 + 0.15*abs(sin(π·n·e))` で **n 個のドクン**を同じ長さ内で刻む [png_viewer.py:5488-5492](file:///N:/マイドライブ/png_viwer/png_viewer.py#L5488-L5492)（`_anim_pulse_beats()` は 1..3 にクランプ [png_viewer.py:5307](file:///N:/マイドライブ/png_viwer/png_viewer.py#L5307)）。

### 修正
- **ストライプ（スプライト）が機能しない**: `_paint_stripe` は `_stripe_px` を `QPainter` で描画時に暗黙的共有からデタッチするが、`_stripe_item` は旧バッファを参照したままだったため実アプリで縞が更新されず「動かない」ように見えた。描画後に必ず `self._stripe_item.setPixmap(px)` で再アタッチするよう修正 [png_viewer.py:5523-5528](file:///N:/マイドライブ/png_viwer/png_viewer.py#L5523-L5528)。
- **スライド（左右上下）を進み/戻るで方向反転**: `_next` で `_slide_dir=1`、`_prev` で `_slide_dir=-1` を設定 [png_viewer.py:5593](file:///N:/マイドライブ/png_viwer/png_viewer.py#L5593) / [png_viewer.py:5605](file:///N:/マイドライブ/png_viwer/png_viewer.py#L5605)。`_start_transition` が state に `dir` を保持し、`_anim_step` の slide_lr/slide_ud が `d*w*(1-e)` / `d*h*(1-e)` で方向付きワイプ [png_viewer.py:5477-5482](file:///N:/マイドライブ/png_viwer/png_viewer.py#L5477-L5482)。次へは右/下から、前へは左/上から新画像が滑り込む。

### 検証
- `.tmp/smoke_v235.py` に追加: パルス beats=1/2/3 でドクン回数 1/2/3・既定1・1..3クランプ、slide dir が +1/-1 で符号反転、ストライプの `_stripe_item.pixmap()` に新画像ピクセルが反映（再アタッチ確認）。既存 smoke（v2.33〜v2.35.2）も回帰 PASS。

---

## [v2.35.2] 2026-11-21

### 修正（ビューアー起動時にアニメが走る）
- **起動時にスライドアニメが再生される**: `show()` 由来の `resizeEvent` と `QTimer.singleShot(30, _show_image)` により、ビューアー起動直後に**同一画像のロードが複数回**走っていた。`_on_pixmap_loaded` は `_shown_once`（初回のみ非遷移）で判定していたため、2回目以降の同一画像ロードで `_shown_once=True` かつ旧 pixmap ありとなり、**同じ画像同士を slide_lr で遷移**させていた（＝起動するとアニメが始まる／旧画像が横に残骸化）。
- **判定を「表示中パスが変わったときだけ遷移」へ変更**: `_cur_path` を導入し、`_on_pixmap_loaded` で `path != self._cur_path` のときのみ `_start_transition`。同一画像の再表示（起動時の多重ロード・resize・キャッシュ再ヒット）は `_commit_new` で即時確定する [png_viewer.py:5230-5239](file:///N:/マイドライブ/png_viwer/png_viewer.py#L5230-L5239)。実送り（次/前・SS）はパスが変わるので従来どおりアニメ再生。
- 検証 `.tmp/smoke_v235_2.py`: 同一パスの 1〜3 回目ロードで遷移しない／別パスへの送りでは遷移する／Y→X の巻き戻しも遷移、を offscreen で確認。既存 smoke（v2.33〜v2.35.1）も回帰 PASS。

---

## [v2.35.1] 2026-11-21

### 修正（スライドアニメの残骸）
- **スライド左右/上下で旧画像が横に残る**: `slide_lr` / `slide_ud` は旧オーバーレイ `_fx_item` を画面外へ動かしていたため、新画像（例 896px）がビューポートより狭い場合、動いた旧画像が覆い尽くされず黒帯側に「残骸」として残っていた。方向ワイプ方式へ変更し、**旧画像は中央に固定したまま新画像を zValue 昇格で上からスライドさせ、完全に覆い尽くす**ようにした。これで置き去りが発生しない [png_viewer.py:5428-5438](file:///N:/マイドライブ/png_viwer/png_viewer.py#L5428-L5438) / [png_viewer.py:5458-5461](file:///N:/マイドライブ/png_viwer/png_viewer.py#L5458-L5461)。
  - `_start_transition`: kind がスライドのとき `_fx_item.setZValue(5)` / `_pix_item.setZValue(10)`（新が旧を上から覆う）。フェード/ズーム/パルスは従来どおり旧を上に薄く消す。
  - `_anim_step`: スライド分岐から `fx.setPos(...)` を削除し、旧画像を動かさない。
- 実測設定 `ss_anim_type=slide_lr / ss_anim_ms=350` で再現・検証。完走時に新画像が中央・旧非表示・zValue リセットされることを `.tmp/smoke_v235.py`（[slide wipe] 4項目）で確認。既存 smoke（v2.33/v2.34/v2.34.1/v2.35）も回帰 PASS。

---

## [v2.35] 2026-11-21

### 新機能（スライド切替アニメ）
- **パルス（ドクン）**: 送り時に新画像を「拡大→元へ戻る」キックリズムで跳ねさせる。`_anim_step` の `pulse` 分岐で、回転中心を画像中央に置いた `_pix_item.setScale(1.0 + 0.15*sin(π·e))` と、旧オーバーレイ `_fx_item` を前半で消す合成 [png_viewer.py:5436-5470](file:///N:/マイドライブ/png_viwer/png_viewer.py#L5436-L5470)。`e=0/1` で scale=1.0、`e=0.5` で約 1.15 の山になる。
- **ストライプ（グリッチ）**: 新画像を縦縞でランダム順にアセンブルし、横ずれ付きでグリッチ風に現す。`setClipPath` が PySide6 の `QGraphicsItem` に未公開のため、`_stripe_item`（初回のみ生成・使い回し）に **再利用する合成 QPixmap** へ「旧画像 +  Revealed 縞スライス」を 1 フレームずつ `QPainter.drawPixmap` 合成して描く [png_viewer.py:5355-5404](file:///N:/マイドライブ/png_viwer/png_viewer.py#L5355-L5404) / [png_viewer.py:5472-5495](file:///N:/マイドライブ/png_viwer/png_viewer.py#L5472-L5495)。解像度は長辺 1280px にダウンスケールして描画負荷を抑制。ユーザーの「後で消すかも」に備え既定のランダムプールからは除外（種類で直接選べば使える）。
- **ランダムで使う種類を選択可能に**: 環境設定 > FullViewer のアニメグループに種別チェックボックス（フェード/スライド左右/スライド上下/ズーム/パルス/ストライプ）を追加し、`ss_anim_pool` に保存 [png_viewer.py:7302-7323](file:///N:/マイドライブ/png_viwer/png_viewer.py#L7302-L7323) / [png_viewer.py:7600-7603](file:///N:/マイドライブ/png_viwer/png_viewer.py#L7600-L7603)。種類=「ランダム」のとき `_anim_pool()` がチェック済みのものだけから抽選するので、使いたくないアニメを除外できる [png_viewer.py:5297-5312](file:///N:/マイドライブ/png_viwer/png_viewer.py#L5297-L5312)。種別リストは `ANIM_KINDS` / 既定 `ANIM_DEFAULT_POOL` に集約。

### 修正
- **ビュアー表示時にアニメの残骸が後ろに残る**: オーバーレイ（`_fx_item` / 新設 `_stripe_item`）の退避漏れと、閉じる際に進行中のアニメがそのまま残る問題を解消。`_hide_fx()` を pos/scale/opacity まで完全リセット化し `_hide_stripe()` を追加、`_commit_new`/`_finish_transition` で両オーバーレイを確実に非表示＋zValue/変換を初期化 [png_viewer.py:5318-5352](file:///N:/マイドライブ/png_viwer/png_viewer.py#L5318-L5352)。加えて初回は遷移せず即時確定する `_shown_once` ガード [png_viewer.py:5231-5235](file:///N:/マイドライブ/png_viwer/png_viewer.py#L5231-L5235)、`closeEvent` で `_finish_transition()` を呼んで閉じる瞬間の残骸も除去 [png_viewer.py:5531-5536](file:///N:/マイドライブ/png_viwer/png_viewer.py#L5531-L5536)。

### 検証
- `.tmp/smoke_v235.py`: `ANIM_KINDS`/プール、`_anim_type` の固定/ランダム（プール限定）、`pulse` が中間で拡大し終端 1.0、`stripes` が `_stripe_item` を表示し合成後に非表示、`_shown_once` で初回非遷移、`closeEvent` 相当で `_finish_transition` 後にオーバーレイが全て hide されることを offscreen で検証。既存 smoke（v2.33/v2.34/v2.34.1）も回帰 PASS。

---

## [v2.34.1] 2026-11-21

### 変更（スライドショー音楽と SS の連動）
ユーザー指摘の3点を、🎵（スライドショー音楽）と▶SS の関係を「SS に連動」へ作り替えて解消した。
- **🎵 を ON にしても勝手に音楽が始まらない**: 🎵 は「音楽スライドショーの Arm（武装）スイッチ」に変更。ON 時はプレイヤー準備とキュー作成のみ行い、実際に鳴らすのは ▶SS の開始時（`_start_ss` → `_start_audio_playback`）。SS 実行中に 🎵 を切り替えたときだけ即時に再生/停止する [png_viewer.py:5616-5663](file:///N:/マイドライブ/png_viwer/png_viewer.py#L5616-L5663)。
- **スライドショーを止めると音楽も止まる**: `_toggle_ss` の停止分岐で `_stop_audio_playback()` を呼び、BGM/音声を SS と一緒に停止 [png_viewer.py:5991-5998](file:///N:/マイドライブ/png_viwer/png_viewer.py#L5991-L5998)。
- **送り拍数を 1 にすれば速くなる（実行中でも即時反映）**: `_resync_ss()` を新設し、拍・BPM・波形同期・再生速度・フレーム数を再適用。環境設定 OK 後（`MainWindow._open_settings`）と 🔊 ポップアップで速度変更時（`_set_speed`）に、実行中の SS へ呼ぶ [png_viewer.py:6013-6035](file:///N:/マイドライブ/png_viwer/png_viewer.py#L6013-L6035) / [png_viewer.py:5698](file:///N:/マイドライブ/png_viwer/png_viewer.py#L5698)。波形同期は beat 数で送り時刻を組み直し現在位置から再スケジュール、BPM 同期は間隔を再計算。
- 補助メソッド `_ss_running()` / `_scan_if_empty()` / `_start_audio_playback()` / `_stop_audio_playback()` を追加し、既存の `_play_bgm_current`・`_on_beat_detected` の SS 実行判定を `_ss_running()` に統一。

---

## [v2.34] 2026-11-21

### 新機能
- **スライド切替アニメーション**: スライドショーの送りを演出付きで切り替える。環境設定 > FullViewer タブに「スライド切替アニメーション」グループ（ON チェックボックス / 種類コンボ / 長さ ms スピン）を追加 [png_viewer.py:6982](file:///N:/マイドライブ/png_viwer/png_viewer.py#L6982)。設定キー `ss_anim_enabled` / `ss_anim_type` / `ss_anim_ms`。
  - 種類: フェード（旧画像を不透明度 1→0 のディゾルブ）/ スライド左右 / スライド上下 / ズームイン / **ランダム（毎回くじ）** [png_viewer.py:5262-5360](file:///N:/マイドライブ/png_viwer/png_viewer.py#L5262-L5360)。
  - 実装: 旧 pixmap を `_fx_item`（zValue 10, 新画像矩形へ拉伸）に退避し、`_anim_timer`（16ms tick）で smoothstep 補間した進捗を item の `opacity` / `pos` / `scale` へ直接適用する。`_on_pixmap_loaded` で `setPixmap` 前に旧 pixmap を捕捉して `_start_transition()` を呼ぶ。`QGraphicsPixmapItem` は QObject でないため `QPropertyAnimation` の対象にできず、タイマー駆動の自前トゥイーンを採用した。送り間隔が短くても前のアニメを `_finish_transition()` で即時確定してから再開するため、連打でも破綻しない [png_viewer.py:5228-5360](file:///N:/マイドライブ/png_viwer/png_viewer.py#L5228-L5360)。

### 変更
- **⚙（環境設定）ボタンはビュアーから開くと 🎵 音楽タブへ直行**するようにした。`_open_settings_from_viewer` → `mw._open_settings("music")`、`SettingsDialog.focus_music_tab()`（最終タブへ切替）を追加 [png_viewer.py:5618-5625](file:///N:/マイドライブ/png_viwer/png_viewer.py#L5618-L5625) / [png_viewer.py:12467-12469](file:///N:/マイドライブ/png_viwer/png_viewer.py#L12467-L12469)。ボタンツールチップも「環境設定（音楽タブへ）」に変更。
- **波形同期の送り拍数を選択可能に**: 元々 `送り拍数`（`ss_bgm_beat`）を波形同期でも使用していたが分かりにくかったため、ラベルを「送り拍数（BPM・波形同期 共通）:」に変更し、選択肢に **16 拍** を追加（1/2/4/8/16）。波形同期のヒントにも拍数で間隔を選べる旨を明記 [png_viewer.py:7206-7216](file:///N:/マイドライブ/png_viwer/png_viewer.py#L7206-L7216)。

### 検証
- `.tmp/smoke_v234.py`: ① `focus_music_tab` で音楽タブ（最終インデックス）へ切替、② `_open_settings_from_viewer("music")` の委譲、③ `_anim_enabled/_anim_ms/_anim_type` の読取とランダム選択、④ `_start_transition` が kind ごとに `_fx_item` 表示・`_anim_ops` 起動・完了後に最終状態へ戻ることを offscreen で検証。
- 既存 smoke（v2.32 群・v2.33 波形同期）も回帰 PASS。

---

## [v2.33] 2026-11-21

### 新機能
- **波形同期（実ビート時刻追従）**: スライドショーの送りを、固定 BPM 値ではなく楽曲で実際に検出したビート時刻に合わせられるようにした（音楽ソフトのビートマーカー相当）。環境設定 > 🎵 音楽 にチェックボックス [png_viewer.py:7092](file:///N:/マイドライブ/png_viwer/png_viewer.py#L7092)、設定キー `ss_bgm_wavesync`。
  - `detect_beats(path, ...)`: librosa で窓分割ロード（既定 30 秒窓, sr=22050, hop=512）し、onset envelope を連結 → `beat_track` → ビート時刻リストを返す [png_viewer.py:6859](file:///N:/マイドライブ/png_viwer/png_viewer.py#L6859)。フルロード（89 分曲で約 2.9GB）や `librosa.stream`（0.11.0 では block_length 無視で 9.9GB かつ二重計数のバグ）を避け、**ピークメモリ 22MB / 約 92 秒 / 11,578 拍**（フルロードの ground truth 11,564 拍・先頭拍 2.0s・平均 461ms と一致）を実現。結果は `beat_cache.json` に mtime/size/sr/hop 付きでキャッシュ。
  - `_BeatDetectWorker(QThread)`: 全曲解析を裏スレッドで実行し、UI を止めない [png_viewer.py:6912](file:///N:/マイドライブ/png_viwer/png_viewer.py#L6912)。`cancel()` 対応。
  - `_start_beat_sync()` / `_schedule_next_beat_slide()` / `_on_beat_slide()`: 送り拍数（`ss_bgm_beat`）でビート列を間引き、`QMediaPlayer.position()` に対して `bisect` で次の送り時刻を探し、one-shot QTimer で `(next − pos)/再生速度` ms 後に `_next()` を発火 [png_viewer.py:5801-5843](file:///N:/マイドライブ/png_viwer/png_viewer.py#L5801-L5843)。
  - 優先順位: **波形同期 > BPM 拍同期 > フレーム数固定**。`_start_ss()` は wavesync ON かつ音楽再生中なら実ビートを優先し、ビート列が無い（解析中）間は固定/BPM 間隔で送り続け、検出完了時に `_on_beat_detected()` が実ビートへ昇格 [png_viewer.py:5845](file:///N:/マイドライブ/png_viwer/png_viewer.py#L5845)。
  - トラック変更（`_play_bgm_current`）でビート列を破棄して再検出、音楽停止（`_stop_music`）で固定間隔へ降格、一時停止（`_on_bgm_playback_state`）でタイマー停止／再開で再スケジュール。

### 検証
- 窓分割ビート検出の実測（`.tmp/measure_beats_window.py`）: 89.1 分 / 179 窓 / py-mem-peak **22MB** / onset 86.6s + beat_track 5.2s、ビート数がフルロード計測値と一致。
- 構文・i18n 整合: AST parse OK、`_I18N_TABLE` 630 エントリ（+3）・Unicode ソート順維持。

---

## [v2.32.4] 2026-11-21

### バグ修正
- **スライドショーの送り間隔（フレーム数）スピンがキーボードで変更できない**問題を修正。v2.27 の重なり修正時に `self._ss_spin.setFocusPolicy(Qt.FocusPolicy.NoFocus)` を設定していたため、フォーカスを受け取れず数字入力も矢印増減も効かなかった。
  - `NoFocus` → `StrongFocus` に変更し、編集を可能に [png_viewer.py:4787-4791](file:///N:/マイドライブ/png_viwer/png_viewer.py#L4787-L4791)。
  - `editingFinished` → `_on_ss_spin_done()` でフォーカスをビューアへ返し、編集直後から `S`/`←→`/`Space` などのホットキーを再使用可能に [png_viewer.py:5712-5714](file:///N:/マイドライブ/png_viwer/png_viewer.py#L5712-L5714)。
  - `valueChanged` → `_on_ss_spin_changed()`。スライドショー実行中にフレーム数を変えると、拍同期（BGM）でない場合のみタイマー間隔へ即時反映（120F=2000ms → 60F=1000ms など）。拍同期中はフレーム数が基準でないので再適用しない [png_viewer.py:5716-5722](file:///N:/マイドライブ/png_viwer/png_viewer.py#L5716-L5722)。

### 検証
- `.tmp/smoke_v232_4.py`（`windows` 実機 + `QTest`）: ①focusPolicy=StrongFocus、②`keyClicks("120")+Enter` で値=120、③編集完了でフォーカスが FullViewer へ戻る、④↑↓で 121/120 に増減、⑤SS 実行中に 60F へ変更すると `QTimer.interval()` が 2000→1000ms へ再適用。全 PASS。
- 既存 smoke（v2.32 OSD / v2.32.2 最大化復元 / v2.32.3 ポップアップクランプ）も回帰 PASS。

---

## [v2.32.3] 2026-11-21

### バグ修正
- **🔊 音量・速度ポップアップが最大化画面の右端で画面外にはみ出し、スライダーのノブ・速度スピン・ヒントが切れて見えない**問題を修正（ユーザー添付の 2560x1440 スクリーンショットで確認: ポップアップが右画面外へ約 245px はみ出し、`※ ホットキー:[] = BGM` までで途切れていた）。
  - `_open_volume_popup`: ポップアップ表示前に `ensurePolished()` + `adjustSize()` でサイズを確定し、`_build_adv_search_popup` と同じ画面クランプ（右/下へみだしたら画面内に寄せる、下余白が無ければ上へ出す）を追加 [png_viewer.py:5592-5620](file:///N:/マイドライブ/png_viwer/png_viewer.py#L5592-L5620)。`btn.screen()` を使うのでマルチモニタでもポップアップが属すべき画面内に収まる。
  - `_build_volume_popup`: 幅を 360 → 440px に拡大 [png_viewer.py:5627](file:///N:/マイドライブ/png_viwer/png_viewer.py#L5627)。ヒントラベルに `setWordWrap(True)` を追加 [png_viewer.py:5683](file:///N:/マイドライブ/png_viwer/png_viewer.py#L5683)（英語訳 `※ Hotkeys: [ ] = BGM ±5%, { } = voice ±5%` が日本語原文より長く、固定幅だと末尾が切れるため）。

### 検証
- `.tmp/smoke_v232_3.py`: `windows` 実機で 🔊 ボタンを右端付近へ寄せポップアップを開き、`popup.geometry()` の 4 辺がボタン所在画面の `availableGeometry()` 内に収まることを確認。修正前: `x=-360`（画面外）で FAIL、修正後: `x=1442, w=440` で `POPUP_CLAMP_OK`。
- 既存 `.tmp/smoke_v232.py` / `.tmp/smoke_v232_2.py` も引き続き PASS。

---

## [v2.32.2] 2026-11-21

### バグ修正
- **最大化ウィンドウをタイトルバードラッグで解除すると縦幅が最小サイズに潰れる**問題を修正（Windows 実機で再現確認: 1600x900 画像で復元後 `936×124`、修正後 `1340×864`）。
  - **FullViewer**: `_start_maximized=True` 起動時に `showMaximized()` を呼ぶ前に、画像アスペクトと画面利用率 75% から妥当な「復元サイズ」を計算して `resize()` + `move()` + `_normal_size` 登録を追加 [png_viewer.py:4911-4935](file:///N:/マイドライブ/png_viwer/png_viewer.py#L4911-L4935)。Qt はこの事前ジオメトリを「normal geometry」として保持し、OS のドラッグ解除時にそこへ戻る。
  - **MainWindow**: `_restore_geometry()` で `restoreGeometry()` が失敗した場合（`geometry` が未保存 or 壊れている）に、`showMaximized()` 前に画面比 60%（最低 900×600）の復元サイズを登録するガードを追加 [png_viewer.py:9456-9476](file:///N:/マイドライブ/png_viwer/png_viewer.py#L9456-L9476)。
  - 両箇所とも、事前にウィンドウが表示済みで normal geometry が確立されている経路（`_toggle_fullscreen` など）は影響なし。

### 検証
- `.tmp/smoke_v232_2.py`: `windows` プラットフォームで実ウィンドウを作り、`showMaximized()` → `showNormal()` 後の geometry が width>=640 かつ height>=480 を確認。修正前: `h=124` で FAIL、修正後: `h=864` で PASS。
- 既存 `.tmp/smoke_v232.py` (音量 OSD) も引き続き `SMOKE_OK`。

---

## [v2.32.1] 2026-11-21

### バグ修正
- **没入モードで音量 OSD が見えなかった問題を修正**。v2.32 の音量ホットキー表示は `info_lbl`（ツールバー内）に書き込んでいたが、Space/F11 で `_toolbar.hide()` されると通知自体も消える。`.hide()` 前に `_show_image` の `setText` → `hide` 復元タイマーも走るため、ユーザーは音量変更を検知できなかった。
  - `FullViewer.__init__` の `_scene_widget` 直下に浮遊 `QLabel _vol_osd`（`WA_TransparentForMouseEvents`、暗色半透明背景+シアン文字）を追加。`_vol_osd_timer` (2 秒, singleShot) で自動 hide。
  - `_flash_volume(kind, value)` は OSD の `setText` → `_update_osd_pos` → `show/raise_` → `timer.start(2000)` の流れに統一。連続キー入力時はタイマーが再スタートし、2 秒表示が伸びる。OSD 未作成時は info_lbl にフォールバック。
  - `_update_osd_pos()` はシーン左下 12px マージン、極小サイズ時のみ右端に収める。viewport の `QEvent.Type.Resize` を処理する `eventFilter` 内で再配置。
  - info_lbl は画像情報のみに専念し、音量変更では触らない（二重表示回避）。

### 内部
- `APP_VERSION` を `v2.32` → `v2.32.1` へパッチ bumps。
- `.tmp/smoke_v232.py` に OSD 表示 + タイマー起動 + 連続押下時のテキスト切替アサーションを追加。

---

## [v2.32] 2026-11-21

### 新機能
- **ビュアーにズーム率を % 表示**。`FullViewer._show_image` の info_lbl が `zoom:1.0x` 形式だったが、`ズーム:100%`（`Te('ズーム:')` + `self._zoom*100:.0f`）へ変更 [png_viewer.py:5146](file:///N:/マイドライブ/png_viwer/png_viewer.py#L5146)。等倍=100%、2倍=200% が直感的に分かる。
- **音量調整ホットキー**を `keyPressEvent` に追加 [png_viewer.py:5583-5587](file:///N:/マイドライブ/png_viwer/png_viewer.py#L5583-L5587):
  - `[` / `]` = BGM 音量 −5% / +5%
  - `{` / `}` = 音声・セリフ 音量 −5% / +5%
  - 変更後は `🔊 BGM: 75%` 形式で info_lbl に 2 秒表示（`_flash_volume`）。
- **ツールバーに 🔊 / ⚙ ボタン**を追加 [png_viewer.py:4804-4808](file:///N:/マイドライブ/png_viwer/png_viewer.py#L4804-L4808)。
  - 🔊 = 音量・速度調整ポップアップ（`_build_volume_popup`）。BGM / 音声・セリフ それぞれに 0-100 スライダーと 0.5-2.0 速度スピン。設定タブを開かなくても一時的な微調整が可能。`Qt.WindowType.Popup` の QFrame で、`_build_adv_search_popup` と同じパターン。
  - ⚙ = 環境設定ダイアログを開く (`mw._open_settings()`)。
  - `HAS_MULTIMEDIA=False`（PySide6.QtMultimedia 無し環境）では 🔊 は自動で無効化 + ツールチップで理由表示。

### 内部
- `FullViewer._set_volume(kind, value)` / `_set_speed(kind, rate)` / `_get_volume(kind)` / `_adjust_bgm_volume(delta)` / `_adjust_voice_volume(delta)` / `_flash_volume(kind, value)` / `_open_settings_from_viewer()` / `_open_volume_popup()` / `_build_volume_popup()` メソッドを新設。音量・速度は `ss_bgm_volume` / `ss_voice_volume` / `ss_bgm_speed` / `ss_voice_speed` の 4 キーで settings.json に保存（既存の `save_cfg()` を利用）。
- i18n テーブルに 9 キー追加（`BGM` / `環境設定` / `ズーム:` / `※ ホットキー: ...` / `速度` / `音声` / `音声・セリフ` / `音量` / `音量・速度調整`）。英中韓訳付き、総エントリ数 618 → 627。
- `APP_VERSION` を `v2.31` → `v2.32` へバンプ。

### 検証
- `.tmp/smoke_v232.py`: offscreen で FullViewer を作り、🔊 ポップアップ初期値（80/100/1.0/1.0）、スライダー/スピン値変更 → cfg 反映、`[`/`{` ホットキー音量 ±5 と info_lbl 表示、⚙ で `mw._open_settings` 呼び出し、全てパス。

---

## [v2.31] 2026-11-21

### リファクタリング
- **`AUDIO_EXTS` 二重定義をモジュールレベル定数に集約**。v2.29/v2.30 で `FullViewer._AUDIO_EXTS`（クラス属性）と `SettingsDialog._on_auto_detect_bpm` 内のハードコードタプルに分散していた音声拡張子リストを、`SUPPORTED_EXTS` の直下 [png_viewer.py:1017-1019](file:///N:/マイドライブ/png_viwer/png_viewer.py#L1017-L1019) に定義した単一の `AUDIO_EXTS = (".mp3", ".wav", ".flac", ".ogg", ".m4a", ".aac", ".opus")` に統一。
  - `FullViewer._scan_audio_folder` の `self._AUDIO_EXTS` 参照 → `AUDIO_EXTS` [png_viewer.py:5352](file:///N:/マイドライブ/png_viwer/png_viewer.py#L5352)。
  - `SettingsDialog._on_auto_detect_bpm` のハードコード → `AUDIO_EXTS` [png_viewer.py:6656](file:///N:/マイドライブ/png_viwer/png_viewer.py#L6656)。
  - 副次的に `_scan_audio_folder` は `self._AUDIO_EXTS` を参照しなくなったので、クラス属性に依存しない純粋なスキャン関数になった。
  - 将来 `.opus` や新形式を 1 箇所で追加でき、片方だけ追いつかないバグを防止。
- `APP_VERSION` を `v2.30` → `v2.31` へバンプ。

### 検証
- `python -m py_compile` OK。`grep _AUDIO_EXTS` で残存参照 0 件。
- `pv.AUDIO_EXTS` が 7 拡張子のタプルであること、`hasattr(FullViewer, '_AUDIO_EXTS')` が False であることを確認。
- `_scan_audio_folder(r'E:\eof1.8RC12')` → 65 ファイル検出（.mp3/.ogg/.wav の混合）、`_scan_audio_folder(r'J:\motorvcdatafaile\Aizawatomo')` → 3 wav 検出。
- 既存の v2.30 BPM 検出（中央値 123 BPM / 62曲）と整合（65 ファイル中 3 件は detect_bpm が None を返したため検出数 62）。

### 補足: ボリューム調整
- v2.29 で環境設定 > 🎵 音楽 タブに音量スライダーを実装済み（BGM 0-100 / 音声 0-100、`QAudioOutput.setVolume(0.0-1.0)` に変換して適用）。
- スライドショー実行中にツールバーから素早く音量調整する機能は未実装（ご希望あれば次回）。

---

## [v2.30] 2026-11-21

### 追加機能: BPM 自動検出（Phase 2）
ユーザー指定「ビートは自動検出と手動で」に対応。Phase 1 の BPM 手動入力に加え、**librosa による自動 BPM 検出**を追加。追加 pip install 不要（librosa 0.11.0 / soundfile / numpy / scipy は環境導入済み）。

#### 実装
- **librosa 遅延 import** [png_viewer.py:200-206](file:///N:/マイドライブ/png_viwer/png_viewer.py#L200-L206): 起動時に `import librosa` で存在チェックのみ（HAS_LIBROSA フラグ）。実際の librosa / numpy 呼び出しは `detect_bpm()` 内で遅延 import。librosa 自体の import は 5-15 秒かかるため、初回検出時のみ待たせる。
- **`detect_bpm(path, sample_sec=30)`** [png_viewer.py:6312-6354](file:///N:/マイドライブ/png_viwer/png_viewer.py#L6312-L6354): 先頭 30 秒を sr=22050 mono で読み、`librosa.beat.beat_track` で BPM 推定。89 分メドレーでも数秒で終わる。
- **`bpm_cache.json`**（APP_DIR 直下）: `{path: {mtime, size, bpm}}` 形式。mtime + size 一致ならファイルキャッシュから即返す（0.01 秒）。原子的書き出しは tmp + `os.replace`。
- **`_BpmDetectWorker` (QThread)** [png_viewer.py:6357-6385](file:///N:/マイドライブ/png_viwer/png_viewer.py#L6357-L6385): BGM フォルダ内の全曲を順に解析。`progress(done, total, current_path)` / `finished_all(bpms, median)` / `failed(msg)` シグナルで UI に通知。`cancel()` で中断可能。
- **`np_median(values)`** [png_viewer.py:6388-6396](file:///N:/マイドライブ/png_viwer/png_viewer.py#L6388-L6396): numpy 非依存の中央値関数（偶数件は中央 2 件の平均）。
- **SettingsDialog 音楽タブ拡張** [png_viewer.py:6454-6471](file:///N:/マイドライブ/png_viwer/png_viewer.py#L6454-L6471): BPM スピンの行を QHBoxLayout に変更、`🎵 自動検出` ボタンと結果ラベルを追加。`HAS_LIBROSA=False` 時はボタン無効化 + ツールチップで理由表示。
- **解析ハンドラ群** [png_viewer.py:6535-6585](file:///N:/マイドライブ/png_viwer/png_viewer.py#L6535-L6585):
  - `_on_auto_detect_bpm()`: BGM フォルダ内の音楽ファイルを列挙、ワーカ起動、ボタン無効化、結果ラベルに「解析中 0/N...」表示。
  - `_on_bpm_progress(done, total, current_path)`: 進捗更新、ファイル名は 30 文字で切り詰め。
  - `_on_bpm_done(bpms, median)`: 中央値 BPM をスピンに書き込み、ラベルに「中央値 X BPM / N曲検出」表示。
  - `_on_bpm_failed(msg)`: ラベルに警告表示。
- **ワーカ安全停止**: `_save()` と `reject()` で `cancel() + wait(3000)`。ダイアログ破棄時のクラッシュを防止。
- **i18n**: 12 キー追加、テーブル 606 → **618 キー**。en/zh/ko 翻訳込み。プレースホルダ `{0}` `{1}` `{2}` は各言語で同じ位置に維持。
- `APP_VERSION` を `v2.29` → `v2.30` へバンプ。

### サンプル検証（`E:\eof1.8RC12\y2mate.com - 高確率で流れる定番人気EDMクラブミュージックメドレー.mp3`）
- 89 分 EDM メドレー、128kbps MP3、44100Hz stereo。
- QMediaPlayer 統合: `LoadedMedia` 状態、duration 5348310ms 正確、`play()` で `PlayingState` / position 941ms、error なし。
- `detect_bpm()` 単曲: 初回 5.88 秒（librosa import 含む）、キャッシュ後 0.0001 秒、ファイルキャッシュ復元 0.0128 秒。検出値 129 BPM。
- 地点別推定: 冒頭 129.2 BPM / 45分時点 129.2 BPM / 89分時点 107.7 BPM（メドレーなので曲ごとに異なる）。
- フォルダ一括検出: `E:\eof1.8RC12\` の 62 曲を `_BpmDetectWorker` で解析、**中央値 123 BPM / 62曲検出**、スピンに自動設定。

### Phase 3（将来）
- 曲ごとの BPM を検出してキャッシュし、曲切り替わり時に `_beat_interval_ms()` を動的再計算（メドレー対応）。
- librosa によるオンセット検出で、拍位置に正確に同期する位相合わせ。

### 検証
- `python -m py_compile` OK。`ast` で `_I18N_TABLE` 618 キー・新規 12 キーの存在を確認。
- offscreen で `SettingsDialog` 音楽タブ構築、`🎵 自動検出` ボタン・結果ラベル・HAS_LIBROSA フラグ表示を確認。
- offscreen で `_on_auto_detect_bpm()` → `_BpmDetectWorker` 起動 → `finished_all` シグナル受信 → 中央値 123 BPM がスピンに反映、ラベルに「中央値 123 BPM / 62曲検出」表示されることを確認。

---

## [v2.29] 2026-11-21

### 追加機能: スライドショー音楽再生（Phase 1）
ユーザー指定「スライドショーに音楽再生機能をつける。設定に音楽再生用のフォルダ選択できるようにする。2つ選択できるようにして音楽を2つ同時に流せるようにする。同時、片方のみの再生、設定でそれぞれの再生スピードを変更できるようにしたい」に対応。Phase 1 では **BPM 手動入力 + 拍同期** までを実装（自動 BPM 検出は Phase 2）。

#### 設計
- **2系統の役割分担**:
  - **BGM系統**: 拍同期の基準。フォルダ内の音楽をランダム順でループ再生。
  - **音声・セリフ系統**: 拍同期なし、独立再生。効果音・ナレーション用。
- **追加依存なし**: `PySide6.QtMultimedia`（PySide6 同梱）の `QMediaPlayer` + `QAudioOutput` を 2 系統分使用。
- **HAS_MULTIMEDIA フォールバック**: QtMultimedia が import できない環境では音楽機能を無効化し、ビューア本体は動く。設定タブ・ツールバーの 🎵 ボタンはグレーアウト＋警告表示。

#### 実装
- **import 部** [png_viewer.py:190-198](file:///N:/マイドライブ/png_viwer/png_viewer.py#L190-L198): `PySide6.QtMultimedia` を try/except で import、`HAS_MULTIMEDIA` フラグ設定。
- **SettingsDialog タブ6「🎵 音楽」** [png_viewer.py:6170-6240](file:///N:/マイドライブ/png_viwer/png_viewer.py#L6170-L6240):
  - BGMグループ: フォルダ選択 / ON-OFF / 音量スライダー (0-100) / 再生速度スピン (0.50-2.00) / BPM スピン (0-300, 0=無効) / 拍数コンボ (1/2/4/8)。
  - 音声グループ: フォルダ選択 / ON-OFF / 音量 / 再生速度。
  - `HAS_MULTIMEDIA=False` 時は警告のみ表示。
  - `_browse_ss_bgm` / `_browse_ss_voice` でフォルダ選択ダイアログ。
  - `_save()` で cfg に `ss_bgm_folder / ss_bgm_enabled / ss_bgm_volume / ss_bgm_speed / ss_bgm_bpm / ss_bgm_beat / ss_voice_folder / ss_voice_enabled / ss_voice_volume / ss_voice_speed` を保存。
- **FullViewer 音楽エンジン** [png_viewer.py:5264-5410](file:///N:/マイドライブ/png_viwer/png_viewer.py#L5264-L5410):
  - `_init_audio_state()` — cfg からフォルダをスキャンしてランダムキュー構築。
  - `_scan_audio_folder()` — `.mp3/.wav/.flac/.ogg/.m4a/.aac/.opus` を列挙、`random.shuffle`。
  - `_ensure_audio_players()` — 初回 ON 時に QMediaPlayer ×2 + QAudioOutput ×2 を遅延作成、音量・速度適用。
  - `_on_bgm_status` / `_on_voice_status` — `EndOfMedia` で次曲へ自動送り（キュー末尾から先頭へループ）。
  - `_toggle_music()` — 🎵 ボタンハンドラ。設定変更後にキュー再スキャン。有効な系統にファイルが無い場合は警告。
  - `_stop_music()` — 両系統停止。
  - `_beat_interval_ms()` — 拍同期間隔計算: `(60000 / BPM) × 拍数 / 再生速度` ms。BGM OFF / BPM=0 / 音楽 OFF なら None 返し、呼び出し側が固定間隔にフォールバック。
- **ツールバー 🎵 ボタン** [png_viewer.py:4725-4729](file:///N:/マイドライブ/png_viwer/png_viewer.py#L4725-L4729): SS ボタンの隣に配置。`HAS_MULTIMEDIA=False` 時は `setEnabled(False)`。
- **拍同期と既存のフレーム数スピン併存** [png_viewer.py:5414-5424](file:///N:/マイドライブ/png_viwer/png_viewer.py#L5414-L5424): `_start_ss` で `_beat_interval_ms()` が非 None なら拍モード、None ならフレーム数固定間隔にフォールバック。
- **closeEvent で音楽停止** [png_viewer.py:5187-5191](file:///N:/マイドライブ/png_viwer/png_viewer.py#L5187-L5191): ビュア閉じ時に両系統を確実に停止。
- **i18n**: 21 キー追加、テーブル 585 → **606 キー**。en/zh/ko 翻訳込み。
- `APP_VERSION` を `v2.28` → `v2.29` へバンプ。

### 換算早見（拍同期、BGM 再生速度 1.0 倍時）
| BPM | 1拍 | 2拍 | 4拍 | 8拍 |
|---|---|---|---|---|
| 60 | 1000ms | 2000ms | 4000ms | 8000ms |
| 90 | 667ms | 1333ms | 2667ms | 5333ms |
| 120 | 500ms | 1000ms | 2000ms | 4000ms |
| 128 | 469ms | 938ms | 1875ms | 3750ms |
| 140 | 429ms | 857ms | 1714ms | 3429ms |

### Phase 2（次回予定）
- **BPM 自動検出**: numpy + soundfile で onsets + autocorrelation、検出値を「推奨 BPM」として UI 表示、手動で上書き可能。解析結果キャッシュ。

### 検証
- `python -m py_compile` OK。`ast` で `_I18N_TABLE` 606 キー・新規 21 キーの存在を確認。
- offscreen で `SettingsDialog` 構築 → 7 タブ、音楽タブ index 6、BPM 140 / 拍数 4 が `_save()` で cfg に反映されることを確認。
- offscreen で `FullViewer._init_audio_state` → 一時フォルダの .mp3 3件 / .wav 2件 / .txt 1件をスキャンし、.txt を除外して BGM=3 / 音声=2 のキューを構築。
- `_beat_interval_ms()` の換算を境界値で検証: 120bpm×4拍=2000ms / rate=0.5 で 4000ms / bpm=0 で None（固定間隔フォールバック）。
- `HAS_MULTIMEDIA=False` 経路は import 部 try/except でカバー、設定タブとツールバーの無効化ロジックで UX 担保。

---

## [v2.28] 2026-11-21

### 機能変更
- **スライドショー送り間隔を「秒」から「フレーム数」に変更**。ユーザー指定「送り時間は1秒でも長い可能性があるのでフレーム数にして」に対応。
  - 基準 fps は **60fps 固定**（1F ≈ 16.67ms）。UI 上はフレーム数のみを表示し、ツールチップに換算式を記載。
  - スピン範囲: `1〜30 秒` → **`1〜1800 フレーム`**（60fps で 30 秒相当）。デフォルト値: `3` → **`180`**（=3 秒、従来動作を踏襲）。
  - `_start_ss()` の msec 換算: `max(500, value * 1000)` → **`max(16, int(value * 1000 / 60))`**。下限 16ms は 1F 相当で、Qt タイマーの現実的な最小間隔。
  - ツールバーの単位ラベル `秒` → **`F`**（i18n キー `'F'` を追加、en/zh/ko も `F` のまま）。
  - スピンにツールチップ追加: 「送り間隔 (フレーム, 60fps 基準) / 1F≈16.67ms / 60F=1秒 / 180F=3秒」（i18n キー追加、en/zh/ko 翻訳あり）。
  - 4 桁値「1800」が lineEdit に収まるようスピン幅を `72 → 80 px` に拡大（`lineEdit().width()` 53px、テキスト幅 48px で余白確保）。
- `APP_VERSION` を `v2.27` → `v2.28` へバンプ。
- i18n テーブル: 583 → **585 キー**（`F` と送り間隔ツールチップを追加）。

### 換算早見（60fps 基準）
| F | msec | 備考 |
|---|---|---|
| 1 | 16 | 約 60fps（タイマー下限） |
| 15 | 250 | 0.25 秒 |
| 30 | 500 | 0.5 秒 |
| 60 | 1000 | 1 秒 |
| 180 | 3000 | 3 秒（デフォルト） |
| 1800 | 30000 | 30 秒（上限） |

### 検証
- `python -m py_compile` OK。`ast` で `_I18N_TABLE` 585 キー・`F` と送り間隔キーの存在を確認。
- offscreen でスピン幅 80px・値 1800 における lineEdit 幅 53px / テキスト幅 48px を実測し、4 桁が重ならず収まることを確認。
- 換算式を全境界値（1F/15F/60F/180F/1800F）で検証、意図通り msec 化されることを確認。
- `_start_ss` 以外のスライドショー起動経路（`_toggle_ss`、`QTimer.singleShot(350, self._start_ss)` の slideshow 引数）は変更なし。

---

## [v2.27] 2026-11-21

### 不具合修正
- **ビューアのスライドショー間隔スピンの数字とアップ/ダウン矢印が重なる** 問題を修正。
  全画面ビューア上部ツールバーの `▶ SS` 横の秒数スピンが `setFixedWidth(48)` + 既定サブコントロール配置だったため、Windows 上の Qt スタイルで右側に寄る up/down ボタンと `3` などの数字が重なって見えていた。
  修正内容（[png_viewer.py:4703-4718](file:///absolute/path/N:/マイドライブ/png_viwer/png_viewer.py#L4703-L4718)）:
  - 幅を `48 → 72 px` に拡大し、数字側余白とボタン側余白を確保。
  - `QSpinBox::up-button` / `QSpinBox::down-button` を `subcontrol-origin:border` + `subcontrol-position: top right / bottom right` で明示配置（幅 16px、上下それぞれ 13px 段積み）。
  - 本体側に `padding-left:8px`、ボタン側に `border-left` と hover 背景を指定し、数字領域と操作矢印領域を視覚的に分離。
  - `setFixedHeight(28)` と `border-radius:4px` 以外の既存スタイルは維持（ツールバーの高さ 38px に対する収まりは変更なし）。
- `APP_VERSION` を `v2.26` → `v2.27` へバンプ。

### セキュリティガード拡張
- `security_check.py` に **行内 allow ディレクティブ** `# security-check: allow <理由>` を追加。正当な既存コードがルールに誤検知されたとき、その行だけ検出をスキップできる（理由の記載を必須にし、ファイル全体の無効化は不可）。
- 旧メタキャッシュ移行処理 [png_viewer.py:2714](file:///absolute/path/N:/マイドライブ/png_viwer/png_viewer.py#L2714) の `pickle.load(f)` に同ディレクティブを付与（自アプリが書き出した旧キャッシュのみ、読了後即 unlink）。
- `SECURITY.md` の整合性ガード節に追記。

### 検証
- `ast.parse` + `python -m py_compile` で構文検査 OK（png_viewer.py / security_check.py 双方）。
- offscreen で修正後 QSpinBox をレンダリング、`lineEdit().geometry()` が `x=9 width=45`（右端 54px）となり、ボタン領域 x=56〜72 と重ならないことを確認。
- UI 構造・シグナル接続・スライドショー起動ロジック（`_start_ss` / `_toggle_ss` / `_ss_job`）は変更していない。

---

## [v2.26] 2026-11-11

ユーザー指定「UIの多言語化。英語・中国語・韓国語あたりで設定から言語を選べるようにしてほしい」に対応。

### 追加: UIの多言語対応（i18n）
- 表示言語を **日本語 / English / 中文（简体）/ 한국어** の4つから選択できるようにした。
  `環境設定`（Ctrl+,）の **「言語 / Language」タブ** で切り替える。設定は `settings.json` の `language` キーに保存され、`_save()` から `set_ui_language()` で反映（以降に作られるダイアログから新言語になる）。
  完全な反映（メイン画面・ステータスバー・ツールチップ等）は **アプリ再起動後** 。
- UI文字列に `T("...")`（通常文字列）と f-string 内の `Te("...")`（マーカー方式の `{T()}` 相当）を適用した。
- 翻訳テーブル `_I18N_TABLE` は **583キー**。英語・中国語（簡体字）・韓国語を収録。未登録の文字列は **日本語のまま** 表示されるフォールバック付き。
- `"""docstring"""`（開発者向けドキュメント）とコメント・正規表現パターン等は翻訳対象外。
- バックアップを取得（`.tmp_backup_png_viewer_20261111-125313_i18n.py` と Google ドライブ直下の `png_viewer_backup_20261111-125313.py`）。UI・挙動・見た目は変更していない。
- `APP_VERSION` を `v2.25` → `v2.26` へバンプ。

### 検証
- rewrite後のソースを `ast.parse` + `py_compile` で構文検査。
- 書き換え済みファイルの全 `T(...)` / `Te(...)` 呼び出し（507 / 202 か所）の引数が `_I18N_TABLE` のキーに解決されることを AST で確認。未翻訳UI文字列の残存 **0 件**。
- offscreen で `SettingsDialog` を構築し、6タブ・言語タブが index 0・コンボボックスが4言語・`_save()` で `cfg["language"]` が更新されることを確認。

---

## [v2.25] 2026-11-11

- 全画面から最大化へ戻す途中で、一度小さな通常ウィンドウになってから拡大する動きを修正。QtのWindows実装が通常位置を経由する際の移動・縮小命令だけを、復帰処理中に抑制する。
- 全画面化前のWindowsウィンドウ配置を保存・復元し、その後に最大化を解除しても元の通常位置・サイズへ戻るようにした。Windows全体のアニメーション設定は変更しない。
- Windows実ウィンドウで **25テスト成功**。起動時最大化・手動最大化の両方で途中のサイズ変化を監視し、一時的な縮小がないことと、その後の通常表示復元を確認。
- offscreenは **24テスト成功・Windows固有の中間サイズ監視1件は対象外**。Space／F11／Escの往復、倍率、操作バー、既存の検索・サムネイル動作も維持。

---

## [v2.24] 2026-11-11

- 画像をダブルクリックで開き、Spaceで全画面化・解除すると画像が極端に小さくなる問題を修正。Windowsで最大化へ戻した後に操作バーを再表示すると、画像エリアが最小サイズへ縮んでいたため、操作バーを先に復元する順序へ変更。
- 通常ウィンドウの位置・サイズを全画面化の直前に毎回保存し、手動で移動・リサイズした後も正しく復元する。
- `.tmp/v223_regression.py` に全画面往復の回帰テストを追加。通常・最大化・リサイズ＋ズームの3条件で、Space／F11／Escによる解除後の位置・サイズ・倍率・表示モード・操作バーを確認。
- Windows実ウィンドウと offscreen の両方で **24テスト成功**。修正前に再現した2条件の失敗が解消し、全画面化前後のスクリーンショットも確認済み。

---

## [v2.23] 2026-11-11

### 不具合修正
- 保存済みレイアウト B/C が起動時の旧ID変換で A に戻る問題を修正。
- メタデータキャッシュから外れた画像が検索・評価フィルタから漏れる問題を修正。メタデータが必要な検索と解像度順ではバックグラウンドで不足分を取得する。
- 更新された画像のメタデータを先読みし直さない問題、モデル一覧更新で検索条件が解除されても結果が更新されない問題を修正。
- 破損・旧形式のサムネイルキャッシュを同じ読み込み内で再生成。RAWX の寸法・チャンネル・行幅・データ長を検証し、グレースケール画像の保存形式も修正。
- サイズ変更前などの古いサムネイル結果が最新の表示を上書きする問題と、ウィンドウの高さだけを広げた際の描画漏れを修正。
- フッターのサイズバーが余分に横へ伸びる問題と、モデル検索ボタンの未接続信号を切断する警告を修正。

### 最適化
- キャンセル済みワーカーを終了後に解放し、保持された検索スナップショットの蓄積を防止。
- キャッシュ保存を画像読み込みタスク内のアトミック書き込みへ変更し、低優先度の保存ジョブと画像バッファの滞留を解消。
- ファイル名・評価のみの絞り込みでは不要なメタデータ読み込みを回避。同じサムネイルサイズの再設定でもグリッドを再構築しない。
- 拡大ビューアの初期サイズ計算を画像寸法の取得だけで行い、GUIスレッドでの重複した画像デコードを削減。

### 検証
- `.tmp/v223_regression.py`: Windows実ウィンドウと offscreen の両方で **23テスト成功、失敗・未処理例外なし**。
- 検索・選択・拡大表示・画像送り、パネル開閉、サイズ変更、レイアウト切り替え、キャッシュ破損・RGB/RGBA往復・更新競合を確認。
- テスト用画像・設定・キャッシュは一時ディレクトリへ分離。既存の画像や通常利用の設定は変更していない。
- ソースを構文検査し、Windows実画面のスクリーンショットも確認。実画像コレクション全体での速度計測は未実施。

---

## [v2.04]〜[v2.22] のセクションは欠落しています

> v2.04〜v2.22（約19バージョン分）は、本作業中の誤った上書きでローカルから失われました。ローカルの git・GitHub（`rock000914/diffusion_gallery`（旧 `png_viwer`）の CHANGELOG は **v2.03 が最終コミット**で以降は未更新）・`.tmp/` のいずれにも v2.04 以降の本文はありません。**v2.23〜v2.26 は今回のセッション記録から原文どおり復元済み**です。
>
> 取り戻し方: Google ドライブで `png_viwer` フォルダ → `CHANGELOG.md` を右クリック →「バージョン履歴」→ 上書き前（v2.22 まで揃った版）を開いて復元 → 私に渡してください。v2.23〜v2.26 と重複しないよう統合します。

---

## [v2.03] 2026-04-07 (Claude Sonnet 4.6)

### 新機能
- **タイトルロゴ オーバーレイ機能**を実装 (`OverlayManager` クラスを新設)。設定は `overlay_settings.json` に永続化。
  - グリッド右クリックメニュー「🎨 ロゴオーバーレイ」サブメニューを追加:
    - 「ロゴを設定...」: PNG を選択して1件または複数件に一括適用
    - 「位置・サイズ調整...」: X/Y位置(0.0〜1.0)・スケールをスピンボックスで調整
    - 「ロゴを削除」: 選択件数分のオーバーレイ設定を削除
    - 「合成画像を出力...」: 元ファイルを変更せず、合成済みPNGを別途保存
  - ツールメニュー「🎨 ロゴ/タグ連動設定」を追加（タグ→ロゴの紐付けテーブル管理）
  - `_compose_overlay()` メソッド: QPixmap をオフスクリーンで合成し全プレビュー表示に反映
  - `_sel_image()` でタグ連動 auto_apply を実行

---

## [v2.02] 2026-04-07 (Claude Sonnet 4.6)

### 新機能
- **メタキャッシュの永続化**: `MetaCache` に `save_to_disk` / `load_from_disk` メソッドを追加。pickle形式で `%LOCALAPPDATA%/png_viewer/meta_cache.pkl` に保存。起動時に自動ロード、closeEvent で自動保存。`META.get()` に mtime チェックを追加し外部更新ファイルのキャッシュを自動無効化。ツールメニューに「🗑 メタキャッシュを初期化」を追加。
- **全サムネ事前生成**: `_prebuild_all_thumbs` メソッドを追加。ツールメニュー「🖼 全サムネイルを一括生成」から実行可能。キャッシュ済みをスキップしてディスクキャッシュがないものだけ ThumbLoader に一括投入。

### 高速化
- **PreloadWorker のキャッシュ済みスキップ最適化**: ScanWorker が収集した mtime と MetaCache の mtime を照合し、一致するファイルはメタ解析をスキップ。2回目以降のフォルダスキャンで未変更ファイルが即完了するようになる。

---

## [v2.01] 2026-04-07 (Claude Sonnet 4.6)

### UI修正
- **LoRA分析ウィンドウの検索欄の幅を倍に拡大**: `setFixedWidth(240)` → `setFixedWidth(480)` に変更。より長いLoRA名でも切れずに表示・入力できるようになった。

---

## [v2.00] 2026-04-07 (Claude Sonnet 4.6)

### 重大バグ修正
- **サブフォルダ読み込み時にファイル数が多いと絞り込みが機能しない問題**を修正:
  - 根本原因①: `MetaCache._MAX_META_ENTRIES = 5000` が小さすぎた → `50000` に拡大
  - 根本原因②: `FilterWorker` / `TagCountWorker` が未キャッシュファイルを同期パースしていた → 同期パース廃止、未キャッシュはスキップ
  - 根本原因③: `_apply_filter()` が PreloadWorker 完了前に走るタイミング問題 → `_on_preload_progress()` に500件ごとのフィルター再適用ロジックを追加
  - `_on_preload_done()` でもフィルター条件が設定されていれば再適用（全件確定後の最終反映）

---

## [v1.99] 2026-04-07 (Claude Sonnet 4.6)

### 新機能
- **モデル名クリックでツールバーのモデル検索コンボに反映**: 右パネルの「モデル:」欄をクリックすると `model_cb` にセットされ即座にフィルター適用。`MetaPanel` に `model_search_requested` シグナルを新設。フェードトースト「🔍 モデルで絞り込み: <名前>」を表示。

---

## [v1.98] 2026-04-07 (Claude Sonnet 4.6)

### 新機能
- **Positive/Negativeヘッダーに重複タグ数バッジと2種コピーボタンを追加**:
  - 重複タグが1件以上ある場合、ヘッダー右端に「重複N」バッジ（黄色）を表示
  - 📋✨ (dedup): 重複除去済みテキストをコピー / 📋 (plain): 元テキストをそのままコピー

### UI修正
- **並び替えコンボボックス（QComboBox）の高さ**をボタンに揃える: `setFixedHeight(26)` を追加。

---

## [v1.97] 2026-04-06 (Claude Sonnet 4.6)

### バグ修正
- **EXE関連付けで画像をクリックしてもビュアーが画像を開いた状態にならない問題**を修正: `_pending_open` フラグを新設。`_on_scan_done` 内の `_do_select()` 完了後100ms待ってから `_open_full()` を呼ぶ。

---

## [v1.94] 2026-04-06 (Claude Sonnet 4.6)

### 新機能
- **アプリアイコンをBase64埋め込みで設定**: `PNGViewer.ico` (16/32/48/64/128/256px) をソース内にBase64で埋め込み。外部icoファイル不要。exe化後もアイコンが正しく表示される。

---

## [v1.93] 2026-04-06 (Claude Sonnet 4.6)

### UI整理
- **ツールバーとコントロールバーを1本に統合**: 「📂ファイル▼」「🔧ツール▼」「⚙設定▼」「📊LoRA分析」の4つのドロップダウン/ボタンを削除。コントロールバー行を廃止し画面の行数が1行減少。

### 新機能
- **パス表示ラベルを編集可能なアドレスバー（QLineEdit）に変更**: フォルダパスを直接入力してEnterで移動できる。存在しないパスを入力すると赤くハイライトしてエラーをステータスバーに表示。

---

## [v1.92] 2026-04-06 (Claude Sonnet 4.6)

### バグ修正
- **レイアウトボタンを2回クリックするとハイライトが消える問題**を修正: `setCheckable(False)` に変更しQtの自動トグルを排除。ハイライトは `setProperty("active","true/false")` + QSS で管理。

### 改善
- レイアウトボタンのクリック反応を高速化: `clicked` → `pressed` シグナルに変更。

---

## [v1.91] 2026-04-06 (Claude Sonnet 4.6)

### 設計改善・再発防止
- **レイアウトボタンのハイライトが毎回元に戻る根本原因**を構造レベルで修正: `_switch_layout()` を2つに分離（`_switch_layout()`: ユーザー操作用、`_apply_layout_by_id()`: 処理実行用）。

### バグ修正
- `setChecked` 後にQSSの `:checked` 擬似クラスが反映されない問題を修正。
- コントロールバーの「🔍タグ:」ラベルの絵文字がWindowsで豆腐（□）になる問題を修正: `QLabel("タグ:")` に変更。

---

## [v1.90] 2026-04-06 (Claude Sonnet 4.6)

### 改善
- **コピー通知トーストの表示位置**をウィンドウのど真ん中（縦横中央）に変更。

---

## [v1.89] 2026-04-06 (Claude Sonnet 4.6)

### 改善
- コピー通知トーストの表示位置をステータスバーからウィンドウ上部中央に変更。スタイルも強調（border-radius:6px, font-size:10pt, accent カラーボーダー）。

---

## [v1.88] 2026-04-06 (Claude Sonnet 4.6)

### バグ修正
- **フェードアニメーションが依然動作しない問題**を根本修正: `self._anim_in` / `self._anim_out` を一度だけ生成し、`.start()` / `.stop()` のみ呼ぶ設計に変更（毎回newするとGCに破棄されていた）。

---

## [v1.87] 2026-04-06 (Claude Sonnet 4.6)

### バグ修正
- **フェードイン・フェードアウトが動作しない問題**を修正: `_init_fade_message()` を新設しQLabel/QGraphicsOpacityEffect/QTimerを初回のみ生成して使い回す設計に変更。

---

## [v1.86] 2026-04-06 (Claude Sonnet 4.6)

### 重大バグ修正
- **サムネイルが壊れてノイズ画像になる問題**を修正: RAWXキャッシュのヘッダーに `bytesPerLine` (2バイト, uint16 LE) を追加し、stride不一致によるピクセルずれを解消。

### 自動修復
- 起動時に旧フォーマットのキャッシュを自動削除: `_CACHE_FORMAT_VERSION=2` を追加し、バージョン変更時に `thumbs/*.raw` を全削除してクリーンビルドを強制。

---

## [v1.85] 2026-04-06 (Claude Sonnet 4.6)

### 新機能
- **コピー後のステータスメッセージをフェードイン・フェードアウト表示に変更**: フェードイン300ms → 2秒表示 → フェードアウト500ms。`QGraphicsOpacityEffect` + `QPropertyAnimation` を使用。

---

## [v1.84] 2026-04-06 (Claude Sonnet 4.6)

### 根本修正
- **クリックしてもメタデータが表示されない問題**を修正: バックグラウンドスレッドからの `QTimer.singleShot` が動作しない問題を解消するため、`_meta_loaded = Signal(str, dict)` を追加しシグナル経由でメインスレッドに通知。

---

## [v1.83] 2026-04-06 (Claude Sonnet 4.6)

### バグ修正
- **シングルクリックでメタデータが表示されない問題**を修正 (v1.82の修正が逆効果だったため): `mousePressEvent` で直接 `clicked` を emit する元の動作に戻す。

---

## [v1.82] 2026-04-06 (Claude Sonnet 4.6)

### バグ修正
- **画像を2回クリックしないとメタデータが表示されない問題**を修正: `clicked` の emit を `mousePressEvent` → `mouseReleaseEvent` に移動。`mouseDoubleClickEvent` では `_drag_start_pos` を無効値に設定して直前の emit を抑制。

---

## [v1.81] 2026-04-06 (Claude Sonnet 4.6)

### 根本修正・高速化
- **クリック後にメタデータが切り替わらない・5秒以上かかる問題**を修正:
  - `_read_png_text_chunks()` を新設し、PNGファイルを直接バイナリ読み取りして高速化（Pillowを不使用）
  - 画像サイズ取得を `QImageReader.size()` に変更（ヘッダーのみ読む）
  - PNG は完全にPillow不使用、JPG/WebP のみPillowフォールバック
- キャッシュミス時に `MetaPanel.show_loading()` でファイル名を即表示するよう改善

---

## [v1.80] 2026-04-05 (Claude Sonnet 4.6)

### 根本修正・高速化
- **クリック・画像切り替え時のUIフリーズを完全排除**: `PreviewLoader` (QRunnable) を新設し非同期プレビューロードを実装。
- `load_preview_pixmap` を PillowからQImageReaderベースに刷新。`setScaledSize()` でデコード段階で縮小。
- リサイズ時のディスクI/Oを完全排除: メモリキャッシュ(`_mem`)のみ参照して `scaled()` するよう変更。
- `dedup_tags` の正規表現を廃止し純粋な文字列操作に置換。

---

## [v1.79] 2026-04-05 (Claude Sonnet 4.6)

### バグ修正
- **コピー操作でステータスバーにメッセージが表示されない問題**を修正: `MetaPanel` に `status_message = Signal(str)` を追加し `_set_status` に接続。

---

## [v1.78] 2026-04-05 (Claude Sonnet 4.6)

### 根本修正
- **メタデータ表示が5秒遅い問題**を修正: `_init_meta_rows()` で固定行ウィジェットを初回のみ生成してキャッシュし、`_update_meta_rows()` で値ラベルの `setText()` だけを更新する方式に変更。

### バグ修正
- Positive/Negativeヘッダーのコピーボタン(📋)が機能しない問題を修正。
- メタ情報のSeed行クリック時にマウスカーソルが指に変わらない問題を修正。

---

## [v1.77] 2026-04-05 (Claude Sonnet 4.6)

### 高速化
- `ScanWorker` で拡張子判定を `endswith` に変更 + `stat` を同時取得。`ScanWorker.finished` シグナルを `Signal(list, dict)` に変更。
- `FilterWorker` のソートで `os.stat()` 呼び出しをゼロに: ScanWorker が取得済みの stat 辞書を参照するだけで即時ソート完了。
- `imgsize` ソートの `Image.open()` フォールバックを廃止。

### 最適化
- `PreloadWorker` のスレッド数を最大16→最大4に制限。
- `VirtualGrid` の `_live_loaders` を `list` → `dict` (path→loader) に変更し、スクロールアウト時に即 `cancel()` 可能に。

---

## [v1.76] 2026-04-05 (Claude Sonnet 4.6)

### バグ修正
- `_live_loaders` リストの肥大化によるサムネイル表示遅延を修正: ロード完了時に自動削除するよう変更。
- `_pixmap_cache`（VirtualGrid ローカル）の無制限肥大化を修正: 800件超で古い200件を削除する上限チェックを追加。

---

## [v1.75] 2026-04-05 (Claude Sonnet 4.6)

### 新機能
- **画像の「既定のプログラム」として起動対応**: コマンドライン引数にファイルパス/フォルダパスを渡すとそのフォルダを開き、ファイルの場合は選択・プレビュー状態で起動。

---

## [v1.74] 2026-04-04 (Claude Sonnet 4.6)

### 根本修正
- **「エクスプローラーで選択」でファイルが選択されない問題**を修正: `Popen(f'explorer /select,"{norm}"', shell=False)` に変更。

### 新機能
- 複数選択時に全ファイルを選択状態でエクスプローラーを開く: `SHOpenFolderAndSelectItems` を ctypes 経由で呼び出し。

---

## [v1.73] 2026-04-04 (Claude Sonnet 4.6)

### 高速化
- `ScanWorker` を `os.scandir` に全面置き換え。
- `PreloadWorker` をスレッドプール並列化 (`concurrent.futures`): max_workers = min(16, cpu_count * 2)。
- `load_thumb` を `QImageReader` ネイティブ縮小に刷新。Pillow非対応形式は自動フォールバック。サムネ正方形パディング廃止。

---

## [v1.72] 2026-04-04 (Claude Sonnet 4.6)

### 根本修正
- **Ctrl+Left / Ctrl+Right によるフォルダ移動が効かない問題**を修正: `_build_menubar` と `_setup_shortcuts` での同一キー二重登録（Ambiguous Shortcut）を解消。

---

## [v1.71] 2026-04-04 (Claude Sonnet 4.6)

### バグ修正
- `_mem` キャッシュのスレッド競合を解消: `_mem_lock` (threading.Lock) を新設。
- `MetaCache` LRUキャッシュ上限を追加: `_MAX_META_ENTRIES = 5000` で無制限肥大化を防止。

### 改善
- `tag_list` 早期リターンで正規表現エンジンの無駄呼び出しを削減。
- `_normalize_path` のUNCパス処理を強化。
- JPEG/WebP サムネイル生成を `Image.draft()` で高速化。

---

## [v1.70] 2026-04-04 (Claude Sonnet 4.6)

### 改善
- 画像読み込み速度向上: ThumbLoader 並列スレッド数 4→8、`_SCROLL_DEBOUNCE` 60→40ms、`_ROW_BUFFER` 2→3行、`_mem` キャッシュ上限 600→1200エントリ。

### 新機能
- LoRA分析ダイアログに最大化ボタン追加。
- コピーボタン付きエラーダイアログ (`_ErrorDialog`) を追加。
- **アクティビティログパネル (`_ConsolePanel`)**: ツールバー「📋 ログ」ボタンでトグル表示。タイムスタンプ + レベル(INFO/OK/WARN/ERR) + 処理時間(ms) を記録。

---

## [v1.69] 2026-04-04 (Claude Sonnet 4.6)

### バグ修正
- **LoRA分析が全く動かなくなっていた問題**を修正: `META._lock` 保持中に `parse_meta` (ファイルI/O) を呼ぶデッドロックを解消。`META` にスレッドセーフな `snapshot()` メソッドを追加。
- Ctrl+Left/Right でフォルダ移動できない問題を修正。

### 新機能
- プロパティダイアログ / ショートカットダイアログに「📋 コピー」ボタンを追加。

### 改善
- `_render_visible` の `to_remove` 判定を `O(n)` → `O(1)` の set 判定に変更。
- `_sel_image` でキャッシュミス時に非同期でメタを取得しUIをブロックしない方式に変更。

---

## [v1.68] 2026-04-04 (Claude Sonnet 4.6)

### バグ修正
- サムネイル二重表示: `DecorationRole` を廃止し `UserRole+1` でピクスマップを渡す方式に変更。

### 新機能
- LoRA使用率分析に「作成日」列 (COL_CDATE=5) を追加。
- 最大化ボタンを追加。
- 列ヘッダークリックでソート: 使用枚数/使用率/作成日/最終使用日の4列をクリックで昇順↔降順切り替え。

---

## [v1.67] 2026-04-03 (Claude Sonnet 4.6)

### 根本修正
- **LoRA使用率分析のサムネイルが表示されない問題**を完全修正: `QTimer.singleShot()` をバックグラウンドスレッドから呼び出していた（スレッドにQtイベントループがなく発火しない）問題を解消。`_thumb_loaded = Signal(str, object)` を追加しシグナル経由でUIスレッドにサムネを渡す。

---

## [v1.65] 2026-04-03 (Claude Sonnet 4.6)

### バグ修正
- サムネイル列が幅ゼロで表示されない問題を修正: `_build_ui` 末尾に `QTimer.singleShot(0, _fix_columns)` を追加。バックグラウンドスレッドでのQPixmap生成（Qt規約違反）を修正。

---

## [v1.64] 2026-04-03 (Claude Sonnet 4.6)

### 改善
- LoRA使用率分析のサムネイル表示を大きく改善: 行の高さを 56px → 120px に拡大。

---

## [v1.63] 2026-04-03 (Claude Sonnet 4.6)

### 新機能
- **LoRA使用率分析に削除機能を追加**: 右クリックメニュー「🗑 削除」と、チェックボックス一括削除機能を追加。
- **LoRA使用率分析にサムネイル列を追加**: 同stem の `.preview.jpeg` 等を非同期ロードして表示。

---

## [v1.62] 2026-04-03 (Claude Sonnet 4.6)

### バグ修正
- 「エクスプローラーで開く」でファイルが選択されない問題を修正: `subprocess.Popen(['explorer', '/select,', ファイルパス])` に変更。

---

## [v1.61] 2026-04-03 (Claude Sonnet 4.6)

### バグ修正
- **メタ情報のLoRAをクリックするとタグ一覧タブが開いてしまう問題**を修正: `_set_tag_search` に `switch_tab: bool = False` 引数を追加。

---

## [v1.60] 2026-04-03 (Claude Sonnet 4.6)

### 改善
- MetaPanel のスプリッターを縮めてもヘッダー行が消えないよう変更: `_HDR_H = 24px` を定義し `setMinimumHeight(_HDR_H)` を設定。

---

## [v1.59] 2026-04-03 (Claude Sonnet 4.6)

### 新機能
- **MetaPanel のセクションヘッダーをダブルクリックで「全コンテンツ表示」高さに瞬時展開**: 既に展開済みの場合は均等分割に戻すトグル動作。

---

## [v1.58] 2026-04-03 (Claude Sonnet 4.6)

### 改善
- 右パネルのタブ廃止: MetaPanel の「ファイル情報・メタ」ペインに 📋 メタ情報 / 🏷 タグ一覧 タブを内包。右パネルの `QTabWidget` を削除。
- お気に入り追加ボタンを "+" → "➕" 絵文字に変更 + フォント指定。
- サブフォルダ QCheckBox にチェックマーク表示を追加。

---

## [v1.57] 2026-04-03 (Claude Sonnet 4.6)

### バグ修正
- 左ペインお気に入りヘッダーの⭐アイコンが表示されない問題を修正: QLabel 個別にスタイルを設定（Segoe UI Emoji を明示指定）。

---

## [v1.56] 2026-04-03 (Claude Sonnet 4.6)

### バグ修正
- 絵文字アイコンが表示されない問題を修正: グローバルQSSの `font-family` に `"Segoe UI Emoji"` を先頭に追加。

---

## [v1.55] 2026-04-03 (Claude Sonnet 4.6)

### 改善
- Positive/Negativeのコピーボタンをヘッダー右端に移動: `_section_header` に `copy_fn` 引数を追加。

---

## [v1.54] 2026-04-03 (Claude Sonnet 4.6)

### 改善
- 右ペイン内の折りたたみ機能を廃止（バグの温床のため）。ツールバーの「メタ ▶」ボタンによる右パネル全体の折りたたみは引き続き動作。

---

## [v1.53] 2026-04-02 (Claude Sonnet 4.6)

### バグ修正
- レイアウトボタン再クリック時のサムネ点滅・スプリッターリセットを修正。

### 改善
- レイアウトA・C・Dのインラインプレビュースプリッター位置を永続化。
- 右パネル内を QSplitter(Vertical) で「プレビュー」と「メタ情報/タブ」に分割。MetaPanel 内部も QSplitter(Vertical) で3セクションに分割。

---

## [v1.52] 2026-04-02 (Claude Sonnet 4.6)

### 改善
- レイアウトBのみメタデータプレビュー（`_preview_label`）を表示。A/C/D/E レイアウト時は非表示。

### 新機能
- レイアウトA・Cで同じレイアウトボタンを再クリックするとサムネイルとプレビューの位置を逆転できるフリップ機能。

---

## [v1.50] 2026-04-02 (Claude Sonnet 4.6)

### 根本修正
- **同じレイアウトボタンを2回クリックするとサムネイルが消える問題**を根本修正: `_grid._resize_timer.stop()` + `_grid._render_timer.stop()` でタイマーを停止してから操作し、完了後に `_grid._full_rebuild()` を即時呼び出し。

---

## [v1.49] 2026-04-01 (Claude Sonnet 4.6)

### 改善
- LoRAフォルダ未設定→設定→保存後に自動でLoRA分析を再実行。

---

## [v1.46] 2026-04-01 (Claude Sonnet 4.6)

### 改善
- LoRAフォルダ未設定時のダイアログを改善: キーボード操作対応ダイアログに変更。設定画面を開きLoRAタブを直接フォーカスして表示。

---

## [v1.45] 2026-04-01 (Claude Sonnet 4.6)

### 改善
- **削除確認ダイアログにキーボード操作**を追加: ← / → / Tab でフォーカス移動、Enterで決定。

### 新機能
- **ファイルのドラッグ＆ドロップ送り出し対応**: サムネイルセルからブラウザ・エクスプローラー等へファイルをドラッグしてコピー/移動できる。

---

## [v1.44] 2026-04-01 (Claude Sonnet 4.6)

### 改善
- 削除確認ダイアログをキーボード操作に最適化: `QMessageBox` を廃止し `_DeleteConfirmDialog`（カスタムQDialog）を新設。Y/N/Enter/Esc を直接処理。`_delete_path` / `_delete_multi` / `_delete_current`（FullViewer）の3箇所すべてに適用。

---

## [v1.43] 2026-04-01 (Claude Sonnet 4.6)

### 設計変更
- レイアウトC/EでフォルダツリーはそのまW維持、右パネル（メタ）のみ非表示にするよう設計変更。

---

## [v1.42] 2026-04-01 (Claude Sonnet 4.6)

### バグ修正
- 起動時にレイアウトC/Eを復元するとフォルダツリーが消える問題を修正: レイアウト復元タイマーを `_build_ui()` 内から `__init__` 末尾に移動。

---

## [v1.41] 2026-04-01 (Claude Sonnet 4.6)

### 根本修正
- **レイアウト切り替え時にユーザーが閉じたパネルが勝手に復元される問題**を完全修正: `_user_collapsed_right` フラグを新設し左パネルと完全対称化。

---

## [v1.40] 2026-04-01 (Claude Sonnet 4.6)

### バグ修正
- FullViewer: ズーム中の矢印キーがナビゲーションとスクロールのどちらに働くか不明瞭だった問題を修正。ズーム時はパン、通常時は前後ナビゲーションに分岐。
- MainWindow: OSリサイズ/最大化解除でパネル幅が誤った値で上書き保存される問題を修正: `changeEvent` で300ms デバウンス後に更新。
- `splitterMoved` デバウンス保存を実装。

---

## [v1.39] 2026-04-01 (Claude Sonnet 4.6)

### 改善
- `parse_meta` のメタデータ解析強化: JPG/WebP/HEICのEXIF UserComment・XMP・IFD0からSD生成パラメータを抽出するよう拡張。

### 新機能
- **FullViewer非同期デコード導入** (`_PixmapLoader` / `_load_pixmap_async`): 巨大画像でのGUIフリーズを防止。
- 削除ダイアログの誤操作防止: デフォルトボタンをNoに変更。
- MetaCache スレッドセーフ化: `threading.Lock` を追加。
- `_normalize_path` 堅牢化: Windows MAX_PATH対応、UNCパス正規化改善。

---

## [v1.34] 2026-04-01 (Claude Sonnet 4.6)

### バグ修正
- 全ペインのフォルダツリー表示/非表示の挙動を統一: 全ペイン（C・E含む）で `_left_panel_widget.hide()/show()` に統一。

---

## [v1.33] 2026-04-01 (Claude Sonnet 4.6)

### 根本修正
- レイアウト「全(E)」から他レイアウトへの切り替え時にフォルダツリーが表示されない問題を根本修正: `_user_collapsed_left` フラグを新設。

---

## [v1.32] 2026-04-01 (Claude Sonnet 4.6)

### バグ修正
- フォルダツリーの幅がペイン操作で変わってしまう問題を修正: `splitter.splitterMoved` シグナルで随時更新。
- パネル非表示時に他パネルの幅計算がズレる問題を修正。
- レイアウト「全(E)」から他レイアウトに戻るとフォルダツリーが消える問題を修正。

---

## [v1.31] 2026-04-01 (Claude Sonnet 4.6)

### バグ修正
- レイアウトE（全）: ≡ボタンを押すとフォルダツリーエリアが残る問題を修正: `_left_panel_widget.hide()` で左パネルwidgetごと非表示に変更。
- レイアウトE: メタ情報オーバーレイを完全削除（右パネルに同等機能があるため）。レイアウトEの定義を「グリッド全画面」に変更（オーバーレイなし）。

---

## [v1.30] 2026-04-01 (Claude Sonnet 4.6)

### バグ修正
- FullViewer: fitボタンを押すと勝手に最大化する問題を修正。
- FullViewer: `_apply_view` をウィンドウ状態から完全に切り離し。
- FullViewer: ボタンラベルを「⊞ fit」「⊟ 原寸」に統一。

---

## [v1.29] 2026-04-01 (Claude Sonnet 4.6)

### バグ修正
- FullViewer: 小ウィンドウで開いた時に画像が原寸大にならない問題を修正。
- FullViewer: 最大化→通常ウィンドウに戻すと画像が縮小される問題を修正。

---

## [v1.28] 2026-04-01 (Claude Sonnet 4.6)

### 新機能
- FullViewer: ウィンドウの最大化状態を記憶して次回に引き継ぐ機能を追加。

---

## [v1.27] 2026-03-31 (Claude Sonnet 4.6)

### バグ修正
- 起動時CMDウィンドウが残る問題を修正: `pythonw.exe` へ DETACHED_PROCESS で再起動するよう変更。
- FullViewer: SpaceでSSボタンが反応する問題を修正。
- FullViewer: 全画面→最大化→全画面で元の大きさに戻らない問題を修正。
- FullViewer: ウィンドウモード時のサイズが毎回バラバラな問題を修正: `_init_window()` を新設し画像サイズに合わせたウィンドウサイズを計算。

---

## [v1.26] 2026-03-31 (Claude Sonnet 4.6)

### バグ修正
- FullViewer: 画像画質が悪い問題を修正: `SmoothTransformation` を追加。
- FullViewer: キー入力が効かない問題を修正: ツールバーボタンに `setFocusPolicy(NoFocus)` を設定。

---

## [v2.0f-Qt] 2026-03-31 (Claude Sonnet 4.6)

### バグ修正
- FullViewer: ウィンドウが開いても画像が表示されない問題を修正: `QTimer.singleShot(50ms)` で `_show_image` を遅延呼び出し。
- 起動時のCMDコンソールウィンドウを非表示に。
- 左パネル開閉の ≡ ボタンを拡大（18×48px → 22×80px）。

---

## [v2.0e-Qt] 2026-03-31 (Claude Sonnet 4.6)

### バグ修正
- FullViewer: ダブルクリックで開いた画像の画質が悪い問題を修正: `_load_pixmap` を新設し `QPixmap(path)` でQtネイティブデコード。
- FullViewer: キー入力が効かない問題を修正: `QGraphicsView` に `setFocusPolicy(NoFocus)` / `setInteractive(False)` を設定。
- FullViewer: 全画面化してもツールバーが見える問題を修正: `showFullScreen()` / `showMaximized()` を `_toggle_immersive` で切り替え。

---

## [v2.0d-Qt] 2026-03-31 (Claude Sonnet 4.6)

### バグ修正
- レイアウトC/E → A/B/D に切り替えたとき左パネル（ツリー）が復元されない問題を修正。

---

## [v2.0c-Qt] 2026-03-31 (Claude Sonnet 4.6)

### バグ修正
- ≡縦バーボタンを押すとボタンごと消える問題を修正: `_left_panel_widget.hide()` → `_left_main_content.hide()` に変更。

---

## [v2.0b-Qt] 2026-03-31 (Claude Sonnet 4.6)

### バグ修正
- 左ペイン縦バー「≡」ボタンがツールバー「◀ フォルダ」と異なる挙動をする問題を修正: 縦バーボタンの `clicked` → `_toggle_left_panel` を直接呼ぶよう変更。

---

## [v2.0-Qt] 2026-03-31 (Claude Sonnet 4.6)

### 新機能
- **左ペインをWindowsエクスプローラー風に全面刷新**: QFileSystemModel のルートをPC全体に変更。ツリーをスプリッターで「⭐ お気に入り」と「📁 フォルダ」に分割。ツリー右クリックメニューに「⭐ お気に入りに追加」を実装。
- 左ペイン表示/非表示ボタンを左端縦バーとして配置。

---

## [v1.9b-Qt] 2026-03-31 (Claude Sonnet 4.6)

### バグ修正
- `monkey-patch(mousePressEvent代入)` はPySide6では動作しないため `installEventFilter` + `eventFilter` で正しく viewport イベントを捕捉する方式に全面置き換え。
- Ctrl+A が動かない問題を修正: `VirtualGrid.keyPressEvent` 冒頭で明示的に処理。

---

## [v1.9-Qt] 2026-03-31 (Claude Sonnet 4.6)

### 新機能
- 前回開いていたフォルダを起動時に自動復元。
- Ctrl+B でブックマーク（お気に入り）ダイアログを表示: `_show_bookmark_dialog` を新設。
- **マウスドラッグによる範囲選択（ラバーバンド選択）**: ドラッグ矩形と交差するセルを複数選択。`QRubberBand` で描画。
- 右パネルのプレビューと右パネル全体をドラッグでリサイズ可能: `_right_vsplitter` を新設。

---

## [v1.8-Qt] 2026-03-31 (Claude Sonnet 4.6)

### バグ修正
- 複数選択の一括削除バグ修正: `get_selection()` で複数取得し `_delete_multi()` で一括処理。

### 新機能
- PageUp/PageDown でページ送り。
- Windowsエクスプローラー相当のキーボード操作を実装: F2 / Shift+Delete / Ctrl+C / Ctrl+X / Ctrl+V / Ctrl+Shift+N / Ctrl+D / Alt+矢印 / Alt+Enter / Shift+矢印 / Escape。
- 右クリックメニューをエクスプローラー相当に拡張。

---

## [v1.7-Qt] 2026-03-31 (Claude Sonnet 4.6)

### バグ修正
- **複数選択バグ修正**: クリック①→Ctrl+クリック②でクリック①の選択が消える問題を修正。通常クリック時も `_multi_sel.add(path)` を追加するなど3点の原因を修正。

---

## [v1.6-Qt] 2026-03-31 (Claude Sonnet 4.6)

### 改善
- サムネサイズ変更をCtrl+ホイールに一本化: ツールバーのプリセットボタンを廃止。

---

## [v1.5-Qt] 2026-03-31 (Claude Sonnet 4.6)

### バグ修正
- プレビュースケール修正: `load_preview_pixmap` を新設（アスペクト比保持、パディングなし）。

### 新機能
- 右パネルのプレビューを復活: レイアウトBでのみ表示。

---

## [v1.4-Qt] 2026-03-31 (Claude Sonnet 4.6)

### バグ修正
- プレビューサイズ修正: ラベルの実サイズを使いパネルにフィットするよう修正。resizeEvent フックを追加。

### 改善
- サイズスライダー → タブボタン化: 「小(80px)」「中(160px)」「大(260px)」のプリセットタブボタンに置換。
- レイアウトボタンを文字表記に変更（「上下」「右」「左右」「帯」「全」）。

---

## [v1.3-Qt] 2026-03-31 (Claude Sonnet 4.6)

### バグ修正
- ◀フォルダ / メタ▶ ボタンが機能しない・完全に隠れない問題を修正: `setChildrenCollapsible(True)` に変更し `hide()/show()` を組み合わせて確実に完全非表示。`toggled` → `clicked` シグナルに変更（再帰呼び出し防止）。

---

## [v1.2-Qt] 2026-03-31 (Claude Sonnet 4.6)

### 改善
- レイアウトボタンA〜Eを絵文字アイコンに変更（🔼📋↔🎞👁）。
- ◀フォルダ / メタ▶ ボタンをpane_barからツールバーに移動。
- ボタンON/OFFの表示を背景塗りつぶしから下線スタイルに変更。
- バージョン情報・AI向けアーキテクチャ説明をファイル冒頭に追加。

---

## [v1.1-Qt] 2026-03-31 (Claude Sonnet 4.6)

### 新機能
- レイアウト A〜E を全実装: A(上部プレビュー) / B(右パネル) / C(左右分割) / D(フィルムストリップ) / E(オーバーレイ)。
- メタ情報/タグ一覧ボタンをセンターpane_barから右パネルヘッダーバーに移動。
- ボタンスタイル管理を `setObjectName` + QSSに統一。

### バグ修正
- `_switch_layout` の `_bg/_fg` 未定義 NameError を修正。
- f-string内クォート競合 SyntaxError を修正（Python 3.11以下対応）。

---

## [v1.0-Qt] 2026-03-31 (Claude Sonnet 4.6)

### 初版
- tkinter版 v11 を PySide6 で完全書き直し。
- 仮想スクロールグリッド / メタデータ解析 / LoRA分析 / FullViewer 等を移植。

---

## [v2.03a] 2026-04-08 (Codex)

### UI更新
- サムネイル一覧の更新を差分反映寄りにして、削除後にサムネイルが一瞬消えにくいよう調整。
- `VirtualGrid` のスクロール処理でデバウンス待ちの前に描画を走らせ、スクロールバーをドラッグ中の空白を減らすよう修正。
- Ctrl+ホイールでサムネイルサイズ変更時に先頭へ飛んでしまう不具合を修正。スクロール位置を比率で維持するよう調整。
- 削除確認ダイアログを先に描画してから待機に入るようにし、白いまま遅れて表示される体感を改善。
- サムネイルのクリック確定をマウスリリース時へ変更し、ドラッグ開始時に追尾画像の表示や選択ハイライトが遅れやすい問題を軽減。
