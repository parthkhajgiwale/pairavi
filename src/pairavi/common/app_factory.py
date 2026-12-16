"""One factory for every service, so health, logging and request ids behave the same."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import JSONResponse

from pairavi import __version__
from pairavi.common.config import get_settings
from pairavi.common.db import check_database, make_engine, make_sessionmaker
from pairavi.common.logging import configure_logging
from pairavi.common.middleware import RequestIdMiddleware


def create_app(service_name: str) -> FastAPI:
    settings = get_settings()
    configure_logging(service_name, settings.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = make_engine(settings.database_url) if settings.database_url else None
        if engine is not None:
            app.state.sessionmaker = make_sessionmaker(engine)
        yield
        if engine is not None:
            await engine.dispose()

    app = FastAPI(
        lifespan=lifespan,
        title=f"Pairavi {service_name}",
        version=__version__,
        docs_url=None if settings.is_production else "/docs",
        redoc_url=None,
        openapi_url=None if settings.is_production else "/openapi.json",
    )
    app.add_middleware(RequestIdMiddleware)

    @app.get("/healthz", tags=["ops"])
    async def healthz() -> dict[str, str]:
        """Liveness: the process is up. Never touches dependencies."""
        return {"status": "ok", "service": service_name, "version": __version__}

    @app.get("/readyz", tags=["ops"], response_model=None)
    async def readyz() -> JSONResponse | dict[str, str]:
        """Readiness: dependencies reachable. Used by Kubernetes to route traffic."""
        if settings.database_url and not await check_database(settings.database_url):
            return JSONResponse({"status": "unavailable", "failed": "database"}, status_code=503)
        return {"status": "ready", "service": service_name}

    return app
