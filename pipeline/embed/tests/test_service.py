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


def test_model_calls_run_on_the_main_thread():
    """torch crashed on worker threads at the P4000 site: every model call is handed to the main thread."""
    import threading

    from kbe_embed.backends import MainThreadRunner, Models

    seen = []

    class Probe:
        name, dim = "probe", 2

        def embed(self, texts):
            seen.append(threading.current_thread() is threading.main_thread())
            if texts == ["boom"]:
                raise ValueError("bad input")
            return [[1.0, 0.0] for _ in texts]

    models = Models(Probe(), None)
    runner = MainThreadRunner()
    runner.adopt(models)
    out = {}

    def request():
        out["ok"] = models.embedder.embed(["a", "b"])
        try:
            models.embedder.embed(["boom"])
        except ValueError as exc:
            out["error"] = str(exc)

    worker = threading.Thread(target=request)
    worker.start()
    runner.run_while(worker.is_alive)
    assert out == {"ok": [[1.0, 0.0], [1.0, 0.0]], "error": "bad input"} and seen == [True, True]


def test_serve_answers_requests(tmp_path):
    """The real entry point: HTTP on a thread, the models on the main thread."""
    import socket
    import subprocess
    import sys
    import time

    import httpx

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    cmd = [sys.executable, "-m", "kbe_embed", "serve", "--embed-model", "hash", "--rerank-model", "hash", "--port", str(port)]
    proc = subprocess.Popen(cmd, env={**__import__("os").environ, "PYTHONPATH": "src"})
    try:
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False) as c:
            for _ in range(100):
                try:
                    c.get("/health")
                    break
                except httpx.HTTPError:
                    time.sleep(0.1)
            vecs = c.post("/v1/embeddings", json={"input": ["孔 hole", "point"]}).json()["data"]
            assert len(vecs) == 2 and len(vecs[0]["embedding"]) == 1024
            res = c.post("/v1/rerank", json={"query": "hole", "documents": ["point", "hole"]}).json()["results"]
            assert res[0]["index"] == 1
    finally:
        proc.terminate()
        proc.wait(10)
