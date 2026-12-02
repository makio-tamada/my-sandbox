# 0010: LanceDB 0.42 のハイブリッド検索で、FTS が1件しか当たらない識別子クエリの完全一致文書が上位に戻るかを 0.41 と実測比較

<!-- ここには動かし方だけを書く。結果と考察は reports/0010-lancedb-hybrid-tie-normalization.md に書く -->

## 動かし方

2 vCPU の VM で全部で約 25 分。

```shell
# 0. 最小再現（5 文書）。版ごとに数秒
for v in 0.41.0 0.42.1; do
  uv run --no-project --python 3.13 --with lancedb==$v --with numpy python repro_minimal.py
done

# 1. コーパス・クエリ・ベクトルを作る（それぞれ約 10 秒 / 約 45 秒）
uv run make_corpus.py --root /usr/local/lib/python3.13 --data data/stdlib
uv run make_corpus.py --root /usr/local/lib/python3.13 --data data/full --include-dist

# 2. 版ごとに計測する（stdlib は 1 回あたり約 1 分、full は約 4 分）
for v in 0.41.0 0.42.1; do
  uv run --no-project --python 3.13 --with lancedb==$v --with numpy python bench.py --data data/stdlib --out results/stdlib-$v.json
done
# 2 回目は順番を入れ替える（レイテンシの実行順の影響を見るため）
for v in 0.42.1 0.41.0; do
  uv run --no-project --python 3.13 --with lancedb==$v --with numpy python bench.py --data data/stdlib --out results/stdlib-$v.run2.json
done
for v in 0.42.1 0.41.0; do
  uv run --no-project --python 3.13 --with lancedb==$v --with numpy python bench.py --data data/full --out results/full-$v.json
done

# 3. クエリ単位の結果は大きいので圧縮し、表にする（標準ライブラリだけ）
gzip -9 -f results/stdlib-*.json results/full-*.json
python3 summarize.py > results/summary.md
```

| ファイル | 内容 |
| --- | --- |
| `repro_minimal.py` | 5 文書で FTS 1 件ヒット時のハイブリッド検索の結果を表示する。出力は `results/repro_minimal.txt` |
| `make_corpus.py` | Python 3.13 の docstring からコーパスを作り、識別子クエリ（文書頻度 1 / 2）と文章クエリを作る。ベクトルは TF-IDF → SVD(128) → L2 正規化。`data/` はコミットしない |
| `bench.py` | 1 版について、FTS 単独・ベクトル単独・ハイブリッド 4 通りの上位を全クエリで記録し、レイテンシを測る |
| `summarize.py` | `results/*.json`（なければ `*.json.gz`）から `results/summary.md` を作る |
| `check_ties.py` | 保存済みの同点フラグを丸めない判定と照合する。初版（6 桁に丸めて判定）の結果に対して実行した出力が `results/check_ties.txt`。主コーパスはその後、判定を直した `bench.py` で再計測した |

`results/data_meta_*.json` は手順 1 の `data/*/meta.json` の写し（文書数・ベクトルとクエリのハッシュ）。
`full` コーパスは実行環境の `dist-packages` に入っているパッケージに依存するので、手元では文書数が変わる。
