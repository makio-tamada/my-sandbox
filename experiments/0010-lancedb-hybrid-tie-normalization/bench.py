# /// script
# requires-python = ">=3.12"
# dependencies = ["numpy>=2.0", "lancedb"]
# ///
"""LanceDB の 1 バージョンでハイブリッド検索を計測し、JSON に書く。

バージョンは実行時に入っている lancedb で決まる。版ごとに次の形で呼ぶ。

    uv run --no-project --python 3.13 --with lancedb==0.42.1 --with numpy python bench.py \
        --out results/lancedb-0.42.1.json

計測の約束:
- 表は版ごとに data/db-<版>/ に作り直す（ディスク形式の違いを持ち込まない）
- ベクトル索引は作らない（総当たり）。ANN の近似誤差を比較に混ぜないため
- FTS 索引は create_fts_index("text") の既定（native、simple トークナイザ）
- ハイブリッド検索は limit=10。クエリのベクトルは make_corpus.py で作ったものを .vector() で渡す
- リランカー 4 通り: LinearCombination(weight=0.7) × normalize score/rank、
  LinearCombination(weight=0.5) × score、RRF（既定の k=60）
- レイテンシは LinearCombination(0.7, score) で、各クエリ集合の先頭 200 件を 1 件ずつ投げる。
  ウォームアップ 1 周の後 5 周し、周ごとの p50 / p95 を記録する
"""

import argparse
import json
import pathlib
import platform
import shutil
import time
import warnings

import lancedb
import numpy as np
from lancedb.rerankers import LinearCombinationReranker, RRFReranker

HERE = pathlib.Path(__file__).parent
DATA = HERE / "data"
K = 10
LAT_N = 200
LAT_ROUNDS = 5

CONFIGS = {
    "lc0.7-score": (lambda: LinearCombinationReranker(weight=0.7), "score"),
    "lc0.7-rank": (lambda: LinearCombinationReranker(weight=0.7), "rank"),
    "lc0.5-score": (lambda: LinearCombinationReranker(weight=0.5), "score"),
    "rrf": (lambda: RRFReranker(), "score"),
}


def hybrid(tbl, qv, text, cfg):
    make, norm = CONFIGS[cfg]
    rows = (
        tbl.search(query_type="hybrid")
        .vector(qv)
        .text(text)
        .rerank(make(), normalize=norm)
        .limit(K)
        .select(["doc_id"])
        .to_list()
    )
    return [r["doc_id"] for r in rows]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="data/stdlib")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    warnings.simplefilter("ignore")
    DATA = HERE / args.data

    version = lancedb.__version__
    docs = json.loads((DATA / "docs.json").read_text())
    doc_vec = np.load(DATA / "doc_vec.npy")
    queries = json.loads((DATA / "queries.json").read_text())
    q_vec = np.load(DATA / "query_vec.npy")

    db_dir = DATA / f"db-{version}"
    shutil.rmtree(db_dir, ignore_errors=True)
    db = lancedb.connect(db_dir)
    t0 = time.perf_counter()
    rows = [{"doc_id": i, "text": t, "vector": v} for i, (t, v) in enumerate(zip(docs, doc_vec))]
    tbl = db.create_table("docs", rows)
    t_insert = time.perf_counter() - t0
    t0 = time.perf_counter()
    tbl.create_fts_index("text")
    t_fts = time.perf_counter() - t0
    print(f"lancedb {version}: insert {t_insert:.1f}s, fts index {t_fts:.1f}s")

    per_query = []
    t0 = time.perf_counter()
    for qi, q in enumerate(queries):
        qv = q_vec[qi]
        fts = tbl.search(q["text"], query_type="fts").limit(50).select(["doc_id"]).to_list()
        fts_ids = [r["doc_id"] for r in fts]
        vec = tbl.search(qv, query_type="vector").limit(100).select(["doc_id"]).to_list()
        vec_ids = [r["doc_id"] for r in vec]
        top10_dist = [r["_distance"] for r in vec[:K]]
        rec = {
            "set": q["set"],
            "n_fts": len(fts_ids),
            # 同点の判定は丸めずに行う（LanceDB の正規化は max - min == 0 で分岐するため）
            "fts_scores_tied": len(fts) > 1 and len({r["_score"] for r in fts}) == 1,
            # ベクトル上位 10 件の距離が全件同じ（正規化の範囲が 0 になる）
            "vec_top10_tied": len(set(top10_dist)) == 1,
            # 上位 10 件のうち 1 位と同じ距離の件数
            "vec_top10_n_tied_with_best": sum(d == top10_dist[0] for d in top10_dist),
            "fts_rank": next((i + 1 for i, d in enumerate(fts_ids) if d in q["targets"]), None),
            "vec_rank": next((i + 1 for i, d in enumerate(vec_ids) if d in q["targets"]), None),
            "top": {},
        }
        for cfg in CONFIGS:
            rec["top"][cfg] = hybrid(tbl, qv, q["text"], cfg)
        per_query.append(rec)
        if (qi + 1) % 200 == 0:
            print(f"  {qi + 1}/{len(queries)} queries, {time.perf_counter() - t0:.0f}s")

    latency = {}
    for qset in ("ident", "sent"):
        idx = [i for i, q in enumerate(queries) if q["set"] == qset][:LAT_N]
        for i in idx[:20]:  # ウォームアップ
            hybrid(tbl, q_vec[i], queries[i]["text"], "lc0.7-score")
        rounds = []
        for _ in range(LAT_ROUNDS):
            ts = []
            for i in idx:
                s = time.perf_counter()
                hybrid(tbl, q_vec[i], queries[i]["text"], "lc0.7-score")
                ts.append((time.perf_counter() - s) * 1000)
            rounds.append({"p50_ms": float(np.percentile(ts, 50)), "p95_ms": float(np.percentile(ts, 95))})
        latency[qset] = rounds
        print(f"  latency {qset}: " + ", ".join(f"{r['p50_ms']:.1f}/{r['p95_ms']:.1f}" for r in rounds))

    out = {
        "data": args.data,
        "lancedb": version,
        "python": platform.python_version(),
        "machine": platform.machine(),
        "n_docs": len(docs),
        "insert_s": t_insert,
        "fts_index_s": t_fts,
        "latency": latency,
        "targets": [q["targets"] for q in queries],
        "per_query": per_query,
    }
    pathlib.Path(args.out).write_text(json.dumps(out))
    print(f"wrote {args.out}")


if __name__ == "__main__":
    main()
