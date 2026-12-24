import logging

from celery import shared_task

from apps.audit.services import record
from apps.tenants.context import tenant_context

from .importer import ImportError_, run_import
from .models import ImportMapping, PolicyImport

log = logging.getLogger(__name__)


@shared_task(time_limit=3600, soft_time_limit=3500)
def import_policies(job_id):
    job = PolicyImport.all_tenants.select_related("tenant", "created_by", "product").get(pk=job_id)
    with tenant_context(job.tenant, job.created_by):
        try:
            job.report = run_import(job)
            job.status = PolicyImport.Status.DONE
            ImportMapping.objects.update_or_create(product=job.product, defaults={"mapping": job.mapping})
        except ImportError_ as exc:
            job.status, job.report = PolicyImport.Status.FAILED, {"message": str(exc)}
        except Exception:
            log.exception("policy import %s failed", job.pk)
            job.status = PolicyImport.Status.FAILED
            job.report = {"message": "Kutilmagan xato. Faylni tekshirib, qayta urinib ko'ring."}
        job.save()
        record("policies.imported", job, after={k: v for k, v in job.report.items() if k != "errors"})
