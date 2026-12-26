import threading
import unittest
from pathlib import Path
from unittest import mock

from smartrename import cache, core, handlers, history, lookup
from tests.helpers import TempEnv


class Planning(TempEnv):
    def test_basic_renames_and_idempotence(self):
        self.touch("Inception.2010.1080p.BluRay.x264-GRP.mkv", "VID_20251030_142233.mp4")
        names = self.names(self.plan())
        self.assertEqual(names["Inception.2010.1080p.BluRay.x264-GRP.mkv"], "Inception (2010).mkv")
        self.assertEqual(names["VID_20251030_142233.mp4"], "2025-10-30_14-22-33.mp4")

    def test_already_named_files_are_left_alone(self):
        self.touch("Inception (2010).mkv")
        (row,) = self.plan()
        self.assertEqual((row.dst, row.note), (None, "already named"))

    def test_two_files_with_one_name_are_numbered(self):
        self.touch("Inception.2010.1080p.BluRay.mkv", "Inception.2010.720p.WEB.mkv")
        self.assertEqual(sorted(r.dst.name for r in self.plan()), ["Inception (2010) (2).mkv", "Inception (2010).mkv"])

    def test_an_existing_file_is_never_a_target(self):
        self.touch("Inception (2010).mkv", "Inception.2010.1080p.BluRay.mkv")
        self.assertEqual(self.names(self.plan())["Inception.2010.1080p.BluRay.mkv"], "Inception (2010) (2).mkv")

    def test_two_songs_with_one_name_are_told_apart_by_album_first(self):
        self.mp3("a.mp3", title="Home", artist="Band", album="Live")
        self.mp3("b.mp3", title="Home", artist="Band", album="Studio")
        self.assertEqual(sorted(r.dst.name for r in self.plan()), ["Band - Home (Studio).mp3", "Band - Home.mp3"])

    def test_unsupported_files_are_not_listed(self):
        self.touch("notes.txt")
        self.assertEqual(self.plan(), [])

    def test_the_file_type_choice_is_respected(self):
        self.touch("Inception.2010.1080p.BluRay.mkv")
        self.mp3("a.mp3", title="T", artist="A")
        self.assertEqual({r.kind for r in self.plan(kinds={"music"})}, {"music"})

    def test_guesses_are_flagged(self):
        self.pdf("a.pdf", [(24, "Annual Results 2026"), (11, "body text of the page goes here")])
        (row,) = self.plan()
        self.assertTrue(row.guess)
        self.assertEqual(row.dst.name, "Annual Results 2026.pdf")

    def test_a_sure_name_is_not_a_guess(self):
        self.touch("Inception.2010.1080p.BluRay.mkv")
        self.assertFalse(self.plan()[0].guess)

    def test_custom_template(self):
        self.mp3("a.mp3", title="Tum Hi Ho", artist="Arijit Singh")
        (row,) = self.plan(cfg=self.cfg(templates={"music": "{title} - {artist}"}))
        self.assertEqual(row.dst.name, "Tum Hi Ho - Arijit Singh.mp3")


