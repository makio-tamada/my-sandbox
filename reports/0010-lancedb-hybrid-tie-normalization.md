# 0010: LanceDB 0.42 のハイブリッド検索で、FTS が1件しか当たらない識別子クエリの完全一致文書が上位に戻るかを 0.41 と実測比較

**結論**: 識別子 1 語のクエリ（FTS ヒット 1 件）で `LinearCombinationReranker` の Hit@1 は 0.41.0 の 92.6% から 0.42.1 で 97.2% に上がり、正解がベクトル上位 10 件に入らないクエリでは Recall@10 が 0% から 100% に戻った。ただしベクトル側の上位 10 件が同じ距離で並ぶと（重複 docstring）、0.42.1 の既定の `normalize="score"` でも完全一致文書は 10 位以内に入らない（`normalize="rank"` か RRF なら入る）。文章クエリと RRF の結果は版で 1 件も変わらなかった。

| 項目 | 値 |
| --- | --- |
| Issue | #21 |
| PR | #22 |
| 実施日 | 2026-12-02 |
| 種別 | python-script |
| 状態 | ✅ 完了 |
| コード | [experiments/0010-lancedb-hybrid-tie-normalization/](../experiments/0010-lancedb-hybrid-tie-normalization/) |

## 何を確かめたかったか

LanceDB のハイブリッド検索（`query_type="hybrid"`）は、FTS の BM25 スコアとベクトル距離をそれぞれ min-max で 0〜1 に正規化してからリランカーで結合する。0.42.0（2026-11-30）に入った lancedb#4858 は、**FTS のスコアが全件同じ（ヒット 1 件を含む）ときに正規化の範囲が 0 になり、スコアが 0 になる**問題を直した。0.41 までは、`LinearCombinationReranker` がこの 0 を「FTS に出てこなかった文書」と同じに扱うので、キーワードが完全一致した唯一の文書が、キーワードを含まない文書より下に並んでいた。

型番・関数名・エラーコードのような**識別子 1 語のクエリ**は、まさに FTS が 1 件しか当たらない状況になる。RAG でハイブリッド検索を入れる動機の大半はこの種のクエリなので、次を確かめた。

- 仮説 1: 0.41 + `LinearCombinationReranker` では、FTS 1 件ヒットの完全一致文書がベクトル上位に入っていないと結合後に最下位になり、`limit` で切られて Recall@10 から消える。0.42 では戻る
- 仮説 2: 既定の重み（ベクトル 0.7 / FTS 0.3）では、0.42 でもベクトル側で弱い文書はトップ 1 にならない
- 仮説 3: `RRFReranker`（ハイブリッド検索の既定）は順位しか使わないので版で変わらない
- 仮説 4: 文章クエリ（FTS が多数ヒットして同点が起きにくい）では版で結果が変わらない。レイテンシの差はばらつきの範囲内

## 前提・計測環境

| 項目 | 内容 |
| --- | --- |
| マシン | クラウドの Linux VM（Intel Xeon @ 2.30GHz、2 vCPU、メモリ 7.8GiB、Ubuntu 24.04.5、カーネル 6.18） |
| Python | 3.13.18（uv 0.11.32 で版ごとに環境を作成。PyPI からの取得は可能だった） |
| 主要ライブラリ | lancedb 0.41.0 / 0.42.1（どちらも pyarrow 26.0.1、numpy 2.5.3、lance-namespace 0.13.0）。コーパス作成は scikit-learn 1.9.1、numpy 2.5.5 |
| 埋め込み | HF Hub に届かない環境のため、学習済みモデルではなく TF-IDF（英数字トークン、min_df=1、sublinear_tf）→ TruncatedSVD(128) → L2 正規化 |
| データ規模 | 主: Python 3.13 標準ライブラリの docstring 5,521 件（`dist-packages` と `site-packages`、テストを除く）。副: 実行環境の `dist-packages`（scipy、pandas、matplotlib など）も含めた 58,112 件 |
| クエリ | `ident`: 文書頻度 1 の識別子 1 語（修飾名に含まれるもの）500 件。`ident2`: 文書頻度 2 の識別子 1 語 300 件（正解は 2 文書のどちらか）。`sent`: docstring の最初の文（5〜30 語）500 件。乱数シード 42 |
| 索引 | FTS は `create_fts_index("text")` の既定（native、simple トークナイザ）。ベクトル索引は作らず総当たり（ANN の誤差を混ぜないため） |
| 検索 | `tbl.search(query_type="hybrid").vector(qv).text(q).rerank(reranker, normalize=...).limit(10)` |
| リランカー | `lc0.7-score`: LinearCombination(weight=0.7) + normalize="score"（LinearCombination を使うときの既定）、`lc0.7-rank`: 同 + normalize="rank"、`lc0.5-score`: weight=0.5、`rrf`: RRFReranker（ハイブリッド検索の既定） |
| 試行回数 | 精度は全クエリ 1 回（決定的。2 回実行して同値）。レイテンシは各集合の先頭 200 クエリを 1 件ずつ、ウォームアップ 20 件の後 5 周 |

