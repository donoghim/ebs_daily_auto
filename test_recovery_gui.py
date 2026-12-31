import os
import queue
import tempfile
import threading
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from recovery_gui import MANUAL_LOGIN_PROMPT, parse_range, run_command


class RecoveryGuiTests(unittest.TestCase):
    def test_normalizes_kst_range_and_rejects_bad_dates(self):
        self.assertEqual(parse_range(' 260701 ', '20260717'), (date(2026, 7, 1), date(2026, 7, 17)))
        self.assertEqual(parse_range('2026-07-01', '260701'), (date(2026, 7, 1), date(2026, 7, 1)))
        for start, end in [('260229', '260301'), ('260702', '260701'), ('', '260701')]:
            with self.subTest(start=start, end=end), self.assertRaises(ValueError):
                parse_range(start, end)

    def test_child_login_handshake_exit_code_and_log_redaction(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'child.py').write_text(
                'import sys\n'
                'print("ID: fake-login-identifier")\n'
                f'print({MANUAL_LOGIN_PROMPT!r})\n'
                'sys.exit(0 if sys.stdin.readline() == "\\n" else 1)\n',
                encoding='utf-8',
            )
            for confirm in (True, False):
                with self.subTest(confirm=confirm), patch('recovery_gui.ROOT', root), patch.dict(
                    os.environ, {'EBS_USERNAME': 'fake-login-identifier'}
                ):
                    events = queue.Queue()
                    worker = threading.Thread(target=run_command, args=(['child.py'], events), daemon=True)
                    worker.start()
                    log_event = events.get(timeout=5)
                    kind, stream = events.get(timeout=5)
                    self.assertEqual(kind, 'login')
                    with stream:
                        if confirm:
                            stream.write('\n')
                    self.assertEqual(events.get(timeout=5), ('exit', 0 if confirm else 1))
                    worker.join(timeout=5)
                    self.assertFalse(worker.is_alive())
                    self.assertEqual(log_event, ('log', 'ID: [숨김]\n'))
