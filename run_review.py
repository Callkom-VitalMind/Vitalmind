"""Preserved review runner using the isolated VitalMind Ollama instance."""
import os
from pathlib import Path
from ai_v1 import review_window

_original_request_for = review_window.request_for
def request_for(*args, **kwargs):
    request = _original_request_for(*args, **kwargs)
    gpu = os.environ.get("VITALMIND_NUM_GPU", "8")
    if gpu is not None:
        layers = int(gpu)
        if not 0 <= layers <= 100:
            raise ValueError("VITALMIND_NUM_GPU must be 0..100")
        request["options"]["num_gpu"] = layers
    return request

if __name__ == "__main__":
    os.chdir(Path(__file__).resolve().parent)
    review_window.BASE_URL = "http://127.0.0.1:11435"
    review_window.DEFAULT_MODEL = "vitalmind-medgemma:latest"
    review_window.request_for = request_for
    raise SystemExit(review_window.main())
