from fastapi.testclient import TestClient

from kbe_embed.app import create_app
from kbe_embed.backends import load


def client():
    return TestClient(create_app(load("hash", "hash")))


def test_embeddings_openai_shape():
    with client() as c:
        r = c.post("/v1/embeddings", json={"model": "x", "input": ["创建坐标点 AddNewPointCoord", "Part.Update"]}).json()
        assert [d["index"] for d in r["data"]] == [0, 1]
        assert len(r["data"][0]["embedding"]) == 1024
        single = c.post("/v1/embeddings", json={"input": "one"}).json()
        assert len(single["data"]) == 1
        assert c.get("/health").json()["embedding"]["dim"] == 1024
        assert c.post("/v1/embeddings", json={"input": ["a"] * 300}).status_code == 413


def test_rerank_both_paths():
    with client() as c:
        body = {
            "query": "AddNewPointCoord",
            "documents": ["Part.Update", "HybridShapeFactory.AddNewPointCoord(iX, iY, iZ)"],
            "top_n": 1,
        }
        for path in ("/v1/rerank", "/rerank"):
            r = c.post(path, json=body).json()
            assert r["results"] == [{"index": 1, "relevance_score": r["results"][0]["relevance_score"]}]
        assert c.post("/rerank", json={"query": "x", "documents": []}).json()["results"] == []


def test_missing_models():
    with TestClient(create_app(load(None, None))) as c:
        assert c.post("/v1/embeddings", json={"input": "x"}).status_code == 404
        assert c.post("/rerank", json={"query": "x", "documents": ["a"]}).status_code == 404


def test_sparse_endpoint():
    with TestClient(create_app(load("hash", None, sparse=True))) as c:
        r = c.post("/v1/sparse", json={"input": ["AddNewPointCoord 坐标点", "Part.Update"]}).json()
        assert [d["index"] for d in r["data"]] == [0, 1]
        assert r["data"][0]["weights"]["addnewpointcoord"] > 0
        assert c.get("/health").json()["sparse"]["model"] == "hash-sparse"
    with client() as c:  # not started with --sparse
        assert c.post("/v1/sparse", json={"input": ["x"]}).status_code == 404
