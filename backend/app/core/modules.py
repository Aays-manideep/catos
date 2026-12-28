"""
The module system. Each module is a folder under app/ with a MODULE object in its __init__.py:

    MODULE = Module(name="onboarding", title="Onboarding", requires=(), setup=..., router=..., summary=...)

Which modules run is set in .env:  MODULES=admin,onboarding,catalog
Modules are started in dependency order (a module's `requires` start first).
"""

import importlib
import importlib.util
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

KNOWN = ("onboarding", "catalog", "admin", "dq")
REQUIRED = ("admin",)   # roles and sign-in live here, so it is always on


@dataclass
class Module:
    name: str
    title: str
    requires: tuple = ()
    setup: Optional[Callable[["Context"], None]] = None        # create repositories/services
    router: Optional[Callable[[], Any]] = None                  # -> FastAPI APIRouter (imported lazily)
    on_startup: Optional[Callable[["Context"], None]] = None
    on_shutdown: Optional[Callable[["Context"], None]] = None
    summary: Optional[Callable[["Context"], dict]] = None       # numbers for the header
    description: str = ""


@dataclass
class Context:
    """Everything the running app shares: settings, database, enabled modules and their services."""
    settings: Any
    db: Any
    modules: dict = field(default_factory=dict)     # name -> Module
    services: dict = field(default_factory=dict)    # name -> that module's service object
    audit: Any = None                               # the AuditLog (who changed what), shared by every module

    def enabled(self, name: str) -> bool:
        return name in self.modules

    def service(self, name: str):
        return self.services.get(name)


def resolve(names) -> list[Module]:
    """Import the named modules (plus what they require), in dependency order."""
    wanted = [n.strip() for n in (names.split(",") if isinstance(names, str) else names) if n.strip()]
    for n in REQUIRED:
        if n not in wanted:
            wanted.append(n)
    unknown = [n for n in wanted if n not in KNOWN]
    if unknown:
        raise ValueError(f"Unknown module(s) in MODULES: {', '.join(unknown)}. Known: {', '.join(KNOWN)}")
    ordered: list[Module] = []

    def add(name, trail=()):
        if any(m.name == name for m in ordered):
            return
        if name in trail:
            raise ValueError(f"Modules depend on each other in a loop: {' -> '.join(trail + (name,))}")
        module = importlib.import_module(f"app.{name}").MODULE
        for dep in module.requires:
            add(dep, trail + (name,))
        ordered.append(module)

    for n in wanted:
        add(n)
    return ordered


def build_context(settings, db, module_names) -> Context:
    from app.core.audit import AuditLog     # registers the audit_log table before db.init()
    ctx = Context(settings=settings, db=db, audit=AuditLog(db))
    for module in resolve(module_names):
        ctx.modules[module.name] = module
        if importlib.util.find_spec(f"app.{module.name}.tables"):
            importlib.import_module(f"app.{module.name}.tables")   # registers the module's tables
    db.init()   # creates the tables of every enabled module, parents first
    for module in ctx.modules.values():
        if module.setup:
            module.setup(ctx)
    # every service with an `audit` attribute now writes to the shared log
    for service in ctx.services.values():
        if hasattr(service, "audit"):
            service.audit = ctx.audit.record
    return ctx
