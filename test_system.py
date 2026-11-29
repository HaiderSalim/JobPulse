import os
import sys
import unittest
from unittest.mock import patch
import pandas as pd

sys.path.insert(0, os.path.abspath(os.path.dirname(__file__)))
import job_pulse


SAMPLE_CV_TEXT = """
HAIDER SALIM
Cloud & DevOps Software Engineer
Email: test@example.com | GitHub: https://github.com/HaiderSalim

TECHNICAL SKILLS
Languages: Python, TypeScript, SQL, Bash
Cloud & Containers: AWS, Docker, Kubernetes, Terraform, Linux, GitHub Actions, Jenkins, FastAPI, PostgreSQL

WORK EXPERIENCE
Software / Support Consultant — New Elevation (Dec 2025 – Present)
Operated AWS EC2, Lambda, S3, Kafka, Flink, and Jenkins CI/CD pipelines on Linux.
"""

MOCK_TOKYODEV_LISTING_HTML = """
<html><body>
  <div class="job-card">
    <div class="company"><a href="/companies/acme-cloud">Acme Cloud</a></div>
    <div class="posting">
      <a href="/companies/acme-cloud/jobs/cloud-devops-engineer">Cloud &amp; DevOps Engineer</a>
      <span>Apply from abroad | Fully remote | No Japanese required</span>
    </div>
  </div>
</body></html>
"""

MOCK_TOKYODEV_DETAIL_HTML = """
<html><body>
  <main>
    <h1>Cloud &amp; DevOps Engineer</h1>
    <p>Looking for 1+ years of Python, AWS, Docker, Terraform, and GitHub Actions experience.
       Full visa sponsorship provided. No Japanese required.</p>
  </main>
</body></html>
"""


