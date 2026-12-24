from django.contrib.auth.decorators import login_required
from django.shortcuts import render


@login_required
def dashboard(request):
    from apps.claims.access import visible_claims
    from apps.finance.services import statistics

    mine = visible_claims(request.user).filter(assigned_to=request.user).exclude(status="CLOSED").order_by(
        "sla_due_at", "created_at")[:15]
    return render(request, "dashboard.html", {"stats": statistics(), "mine": mine})


def forbidden(request, exception=None):
    text = str(exception) if exception and str(exception) else "Bu sahifa uchun ruxsatingiz yo'q."
    return render(request, "error.html", {"code": 403, "text": text}, status=403)


def not_found(request, exception=None):
    return render(request, "error.html", {"code": 404, "text": "Bunday sahifa yoki yozuv topilmadi."}, status=404)


def server_error(request):
    from django.http import HttpResponseServerError

    return HttpResponseServerError(
        "<!doctype html><meta charset=utf-8><title>Xato</title><p style='font-family:sans-serif;padding:3rem'>"
        "Kutilmagan xato yuz berdi. Ma'lumotlar saqlanib qolgan. Birozdan keyin qayta urinib ko'ring."
    )
