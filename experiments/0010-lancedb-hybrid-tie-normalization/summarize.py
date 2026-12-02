"""results/<コーパス>-<版>[.run2].json[.gz] から results/summary.md を作る（標準ライブラリだけ）。

bench.py の出力はクエリ単位の結果を含み大きいので、コミット前に gzip -9 で圧縮している。

    python3 summarize.py > results/summary.md
"""

import gzip
import json
import pathlib
from statistics import median


def read_json(path: pathlib.Path):
    # 再計測した未圧縮の JSON があればそちらを優先する（古い .gz で集計しないため）
    if path.exists():
        return json.loads(path.read_text())
    gz = path.with_name(path.name + ".gz")
    return json.loads(gzip.decompress(gz.read_bytes()))


def exists(path: pathlib.Path) -> bool:
    return path.exists() or path.with_name(path.name + ".gz").exists()

HERE = pathlib.Path(__file__).parent
RES = HERE / "results"
VERSIONS = ["0.41.0", "0.42.1"]
CONFIGS = ["lc0.7-score", "lc0.7-rank", "lc0.5-score", "rrf"]
SETS = ["ident", "ident2", "sent"]
CORPORA = {"stdlib": "標準ライブラリだけ（主）", "full": "dist-packages 込み（副）"}


def rank_of(top, targets):
    return next((i + 1 for i, d in enumerate(top) if d in targets), None)


def metrics(ranks):
    n = len(ranks)
    return {
        "hit1": sum(r == 1 for r in ranks) / n * 100,
        "r10": sum(r is not None for r in ranks) / n * 100,
        "mrr": sum(1 / r for r in ranks if r) / n,
    }


def in_vec10(r):
    return r["vec_rank"] is not None and r["vec_rank"] <= 10


