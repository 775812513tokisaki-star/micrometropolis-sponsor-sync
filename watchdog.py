"""Check the fixed sponsor workflow. The runner uses its own repository-scoped token."""
import json
import os
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.request import Request, urlopen


def api(path, data=None):
    req = Request('https://api.github.com/repos/' + os.environ['GITHUB_REPOSITORY'] + path,
                  data=None if data is None else json.dumps(data).encode(),
                  headers={'Authorization': 'Bearer ' + os.environ['GH_TOKEN'],
                           'User-Agent': 'sponsor-cloud-watchdog',
                           'Accept': 'application/vnd.github+json',
                           'Content-Type': 'application/json',
                           'X-GitHub-Api-Version': '2026-03-10'})
    with urlopen(req, timeout=25) as response:
        return json.load(response)


def decision(latest, now, accept_after):
    if latest is None:
        return 'no prior sync'
    if latest['status'] != 'completed':
        return None
    if accept_after == str(latest['id']):
        return 'one-time acceptance'
    if latest['conclusion'] != 'success':
        return 'previous sync did not succeed'
    finished = datetime.fromisoformat(latest['updated_at'].replace('Z', '+00:00'))
    if now - finished >= timedelta(minutes=45):
        return 'no successful sync in 45 minutes'
    return None


def summary(text):
    print(text, flush=True)
    with Path(os.environ['GITHUB_STEP_SUMMARY']).open('a', encoding='utf8') as f:
        print(text, file=f)


def main():
    workflow = '/actions/workflows/sync.yml'
    runs = workflow + '/runs?branch=main&per_page=1'
    accept = os.environ.get('ACCEPT_AFTER_RUN', '')
    if accept and not re.fullmatch(r'[1-9][0-9]{0,19}', accept):
        raise ValueError('Acceptance requires a numeric workflow run ID')
    recent = api(runs)['workflow_runs']
    latest = recent[0] if recent else None
    reason = decision(latest, datetime.now(timezone.utc), accept)
    if reason is None:
        summary('Skipped: a sync is active or the latest verification is recent.')
        return
    # An older dispatch may still be active even if the newest run has finished.
    for state in ('queued', 'in_progress', 'waiting', 'pending', 'requested'):
        if api(runs + '&status=' + state)['total_count']:
            summary('Skipped: a sync is already active.')
            return
    # A native scheduled run may have appeared during the status queries.
    recheck = api(runs)['workflow_runs']
    current = recheck[0] if recheck else None
    if (latest or {}).get('id') != (current or {}).get('id') or (
            current is not None and decision(current, datetime.now(timezone.utc), accept) is None):
        summary('Skipped: sync history changed during the check.')
        return
    triggered = api(workflow + '/dispatches', {'ref': 'main'})
    run_id = int(triggered['workflow_run_id'])
    run_url = 'https://github.com/' + os.environ['GITHUB_REPOSITORY'] + '/actions/runs/' + str(run_id)
    summary(f'Dispatched a new sync ({reason}): {run_url}')
    path = '/actions/runs/' + str(run_id)
    for _ in range(145):
        run = api(path)
        if run['status'] == 'completed':
            if run['conclusion'] != 'success':
                raise RuntimeError('Catch-up did not succeed: ' + run_url)
            jobs = api(path + '/jobs?per_page=100')['jobs']
            if not any(j['name'] == 'verify' and j['conclusion'] == 'success' for j in jobs):
                raise RuntimeError('Missing successful live roster verification: ' + run_url)
            summary('Confirmed the live map roster verification: ' + run_url)
            return
        time.sleep(10)
    raise TimeoutError('Still waiting for verification: ' + run_url)


if __name__ == '__main__':
    main()
