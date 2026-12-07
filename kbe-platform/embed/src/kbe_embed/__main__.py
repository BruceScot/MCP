"""kbe-embed serve --embed-model <path|hub id> --rerank-model <path|hub id> [--device cuda] [--port 8002]"""

from __future__ import annotations

import argparse
import logging


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="kbe-embed", description="Embedding + rerank service for the KBE platform")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve")
    s.add_argument("--embed-model", default="BAAI/bge-m3", help="local folder or hub id; 'hash' = stub; '' = none")
    s.add_argument("--rerank-model", default="BAAI/bge-reranker-v2-m3", help="local folder or hub id; 'hash' = stub; '' = none")
    s.add_argument("--device", default="auto", help="auto | cuda | cuda:0 | cpu")
    s.add_argument("--no-fp16", action="store_true", help="full precision on GPU (more memory)")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8002)
    s.add_argument("--sparse", action="store_true", help="also serve BGE-M3 sparse weights at /v1/sparse (FlagEmbedding)")
    c = sub.add_parser("check", help="print CUDA / library status")
    c.set_defaults()
    args = ap.parse_args(argv)
    logging.basicConfig(level="INFO", format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if args.cmd == "check":
        try:
            import torch

            print(f"torch {torch.__version__}, CUDA available: {torch.cuda.is_available()}")
            if torch.cuda.is_available():
                for i in range(torch.cuda.device_count()):
                    p = torch.cuda.get_device_properties(i)
                    cap = f"sm_{p.major}{p.minor}"
                    built = cap in torch.cuda.get_arch_list()
                    fp16 = "yes" if p.major >= 7 else "no (FP32)"
                    print(f"  cuda:{i} {p.name} {p.total_memory / 2**30:.1f} GB, {cap}, FP16: {fp16}")
                    try:
                        torch.ones(8, device=f"cuda:{i}").sum().item()  # a kernel really runs on this GPU
                        print("    GPU test: OK")
                    except Exception as exc:  # noqa: BLE001 - shown to the person installing
                        print(f"    GPU test FAILED: {exc}")
                        if not built:
                            print(f"    this torch build has no {cap} kernels: install one that has (docs/RAG.md 4.1)")
        except ImportError:
            print("torch not installed (see docs/RAG.md)")
        try:
            import sentence_transformers

            print(f"sentence-transformers {sentence_transformers.__version__}")
        except ImportError:
            print("sentence-transformers not installed: pip install -e .[models]")
        try:
            import FlagEmbedding  # noqa: F401

            print("FlagEmbedding installed (--sparse available)")
        except ImportError:
            print("FlagEmbedding not installed: --sparse needs pip install -e .[sparse]")
        return
    import faulthandler
    import sys

    import uvicorn

    from .app import create_app
    from .backends import load

    # A crash inside torch / CUDA kills the process without a Python traceback: write one to the log instead
    faulthandler.enable(file=sys.stderr, all_threads=True)
    log_versions()

    models = load(args.embed_model or None, args.rerank_model or None, args.device, fp16=not args.no_fp16, sparse=args.sparse)
    uvicorn.run(create_app(models), host=args.host, port=args.port, log_level="warning")


def log_versions() -> None:
    """What the service runs on: the first thing to compare when it crashes on one machine and not on another."""
    import platform

    log = logging.getLogger("kbe_embed")
    parts = [f"Python {platform.python_version()}"]
    for mod in ("torch", "transformers", "sentence_transformers"):
        try:
            parts.append(f"{mod} {__import__(mod).__version__}")
        except ImportError:
            pass
    try:
        import torch

        if torch.cuda.is_available():
            p = torch.cuda.get_device_properties(0)
            parts.append(f"CUDA {torch.version.cuda}, {p.name} sm_{p.major}{p.minor} {p.total_memory / 2**30:.1f} GB")
            parts.append(f"built for {' '.join(torch.cuda.get_arch_list())}")
    except ImportError:
        pass
    log.info("kbe-embed on %s", ", ".join(parts))


if __name__ == "__main__":
    main()
