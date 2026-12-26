"""Tests that drive the real window. They are skipped when there is no screen to open it on."""
import time
import unittest
from unittest import mock

try:
    import tkinter as tk
    from tkinter import messagebox
except ImportError:  # pragma: no cover
    tk = None

from smartrename import config, gui, handlers, lookup, watcher
from tests.helpers import MockServer, TempEnv


def open_root():
    if tk is None:
        raise unittest.SkipTest("tkinter is not installed")
    try:
        from tkinterdnd2 import TkinterDnD

        return TkinterDnD.Tk()
    except Exception:
        try:
            return tk.Tk()
        except tk.TclError:
            raise unittest.SkipTest("no screen to open a window on")


class GuiBase(TempEnv):
    def setUp(self):
        super().setUp()
        self.root = open_root()
        self.shown = []
        self.answers = {"askyesno": True, "askyesnocancel": True}
        for name in ("askyesno", "askyesnocancel"):
            p = mock.patch.object(messagebox, name, side_effect=lambda t, m, _n=name, **k: (self.shown.append(m), self.answers[_n])[1])
            p.start()
            self.addCleanup(p.stop)
        for name in ("showinfo", "showwarning"):
            p = mock.patch.object(messagebox, name, side_effect=lambda t, m, **k: self.shown.append(m))
            p.start()
            self.addCleanup(p.stop)
        self.apps = []

    def tearDown(self):
        for app in self.apps:
            app.shutdown()
            app.bg.stop()
        self.pump(timeout=0.2)
        try:
            self.root.destroy()
        except tk.TclError:
            pass
        super().tearDown()

    def app(self, start=None, **kw):
        a = gui.App(self.root, str(start or self.work), **kw)
        self.apps.append(a)
        self.pump(timeout=0.15)
        return a

    def pump(self, until=lambda: False, timeout=10):
        end = time.time() + timeout
        while time.time() < end:
            self.root.update()
            time.sleep(0.01)
            if until():
                break
        for _ in range(5):
            self.root.update()

    def scan(self, app):
        app.scan()
        self.pump(lambda: not app.scanning)

    def names(self, app):
        return {r.src.name: (r.dst.name if r.dst else None) for r in app.rows}


class NoAutomaticScanning(GuiBase):
    def test_opening_the_app_does_not_scan(self):
        self.touch("Inception.2010.1080p.BluRay.mkv")
        app = self.app()
        self.pump(timeout=0.5)
        self.assertEqual((app.rows, app.scanning), ([], False))
        self.assertIn("Press Scan", app.status.get())
        self.assertNotIn("disabled", app.scan_btn.state())
        self.assertIn("disabled", app.cancel_btn.state())

    def test_choosing_a_folder_does_not_scan(self):
        self.touch("sub/Inception.2010.1080p.BluRay.mkv")
        app = self.app()
        app.go(self.work / "sub")
        self.pump(timeout=0.5)
        self.assertEqual((app.rows, app.scanning), ([], False))
        self.assertIn("Press Scan", app.status.get())

    def test_changing_options_does_not_scan(self):
        self.touch("Inception.2010.1080p.BluRay.mkv")
        app = self.app()
        app.recursive.set(True)
        app.options_changed()
        app.kind_vars["music"].set(False)
        app.kinds_changed()
        self.pump(timeout=0.4)
        self.assertEqual((app.rows, app.scanning), ([], False))

    def test_dropping_files_does_not_scan(self):
        f = self.touch("Inception.2010.1080p.BluRay.mkv")
        app = self.app()
        ev = mock.Mock(data="{%s}" % f, action="copy")
        app.on_drop(ev)
        self.pump(timeout=0.4)
        self.assertEqual((app.rows, app.scanning), ([], False))
        self.scan(app)
        self.assertEqual(self.names(app), {f.name: "Inception (2010).mkv"})

    def test_renaming_and_undoing_do_not_start_a_scan(self):
        self.touch("Inception.2010.1080p.BluRay.mkv")
        app = self.app()
        self.scan(app)
        app.rename()
        self.pump(timeout=0.3)
        self.assertFalse(app.scanning)
        app.undo()
        self.pump(timeout=0.3)
        self.assertEqual((app.scanning, app.rows), (False, []))

    def test_saving_settings_does_not_scan(self):
        self.touch("Inception.2010.1080p.BluRay.mkv")
        app = self.app()
        self.scan(app)
        dlg = gui.SettingsDialog(app)
        dlg.save()
        self.pump(timeout=0.3)
        self.assertEqual((app.scanning, app.rows), (False, []))


