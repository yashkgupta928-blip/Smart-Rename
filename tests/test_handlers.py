import unittest
from unittest import mock

from smartrename import handlers, lookup
from tests.helpers import TempEnv, MockServer


class Base(TempEnv):
    def run_handler(self, kind, path, deep=(), **cfg):
        c = self.cfg(**cfg)
        c["_deep"] = frozenset(deep)
        return handlers.HANDLERS[kind](path, c)


class Music(Base):
    def test_tags(self):
        p = self.mp3("a.mp3", title="Tum Hi Ho", artist="Arijit Singh", album="Aashiqui 2", tracknumber="3/12", date="2013")
        fields, tkey, source = self.run_handler("music", p)
        self.assertEqual((tkey, source), ("music", "tags"))
        self.assertEqual((fields["artist"], fields["title"], fields["album"], fields["track"], fields["year"]),
                         ("Arijit Singh", "Tum Hi Ho", "Aashiqui 2", 3, 2013))

    def test_no_title_without_a_key_is_just_skipped(self):
        p = self.mp3("a.mp3")
        with self.assertRaises(handlers.Skip) as cm:
            self.run_handler("music", p)
        self.assertIsNone(cm.exception.need)

    def test_no_title_with_a_key_waits_for_the_user_to_ask(self):
        p = self.mp3("a.mp3")
        with mock.patch.object(lookup, "sound_ready", return_value=None):
            with self.assertRaises(handlers.Skip) as cm:
                self.run_handler("music", p)
        self.assertEqual(cm.exception.need, "sound")

    def test_identifying_by_sound(self):
        p = self.mp3("a.mp3")
        hit = {"title": "T", "artist": "A", "albumartist": "A", "album": "B", "_guess": False}
        with mock.patch.object(lookup, "sound_ready", return_value=None), \
                mock.patch.object(lookup, "acoustid", return_value=dict(hit)):
            fields, tkey, source = self.run_handler("music", p, deep={"sound"})
        self.assertEqual(source, "AcoustID (by sound)")
        self.assertEqual(fields["_tags"], {"title": "T", "artist": "A", "albumartist": "A", "album": "B"})

    def test_a_service_outage_is_not_remembered(self):
        p = self.mp3("a.mp3")
        with mock.patch.object(lookup, "sound_ready", return_value=None), \
                mock.patch.object(lookup, "acoustid", side_effect=lookup.Unavailable("down")):
            with self.assertRaises(handlers.Skip) as cm:
                self.run_handler("music", p, deep={"sound"})
        self.assertFalse(cm.exception.cache)

    def test_not_audio(self):
        p = self.touch("x.mp3")
        with self.assertRaises(handlers.Skip):
            self.run_handler("music", p)


class Images(Base):
    def test_exif_date(self):
        p = self.jpg("a.jpg", taken="2026:10:30 14:22:05")
        fields, tkey, source = self.run_handler("image", p)
        self.assertEqual((fields["datetime"], source), ("2026-10-30_14-22-05", "photo date (EXIF)"))

    def test_date_in_the_file_name(self):
        for name, expect in (("IMG_20240131_142530.jpg", "2024-01-31_14-25-30"),
                             ("PXL_20240131_142530123.jpg", "2024-01-31_14-25-30"),
                             ("Screenshot from 2024-01-31 14-25-30.jpg", "2024-01-31_14-25-30"),
                             ("Screenshot_20240131-142530.jpg", "2024-01-31_14-25-30")):
            fields, _, source = self.run_handler("image", self.jpg(name))
            self.assertEqual((fields["datetime"], source), (expect, "date in the file name"), name)

    def test_exif_wins_over_the_name(self):
        p = self.jpg("IMG_20200101_000000.jpg", taken="2026:10:30 14:22:05")
        self.assertEqual(self.run_handler("image", p)[0]["datetime"], "2026-10-30_14-22-05")

    def test_nothing_to_go_on(self):
        with self.assertRaises(handlers.Skip):
            self.run_handler("image", self.jpg("screenshot.png"))

    def test_impossible_dates_are_not_used(self):
        with self.assertRaises(handlers.Skip):
            self.run_handler("image", self.jpg("IMG_20241399_142530.jpg"))

    def test_heic_without_exiftool_says_what_to_install(self):
        p = self.touch("a.heic")
        with mock.patch("shutil.which", return_value=None), self.assertRaises(handlers.Skip) as cm:
            self.run_handler("image", p)
        self.assertIn("exiftool", str(cm.exception))

    def test_heic_date_from_exiftool(self):
        p = self.touch("a.heic")
        done = mock.Mock(stdout="2024:03:05 10:20:30\n")
        with mock.patch("shutil.which", return_value="/usr/bin/exiftool"), mock.patch("subprocess.run", return_value=done):
            fields = self.run_handler("image", p)[0]
        self.assertEqual(fields["datetime"], "2024-03-05_10-20-30")


