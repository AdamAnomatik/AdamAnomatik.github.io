"""Verify the Pages build and both public files after a release. No uploads or output of tokens."""
import datetime
import hashlib
import json
import pathlib
import re
import subprocess
import time
import urllib.parse
import urllib.request

HERE = pathlib.Path(__file__).resolve().parent
SITE = HERE.parents[1]
REPO = 'AdamAnomatik/AdamAnomatik.github.io'
HOST = 'adamanomatik.github.io'
BASE = 'https://' + HOST + '/updates/'
NAMES = ('updates.json', 'updates.json.sig')
HOSTS = {HOST, 'emdisoftware.com', 'www.emdisoftware.com'}


def allowed(url, name):
    parts = urllib.parse.urlsplit(url)
    return (name in NAMES and parts.scheme == 'https' and parts.netloc.lower() in HOSTS
            and parts.path == '/updates/' + name and not parts.query and not parts.fragment)


class PageRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        name = urllib.parse.urlsplit(req.full_url).path.rsplit('/', 1)[-1]
        if not allowed(newurl, name):
            raise ValueError('Refused unexpected Pages redirect')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch(name, expected):
    if not allowed(BASE + name, name):
        raise ValueError('Invalid file name')
    request = urllib.request.Request(BASE + name, headers={'Cache-Control': 'no-cache', 'Accept-Encoding': 'identity'})
    with urllib.request.build_opener(PageRedirect).open(request, timeout=12) as response:
        if response.status != 200 or not allowed(response.url, name):
            raise ValueError('Invalid Pages response')
        return response.read(len(expected) + 1)


def latest():
    raw = subprocess.check_output(['gh', 'api', 'repos/' + REPO + '/pages/builds/latest'],
                                  timeout=15, stderr=subprocess.DEVNULL)
    return json.loads(raw)


def await_publication(commit, expected, build=latest, download=fetch, attempts=24, sleep=time.sleep):
    if not re.fullmatch('[a-f0-9]{40}', commit) or set(expected) != set(NAMES):
        raise ValueError('Incomplete release identity')
    for count in range(attempts):
        try:
            state = build()
            if state.get('commit') == commit and state.get('status') == 'errored':
                raise RuntimeError('GitHub Pages failed to build the signed release')
            if state.get('commit') == commit and state.get('status') == 'built':
                for name in NAMES:
                    if download(name, expected[name]) != expected[name]:
                        break
                else:
                    print('Verified public JSON and detached signature', commit,
                          hashlib.sha256(expected['updates.json']).hexdigest(), flush=True)
                    return
        except (OSError, subprocess.SubprocessError, json.JSONDecodeError):
            pass
        if count + 1 < attempts:
            sleep(10)
    raise RuntimeError('Pages has not served the expected signed pair. Check build, DNS and caching.')


def main():
    directory = SITE / 'updates'
    subprocess.run(['node', str(HERE / 'sign.cjs'), str(directory / NAMES[0]), str(HERE / 'public.pem'), 'verify'], check=True)
    commit = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=SITE, text=True).strip()
    expected = {name: (directory / name).read_bytes() for name in NAMES}
    for name in NAMES:
        if subprocess.check_output(['git', 'show', commit + ':updates/' + name], cwd=SITE) != expected[name]:
            raise RuntimeError('Signed local file differs from committed bytes')
    await_publication(commit, expected)
    now = datetime.datetime.now(datetime.timezone.utc)
    feed = json.loads(expected[NAMES[0]])
    if not datetime.datetime.fromisoformat(feed['generatedAt']) <= now < datetime.datetime.fromisoformat(feed['expiresAt']):
        raise RuntimeError('Published manifest is outside its validity interval')


if __name__ == '__main__':
    main()
