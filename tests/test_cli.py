import contextlib
import io
import unittest

from smartrename import cli, config
from tests.helpers import TempEnv


class Cli(TempEnv):
    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(list(args))
        return code, out.getvalue(), err.getvalue()

    def test_preview_changes_nothing(self):
        self.touch("Inception.2010.1080p.BluRay.mkv")
        code, out, _ = self.run_cli(str(self.work), "--offline")
        self.assertEqual(code, 0)
        self.assertIn("Inception (2010).mkv", out)
        self.assertIn("Preview only", out)
        self.assertEqual(self.listing(), ["Inception.2010.1080p.BluRay.mkv"])

    def test_apply_then_undo(self):
        self.touch("Inception.2010.1080p.BluRay.mkv")
        _, out, _ = self.run_cli(str(self.work), "--offline", "--apply")
        self.assertIn("Renamed 1 file", out)
        self.assertEqual(self.listing(), ["Inception (2010).mkv"])
        code, out, _ = self.run_cli("--undo", "--yes")
        self.assertIn("Restored 1", out)
        self.assertEqual(self.listing(), ["Inception.2010.1080p.BluRay.mkv"])

    def test_nothing_to_undo(self):
        code, out, _ = self.run_cli("--undo", "--yes")
        self.assertEqual(code, 1)
        self.assertIn("Nothing to undo", out)

    def test_guesses_are_shown_but_left_alone(self):
        self.pdf("a.pdf", [(24, "Annual Results 2026"), (11, "body text goes here for a while")])
        _, out, _ = self.run_cli(str(self.work), "--offline", "--apply")
        self.assertIn("a guess", out)
        self.assertIn("1 guess left alone", out)
        self.assertEqual(self.listing(), ["a.pdf"])

    def test_guesses_are_renamed_when_asked(self):
        self.pdf("a.pdf", [(24, "Annual Results 2026"), (11, "body text goes here for a while")])
        self.run_cli(str(self.work), "--offline", "--apply", "--guesses")
        self.assertEqual(self.listing(), ["Annual Results 2026.pdf"])

    def test_organize_flag(self):
        self.mp3("a.mp3", title="T", artist="A", album="B")
        self.run_cli(str(self.work), "--offline", "--apply", "--organize")
        self.assertEqual(self.listing(), ["A/B/A - T.mp3"])

    def test_template_flag_and_its_errors(self):
        self.mp3("a.mp3", title="T", artist="A")
        _, out, _ = self.run_cli(str(self.work), "--offline", "--template", "music={title} by {artist}")
        self.assertIn("T by A.mp3", out)
        with self.assertRaises(SystemExit):
            self.run_cli(str(self.work), "--template", "music={bogus}")
        with self.assertRaises(SystemExit):
            self.run_cli(str(self.work), "--template", "nonsense={title}")

    def test_types_filter(self):
        self.touch("Inception.2010.1080p.BluRay.mkv")
        self.mp3("a.mp3", title="T", artist="A")
        _, out, _ = self.run_cli(str(self.work), "--offline", "--types", "music")
        self.assertIn("A - T.mp3", out)
        self.assertNotIn("Inception (2010)", out)

    def test_no_subs_flag(self):
        self.touch("Inception.2010.1080p.BluRay.mkv", "Inception.2010.1080p.BluRay.srt")
        _, out, _ = self.run_cli(str(self.work), "--offline", "--no-subs")
        self.assertNotIn(".srt ->", out)

    def test_ai_without_a_key_says_so_and_carries_on(self):
        self.touch("Inception.2010.1080p.BluRay.mkv")
        code, out, err = self.run_cli(str(self.work), "--offline", "--ai")
        self.assertEqual(code, 0)
        self.assertIn("AI is not set up", err)

    def test_config_flag_and_version(self):
        _, out, _ = self.run_cli("--config")
        self.assertEqual(out.strip(), str(config.config_path()))
        with self.assertRaises(SystemExit):
            self.run_cli("--version")

    def test_missing_arguments(self):
        with self.assertRaises(SystemExit):
            self.run_cli()
        with self.assertRaises(SystemExit):
            self.run_cli(str(self.work), "--types", "bogus")

    def test_a_note_when_subfolders_of_a_system_folder_are_skipped(self):
        code, _, err = self.run_cli("/usr", "-r", "--offline", "--types", "pdf")
        self.assertIn("system folder", err)


if __name__ == "__main__":
    unittest.main()
