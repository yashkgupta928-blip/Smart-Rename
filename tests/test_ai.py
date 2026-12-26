import json
import unittest

from smartrename import ai, core, handlers
from tests.helpers import MockServer, TempEnv


def make_handler(reply="Sunset over the harbour.png"):
    def handler(path, headers, body):
        key = headers.get("x-api-key") or headers.get("authorization", "").replace("Bearer ", "")
        if key == "bad":
            return 401, {}, None
        data = json.loads(body)
        content = data["messages"][0]["content"]
        text = content if isinstance(content, str) else " ".join(b.get("text", "") for b in content if b.get("type") == "text")
        if "File type: music" in text:
            out = "Arijit Singh - Tum Hi Ho"
        elif "File type: pdf" in text:
            out = '"Northern Region Q3 Results"'
        elif "File type: video" in text:
            out = "UNKNOWN"
        else:
            out = reply
        if path.endswith("/messages"):
            return 200, {"content": [{"type": "text", "text": out}]}, None
        return 200, {"choices": [{"message": {"content": out}}]}, None
    return handler


class AiBase(TempEnv):
    def setUp(self):
        super().setUp()
        self.srv = MockServer(make_handler())
        self.addCleanup(self.srv.close)

    def ai_cfg(self, **ai):
        base = dict(enabled=True, provider="anthropic", api_key="good", base_url=self.srv.url, model="m")
        base.update(ai)
        return self.cfg(ai=base)

    def run_ai(self, names, **ai):
        files = [self.work / n for n in names]
        return core.build_plan(files, set(handlers.KINDS), self.ai_cfg(**ai), deep={"ai"})


class Suggestions(AiBase):
    def test_a_photo_with_nothing_inside_gets_a_suggested_name_sent_as_a_small_picture(self):
        self.jpg("screenshot.png")
        (row,) = self.run_ai(["screenshot.png"])
        self.assertEqual(row.dst.name, "Sunset over the harbour.png")  # the .png the model added is not doubled
        self.assertTrue(row.guess)
        body = json.loads(self.srv.requests[0][2])
        self.assertTrue(any(b.get("type") == "image" for b in body["messages"][0]["content"]))

    def test_it_never_runs_in_a_normal_scan(self):
        self.jpg("screenshot.png")
        rows = core.build_plan([self.work / "screenshot.png"], set(handlers.KINDS), self.ai_cfg())
        self.assertIsNone(rows[0].dst)
        self.assertEqual(self.srv.requests, [])

    def test_music_names_come_from_the_file_name(self):
        self.mp3("01 - arijit singh tum hi ho (official).mp3")
        (row,) = self.run_ai(["01 - arijit singh tum hi ho (official).mp3"])
        self.assertEqual(row.dst.name, "Arijit Singh - Tum Hi Ho.mp3")
        self.assertNotIn('"type": "image"', self.srv.requests[0][2].decode())

    def test_unknown_means_no_name(self):
        self.touch("random notes.mp4")
        (row,) = self.run_ai(["random notes.mp4"])
        self.assertIsNone(row.dst)
        self.assertIn("couldn't tell", row.note)

    def test_the_openai_style_provider(self):
        self.jpg("screenshot.png")
        (row,) = self.run_ai(["screenshot.png"], provider="openai", model="gpt")
        self.assertEqual(row.dst.name, "Sunset over the harbour.png")
        self.assertTrue(self.srv.requests[0][0].endswith("/chat/completions"))
        self.assertTrue(self.srv.requests[0][1]["authorization"].startswith("Bearer "))

    def test_ai_names_use_the_ai_template(self):
        self.jpg("screenshot.png")
        files = [self.work / "screenshot.png"]
        cfg = self.ai_cfg()
        cfg["templates"]["ai"] = "AI - {title}"
        rows = core.build_plan(files, set(handlers.KINDS), cfg, deep={"ai"})
        self.assertEqual(rows[0].dst.name, "AI - Sunset over the harbour.png")

    def test_not_ready_without_a_key_or_when_offline(self):
        self.assertFalse(ai.ready(self.cfg(ai={"enabled": True})))
        self.assertFalse(ai.ready(self.ai_cfg() | {"offline": True}))
        self.assertTrue(ai.ready(self.ai_cfg()))


