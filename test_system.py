import os
import sys
import unittest

# Ensure current directory is in sys.path
sys.path.insert(0, os.path.abspath("."))

from importlib import import_module
jobs_finder = import_module("Jobs Finder")

class TestJobFinderCore(unittest.TestCase):

    def test_smart_request_cloudflare(self):
        """Test that smart_request fetches Cloudflare/bot-protected sites using curl_cffi."""
        print("\n--- Testing smart_request with curl_cffi Chrome impersonation ---")
        tokyodev_html = jobs_finder.smart_request("https://www.tokyodev.com/jobs/")
        self.assertIsNotNone(tokyodev_html, "Failed to fetch TokyoDev via smart_request")
        self.assertIn("tokyodev", tokyodev_html.lower())
        print("✓ smart_request successfully bypassed Cloudflare/WAF on TokyoDev")

        japandev_html = jobs_finder.smart_request("https://japan-dev.com/jobs")
        self.assertIsNotNone(japandev_html, "Failed to fetch Japan Dev via smart_request")
        self.assertIn("japan-dev", japandev_html.lower())
        print("✓ smart_request successfully fetched Japan Dev")

    def test_visa_sponsorship_detection(self):
        """Test accuracy of detect_visa_sponsorship on positive, negative, and edge cases."""
        print("\n--- Testing detect_visa_sponsorship ---")

        # Positive cases
        pos1 = jobs_finder.detect_visa_sponsorship("Senior Backend Engineer", "We offer full visa sponsorship and relocation support to Tokyo.")
        self.assertEqual(pos1, "Sponsored", f"Expected 'Sponsored', got {pos1}")

        pos2 = jobs_finder.detect_visa_sponsorship("DevOps Engineer", "Overseas applicants welcome. We will sponsor a work visa and handle your COE.")
        self.assertEqual(pos2, "Sponsored", f"Expected 'Sponsored', got {pos2}")

        pos3 = jobs_finder.detect_visa_sponsorship("Full Stack Developer", "Apply from abroad! Relocation package and visa assistance included.")
        self.assertEqual(pos3, "Sponsored", f"Expected 'Sponsored', got {pos3}")

        # Negative cases
        neg1 = jobs_finder.detect_visa_sponsorship("Python Engineer", "Note: No visa sponsorship is available for this position.")
        self.assertEqual(neg1, "No Sponsorship", f"Expected 'No Sponsorship', got neg1: {neg1}")

        neg2 = jobs_finder.detect_visa_sponsorship("Software Engineer", "Japan residents only. Must currently reside in Japan with valid working rights.")
        self.assertEqual(neg2, "No Sponsorship", f"Expected 'No Sponsorship', got neg2: {neg2}")

        neg3 = jobs_finder.detect_visa_sponsorship("Frontend Developer", "Visa sponsorship is not offered. Candidates must already have authorization.")
        self.assertEqual(neg3, "No Sponsorship", f"Expected 'No Sponsorship', got neg3: {neg3}")

        # Contradiction resolution: Negative statement in description should override any general positive word
        neg4 = jobs_finder.detect_visa_sponsorship("Engineer", "Regarding visa sponsorship: No visa sponsorship provided at this time.")
        self.assertEqual(neg4, "No Sponsorship", f"Expected 'No Sponsorship', got neg4: {neg4}")

        # Unspecified case
        unspec = jobs_finder.detect_visa_sponsorship("Backend Developer", "We are looking for a Python developer with Django experience.")
        self.assertEqual(unspec, "Unspecified", f"Expected 'Unspecified', got {unspec}")

        print("✓ All detect_visa_sponsorship assertions passed successfully!")

    def test_tokyodev_scraper(self):
        """Test live scraping of TokyoDev."""
        print("\n--- Testing TokyoDev Scraper ---")
        df = jobs_finder.scrape_tokyodev()
        self.assertFalse(df.empty, "TokyoDev scraper returned empty DataFrame")
        self.assertGreaterEqual(len(df), 5, f"Expected at least 5 jobs from TokyoDev, got {len(df)}")
        self.assertIn('visa_status', df.columns)
        self.assertIn('remote_scope', df.columns)
        self.assertIn('job_url', df.columns)

        sponsored_count = (df['visa_status'] == 'Sponsored').sum()
        print(f"✓ TokyoDev scraped {len(df)} jobs ({sponsored_count} verified sponsored). Sample: {df.iloc[0]['title']} at {df.iloc[0]['company']}")

    def test_japan_dev_scraper(self):
        """Test live scraping of Japan Dev."""
        print("\n--- Testing Japan Dev Scraper ---")
        df = jobs_finder.scrape_japan_dev()
        self.assertFalse(df.empty, "Japan Dev scraper returned empty DataFrame")
        self.assertGreaterEqual(len(df), 5, f"Expected at least 5 jobs from Japan Dev, got {len(df)}")
        self.assertIn('visa_status', df.columns)
        self.assertIn('remote_scope', df.columns)
        self.assertIn('job_url', df.columns)

        sponsored_count = (df['visa_status'] == 'Sponsored').sum()
        print(f"✓ Japan Dev scraped {len(df)} jobs ({sponsored_count} verified sponsored). Sample: {df.iloc[0]['title']} at {df.iloc[0]['company']}")

    def test_dynamic_cv_parser(self):
        """Test DynamicCVParser on the user's active CV."""
        print("\n--- Testing Dynamic CV Parser ---")
        cv_file = jobs_finder.find_cv_file()
        if cv_file and os.path.exists(cv_file):
            parser = jobs_finder.DynamicCVParser(cv_file)
            skills = parser.extract_dynamic_skills()
            role = parser.extract_target_role()
            queries = parser.generate_dynamic_queries(role, skills)
            self.assertGreater(len(skills), 5, "Expected at least 5 skills extracted")
            self.assertGreater(len(queries), 0)
            print(f"✓ CV Parser extracted CV '{cv_file}', role '{role}', {len(skills)} skills, queries: {queries}")

    def test_jlpt_detection_and_filtering(self):
        """Test accuracy of detect_jlpt_requirement across all JLPT levels and English-only roles."""
        print("\n--- Testing JLPT Requirement Detection & Hierarchy ---")

        # 1. No Japanese required / English only
        self.assertEqual(jobs_finder.detect_jlpt_requirement("Backend Engineer", "No Japanese required. English-only team."), "None")
        self.assertEqual(jobs_finder.detect_jlpt_requirement("Fullstack Developer", "Japanese is not required. Zero Japanese needed to apply."), "None")
        self.assertEqual(jobs_finder.detect_jlpt_requirement("Data Engineer", "No Japanese required. We offer language lessons to help you study for JLPT N2."), "None")

        # 2. Specific JLPT levels
        self.assertEqual(jobs_finder.detect_jlpt_requirement("AI Engineer", "Must have conversational Japanese (JLPT N3 or higher)."), "N3")
        self.assertEqual(jobs_finder.detect_jlpt_requirement("Product Manager", "Requires business Japanese (JLPT N2 level required)."), "N2")
        self.assertEqual(jobs_finder.detect_jlpt_requirement("Engineering Director", "Fluent or Native Japanese (JLPT N1 certified)."), "N1")
        self.assertEqual(jobs_finder.detect_jlpt_requirement("Junior Developer", "Basic Japanese (JLPT N4 required)."), "N4")
        self.assertEqual(jobs_finder.detect_jlpt_requirement("Intern", "JLPT N5 required."), "N5")

        # 3. Unspecified
        self.assertEqual(jobs_finder.detect_jlpt_requirement("Python Developer", "Looking for AWS and Django expertise in Lahore."), "Unspecified")

        # 4. Test JLPT hierarchy ranking
        self.assertLess(jobs_finder.JLPT_RANK["none"], jobs_finder.JLPT_RANK["n3"])
        self.assertLess(jobs_finder.JLPT_RANK["n3"], jobs_finder.JLPT_RANK["n2"])
        self.assertLess(jobs_finder.JLPT_RANK["n2"], jobs_finder.JLPT_RANK["n1"])

        print("✓ All JLPT requirement and hierarchy tests passed successfully!")

if __name__ == '__main__':
    unittest.main()
