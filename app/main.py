"""Loopback demo API. Lazily open a single isolated cohort during lifespan."""

from contextlib import ExitStack, asynccontextmanager
from threading import Lock
from typing import Literal
from uuid import uuid4

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from pymongo.errors import PyMongoError
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api import routes
from app.api.contracts import Error
from app.api.runtime import runtime
from app.core.config import Settings
from app.core.logging import configure_logging
from app.graph.service import WorkflowError


class Health(BaseModel):
    status: Literal["ok"]
    service: str


def create_app(settings=None, opener=runtime):
    settings = settings or Settings()
    configure_logging(settings.log_level)

    @asynccontextmanager
    async def lifespan(api):
        stack = ExitStack()
        lock = Lock()
        instance = None

        def get_runtime():
            nonlocal instance
            with lock:
                if instance is None:
                    try:
                        instance = stack.enter_context(opener(settings))
                    except Exception:
                        raise HTTPException(503, "runtime_unavailable") from None
                return instance

        api.state.get_runtime = get_runtime
        try:
            yield
        finally:
            await run_in_threadpool(stack.close)

    api = FastAPI(
        title=settings.app_name,
        lifespan=lifespan,
        version="1.0",
        description="Fictional repair visits. Scripts run until a pause or completion.",
    )
    api.state.settings = settings

    def error(request, status, category):
        return JSONResponse(
            status_code=status,
            content=dict(error=category, request_id=request.state.request_id),
        )

    @api.middleware("http")
    async def correlate(request: Request, call_next):
        request.state.request_id = str(uuid4())
        try:
            response = await call_next(request)
        except (PyMongoError, SQLAlchemyError):
            response = error(request, 503, "storage_unavailable")
        except Exception:
            response = error(request, 500, "internal_failure")
        response.headers["X-Request-ID"] = request.state.request_id
        return response

    @api.exception_handler(RequestValidationError)
    async def validation(request, exc):
        return error(request, 422, "invalid_request")

    @api.exception_handler(StarletteHTTPException)
    async def http(request, exc):
        return error(request, exc.status_code, exc.detail)

    @api.exception_handler(WorkflowError)
    async def business(request, exc):
        category = str(exc)
        status = {
            "unknown_thread": 404,
            "unknown_batch": 404,
            "storage_or_execution_failure": 503,
            "execution_limit": 503,
            "invalid_reply": 400,
            "invalid_resolution": 400,
        }.get(category, 409)
        return error(request, status, category)

    @api.get("/health", tags=["Service"])
    def health() -> Health:
        return Health(status="ok", service=settings.app_name)

    api.get(
        "/ready",
        tags=["Service"],
        responses={503: {"description": "Critical dependency unavailable"}},
    )(routes.readiness)
    errors = {
        code: {"model": Error, "description": reason}
        for code, reason in [
            (400, "Invalid request"),
            (401, "Operator required"),
            (404, "Missing resource"),
            (409, "State conflict"),
            (422, "Validation failed"),
            (503, "Dependency unavailable"),
            (500, "Internal failure"),
        ]
    }
    api.include_router(routes.flow, responses=errors)
    api.include_router(routes.catalog, responses=errors)
    api.include_router(routes.ops, responses=errors, dependencies=[Depends(routes.operator)])
    return api


app = create_app()
