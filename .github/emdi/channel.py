"""Poll public releases, validate on a keyless Windows worker, then reconcile on a clean worker."""
import argparse
import datetime as dt
import hashlib
import http.client
import json
import os
import re
import time
import urllib.error
import urllib.request

import generate as g
import autopackage as pack

UTC = dt.timezone.utc
DEST = g.SITE / 'updates' / 'updates.json'


def retry(fn, sleep=time.sleep):
    for delay in (2, 6, None):
        try:
            return fn()
        except urllib.error.HTTPError as error:
            if delay is None or error.code not in (408, 429, 500, 502, 503, 504):
                raise
        except (urllib.error.URLError, ConnectionError, TimeoutError, http.client.IncompleteRead):
            if delay is None:
                raise
        sleep(delay)


def public(repo):
    g.need(re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,99}', repo), 'Invalid release repository')
    for index in range(1, 10001):
        url = f'https://api.github.com/repos/AdamAnomatik/{repo}/releases?per_page=100&page={index}'
        request = urllib.request.Request(url, headers={'Accept': 'application/vnd.github+json'})
        # The runner token is read-only during checks. Never pass it to an asset host.
        if os.getenv('EMDI_API_TOKEN'):
            request.add_unredirected_header('Authorization', 'Bearer ' + os.environ['EMDI_API_TOKEN'])

        def get_page():
            with urllib.request.build_opener(g.SafeRedirect).open(request, timeout=40) as raw:
                g.need(raw.url == url and raw.status == 200, 'Unexpected API redirect')
                return json.load(raw)

        page = retry(get_page)
        g.need(isinstance(page, list), 'Malformed GitHub response')
        yield from (row for row in page if not row['draft'])
        if len(page) < 100:
            return
    raise ValueError('Too many release pages')


def prior(old):
    if old is None:
        return g.read(g.HERE / 'initial-assets.json')
    # Empty lists advertise enrolled applications that have no public versions yet.
    return dict(old, applications={app: rows for app, rows in old['applications'].items() if rows})


def identity(feed):
    # Timestamps are assigned on the signing worker. All release decisions must match exactly.
    data = json.dumps(feed['applications'], ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(data.encode('utf8')).hexdigest()


def ready_releases(repo, old, fetch=public):
    """Keep earlier offers usable while a new primary awaits the packaging worker.

    Never hide removal or mutation of a previously signed package. Missing assets for
    such a release must go through the normal failure / explicit revocation checks.
    """
    known = {(key, row['version']) for key, rows in prior(old)['applications'].items() for row in rows}
    for row in fetch(repo):
        wait = False
        for app, cfg in g.CAT.items():
            prefix = g.prefix(app, cfg)
            if cfg['repo'] != repo or not row['tag_name'].startswith(prefix):
                continue
            ver = row['tag_name'][len(prefix):]
            if (app, ver) in known or cfg.get('notifyOnly') or cfg.get('variants'):
                continue
            if not re.fullmatch(r'\d+\.\d+\.\d+(?:-[a-zA-Z0-9.-]+)?', ver):
                continue
            if g.version(ver) < g.version(cfg['minimum']):
                continue
            if g.CONTROL.get(app+'/'+ver, {}).get('status') in ('paused', 'revoked'):
                continue
            main, update = pack.names(app, ver)
            names = {a['name'] for a in row['assets'] if a['state'] == 'uploaded' and a.get('digest')}
            if cfg['type'] == 'portable-exe' and cfg['file'] in names:
                # Backward compatibility with a previously prepared EXE plus update.
                main = cfg['file']
            if not {main, update} <= names:
                wait = True
                print('Pending release files:', app, ver)
        if not wait:
            yield row


def candidate(old, fetch=public, verify=False, now=None, pair_check=False):
    now = now or dt.datetime.now(UTC).replace(microsecond=0)
    previous = prior(old)
    restricted = g.restrict_previous(old, now) if old else None
    if restricted:
        feed = restricted
    else:
        pairs = pack.PairCheck()
        def check(item, meta, exe):
            if verify:
                if pair_check and not any(x['version'] == meta['version'] for x in
                                          g.read(g.HERE/'initial-assets.json')['applications'].get(meta['id'], [])):
                    return retry(lambda: pairs.verify(item, meta))
                return retry(lambda: g.download(item, meta, exe))
            return None
        feed = g.generate(fetch, check, previous)
        feed['generatedAt'] = now.isoformat()
        feed['expiresAt'] = (now + dt.timedelta(days=10)).isoformat()
        for app in g.CAT:
            feed['applications'].setdefault(app, [])
    g.check_changes(previous, feed)
    if old is None:
        # Connecting the channel may describe existing legacy assets only.
        g.need(prior(feed)['applications'].keys() == previous['applications'].keys(), 'Unexpected first release')
        for app, rows in previous['applications'].items():
            current = feed['applications'][app]
            g.need(len(rows) == len(current) and all(all(r[k] == v for k, v in p.items())
                   for p, r in zip(rows, current)), 'Bootstrap asset changed')
    return feed, bool(restricted)


def needed(old, new, now):
    return not old or old['applications'] != new['applications'] or (
        dt.datetime.fromisoformat(old['expiresAt']) <= now + dt.timedelta(days=4))


def emit(name, value):
    print(name, value, flush=True)
    if os.getenv('GITHUB_OUTPUT'):
        with open(os.environ['GITHUB_OUTPUT'], 'a', encoding='utf8') as f:
            print(f'{name}={value}', file=f)


def confirm(feed, expected):
    g.need(re.fullmatch('[a-f0-9]{64}', expected) and identity(feed) == expected,
           'Releases changed during verification. Retry with current assets.')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('stage', choices=['scan', 'validate', 'render'])
    args = parser.parse_args()
    now = dt.datetime.now(UTC).replace(microsecond=0)
    old = g.verified_previous(DEST)
    feed, restricted = candidate(old, fetch=lambda repo: ready_releases(repo, old),
                                 verify=args.stage == 'validate', now=now, pair_check=True)
    changed = needed(old, feed, now)
    print('Enrolled:', len(feed['applications']), 'With releases:', len(prior(feed)['applications']))
    if args.stage == 'scan':
        emit('changed', str(changed or os.getenv('GITHUB_EVENT_NAME') == 'workflow_dispatch').lower())
        emit('digest', identity(feed))
        return
    confirm(feed, os.environ['EXPECTED_RELEASES'])
    if args.stage == 'validate':
        emit('validated', identity(feed))
        return
    if changed:
        raw = (json.dumps(feed, indent=2, ensure_ascii=False) + '\n').encode('utf8')
        g.need(len(raw) < 4194304 and json.loads(raw) == feed, 'Invalid manifest')
        DEST.parent.mkdir(exist_ok=True)
        DEST.write_bytes(raw)
    if not restricted:
        g.update_site(feed)


if __name__ == '__main__':
    main()
