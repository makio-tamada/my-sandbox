# /// script
# requires-python = ">=3.12"
# dependencies = ["numpy>=2.0", "lancedb"]
# ///
"""5 文書で、FTS が 1 件しか当たらないときのハイブリッド検索の結果を版ごとに表示する最小再現。

    for v in 0.41.0 0.42.1; do
      uv run --no-project --python 3.13 --with lancedb==$v --with numpy python repro_minimal.py
    done

"zyxwvu" は文書 2 にしか出てこない。ベクトルは乱数なので、ベクトル検索の上位 3 件に文書 2 は入らない。
"""

import tempfile
import warnings

import lancedb
import numpy as np
from lancedb.rerankers import LinearCombinationReranker, RRFReranker

warnings.simplefilter("ignore")
print(f"lancedb {lancedb.__version__}")
rng = np.random.default_rng(0)
texts = ["alpha beta gamma", "beta delta", "zyxwvu unique token here", "gamma gamma epsilon", "delta alpha"]
db = lancedb.connect(tempfile.mkdtemp())
tbl = db.create_table(
    "t", [{"doc_id": i, "text": t, "vector": rng.random(8).astype("float32")} for i, t in enumerate(texts)]
)
tbl.create_fts_index("text")
print("FTS:", [(r["doc_id"], round(r["_score"], 3)) for r in tbl.search("zyxwvu", query_type="fts").to_list()])
qv = rng.random(8).astype("float32")
for name, rr, norm in [
    ("LinearCombination, normalize=score", LinearCombinationReranker(), "score"),
    ("LinearCombination, normalize=rank ", LinearCombinationReranker(), "rank"),
    ("RRF                              ", RRFReranker(), "score"),
]:
    res = tbl.search(query_type="hybrid").vector(qv).text("zyxwvu").rerank(rr, normalize=norm).limit(3).to_list()
    print(f"{name}: " + ", ".join(f"doc{r['doc_id']}={r['_relevance_score']:.3f}" for r in res))
