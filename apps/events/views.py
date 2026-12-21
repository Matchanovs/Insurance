from django.contrib.auth.decorators import login_required
from django.shortcuts import render
from django.utils import timezone

from .models import Notification


@login_required
def notifications(request):
    mine = Notification.objects.filter(user=request.user)
    items = list(mine[:100])
    mine.filter(read_at=None).update(read_at=timezone.now())
    return render(request, "events/notifications.html", {"items": items})