class Sidecars(TempEnv):
    def test_subtitles_follow_their_video(self):
        self.touch("Inception.2010.1080p.BluRay.mkv", "Inception.2010.1080p.BluRay.srt", "Inception.2010.1080p.BluRay.en.srt")
        row = next(r for r in self.plan() if r.kind == "video")
        self.assertEqual(sorted(n.name for _, n in row.extra_moves()), ["Inception (2010).en.srt", "Inception (2010).srt"])

    def test_lyrics_follow_their_song(self):
        self.mp3("a.mp3", title="T", artist="A")
        self.touch("a.lrc")
        (row,) = self.plan()
        self.assertEqual([n.name for _, n in row.extra_moves()], ["A - T.lrc"])

    def test_a_subtitle_belongs_to_the_longest_matching_name(self):
        listing = [Path(p) for p in ("/m/Movie.mkv", "/m/Movie.Extended.mkv", "/m/Movie.Extended.en.srt", "/m/Movie.srt")]
        owned = core.sidecars_by_owner(listing)
        self.assertEqual([r for _, r in owned[Path("/m/Movie.Extended.mkv")]], [".en.srt"])
        self.assertEqual([r for _, r in owned[Path("/m/Movie.mkv")]], [".srt"])

    def test_names_with_dots(self):
        owned = core.sidecars_by_owner([Path("/m/Dr. Strange.mkv"), Path("/m/Dr. Strange.en.srt")])
        self.assertEqual([r for _, r in owned[Path("/m/Dr. Strange.mkv")]], [".en.srt"])

    def test_can_be_turned_off(self):
        self.touch("Inception.2010.1080p.BluRay.mkv", "Inception.2010.1080p.BluRay.srt")
        row = next(r for r in self.plan(cfg=self.cfg(sidecars=False)) if r.kind == "video")
        self.assertEqual(row.extras, [])

    def test_a_taken_subtitle_name_makes_the_video_pick_another_name(self):
        self.touch("Inception.2010.1080p.BluRay.mkv", "Inception.2010.1080p.BluRay.srt", "Inception (2010).srt")
        row = next(r for r in self.plan() if r.kind == "video")
        self.assertEqual(row.dst.name, "Inception (2010) (2).mkv")


class Organizing(TempEnv):
    def test_music_into_artist_and_album_folders(self):
        self.mp3("a.mp3", title="Tum Hi Ho", artist="Arijit Singh", album="Aashiqui 2")
        (row,) = self.plan(cfg=self.cfg(organize={"enabled": True}), roots=[self.work])
        self.assertEqual(row.dst, self.work / "Arijit Singh" / "Aashiqui 2" / "Arijit Singh - Tum Hi Ho.mp3")

    def test_files_from_subfolders_are_gathered_under_the_root(self):
        self.mp3("old/stuff/a.mp3", title="T", artist="A", album="B")
        files = core.collect([str(self.work)], True)
        (row,) = self.plan(files=files, cfg=self.cfg(organize={"enabled": True}), roots=[self.work])
        self.assertEqual(row.dst, self.work / "A" / "B" / "A - T.mp3")

    def test_episodes(self):
        self.touch("The.Office.US.S03E05.720p.HDTV.x264.mkv")
        (row,) = self.plan(cfg=self.cfg(organize={"enabled": True}), roots=[self.work])
        self.assertEqual(row.dst, self.work / "The Office US" / "Season 03" / "The Office US - S03E05.mkv")

    def test_types_without_a_folder_stay_put(self):
        self.touch("Inception.2010.1080p.BluRay.mkv")
        (row,) = self.plan(cfg=self.cfg(organize={"enabled": True}), roots=[self.work])
        self.assertEqual(row.dst.parent, self.work)

    def test_a_file_already_in_the_right_place_is_fine(self):
        self.mp3("A/B/A - T.mp3", title="T", artist="A", album="B")
        files = core.collect([str(self.work)], True)
        (row,) = self.plan(files=files, cfg=self.cfg(organize={"enabled": True}), roots=[self.work])
        self.assertEqual(row.note, "already named")


