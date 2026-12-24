from celery import shared_task

from .services import process_one


@shared_task
def dispatch_outbox(limit=100):
    for _ in range(limit):
        if not process_one():
            break
