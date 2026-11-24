"""Actual Win32 no-delete directory guards, confined to disposable workspace paths."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

TEST_TEMP = Path(__file__).resolve().parent.parent / ".tmp"
TEST_TEMP.mkdir(exist_ok=True)


class SetupDirectoryPinTests(TestCase):
    def test_directory_and_writable_ancestor_cannot_be_renamed_while_pinned(self):
        import win32con
        import win32file
        with TemporaryDirectory(dir=TEST_TEMP) as name:
            root = Path(name)
            parent, child = root / "user-writable-parent", root / "user-writable-parent" / "secured-payload"
            child.mkdir(parents=True)
            (child / "fixture.txt").write_text("installer-fixture")
            handles = []
            try:
                for directory in (parent, child):
                    handles.append(win32file.CreateFile(str(directory), win32con.GENERIC_READ,
                        win32con.FILE_SHARE_READ | win32con.FILE_SHARE_WRITE, None, win32con.OPEN_EXISTING,
                        0x02200000, None))  # BACKUP_SEMANTICS | OPEN_REPARSE_POINT
                with self.assertRaises(OSError):
                    child.rename(parent / "replaced-payload")
                with self.assertRaises(OSError):
                    parent.rename(root / "replaced-ancestor")
                # Payload contents remain usable while rename/delete is denied.
                self.assertEqual((child / "fixture.txt").read_text(), "installer-fixture")
            finally:
                for handle in reversed(handles):
                    handle.Close()
            child.rename(parent / "renamed-after-close")
            parent.rename(root / "ancestor-after-close")
            self.assertTrue((root / "ancestor-after-close" / "renamed-after-close" / "fixture.txt").exists())