class Caching(TempEnv):
    def counting(self):
        calls = {"n": 0}
        for kind, fn in dict(handlers.HANDLERS).items():
            def wrapped(f, c, fn=fn):
                calls["n"] += 1
                return fn(f, c)
            self.addCleanup(handlers.HANDLERS.__setitem__, kind, fn)
            handlers.HANDLERS[kind] = wrapped
        return calls

    def test_second_scan_does_not_open_files_again(self):
        self.mp3("a.mp3", title="T", artist="A")
        self.touch("Inception.2010.1080p.BluRay.mkv")
        calls = self.counting()
        first = self.names(self.plan())
        used = calls["n"]
        self.assertEqual(self.names(self.plan()), first)
        self.assertEqual(calls["n"], used)

    def test_a_changed_file_is_read_again(self):
        p = self.mp3("a.mp3", title="T", artist="A")
        calls = self.counting()
        self.plan()
        p.write_bytes(p.read_bytes() + b"\0")
        self.plan()
        self.assertEqual(calls["n"], 2)

    def test_a_new_template_needs_no_rereading(self):
        self.mp3("a.mp3", title="T", artist="A")
        calls = self.counting()
        self.plan()
        (row,) = self.plan(cfg=self.cfg(templates={"music": "{title}"}))
        self.assertEqual((row.dst.name, calls["n"]), ("T.mp3", 1))

    def test_a_name_made_while_a_lookup_was_down_is_not_remembered(self):
        self.touch("Inception.2010.1080p.BluRay.mkv")
        cfg = self.cfg(tmdb_api_key="k", tmdb_url="http://127.0.0.1:1")
        calls = self.counting()
        self.plan(cfg=cfg)
        self.plan(cfg=cfg)
        self.assertEqual(calls["n"], 2)

    def test_the_slow_step_is_not_skipped_by_an_old_remembered_answer(self):
        self.mp3("a.mp3")
        hit = {"title": "T", "artist": "A", "albumartist": "A", "album": "B", "_guess": False}
        with mock.patch.object(lookup, "sound_ready", return_value=None), \
                mock.patch.object(lookup, "acoustid", return_value=hit):
            (before,) = self.plan()
            self.assertEqual((before.dst, before.need), (None, "sound"))
            (after,) = self.plan(deep={"sound"})
            self.assertEqual(after.dst.name, "A - T.mp3")
            (later,) = self.plan()  # the answer is remembered, no second listening needed
            self.assertEqual(later.dst.name, "A - T.mp3")

    def test_cache_survives_a_new_process(self):
        self.mp3("a.mp3", title="T", artist="A")
        self.plan()
        cache.flush()
        cache.reset()
        calls = self.counting()
        self.plan()
        self.assertEqual(calls["n"], 0)


class Cancelling(TempEnv):
    def test_stops_early(self):
        for i in range(10):
            self.touch(f"Movie.Number.{i}.2010.1080p.BluRay.mkv")
        cancel, got = threading.Event(), []
        for row in core.iter_plan(core.collect([str(self.work)], False), {"video"}, self.cfg(), cancel=cancel):
            got.append(row)
            if len(got) == 3:
                cancel.set()
        self.assertEqual(len(got), 3)

    def test_progress_is_reported(self):
        self.touch("a.mkv", "b.mkv")
        seen = []
        self.plan(progress=lambda i, n: seen.append((i, n)))
        self.assertEqual(seen, [(1, 2), (2, 2)])


class Collecting(TempEnv):
    def test_hidden_and_junk_folders_are_skipped(self):
        self.touch("a.mkv", ".hidden/b.mkv", "node_modules/c.mkv", "__pycache__/d.mkv", "sub/e.mkv")
        names = sorted(p.name for p in core.collect([str(self.work)], True))
        self.assertEqual(names, ["a.mkv", "e.mkv"])

    def test_without_recursion_only_the_top_folder(self):
        self.touch("a.mkv", "sub/e.mkv")
        self.assertEqual([p.name for p in core.collect([str(self.work)], False)], ["a.mkv"])

    def test_a_limit_stops_with_a_note(self):
        self.touch(*[f"f{i}.mkv" for i in range(10)])
        notes = []
        files = core.collect([str(self.work)], False, notes=notes, limit=4)
        self.assertEqual(len(files), 4)
        self.assertIn("Stopped at 4", notes[0])

    def test_system_folders_are_not_searched_deeply(self):
        self.touch("a.mkv", "sub/e.mkv")
        notes = []
        with mock.patch("smartrename.util.is_system_folder", return_value=True):
            files = core.collect([str(self.work)], True, notes=notes)
        self.assertEqual([p.name for p in files], ["a.mkv"])
        self.assertIn("system folder", notes[0])

    def test_single_files_and_missing_paths(self):
        f = self.touch("a.mkv")
        self.assertEqual(core.collect([str(f), str(self.work / "nope")], False), [f])

    def test_cancel_stops_the_walk(self):
        self.touch("a/1.mkv", "b/2.mkv")
        cancel = threading.Event()
        cancel.set()
        self.assertEqual(core.collect([str(self.work)], True, cancel=cancel), [])


