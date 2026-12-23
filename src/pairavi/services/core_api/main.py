from pairavi.common.app_factory import create_app
from pairavi.services.core_api.cases_routes import router as cases_router
from pairavi.services.core_api.office_routes import router as office_router
from pairavi.services.core_api.routes import router

app = create_app("core-api")
app.include_router(router)
app.include_router(office_router)
app.include_router(cases_router)
