"""Resolve HTTP tenant and product access before routing."""
from starlette.requests import Request
from starlette.responses import JSONResponse

from core.identity.keys import PACK_SCOPES
from core.sdk.context import PolicyDenied
from core.data.tenancy import reset_tenant, set_tenant, service_products


class TenantContext:
    def __init__(self, app, identity):
        self.app, self.identity = app, identity

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        try:
            principal, user = self.identity.resolve_http(Request(scope))
            tenant = principal.tenant_id
            scope["resolved_tenant"] = tenant
            scope["product_memberships"] = (user or {}).get("products")
        except PolicyDenied as error:
            return await JSONResponse({"error": error.reason}, status_code=error.status)(scope, receive, send)
        products = frozenset()
        if principal.kind == "service" and not principal.has("admin"):
            products = frozenset(scope_name.partition(":")[0] for scope_name in principal.scopes
                                 if scope_name in PACK_SCOPES)
            if products:
                scope["product_memberships"] = products
        service_token = service_products.set(products)
        token = set_tenant(tenant)
        try:
            await self.app(scope, receive, send)
        finally:
            service_products.reset(service_token)
            reset_tenant(token)