class Scanning(GuiBase):
    def test_scan_button_fills_the_table(self):
        self.touch("Inception.2010.1080p.BluRay.mkv", "notes.txt")
        self.mp3("a.mp3", title="T", artist="A")
        app = self.app()
        self.scan(app)
        self.assertEqual(self.names(app), {"Inception.2010.1080p.BluRay.mkv": "Inception (2010).mkv", "a.mp3": "A - T.mp3"})
        self.assertIn("2 to rename", app.status.get())
        self.assertIn("1 other file ignored", app.status.get())
        self.assertEqual(len(app.table.get_children()), 2)
        self.assertEqual(app.rename_btn.cget("text"), "Rename 2 files")

    def test_cancel_stops_a_scan_and_keeps_what_was_found(self):
        for i in range(60):
            self.touch(f"Movie.Number.{i}.2010.1080p.BluRay.mkv")
        slow = handlers.HANDLERS["video"]
        self.addCleanup(handlers.HANDLERS.__setitem__, "video", slow)
        handlers.HANDLERS["video"] = lambda f, c: (time.sleep(0.04), slow(f, c))[1]
        app = self.app()
        app.scan()
        self.pump(lambda: len(app.rows) >= 3)
        self.assertTrue(app.scanning)
        self.assertNotIn("disabled", app.cancel_btn.state())
        self.assertIn("disabled", app.scan_btn.state())
        app.stop_scan()
        self.pump(lambda: not app.scanning)
        self.assertTrue(3 <= len(app.rows) < 60)
        self.assertTrue(app.status.get().startswith("Cancelled"))
        self.assertNotIn("disabled", app.scan_btn.state())
        self.assertIn("disabled", app.cancel_btn.state())

    def test_going_to_another_folder_during_a_scan_cancels_it_first(self):
        for i in range(60):
            self.touch(f"Movie.Number.{i}.2010.1080p.BluRay.mkv")
        (self.work / "other").mkdir()
        slow = handlers.HANDLERS["video"]
        self.addCleanup(handlers.HANDLERS.__setitem__, "video", slow)
        handlers.HANDLERS["video"] = lambda f, c: (time.sleep(0.04), slow(f, c))[1]
        app = self.app()
        app.scan()
        self.pump(lambda: len(app.rows) >= 2)
        app.go(self.work / "other")
        self.pump(lambda: not app.scanning and app.current.name == "other")
        self.assertEqual((app.current.name, app.rows, app.scanning), ("other", [], False))

    def test_a_second_scan_is_ignored_while_one_runs(self):
        self.touch("Inception.2010.1080p.BluRay.mkv")
        app = self.app()
        app.scan()
        app.scan()
        self.pump(lambda: not app.scanning)
        self.assertEqual(len(app.rows), 1)

    def test_unticking_a_type_only_changes_the_view(self):
        self.touch("Inception.2010.1080p.BluRay.mkv")
        self.mp3("a.mp3", title="T", artist="A")
        app = self.app()
        self.scan(app)
        calls = []
        for kind, fn in dict(handlers.HANDLERS).items():
            self.addCleanup(handlers.HANDLERS.__setitem__, kind, fn)
            handlers.HANDLERS[kind] = lambda f, c, fn=fn: (calls.append(f), fn(f, c))[1]
        app.kind_vars["video"].set(False)
        app.kinds_changed()
        self.assertEqual([r.kind for r in map(lambda i: app.rows[int(i)], app.table.get_children())], ["music"])
        app.kind_vars["video"].set(True)
        app.kinds_changed()
        self.assertEqual(len(app.table.get_children()), 2)
        self.assertEqual(calls, [])

    def test_a_type_that_was_not_scanned_asks_for_a_new_scan(self):
        self.touch("Inception.2010.1080p.BluRay.mkv")
        self.mp3("a.mp3", title="T", artist="A")
        app = self.app()
        app.kind_vars["video"].set(False)
        self.scan(app)
        app.kind_vars["video"].set(True)
        app.kinds_changed()
        self.assertIn("Press Scan to include videos", app.status.get())

    def test_big_folders_show_a_page_at_a_time(self):
        for i in range(12):
            self.mp3(f"s{i:02d}.mp3", title=f"Song {i:02d}", artist="A")
        with mock.patch.object(gui, "PAGE", 5):
            app = self.app()
            self.scan(app)
            self.assertEqual(len(app.table.get_children()), 5)
            self.assertTrue(app.more_btn.winfo_ismapped())
            app.show_more()
            self.assertEqual(len(app.table.get_children()), 10)
            app.show_more()
            self.assertEqual(len(app.table.get_children()), 12)
            self.assertFalse(app.more_btn.winfo_ismapped())

    def test_subfolders_are_included_only_when_ticked(self):
        self.touch("sub/Inception.2010.1080p.BluRay.mkv")
        app = self.app()
        self.scan(app)
        self.assertEqual(app.rows, [])
        app.recursive.set(True)
        self.scan(app)
        self.assertEqual(len(app.rows), 1)

    def test_a_note_appears_when_a_system_folder_is_not_searched(self):
        app = self.app()
        app.recursive.set(True)
        with mock.patch("smartrename.util.is_system_folder", return_value=True):
            self.scan(app)
        self.assertIn("system folder", app.status.get())