class TestJobPulseCore(unittest.TestCase):
    """Deterministic offline unit test suite for JobPulse classification, NLP ranking, and parsers."""

    def test_visa_sponsorship_detection(self):
        self.assertEqual(
            job_pulse.detect_visa_sponsorship(
                "Backend Engineer",
                "We offer full visa sponsorship and relocation support.",
            ),
            "Sponsored",
        )
        self.assertEqual(
            job_pulse.detect_visa_sponsorship(
                "DevOps Engineer",
                "Overseas applicants welcome. We will sponsor a work visa and handle your COE.",
            ),
            "Sponsored",
        )
        self.assertEqual(
            job_pulse.detect_visa_sponsorship(
                "Python Engineer",
                "Note: No visa sponsorship is available for this position.",
            ),
            "No Sponsorship",
        )
        self.assertEqual(
            job_pulse.detect_visa_sponsorship(
                "Software Engineer",
                "Japan residents only. Must currently reside in Japan with valid working rights.",
            ),
            "No Sponsorship",
        )
        # Negative statement overrides generic visa mention
        self.assertEqual(
            job_pulse.detect_visa_sponsorship(
                "Engineer",
                "Regarding visa sponsorship: No visa sponsorship provided at this time.",
            ),
            "No Sponsorship",
        )
        self.assertEqual(
            job_pulse.detect_visa_sponsorship(
                "Backend Developer",
                "Looking for a Python developer with FastAPI and PostgreSQL experience.",
            ),
            "Unspecified",
        )

    def test_jlpt_detection_and_hierarchy(self):
        self.assertEqual(
            job_pulse.detect_jlpt_requirement("Backend Engineer", "No Japanese required. English-only team."),
            "None",
        )
        self.assertEqual(
            job_pulse.detect_jlpt_requirement(
                "Data Engineer",
                "No Japanese required. Optional lessons offered for JLPT N2.",
            ),
            "None",
        )
        self.assertEqual(
            job_pulse.detect_jlpt_requirement("Cloud Engineer", "Conversational Japanese (JLPT N3 or higher)."),
            "N3",
        )
        self.assertEqual(
            job_pulse.detect_jlpt_requirement("Product Manager", "Requires business Japanese (JLPT N2 level required)."),
            "N2",
        )
        self.assertEqual(
            job_pulse.detect_jlpt_requirement("Engineering Lead", "Native/fluent Japanese (JLPT N1 certified)."),
            "N1",
        )
        self.assertEqual(
            job_pulse.detect_jlpt_requirement("Python Developer", "Looking for AWS and Docker expertise."),
            "Unspecified",
        )
        self.assertLess(job_pulse.JLPT_RANK["none"], job_pulse.JLPT_RANK["n3"])
        self.assertLess(job_pulse.JLPT_RANK["n3"], job_pulse.JLPT_RANK["n2"])
        self.assertLess(job_pulse.JLPT_RANK["n2"], job_pulse.JLPT_RANK["n1"])

    def test_extract_required_experience_and_seniority_gate(self):
        self.assertEqual(
            job_pulse.extract_required_experience("Junior DevOps Engineer", "1-2 years of Linux and Docker experience."),
            1.0,
        )
        senior_years = job_pulse.extract_required_experience(
            "Staff Cloud Architect",
            "Lead multi-region infrastructure architecture.",
            strict_seniority_gate=True,
        )
        self.assertGreaterEqual(senior_years, 5.0)

    def test_tfidf_composite_matching_ranks_relevant_role_higher(self):
        jobs_df = pd.DataFrame(
            [
                {
                    "title": "Cloud & DevOps Engineer",
                    "description": "Python, AWS, Docker, Terraform, Kubernetes, Linux, and GitHub Actions CI/CD.",
                    "visa_status": "Sponsored",
                },
                {
                    "title": "iOS Swift UI Designer",
                    "description": "SwiftUI, Sketch, Figma, mobile consumer animations for iPhone apps.",
                    "visa_status": "No Sponsorship",
                },
            ]
        )
        skills = ["Python", "AWS", "Docker", "Terraform", "Kubernetes", "Linux", "GitHub Actions"]
        scored = job_pulse.compute_composite_matches(
            jobs_df,
            cv_text=SAMPLE_CV_TEXT,
            cv_skills=skills,
            target_role="Cloud DevOps Engineer",
            search_terms=["DevOps Engineer", "Cloud Engineer"],
            prefer_visa=True,
        )
        self.assertGreater(scored.loc[0, "Match_%"], 65.0)
        self.assertGreater(scored.loc[0, "Match_%"], scored.loc[1, "Match_%"] + 30.0)
        self.assertIn("Docker", scored.loc[0, "Matched_Skills"])
        self.assertIn("Terraform", scored.loc[0, "Matched_Skills"])

    def test_dynamic_cv_parser_from_text(self):
        parser = job_pulse.DynamicCVParser(cv_text=SAMPLE_CV_TEXT)
        skills = parser.extract_dynamic_skills()
        role = parser.extract_target_role()
        queries = parser.generate_dynamic_queries(role, skills)
        self.assertTrue(any(s.lower() == "python" for s in skills))
        self.assertTrue(any(s.lower() == "docker" for s in skills))
        self.assertGreater(len(queries), 0)

    def test_example_configuration_loads_cleanly(self):
        cfg_path = os.path.join(os.path.dirname(__file__), "job_pulse.example.config")
        if not os.path.exists(cfg_path):
            cfg_path = os.path.join(os.path.dirname(__file__), "job_finder.example.config")
        loaded = job_pulse.load_configuration(cfg_path)
        self.assertIn("profile", loaded)
        self.assertIn("search_settings", loaded)
        self.assertIsInstance(loaded["search_settings"]["target_platforms"], list)

    def test_tokyodev_scraper_parsing_with_mocked_http(self):
        def fake_request(url, *args, **kwargs):
            if url.rstrip("/").endswith("/jobs"):
                return MOCK_TOKYODEV_LISTING_HTML
            return MOCK_TOKYODEV_DETAIL_HTML

        with patch.object(job_pulse, "smart_request", side_effect=fake_request):
            df = job_pulse.scrape_tokyodev()
        self.assertEqual(len(df), 1)
        self.assertEqual(df.iloc[0]["company"], "Acme Cloud")
        self.assertEqual(df.iloc[0]["visa_status"], "Sponsored")
        self.assertEqual(df.iloc[0]["required_jlpt"], "None")
        self.assertTrue(bool(df.iloc[0]["is_remote"]))

    @unittest.skipUnless(
        os.environ.get("RUN_LIVE_SCRAPER_TESTS") == "1",
        "Live external scraper check skipped unless RUN_LIVE_SCRAPER_TESTS=1",
    )
    def test_live_scrapers(self):
        df = job_pulse.scrape_tokyodev()
        self.assertFalse(df.empty)


if __name__ == "__main__":
    unittest.main()