class PdfText(AiBase):
    def make(self):
        self.pdf("a.pdf", [(24, "Annual Results 2026"), (11, "body text of the page goes here")])

    def test_pdf_text_is_only_sent_when_allowed(self):
        self.make()
        (row,) = self.run_ai(["a.pdf"])
        self.assertEqual(row.dst.name, "Annual Results 2026.pdf")
        self.assertEqual(self.srv.requests, [])

    def test_when_allowed_the_ai_improves_a_guessed_title(self):
        self.make()
        (row,) = self.run_ai(["a.pdf"], pdfs=True)
        self.assertEqual(row.dst.name, "Northern Region Q3 Results.pdf")
        self.assertIn("body text of the page", self.srv.requests[0][2].decode())


class Limits(AiBase):
    def test_a_rejected_key_stops_further_requests(self):
        self.jpg("a.png")
        self.jpg("b.png")
        rows = self.run_ai(["a.png", "b.png"], api_key="bad")
        self.assertEqual(len(self.srv.requests), 1)
        self.assertIn("rejected", rows[0].note)
        self.assertIn("rejected", rows[1].note)

    def test_per_run_limit(self):
        for n in ("a.png", "b.png", "c.png"):
            self.jpg(n)
        rows = self.run_ai(["a.png", "b.png", "c.png"], max_files=2)
        self.assertEqual([bool(r.dst) for r in rows], [True, True, False])
        self.assertIn("limit", rows[2].note)

    def test_daily_limit_is_shared_between_runs(self):
        for n in ("a.png", "b.png"):
            self.jpg(n)
        self.run_ai(["a.png"], daily_limit=1)
        (row,) = self.run_ai(["b.png"], daily_limit=1)
        self.assertIsNone(row.dst)
        self.assertIn("daily limit", row.note)
        self.assertEqual(ai.left_today(self.ai_cfg(daily_limit=1)), 0)

    def test_the_same_file_is_not_asked_twice(self):
        self.jpg("a.png")
        self.run_ai(["a.png"])
        self.run_ai(["a.png"])
        self.assertEqual(len(self.srv.requests), 1)


class Safety(AiBase):
    def test_plain_http_is_refused_except_for_the_local_machine(self):
        self.jpg("a.png")
        (row,) = self.run_ai(["a.png"], base_url="http://example.com")
        self.assertIn("https", row.note)
        self.assertEqual(self.srv.requests, [])

    def test_the_key_is_never_forwarded_by_a_redirect(self):
        other = MockServer(make_handler())
        self.addCleanup(other.close)
        redirecting = MockServer(lambda *a: (302, {}, {"Location": other.url + "/v1/messages"}))
        self.addCleanup(redirecting.close)
        self.jpg("a.png")
        (row,) = self.run_ai(["a.png"], base_url=redirecting.url)
        self.assertIsNone(row.dst)
        self.assertEqual(other.requests, [])

    def test_nothing_is_sent_for_files_that_can_be_named_without_it(self):
        self.touch("Inception.2010.1080p.BluRay.mkv")
        self.run_ai(["Inception.2010.1080p.BluRay.mkv"])
        self.assertEqual(self.srv.requests, [])

    def test_provider_name_is_shown_to_the_user(self):
        self.assertEqual(ai.provider_name(self.cfg(ai={"provider": "anthropic"})), "Anthropic")
        self.assertEqual(ai.provider_name(self.cfg(ai={"provider": "openai", "base_url": "https://api.groq.com/openai/v1"})),
                         "api.groq.com")


if __name__ == "__main__":
    unittest.main()