class Reviewing(GuiBase):
    def test_guesses_come_unticked_and_are_not_renamed_until_ticked(self):
        self.touch("Inception.2010.1080p.BluRay.mkv")
        self.pdf("a.pdf", [(24, "Annual Results 2026"), (11, "body text goes here for a while")])
        app = self.app()
        self.scan(app)
        guess = next(i for i, r in enumerate(app.rows) if r.guess)
        self.assertIn(guess, app.unchecked)
        self.assertEqual(app.table.set(str(guess), "ok"), gui.OFF)
        self.assertEqual(app.table.item(str(guess), "tags"), ("guess",))
        self.assertEqual([r.kind for r in app.chosen()], ["video"])
        self.assertIn("1 only guesses", app.status.get())
        app.set_checked(guess, True)
        self.assertEqual(len(app.chosen()), 2)

    def test_editing_a_guess_makes_it_a_real_name(self):
        self.pdf("a.pdf", [(24, "Annual Results 2026"), (11, "body text goes here for a while")])
        app = self.app()
        self.scan(app)
        ev = mock.Mock(x=0, y=0)
        app.table.identify_column = lambda x: "#3"
        app.table.identify_row = lambda y: "0"
        with mock.patch.object(gui.simpledialog, "askstring", return_value="Results"):
            app.on_double(ev)
        self.assertFalse(app.rows[0].guess)
        self.assertEqual(len(app.chosen()), 1)
        self.assertEqual(app.rows[0].dst.name, "Results.pdf")

    def test_rename_removes_the_rows_and_undo_asks_first(self):
        self.touch("Inception.2010.1080p.BluRay.mkv")
        app = self.app()
        self.scan(app)
        app.rename()
        self.assertEqual(self.listing(), ["Inception (2010).mkv"])
        self.assertEqual(app.table.get_children(), ())
        self.assertIn("Renamed 1", app.status.get())
        self.shown.clear()
        app.undo()
        self.assertIn("will go back", self.shown[-1])
        self.assertIn("Inception (2010).mkv", self.shown[-1])
        self.assertEqual(self.listing(), ["Inception.2010.1080p.BluRay.mkv"])

    def test_declining_the_undo_changes_nothing(self):
        self.touch("Inception.2010.1080p.BluRay.mkv")
        app = self.app()
        self.scan(app)
        app.rename()
        self.answers["askyesno"] = False
        app.undo()
        self.assertEqual(self.listing(), ["Inception (2010).mkv"])

    def test_nothing_to_undo(self):
        app = self.app()
        app.undo()
        self.assertEqual(self.shown[-1], "Nothing to undo.")

    def test_unticked_files_are_not_renamed(self):
        self.touch("Inception.2010.1080p.BluRay.mkv", "Dune.Part.Two.2024.2160p.WEB-DL.mkv")
        app = self.app()
        self.scan(app)
        app.set_checked(0, False)
        app.refresh_controls()
        self.assertEqual(app.rename_btn.cget("text"), "Rename 1 file")
        app.rename()
        self.assertEqual(self.listing(), ["Dune.Part.Two.2024.2160p.WEB-DL.mkv", "Inception (2010).mkv"])  # the first row was unticked


