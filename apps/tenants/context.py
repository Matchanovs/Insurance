"""Which tenant and which user the current request or task works for."""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass


class TenantNotSet(RuntimeError):
    """Tenant data was read or written without choosing a tenant first."""


@dataclass(frozen=True)
class Context:
    tenant: object = None
    actor: object = None
    via: str = "system"  # web, mcp, telegram, email, system
    ip: str | None = None


_current: ContextVar[Context] = ContextVar("claimsos_context", default=Context())  # noqa: B039 (frozen)


def current() -> Context:
    return _current.get()


def get_tenant():
    return _current.get().tenant


def require_tenant():
    tenant = _current.get().tenant
    if tenant is None:
        raise TenantNotSet("No tenant in context")
    return tenant


@contextmanager
def tenant_context(tenant, actor=None, via="system", ip=None):
    token = _current.set(Context(tenant, actor, via, ip))
    try:
        yield
    finally:
        _current.reset(token)
