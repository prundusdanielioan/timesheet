import glob
import json
import os
import re
from datetime import datetime, timedelta

TICKET_ID = re.compile(r'(?<!\d)(\d{4,5})(?!\d)')
# Where the Claude desktop app keeps its scheduled tasks (an internal file, so its location may change).
DEFAULT_TASKS_FILE_GLOB = '~/Library/Application Support/Claude/claude-code-sessions/*/*/scheduled-tasks.json'
MAX_DAYS_HELD_BACK = 14


def get_tasks_file():
    explicit = os.getenv('SCHEDULED_TASKS_FILE')
    if explicit:
        return os.path.expanduser(explicit)
    matches = glob.glob(os.path.expanduser(DEFAULT_TASKS_FILE_GLOB))
    return max(matches, key=os.path.getmtime) if matches else None


def _local_datetime(value):
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value / 1000)
    return datetime.fromisoformat(value).astimezone().replace(tzinfo=None)


def get_scheduled_runs():
    """{ticket id: sorted run days} for one-time scheduled tasks that ran, or are still due to run."""
    path = get_tasks_file()
    if not path:
        return {}
    with open(path, encoding='utf-8') as f:
        tasks = json.load(f).get('scheduledTasks', [])

    now = datetime.now()
    runs = {}
    for task in tasks:
        if not task.get('fireAt'):
            continue
        if task.get('lastRunAt'):
            run_at = _local_datetime(task['lastRunAt'])
        elif task.get('enabled') and _local_datetime(task['fireAt']) > now:
            run_at = _local_datetime(task['fireAt'])
        else:
            continue
        # The id names only tickets (pr-8184-8209-…); titles can also name PR numbers ("… to PR 5437").
        tickets = TICKET_ID.findall(task.get('id', '')) or TICKET_ID.findall(task.get('displayName', ''))
        for ticket in tickets:
            runs.setdefault(ticket, set()).add(run_at.date())
    return {ticket: sorted(days) for ticket, days in runs.items()}


def apply_schedule(day, ticket_ids, runs):
    """Moves work to the day its scheduled task publishes it.

    Returns (ticket ids for the day, {held-back id: run day}, ids added because their task runs that day).
    """
    kept, held_back = [], {}
    for ticket in ticket_ids:
        next_run = next((run_day for run_day in runs.get(ticket, []) if run_day >= day), None)
        if next_run and next_run > day and next_run - day <= timedelta(days=MAX_DAYS_HELD_BACK):
            held_back[ticket] = next_run
        else:
            kept.append(ticket)

    added = [ticket for ticket, run_days in sorted(runs.items()) if day in run_days and ticket not in kept]
    return kept + added, held_back, added
