# /// script
# requires-python = ">=3.12"
# dependencies = ["numpy>=2.0", "lancedb"]
# ///
"""コミット済みの結果の同点フラグ（初版の bench.py は小数点以下 6 桁に丸めて判定していた）が、
丸めない判定と一致するかを確かめる。bench.py が作った data/<コーパス>/db-<版>/ をそのまま使う。

    for v in 0.41.0 0.42.1; do
      uv run --no-project --python 3.13 --with lancedb==$v --with numpy python check_ties.py
    done
"""

import gzip
import json
import pathlib
import warnings

import lancedb
import numpy as np

HERE = pathlib.Path(__file__).parent
K = 10


def main() -> None:
    warnings.simplefilter("ignore")
    v = lancedb.__version__
    for corpus in ("stdlib", "full"):
        data = HERE / "data" / corpus
        queries = json.loads((data / "queries.json").read_text())
        q_vec = np.load(data / "query_vec.npy")
        stored = json.loads(gzip.decompress((HERE / "results" / f"{corpus}-{v}.json.gz").read_bytes()))
        tbl = lancedb.connect(data / f"db-{v}").open_table("docs")
        mism = {"fts_scores_tied": 0, "vec_top10_tied": 0, "vec_top10_n_tied_with_best": 0}
        near = 0  # 丸めると同点だが、丸めなければ同点でない上位 10 件
        for i, q in enumerate(queries):
            fts = tbl.search(q["text"], query_type="fts").limit(50).select(["doc_id"]).to_list()
            vec = tbl.search(q_vec[i], query_type="vector").limit(K).select(["doc_id"]).to_list()
            d = [r["_distance"] for r in vec]
            exact = {
                "fts_scores_tied": len(fts) > 1 and len({r["_score"] for r in fts}) == 1,
                "vec_top10_tied": len(set(d)) == 1,
                "vec_top10_n_tied_with_best": sum(x == d[0] for x in d),
            }
            near += len({round(x, 6) for x in d}) == 1 and len(set(d)) != 1
            for k in mism:
                mism[k] += exact[k] != stored["per_query"][i][k]
        print(f"lancedb {v} {corpus}: {len(queries)} クエリ, 丸め判定との不一致 {mism}, 丸めると同点になる上位10件 {near}")


if __name__ == "__main__":
    main()
