import os
import sys
import tempfile
import unittest
from unittest.mock import patch

import pandas as pd
from docx import Document

sys.path.insert(0, os.path.abspath(os.path.dirname(__file__)))
import copilot_sources
import copilot_stager
import copilot_tailor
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
    """Deterministic offline unit test suite for JobPulse Career Copilot discovery, NLP ranking, and packet generation."""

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
                "Engineer",
                "Regarding visa sponsorship: No visa sponsorship provided at this time.",
            ),
            "No Sponsorship",
        )

    def test_jlpt_detection_and_hierarchy(self):
        self.assertEqual(
            job_pulse.detect_jlpt_requirement("Backend Engineer", "No Japanese required. English-only team."),
            "None",
        )
        self.assertEqual(
            job_pulse.detect_jlpt_requirement("DevOps Engineer", "Language Requirements Japanese: Not Required English: Business Level"),
            "None",
        )
        self.assertEqual(
            job_pulse.detect_jlpt_requirement("Cloud Engineer", "Conversational Japanese (JLPT N3 or higher)."),
            "N3",
        )
        self.assertLess(job_pulse.JLPT_RANK["none"], job_pulse.JLPT_RANK["n3"])
        self.assertLess(job_pulse.JLPT_RANK["n3"], job_pulse.JLPT_RANK["n1"])

    def test_extract_required_experience_and_seniority_gate(self):
        self.assertEqual(
            job_pulse.extract_required_experience("Junior DevOps Engineer", "1-2 years of Linux and Docker experience."),
            1.0,
        )
        # Company descriptions mentioning 'leading company' or 'senior engineers' must NOT falsely inflate years
        self.assertEqual(
            job_pulse.extract_required_experience(
                "Global Internship Program - Full Stack",
                "Getting insights into how a leading Cloud Security company develops its products alongside senior engineers.",
            ),
            0.5,
        )
        self.assertEqual(
            job_pulse.extract_required_experience(
                "Software Engineer",
                "Join a leading platform team and collaborate with senior engineers and engineering managers.",
            ),
            1.5,
        )
        mid_level_floor = job_pulse.extract_required_experience(
            "Frontend Engineer (React Native)",
            "Minimum Experience Mid-level or above. 1+ year React preferred.",
        )
        self.assertGreaterEqual(mid_level_floor, 3.0)
        senior_years = job_pulse.extract_required_experience(
            "Staff Cloud Architect",
            "Lead multi-region infrastructure architecture.",
            strict_seniority_gate=True,
        )
        self.assertGreaterEqual(senior_years, 5.0)

    def test_target_engineering_role_filter_rejects_noise(self):
        self.assertTrue(copilot_sources.is_target_engineering_role("Cloud & DevOps Engineer"))
        self.assertTrue(copilot_sources.is_target_engineering_role("Full Stack Software Engineer"))
        self.assertFalse(copilot_sources.is_target_engineering_role("Consulting Nurse"))
        self.assertFalse(copilot_sources.is_target_engineering_role("Audio Transcription Adjudicator V2 - Portuguese"))
        self.assertFalse(copilot_sources.is_target_engineering_role("Robotics Perception Engineer"))
        self.assertFalse(copilot_sources.is_target_engineering_role("Finance Systems Engineer"))

    def test_stager_field_mapper_handles_custom_fields_and_unknowns(self):
        profile = copilot_tailor.load_candidate_profile(
            os.path.join(os.path.dirname(__file__), "candidate_profile.example.json")
        )
        info = {
            "full_name": "Haider Salim",
            "email": "haider@example.com",
            "portfolio": "https://haidersalim.netlify.app",
            "cover_letter_note": "A" * 1500,
        }
        job_row = {"site": "JapanDev", "company": "Rakuten", "title": "DevOps Engineer"}

        self.assertEqual(
            copilot_stager.match_field_value("How did you hear about us?", "text", info, profile, job_row),
            "Japan Dev",
        )
        msg = copilot_stager.match_field_value("Message to Rakuten Group", "textarea", info, profile, job_row, max_length=1200)
        self.assertIsNotNone(msg)
        self.assertLessEqual(len(msg), 1200)
        self.assertEqual(
            copilot_stager.match_field_value("Do you require visa sponsorship?", "select", info, profile, job_row),
            "Yes",
        )
        # Truly unknown custom question returns None so interactive/LLM fallback handles it
        self.assertIsNone(
            copilot_stager.match_field_value("Favorite favorite_custom_pet_name", "text", info, profile, job_row)
        )

    def test_stager_generates_cover_letter_on_the_spot_when_missing(self):
        profile = copilot_tailor.load_candidate_profile(
            os.path.join(os.path.dirname(__file__), "candidate_profile.example.json")
        )
        info = {
            "full_name": "Haider Salim",
            "email": "haider@example.com",
            "resume_path": "",
            "cover_letter_path": "",
            "cover_letter_note": "",
        }
        job_row = {
            "company": "Stripe",
            "title": "Cloud & DevOps Engineer",
            "location": "Remote (Worldwide)",
            "description": "AWS, Terraform, Kubernetes, Docker, Python, and GitHub Actions CI/CD.",
        }
        with tempfile.TemporaryDirectory() as tmpdir:
            with patch.object(copilot_tailor, "try_convert_docx_to_pdf", return_value=None):
                updated = copilot_stager.ensure_on_the_spot_documents(
                    info,
                    profile=profile,
                    job_row=job_row,
                    page=None,
                    output_root=tmpdir,
                )
            self.assertTrue(os.path.exists(updated["cover_letter_path"]))
            self.assertTrue(os.path.exists(updated["resume_path"]))
            self.assertIn("Stripe", updated["cover_letter_note"])
            cl_doc = Document(updated["cover_letter_path"])
            cl_text = "\n".join(p.text for p in cl_doc.paragraphs)
            self.assertIn("Stripe", cl_text)

    def test_application_tracker_deduplicates_and_writes_csv(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            hist = os.path.join(tmpdir, "history.json")
            csv_p = os.path.join(tmpdir, "tracker.csv")
            tracker = copilot_stager.ApplicationTracker(history_path=hist, csv_path=csv_p)
            self.assertIsNone(tracker.is_already_applied("https://boards.greenhouse.io/acme/jobs/123", "Acme", "DevOps Engineer"))
            tracker.record(
                "https://boards.greenhouse.io/acme/jobs/123?utm_source=test",
                "Acme",
                "DevOps Engineer",
                "APPLIED",
                notes="Confirmed",
            )
            # Re-instantiate from disk and verify deduplication by URL (ignoring query params) AND by company+title
            tracker2 = copilot_stager.ApplicationTracker(history_path=hist, csv_path=csv_p)
            self.assertIsNotNone(tracker2.is_already_applied("https://boards.greenhouse.io/acme/jobs/123"))
            self.assertIsNotNone(tracker2.is_already_applied("https://other-url.example/apply", "Acme", "DevOps Engineer"))
            self.assertTrue(os.path.exists(csv_p))
            df = pd.read_csv(csv_p)
            self.assertEqual(len(df), 1)
            self.assertEqual(df.iloc[0]["status"], "APPLIED")

    def test_expanded_field_mapper_covers_eeo_salary_skills_and_cache(self):
        profile = copilot_tailor.load_candidate_profile(
            os.path.join(os.path.dirname(__file__), "candidate_profile.example.json")
        )
        info = {"full_name": "Haider Salim", "email": "haider@example.com", "years_of_experience": 1.5}
        job_row = {"site": "JapanDev", "company": "Acme", "title": "Cloud Engineer", "location": "Tokyo, Japan"}
        cache = {"favorite editor": "VS Code"}

        self.assertEqual(
            copilot_stager.match_field_value("Gender (Voluntary)", "select", info, profile, job_row),
            "Decline to self-identify",
        )
        self.assertEqual(
            copilot_stager.match_field_value("Have you previously worked at Acme?", "radio", info, profile, job_row),
            "No",
        )
        self.assertEqual(
            copilot_stager.match_field_value("Do you have experience with AWS?", "radio", info, profile, job_row),
            "Yes",
        )
        self.assertEqual(
            copilot_stager.match_field_value("Expected Salary (JPY)", "number", info, profile, job_row),
            "5500000",
        )
        self.assertEqual(
            copilot_stager.match_field_value("Favorite Editor", "text", info, profile, job_row, answer_cache=cache),
            "VS Code",
        )

    def test_fake_remote_vs_true_worldwide_eor_classifier(self):
        us_locked = copilot_sources.classify_global_accessibility(
            "Remote DevOps Engineer",
            "Remote",
            "Remote",
            "This is a fully remote role. Candidates must reside in the United States (W-2 only).",
        )
        self.assertEqual(us_locked["eligibility"], "Restricted")
        self.assertIn("Restricted", us_locked["remote_scope"])

        ca_locked = copilot_sources.classify_global_accessibility(
            "Security Software Engineer",
            "Remote (Canada)",
            "Remote (Canada)",
            "Join our Canadian engineering team.",
        )
        self.assertEqual(ca_locked["eligibility"], "Restricted")

        turkey_title_locked = copilot_sources.classify_global_accessibility(
            "Junior Software Engineer (Turkey)",
            "Worldwide Remote",
            "Worldwide",
            "Work remotely from Turkey.",
        )
        self.assertEqual(turkey_title_locked["eligibility"], "Restricted")

        israel_locked = copilot_sources.classify_global_accessibility(
            "Backend Engineer",
            "Remote, Israel",
            "Remote, Israel",
            "Join our engineering team.",
        )
        self.assertEqual(israel_locked["eligibility"], "Restricted")

        canonical_global = copilot_sources.classify_global_accessibility(
            "Site Reliability Engineer",
            "Home based - Worldwide",
            "Home based - Worldwide",
            "Our distributed team works across countries (US, UK, Germany, Japan) and hires globally.",
        )
        self.assertEqual(canonical_global["eligibility"], "Eligible")
        self.assertEqual(canonical_global["remote_scope"], "Remote (Worldwide)")

        true_worldwide = copilot_sources.classify_global_accessibility(
            "Platform Engineer",
            "Remote - Global",
            "Worldwide",
            "Work from anywhere! We hire globally via Deel or B2B contractor agreements.",
        )
        self.assertEqual(true_worldwide["eligibility"], "Eligible")
        self.assertEqual(true_worldwide["hiring_track"], "worldwide_eor")
        self.assertEqual(true_worldwide["remote_scope"], "Remote (Worldwide)")

        japan_sponsor = copilot_sources.classify_global_accessibility(
            "Cloud Engineer",
            "Tokyo, Japan",
            "Worldwide",
            "Overseas applicants welcome. Full visa sponsorship and relocation to Tokyo provided.",
        )
        self.assertEqual(japan_sponsor["eligibility"], "Eligible")
        self.assertEqual(japan_sponsor["hiring_track"], "japan_sponsored")

    def test_direct_greenhouse_and_lever_ats_feeds_filter_geo_locked_jobs(self):
        fake_gh_payload = {
            "jobs": [
                {
                    "title": "Cloud Infrastructure Engineer",
                    "location": {"name": "Remote - Worldwide"},
                    "absolute_url": "https://boards.greenhouse.io/canonical/jobs/101",
                    "content": "<p>Work from anywhere globally using AWS, Terraform, Kubernetes, and Python.</p>",
                },
                {
                    "title": "DevOps Engineer (US Only)",
                    "location": {"name": "Remote - US"},
                    "absolute_url": "https://boards.greenhouse.io/canonical/jobs/102",
                    "content": "<p>Must reside in the US. W-2 only.</p>",
                },
            ]
        }
        df_gh = copilot_sources.scrape_greenhouse_boards(
            boards=["canonical"],
            request_json_fn=lambda _url: fake_gh_payload,
            max_age_hours=0,
        )
        self.assertEqual(len(df_gh), 1)
        self.assertEqual(df_gh.iloc[0]["company"], "Canonical")
        self.assertEqual(df_gh.iloc[0]["remote_scope"], "Remote (Worldwide)")

        fake_lever_payload = [
            {
                "text": "Full Stack Engineer (TypeScript & Postgres)",
                "categories": {"location": "Remote - Global", "commitment": "Full-Time"},
                "hostedUrl": "https://jobs.lever.co/supabase/abc",
                "applyUrl": "https://jobs.lever.co/supabase/abc/apply",
                "descriptionPlain": "100% distributed team hiring worldwide via Deel EOR.",
            }
        ]
        df_lv = copilot_sources.scrape_lever_boards(
            companies=["toptal"],
            request_json_fn=lambda _url: fake_lever_payload,
            max_age_hours=0,
        )
        self.assertEqual(len(df_lv), 1)
        self.assertEqual(df_lv.iloc[0]["company"], "Toptal")
        self.assertEqual(df_lv.iloc[0]["hiring_track"], "worldwide_eor")

        fake_ashby_payload = {
            "jobs": [
                {
                    "title": "Software Engineer - Infrastructure",
                    "location": "Remote - Global",
                    "isRemote": True,
                    "isListed": True,
                    "jobUrl": "https://jobs.ashbyhq.com/supabase/123",
                    "applyUrl": "https://jobs.ashbyhq.com/supabase/123/application",
                    "descriptionPlain": "Work from anywhere globally using Postgres, AWS, and Docker.",
                },
                {
                    "title": "Backend Engineer",
                    "location": "San Francisco, CA",
                    "isRemote": False,
                    "isListed": True,
                    "jobUrl": "https://jobs.ashbyhq.com/supabase/456",
                    "descriptionPlain": "Must reside in United States.",
                },
            ]
        }
        df_ash = copilot_sources.scrape_ashby_boards(
            boards=["supabase"],
            request_json_fn=lambda _url: fake_ashby_payload,
            max_age_hours=0,
        )
        self.assertEqual(len(df_ash), 1)
        self.assertEqual(df_ash.iloc[0]["company"], "Supabase")
        self.assertEqual(df_ash.iloc[0]["remote_scope"], "Remote (Worldwide)")

    def test_himalayas_anywhere_api_parser(self):
        fake_himalayas = {
            "jobs": [
                {
                    "title": "Backend Python & Cloud Engineer",
                    "companyName": "PostHog",
                    "locationRestrictions": [],
                    "employmentType": "Full Time",
                    "guid": "https://himalayas.app/companies/posthog/jobs/backend",
                    "applicationLink": "https://posthog.com/careers/backend",
                    "description": "<p>Async-first global team building with Python, Docker, and AWS.</p>",
                },
                {
                    "title": "Regional Engineer",
                    "companyName": "USCorp",
                    "locationRestrictions": ["United States"],
                    "description": "<p>US Only.</p>",
                },
            ]
        }
        df_him = copilot_sources.scrape_himalayas_api(request_json_fn=lambda _url: fake_himalayas)
        self.assertEqual(len(df_him), 1)
        self.assertEqual(df_him.iloc[0]["remote_scope"], "Remote (Worldwide)")

    def test_copilot_tailoring_reorders_projects_and_switches_tracks(self):
        profile = copilot_tailor.load_candidate_profile(
            os.path.join(os.path.dirname(__file__), "candidate_profile.example.json")
        )
        devops_align = copilot_tailor.analyze_job_alignment(
            profile,
            {
                "title": "Cloud & DevOps Engineer",
                "company": "GitLab",
                "location": "Remote - Worldwide",
                "description": "Terraform, AWS ECS Fargate, Kubernetes, Docker, Prometheus, and GitHub Actions CI/CD.",
            },
        )
        self.assertEqual(devops_align["track"], "worldwide_eor")
        self.assertIn("NimbusOps", devops_align["lead_project"]["name"])
        self.assertEqual(devops_align["ordered_skills"][0]["label"], "Cloud, IaC & Containers")

        jp_fullstack_align = copilot_tailor.analyze_job_alignment(
            profile,
            {
                "title": "Full Stack TypeScript Engineer",
                "company": "Mercari",
                "location": "Tokyo, Japan",
                "description": "React, TypeScript, Supabase, PostgreSQL, Zustand, and E2E testing in Tokyo with visa sponsorship.",
            },
        )
        self.assertEqual(jp_fullstack_align["track"], "japan_sponsored")
        self.assertIn("AtlasLens", jp_fullstack_align["lead_project"]["name"])

    def test_generate_application_packets_creates_valid_docx_and_referral_kit(self):
        profile = copilot_tailor.load_candidate_profile(
            os.path.join(os.path.dirname(__file__), "candidate_profile.example.json")
        )
        jobs_df = pd.DataFrame(
            [
                {
                    "title": "DevOps & Cloud Engineer",
                    "company": "Canonical",
                    "location": "Remote (Worldwide)",
                    "remote_scope": "Remote (Worldwide)",
                    "direct_apply_url": "https://boards.greenhouse.io/canonical/jobs/1",
                    "description": "Linux, AWS, Terraform, Kubernetes, Docker, Python, and GitHub Actions.",
                }
            ]
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            enriched = copilot_tailor.generate_application_packets(
                jobs_df,
                profile=profile,
                output_root=tmpdir,
                top_n=1,
                enable_pdf=False,
                enable_llm=False,
            )
            cv_path = enriched.iloc[0]["tailored_cv_path"]
            cl_path = enriched.iloc[0]["tailored_cover_letter_path"]
            kit_path = enriched.iloc[0]["outreach_kit_path"]

            self.assertTrue(os.path.exists(cv_path))
            self.assertTrue(os.path.exists(cl_path))
            self.assertTrue(os.path.exists(kit_path))

            # Verify generated .docx files open cleanly in python-docx with expected tailored content
            cv_doc = Document(cv_path)
            cv_full_text = "\n".join(p.text for p in cv_doc.paragraphs)
            self.assertIn("B2B / EOR Ready", cv_full_text)
            self.assertIn("NimbusOps", cv_full_text)

            cl_doc = Document(cl_path)
            cl_full_text = "\n".join(p.text for p in cl_doc.paragraphs)
            self.assertIn("Canonical", cl_full_text)
            self.assertIn("Deel, Remote.com, or Oyster", cl_full_text)

            with open(kit_path, "r", encoding="utf-8") as f:
                kit_md = f.read()
            self.assertIn("site%3Alinkedin.com", kit_md)
            self.assertIn("Canonical", kit_md)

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

    def test_dynamic_cv_parser_from_text(self):
        parser = job_pulse.DynamicCVParser(cv_text=SAMPLE_CV_TEXT)
        skills = parser.extract_dynamic_skills()
        role = parser.extract_target_role()
        queries = parser.generate_dynamic_queries(role, skills)
        self.assertTrue(any(s.lower() == "python" for s in skills))
        self.assertGreater(len(queries), 0)

    def test_example_configuration_loads_cleanly(self):
        cfg_path = os.path.join(os.path.dirname(__file__), "job_pulse.example.config")
        loaded = job_pulse.load_configuration(cfg_path)
        self.assertIn("copilot", loaded)
        self.assertIn("custom_sources", loaded)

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

    @unittest.skipUnless(
        os.environ.get("RUN_LIVE_SCRAPER_TESTS") == "1",
        "Live external scraper check skipped unless RUN_LIVE_SCRAPER_TESTS=1",
    )
    def test_live_scrapers(self):
        df = job_pulse.scrape_tokyodev()
        self.assertFalse(df.empty)


if __name__ == "__main__":
    unittest.main()