## 手順（再現方法）

```shell
cd experiments/0010-lancedb-hybrid-tie-normalization

# 最小再現（5 文書）
for v in 0.41.0 0.42.1; do
  uv run --no-project --python 3.13 --with lancedb==$v --with numpy python repro_minimal.py
done

uv run make_corpus.py --root /usr/local/lib/python3.13 --data data/stdlib
uv run make_corpus.py --root /usr/local/lib/python3.13 --data data/full --include-dist

for v in 0.41.0 0.42.1; do
  uv run --no-project --python 3.13 --with lancedb==$v --with numpy python bench.py --data data/stdlib --out results/stdlib-$v.json
done
for v in 0.42.1 0.41.0; do
  uv run --no-project --python 3.13 --with lancedb==$v --with numpy python bench.py --data data/stdlib --out results/stdlib-$v.run2.json
done
for v in 0.42.1 0.41.0; do
  uv run --no-project --python 3.13 --with lancedb==$v --with numpy python bench.py --data data/full --out results/full-$v.json
done

gzip -9 -f results/stdlib-*.json results/full-*.json
python3 summarize.py > results/summary.md
```

全体の所要時間は約 25 分（stdlib の計測は 1 回あたり約 1 分、full は約 4 分）。

## 結果

全表は [results/summary.md](../experiments/0010-lancedb-hybrid-tie-normalization/results/summary.md)。

### 最小再現（5 文書、`zyxwvu` は文書 2 にだけ出現）

```text
lancedb 0.41.0
FTS: [(2, 1.304)]
LinearCombination, normalize=score: doc0=0.700, doc4=0.168, doc3=0.000
LinearCombination, normalize=rank : doc0=0.700, doc4=0.350, doc3=0.000
RRF                              : doc0=0.016, doc2=0.016, doc4=0.016
lancedb 0.42.1
FTS: [(2, 1.304)]
LinearCombination, normalize=score: doc0=0.700, doc2=0.300, doc4=0.168
LinearCombination, normalize=rank : doc0=0.700, doc4=0.350, doc2=0.300
RRF                              : doc0=0.016, doc2=0.016, doc4=0.016
```

0.41.0 ではキーワードが唯一一致した文書 2 が上位 3 件に入らず、キーワードを含まない文書 3（スコア 0.000）が 3 位に入る。

### クエリ集合の性質（主コーパス 5,521 件。両版で同値）

| 集合 | 件数 | FTS ヒット数の中央値 | FTS 1 件だけ | FTS で正解 1 位 | ベクトル上位10に正解 | ベクトル上位10が全件同距離 |
| --- | --- | --- | --- | --- | --- | --- |
| ident | 500 | 1 | 93.6% | 97.0% | 98.6% | 0.0% |
| ident2 | 300 | 2 | 0.0% | 75.7% | 100.0% | 0.0% |
| sent | 500 | 50 | 0.0% | 87.0% | 92.4% | 0.0% |

### ハイブリッド検索の精度（主コーパス、limit=10）

