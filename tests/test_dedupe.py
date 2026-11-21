"""The same job listed twice (repost, another country, LinkedIn and the company board) is kept once."""
import os
import shutil
import tempfile
import unittest
from unittest import mock

os.environ["JOBSEARCH_DATA"] = os.environ.setdefault("JOBSEARCH_TEST_DATA", tempfile.mkdtemp())  # one temp dir for all test modules
os.environ["JOBSEARCH_SNAPSHOT"] = "off"  # no Chrome during tests
os.environ["JOBSEARCH_CONFIG"] = os.environ.setdefault("JOBSEARCH_TEST_CONFIG", tempfile.mkdtemp())  # never your real credentials

from jobsearch import alerts, dedupe, fetch, jobs, paths  # noqa: E402  (must follow JOBSEARCH_DATA)

CONFIG = """sources:
  linkedin_alerts: true
filters: {title_include: [engineer], title_exclude: [], locations: ["z[uü]rich", switzerland]}
score_terms: {}
min_score: 0
"""


def digest(*ads):
    blocks = [f"{title}\n{company}\n{where}\nView job: https://www.linkedin.com/comm/jobs/view/{n}/?trackingId=x\n"
              for n, company, title, where in ads]
    return "Your job alert for Engineer\n\n" + "\n---------------------------------------------------------\n\n".join(blocks)


def email(body, date="Tue, 20 Oct 2026 09:18:00 +0200"):
    return {"id": "1", "message_id": "<1@x>", "date": date, "from": "jobalerts-noreply@linkedin.com",
            "subject": "Jobs", "snippet": "", "body": body}


class Keys(unittest.TestCase):
    def test_same_job_despite_tags_case_and_legal_form(self):
        self.assertEqual(dedupe.key("Acme AG", "Senior Engineer (80-100%, f/m/d)"),
                         dedupe.key("ACME", "senior engineer – all genders"))
        self.assertNotEqual(dedupe.key("Acme", "Senior Engineer"), dedupe.key("Acme", "Staff Engineer"))
        self.assertNotEqual(dedupe.key("Acme", "Senior Engineer"), dedupe.key("Other", "Senior Engineer"))


class Duplicates(unittest.TestCase):
    def setUp(self):
        self.assertNotEqual(paths.DATA, paths.REPO / "data", "tests must not touch the real data repo")
        paths.SEARCH.mkdir(parents=True, exist_ok=True)
        (paths.SEARCH / "config.yaml").write_text(CONFIG)
        for p in (paths.SEARCH / "blocklist.yaml", paths.SEARCH / "seen.txt"):
            p.unlink(missing_ok=True)
        shutil.rmtree(paths.JOBS, ignore_errors=True)
        self.inbox = []
        self.patch = mock.patch.dict(fetch.FETCHERS, {"linkedin_alerts": alerts.fetcher("linkedin_alerts", lambda *a, **k: self.inbox)})
        self.patch.start()

    def tearDown(self):
        self.patch.stop()

    def old_job(self, status="new", text="Full advert text.", url="https://acme.example/jobs/1", extra=None):
        job_id = jobs.create_job("Acme AG", "Platform Engineer (f/m/d)", "Zurich", url, "greenhouse:acme", text, 3, extra)
        if status != "new":
            jobs.set_status(job_id, status)
        return job_id

    def test_untouched_job_is_replaced_by_the_newest_listing(self):
        old = self.old_job()
        self.inbox = [email(digest((111, "Acme AG", "Platform Engineer", "Zurich, Switzerland")))]
        _, new, _ = fetch.run()
        self.assertEqual(new, [])  # not new to you
        [j] = jobs.all_jobs()
        self.assertNotEqual(j["id"], old)
        self.assertEqual((j["url"], j["location"]), ("https://www.linkedin.com/jobs/view/111/", "Zurich, Switzerland"))
        self.assertEqual([x["url"] for x in j["also_listed"]], ["https://acme.example/jobs/1"])
        self.assertNotIn("summary_only", j)  # the older full advert text is kept
        self.assertIn("Full advert text.", jobs.load(j["id"])["body"])
        self.assertEqual(fetch.run()[1], [])
        self.assertEqual(len(jobs.all_jobs()), 1)

    def test_job_you_dealt_with_stays_put_and_remembers_the_link(self):
        for status in ("skipped", "applied", "acknowledged"):
            with self.subTest(status):
                shutil.rmtree(paths.JOBS, ignore_errors=True)
                (paths.SEARCH / "seen.txt").unlink(missing_ok=True)
                old = self.old_job(status)
                self.inbox = [email(digest((222, "Acme", "Platform Engineer", "Zurich")))]
                self.assertEqual(fetch.run()[1], [])
                [j] = jobs.all_jobs()
                self.assertEqual((j["id"], j["status"]), (old, status))
                self.assertEqual(j["also_listed"], [{"url": "https://www.linkedin.com/jobs/view/222/", "location": "Zurich",
                                                     "source": "linkedin_alerts:linkedin_alerts", "seen": "2026-10-20"}])

    def test_new_job_with_your_files_is_not_removed(self):
        old = self.old_job()
        (paths.JOBS / old / "notes.md").write_text("why I like it")
        self.inbox = [email(digest((333, "Acme", "Platform Engineer", "Zurich")))]
        fetch.run()
        [j] = jobs.all_jobs()
        self.assertEqual((j["id"], len(j["also_listed"])), (old, 1))

    def test_two_listings_in_one_fetch_become_one_job(self):
        self.inbox = [email(digest((1, "Acme", "Platform Engineer", "Zurich"), (2, "Acme", "Platform Engineer", "Switzerland")))]
        _, new, _ = fetch.run()
        self.assertEqual(len(new), 1)
        [j] = jobs.all_jobs()
        self.assertEqual(len(j["also_listed"]), 1)

    def test_dry_run_changes_nothing(self):
        self.old_job()
        self.inbox = [email(digest((444, "Acme", "Platform Engineer", "Zurich")))]
        self.assertEqual(fetch.run(dry_run=True)[1], [])
        self.assertNotIn("also_listed", jobs.all_jobs()[0])

    def test_cleanup_folds_saved_duplicates(self):
        kept = self.old_job("skipped")
        dup = self.old_job(url="https://www.linkedin.com/jobs/view/5/", text="summary", extra={"summary_only": True})
        a = jobs.create_job("Beta", "Engineer", "Zurich", "https://beta.example/1", "x", "", 1, {"fetched": "2026-10-01"})
        b = jobs.create_job("Beta", "Engineer", "Zurich", "https://beta.example/2", "x", "")
        self.assertEqual(sorted(dedupe.cleanup(dry_run=True)), sorted([(kept, [dup]), (b, [a])]))
        self.assertEqual(len(jobs.all_jobs()), 4)
        dedupe.cleanup()
        self.assertEqual(sorted(j["id"] for j in jobs.all_jobs()), sorted([kept, b]))
        self.assertEqual(jobs.load(kept)["status"], "skipped")
        self.assertEqual(jobs.load(b)["first_seen"], "2026-10-01")


if __name__ == "__main__":
    unittest.main()
