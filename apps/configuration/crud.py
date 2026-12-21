"""List / add / edit pages for simple tenant tables (banks, mailboxes, templates...), always audited."""
from dataclasses import dataclass, field

from django.contrib import messages
from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import path, reverse

from apps.accounts.models import Role
from apps.accounts.permissions import role_required
from apps.audit.services import record, snapshot


@dataclass
class Crud:
    slug: str
    title: str
    model: type
    form: type
    columns: list  # [(header, attribute or function)]
    help: str = ""
    add_label: str = "Qo'shish"
    can_add: bool = True
    actions: list = field(default_factory=list)  # [(url name, button text)] shown on the edit page, POST
    after_save: object = None

    def urls(self):
        guard = role_required(Role.ADMIN)
        return [
            path(f"{self.slug}/", guard(self.list_view), name=self.slug),
            path(f"{self.slug}/new/", guard(self.edit_view), name=f"{self.slug}_new"),
            path(f"{self.slug}/<uuid:pk>/", guard(self.edit_view), name=f"{self.slug}_edit"),
        ]

    def list_view(self, request):
        rows = []
        for obj in self.model.objects.all():
            cells = [c(obj) if callable(c) else getattr(obj, c) for _, c in self.columns]
            rows.append((reverse(f"configuration:{self.slug}_edit", args=[obj.pk]), cells))
        return render(request, "configuration/crud_list.html", {
            "crud": self, "headers": [h for h, _ in self.columns], "rows": rows,
            "add_url": reverse(f"configuration:{self.slug}_new") if self.can_add else None,
        })

    def edit_view(self, request, pk=None):
        obj = get_object_or_404(self.model, pk=pk) if pk else self.model()
        before = snapshot(obj) if pk else None
        form = self.form(request.POST or None, request.FILES or None, instance=obj)
        if request.method == "POST" and form.is_valid():
            try:
                with transaction.atomic():
                    obj = form.save()
                    name = self.model._meta.model_name
                    record(f"{name}.updated" if pk else f"{name}.created", obj, before=before, after=snapshot(obj))
                    if self.after_save:
                        self.after_save(obj)
            except IntegrityError:
                form.add_error(None, "Bunday yozuv allaqachon bor.")
            else:
                messages.success(request, "Saqlandi.")
                if self.actions:
                    return redirect(f"configuration:{self.slug}_edit", pk=obj.pk)
                return redirect(f"configuration:{self.slug}")
        actions = [(reverse(u, args=[pk]), text) for u, text in self.actions] if pk else []
        return render(request, "configuration/crud_edit.html", {
            "crud": self, "form": form, "object": obj if pk else None, "actions": actions,
            "back": reverse(f"configuration:{self.slug}"),
        })