| 集合 | リランカー | 0.41.0 Hit@1 | 0.42.1 Hit@1 | 0.41.0 Recall@10 | 0.42.1 Recall@10 | 0.41.0 MRR | 0.42.1 MRR |
| --- | --- | --- | --- | --- | --- | --- | --- |
| ident | lc0.7-score | 92.6% | **97.2%** | 98.6% | **100.0%** | 0.951 | 0.982 |
| ident | lc0.7-rank | 92.4% | 96.8% | 98.6% | 100.0% | 0.950 | 0.977 |
| ident | lc0.5-score | 92.6% | 98.2% | 98.6% | 100.0% | 0.951 | 0.991 |
| ident | rrf | 98.2% | 98.2% | 100.0% | 100.0% | 0.991 | 0.991 |
| ident2 | lc0.7-score | 99.0% | 99.0% | 99.7% | 99.7% | 0.992 | 0.992 |
| ident2 | rrf | 97.7% | 97.7% | 100.0% | 100.0% | 0.986 | 0.986 |
| sent | lc0.7-score | 73.4% | 73.4% | 99.0% | 99.0% | 0.825 | 0.825 |
| sent | lc0.5-score | 79.0% | 79.0% | 99.2% | 99.2% | 0.879 | 0.879 |
| sent | rrf | 74.0% | 74.0% | 99.2% | 99.2% | 0.845 | 0.845 |

版の間で上位 10 件（順序込み）が変わったクエリは、`ident` × LinearCombination 系で 7.0%、`ident2` × lc0.7-score / lc0.5-score で 0.3%、`sent` と `rrf` は全集合で 0.0%。

### ident（FTS 1 件ヒット）の内訳: lc0.7-score

| コーパス | ベクトル上位10に正解 | ベクトル上位10が全件同距離 | 件数 | 0.41.0 Hit@1 | 0.42.1 Hit@1 | 0.41.0 Recall@10 | 0.42.1 Recall@10 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 主 | 入る | いいえ | 461 | 93.9% | 98.9% | 100.0% | 100.0% |
| 主 | 入らない | いいえ | 7 | 0.0% | 0.0% | **0.0%** | **100.0%** |
| 副 | 入る | いいえ | 461 | 92.4% | 99.1% | 100.0% | 100.0% |
| 副 | 入らない | いいえ | 5 | 0.0% | 0.0% | **0.0%** | **100.0%** |
| 副 | 入らない | はい | 17 | 0.0% | 0.0% | **0.0%** | **0.0%** |

副コーパスの「入らない・同距離はい」17 件は、同じリランカーで `normalize="rank"` にすると 0.42.1 で Recall@10 100.0%（0.41.0 は 0.0%）、`rrf` は両版で 100.0%。

### レイテンシ（lc0.7-score、1 クエリずつ。5 周の周ごとの値の中央値 [最小〜最大]）

| コーパス | 版 | 実行順 | 集合 | p50 (ms) | p95 (ms) |
| --- | --- | --- | --- | --- | --- |
| 主 | 0.41.0 | 先 | ident | 10.1 [9.5〜11.3] | 12.1 [11.3〜12.9] |
| 主 | 0.41.0 | 後 | ident | 11.6 [10.3〜12.6] | 14.1 [12.0〜15.5] |
| 主 | 0.42.1 | 後 | ident | 6.0 [5.7〜6.7] | 7.2 [7.0〜10.5] |
| 主 | 0.42.1 | 先 | ident | 5.5 [5.0〜6.3] | 7.2 [6.6〜8.5] |
| 主 | 0.41.0 | 先 | sent | 10.4 [7.4〜11.1] | 13.7 [10.5〜14.7] |
| 主 | 0.41.0 | 後 | sent | 10.4 [8.7〜12.0] | 12.6 [11.3〜15.3] |
| 主 | 0.42.1 | 後 | sent | 5.6 [4.8〜6.7] | 7.9 [6.4〜8.2] |
| 主 | 0.42.1 | 先 | sent | 5.8 [5.2〜6.5] | 7.3 [6.1〜8.4] |
| 副 | 0.41.0 | 後 | ident | 30.4 [28.0〜38.3] | 43.3 [36.8〜50.2] |
| 副 | 0.42.1 | 先 | ident | 21.7 [20.2〜22.4] | 27.4 [25.3〜32.0] |
| 副 | 0.41.0 | 後 | sent | 37.0 [32.2〜43.0] | 50.3 [44.8〜55.1] |
| 副 | 0.42.1 | 先 | sent | 23.1 [21.6〜25.7] | 32.1 [26.0〜35.0] |