class Pdfs(Base):
    def test_metadata_title(self):
        p = self.pdf("a.pdf", [(12, "body")], title="Quarterly Report")
        fields, _, source = self.run_handler("pdf", p)
        self.assertEqual((fields["title"], source), ("Quarterly Report", "PDF title"))
        self.assertNotIn("_guess", fields)

    def test_office_junk_in_the_title_is_cleaned(self):
        p = self.pdf("a.pdf", [(12, "body")], title="Microsoft Word - Rent Agreement.docx")
        self.assertEqual(self.run_handler("pdf", p)[0]["title"], "Rent Agreement")

    def test_the_largest_text_is_a_guess_for_the_title(self):
        p = self.pdf("a.pdf", [(24, "Annual Results 2026"), (11, "Some body text of the document goes here"),
                               (11, "and more of it in a second line")])
        fields, _, source = self.run_handler("pdf", p)
        self.assertEqual((fields["title"], source), ("Annual Results 2026", "largest text on page 1"))
        self.assertTrue(fields["_guess"])
        self.assertIn("Some body text", fields["_snippet"])

    def test_same_size_text_falls_back_to_the_first_line(self):
        p = self.pdf("a.pdf", [(11, "First line of a letter"), (11, "second line of the letter")])
        fields, _, source = self.run_handler("pdf", p)
        self.assertEqual((fields["title"], source), ("First line of a letter", "first line of page 1"))
        self.assertTrue(fields["_guess"])

    def test_page_numbers_are_not_titles(self):
        p = self.pdf("a.pdf", [(11, "Page 1 of 3"), (11, "The real first line of text")])
        self.assertEqual(self.run_handler("pdf", p)[0]["title"], "The real first line of text")

    def test_scanned_pdf_waits_for_the_user_to_ask(self):
        p = self.pdf("a.pdf", [])
        with mock.patch.object(lookup, "ocr_ready", return_value=None):
            with self.assertRaises(handlers.Skip) as cm:
                self.run_handler("pdf", p)
        self.assertEqual(cm.exception.need, "ocr")

    def test_scanned_pdf_without_the_tools_says_what_to_install(self):
        p = self.pdf("a.pdf", [])
        with mock.patch.object(lookup, "ocr_ready", return_value="install OCR tools: sudo apt install tesseract-ocr"):
            with self.assertRaises(handlers.Skip) as cm:
                self.run_handler("pdf", p)
        self.assertIn("tesseract", str(cm.exception))
        self.assertIsNone(cm.exception.need)

    def test_ocr_result_is_a_guess(self):
        p = self.pdf("a.pdf", [])
        with mock.patch.object(lookup, "ocr_ready", return_value=None), \
                mock.patch.object(lookup, "ocr_first_page", return_value="\nQuarterly Sales Report\nNorth region\n"):
            fields, _, source = self.run_handler("pdf", p, deep={"ocr"})
        self.assertEqual((fields["title"], source, fields["_guess"]), ("Quarterly Sales Report", "OCR of page 1", True))

    def test_damaged_and_huge_pdfs_are_skipped(self):
        bad = self.work / "bad.pdf"
        bad.write_bytes(b"not a pdf at all")
        with self.assertRaises(handlers.Skip):
            self.run_handler("pdf", bad)
        big = self.pdf("big.pdf", [(11, "x")])
        with mock.patch.object(handlers, "MAX_PDF_BYTES", 10), self.assertRaises(handlers.Skip) as cm:
            self.run_handler("pdf", big)
        self.assertIn("large", str(cm.exception))


