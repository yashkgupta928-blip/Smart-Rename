import threading
import time
import unittest
from unittest import mock

from smartrename import config, history, watcher
from tests.helpers import MockServer, TempEnv


class WatcherBase(TempEnv):
    def watch(self, folder=None, **watch):
        cfg = config.load()
        cfg["watch"].update(settle_seconds=0, **watch)
        config.set_watch(cfg, folder or self.work, True)
        config.save(cfg)

    def settle(self, w, times=3):
        return sum(w.cycle() for _ in range(times))


class Cycle(WatcherBase):
    def test_new_files_are_renamed_and_old_ones_are_left_alone(self):
        self.touch("Old.Film.1999.1080p.BluRay.mkv")
        time.sleep(0.05)
        self.watch()
        self.touch("New.Movie.2020.1080p.WEB.mkv")
        self.settle(watcher.Watcher())
        self.assertEqual(self.listing(), ["New Movie (2020).mkv", "Old.Film.1999.1080p.BluRay.mkv"])

    def test_a_folder_that_is_switched_off_is_ignored(self):
        self.watch()
        cfg = config.load()
        config.set_watch(cfg, self.work, False)
        config.save(cfg)
        self.touch("New.Movie.2020.1080p.WEB.mkv")
        self.settle(watcher.Watcher())
        self.assertEqual(self.listing(), ["New.Movie.2020.1080p.WEB.mkv"])

    def test_half_downloaded_files_wait_until_they_finish(self):
        self.watch()
        part = self.touch("Show.Name.S02E03.720p.HDTV.mkv.part")
        w = watcher.Watcher()
        self.settle(w)
        self.assertEqual(self.listing(), ["Show.Name.S02E03.720p.HDTV.mkv.part"])
        part.rename(self.work / "Show.Name.S02E03.720p.HDTV.mkv")
        self.settle(w)
        self.assertEqual(self.listing(), ["Show Name - S02E03.mkv"])

    def test_a_growing_file_is_left_until_it_stops(self):
        cfg = config.load()
        cfg["watch"].update(settle_seconds=30)
        config.set_watch(cfg, self.work, True)
        config.save(cfg)
        self.touch("Grow.Film.2021.1080p.WEB.mkv")
        w = watcher.Watcher()
        self.assertEqual(self.settle(w), 0)  # not settled for 30 seconds yet
        self.assertEqual(self.listing(), ["Grow.Film.2021.1080p.WEB.mkv"])

    def test_guesses_are_left_alone_unless_allowed(self):
        self.watch()
        self.pdf("a.pdf", [(24, "Annual Results 2026"), (11, "body text goes here for a while")])
        w = watcher.Watcher()
        self.settle(w)
        self.assertEqual(self.listing(), ["a.pdf"])
        self.assertIn("only a guess", watcher.log_tail())
        w2 = watcher.Watcher()
        cfg = config.load()
        cfg["watch"]["allow_guesses"] = True
        config.save(cfg)
        self.settle(w2)
        self.assertEqual(self.listing(), ["Annual Results 2026.pdf"])

    def test_batches_can_be_undone_and_say_where_they_came_from(self):
        self.watch()
        self.touch("New.Movie.2020.1080p.WEB.mkv")
        self.settle(watcher.Watcher())
        self.assertEqual(history.describe_last()["source"], "watcher")
        history.undo_last()
        self.assertEqual(self.listing(), ["New.Movie.2020.1080p.WEB.mkv"])

    def test_subfolders_when_asked(self):
        cfg = config.load()
        cfg["watch"]["settle_seconds"] = 0
        config.set_watch(cfg, self.work, True, recursive=True)
        config.save(cfg)
        self.touch("sub/New.Movie.2020.1080p.WEB.mkv")
        self.settle(watcher.Watcher())
        self.assertEqual(self.listing(), ["sub/New Movie (2020).mkv"])

    def test_organizing_applies_to_watched_files_too(self):
        cfg = config.load()
        cfg["organize"]["enabled"] = True
        config.save(cfg)
        self.watch()
        self.mp3("a.mp3", title="T", artist="A", album="B")
        self.settle(watcher.Watcher())
        self.assertEqual(self.listing(), ["A/B/A - T.mp3"])


class Subtitles(WatcherBase):
    def test_a_subtitle_that_arrives_after_its_video_is_renamed_too(self):
        self.watch()
        self.touch("New.Movie.2020.1080p.WEB.mkv")
        w = watcher.Watcher()
        self.settle(w)
        self.assertEqual(self.listing(), ["New Movie (2020).mkv"])
        self.touch("New.Movie.2020.1080p.WEB.en.srt")
        self.settle(w)
        self.assertEqual(self.listing(), ["New Movie (2020).en.srt", "New Movie (2020).mkv"])

    def test_a_subtitle_for_an_unknown_video_is_left_alone(self):
        self.watch()
        self.touch("Other.Movie.2020.1080p.WEB.srt")
        self.settle(watcher.Watcher())
        self.assertEqual(self.listing(), ["Other.Movie.2020.1080p.WEB.srt"])


