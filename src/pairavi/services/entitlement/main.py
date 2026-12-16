from pairavi.common.app_factory import create_app
from pairavi.services.entitlement.routes import router

app = create_app("entitlement")
app.include_router(router)
