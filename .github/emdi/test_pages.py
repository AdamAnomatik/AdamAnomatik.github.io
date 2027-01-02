import contextlib
import io
import unittest
import check_pages as p


class PagesTests(unittest.TestCase):
    def setUp(self):
        self.commit = 'a' * 40
        self.built = {'commit': self.commit, 'status': 'built'}
        self.expected = {'updates.json': b'body', 'updates.json.sig': b'signature'}

    def check(self, states, transfer=lambda name, data: data):
        states = list(states)
        with contextlib.redirect_stdout(io.StringIO()):
            p.await_publication(self.commit, self.expected, lambda: states.pop(0), transfer, len(states), lambda seconds: None)

    def test_build_and_bytes(self):
        self.check([{'commit': self.commit, 'status': 'building'}, self.built])

    def test_wrong_commit(self):
        with self.assertRaises(RuntimeError):
            self.check([dict(self.built, commit='b' * 40)])

    def test_error(self):
        with self.assertRaisesRegex(RuntimeError, 'failed to build'):
            self.check([dict(self.built, status='errored')])

    def test_changed_json_or_signature(self):
        for changed in p.NAMES:
            with self.assertRaises(RuntimeError):
                self.check([self.built], lambda n, data: data + b'X' if n == changed else data)

    def test_stale_signature_and_network_retry(self):
        answers = iter([OSError(), b'body', b'stale-signature', b'body', b'signature'])
        def reply(name, data):
            result = next(answers)
            if isinstance(result, OSError):
                raise result
            return result
        self.check([self.built] * 3, reply)

    def test_redirect_policy(self):
        n = p.NAMES[1]
        for host in p.HOSTS:
            self.assertTrue(p.allowed('https://' + host + '/updates/' + n, n))
        for url in ('http://' + p.HOST + '/updates/' + n, 'https://' + p.HOST + '.invalid/updates/' + n,
                    p.BASE + n + '?q=1', p.BASE + n + '#fragment', p.BASE + p.NAMES[0]):
            self.assertFalse(p.allowed(url, n))


if __name__ == '__main__':
    unittest.main()
