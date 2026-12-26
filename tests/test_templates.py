import unittest

from smartrename import core, handlers
from tests.helpers import TempEnv


class Render(unittest.TestCase):
    def r(self, template, fields, fallback="{title}"):
        return core.render(template, fields, fallback)

    def test_fills_fields(self):
        self.assertEqual(self.r("{artist} - {title}", {"artist": "A", "title": "T"}), "A - T")

    def test_missing_fields_and_their_brackets_disappear(self):
        self.assertEqual(self.r("{title} ({year})", {"title": "Heat"}), "Heat")
        self.assertEqual(self.r("{show} - {season_episode} - {episode_title}",
                                {"show": "S", "season_episode": "S01E02"}), "S - S01E02")
        self.assertEqual(self.r("{artist} - {title}", {"title": "T"}), "T")

    def test_a_missing_middle_field_does_not_leave_double_dashes(self):
        self.assertEqual(self.r("{title} - {artist} - {album}", {"title": "T", "album": "B"}), "T - B")
        self.assertEqual(self.r("{artist} - {title} - {album}", {"title": "T", "album": "B"}), "T - B")

    def test_number_formats_work_and_missing_numbers_are_blank(self):
        self.assertEqual(self.r("{show} {season}x{episode:02d}", {"show": "S", "season": 3, "episode": 5}), "S 3x05")
        self.assertEqual(self.r("{track:02d} - {title}", {"title": "T"}), "T")
        self.assertEqual(self.r("{track:02d} - {title}", {"title": "T", "track": 7}), "07 - T")

    def test_a_template_that_cannot_work_falls_back_to_the_default(self):
        self.assertEqual(self.r("{title:02d}", {"title": "T"}), "T")
        self.assertEqual(self.r("{nonsense}", {"title": "T"}), "T")
        self.assertEqual(self.r("{title", {"title": "T"}), "T")

    def test_private_fields_are_not_used(self):
        self.assertEqual(self.r("{title}", {"title": "T", "_guess": True, "_snippet": "x"}), "T")


class Validate(unittest.TestCase):
    def test_good_and_bad(self):
        self.assertIsNone(core.validate_template("{artist} - {title}"))
        self.assertIsNone(core.validate_template("{track:02d} {title}"))
        self.assertIn("unknown field", core.validate_template("{nope}"))
        self.assertIn("at least one field", core.validate_template("just text"))
        self.assertIsNotNone(core.validate_template("{title"))
        self.assertIsNotNone(core.validate_template("{title.__class__}"))

    def test_folders_may_contain_fixed_words(self):
        self.assertIsNone(core.validate_folders("Music/{artist}/{album}"))
        self.assertIsNone(core.validate_folders(""))
        self.assertIsNotNone(core.validate_folders("Music/{nope}"))


class Folders(TempEnv):
    def test_off_by_default(self):
        self.assertEqual(core.folder_parts(self.cfg(), "music", {"artist": "A", "album": "B"}), [])

    def test_music_and_episode_defaults(self):
        cfg = self.cfg(organize={"enabled": True})
        self.assertEqual(core.folder_parts(cfg, "music", {"artist": "A", "album": "B"}), ["A", "B"])
        self.assertEqual(core.folder_parts(cfg, "episode", {"show": "S", "season": 3}), ["S", "Season 03"])

    def test_a_missing_part_is_dropped(self):
        cfg = self.cfg(organize={"enabled": True})
        self.assertEqual(core.folder_parts(cfg, "music", {"artist": "A"}), ["A"])
        self.assertEqual(core.folder_parts(cfg, "episode", {"show": "S"}), ["S"])

    def test_blank_means_no_folder_for_that_type(self):
        cfg = self.cfg(organize={"enabled": True, "folders": {"music": ""}})
        self.assertEqual(core.folder_parts(cfg, "music", {"artist": "A", "album": "B"}), [])

    def test_fixed_names_and_unsafe_characters(self):
        cfg = self.cfg(organize={"enabled": True, "folders": {"music": "Music/{artist}"}})
        self.assertEqual(core.folder_parts(cfg, "music", {"artist": "AC/DC"}), ["Music", "ACDC"])

    def test_clean_removes_characters_that_break_paths(self):
        self.assertEqual(handlers.clean('Mission: Impossible - Fallout? <2018>'), "Mission - Impossible - Fallout 2018")
        self.assertEqual(handlers.clean("  .hidden.  "), "hidden")
        self.assertLessEqual(len(handlers.clean("x" * 500).encode()), 200)


if __name__ == "__main__":
    unittest.main()
