"""Windmill HTTP-trigger backend (current default orchestration provider)."""

from __future__ import annotations

import os
import time
from typing import Any, Dict

import requests

_RETRYABLE_STATUS = frozenset({401, 422})

# Scripts added after the first Windmill deploy: a 404 on their webhook means the
# user has not synced them yet (scripts/wmill-sync.sh), not a transient failure.
_DEPLOY_REQUIRED = frozenset({"update_event", "delete_event"})

_OPERATION_MAP: dict[str, tuple[str, str]] = {
    "schedule_event": (
        "WINDMILL_WEBHOOK_CALENDAR",
        "http://windmill-server:8000/api/w/evi/jobs/run/p/f/integrations/schedule_event",
    ),
    "list_events": (
        "WINDMILL_WEBHOOK_LIST_EVENTS",
        "http://windmill-server:8000/api/w/evi/jobs/run/p/f/integrations/list_events",
    ),
    "update_event": (
        "WINDMILL_WEBHOOK_UPDATE_EVENT",
        "http://windmill-server:8000/api/w/evi/jobs/run/p/f/integrations/update_event",
    ),
    "delete_event": (
        "WINDMILL_WEBHOOK_DELETE_EVENT",
        "http://windmill-server:8000/api/w/evi/jobs/run/p/f/integrations/delete_event",
    ),
    "create_task": (
        "WINDMILL_WEBHOOK_TASKS",
        "http://windmill-server:8000/api/w/evi/jobs/run/p/f/integrations/create_task",
    ),
    "list_tasks": (
        "WINDMILL_WEBHOOK_LIST_TASKS",
        "http://windmill-server:8000/api/w/evi/jobs/run/p/f/integrations/list_tasks",
    ),
    "complete_task": (
        "WINDMILL_WEBHOOK_COMPLETE_TASK",
        "http://windmill-server:8000/api/w/evi/jobs/run/p/f/integrations/complete_task",
    ),
    "summarize_inbox": (
        "WINDMILL_WEBHOOK_EMAIL",
        "http://windmill-server:8000/api/w/evi/jobs/run/p/f/integrations/summarize_inbox",
    ),
    "delete_emails": (
        "WINDMILL_WEBHOOK_EMAIL_DELETE",
        "http://windmill-server:8000/api/w/evi/jobs/run/p/f/integrations/delete_emails",
    ),
    "delete_emails_by_query": (
        "WINDMILL_WEBHOOK_EMAIL_DELETE_QUERY",
        "http://windmill-server:8000/api/w/evi/jobs/run/p/f/integrations/delete_emails_by_query",
    ),
    "search_emails": (
        "WINDMILL_WEBHOOK_EMAIL_SEARCH",
        "http://windmill-server:8000/api/w/evi/jobs/run/p/f/integrations/search_emails",
    ),
    "list_contacts": (
        "WINDMILL_WEBHOOK_LIST_CONTACTS",
        "http://windmill-server:8000/api/w/evi/jobs/run_wait_result/p/f/integrations/list_contacts",
    ),
    "list_calendars": (
        "WINDMILL_WEBHOOK_LIST_CALENDARS",
        "http://windmill-server:8000/api/w/evi/jobs/run/p/f/integrations/list_calendars",
    ),
}


def _windmill_post(
    env_var: str,
    payload: Dict[str, Any],
    default_url: str,
    *,
    timeout: int = 30,
    wait_result: bool = False,
) -> str:
    """Core HTTP POST to a Windmill webhook with OAuth retry and wait_result support."""
    url = os.getenv(env_var, default_url)
    if wait_result:
        url = url.replace("/jobs/run/p/", "/jobs/run_wait_result/p/")
    if not url:
        return f"Missing {env_var}"

    headers: Dict[str, str] = {}
    token = os.getenv("WINDMILL_TOKEN", "").strip()
    if token and "token=" not in url:
        headers["Authorization"] = f"Bearer {token}"

    attempts = max(1, int(os.getenv("EVI_WINDMILL_RETRY_ATTEMPTS", "2")))
    delay = float(os.getenv("EVI_WINDMILL_RETRY_DELAY_SEC", "2"))
    last_err: Exception | None = None

    for attempt in range(attempts):
        try:
            response = requests.post(url, json=payload, headers=headers, timeout=timeout)
            response.raise_for_status()
            # wait_result bodies are JSON parsed by callers (briefing, probe): cutting
            # them at 2000 chars broke parsing for a 15-message inbox.
            limit = 200_000 if wait_result else 500
            return response.text[:limit] if response.text else "ok"
        except requests.HTTPError as e:
            last_err = e
            status = e.response.status_code if e.response is not None else 0
            if attempt + 1 < attempts and status in _RETRYABLE_STATUS:
                time.sleep(delay)
                continue
            detail = ""
            if e.response is not None and e.response.text:
                detail = f" {e.response.text[:1500]}"
            hint = ""
            if status in _RETRYABLE_STATUS:
                hint = " (OAuth/token Windmill — tente novamente se persistir)"
            return f"Windmill request failed: {e}{detail}{hint}"
        except Exception as e:
            last_err = e
            if attempt + 1 < attempts:
                time.sleep(delay)
                continue
            return f"Windmill request failed: {e}"

    return f"Windmill request failed: {last_err}"


class WindmillClient:
    """Delegates all operations to Windmill HTTP webhooks."""

    def post(
        self,
        operation: str,
        payload: dict,
        *,
        timeout: int = 60,
        wait_result: bool = True,
    ) -> str:
        if operation not in _OPERATION_MAP:
            return f"Unknown Windmill operation: {operation}"
        env_var, default_url = _OPERATION_MAP[operation]
        out = _windmill_post(
            env_var,
            payload,
            default_url,
            timeout=timeout,
            wait_result=wait_result,
        )
        if (
            operation in _DEPLOY_REQUIRED
            and out.startswith("Windmill request failed")
            and "404" in out.split("\n", 1)[0][:200]
        ):
            return (
                f"Windmill request failed: script não implantado ({operation}): "
                "rode scripts/wmill-sync.sh"
            )
        return out