表の作成と FTS 索引の構築は両版とも主コーパスで約 0.1 秒、副コーパスで約 1 秒（insert 0.4 秒、FTS 索引 1.0〜1.2 秒）。

## 予想と違ったこと・ハマったこと

1. **0.42.1 でも、正解がベクトル上位 10 件に入らない識別子クエリの一部が 10 位以内に戻らなかった。** 最初に副コーパスで回したとき、正解がベクトル上位 10 件に入らない 22 件のうち 17 件が 0.42.1 でも `lc0.7-score` の上位 10 件に入らなかった。「ベクトル側 10 件の最下位は正規化で 0 点になるので、FTS の 0.3 点を持つ完全一致文書は必ず 10 位以内に残る」という読みと合わない。`_combine_hybrid_results` を差し替えて各レッグの件数と点数を出したところ、ベクトル側 10 件の距離がすべて `0.1568049192428589` で同じだった（mediapipe の自動生成コード `...schema_py_generated.MulOptions.GetRootAsMulOptions` などの、名前だけ違う同じ docstring の群）。

   ```text
   0.42.1 leg sizes (vector, fts, limit): [(10, 1, 10)]
   16427 0.1568049192428589 None 0.7
   16428 0.1568049192428589 None 0.7
   ...（10 件すべて 0.7）
   target [16470]
   ```

   距離側の正規化は 0.42.1 でも「同点 → 0（最良）」なので、ベクトル側 10 件が全員 0.7 点になり、FTS 側の 0.3 点では割り込めない。#4858 が直したのは FTS 側の同点だけで、**ベクトル側の同点（重複チャンク）はそのまま**だった。`normalize="rank"` は `np.argsort` で同点にも別々の順位を振るので、この場合でも完全一致文書が 10 位以内に入る。
2. **最初のコーパスの 9 割が標準ライブラリではなかった。** `/usr/local/lib/python3.13` 以下から `site-packages` だけ除いたつもりが、`dist-packages`（この VM に入っている scipy・pandas など）が 58,112 件中 52,591 件を占めていた。他の環境で再現できないので、標準ライブラリだけのコーパスを主にし、`dist-packages` 込みは副（重複 docstring の例として）に回した。
3. **識別子 1 語のクエリなのに、ベクトル検索がほぼ当ててしまう。** TF-IDF + SVD では文書頻度 1 の語がそのまま文書の方向を持つので、主コーパスの `ident` は 98.6% でベクトル上位 10 件に正解が入った。学習済みの埋め込みモデルは見たことのない識別子に弱いので、実運用ではこの割合はもっと低く、#4858 の効果が出る「入らない」側のクエリが多くなるはず（未検証）。
4. **`ident` の 6.4% は FTS が 2 件以上ヒットした。** 文書頻度は自前で `[a-z0-9]+` に区切って数えたが、LanceDB の simple トークナイザとは区切り方が一部違う。内訳表は FTS ヒットが実際に 1 件だったクエリだけに絞った。
5. **同点の判定を丸めていて、主コーパスで 4 件を誤分類していた。** 初版の `bench.py` は「上位 10 件が全件同距離か」を小数点以下 6 桁に丸めて判定していた（PR のレビューで指摘）。LanceDB の正規化は丸めずに `max - min == 0` で分岐するので、丸めずに判定し直す `check_ties.py` を書いて照合したところ、主コーパスで 4 件が「丸めると同点・実際は同点でない」だった（`results/check_ties.txt`。副コーパスの 17 件は丸めなくても同点で不一致 0 件）。判定を直して主コーパスを再計測し、上位 10 件と各順位が初版と完全に一致することを確かめたうえで、内訳表とレイテンシ（再計測の値）を差し替えた。
6. `create_fts_index` は両版で `DeprecatedWarning: create_fts_index is deprecated as of 0.25.0. Use create_index() with config=FTS() instead.` を出す。両版で同じ書き方にそろえるためそのまま使った。

