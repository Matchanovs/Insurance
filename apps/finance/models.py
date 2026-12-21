from django.db import models

from apps.tenants.models import TenantModel


class Payment(TenantModel):
    claim = models.OneToOneField("claims.Claim", on_delete=models.PROTECT, related_name="payment")
    amount = models.DecimalField("Summa", max_digits=18, decimal_places=2)
    paid_at = models.DateField("To'lov sanasi")
    payment_order_no = models.CharField("To'lov topshirig'i raqami", max_length=50)
    bank = models.ForeignKey("policies.Bank", on_delete=models.PROTECT, null=True, related_name="+")
    comment = models.CharField("Izoh", max_length=300, blank=True)

    class Meta:
        ordering = ["-paid_at"]

    def __str__(self):
        return self.payment_order_no
