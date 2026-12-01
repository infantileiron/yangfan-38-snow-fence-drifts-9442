from datetime import datetime, timezone


def utc(value: datetime | None):
    return value.replace(tzinfo=timezone.utc).isoformat() if value else None


def dataset_view(dataset, include_rows=False):
    item = {
        "id": dataset.id, "name": dataset.name, "count": len(dataset.rows),
        "checksum": dataset.checksum, "author": dataset.author, "created_at": utc(dataset.created_at),
    }
    if include_rows:
        item["rows"] = dataset.rows
    return item


def run_view(run, include_result=False):
    item = {
        "id": run.id, "dataset_id": run.dataset_id, "label": run.label, "parameter": run.parameter,
        "scheme": getattr(run, "scheme", None), "batch_key": getattr(run, "batch_key", None),
        "status": run.status, "error": run.error, "actor": run.actor,
        "gate_passed": getattr(run, "gate_passed", None),
        "published": getattr(run, "gate_passed", None) is True,
        "blind_opened_at": utc(getattr(run, "blind_opened_at", None)),
        "created_at": utc(run.created_at), "started_at": utc(run.started_at),
        "finished_at": utc(run.finished_at),
    }
    if include_result:
        item["result"] = run.result
    return item


def batch_view(batch):
    return {
        "batch_key": batch.batch_key,
        "dataset_id": batch.dataset_id,
        "state": batch.state,
        "selected_scheme": batch.selected_scheme,
        "scheme": batch.scheme,
        "active_run_id": batch.active_run_id,
        "blind_tickets": batch.blind_tickets,
        "released_count": batch.released_count,
        "gate_passed": batch.gate_passed,
        "created_at": utc(batch.created_at),
        "updated_at": utc(batch.updated_at),
    }


def review_view(review):
    return {
        "id": review.id, "run_id": review.run_id, "decision": review.decision,
        "samples": review.samples, "note": review.note, "reviewer": review.reviewer,
        "created_at": utc(review.created_at),
    }


def audit_view(event):
    return {"actor": event.actor, "action": event.action, "subject": event.subject, "created_at": utc(event.created_at)}