## 考察

- **仮説 1 は当たった。** 0.41.0 では、FTS 1 件ヒットの完全一致文書は FTS からの得点が 0 になり、ベクトル側でも上位にいなければ `limit=10` で切られた（主 7 件・副 5 件で Recall@10 0%）。0.42.1 では FTS 分の 0.3 点が加わり、これらは全件 10 位以内に戻った。ベクトル上位 10 件に正解がいる場合も、0.41.0 は実質ベクトル単独の順位だったのが、0.42.1 ではトップ 1 に押し上げられた（Hit@1 93.9% → 98.9%）。
- **仮説 2 も当たった。** 正解がベクトル上位 10 件にいないクエリは、0.42.1 でも Hit@1 0%。0.3 点ではベクトル 1 位の 0.7 点に届かない。完全一致を確実にトップに置きたいなら、重みを FTS 寄りにする（lc0.5 で ident の Hit@1 98.2%）か、RRF を使う。
- **仮説 3・4（精度）も当たった。** RRF と文章クエリは、全クエリで上位 10 件が版の間で 1 件も変わらなかった。0.41 → 0.42 の更新で既存の文章検索の結果が動く心配はない。
- **仮説 4（レイテンシ）は外れた。** 0.42.1 は実行順を入れ替えても、主コーパスで p50 が 5.5〜6.0ms（0.41.0 は 10.1〜11.6ms）、副コーパスで 21.7〜23.1ms（同 30.4〜37.0ms）と、どの組み合わせでも速かった。原因は調べていない（未検証）。
- **どう選ぶか。** `LinearCombinationReranker` を使っている RAG で識別子検索が多いなら、0.42 以降に上げる価値がある。ただし、ボイラープレートや自動生成コードのような重複チャンクが多いコーパスでは、ベクトル側の同点で同じ現象が残るので、`normalize="rank"` にするか RRF を使う。RRF はこの実験の識別子クエリでは両版とも Recall@10 100%、Hit@1 は主 98.2%・副 95.4% で、版の影響を受けない。

## 未検証・残課題

- 学習済みの埋め込みモデル（sentence-transformers など）での効果。HF Hub に届かない環境のため TF-IDF + SVD で代用した。識別子にはベクトル側が強く出る代用なので、効果は小さめに出ている可能性がある
- 0.43.0-beta.0（2026-12-01、PyPI 未公開）に入ったハイブリッド検索の関連修正（#4772 の各レッグの取得窓、#5253 の同点の順位、#5245 の片側が空のときの重み）
- 0.42.1 が 0.41.0 より速い理由（Rust 側か Python 側か、どのレッグか）
- `ident2`（FTS 2 件ヒット）では、min-max 正規化で FTS の 2 位が 0 点（FTS に出てこなかった文書と同じ）になる挙動は両版で同じ。これが精度にどれだけ効くかは、今回のクエリでは差が出ず未確認
- ベクトル索引（IVF-PQ / HNSW）を作った場合。今回は総当たりのみ
- 日本語テキスト（トークナイザが変わると「FTS 1 件ヒット」の出方が変わる）

## 参考リンク

- [lancedb#4858 fix(python): give tied FTS scores full weight in hybrid normalization](https://github.com/lancedb/lancedb/pull/4858)
- [LanceDB v0.42.0-beta.38 リリースノート（#4858 を含む）](https://github.com/lancedb/lancedb/releases/tag/v0.42.0-beta.38)
- [LanceDB リリース一覧（v0.42.0 / v0.42.1 / v0.43.0-beta.0）](https://github.com/lancedb/lancedb/releases)
- [lancedb 0.42.1（PyPI）](https://pypi.org/project/lancedb/0.42.1/)
