import errno
import os
import stat
import time
import unittest
from unittest import mock

from smartrename import util
from tests.helpers import TempEnv


class SafeRename(TempEnv):
    def test_renames(self):
        a, b = self.touch("a.txt"), self.work / "b.txt"
        util.safe_rename(a, b)
        self.assertFalse(a.exists())
        self.assertTrue(b.exists())

    def test_never_replaces_an_existing_file(self):
        a, b = self.work / "a.txt", self.work / "b.txt"
        a.write_text("mine")
        b.write_text("theirs")
        with self.assertRaises(FileExistsError):
            util.safe_rename(a, b)
        self.assertEqual(b.read_text(), "theirs")
        self.assertEqual(a.read_text(), "mine")

    def test_falls_back_when_the_disk_has_no_hard_links(self):
        a, b = self.touch("a.txt"), self.work / "b.txt"
        with mock.patch("os.link", side_effect=OSError(errno.EPERM, "no links")):
            util.safe_rename(a, b)
        self.assertTrue(b.exists() and not a.exists())

    def test_does_not_leave_a_duplicate_if_the_old_name_cannot_be_removed(self):
        a, b = self.touch("a.txt"), self.work / "b.txt"
        real_unlink = os.unlink

        def flaky(path, *args, **kwargs):
            if os.fspath(path) == os.fspath(a):
                raise PermissionError(errno.EACCES, "no")
            return real_unlink(path, *args, **kwargs)

        with mock.patch("os.unlink", side_effect=flaky):
            with self.assertRaises(PermissionError):
                util.safe_rename(a, b)
        self.assertTrue(a.exists() and not b.exists())


class AtomicWrite(TempEnv):
    def test_private_file_is_never_world_readable(self):
        p = self.work / "secret.json"
        util.atomic_write(p, "{}", mode=0o600)
        self.assertEqual(stat.S_IMODE(p.stat().st_mode), 0o600)
        self.assertEqual(p.read_text(), "{}")

    def test_leaves_no_temporary_files(self):
        util.atomic_write(self.work / "x.txt", "hello")
        self.assertEqual([p.name for p in self.work.iterdir()], ["x.txt"])

    def test_replaces_an_existing_file(self):
        p = self.work / "x.txt"
        util.atomic_write(p, "one")
        util.atomic_write(p, "two")
        self.assertEqual(p.read_text(), "two")


class SystemFolders(TempEnv):
    def test_system_folders(self):
        for p in ("/", "/usr", "/usr/share/doc", "/etc", "/var/lib", "/proc"):
            self.assertTrue(util.is_system_folder(p), p)

    def test_normal_folders(self):
        for p in (str(self.work), "/tmp", "/home", "/media/someone/USB", "/run/media/someone/USB"):
            self.assertFalse(util.is_system_folder(p), p)


class DiskCacheTests(TempEnv):
    def make(self, **kw):
        return util.DiskCache(lambda: self.work / "c.json", **kw)

    def test_remembers_and_persists(self):
        c = self.make()
        c.put("a", [1, 2])
        c.flush()
        self.assertEqual(self.make().get("a"), [1, 2])

    def test_missing_key(self):
        self.assertIs(self.make().get("nope"), util.MISS)

    def test_old_entries_expire_and_misses_expire_sooner(self):
        c = self.make(ttl=100, miss_ttl=10)
        c.put("hit", "x")
        c.put("miss", None)
        with mock.patch("time.time", return_value=time.time() + 50):
            self.assertEqual(c.get("hit"), "x")
            self.assertIs(c.get("miss"), util.MISS)
        with mock.patch("time.time", return_value=time.time() + 500):
            self.assertIs(c.get("hit"), util.MISS)

    def test_oldest_entries_go_first(self):
        c = self.make(max_entries=3)
        for i in range(5):
            c.put(str(i), i)
        self.assertIs(c.get("0"), util.MISS)
        self.assertEqual(c.get("4"), 4)

    def test_damaged_file_is_ignored(self):
        (self.work / "c.json").write_text("{not json")
        self.assertIs(self.make().get("a"), util.MISS)


if __name__ == "__main__":
    unittest.main()
