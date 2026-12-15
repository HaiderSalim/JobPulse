"""
Real End-to-End Headless Playwright Browser Test Suite for JobPulse Smart Auto-Applier.

Spins up a local HTTP server serving realistic ATS DOM fixtures:
1. Full Greenhouse React ATS form (invisible reCAPTCHA v3 badge, Attach/Enter manually
   Cover Letter widget, React-Select comboboxes, radio group, Ashby Yes/No toggle buttons,
   required GDPR checkbox, strict JS validation, and confirmation receipt).
2. Multi-step aggregator CTA redirect ('APPLY FOR THIS POSITION' -> ATS form).
3. Blocking pages: Closed job, Login wall, and Visible hCaptcha (must auto-skip with ZERO input() calls).
4. Unmapped custom required field (must safely queue NEEDS_MANUAL without fabricating data or hanging).
"""

import http.server
import os
import socketserver
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.abspath(os.path.dirname(__file__)))
import copilot_stager
import copilot_tailor


GREENHOUSE_REACT_HTML = """<!doctype html>
<html>
<head><title>Apply - Cloud &amp; DevOps Engineer at Acme Cloud</title></head>
<body>
  <h1>Cloud &amp; DevOps Engineer — Acme Cloud</h1>
  <!-- Top-of-page scroll-to-form Apply button (must NEVER be mistaken for final Submit!) -->
  <button type="button" id="top-scroll-apply">Apply</button>
  <p>We use AWS, Terraform, Kubernetes, Docker, Python, and GitHub Actions CI/CD.</p>

  <!-- Invisible reCAPTCHA v3 badge that must NOT falsely block autonomous mode -->
  <iframe src="https://www.google.com/recaptcha/api2/anchor?size=invisible" width="70" height="60"></iframe>

  <form id="app-form" novalidate>
    <div>
      <label for="first_name">First Name *</label>
      <input id="first_name" name="first_name" type="text" required />
    </div>
    <div>
      <label for="last_name">Last Name *</label>
      <input id="last_name" name="last_name" type="text" required />
    </div>
    <div>
      <label for="email">Email *</label>
      <input id="email" name="email" type="email" required />
    </div>
    <div>
      <label for="phone">Phone *</label>
      <input id="phone" name="phone" type="tel" required />
    </div>
    <div>
      <label for="linkedin">LinkedIn Profile</label>
      <input id="linkedin" name="linkedin" type="url" />
    </div>

    <!-- Resume direct hidden file input -->
    <div>
      <label for="resume">Resume/CV *</label>
      <input id="resume" name="resume" type="file" />
    </div>

    <!-- Greenhouse React Cover Letter button group (Attach + Enter manually, NO initial file input) -->
    <div id="cover-letter-section">
      <p>Cover Letter *</p>
      <button type="button" id="cl-attach-btn">Attach</button>
      <button type="button" id="cl-dropbox-btn">Dropbox</button>
      <button type="button" id="cl-gdrive-btn">Google Drive</button>
      <button type="button" id="cl-manual-btn">Enter manually</button>
      <input id="cl-hidden-file" type="file" style="display:none" />
      <textarea id="cl-manual-text" style="display:none" placeholder="Paste cover letter"></textarea>
      <p id="cl-err" class="field-error" style="display:none;color:red">Cover Letter is required.</p>
    </div>

    <!-- React-Select Combobox: Visa Sponsorship -->
    <div class="field-block" id="visa-block">
      <label for="visa-combo">Will you now or in the future require visa sponsorship? *</label>
      <div class="select__control">
        <span class="select__singleValue" id="visa-val"></span>
        <input id="visa-combo" role="combobox" aria-haspopup="listbox" aria-required="true" />
      </div>
      <ul role="listbox" id="visa-menu" style="display:none">
        <li role="option" data-val="Yes">Yes</li>
        <li role="option" data-val="No">No</li>
      </ul>
    </div>

    <!-- React-Select Combobox: Voluntary EEO Gender -->
    <div class="field-block" id="gender-block">
      <label for="gender-combo">Gender (Voluntary) *</label>
      <div class="select__control">
        <span class="select__singleValue" id="gender-val"></span>
        <input id="gender-combo" role="combobox" aria-haspopup="listbox" aria-required="true" />
      </div>
      <ul role="listbox" id="gender-menu" style="display:none">
        <li role="option" data-val="Male">Male</li>
        <li role="option" data-val="Female">Female</li>
        <li role="option" data-val="Decline to self-identify">Decline to self-identify</li>
      </ul>
    </div>

    <!-- Radio group: Relocation -->
    <fieldset>
      <legend>Are you willing to relocate to Tokyo? *</legend>
      <label><input type="radio" name="relocate" value="Yes" required /> Yes</label>
      <label><input type="radio" name="relocate" value="No" required /> No</label>
    </fieldset>

    <!-- Ashby-style Yes/No toggle buttons -->
    <div class="question-block" id="former-emp">
      <p>Have you previously worked at Acme Cloud? *</p>
      <button type="button" class="yn-btn" data-ans="Yes">Yes</button>
      <button type="button" class="yn-btn" data-ans="No">No</button>
    </div>

    <!-- Required Privacy / GDPR checkbox -->
    <div>
      <label><input type="checkbox" id="gdpr" required /> I agree to the Privacy Policy and GDPR data processing terms *</label>
    </div>

    <div id="form-errors" role="alert" style="color:red"></div>
    <button type="submit" id="submit-btn">Submit Application</button>
  </form>

  <div id="confirmation" style="display:none">
    <h2>Thank you for applying!</h2>
    <p>We have received your application for Cloud &amp; DevOps Engineer.</p>
  </div>

  <script>
    let coverAttached = false;
    let formerAns = "";
    let visaVal = "";
    let genderVal = "";

    document.getElementById("cl-attach-btn").addEventListener("click", () => {
      document.getElementById("cl-hidden-file").click();
    });
    document.getElementById("cl-hidden-file").addEventListener("change", (e) => {
      if (e.target.files && e.target.files.length > 0) {
        coverAttached = true;
        document.getElementById("cl-err").style.display = "none";
      }
    });
    document.getElementById("cl-manual-btn").addEventListener("click", () => {
      document.getElementById("cl-manual-text").style.display = "block";
    });

    function wireCombo(inputId, menuId, valSpanId, setter) {
      const inp = document.getElementById(inputId);
      const menu = document.getElementById(menuId);
      inp.addEventListener("click", () => { menu.style.display = "block"; });
      menu.querySelectorAll("[role='option']").forEach(opt => {
        opt.addEventListener("click", () => {
          const v = opt.getAttribute("data-val");
          setter(v);
          document.getElementById(valSpanId).innerText = v;
          inp.value = v;
          menu.style.display = "none";
        });
      });
    }
    wireCombo("visa-combo", "visa-menu", "visa-val", v => visaVal = v);
    wireCombo("gender-combo", "gender-menu", "gender-val", v => genderVal = v);

    document.querySelectorAll("#former-emp .yn-btn").forEach(btn => {
      btn.addEventListener("click", () => {
        formerAns = btn.getAttribute("data-ans");
        btn.setAttribute("aria-pressed", "true");
        btn.classList.add("selected");
      });
    });

    document.getElementById("app-form").addEventListener("submit", (e) => {
      e.preventDefault();
      const errs = [];
      if (!document.getElementById("first_name").value.trim()) errs.push("First Name is required");
      if (!document.getElementById("last_name").value.trim()) errs.push("Last Name is required");
      if (!document.getElementById("email").value.trim()) errs.push("Email is required");
      if (!document.getElementById("resume").files.length) errs.push("Resume is required");
      const clText = document.getElementById("cl-manual-text").value.trim();
      if (!coverAttached && !clText) {
        document.getElementById("cl-err").style.display = "block";
        errs.push("Cover Letter is required");
      }
      if (visaVal !== "Yes") errs.push("Visa sponsorship is required");
      if (genderVal !== "Decline to self-identify") errs.push("Gender selection is required");
      const rel = document.querySelector("input[name='relocate']:checked");
      if (!rel || rel.value !== "Yes") errs.push("Relocation is required");
      if (formerAns !== "No") errs.push("Former employee question is required");
      if (!document.getElementById("gdpr").checked) errs.push("Privacy consent is required");

      if (errs.length > 0) {
        document.getElementById("form-errors").innerText = errs.join("; ");
        return;
      }
      document.getElementById("app-form").style.display = "none";
      document.getElementById("confirmation").style.display = "block";
    });
  </script>
</body>
</html>
"""

