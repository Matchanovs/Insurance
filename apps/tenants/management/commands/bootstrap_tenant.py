import getpass

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.accounts.models import Role, User
from apps.audit.services import record
from apps.tenants.context import tenant_context
from apps.tenants.models import Tenant


class Command(BaseCommand):
    help = "Yangi kompaniya va uning birinchi administratorini yaratadi"

    def add_arguments(self, parser):
        parser.add_argument("--company")
        parser.add_argument("--full-name")
        parser.add_argument("--username")
        parser.add_argument("--all-roles", action="store_true",
                            help="Administratorga barcha rollarni berish (sinov uchun qulay)")

    def handle(self, **o):
        company = o["company"] or input("Kompaniya nomi: ").strip()
        full_name = o["full_name"] or input("Administrator F.I.Sh.: ").strip()
        username = (o["username"] or input("Login: ")).strip().lower()
        if not (company and full_name and username):
            raise CommandError("Hamma maydonlar to'ldirilishi kerak.")
        if Tenant.objects.filter(name=company).exists():
            raise CommandError("Bunday kompaniya allaqachon bor.")
        if User.objects.filter(username=username).exists():
            raise CommandError("Bu login band.")
        while True:
            password = getpass.getpass("Parol (kamida 10 belgi, ekranda ko'rinmaydi): ")
            try:
                validate_password(password)
            except ValidationError as exc:
                self.stderr.write("\n".join(exc.messages))
                continue
            if password == getpass.getpass("Parolni takrorlang: "):
                break
            self.stderr.write("Parollar mos kelmadi.")
        create_tenant(company, full_name, username, password, list(Role.values) if o["all_roles"] else [Role.ADMIN])
        self.stdout.write(self.style.SUCCESS(f"Tayyor. «{username}» bilan kiring."))


@transaction.atomic
def create_tenant(company, full_name, username, password, roles):
    from apps.configuration.defaults import install_defaults

    tenant = Tenant.objects.create(name=company)
    user = User.objects.create_user(username, password, tenant, full_name=full_name, roles=roles)
    with tenant_context(tenant, user):
        record("tenant.created", tenant, after={"name": company})
        record("user.created", user, after={"username": username, "roles": roles})
        install_defaults()
    return tenant, user
