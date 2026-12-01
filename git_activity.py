import glob
import os
import re
import subprocess
from collections import defaultdict
from datetime import date, datetime, time, timedelta

TICKET_IN_SUBJECT = re.compile(r'^(?:(?:Epic|Task|Bug|User Story|Feature|Issue)\s+)?(\d{4,5})\b', re.IGNORECASE)
TICKET_IN_BRANCH = re.compile(r'(?:^|/)(?:epic[-_])?(\d{4,5})[-_]', re.IGNORECASE)
# Azure DevOps completes PRs (also by auto-complete at night) with these, so they say nothing about the day's work.
NOT_WORK_SUBJECT = re.compile(r'^(Merged PR \d+|Merge )')
REFLOG_LINE = re.compile(r'^\S+ \S+ .*? (\d+) [+-]\d{4}\t(.*)$')
CHECKOUT = re.compile(r'^checkout: moving from \S+ to (\S+)$')

MIN_MINUTES_ON_BRANCH = 15


def get_repo_paths():
    raw = os.getenv("GIT_REPO_PATHS", "")
    return [os.path.expanduser(path.strip()) for path in raw.split(",") if path.strip()]


def _git(repo, *args):
    result = subprocess.run(['git', '-C', repo, *args], capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"git {args[0]} failed in {repo}: {result.stderr.strip()}")
    return result.stdout


def _commit_tickets(repo, first_day, last_day):
    """[(datetime, ticket id)] for the author's own commits, dated by when they were written."""
    email = _git(repo, 'config', 'user.email').strip()
    output = _git(
        repo, 'log', '--all', '--reflog', '--no-merges', f'--author={email}',
        f'--since={(first_day - timedelta(days=1)).isoformat()}',
        f'--until={(last_day + timedelta(days=2)).isoformat()}',
        '--date=format-local:%Y-%m-%dT%H:%M:%S', '--format=%ad%x09%s',
    )
    found = []
    for line in output.splitlines():
        authored, _, subject = line.partition('\t')
        when = datetime.fromisoformat(authored)
        if not first_day <= when.date() <= last_day or NOT_WORK_SUBJECT.match(subject):
            continue
        match = TICKET_IN_SUBJECT.match(subject)
        if match:
            found.append((when, match.group(1)))
    return found


def _reflog_files(repo):
    common_dir = _git(repo, 'rev-parse', '--path-format=absolute', '--git-common-dir').strip()
    return [os.path.join(common_dir, 'logs', 'HEAD')] + glob.glob(os.path.join(common_dir, 'worktrees', '*', 'logs', 'HEAD'))


def _branch_minutes(repo, first_day, last_day):
    """{(day, ticket id): minutes} spent on ticket branches, from the HEAD reflog of every worktree."""
    minutes = defaultdict(float)
    now = datetime.now()
    for path in _reflog_files(repo):
        entries = []
        with open(path, encoding='utf-8', errors='replace') as reflog:
            for line in reflog:
                match = REFLOG_LINE.match(line.rstrip('\n'))
                if match:
                    entries.append((datetime.fromtimestamp(int(match.group(1))), match.group(2)))

        for index, (started, message) in enumerate(entries):
            checkout = CHECKOUT.match(message)
            if not checkout or not first_day <= started.date() <= last_day:
                continue
            ticket = TICKET_IN_BRANCH.search(checkout.group(1))
            if not ticket:
                continue
            # A branch left checked out overnight only counts until the end of the day it was opened.
            next_checkout = next((when for when, msg in entries[index + 1:] if CHECKOUT.match(msg)), now)
            ended = min(next_checkout, datetime.combine(started.date(), time.max), now)
            minutes[(started.date(), ticket.group(1))] += max((ended - started).total_seconds() / 60, 0)
    return minutes


def get_ticket_ids_by_day(first_day, last_day):
    """{date: [ticket ids]} — committed tickets in the order first touched, then branches worked on for a while."""
    commits_by_day = defaultdict(list)
    minutes = defaultdict(float)
    for repo in get_repo_paths():
        for when, ticket in _commit_tickets(repo, first_day, last_day):
            commits_by_day[when.date()].append((when, ticket))
        for key, spent in _branch_minutes(repo, first_day, last_day).items():
            minutes[key] += spent

    result = {}
    day = first_day
    while day <= last_day:
        ordered = []
        for _, ticket in sorted(commits_by_day[day]):
            if ticket not in ordered:
                ordered.append(ticket)
        branch_tickets = sorted(
            ((spent, ticket) for (on_day, ticket), spent in minutes.items()
             if on_day == day and spent >= MIN_MINUTES_ON_BRANCH and ticket not in ordered),
            reverse=True,
        )
        ordered.extend(ticket for _, ticket in branch_tickets)
        if ordered:
            result[day] = ordered
        day += timedelta(days=1)
    return result


def get_ticket_ids_for_day(day):
    return get_ticket_ids_by_day(day, day).get(day, [])


if __name__ == '__main__':
    import sys
    from dotenv import load_dotenv
    load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), '.env'))
    first = date.fromisoformat(sys.argv[1])
    last = date.fromisoformat(sys.argv[2]) if len(sys.argv) > 2 else first
    for day, tickets in get_ticket_ids_by_day(first, last).items():
        print(day, ' '.join(tickets))
