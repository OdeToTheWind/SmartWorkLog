"""Smart WorkLog AI — FastAPI application entry point (`uvicorn server:app`).

The code lives in the `worklog/` package (config, database, common, ai, routes_*, files, telegram_bot, reports,
lifecycle). Product extensions register on the same router: advanced.py (plans, work log, Jarvis, autopilot),
billing.py (trials, Razorpay / Stripe) and seed.py (demo workspaces).

This module assembles the app and keeps `server.<name>` working for those extensions, manage.py and the tests:
every public name of the worklog modules is re-exported here, and `server.db = <database>` switches the database
for every module (see worklog/database.py).
"""
import importlib
import os
import sys
import types
from contextlib import asynccontextmanager

from fastapi import FastAPI
from starlette.middleware.cors import CORSMiddleware

from worklog import (config, database, common, ai, routes_auth, routes_people, routes_tasks, routes_updates,
                     files, telegram_bot, reports, lifecycle, policies, attendance)

_MODULES = (config, database, common, ai, routes_auth, routes_people, routes_tasks, routes_updates, files,
            telegram_bot, reports, lifecycle, policies, attendance)
for _m in _MODULES:
    for _k, _v in vars(_m).items():
        if not _k.startswith("__") and not isinstance(_v, types.ModuleType):
            globals().setdefault(_k, _v)


@asynccontextmanager
async def lifespan(_app):
    await lifecycle.startup()
    yield
    lifecycle.shutdown()
    database.client.close()


app = FastAPI(title="Smart WorkLog AI", lifespan=lifespan)

# Extensions register routes on `common.api` and may add middleware to `app`, so load them before mounting.
for _ext in ("advanced", "projects", "leave_policies", "whatsapp", "analytics", "calendar_import", "sso", "customize", "perks", "shifts", "payroll", "reviews", "partners", "account", "billing", "seed"):
    importlib.import_module(_ext)
app.include_router(common.api)

# Auth uses Bearer tokens (not cookies), so credentials are never needed cross-origin.
_cors_origins = [o.strip() for o in os.environ.get("CORS_ORIGINS", "*").split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_credentials=False,
    allow_origins=_cors_origins,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)


class _ServerModule(types.ModuleType):
    def __setattr__(self, name, value):
        if name == "db" and not isinstance(value, database._DBProxy):
            database.use(value)  # one database for every module
            return
        super().__setattr__(name, value)


sys.modules[__name__].__class__ = _ServerModule
