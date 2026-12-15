# Pairavi

Voice-first practice platform for lawyers' chambers (BRD v2.0).

    python -m venv .venv
    .\.venv\Scripts\Activate.ps1
    pip install -e ".[dev]"
    pytest -q
    uvicorn pairavi.services.core_api.main:app --reload