class Efficiency(WatcherBase):
    def test_an_unchanged_folder_is_not_listed_again(self):
        self.watch()
        self.touch("New.Movie.2020.1080p.WEB.mkv")
        w = watcher.Watcher()
        self.settle(w, 4)
        calls = []
        real = watcher.Watcher.files_in
        with mock.patch.object(watcher.Watcher, "files_in", side_effect=lambda *a: calls.append(1) or real(*a)):
            self.settle(w, 5)
        self.assertEqual(calls, [])

    def test_inotify_wakes_on_a_change(self):
        notifier = watcher.Inotify.create()
        if notifier is None:
            self.skipTest("inotify is not available here")
        self.addCleanup(notifier.close)
        notifier.watch(self.work, False)
        self.assertFalse(notifier.wait(0.05))
        self.touch("x.mkv")
        self.assertTrue(notifier.wait(2))

    def test_the_running_watcher_reacts_to_a_new_file(self):
        cfg = config.load()
        cfg["watch"].update(settle_seconds=0.3, poll_seconds=2)
        config.set_watch(cfg, self.work, True)
        config.save(cfg)
        w = watcher.Watcher()
        th = threading.Thread(target=w.run, daemon=True)
        th.start()
        self.addCleanup(lambda: (w.stop.set(), th.join(5)))
        time.sleep(0.5)
        self.touch("New.Movie.2020.1080p.WEB.mkv")
        deadline = time.time() + 10
        while time.time() < deadline and "New Movie (2020).mkv" not in self.listing():
            time.sleep(0.1)
        self.assertEqual(self.listing(), ["New Movie (2020).mkv"])


class WatcherAi(WatcherBase):
    def setUp(self):
        super().setUp()
        self.srv = MockServer(lambda *a: (200, {"content": [{"type": "text", "text": "Sunset over the harbour"}]}, None))
        self.addCleanup(self.srv.close)

    def setup_ai(self, use_ai, allow):
        cfg = config.load()
        cfg["ai"].update(enabled=True, api_key="k", base_url=self.srv.url, model="m")
        cfg["watch"].update(settle_seconds=0, use_ai=use_ai, allow_guesses=allow)
        config.set_watch(cfg, self.work, True)
        config.save(cfg)

    def test_not_used_unless_both_switches_are_on(self):
        self.setup_ai(use_ai=True, allow=False)
        self.jpg("shot.png")
        self.settle(watcher.Watcher())
        self.assertEqual(self.srv.requests, [])
        self.assertEqual(self.listing(), ["shot.png"])

    def test_used_when_allowed(self):
        self.setup_ai(use_ai=True, allow=True)
        self.jpg("shot.png")
        self.settle(watcher.Watcher())
        self.assertEqual(self.listing(), ["Sunset over the harbour.png"])


class Control(TempEnv):
    def test_only_one_watcher_at_a_time(self):
        self.assertIsNone(watcher.running_pid())
        first = watcher.Lock()
        self.assertTrue(first.acquire())
        self.assertFalse(watcher.Lock().acquire())
        self.assertGreater(watcher.running_pid(), 0)
        first.release()
        self.assertIsNone(watcher.running_pid())

    def test_the_window_watcher_starts_and_stops(self):
        bg = watcher.Background()
        self.assertTrue(bg.start())
        self.assertTrue(bg.running)
        self.assertFalse(watcher.Background().start())
        bg.stop()
        self.assertFalse(bg.running)
        self.assertIsNone(watcher.running_pid())

    def test_autostart_file(self):
        watcher.set_autostart(True)
        text = watcher.autostart_file().read_text()
        self.assertIn("smartrename.watcher run --quiet", text)
        self.assertTrue(watcher.autostart_enabled())
        watcher.set_autostart(False)
        self.assertFalse(watcher.autostart_enabled())

    def test_command_line_folder_management(self):
        self.assertEqual(watcher.main(["add", str(self.work)]), 0)
        self.assertTrue(config.is_watched(config.load(), self.work))
        watcher.main(["off", str(self.work)])
        self.assertFalse(config.is_watched(config.load(), self.work))
        watcher.main(["on", str(self.work)])
        self.assertTrue(config.is_watched(config.load(), self.work))
        watcher.main(["remove", str(self.work)])
        self.assertIsNone(config.find_watch(config.load(), self.work))
        self.assertEqual(watcher.main(["add", str(self.work / "nope")]), 1)
        self.assertEqual(watcher.main(["on", str(self.work)]), 1)

    def test_it_will_not_watch_subfolders_of_a_system_folder(self):
        watcher.main(["add", "/usr", "-r"])
        self.assertFalse(config.find_watch(config.load(), "/usr")["recursive"])


if __name__ == "__main__":
    unittest.main()