AGGREGATOR_CTA_HTML = """<!doctype html>
<html><body>
  <h1>Acme Cloud — Cloud &amp; DevOps Engineer</h1>
  <p>Apply from abroad. Full visa sponsorship provided.</p>
  <a href="/greenhouse" role="button">APPLY FOR THIS POSITION</a>
</body></html>
"""

CLOSED_JOB_HTML = """<!doctype html>
<html><head><title>Job Closed</title></head>
<body><h1>Sorry, this position is no longer accepting applications.</h1></body></html>
"""

LOGIN_WALL_HTML = """<!doctype html>
<html><head><title>Sign In</title></head>
<body>
  <h1>Sign in to continue</h1>
  <form>
    <input type="email" placeholder="Email" />
    <input type="password" placeholder="Password" />
    <button type="submit">Log in</button>
  </form>
</body></html>
"""

VISIBLE_CAPTCHA_HTML = """<!doctype html>
<html><head><title>Apply</title></head>
<body>
  <h1>Verify you are human</h1>
  <iframe src="https://newassets.hcaptcha.com/captcha/v1/challenge" width="320" height="220"></iframe>
</body></html>
"""

UNMAPPED_REQUIRED_HTML = """<!doctype html>
<html><head><title>Custom ATS</title></head>
<body>
  <form>
    <label for="first_name">First Name *</label>
    <input id="first_name" type="text" required />
    <label for="zairyu">Enter your Japanese Residence Card (Zairyu) ID Number *</label>
    <input id="zairyu" type="text" required />
    <button type="submit">Submit Application</button>
  </form>
</body></html>
"""


