from django.db import models

from apps.tenants.models import TenantModel


class Severity(models.TextChoices):
    INFO = "info", "Ma'lumot"
    WARNING = "warning", "Ogohlantirish"
    BLOCKING = "blocking", "To'xtatuvchi"


class RuleConfig(TenantModel):
    rule_code = models.CharField(max_length=50)
    enabled = models.BooleanField(default=True)
    severity = models.CharField(max_length=20, choices=Severity.choices)
    params = models.JSONField(default=dict)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["tenant", "rule_code"], name="rule_config_unique")]


class CheckResult(TenantModel):
    claim = models.ForeignKey("claims.Claim", on_delete=models.CASCADE, related_name="check_results")
    rule_code = models.CharField(max_length=50)
    title = models.CharField(max_length=200)
    severity = models.CharField(max_length=20, choices=Severity.choices)
    passed = models.BooleanField()
    message = models.TextField(blank=True)
    details = models.JSONField(default=dict)
    overridden_by = models.ForeignKey("accounts.User", on_delete=models.PROTECT, null=True, related_name="+")
    override_reason = models.TextField(blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["claim", "rule_code"], name="check_once_per_rule")]

    def __str__(self):
        return self.title

    @property
    def open(self):
        """Still prevents sending the claim to the committee."""
        return not self.passed and self.severity != Severity.INFO and not self.overridden_by_id


class ExclusionTick(TenantModel):
    """A specialist states that one exclusion of the insurance rules does not apply to the claim (OPEN-3)."""

    claim = models.ForeignKey("claims.Claim", on_delete=models.CASCADE, related_name="exclusion_ticks")
    item = models.CharField(max_length=300)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["claim", "item"], name="exclusion_tick_unique")]
