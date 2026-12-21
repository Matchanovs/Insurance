from django.db import models

from apps.tenants.models import TenantModel


class CommitteeRole(models.TextChoices):
    CHAIR = "chair", "Rais"
    DEPUTY = "deputy", "Rais o'rinbosari"
    MEMBER = "member", "A'zo"
    SECRETARY = "secretary", "Kotib"
    LEGAL = "legal", "Huquqshunos"


CYRILLIC_ROLES = {
    "chair": "Қўмита раиси", "deputy": "Қўмита раиси ўринбосари", "member": "Қўмита аъзоси",
    "secretary": "Қўмита котиби", "legal": "Ҳуқуқшунос",
}


class CommitteeConfig(TenantModel):
    product = models.ForeignKey("policies.Product", on_delete=models.CASCADE, related_name="+")
    finance_director_short_name = models.CharField("Moliya direktori (kirillcha)", max_length=100, blank=True)
    chief_accountant_short_name = models.CharField("Bosh buxgalter (kirillcha)", max_length=100, blank=True)
    control_person_short_name = models.CharField("Ijro nazoratchisi (kirillcha)", max_length=100, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["tenant", "product"], name="committee_unique")]

    def __str__(self):
        return f"Qo'mita: {self.product}"

    def for_protocol(self):
        return [{"role": m.role, "role_label": CYRILLIC_ROLES[m.role],
                 "short_name": m.user.short_name_cyrillic or m.user.full_name, "position": m.user.position_cyrillic}
                for m in self.members.select_related("user")]


class CommitteeMember(TenantModel):
    config = models.ForeignKey(CommitteeConfig, on_delete=models.CASCADE, related_name="members")
    user = models.ForeignKey("accounts.User", on_delete=models.CASCADE, related_name="+", verbose_name="Xodim")
    role = models.CharField("Qo'mitadagi roli", max_length=20, choices=CommitteeRole.choices,
                            default=CommitteeRole.MEMBER)
    order = models.PositiveSmallIntegerField("Tartibi", default=1)
    required = models.BooleanField("Ovozi majburiy", default=True)

    class Meta:
        ordering = ["order", "created_at"]
        constraints = [models.UniqueConstraint(fields=["config", "user"], name="committee_member_unique")]

    def __str__(self):
        return f"{self.user} ({self.get_role_display()})"


class CommitteeRound(TenantModel):
    """One presentation of a claim to the committee, with the members and the document as they were then."""

    claim = models.ForeignKey("claims.Claim", on_delete=models.CASCADE, related_name="rounds")
    round_no = models.PositiveSmallIntegerField()
    members = models.JSONField()  # [{user, name, role, required}]
    document = models.ForeignKey("protocols.ProtocolDocument", on_delete=models.PROTECT, related_name="+")
    outcome = models.CharField(max_length=20, blank=True)  # approved, returned, rejected
    finished_at = models.DateTimeField(null=True)

    class Meta:
        ordering = ["-round_no"]
        constraints = [models.UniqueConstraint(fields=["claim", "round_no"], name="round_unique")]


class CommitteeVote(TenantModel):
    class Vote(models.TextChoices):
        APPROVE = "approve", "Tasdiqladi"
        RETURN = "return", "Qaytardi"
        REJECT = "reject", "Rad etdi"

    round = models.ForeignKey(CommitteeRound, on_delete=models.CASCADE, related_name="votes")
    claim = models.ForeignKey("claims.Claim", on_delete=models.CASCADE, related_name="votes")
    member = models.ForeignKey("accounts.User", on_delete=models.PROTECT, related_name="+")
    vote = models.CharField(max_length=20, choices=Vote.choices)
    comment = models.TextField(blank=True)

    class Meta:
        ordering = ["created_at"]
        constraints = [models.UniqueConstraint(fields=["round", "member"], name="one_vote_per_round")]

    def __str__(self):
        return f"{self.member}: {self.get_vote_display()}"
