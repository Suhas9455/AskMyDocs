"""Show what retrieval returns for a question, with scores. Use it to tune MIN_SCORE.

    python -m app.debug "How do I reset my password?"
Run it for questions that SHOULD be answerable and ones that should NOT, then pick a MIN_SCORE that
sits between the two groups.
"""
import sys

from . import config
from .models import get_embeddings, preflight
from .store import get_client, get_store


def main() -> None:
    q = " ".join(sys.argv[1:]) or input("Question: ")
    preflight()
    store = get_store(get_client(), get_embeddings())
    print(f"MIN_SCORE={config.MIN_SCORE}  TOP_K={config.TOP_K}\n")
    for d, s in store.similarity_search_with_score(q, k=config.TOP_K):
        flag = "KEEP" if s >= config.MIN_SCORE else "drop"
        preview = d.page_content[:110].replace("\n", " ")
        print(f"{s:.3f} [{flag}] {d.metadata['source']} p.{d.metadata['page']}: {preview}...")


if __name__ == "__main__":
    main()
