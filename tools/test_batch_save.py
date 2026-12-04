"""Only synthetic pages in a private temporary directory."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from archive import save


class BatchSaveTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.dest = Path(self.temp.name)
        self.a = self.dest / 'a.html'
        self.b = self.dest / 'b.html'
        self.a.write_text('old a')
        self.b.write_text('old b')
        self.pages = {'a.html': 'new a', 'b.html': 'new b'}

    def fail_replace(self, target):
        replace = os.replace

        def call(src, dst):
            if Path(dst) == target:
                raise OSError('synthetic install failure')
            return replace(src, dst)
        return patch('os.replace', side_effect=call)

    def test_second_failure_restores_first_page(self):
        with self.fail_replace(self.b), self.assertRaises(OSError):
            save(self.dest, self.pages)
        self.assertEqual(self.a.read_text(), 'old a')
        self.assertEqual(self.b.read_text(), 'old b')

    def test_failure_removes_newly_created_page(self):
        self.a.unlink()
        with self.fail_replace(self.b), self.assertRaises(OSError):
            save(self.dest, self.pages)
        self.assertFalse(self.a.exists())
        self.assertEqual(self.b.read_text(), 'old b')

    def interrupt_after_first(self):
        import subprocess
        import sys
        script = """
from pathlib import Path
import os, sys
from archive import save
dest = Path(sys.argv[1])
replace = os.replace
def interrupt(src, dst):
    replace(src, dst)
    if Path(dst) == dest / 'a.html':
        os._exit(73)
os.replace = interrupt
save(dest, {'a.html': 'new a', 'b.html': 'new b'})
"""
        result = subprocess.run([sys.executable, '-B', '-c', script, str(self.dest)],
                                cwd=Path(__file__).resolve().parent, timeout=5)
        self.assertEqual(result.returncode, 73)
        self.assertEqual((self.a.read_text(), self.b.read_text()), ('new a', 'old b'))

    def test_restart_resumes_rollback_then_recovery_is_idempotent(self):
        self.interrupt_after_first()
        save(self.dest, {})
        save(self.dest, {})
        self.assertEqual((self.a.read_text(), self.b.read_text()), ('old a', 'old b'))
        self.assertFalse((self.dest / '.archive-state' / 'pending').exists())

    def test_conflict_blocks_next_batch_preserves_other_editor_and_journal(self):
        self.interrupt_after_first()
        self.a.write_text('independent correction')
        with self.assertRaisesRegex(OSError, 'Recovery pending.*a.html'):
            save(self.dest, {'c.html': 'next'})
        self.assertEqual(self.a.read_text(), 'independent correction')
        self.assertFalse((self.dest / 'c.html').exists())
        self.assertTrue((self.dest / '.archive-state/pending/manifest.json').is_file())
        self.a.write_text('old a')  # operator restores an acknowledged baseline
        save(self.dest, {'c.html': 'next'})
        self.assertEqual((self.a.read_text(), self.b.read_text()), ('old a', 'old b'))
        self.assertEqual((self.dest / 'c.html').read_text(), 'next')

    def test_failed_rollback_retains_original_evidence_for_retry(self):
        self.interrupt_after_first()
        with self.fail_replace(self.a), self.assertRaisesRegex(OSError, 'Recovery pending.*a.html'):
            save(self.dest, {})
        self.assertEqual(self.a.read_text(), 'new a')
        save(self.dest, {})
        self.assertEqual(self.a.read_text(), 'old a')

    def test_new_failure_after_previous_recovery_can_also_roll_back(self):
        self.interrupt_after_first()
        with self.fail_replace(self.b), self.assertRaises(OSError):
            save(self.dest, self.pages)
        self.assertEqual((self.a.read_text(), self.b.read_text()), ('old a', 'old b'))
        self.assertFalse((self.dest / '.archive-state/pending').exists())

    def test_overlapping_writers_commit_serial_batches(self):
        import threading
        from concurrent.futures import ThreadPoolExecutor
        from contextlib import contextmanager
        import batch_save

        first_page = threading.Event()
        allow_first = threading.Event()
        second_waiting = threading.Event()
        second_entered = threading.Event()
        replace = os.replace
        writer = batch_save._writer

        @contextmanager
        def watched_lock(state):
            is_second = first_page.is_set()
            if is_second:
                second_waiting.set()
            with writer(state):
                if is_second:
                    second_entered.set()
                yield

        def pause_first(src, dst):
            replace(src, dst)
            if Path(dst) == self.a and not first_page.is_set():
                first_page.set()
                if not allow_first.wait(5):
                    raise TimeoutError('test first writer did not resume')

        with patch('os.replace', side_effect=pause_first), patch.object(batch_save, '_writer', watched_lock):
            with ThreadPoolExecutor(max_workers=2) as workers:
                first = workers.submit(save, self.dest, self.pages)
                try:
                    self.assertTrue(first_page.wait(3))
                    second = workers.submit(save, self.dest, {'a.html': 'next a', 'b.html': 'next b'})
                    self.assertTrue(second_waiting.wait(3))
                    self.assertFalse(second_entered.wait(0.1))
                finally:
                    allow_first.set()
                first.result(timeout=3)
                second.result(timeout=3)
        self.assertEqual((self.a.read_text(), self.b.read_text()), ('next a', 'next b'))
        self.assertFalse((self.dest / '.archive-state/pending').exists())

    def test_changed_installed_page_is_reported_even_if_last_install_succeeds(self):
        replace = os.replace

        def concurrent_edit(src, dst):
            replace(src, dst)
            if Path(dst) == self.b:
                self.a.write_text('separate edit')
        with patch('os.replace', side_effect=concurrent_edit), self.assertRaisesRegex(OSError, 'Recovery pending.*a.html'):
            save(self.dest, self.pages)
        self.assertEqual((self.a.read_text(), self.b.read_text()), ('separate edit', 'old b'))
        self.assertTrue((self.dest / '.archive-state/pending').exists())
