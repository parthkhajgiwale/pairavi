from pairavi.common.app_factory import create_app
from pairavi.services.core_api.routes import router

app = create_app("core-api")
app.include_router(router)
