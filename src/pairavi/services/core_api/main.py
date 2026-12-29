from pairavi.common.app_factory import create_app
from pairavi.services.core_api.cases_routes import router as cases_router
from pairavi.services.core_api.diary_routes import router as diary_router
from pairavi.services.core_api.ecourts_routes import router as ecourts_router
from pairavi.services.core_api.fees_routes import router as fees_router
from pairavi.services.core_api.office_routes import router as office_router
from pairavi.services.core_api.routes import router

app = create_app("core-api")
app.include_router(router)
app.include_router(office_router)
app.include_router(ecourts_router)  # before cases_router: fixed paths win over /cases/{case_id}
app.include_router(cases_router)
app.include_router(diary_router)
app.include_router(fees_router)
