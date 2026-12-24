"""Links to files work for one user and ten minutes."""
from django.conf import settings
from django.core import signing
from django.urls import reverse

SALT = "claimsos.file"


def file_url(kind, pk, user, download=False):
    token = signing.dumps([kind, str(pk), str(user.pk)], salt=SALT)
    url = reverse("file", args=[kind, pk, token])
    return url + "?download=1" if download else url


def check(kind, pk, user, token) -> bool:
    try:
        return signing.loads(token, salt=SALT, max_age=settings.FILE_URL_SECONDS) == [kind, str(pk), str(user.pk)]
    except signing.BadSignature:
        return False
