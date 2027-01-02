import datetime as dt
import unittest
import urllib.error
from unittest.mock import patch, Mock

import channel as c
import generate as g


class Channel(unittest.TestCase):
    def setUp(self):
        self.now = dt.datetime(2027, 1, 1, tzinfo=c.UTC)
        self.rows = {x['repo']: [] for x in g.CAT.values()}
        for app, releases in g.read(g.HERE/'initial-assets.json')['applications'].items():
            for record in releases:
                config = g.CAT[app]
                self.rows[config['repo']].append(self.release(app, record['version'], record['assets']))
        self.current, _ = c.candidate(None, self.rows.__getitem__, now=self.now)
        self.next = self.now + dt.timedelta(hours=1)

    def release(self, app, version, assets=None):
        config = g.CAT[app]
        tag = g.prefix(app, config) + version
        root = 'https://github.com/AdamAnomatik/' + config['repo'] + '/releases/'
        if assets is None:
            names = [config['file'].format(v=version),
                     f"{app}-{version}-{config.get('kind','installed')}-x64.emdi.zip"]
            assets = [dict(fileName=name, fileSize=42, sha256='d'*64,
                           downloadUrl=root+'download/'+tag+'/'+name) for name in names]
        return dict(tag_name=tag, draft=False, published_at=self.now.isoformat(), html_url=root+'tag/'+tag,
                    prerelease=False, body='New version', assets=[dict(name=a['fileName'], state='uploaded',
                    size=a['fileSize'], digest='sha256:'+a['sha256'], browser_download_url=a['downloadUrl']) for a in assets])

    def test_idle_renewal_and_optional(self):
        again, _ = c.candidate(self.current, self.rows.__getitem__, now=self.next)
        self.assertEqual(len(again['applications']), len(g.CAT))
        self.assertEqual(sum(not r for r in again['applications'].values()), 5)
        self.assertFalse(c.needed(self.current, again, self.next))
        self.assertTrue(c.needed(self.current, again, self.next + dt.timedelta(days=7)))
        c.confirm(again, c.identity(self.current))

    def test_new_release_for_every_app_and_drafts(self):
        for app, cfg in g.CAT.items():
            raw = self.release(app, '90.1.1')
            raw['draft'] = True
            rows = self.rows[cfg['repo']]
            rows.append(raw)
            draft, _ = c.candidate(self.current, self.rows.__getitem__, now=self.next)
            self.assertFalse(c.needed(self.current, draft, self.next))
            raw['draft'] = False
            new, _ = c.candidate(self.current, self.rows.__getitem__, now=self.next)
            self.assertEqual(new['applications'][app][0]['version'], '90.1.1')
            self.assertTrue(c.needed(self.current, new, self.next))
            with self.assertRaises(ValueError):
                c.candidate(None, self.rows.__getitem__, now=self.next)
            with self.assertRaises(ValueError):
                c.confirm(new, c.identity(self.current))
            raw['assets'].pop()
            with self.assertRaises(ValueError):
                c.candidate(self.current, self.rows.__getitem__, now=self.next)
            rows.pop()

    def test_full_validation_and_failed_download(self):
        with patch.object(g, 'download', return_value=('exe', None)) as check:
            validated, _ = c.candidate(self.current, self.rows.__getitem__, True, self.next)
            c.confirm(validated, c.identity(self.current))
            self.assertEqual(check.call_count, 9)
            check.side_effect = ValueError('Hash mismatch')
            with self.assertRaisesRegex(ValueError, 'Hash mismatch'):
                c.candidate(self.current, self.rows.__getitem__, True, self.next)

    def test_offline_emergency(self):
        with patch.object(g, 'CONTROL', {'simplpdf/1.0.0': {'status':'paused'}}):
            feed, restricted = c.candidate(self.current, Mock(side_effect=AssertionError), True, self.next)
        self.assertTrue(restricted)
        self.assertEqual(feed['expiresAt'], self.current['expiresAt'])
        self.assertEqual(feed['applications']['simplpdf'][0]['assets'], [])

    def test_retry(self):
        request = Mock(side_effect=[TimeoutError(), ConnectionError(), 'ok'])
        self.assertEqual(c.retry(request, lambda _: None), 'ok')
        bad = Mock(side_effect=urllib.error.HTTPError('https://api.github.com', 404, 'missing', {}, None))
        with self.assertRaises(urllib.error.HTTPError):
            c.retry(bad, lambda _: None)
        bad.assert_called_once()


if __name__ == '__main__':
    unittest.main()
