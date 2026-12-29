import os
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import team


class Round(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch('builtins.print'))
        base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        here = base / team.LEAD
        self.enterContext(patch.multiple(team, BASE=base, HERE=here))
        self.enterContext(patch.object(Path, 'cwd', return_value=here))
        self.enterContext(patch.dict(os.environ, OPENCODE_SESSION_ID='ses_test'))
        self.enterContext(patch('sys.argv', ['team.py', '--approved']))
        self.enterContext(patch('team.verify'))
        self.enterContext(patch('team.cli', return_value='fake'))
        self.enterContext(patch('team.subprocess.check_output', return_value=b'WRITE'))
        self.info = dict(agent=team.LEAD, location=dict(directory=str(here)))
        self.user = dict(type='user', text=team.APPROVAL, id='msg_1')
        self.plan = team.HEADER + 'Синтетический тест'
        self.prev = dict(type='assistant', agent=team.LEAD, finish='stop',
                         content=[dict(type='text', text=self.plan)])
        self.enterContext(patch('team.api', side_effect=lambda url: self.info if '?' not in url else
                                [dict(type='assistant'), self.user, dict(type='idle'), self.prev]))
        self.calls = []
        self.barrier = threading.Barrier(4, timeout=5)
        self.mock = self.enterContext(patch('team.subprocess.run', side_effect=self.fake))

    def fake(self, cmd, **kw):
        tag = cmd[-1].split()[1].rstrip('.')
        self.calls.append(tag)
        self.assertEqual(kw['cwd'], team.BASE / cmd[-2])
        self.assertTrue(cmd[-1].endswith(self.plan))
        self.assertNotIn('--auto', cmd)
        self.assertEqual(kw['timeout'], 1800)
        if tag.startswith('work:'):
            self.barrier.wait()
        return subprocess.CompletedProcess(cmd, 0, f'Report\nTEAM_OK {tag}\n'.encode(), b'')

    def test_round_and_replay(self):
        team.main()
        self.assertEqual(self.calls[0], 'plan:coordinator')
        self.assertCountEqual(self.calls[1:-1], ['work:'+r for r in team.WORKERS])
        self.assertEqual(self.calls[-1], 'review:coordinator')
        with self.assertRaises(FileExistsError):
            team.main()
        self.assertEqual(len(self.calls), 6)

    def test_invalid_approval(self):
        for obj, change in [(self.user, dict(text='Цитата: '+team.APPROVAL)),
                            (self.user, dict(type='synthetic')), (self.info, dict(parentID='ses_x')),
                            (self.prev, dict(content=[])), (self.info, dict(agent='api'))]:
            with patch.dict(obj, change), self.assertRaises(SystemExit):
                team.main()
        self.mock.assert_not_called()

    def test_concurrent(self):
        (team.BASE / 'running.lock').touch()
        with self.assertRaises(FileExistsError):
            team.main()
        self.mock.assert_not_called()

    def test_false_success(self):
        self.mock.side_effect = None
        self.mock.return_value = subprocess.CompletedProcess([], 0, b'', b'')
        with self.assertRaises(SystemExit):
            team.main()
        self.assertFalse((team.BASE / 'running.lock').exists())
        self.assertEqual(self.mock.call_count, 1)

    def test_timeout_stops_review(self):
        def timeout(cmd, **kw):
            result = self.fake(cmd, **kw)
            if cmd[-2] == 'api':
                raise subprocess.TimeoutExpired(cmd, 1800)
            return result
        self.mock.side_effect = timeout
        with self.assertRaisesRegex(SystemExit, 'api .*TimeoutExpired'):
            team.main()
        self.assertEqual(len(self.calls), 5)
        self.assertTrue((team.BASE / 'running.lock').exists())