class _MockATSHandler(http.server.BaseHTTPRequestHandler):
    ROUTES = {
        "/greenhouse": GREENHOUSE_REACT_HTML,
        "/aggregator": AGGREGATOR_CTA_HTML,
        "/closed": CLOSED_JOB_HTML,
        "/login": LOGIN_WALL_HTML,
        "/captcha": VISIBLE_CAPTCHA_HTML,
        "/unmapped": UNMAPPED_REQUIRED_HTML,
    }

    def do_GET(self):
        html = self.ROUTES.get(self.path.split("?")[0], "<html><body>Not found</body></html>")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(html.encode("utf-8"))

    def log_message(self, format, *args):
        pass


def _can_launch_playwright() -> bool:
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            b = p.chromium.launch(headless=True)
            b.close()
        return True
    except Exception:
        return False


HAS_PLAYWRIGHT_BROWSER = _can_launch_playwright()


@unittest.skipUnless(HAS_PLAYWRIGHT_BROWSER, "Headless Chromium not installed in this environment")
class TestSmartAutoApplierE2E(unittest.TestCase):
    """Real headless Chromium E2E tests verifying zero-babysitting autonomous applications."""

    @classmethod
    def setUpClass(cls):
        cls.httpd = socketserver.TCPServer(("127.0.0.1", 0), _MockATSHandler)
        cls.port = cls.httpd.server_address[1]
        cls.base_url = f"http://127.0.0.1:{cls.port}"
        cls.server_thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.server_thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def _forbid_input(self, *args, **kwargs):
        raise AssertionError(f"Autonomous mode must NEVER block on input()! Got prompt: {args}")

    def test_autonomous_end_to_end_greenhouse_react_with_on_the_spot_cover_letter_and_cta(self):
        from playwright.sync_api import sync_playwright

        profile = copilot_tailor.load_candidate_profile(
            os.path.join(os.path.dirname(__file__), "candidate_profile.example.json")
        )
        # Deliberately pass EMPTY resume_path & cover_letter_path so on-the-spot generation is proven E2E!
        info = {
            "full_name": "Haider Salim",
            "first_name": "Haider",
            "last_name": "Salim",
            "email": "haider@example.com",
            "phone": "+923282570092",
            "linkedin": "https://www.linkedin.com/in/haider-salim/",
            "github": "https://github.com/HaiderSalim",
            "portfolio": "https://haidersalim.netlify.app/",
            "resume_path": "",
            "cover_letter_path": "",
            "cover_letter_note": "",
        }
        job_row = {
            "site": "TokyoDev",
            "company": "Acme Cloud",
            "title": "Cloud & DevOps Engineer",
            "location": "Tokyo, Japan",
            "description": "AWS, Terraform, Kubernetes, Docker, Python, GitHub Actions.",
        }

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch("builtins.input", side_effect=self._forbid_input), \
                 patch.object(copilot_tailor, "try_convert_docx_to_pdf", return_value=None):
                with sync_playwright() as p:
                    browser = p.chromium.launch(headless=True)
                    context = browser.new_context()
                    page = context.new_page()
                    page.goto(f"{self.base_url}/aggregator")
                    res = copilot_stager.stage_external_ats_application(
                        page,
                        context,
                        info,
                        profile=profile,
                        job_row=job_row,
                        pause_before_submit=False,
                        dry_run=False,
                        output_root=tmpdir,
                        answer_cache_path=os.path.join(tmpdir, "cache.json"),
                    )
                    browser.close()

            self.assertEqual(res["status"], "APPLIED", f"Expected APPLIED, got: {res}")
            self.assertTrue(os.path.exists(res["cover_letter_path"]))
            self.assertTrue(os.path.exists(res["resume_path"]))
            self.assertTrue(res["screenshot"] and os.path.exists(res["screenshot"]))

    def test_autonomous_dry_run_verifies_without_submitting(self):
        from playwright.sync_api import sync_playwright

        profile = copilot_tailor.load_candidate_profile(
            os.path.join(os.path.dirname(__file__), "candidate_profile.example.json")
        )
        info = {
            "full_name": "Haider Salim",
            "email": "haider@example.com",
            "phone": "+923282570092",
            "resume_path": "",
            "cover_letter_path": "",
            "cover_letter_note": "",
        }
        job_row = {"site": "TokyoDev", "company": "Acme Cloud", "title": "Cloud Engineer", "location": "Tokyo, Japan"}

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch("builtins.input", side_effect=self._forbid_input), \
                 patch.object(copilot_tailor, "try_convert_docx_to_pdf", return_value=None):
                with sync_playwright() as p:
                    browser = p.chromium.launch(headless=True)
                    context = browser.new_context()
                    page = context.new_page()
                    page.goto(f"{self.base_url}/greenhouse")
                    res = copilot_stager.stage_external_ats_application(
                        page,
                        context,
                        info,
                        profile=profile,
                        job_row=job_row,
                        pause_before_submit=False,
                        dry_run=True,
                        output_root=tmpdir,
                        answer_cache_path=os.path.join(tmpdir, "cache.json"),
                    )
                    # Form must NOT have been submitted in dry_run!
                    self.assertFalse(copilot_stager.detect_submission_confirmation(page))
                    browser.close()

            self.assertEqual(res["status"], "DRY_RUN_READY")
            self.assertTrue(res["screenshot"] and os.path.exists(res["screenshot"]))

    def test_autonomous_gracefully_skips_closed_login_captcha_and_unmapped_without_hanging(self):
        from playwright.sync_api import sync_playwright

        profile = copilot_tailor.load_candidate_profile(
            os.path.join(os.path.dirname(__file__), "candidate_profile.example.json")
        )
        info = {"full_name": "Haider Salim", "email": "haider@example.com"}

        cases = [
            ("/closed", "JOB_CLOSED"),
            ("/login", "NEEDS_LOGIN"),
            ("/captcha", "NEEDS_CAPTCHA"),
            ("/unmapped", "NEEDS_MANUAL"),
        ]

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch("builtins.input", side_effect=self._forbid_input), \
                 patch.object(copilot_tailor, "try_convert_docx_to_pdf", return_value=None), \
                 patch("time.sleep", return_value=None):
                with sync_playwright() as p:
                    browser = p.chromium.launch(headless=True)
                    context = browser.new_context()
                    for route, expected_status in cases:
                        page = context.new_page()
                        page.goto(f"{self.base_url}{route}")
                        res = copilot_stager.stage_external_ats_application(
                            page,
                            context,
                            info,
                            profile=profile,
                            job_row={"company": "TestCo", "title": "Engineer"},
                            pause_before_submit=False,
                            output_root=tmpdir,
                            answer_cache_path=os.path.join(tmpdir, "cache.json"),
                        )
                        page.close()
                        self.assertEqual(res["status"], expected_status, f"Route {route} returned {res}")
                    browser.close()


if __name__ == "__main__":
    unittest.main()