class Applying(TempEnv):
    def test_renames_and_records_for_undo(self):
        a = self.touch("Inception.2010.1080p.BluRay.mkv")
        done, failed = core.apply(self.plan(), source="test")
        self.assertEqual((len(done), failed), (1, []))
        self.assertEqual(self.listing(), ["Inception (2010).mkv"])
        self.assertEqual(history.describe_last()["source"], "test")
        self.assertFalse(a.exists())

    def test_subtitles_move_together_and_undo_together(self):
        self.touch("Inception.2010.1080p.BluRay.mkv", "Inception.2010.1080p.BluRay.en.srt")
        core.apply(self.plan())
        self.assertEqual(self.listing(), ["Inception (2010).en.srt", "Inception (2010).mkv"])
        restored, problems = history.undo_last()
        self.assertEqual((len(restored), problems), (2, []))
        self.assertEqual(self.listing(), ["Inception.2010.1080p.BluRay.en.srt", "Inception.2010.1080p.BluRay.mkv"])

    def test_folders_are_created_and_removed_by_undo(self):
        self.mp3("a.mp3", title="T", artist="A", album="B")
        rows = self.plan(cfg=self.cfg(organize={"enabled": True}), roots=[self.work])
        core.apply(rows)
        self.assertEqual(self.listing(), ["A/B/A - T.mp3"])
        history.undo_last()
        self.assertEqual(self.listing(), ["a.mp3"])
        self.assertEqual([p.name for p in self.work.iterdir()], ["a.mp3"])

    def test_a_name_taken_at_the_last_moment_is_never_overwritten(self):
        a = self.touch("Inception.2010.1080p.BluRay.mkv")
        rows = self.plan()
        (self.work / "Inception (2010).mkv").write_text("precious")
        done, failed = core.apply(rows)
        self.assertEqual(len(done), 0)
        self.assertIn("appeared in the meantime", failed[0])
        self.assertEqual((self.work / "Inception (2010).mkv").read_text(), "precious")
        self.assertTrue(a.exists())

    def test_tags_are_written_for_identified_songs_when_asked(self):
        from mutagen import File

        self.mp3("a.mp3")
        hit = {"title": "T", "artist": "A", "albumartist": "A", "album": "B", "_guess": False}
        with mock.patch.object(lookup, "sound_ready", return_value=None), \
                mock.patch.object(lookup, "acoustid", return_value=hit):
            rows = self.plan(cfg=self.cfg(write_tags=True), deep={"sound"})
        core.apply(rows)
        tags = File(str(self.work / "A - T.mp3"), easy=True).tags
        self.assertEqual((tags["title"][0], tags["artist"][0]), ("T", "A"))

    def test_tags_are_not_written_by_default(self):
        from mutagen import File

        self.mp3("a.mp3")
        hit = {"title": "T", "artist": "A", "albumartist": "A", "album": "B", "_guess": False}
        with mock.patch.object(lookup, "sound_ready", return_value=None), \
                mock.patch.object(lookup, "acoustid", return_value=hit):
            core.apply(self.plan(deep={"sound"}))
        self.assertFalse(File(str(self.work / "A - T.mp3"), easy=True).tags)


if __name__ == "__main__":
    unittest.main()
