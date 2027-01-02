"""Package public releases using only the caller repository's GITHUB_TOKEN.

Jobs use different machines. The Windows worker has no release write permission.
The uploader accepts a single validated archive for a still-identical source file.
"""
import argparse
import datetime as dt
import http.client
import json
import os
from pathlib import Path
import re
import tempfile
import time
import urllib.request

import autopackage as pack
import channel
from common import need
import generate as g

OWNER = 'AdamAnomatik'
START = dt.datetime.fromisoformat('2027-01-02T10:05:34+00:00')
BASELINE = g.read(g.HERE/'initial-assets.json')['applications']


def repository(name):
    repos = {OWNER + '/' + cfg['repo'] for cfg in g.CAT.values()}
    need(name in repos, 'Repository is not registered')
    return name.split('/')[1]


def identify(repo, tag):
    for app, cfg in g.CAT.items():
        prefix = g.prefix(app, cfg)
        if cfg['repo'] != repo or not tag.startswith(prefix):
            continue
        ver = tag[len(prefix):]
        try:
            if g.version(ver) < g.version(cfg['minimum']):
                return None
        except ValueError:
            return None
        return app, ver
    return None


def inspect_release(repo, row):
    """Return a plan or None. Never derive paths, shell commands or API hosts from release text."""
    tag = row['tag_name']
    who = identify(repo, tag)
    if not who or row['draft'] or not row.get('published_at'):
        return None
    app, version = who
    if dt.datetime.fromisoformat(row['published_at']) <= START or any(
            x['version'] == version for x in BASELINE.get(app, [])):
        return None
    if g.CONTROL.get(app + '/' + version, {}).get('status', 'active') != 'active':
        return None
    base = f'https://github.com/{OWNER}/{repo}/releases/'
    need(row['html_url'] == base + 'tag/' + tag and type(row['id']) is int and row['id'] > 0,
         'Incorrect release identity')
    main, update = pack.names(app, version)
    assets = {x['name']: x for x in row['assets']}
    need(len(assets) == len(row['assets']), 'Duplicate assets')
    if update in assets:
        need(assets[update]['state'] == 'uploaded', 'An existing upload is incomplete')
        return None
    if main not in assets or assets[main]['state'] != 'uploaded' or not assets[main].get('digest'):
        print('::warning::Waiting for the complete distribution', main, 'in', tag)
        return None
    need(not row.get('immutable'), 'Immutable release cannot receive an update package')
    asset = assets[main]
    url = base + 'download/' + tag + '/' + main
    need(asset['browser_download_url'] == url and re.fullmatch('sha256:[a-f0-9]{64}', asset['digest'])
         and type(asset['size']) is int and 0 < asset['size'] < 2147483648
         and type(asset['id']) is int and asset['id'] > 0 and len(update) <= 193 and len(main) <= 193,
         'Invalid release asset metadata')
    return dict(repo=repo, release=row['id'], asset=asset['id'], app=app, version=version,
                tag=tag, source=main, size=asset['size'], sha=asset['digest'][7:], url=url, package=update)


def latest(repo, release):
    need(type(release) is int and release > 0, 'Invalid release number')
    url = f'https://api.github.com/repos/{OWNER}/{repo}/releases/{release}'
    req = urllib.request.Request(url)
    token = os.environ.get('EMDI_API_TOKEN')
    if token:
        req.add_unredirected_header('Authorization', 'Bearer ' + token)

    def get():
        with urllib.request.build_opener(g.SafeRedirect).open(req, timeout=40) as raw:
            need(raw.status == 200 and raw.url == url, 'Release moved')
            return json.load(raw)
    return channel.retry(get)


def plan(repo, event, requested='', release_id=None):
    need(event in ('schedule', 'release', 'workflow_dispatch'), 'Unexpected event')
    if event == 'workflow_dispatch' and requested:
        need(identify(repo, requested), 'Use the exact published tag')
    result = []
    for row in channel.public(repo):
        if event == 'release' and row['id'] != release_id:
            continue
        if requested and row['tag_name'] != requested:
            continue
        task = inspect_release(repo, row)
        if task:
            result.append(task)
    if event == 'workflow_dispatch' and not requested:
        print('Read-only audit. Ready to package:', len(result))
        return []
    return result[:32]


