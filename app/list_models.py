# """List the model IDs your xAI key can use:   python -m app.list_models"""
# from .models import xai_models

# if __name__ == "__main__":
#     print("\n".join(xai_models()))



"""List the model IDs your API key can use.

    python -m app.list_models          # provider from LLM_PROVIDER in .env
    python -m app.list_models groq     # or: xai
"""
import sys

from . import config
from .models import groq_models, xai_models

LISTERS = {"xai": xai_models, "groq": groq_models}

if __name__ == "__main__":
    provider = (sys.argv[1] if len(sys.argv) > 1 else config.LLM_PROVIDER).lower()
    if provider not in LISTERS:
        raise SystemExit(f"Supported providers: {', '.join(LISTERS)} (got '{provider}')")
    print("\n".join(LISTERS[provider]()))