"""Optional live Hugging Face integration tests (skipped unless CODEPILOT_LIVE=1 and HF_TOKEN is set)."""
from __future__ import annotations

import os

import pytest

from codepilot.providers.huggingface import HuggingFaceProvider

pytestmark = pytest.mark.live


@pytest.mark.skipif(
    os.environ.get("CODEPILOT_LIVE") != "1" or not os.environ.get("HF_TOKEN"),
    reason="Set CODEPILOT_LIVE=1 and HF_TOKEN to run live Hugging Face checks.",
)
def test_live_hf_whoami_and_list_models():
    token = os.environ["HF_TOKEN"]
    model = os.environ.get("HF_MODEL", "Qwen/Qwen2.5-Coder-32B-Instruct")
    provider = HuggingFaceProvider(token=token, model=model)
    ok, msg = provider.check_connection()
    assert ok, msg
    models = provider.list_models(limit=5)
    assert len(models) > 0