class OnRequestButtons(GuiBase):
    def test_identify_by_sound_button(self):
        self.mp3("untagged.mp3")
        hit = {"title": "T", "artist": "A", "albumartist": "A", "album": "B", "_guess": False}
        with mock.patch.object(lookup, "sound_ready", return_value=None), \
                mock.patch.object(lookup, "acoustid", return_value=hit):
            app = self.app()
            self.scan(app)
            self.assertTrue(app.sound_btn.winfo_ismapped())
            app.deep_run("sound")
            self.pump(lambda: not app.scanning)
        self.assertEqual(self.names(app), {"untagged.mp3": "A - T.mp3"})
        self.assertFalse(app.sound_btn.winfo_ismapped())

    def test_the_button_explains_what_is_missing(self):
        self.mp3("untagged.mp3")
        app = self.app()
        self.scan(app)
        app.deep_run("sound")
        self.assertIn("AcoustID", self.shown[-1])

    def test_ai_button_is_hidden_until_ai_is_set_up(self):
        self.jpg("screenshot.png")
        app = self.app()
        self.scan(app)
        self.assertFalse(app.ai_btn.winfo_ismapped())

    def test_ai_button_says_what_it_sends_and_returns_unticked_guesses(self):
        srv = MockServer(lambda *a: (200, {"content": [{"type": "text", "text": "Sunset over the harbour"}]}, None))
        self.addCleanup(srv.close)
        cfg = config.load()
        cfg["ai"].update(enabled=True, api_key="k", base_url=srv.url, model="m")
        config.save(cfg)
        self.jpg("screenshot.png")
        app = self.app()
        self.scan(app)
        self.assertEqual(srv.requests, [])  # scanning never contacts the AI
        self.assertTrue(app.ai_btn.winfo_ismapped())
        app.ai_run()
        text = self.shown[-1]
        self.assertIn("Anthropic", text)
        self.assertIn("1 file", text)
        self.assertIn("small copy of each of 1 photo", text)
        self.pump(lambda: not app.scanning)
        self.assertEqual(self.names(app), {"screenshot.png": "Sunset over the harbour.png"})
        self.assertTrue(app.rows[0].guess)
        self.assertEqual(app.chosen(), [])
        self.assertEqual(len(srv.requests), 1)

    def test_saying_no_sends_nothing(self):
        srv = MockServer(lambda *a: (200, {"content": [{"type": "text", "text": "x"}]}, None))
        self.addCleanup(srv.close)
        cfg = config.load()
        cfg["ai"].update(enabled=True, api_key="k", base_url=srv.url, model="m")
        config.save(cfg)
        self.jpg("screenshot.png")
        app = self.app()
        self.scan(app)
        self.answers["askyesno"] = False
        app.ai_run()
        self.pump(timeout=0.3)
        self.assertEqual((srv.requests, app.rows[0].dst), ([], None))


