# /// script
# requires-python = ">=3.12"
# dependencies = ["numpy>=2.0", "scikit-learn>=1.5"]
# ///
"""コーパス・クエリ・ベクトルを作り data/ に保存する（LanceDB は使わない）。

- コーパス: 指定ディレクトリ以下の .py から、モジュール・クラス・関数の docstring を ast で抜き出す。
  1 文書 = "<モジュール>.<修飾名>\\n<docstring>"（2,000 文字で切る）。
- ベクトル: TF-IDF（英数字トークン、min_df=1、sublinear_tf）→ TruncatedSVD(128) → L2 正規化。
  HF Hub に届かない環境のため、学習済み埋め込みモデルの代わりにこれを使う。
- クエリは 3 種類（乱数シード固定）。
  - ident:  文書頻度 1 の識別子トークン 1 語だけ（FTS が 1 件しか当たらない想定）
  - ident2: 文書頻度 2 の識別子トークン 1 語だけ（FTS が 2 件当たる想定。正解は 2 件のどちらか）
  - sent:   docstring の最初の文（5〜30 語）。正解はその文書

    # 主: 標準ライブラリだけ（dist-packages / site-packages を除く。誰の Python 3.13 でも同じになる）
    uv run make_corpus.py --root /usr/local/lib/python3.13 --data data/stdlib
    # 副: dist-packages（実行環境に入っているサードパーティ）も含める。自動生成コードの重複 docstring が多い
    uv run make_corpus.py --root /usr/local/lib/python3.13 --data data/full --include-dist
"""

import argparse
import ast
import hashlib
import json
import pathlib
import random
import re
from collections import Counter, defaultdict

import numpy as np
from sklearn.decomposition import TruncatedSVD
from sklearn.feature_extraction.text import TfidfVectorizer

HERE = pathlib.Path(__file__).parent
DATA = HERE / "data"
TOKEN_RE = re.compile(r"[a-z0-9]+")
SEED = 42
DIM = 128
N_IDENT = 500
N_IDENT2 = 300
N_SENT = 500


def iter_docs(root: pathlib.Path, include_dist: bool):
    skip = ("site-packages", "test", "tests", "idlelib", "lib2to3", "__pycache__")
    if not include_dist:
        skip += ("dist-packages",)
    for path in sorted(root.rglob("*.py")):
        rel = path.relative_to(root)
        if any(part in skip for part in rel.parts):
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except (SyntaxError, ValueError):
            continue
        module = ".".join(rel.with_suffix("").parts)

        def walk(node, prefix):
            for child in ast.iter_child_nodes(node):
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    name = f"{prefix}.{child.name}" if prefix else child.name
                    doc = ast.get_docstring(child)
                    if doc:
                        yield name, doc
                    yield from walk(child, name)

        doc = ast.get_docstring(tree)
        if doc:
            yield module, doc
        for name, d in walk(tree, ""):
            yield f"{module}.{name}", d


def first_sentence(doc: str) -> str | None:
    para = doc.strip().split("\n\n")[0].replace("\n", " ")
    sent = re.split(r"(?<=[.!?])\s", para)[0].strip()
    n = len(sent.split())
    return sent if 5 <= n <= 30 else None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default="/usr/local/lib/python3.13")
    ap.add_argument("--data", default="data/stdlib")
    ap.add_argument("--include-dist", action="store_true")
    args = ap.parse_args()
    DATA = HERE / args.data
    DATA.mkdir(parents=True, exist_ok=True)

    seen = set()
    texts, names, docstrings = [], [], []
    for name, doc in iter_docs(pathlib.Path(args.root), args.include_dist):
        if len(doc) < 40:
            continue
        text = f"{name}\n{doc}"[:2000]
        if text in seen:
            continue
        seen.add(text)
        texts.append(text)
        names.append(name)
        docstrings.append(doc)
    print(f"文書数: {len(texts)}")

    # 文書頻度（LanceDB の simple トークナイザに近い: 小文字化して英数字以外で区切る）
    df = Counter()
    token_docs = defaultdict(list)
    for i, t in enumerate(texts):
        for tok in set(TOKEN_RE.findall(t.lower())):
            df[tok] += 1
            if df[tok] <= 2:
                token_docs[tok].append(i)

    def is_ident(tok: str) -> bool:
        return 6 <= len(tok) <= 30 and not tok.isdigit() and any(c.isalpha() for c in tok)

    rnd = random.Random(SEED)
    # 識別子らしさを優先: 文書の修飾名に含まれるトークン
    name_tokens = [set(TOKEN_RE.findall(n.lower())) for n in names]
    ident_cands = sorted(
        tok for tok, c in df.items() if c == 1 and is_ident(tok) and tok in name_tokens[token_docs[tok][0]]
    )
    ident2_cands = sorted(tok for tok, c in df.items() if c == 2 and is_ident(tok))
    print(f"識別子候補: df=1 {len(ident_cands)} 語 / df=2 {len(ident2_cands)} 語")

    queries = []
    for tok in rnd.sample(ident_cands, min(N_IDENT, len(ident_cands))):
        queries.append({"set": "ident", "text": tok, "targets": token_docs[tok][:1]})
    for tok in rnd.sample(ident2_cands, min(N_IDENT2, len(ident2_cands))):
        queries.append({"set": "ident2", "text": tok, "targets": token_docs[tok][:2]})
    sent_pool = [(i, s) for i, d in enumerate(docstrings) if (s := first_sentence(d))]
    for i, s in rnd.sample(sent_pool, min(N_SENT, len(sent_pool))):
        queries.append({"set": "sent", "text": s, "targets": [i]})

    vec = TfidfVectorizer(token_pattern=r"[A-Za-z0-9]+", lowercase=True, sublinear_tf=True, min_df=1)
    x = vec.fit_transform(texts)
    svd = TruncatedSVD(n_components=DIM, random_state=SEED)
    doc_vec = svd.fit_transform(x).astype(np.float32)
    q_vec = svd.transform(vec.transform([q["text"] for q in queries])).astype(np.float32)

    def l2norm(m):
        n = np.linalg.norm(m, axis=1, keepdims=True)
        return m / np.maximum(n, 1e-12)

    doc_vec, q_vec = l2norm(doc_vec), l2norm(q_vec)
    np.save(DATA / "doc_vec.npy", doc_vec)
    np.save(DATA / "query_vec.npy", q_vec)
    (DATA / "docs.json").write_text(json.dumps(texts, ensure_ascii=False))
    (DATA / "queries.json").write_text(json.dumps(queries, ensure_ascii=False))

    meta = {
        "root": args.root,
        "include_dist": args.include_dist,
        "n_docs": len(texts),
        "n_queries": {s: sum(q["set"] == s for q in queries) for s in ("ident", "ident2", "sent")},
        "dim": DIM,
        "vocab": len(vec.vocabulary_),
        "svd_explained_variance": float(svd.explained_variance_ratio_.sum()),
        "doc_vec_sha256": hashlib.sha256(doc_vec.tobytes()).hexdigest()[:16],
        "queries_sha256": hashlib.sha256(json.dumps(queries).encode()).hexdigest()[:16],
    }
    (DATA / "meta.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False))
    print(json.dumps(meta, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
