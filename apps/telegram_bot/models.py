from django.db import models

from apps.core.crypto import EncryptedTextField
from apps.tenants.models import TenantModel


class TelegramBot(TenantModel):
    bot_token = EncryptedTextField("Token", default="")
    token_hash = models.CharField(max_length=64, unique=True, editable=False,
                                  error_messages={"unique": "Bu bot allaqachon ulangan."})
    username = models.CharField(max_length=100, blank=True, editable=False)
    is_active = models.BooleanField("Faol", default=True)
    last_error = models.CharField(max_length=300, blank=True, editable=False)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["tenant"], name="one_bot_per_tenant")]

    def __str__(self):
        return f"@{self.username}" if self.username else "Telegram bot"


class MessageTemplate(TenantModel):
    code = models.CharField(max_length=50)
    text = models.TextField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=["tenant", "code"], name="message_template_unique")]


class LinkToken(TenantModel):
    """One-time deep link for a claim (relative) or for a staff member."""

    claim = models.ForeignKey("claims.Claim", on_delete=models.CASCADE, null=True, related_name="+")
    user = models.ForeignKey("accounts.User", on_delete=models.CASCADE, null=True, related_name="+")
    token = EncryptedTextField()
    token_hash = models.CharField(max_length=64, unique=True)
    expires_at = models.DateTimeField()
    used_by_chat = models.BigIntegerField(null=True)


class BotSession(TenantModel):
    class State(models.TextChoices):
        NEW = "new"
        PHONE = "phone"
        READY = "ready"
        UPLOAD = "upload"

    chat_id = models.BigIntegerField()
    claim = models.ForeignKey("claims.Claim", on_delete=models.SET_NULL, null=True, related_name="+")
    state = models.CharField(max_length=20, choices=State.choices, default=State.NEW)
    doc_type = models.CharField(max_length=50, blank=True)
    by_link = models.BooleanField(default=False)  # opened with a secret link, not just a claim code

    class Meta:
        constraints = [models.UniqueConstraint(fields=["tenant", "chat_id"], name="bot_session_unique")]


class OutgoingMessage(TenantModel):
    class Status(models.TextChoices):
        SENT = "sent", "Yuborildi"
        FAILED = "failed", "Yuborilmadi"

    claim = models.ForeignKey("claims.Claim", on_delete=models.CASCADE, null=True, related_name="outgoing_messages")
    event = models.OneToOneField("events.OutboxEvent", on_delete=models.SET_NULL, null=True,
                              related_name="+")
    chat_id = models.BigIntegerField()
    text = models.TextField()
    status = models.CharField(max_length=20, choices=Status.choices)
    error = models.CharField(max_length=200, blank=True)