def checked(repo, task):
    row = latest(repo, task['release'])
    need(inspect_release(repo, row) == task, 'Release or distribution changed, repeat with fresh metadata')
    return row


def build(repo, task, out):
    checked(repo, task)
    out.mkdir(exist_ok=False)
    with tempfile.TemporaryDirectory() as work:
        source = Path(work)/task['source']

        def retrieve():
            with tempfile.TemporaryDirectory(dir=work) as download:
                path = Path(download)/source.name
                pack.fetch(task['url'], task['size'], task['sha'], path)
                path.rename(source)

        channel.retry(retrieve)
        pack.build(task['app'], task['version'], source, out)


def add_asset(repo, task, path):
    conn = http.client.HTTPSConnection('uploads.github.com', timeout=900)
    target = f"/repos/{OWNER}/{repo}/releases/{task['release']}/assets?name={task['package']}"
    try:
        headers = {'Authorization': 'Bearer ' + os.environ['EMDI_API_TOKEN'],
                   'Accept': 'application/vnd.github+json', 'User-Agent': 'EmDi-Release-Packager',
                   'Content-Type': 'application/zip', 'Content-Length': str(path.stat().st_size)}
        with path.open('rb') as f:
            conn.request('POST', target, body=f, headers=headers)
            response = conn.getresponse()
            response.read(65536)
            need(response.status in (201, 422, 502, 503, 504), 'Upload HTTP ' + str(response.status))
    finally:
        conn.close()


def attach(repo, task, out, sleep=time.sleep):
    # Re-derive names from authenticated public metadata before opening any supplied path.
    app, ver = identify(repo, task['tag']) or (None, None)
    need(app and app == task['app'] and ver == task['version'] and
         task['package'] == pack.names(app, ver)[1], 'Invalid attachment identity')
    path = out/task['package']
    need(list(out.iterdir()) == [path] and not path.is_symlink() and path.is_file()
         and 0 < path.stat().st_size < 2147483648, 'Expected exactly one file')
    digest = 'sha256:' + pack.sha(path)
    for delay in (3, 10, 20, None):
        row = latest(repo, task['release'])
        previous = [a for a in row['assets'] if a['name'] == path.name]
        source = dict(row, assets=[a for a in row['assets'] if a['name'] != path.name])
        need(inspect_release(repo, source) == task, 'Source changed before or during upload')
        if previous:
            need(len(previous) == 1 and previous[0]['size'] == path.stat().st_size
                 and previous[0]['digest'] == digest and previous[0]['state'] == 'uploaded',
                 'Conflicting asset already exists. Refusing to replace it.')
            print('Verified on GitHub', path.name, digest)
            return
        need(delay is not None, 'Attachment did not appear on GitHub')
        try:
            add_asset(repo, task, path)
        except (ConnectionError, http.client.IncompleteRead, TimeoutError):
            pass  # Re-read by release ID first. Never overwrite or delete an existing asset.
        sleep(delay)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('stage', choices=['plan', 'build', 'attach'])
    stage = parser.parse_args().stage
    repo = repository(os.environ['GITHUB_REPOSITORY'])
    if stage == 'plan':
        event = os.environ['GITHUB_EVENT_NAME']
        rid = None
        if event == 'release':
            data = g.read(Path(os.environ['GITHUB_EVENT_PATH']))
            need(data['action'] in ('published', 'edited'), 'Unexpected release event')
            rid = data['release']['id']
        tasks = plan(repo, event, os.environ.get('EMDI_TAG', ''), rid)
        channel.emit('tasks', json.dumps(tasks, separators=(',', ':')))
    else:
        task = json.loads(os.environ['EMDI_TASK'])
        out = Path(os.environ['RUNNER_TEMP'])/'emdi-out'
        (build if stage == 'build' else attach)(repo, task, out)


if __name__ == '__main__':
    main()
