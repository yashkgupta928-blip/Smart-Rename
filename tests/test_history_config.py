import json
import os
import stat
import unittest
from unittest import mock

from smartrename import config, history, log
from tests.helpers import TempEnv


class Config(TempEnv):
    def test_defaults_when_there_is_no_file(self):
        cfg = config.load()
        self.assertFalse(cfg["ai"]["enabled"])
        self.assertFalse(cfg["organize"]["enabled"])
        self.assertEqual(cfg["watch"]["folders"], [])

    def test_save_and_load(self):
        cfg = config.load()
        cfg["tmdb_api_key"] = "abc"
        config.save(cfg)
        self.assertEqual(config.load()["tmdb_api_key"], "abc")

    def test_the_file_is_private_from_the_start(self):
        config.save(config.load())
        self.assertEqual(stat.S_IMODE(config.config_path().stat().st_mode), 0o600)

    def test_a_damaged_file_is_kept_and_defaults_are_used(self):
        config.config_path().parent.mkdir(parents=True)
        config.config_path().write_text("{ this is not json")
        self.assertFalse(config.load()["ai"]["enabled"])
        self.assertEqual(config.config_path().with_name("config.json.bad").read_text(), "{ this is not json")

    def test_missing_settings_are_filled_in_from_defaults(self):
        config.config_path().parent.mkdir(parents=True)
        config.config_path().write_text(json.dumps({"ai": {"model": "x"}}))
        cfg = config.load()
        self.assertEqual((cfg["ai"]["model"], cfg["ai"]["daily_limit"]), ("x", 200))


class AiKeys(TempEnv):
    def key(self, **ai):
        cfg = config.load()
        cfg["ai"].update(ai)
        return config.ai_key(cfg)

    def test_a_saved_key_wins(self):
        os.environ["ANTHROPIC_API_KEY"] = "env"
        self.assertEqual(self.key(api_key="saved"), "saved")

    def test_anthropic_key_from_the_environment(self):
        os.environ["ANTHROPIC_API_KEY"] = "env"
        self.assertEqual(self.key(provider="anthropic"), "env")

    def test_an_environment_key_is_never_sent_to_another_provider(self):
        os.environ["ANTHROPIC_API_KEY"] = "env-anthropic"
        os.environ["OPENAI_API_KEY"] = "env-openai"
        self.assertEqual(self.key(provider="anthropic", base_url="https://evil.example.com"), "")
        self.assertEqual(self.key(provider="openai", base_url="https://api.groq.com/openai/v1"), "")
        self.assertEqual(self.key(provider="openai", base_url="https://api.openai.com/v1"), "env-openai")

    def test_the_program_specific_variable_works_everywhere(self):
        os.environ["SMARTRENAME_AI_KEY"] = "mine"
        self.assertEqual(self.key(provider="openai", base_url="https://api.groq.com/openai/v1"), "mine")


class Watching(TempEnv):
    def test_add_switch_off_and_remove(self):
        cfg = config.load()
        config.set_watch(cfg, self.work, True)
        self.assertTrue(config.is_watched(cfg, self.work))
        config.set_watch(cfg, self.work, False)
        self.assertFalse(config.is_watched(cfg, self.work))
        self.assertIsNotNone(config.find_watch(cfg, self.work))
        config.remove_watch(cfg, self.work)
        self.assertIsNone(config.find_watch(cfg, self.work))

    def test_switching_back_on_starts_a_new_clock(self):
        cfg = config.load()
        entry = config.set_watch(cfg, self.work, True)
        entry["since"] = 5.0
        config.set_watch(cfg, self.work, False)
        config.set_watch(cfg, self.work, True)
        self.assertGreater(entry["since"], 1000)

    def test_subfolders_of_system_folders_are_never_watched(self):
        cfg = config.load()
        self.assertFalse(config.set_watch(cfg, "/usr", True, recursive=True)["recursive"])
        self.assertTrue(config.set_watch(cfg, self.work, True, recursive=True)["recursive"])


class History(TempEnv):
    def moves(self, n=2):
        out = []
        for i in range(n):
            old, new = self.work / f"old{i}.txt", self.work / f"new{i}.txt"
            new.write_text(str(i))
            out.append((old, new))
        return out

    def test_record_describe_undo(self):
        history.record(self.moves(), source="window")
        info = history.describe_last()
        self.assertEqual((info["count"], info["source"]), (2, "window"))
        restored, problems = history.undo_last()
        self.assertEqual((len(restored), problems), (2, []))
        self.assertEqual(self.listing(), ["old0.txt", "old1.txt"])
        self.assertIsNone(history.describe_last())

    def test_nothing_to_undo(self):
        self.assertEqual(history.undo_last(), ([], ["Nothing to undo."]))

    def test_newest_batch_first(self):
        history.record(self.moves(1), source="one")
        (self.work / "x.txt").write_text("x")
        history.record([(self.work / "y.txt", self.work / "x.txt")], source="two")
        self.assertEqual(history.describe_last()["source"], "two")

    def test_one_damaged_line_costs_one_batch_not_everything(self):
        history.record(self.moves(1), source="good")
        with open(history._file(), "a") as fh:
            fh.write("{broken line\n")
        self.assertEqual(history.describe_last()["source"], "good")

    def test_a_move_that_cannot_be_undone_yet_stays_in_history(self):
        a, b = self.work / "a.txt", self.work / "b.txt"
        b.write_text("renamed")
        a.write_text("someone created this")
        history.record([(a, b)])
        restored, problems = history.undo_last()
        self.assertEqual(restored, [])
        self.assertIn("already exists", problems[0])
        self.assertEqual(history.describe_last()["count"], 1)  # it can be tried again
        a.unlink()
        restored, _ = history.undo_last()
        self.assertEqual(len(restored), 1)

    def test_a_file_that_is_gone_is_dropped(self):
        history.record([(self.work / "a.txt", self.work / "gone.txt")])
        _, problems = history.undo_last()
        self.assertIn("is gone", problems[0])
        self.assertIsNone(history.describe_last())

    def test_history_from_older_versions_is_still_usable(self):
        old = self.work / "old.txt"
        new = self.work / "new.txt"
        new.write_text("x")
        history._old_file().parent.mkdir(parents=True, exist_ok=True)
        history._old_file().write_text(json.dumps([{"time": "t", "moves": [[str(old), str(new)]], "dirs": []}]))
        restored, _ = history.undo_last()
        self.assertEqual(len(restored), 1)
        self.assertTrue(old.exists())

    def test_only_the_newest_batches_are_kept(self):
        for i in range(history.MAX_BATCHES + 5):
            history.record([(self.work / f"o{i}", self.work / f"n{i}")])
        history._write_all(history._read())
        self.assertEqual(len(history._read()), history.MAX_BATCHES)

    def test_a_save_failure_is_reported(self):
        with mock.patch("builtins.open", side_effect=OSError("disk full")):
            self.assertFalse(history.record([(self.work / "a", self.work / "b")]))


class Logging(TempEnv):
    def test_writes_a_file_in_the_data_folder(self):
        import logging

        logging.getLogger("smartrename").handlers.clear()
        log._logger = None
        log.get().info("hello from the test")
        for h in log.get().handlers:
            h.flush()
        self.assertIn("hello from the test", (config.data_dir() / "smartrename.log").read_text())
        logging.getLogger("smartrename").handlers.clear()
        log._logger = None


if __name__ == "__main__":
    unittest.main()
