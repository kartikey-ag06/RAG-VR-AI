"""Organization-scoped membership administration and explicit document sharing."""
from pathlib import Path
from datetime import datetime, timezone
from hashlib import sha256
import logging
import time
from uuid import UUID, uuid4
from typing import Literal
from fastapi import Request
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field
from core.sdk.context import PolicyDenied
from core.data.tenancy import use_tenant, doc_tenant, active_module
from .member_import import (
    DEFAULT_TTL_HOURS, MAX_CSV_BYTES, MAX_TTL_HOURS, checked_rows, credential_download,
)

_IMPORT_RECEIPT_SECONDS = 900
logger = logging.getLogger(__name__)


class Member(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    products: dict[str, list[str]] = Field(default_factory=dict)
    org_admin: bool = False


class ImportCSV(BaseModel):
    csv: str = Field(max_length=MAX_CSV_BYTES)


class ConfirmImport(ImportCSV):
    batch: UUID


class RenewCredential(BaseModel):
    ttl_hours: int = Field(default=DEFAULT_TTL_HOURS, strict=True, ge=1, le=MAX_TTL_HOURS)


class WorkAssignment(BaseModel):
    title: str = Field(min_length=1, max_length=160)
    product: str
    assignee: str
    due: datetime | None = None
    priority: Literal["low", "normal", "high"] = "normal"


class WorkProgress(BaseModel):
    done: bool


class Sharing(BaseModel):
    owner: str
    shared: list[str] = Field(default_factory=list)


def register_product_access(app, auth, identity, modules, loader, store, tenants, audit):
    def log(req, org, action, target):
        actor = identity.resolve(req)[0]
        audit.record(action, actor.id, target, tenant_id=org)

    @app.get("/product-library", include_in_schema=False)
    def library_screen():
        return FileResponse(Path(__file__).resolve().parents[2] / "static" / "product-library.html")

    @app.get("/api/my-products")
    def my_products(req: Request):
        principal, user = identity.resolve(req)
        if not user:
            raise PolicyDenied("Member sign-in required", 401)
        return [dict(id=k, name=loader.manifests[k].name) for k in user.get("products", {})
                if k in loader.manifests and modules.enabled(k, principal.tenant_id)]


    def manager(req, org):
        p, u = identity.resolve(req)
        if p.has("admin") and tenants.get(org):
            return True
        if u and u.get("role") == "org_admin" and p.tenant_id == org:
            return False
        raise PolicyDenied("Organization administrator required", 403)

    def products(org, items):
        if any(k not in loader.manifests or loader.manifests[k].kind != "pack"
               or not modules.enabled(k, org) for k in items):
            raise PolicyDenied("Select enabled products for this organization", 422)

    def save(req, org, body, uid=None, *, groups=(), ttl_seconds=None):
        platform = manager(req, org)
        if body.org_admin and not platform:
            raise PolicyDenied("Only the platform owner can appoint administrators", 403)
        products(org, body.products)
        for product, scopes in body.products.items():
            if set(scopes) - set(loader.manifests[product].provides_scopes):
                raise PolicyDenied("Role does not belong to this product", 422)
        role = "org_admin" if body.org_admin else "user"
        if uid is None:
            record, token = auth.create_user(body.name, groups, role, tenant_id=org, products=body.products,
                                             ttl_seconds=ttl_seconds)
            try:
                log(req, org, "member.created", record["id"])
            except Exception:
                if ttl_seconds is not None:
                    auth.delete_user(record["id"])
                raise
            return {"member": auth.public(record), "token": token}
        old = member(org, uid, platform)
        old = dict(old, name=body.name, role=role, products=body.products)
        auth.kv.kv_put("user", uid, old)
        auth._cache = (0, [])
        log(req, org, "member.updated", uid)
        return {"member": auth.public(old)}

    def member(org, uid, platform):
        old = auth.kv.kv_get("user", uid)
        if not old or old.get("tenant_id") != org or "products" not in old:
            raise PolicyDenied("Member unavailable", 404)
        if old["role"] == "org_admin" and not platform:
            raise PolicyDenied("Platform administrator required", 403)
        return old

    base = "/api/organizations/{org}/members"

    @app.get(base)
    def members(req: Request, org: str):
        manager(req, org)
        return [auth.public(u) for u in auth.users() if u.get("tenant_id") == org and "products" in u]

    @app.post(base)
    def create(req: Request, org: str, body: Member):
        return save(req, org, body)

    def import_actor(req, org):
        manager(req, org)
        actor, _ = identity.resolve(req)
        credential = req.headers.get("x-vr-token", "").strip()
        if actor.kind != "user" or not credential:
            raise PolicyDenied("Administrator header credential required", 403)
        return actor.id

    def import_rows(org, source):
        enabled = {key for key, manifest in loader.manifests.items()
                   if manifest.kind == "pack" and modules.enabled(key, org)}
        return checked_rows(source, enabled)

    def download(records):
        return Response(credential_download(records), media_type="text/csv",
                        headers={"Cache-Control": "no-store",
                                 "Content-Disposition": 'attachment; filename="member-credentials.csv"',
                                 "X-Content-Type-Options": "nosniff"})

    def credential_row(row, record, token):
        expiry = datetime.fromtimestamp(record["credential_expires_at"], timezone.utc).isoformat()
        return (row, record["name"], record["id"], token, expiry, "created")

    @app.post(base + "/import/preview")
    def preview_import(req: Request, org: str, body: ImportCSV):
        actor = import_actor(req, org)
        rows = import_rows(org, body.csv)
        if any(row["errors"] for row in rows):
            return {"rows": rows, "confirmation": None}
        batch = uuid4()
        with use_tenant(org):
            auth.kv.kv_put("member_import", batch.hex, {
                "actor": actor, "expires": int(time.time()) + _IMPORT_RECEIPT_SECONDS,
                "digest": sha256(body.csv.encode("utf-8")).hexdigest(),
            })
        return {"rows": rows, "confirmation": {"batch": batch}}

    @app.post(base + "/import/confirm")
    def confirm_import(req: Request, org: str, body: ConfirmImport):
        actor = import_actor(req, org)
        with use_tenant(org):
            preview = auth.kv.kv_get("member_import", body.batch.hex)
        if not preview or preview["actor"] != actor or preview["expires"] <= time.time():
            raise PolicyDenied("Preview the current CSV again", 409)
        if preview.get("confirmed_at"):
            raise PolicyDenied("This import was already confirmed. Review the member directory before retrying", 409)
        if preview["digest"] != sha256(body.csv.encode("utf-8")).hexdigest():
            raise PolicyDenied("Preview the current CSV again", 409)
        rows = import_rows(org, body.csv)
        if any(row["errors"] for row in rows):
            raise PolicyDenied("Product access changed. Preview the CSV again", 422)
        with use_tenant(org):
            claimed = auth.kv.kv_compare_put("member_import", body.batch.hex, preview,
                                             dict(preview, confirmed_at=int(time.time())))
        if not claimed:
            raise PolicyDenied("This import was already confirmed. Review the member directory before retrying", 409)
        records = []
        for row in rows:
            try:
                result = save(req, org, Member(name=row["name"], products={key: [] for key in row["products"]}),
                              groups=row["groups"], ttl_seconds=row["ttl_hours"] * 3600)
            except PolicyDenied:
                records.append((row["row"], row["name"], "", "", "", "Product access changed"))
            except Exception:
                # Avoid logging claim contents, credentials, or database errors with bound parameters.
                logger.error("Member import failed for batch %s row %s", body.batch, row["row"])
                records.append((row["row"], row["name"], "", "", "", "Creation failed; review the directory"))
            else:
                records.append(credential_row(row["row"], result["member"], result["token"]))
        return download(records)

    @app.post(base + "/{uid}/renew-credential")
    def renew_credential(req: Request, org: str, uid: str, body: RenewCredential):
        import_actor(req, org)
        record = member(org, uid, False)
        if record["role"] != "user" or record.get("credential_expires_at") is None:
            raise PolicyDenied("Only members with expiring credentials can use renewal", 422)
        result = auth.renew_user_credential(record, body.ttl_hours * 3600)
        if result is None:
            raise PolicyDenied("Membership changed. Reload the member directory", 409)
        updated, token = result
        log(req, org, "member.credential_renewed", uid)
        row = credential_row("", updated, token)
        return download([(*row[:-1], "renewed")])

    @app.put(base + "/{uid}")
    def update(req: Request, org: str, uid: str, body: Member):
        return save(req, org, body, uid)

    @app.delete(base + "/{uid}")
    def remove(req: Request, org: str, uid: str):
        member(org, uid, manager(req, org))
        auth.delete_user(uid)
        log(req, org, "member.removed", uid)
        return {"removed": True}

    def own_work(req):
        principal, user = identity.resolve(req)
        if not user or "products" not in user:
            raise PolicyDenied("Member sign-in required", 401)
        return principal.tenant_id, user

    @app.get("/api/my-work")
    def my_work(req: Request):
        org, user = own_work(req)
        with use_tenant(org):
            return [row for row in auth.kv.kv_list("work_assignment")
                    if row["assignee"] == user["id"] and row["product"] in user["products"]
                    and modules.enabled(row["product"], org)]

    @app.post("/api/organizations/{org}/work")
    def assign_work(req: Request, org: str, body: WorkAssignment):
        platform = manager(req, org)
        products(org, [body.product])
        assignee = member(org, body.assignee, platform)
        title = body.title.strip()
        if not title or body.product not in assignee["products"]:
            raise PolicyDenied("Enter a title and select a member with product access", 422)
        row = {"id": uuid4().hex, "title": title, "product": body.product,
               "assignee": body.assignee, "priority": body.priority, "due": body.due.isoformat() if body.due else None, "done": False}
        with use_tenant(org):
            auth.kv.kv_put("work_assignment", row["id"], row)
        log(req, org, "work.assigned", row["id"])
        return row

    @app.patch("/api/my-work/{uid}")
    def update_work(req: Request, uid: str, body: WorkProgress):
        org, user = own_work(req)
        with use_tenant(org):
            row = auth.kv.kv_get("work_assignment", uid)
            if (not row or row["assignee"] != user["id"] or row["product"] not in user["products"]
                    or not modules.enabled(row["product"], org)):
                raise PolicyDenied("Assignment unavailable", 404)
            updated = dict(row, done=body.done)
            if not auth.kv.kv_compare_put("work_assignment", uid, row, updated):
                raise PolicyDenied("Assignment changed. Refresh and try again.", 409)
        return updated

    @app.get("/api/organizations/{org}/documents")
    def documents(req: Request, org: str):
        manager(req, org)
        with use_tenant(org):
            return [{"uid": d["uid"], "name": d["name"],
                     "sharing": auth.kv.kv_get("document_access", d["uid"])}
                    for d in store.list() if doc_tenant(d) == org]

    @app.put("/api/organizations/{org}/documents/{uid}/sharing")
    def share(req: Request, org: str, uid: str, body: Sharing):
        manager(req, org)
        with use_tenant(org):
            if not any(d.get("uid") == uid and doc_tenant(d) == org for d in store.list()):
                raise PolicyDenied("Document unavailable", 404)
            products(org, [body.owner, *body.shared])
            value = dict(id=uid, owner=body.owner, shared=sorted(set(body.shared)-{body.owner}))
            auth.kv.kv_put("document_access", uid, value)
            log(req, org, "document.sharing.updated", uid)
            return value

    @app.get("/api/products/{product}/documents")
    def library(req: Request, product: str):
        principal, user = identity.resolve(req)
        if product not in (user or {}).get("products", {}) or not modules.enabled(product, principal.tenant_id):
            raise PolicyDenied("Product membership required", 403)
        token = active_module.set(product)
        try:
            return [{key: d.get(key) for key in ("uid","title","name","pages")} for d in store.list() if auth.can_see_doc(d, user) and
                    auth.kv.kv_get("document_access", d["uid"])]
        finally:
            active_module.reset(token)

    @app.get("/api/organizations/{org}/product-roles")
    def roles(req: Request, org: str):
        manager(req, org)
        return {k: m.provides_scopes for k,m in loader.manifests.items()
                if m.kind == "pack" and modules.enabled(k, org)}

    @app.get("/api/products/{product}/documents/{uid}/pages/{page}")
    def read_page(req: Request, product: str, uid: str, page: int):
        document = next((d for d in library(req, product) if d["uid"] == uid), None)
        if document is None or not 1 <= page <= document.get("pages", 0):
            raise PolicyDenied("Page unavailable", 404)
        return {"uid": uid, "page": page, "text": store.page_text(uid, page)}