def corpus_section(corpus: str, label: str) -> None:
    data = {v: read_json(RES / f"{corpus}-{v}.json") for v in VERSIONS}
    base = data[VERSIONS[0]]
    targets = base["targets"]
    print(f"\n# コーパス: {label}（文書 {base['n_docs']:,} 件）\n")

    print("## クエリ集合の性質（0.41.0 / 0.42.1 で同じ値になることを確認済みの列は 0.41.0 の値）\n")
    print("| 集合 | 件数 | FTS ヒット数の中央値 | FTS 1 件だけ | FTS 全件同点(2件以上) | FTS で正解 1 位 | ベクトル上位10に正解 | ベクトル上位10が全件同距離 |")
    print("| --- | --- | --- | --- | --- | --- | --- | --- |")
    for s in SETS:
        cols = []
        for v in VERSIONS:
            rs = [r for r in data[v]["per_query"] if r["set"] == s]
            cols.append(
                (
                    len(rs),
                    median(r["n_fts"] for r in rs),
                    sum(r["n_fts"] == 1 for r in rs),
                    sum(r["fts_scores_tied"] for r in rs),
                    sum(r["fts_rank"] == 1 for r in rs),
                    sum(in_vec10(r) for r in rs),
                    sum(r["vec_top10_tied"] for r in rs),
                )
            )
        assert cols[0] == cols[1], f"{corpus}/{s}: 版でクエリの性質が違う {cols}"
        n, med, one, tied, f1, v10, vt = cols[0]
        pct = lambda c: f"{c / n * 100:.1f}%"
        print(f"| {s} | {n} | {med:.0f} | {pct(one)} | {pct(tied)} | {pct(f1)} | {pct(v10)} | {pct(vt)} |")

    print("\n## ハイブリッド検索の精度（limit=10）\n")
    print("| 集合 | リランカー | 0.41.0 Hit@1 | 0.42.1 Hit@1 | 0.41.0 Recall@10 | 0.42.1 Recall@10 | 0.41.0 MRR | 0.42.1 MRR |")
    print("| --- | --- | --- | --- | --- | --- | --- | --- |")
    for s in SETS:
        for c in CONFIGS:
            m = {}
            for v in VERSIONS:
                pq = data[v]["per_query"]
                m[v] = metrics([rank_of(r["top"][c], targets[i]) for i, r in enumerate(pq) if r["set"] == s])
            a, b = m[VERSIONS[0]], m[VERSIONS[1]]
            print(
                f"| {s} | {c} | {a['hit1']:.1f}% | {b['hit1']:.1f}% | {a['r10']:.1f}% | {b['r10']:.1f}% "
                f"| {a['mrr']:.3f} | {b['mrr']:.3f} |"
            )

    print("\n## 版の間で上位 10 件が変わったクエリの割合（順序込み /  集合として）\n")
    print("| 集合 | " + " | ".join(CONFIGS) + " |")
    print("| --- | " + " | ".join("---" for _ in CONFIGS) + " |")
    for s in SETS:
        cells = []
        for c in CONFIGS:
            pairs = [
                (ra["top"][c], rb["top"][c])
                for ra, rb in zip(data[VERSIONS[0]]["per_query"], data[VERSIONS[1]]["per_query"])
                if ra["set"] == s
            ]
            n = len(pairs)
            cells.append(
                f"{sum(a != b for a, b in pairs) / n * 100:.1f}% / {sum(set(a) != set(b) for a, b in pairs) / n * 100:.1f}%"
            )
        print(f"| {s} | " + " | ".join(cells) + " |")

    print("\n## ident（FTS 1 件ヒット）の内訳: 正解がベクトル上位 10 件に入るか × ベクトル上位 10 件が同距離か\n")
    print("| ベクトル上位10に正解 | ベクトル上位10が全件同距離 | 件数 | リランカー | 0.41.0 Hit@1 | 0.42.1 Hit@1 | 0.41.0 Recall@10 | 0.42.1 Recall@10 |")
    print("| --- | --- | --- | --- | --- | --- | --- | --- |")
    pq0 = data[VERSIONS[0]]["per_query"]
    for inside in (True, False):
        for vt in (False, True):
            idx = [
                i
                for i, r in enumerate(pq0)
                if r["set"] == "ident" and r["n_fts"] == 1 and in_vec10(r) == inside and r["vec_top10_tied"] == vt
            ]
            if not idx:
                continue
            for c in ("lc0.7-score", "lc0.7-rank", "rrf"):
                m = {
                    v: metrics([rank_of(data[v]["per_query"][i]["top"][c], targets[i]) for i in idx])
                    for v in VERSIONS
                }
                a, b = m[VERSIONS[0]], m[VERSIONS[1]]
                print(
                    f"| {'入る' if inside else '入らない'} | {'はい' if vt else 'いいえ'} | {len(idx)} | {c} "
                    f"| {a['hit1']:.1f}% | {b['hit1']:.1f}% | {a['r10']:.1f}% | {b['r10']:.1f}% |"
                )

    print("\n## レイテンシ（lc0.7-score、1 クエリずつ 200 件 × 5 周。周ごとの値の中央値 [最小〜最大]）\n")
    print("| 版 | 実行 | 集合 | p50 (ms) | p95 (ms) |")
    print("| --- | --- | --- | --- | --- |")
    for v in VERSIONS:
        for suffix, run in (("", "1 回目"), (".run2", "2 回目")):
            p = RES / f"{corpus}-{v}{suffix}.json"
            if not exists(p):
                continue
            d = read_json(p)
            for s in ("ident", "sent"):
                p50 = [r["p50_ms"] for r in d["latency"][s]]
                p95 = [r["p95_ms"] for r in d["latency"][s]]
                print(
                    f"| {v} | {run} | {s} | {median(p50):.1f} [{min(p50):.1f}〜{max(p50):.1f}] "
                    f"| {median(p95):.1f} [{min(p95):.1f}〜{max(p95):.1f}] |"
                )


def main() -> None:
    print("# 0010 集計")
    print("\n実行順: stdlib は 0.41.0 → 0.42.1（1 回目）、0.42.1 → 0.41.0（2 回目）。full は 0.42.1 → 0.41.0。")
    for corpus, label in CORPORA.items():
        corpus_section(corpus, label)


if __name__ == "__main__":
    main()
