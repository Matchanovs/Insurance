from django.db import models

from .context import TenantNotSet, get_tenant


class TenantQuerySet(models.QuerySet):
    """Built without a tenant (for example while forms are imported) it exists but refuses to touch the database."""

    _tenant_missing = False

    def _guard(self):
        if self._tenant_missing:
            raise TenantNotSet(f"{self.model.__name__} was queried without a tenant")

    def _clone(self):
        clone = super()._clone()
        clone._tenant_missing = self._tenant_missing
        return clone

    def _fetch_all(self):
        self._guard()
        super()._fetch_all()

    def bulk_create(self, objs, *args, **kwargs):
        self._guard()
        objs = list(objs)
        for obj in objs:
            obj.prepare_tenant()
        return super().bulk_create(objs, *args, **kwargs)


def _guarded(name):
    def method(self, *args, **kwargs):
        self._guard()
        return getattr(super(TenantQuerySet, self), name)(*args, **kwargs)

    method.__name__ = name
    # Django marks these so they are not copied to, or are refused on, related managers and templates
    original = getattr(models.QuerySet, name)
    for attr in ("alters_data", "queryset_only"):
        if hasattr(original, attr):
            setattr(method, attr, getattr(original, attr))
    return method


for _name in ("iterator", "count", "exists", "aggregate", "update", "_update", "delete", "_raw_delete",
              "resolve_expression", "bulk_update", "explain", "contains"):
    setattr(TenantQuerySet, _name, _guarded(_name))


class TenantManager(models.Manager.from_queryset(TenantQuerySet)):
    def get_queryset(self):
        qs = super().get_queryset()
        tenant = get_tenant()
        if tenant is None:
            qs._tenant_missing = True
            return qs
        return qs.filter(tenant=tenant)