class Videos(Base):
    def test_movie_and_episode_names(self):
        f, t, _ = self.run_handler("video", self.touch("Inception.2010.1080p.BluRay.x264-GRP.mkv"))
        self.assertEqual((t, f["title"], f["year"]), ("movie", "Inception", 2010))
        f, t, _ = self.run_handler("video", self.touch("The.Office.US.S03E05.720p.HDTV.x264.mkv"))
        self.assertEqual((t, f["show"], f["season_episode"]), ("episode", "The Office US", "S03E05"))

    def test_part_two_and_web_in_titles_are_kept(self):
        f, _, _ = self.run_handler("video", self.touch("Dune.Part.Two.2024.2160p.WEB-DL.DDP5.1.mkv"))
        self.assertEqual(f["title"], "Dune Part Two")
        f, _, _ = self.run_handler("video", self.touch("Show - S01E02 - The Web of Lies.mkv"))
        self.assertEqual(f["episode_title"], "The Web of Lies")

    def test_dates(self):
        f, _, s = self.run_handler("video", self.touch("VID_20251030_142233.mp4"))
        self.assertEqual((f["datetime"], s), ("2025-10-30_14-22-33", "date in filename"))
        f, _, s = self.run_handler("video", self.touch("Clip 2024-02-03 10.11.12.mp4"))
        self.assertEqual((f["datetime"], s), ("2024-02-03_10-11-12", "date in the file name"))
        f, _, s = self.run_handler("video", self.touch("2025-10-30_14-22-33.mp4"))
        self.assertEqual(s, "already a date name")

    def test_unknown(self):
        with self.assertRaises(handlers.Skip):
            self.run_handler("video", self.touch("random notes.mp4"))

    def test_unusual_names_use_the_heavy_parser(self):
        f, t, s = self.run_handler("video", self.touch("[SubsPlease] Frieren - 05 (1080p) [ABCD1234].mkv"))
        self.assertEqual((t, s), ("episode", "guessit"))


def tmdb_handler(path, headers, body):
    if path.startswith("/search/movie"):
        return 200, {"results": [{"title": "Inception", "original_title": "Inception", "release_date": "2010-07-16"}]}, None
    if path.startswith("/search/tv"):
        return 200, {"results": [{"id": 7, "name": "The Office", "original_name": "The Office"}]}, None
    if path.startswith("/tv/7/season/3"):
        return 200, {"episodes": [{"episode_number": 5, "name": "Women's Appreciation"}]}, None
    return 404, {}, None


class WithTmdb(Base):
    def setUp(self):
        super().setUp()
        self.srv = MockServer(tmdb_handler)
        self.addCleanup(self.srv.close)

    def video(self, name, **cfg):
        return self.run_handler("video", self.touch(name), tmdb_api_key="k", tmdb_url=self.srv.url, **cfg)

    def test_movie_gets_its_official_title(self):
        f, _, s = self.video("inception.2010.1080p.bluray.mkv")
        self.assertEqual((f["title"], f["year"], s), ("Inception", "2010", "filename + TMDB"))
        self.assertNotIn("_guess", f)

    def test_a_loose_match_is_only_a_guess(self):
        f, _, _ = self.video("Incepcion Dreams.2010.1080p.BluRay.mkv")
        self.assertTrue(f.get("_guess"))

    def test_episode_gets_show_name_and_title(self):
        f, t, s = self.video("The.Office.S03E05.720p.HDTV.x264.mkv")
        self.assertEqual((t, f["show"], f["episode_title"], s), ("episode", "The Office", "Women's Appreciation", "filename + TMDB"))

    def test_a_season_costs_two_requests_however_many_episodes(self):
        self.video("The.Office.S03E05.720p.HDTV.x264.mkv")
        before = len(self.srv.requests)
        self.video("The.Office.S03E05.1080p.WEB.mkv")
        self.assertEqual(len(self.srv.requests), before)

    def test_language_is_sent(self):
        self.video("Inception.2010.1080p.BluRay.mkv", tmdb_language="hi-IN")
        self.assertIn("language=hi-IN", self.srv.requests[0][0])

    def test_outage_falls_back_to_the_filename_and_is_not_remembered(self):
        f, _, s = self.run_handler("video", self.touch("Inception.2010.1080p.BluRay.mkv"),
                                   tmdb_api_key="k", tmdb_url="http://127.0.0.1:1")
        self.assertEqual((f["title"], s), ("Inception", "filename"))
        self.assertTrue(f["_nocache"])

    def test_a_rejected_key_is_not_retried_for_every_file(self):
        srv = MockServer(lambda *a: (401, {}, None))
        self.addCleanup(srv.close)
        for i in range(4):
            self.run_handler("video", self.touch(f"Movie.Number.{i}.2010.1080p.BluRay.mkv"),
                             tmdb_api_key="bad", tmdb_url=srv.url)
        self.assertEqual(len(srv.requests), 1)

    def test_no_key_or_offline_means_no_lookup(self):
        f, _, s = self.run_handler("video", self.touch("Inception.2010.1080p.BluRay.mkv"), tmdb_url=self.srv.url)
        self.assertEqual(s, "filename")
        f, _, s = self.video("Inception.2010.1080p.BluRay.mkv", offline=True)
        self.assertEqual((s, len(self.srv.requests)), ("filename", 0))


if __name__ == "__main__":
    unittest.main()
