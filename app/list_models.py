"""List the model IDs your xAI key can use:   python -m app.list_models"""
from .models import xai_models

if __name__ == "__main__":
    print("\n".join(xai_models()))