class SettingsAndWatching(GuiBase):
    def test_settings_are_saved(self):
        app = self.app()
        dlg = gui.SettingsDialog(app)
        dlg.tvars["music"].set("{title} - {artist}")
        dlg.org_on.set(True)
        dlg.tmdb.set("tmdbkey")
        dlg.tmdb_lang.set("hi-IN")
        dlg.ai_enabled.set(True)
        dlg.ai_pdfs.set(True)
        dlg.ai_daily.set("50")
        dlg.save()
        cfg = config.load()
        self.assertEqual(cfg["templates"], {"music": "{title} - {artist}"})
        self.assertTrue(cfg["organize"]["enabled"])
        self.assertEqual((cfg["tmdb_api_key"], cfg["tmdb_language"]), ("tmdbkey", "hi-IN"))
        self.assertEqual((cfg["ai"]["enabled"], cfg["ai"]["pdfs"], cfg["ai"]["daily_limit"]), (True, True, 50))

    def test_bad_settings_are_refused_with_a_reason(self):
        app = self.app()
        dlg = gui.SettingsDialog(app)
        dlg.tvars["music"].set("{nonsense}")
        dlg.save()
        self.assertIn("unknown field", self.shown[-1])
        self.assertEqual(config.load()["templates"], {})
        dlg.tvars["music"].set("")
        dlg.ai_base.set("http://example.com")
        dlg.save()
        self.assertIn("https", self.shown[-1])
        dlg.ai_base.set("")
        dlg.ai_max.set("many")
        dlg.save()
        self.assertIn("numbers", self.shown[-1])

    def test_watching_a_folder_from_the_toolbar(self):
        app = self.app()
        app.watch_here.set(True)
        app.toggle_watch_here()
        self.assertTrue(config.is_watched(config.load(), self.work))
        self.assertTrue(app.bg.running)
        app.watch_here.set(False)
        app.toggle_watch_here()
        self.assertFalse(config.is_watched(config.load(), self.work))

    def test_the_watch_window_lists_and_switches_folders(self):
        cfg = config.load()
        config.set_watch(cfg, self.work, True)
        config.save(cfg)
        app = self.app()
        dlg = gui.WatchDialog(app)
        self.assertEqual(dlg.tree.item("0", "values")[0], gui.ON)
        dlg.tree.identify_region = lambda x, y: "cell"
        dlg.tree.identify_row = lambda y: "0"
        dlg.tree.identify_column = lambda x: "#1"
        dlg.on_click(mock.Mock(x=0, y=0))
        self.assertFalse(config.is_watched(config.load(), self.work))
        dlg.guesses.set(True)
        dlg.save_guesses()
        self.assertTrue(config.load()["watch"]["allow_guesses"])

    def test_closing_with_the_watcher_running_can_keep_it_going_in_the_background(self):
        app = self.app()
        app.bg.start()
        with mock.patch.object(watcher, "spawn_background") as spawn:
            app.on_close()
        spawn.assert_called_once()
        self.assertFalse(app.bg.running)

    def test_a_crash_in_a_button_goes_to_the_log_not_the_screen(self):
        app = self.app()
        app.on_error(ValueError, ValueError("boom"), None)
        self.assertIn("smartrename.log", app.status.get())


class Navigation(GuiBase):
    def test_back_forward_up_home(self):
        (self.work / "a" / "b").mkdir(parents=True)
        app = self.app()
        app.go(self.work / "a")
        app.go(self.work / "a" / "b")
        app.back()
        self.assertEqual(app.current.name, "a")
        app.forward()
        self.assertEqual(app.current.name, "b")
        app.up()
        self.assertEqual(app.current.name, "a")
        app.home()
        self.assertEqual(app.current, self.tmp / "home")

    def test_the_sidebar_follows_the_folder(self):
        (self.work / "a").mkdir()
        app = self.app()
        app.go(self.work / "a")
        sel = app.side.selection()
        self.assertEqual(app.nodes[sel[0]], self.work / "a")

    def test_a_missing_folder_is_reported(self):
        app = self.app()
        app.go(self.work / "nope")
        self.assertIn("Can't open", app.status.get())

    def test_dropping_one_folder_opens_it(self):
        (self.work / "a").mkdir()
        app = self.app()
        app.on_drop(mock.Mock(data=str(self.work / "a"), action="copy"))
        self.assertEqual(app.current.name, "a")


if __name__ == "__main__":
    unittest.main()
