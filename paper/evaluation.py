from evaluation.cli import main
from evaluation.grounding import EMBEDDER, RERANKER

__all__ = ["EMBEDDER", "RERANKER", "main"]

if __name__ == "__main__":
    main()
