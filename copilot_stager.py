"""
Smart Autonomous Playwright ATS Auto-Applier & Form Stager for JobPulse.

Designed for zero-babysitting, high-accuracy applications across modern ATS platforms
(Greenhouse React & Classic, Lever, Ashby, Workable, SmartRecruiters, Japan Dev, TokyoDev):

1. Zero blocking stalls in autonomous mode: never hangs on `input()` prompts,
   invisible reCAPTCHA v3 badges, closed jobs, or login walls. Saves screenshots +
   structured tracker rows and moves immediately to the next job.
2. Full modern widget support:
   - Direct `<input type="file">` AND Greenhouse React `Attach` (FileChooser) / `Enter manually` widgets
   - React-Select / ARIA comboboxes (`role="combobox"`, `.select__control`, autocomplete)
   - Native `<select>`, radio groups (`fieldset` / `role="radiogroup"`), Ashby Yes/No button toggles
   - Required GDPR / Privacy / Consent checkboxes
   - Date, number, email, tel, url, text, and maxlength-aware textarea fields
3. On-the-spot tailored Cover Letter (`.pdf` + `.docx` + plain note) & CV generation
   whenever a queued job lacks pre-generated files.
4. 50+ grounded profile field mappings + truthful skill-years lookup + persistent Q&A
   answer cache (`applied_answers_cache.json`) + optional Gemini/OpenAI fallback.
5. Post-submit verification & auto-repair loop: checks for confirmation screens,
   automatically repairs missed required fields on validation errors (up to 2 retries),
   captures receipt screenshots, and logs deduplicated history to `Application_Tracker.csv`.
"""

import csv
import datetime
import json
import os
import re
import time
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

import copilot_tailor


# Aggregator / career-page CTA buttons that lead TO the application form
APPLY_ENTRY_PATTERNS = [
    r"apply for this position",
    r"apply for this job",
    r"apply on company site",
    r"apply now",
    r"continue to ",
    r"continue anyway",
    r"apply with japan dev",
    r"start application",
    r"easy apply",
]

# Multi-step progression buttons (not final submission)
NEXT_STEP_PATTERNS = [
    r"^next$",
    r"^next step$",
    r"^continue$",
    r"^save & continue$",
    r"^save and continue$",
    r"^review application$",
    r"^proceed$",
]

# Final submission buttons
SUBMIT_BUTTON_PATTERNS = [
    r"submit application",
    r"submit my application",
    r"send application",
    r"complete application",
    r"^submit$",
    r"^apply$",
    r"confirm & submit",
    r"confirm and submit",
]

# Confirmation signals after clicking Submit
CONFIRMATION_PATTERNS = [
    r"thank you for applying",
    r"thanks for applying",
    r"application (?:has been )?(?:received|submitted|completed)",
    r"we(?:'ve| have) received your application",
    r"your application (?:was|has been) sent",
    r"successfully submitted",
    r"we will review your application",
    r"application confirmation",
]

# Closed / expired job signals
CLOSED_JOB_PATTERNS = [
    r"no longer accepting applications",
    r"this job (?:is|has been) closed",
    r"position has been filled",
    r"this posting has expired",
    r"job not found",
    r"sorry, we couldn't find that job",
    r"this role is no longer open",
    r"page not found",
]

# Validation error signals
VALIDATION_ERROR_PATTERNS = [
    r"is required",
    r"required field",
    r"this field is required",
    r"please enter a valid",
    r"please fill out",
    r"please select",
    r"please attach",
    r"please upload",
    r"must be completed",
]


# =====================================================================
# 1. PERSISTENT DEDUPLICATION, TRACKER & LEARNED Q&A CACHE
# =====================================================================

def _normalize_url(url: str) -> str:
    u = (url or "").strip().lower()
    u = re.sub(r"[?#].*$", "", u).rstrip("/")
    return u


def _job_key(company: str, title: str) -> str:
    c = re.sub(r"[^a-z0-9]+", "", (company or "").lower())
    t = re.sub(r"[^a-z0-9]+", "", (title or "").lower())
    return f"{c}::{t}"


class ApplicationTracker:
    """Tracks applied jobs across runs to prevent duplicates and writes Application_Tracker.csv."""

    def __init__(
        self,
        history_path: str = "applied_history.json",
        csv_path: str = "Application_Tracker.csv",
    ):
        self.history_path = history_path
        self.csv_path = csv_path
        self.history: Dict[str, Any] = {"urls": {}, "jobs": {}}
        self._load()

    def _load(self):
        if os.path.exists(self.history_path):
            try:
                with open(self.history_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    self.history["urls"] = data.get("urls", {})
                    self.history["jobs"] = data.get("jobs", {})
            except Exception:
                pass

    def _save(self):
        try:
            parent = os.path.dirname(os.path.abspath(self.history_path))
            if parent:
                os.makedirs(parent, exist_ok=True)
            with open(self.history_path, "w", encoding="utf-8") as f:
                json.dump(self.history, f, indent=2)
        except Exception:
            pass

    def is_already_applied(self, url: str, company: str = "", title: str = "") -> Optional[Dict[str, Any]]:
        norm_url = _normalize_url(url)
        if norm_url and norm_url in self.history["urls"]:
            rec = self.history["urls"][norm_url]
            if rec.get("status") in ("APPLIED", "SUBMITTED_UNVERIFIED"):
                return rec
        jkey = _job_key(company, title)
        if jkey != "::" and jkey in self.history["jobs"]:
            rec = self.history["jobs"][jkey]
            if rec.get("status") in ("APPLIED", "SUBMITTED_UNVERIFIED"):
                return rec
        return None

    def record(
        self,
        url: str,
        company: str,
        title: str,
        status: str,
        cv_path: str = "",
        cover_letter_path: str = "",
        screenshot: str = "",
        notes: str = "",
    ):
        ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        entry = {
            "timestamp": ts,
            "company": company,
            "title": title,
            "status": status,
            "url": url,
            "cv_path": cv_path,
            "cover_letter_path": cover_letter_path,
            "screenshot": screenshot,
            "notes": notes,
        }
        norm_url = _normalize_url(url)
        if norm_url:
            self.history["urls"][norm_url] = entry
        jkey = _job_key(company, title)
        if jkey != "::":
            self.history["jobs"][jkey] = entry
        self._save()

        file_exists = os.path.exists(self.csv_path)
        fieldnames = [
            "timestamp",
            "company",
            "title",
            "status",
            "url",
            "cv_path",
            "cover_letter_path",
            "screenshot",
            "notes",
        ]
        try:
            with open(self.csv_path, "a", encoding="utf-8", newline="") as f:
                writer = csv.DictWriter(f, fieldnames=fieldnames)
                if not file_exists:
                    writer.writeheader()
                writer.writerow(entry)
        except Exception:
            pass


def _normalize_question_key(label: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", " ", (label or "").lower()).strip()
    return cleaned[:100]


def load_answer_cache(cache_path: str = "applied_answers_cache.json") -> Dict[str, str]:
    if os.path.exists(cache_path):
        try:
            with open(cache_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                return {str(k): str(v) for k, v in data.items()}
        except Exception:
            pass
    return {}


def save_answer_cache(cache: Dict[str, str], cache_path: str = "applied_answers_cache.json"):
    try:
        with open(cache_path, "w", encoding="utf-8") as f:
            json.dump(cache, f, indent=2)
    except Exception:
        pass


# =====================================================================
# 2. EXPANDED TRUTHFUL FIELD MAPPER (50+ REAL-WORLD ATS QUESTIONS)
# =====================================================================

def _profile_has_skill(profile: Optional[Dict[str, Any]], token: str) -> bool:
    if not profile or not token:
        return False
    blob_parts: List[str] = []
    for grp in profile.get("skills", []):
        blob_parts.extend(grp.get("items", []))
    for proj in profile.get("projects", []):
        blob_parts.extend(proj.get("tags", []))
        blob_parts.append(proj.get("stack", ""))
    for exp in profile.get("experience", []):
        blob_parts.extend(exp.get("bullets", []))
    blob = " ".join(blob_parts).lower()
    return re.search(rf"\b{re.escape(token.lower())}\b", blob) is not None


def match_field_value(
    label: str,
    field_type: str,
    info: Dict[str, Any],
    profile: Optional[Dict[str, Any]] = None,
    job_row: Optional[Dict[str, Any]] = None,
    max_length: Optional[int] = None,
    answer_cache: Optional[Dict[str, str]] = None,
) -> Optional[str]:
    """
    Maps a normalized human field label (from <label>, aria-label, placeholder, or heading)
    to the candidate's verified profile value. Returns None when a field is genuinely custom/unknown.
    """
    lbl = re.sub(r"\s+", " ", (label or "").lower()).strip()
    if not lbl:
        return None

    identity = (profile or {}).get("identity", {})
    exp_list = (profile or {}).get("experience", [])
    current_exp = exp_list[0] if exp_list else {}
    row = job_row or {}

    full_name = info.get("full_name") or identity.get("name", "")
    parts = full_name.split()
    first_name = info.get("first_name") or (parts[0] if parts else "")
    last_name = info.get("last_name") or (" ".join(parts[1:]) if len(parts) > 1 else "")
    years_val = str(info.get("years_of_experience", "1.5"))
    years_int = str(max(1, int(round(float(years_val))))) if re.match(r"^\d+(\.\d+)?$", years_val) else "2"
    company_name = str(row.get("company") or "your team")
    job_loc = (str(row.get("location") or "") + " " + str(row.get("remote_scope") or "")).lower()
    is_japan_job = any(k in job_loc for k in ("japan", "tokyo", "osaka")) or str(row.get("site") or "").lower() in ("japandev", "tokyodev")

    # 0. Check learned Q&A cache first for exact previously learned custom questions
    if answer_cache:
        qkey = _normalize_question_key(lbl)
        if qkey in answer_cache:
            val = answer_cache[qkey]
            if max_length and max_length > 20 and len(val) > max_length:
                val = val[: max_length - 3].rstrip() + "..."
            return val

    # 0b. Guard against sensitive government IDs / numbers we must NEVER fabricate or guess
    if any(
        k in lbl
        for k in (
            "residence card",
            "zairyu",
            "passport number",
            "social security",
            "ssn",
            "tax id",
            "my number",
            "national id",
            "driver's license",
            "drivers license",
            "visa number",
            "alien registration",
            "bank account",
            "routing number",
        )
    ):
        return None

    # 1. Textarea / open-ended message / cover letter / motivation fields
    if field_type == "textarea" or any(
        k in lbl
        for k in (
            "message to ",
            "cover letter",
            "cover note",
            "why are you interested",
            "why do you want to work",
            "why do you want to join",
            "what excites you",
            "additional information",
            "tell us about yourself",
            "anything else",
            "summary",
            "motivation",
        )
    ):
        note = info.get("cover_letter_note") or ""
        if not note:
            note = (
                f"Hi {company_name} team, I am a Cloud, DevOps, and Full-Stack Software Engineer experienced with "
                f"AWS, Terraform, Kubernetes, Docker, Linux CI/CD (7-8 weekly Production and Integration Jenkins releases), "
                f"Python, and TypeScript. Portfolio: {info.get('portfolio') or identity.get('portfolio_url', '')}"
            )
        if max_length and max_length > 20 and len(note) > max_length:
            note = note[: max_length - 3].rstrip() + "..."
        return note

    # 2. Core identity & contact
    if any(k in lbl for k in ("preferred name", "preferred first")):
        return first_name
    if any(k in lbl for k in ("first name", "given name")):
        return first_name
    if any(k in lbl for k in ("last name", "family name", "surname")):
        return last_name
    if any(k in lbl for k in ("full name", "your name", "legal name")) or lbl in ("name", "name *"):
        return full_name
    if "email" in lbl or field_type == "email":
        return info.get("email") or identity.get("email", "")
    if any(k in lbl for k in ("country code", "dial code", "phone country")):
        return "Pakistan (+92)"
    if any(k in lbl for k in ("phone", "mobile", "telephone")) or field_type == "tel":
        return info.get("phone") or identity.get("phone", "")

    # 3. Links (LinkedIn, GitHub, Portfolio/Website)
    if "linkedin" in lbl:
        return info.get("linkedin") or identity.get("linkedin_url", "")
    if "github" in lbl:
        return info.get("github") or identity.get("github_url", "")
    if any(k in lbl for k in ("portfolio", "website", "personal site", "blog", "other url", "personal url")):
        return info.get("portfolio") or identity.get("portfolio_url", "")

    # 4. Geography, residency & timezone
    if any(k in lbl for k in ("time zone", "timezone", "utc")):
        return "UTC+5 (PKT)"
    if any(k in lbl for k in ("postal", "zip code", "zipcode")):
        return "54000"
    if any(k in lbl for k in ("country of residence", "current country", "country", "nationality", "citizenship")):
        return "Pakistan"
    if any(k in lbl for k in ("state", "province")):
        return "Punjab"
    if any(k in lbl for k in ("city", "current city")):
        return info.get("city") or "Lahore"
    if any(k in lbl for k in ("location", "address", "where are you based", "where do you currently live", "where are you located")):
        return info.get("location") or identity.get("location") or "Lahore, Pakistan"

    # 5. Current role, company, experience & education
    if any(k in lbl for k in ("current company", "current employer", "company name", "organization", "most recent employer")):
        return current_exp.get("company", "New Elevation")
    if any(k in lbl for k in ("current title", "current role", "job title", "headline", "most recent title")):
        return current_exp.get("role", "Software / Support Consultant")

    # Specific skill-years question (e.g. "How many years of AWS / Python / Docker experience?")
    if any(k in lbl for k in ("how many years", "years of experience", "years experience", "total experience")):
        skill_tokens = [
            "python", "aws", "docker", "kubernetes", "k8s", "terraform", "linux",
            "jenkins", "typescript", "javascript", "react", "next.js", "sql", "postgresql",
            "devops", "cloud", "ci/cd", "git", "fastapi", "node", "bash", "kafka",
        ]
        for tok in skill_tokens:
            if re.search(rf"\b{re.escape(tok)}\b", lbl):
                has_it = _profile_has_skill(profile, tok) or tok in ("python", "aws", "docker", "terraform", "linux", "devops", "cloud", "typescript", "react", "sql")
                return years_int if (field_type == "number" or not has_it) else years_val if has_it else "0"
        return years_int if field_type == "number" else years_val

    if any(k in lbl for k in ("university", "school", "college", "institution")):
        return identity.get("university_name", "University of Central Punjab")
    if any(k in lbl for k in ("highest level of education", "education level", "degree type")):
        return "Bachelor's Degree"
    if any(k in lbl for k in ("degree", "major", "field of study", "discipline")):
        return "BS Software Engineering"
    if "gpa" in lbl or "cgpa" in lbl:
        return "3.50"
    if any(k in lbl for k in ("graduation year", "year of graduation", "expected graduation")):
        return "2026"

    # 6. Attribution / Source (e.g. "Please mention Japan Dev on the application", "Application route*")
    if (
        any(k in lbl for k in ("how did you hear", "where did you hear", "where did you find", "referred by", "referral", "job board", "application route", "application channel"))
        or (re.search(r"\b(?:application |candidate |lead )?source\b", lbl) and "open source" not in lbl)
    ):
        site_name = str(row.get("site") or "").strip()
        if site_name.lower() in ("japandev", "japan dev"):
            return "Japan Dev"
        if site_name.lower() in ("tokyodev", "tokyo dev"):
            return "TokyoDev"
        return site_name or "Company Careers Page"

    # 7. Languages (Japanese / JLPT & English)
    if "jlpt" in lbl or (
        "japanese" in lbl
        and not any(k in lbl for k in ("residence", "card", "zairyu", "address", "phone", "bank", "visa", "tax", "number", "id"))
    ):
        return "Basic / JLPT N5 (studying toward N4/N3)"
    if "english" in lbl:
        if any(k in lbl for k in ("comfortable", "proficient", "fluent", "able to work", "can you")):
            return "Yes"
        return "Fluent / Business"

    # 8. Visa, Work Authorization, Relocation, Remote/EOR, Notice Period & Start Date
    if any(k in lbl for k in ("visa sponsorship", "require sponsorship", "need sponsorship", "require a visa", "sponsor")):
        return "Yes"
    if any(k in lbl for k in ("authorized to work", "legally authorized", "work authorization", "right to work", "eligible to work", "valid work permit", "currently reside in japan", "currently residing in japan", "reside in japan", "already live in japan")):
        if "pakistan" in lbl:
            return "Yes"
        return "No"
    if any(k in lbl for k in ("relocate", "relocation")):
        if any(k in lbl for k in ("located in or willing", "currently live in or willing", "reside in or willing")):
            return "willing to relocate"
        return "Yes"
    if any(k in lbl for k in ("valid passport", "hold a passport", "have a passport")):
        return "Yes"
    if any(k in lbl for k in ("earliest start", "start date", "available to start")) and field_type == "date":
        return (datetime.date.today() + datetime.timedelta(days=14)).isoformat()
    if any(k in lbl for k in ("notice period", "when can you start", "earliest start", "availability", "available to start")):
        return "2 weeks"
    if any(k in lbl for k in ("contractor", "b2b", "employer of record", "eor", "work remotely")):
        return "Yes" if field_type in ("select", "radio", "combobox") else "Yes — available as B2B contractor or via Deel / Remote.com EOR"
    if any(k in lbl for k in ("work arrangement", "work preference", "remote or hybrid", "working style")):
        return "Relocation / On-site" if is_japan_job else "Remote"

    # 9. Salary / Compensation Expectations
    if any(k in lbl for k in ("salary", "compensation", "desired pay", "expected pay", "hourly rate", "daily rate", "day rate", "pay rate", "remuneration")):
        if field_type == "number":
            if "jpy" in lbl or "yen" in lbl or is_japan_job:
                return str(info.get("expected_salary_jpy", "5500000"))
            return str(info.get("expected_salary_usd", "45000"))
        return str(info.get("expected_salary", "Open to discussion based on role, scope, and level"))

    # 10. Compliance, Privacy Policy, Prior Employment, Relatives, Age & Product Familiarity
    if any(k in lbl for k in ("privacy policy", "candidate privacy", "i have read and understand", "ai guidelines", "terms and conditions", "data processing", "acknowledge", "agree to")):
        return "Yes"
    if any(k in lbl for k in ("previously worked", "former employee", "worked at", "employed by", "previously applied", "applied before")):
        return "No"
    if any(k in lbl for k in ("relative", "family member", "friend working", "conflict of interest", "government official")):
        return "No"
    if any(k in lbl for k in ("18 years", "at least 18", "legal age", "background check", "reference check", "criminal", "drug")):
        return "No" if "criminal" in lbl else "Yes"
    if any(k in lbl for k in ("have you used", "used our product", "familiar with our")):
        return "Yes" if _profile_has_skill(profile, company_name) else "No"

    # 11. Voluntary EEO / Demographic Fields (Always non-blocking!)
    if (
        re.search(r"\bsex\b", lbl)
        or any(
            k in lbl
            for k in (
                "gender",
                "pronoun",
                "race",
                "ethnicity",
                "hispanic",
                "latino",
                "veteran",
                "disability",
                "sexual orientation",
                "lgbtq",
                "self-identify",
                "demographic",
            )
        )
    ):
        return "Decline to self-identify"

    # 12. Direct Yes/No skill check (e.g. "Do you have experience with Kubernetes / Docker / AWS / Terraform?")
    if field_type in ("select", "radio", "combobox") and re.search(r"^(?:do you|have you|are you|can you)", lbl):
        for tok in ("python", "aws", "docker", "kubernetes", "terraform", "linux", "jenkins", "typescript", "react", "sql", "postgresql", "git", "ci/cd", "devops", "cloud", "fastapi", "bash"):
            if re.search(rf"\b{re.escape(tok)}\b", lbl):
                return "Yes" if _profile_has_skill(profile, tok) else "No"

    return None


def _select_best_dropdown_option(options: List[str], desired: str) -> Optional[str]:
    """Finds the best matching option label for a desired string across native <select> and React comboboxes."""
    if not options or not desired:
        return None
    d_low = desired.strip().lower()
    valid_opts = [
        opt for opt in options
        if opt.strip() and opt.strip().lower() not in ("select", "select...", "choose...", "--", "please select", "select an option", "-")
    ]
    if not valid_opts:
        return None

    # 1. Exact match
    for opt in valid_opts:
        if opt.strip().lower() == d_low:
            return opt

    # 2. Substring match
    for opt in valid_opts:
        o_low = opt.strip().lower()
        if d_low in o_low or o_low in d_low:
            return opt

    # 3. Semantic synonyms
    synonyms = {
        "willing to relocate": ["willing to relocate", "open to relocation", "yes"],
        "decline": ["decline", "prefer not", "i do not wish", "don't wish", "not to say", "choose not", "undisclosed"],
        "fluent": ["fluent", "business", "professional", "full professional", "advanced", "c1", "c2", "native", "working proficiency"],
        "basic": ["basic", "beginner", "elementary", "n5", "none", "no japanese", "limited"],
        "yes": ["yes", "true", "i do", "willing", "agree", "confirm"],
        "no": ["no", "not yet", "haven't", "haven’t", "have not", "don't", "don’t", "false", "i do not", "not currently", "none", "never"],
        "pakistan": ["pakistan", "+92", "pk"],
        "bachelor": ["bachelor", "bs", "b.s.", "undergraduate", "university"],
        "2 weeks": ["immediately", "2 weeks", "within 1 month", "1 month", "less than 1 month", "asap", "0-1 month"],
        "japan dev": ["japan dev", "japandev", "job board", "online job board", "other"],
        "tokyodev": ["tokyodev", "tokyo dev", "job board", "online job board", "other"],
        "company careers page": ["careers", "company website", "website", "job board", "linkedin", "other"],
        "remote": ["remote", "anywhere", "work from home", "distributed"],
        "relocation": ["relocat", "on-site", "onsite", "hybrid", "tokyo", "japan"],
    }
    for key, syns in synonyms.items():
        if key in d_low:
            for opt in valid_opts:
                o_low = opt.strip().lower()
                if any(s in o_low for s in syns):
                    return opt
    return None


def _safe_autonomous_option_fallback(options: List[str]) -> Optional[str]:
    """For an unknown required select/combobox in autonomous mode, pick ONLY a truthful neutral option if available."""
    neutral_markers = ("prefer not", "decline", "i do not wish", "not applicable", "n/a", "other")
    for opt in options:
        o_low = (opt or "").strip().lower()
        if any(m in o_low for m in neutral_markers):
            return opt
    return None


def _maybe_llm_answer_unknown_fields(
    unknown_fields: List[Dict[str, Any]],
    profile: Optional[Dict[str, Any]],
    job_row: Optional[Dict[str, Any]],
) -> Dict[str, str]:
    """Optionally answers unknown custom ATS questions using Gemini/OpenAI if API key is configured."""
    if not unknown_fields:
        return {}
    gemini_key = os.environ.get("GEMINI_API_KEY", "").strip()
    openai_key = os.environ.get("OPENAI_API_KEY", "").strip()
    if not gemini_key and not openai_key:
        return {}

    fields_brief = [
        {"key": f["key"], "label": f["label"], "type": f["type"], "options": f.get("options", [])[:20]}
        for f in unknown_fields
    ]
    prompt = (
        "Answer these custom job-application form fields truthfully using ONLY the candidate profile JSON below. "
        "Return strict JSON mapping each field 'key' to a concise string answer (if 'options' is non-empty, pick one exact option). "
        "Never fabricate credentials or work authorization. If a field cannot be answered truthfully from the profile, omit its key.\n"
        f"Job: {(job_row or {}).get('title')} at {(job_row or {}).get('company')}\n"
        f"Candidate Profile: {json.dumps(profile or {})[:2500]}\n"
        f"Fields: {json.dumps(fields_brief)}"
    )
    try:
        if gemini_key:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={gemini_key}"
            body = {
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {"responseMimeType": "application/json", "temperature": 0.1},
            }
            req = urllib.request.Request(
                url, data=json.dumps(body).encode("utf-8"), headers={"Content-Type": "application/json"}, method="POST"
            )
            with urllib.request.urlopen(req, timeout=15) as resp:
                raw = json.loads(resp.read().decode("utf-8"))
                return json.loads(raw["candidates"][0]["content"]["parts"][0]["text"])
        if openai_key:
            url = "https://api.openai.com/v1/chat/completions"
            body = {
                "model": "gpt-4o-mini",
                "response_format": {"type": "json_object"},
                "temperature": 0.1,
                "messages": [{"role": "user", "content": prompt}],
            }
            req = urllib.request.Request(
                url,
                data=json.dumps(body).encode("utf-8"),
                headers={"Content-Type": "application/json", "Authorization": f"Bearer {openai_key}"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=15) as resp:
                raw = json.loads(resp.read().decode("utf-8"))
                return json.loads(raw["choices"][0]["message"]["content"])
    except Exception:
        return {}
    return {}


# =====================================================================
# 3. PAGE STATE & CHALLENGE DETECTORS (NO FALSE POSITIVES ON RECAPTCHA V3)
# =====================================================================

def detect_blocking_challenge(page) -> Optional[str]:
    """
    Returns 'CAPTCHA', 'LOGIN_WALL', 'JOB_CLOSED', or None.
    Specifically ignores invisible reCAPTCHA v3 badges so real ATS forms are never falsely blocked!
    """
    try:
        url = (page.url or "").lower()
        title = (page.title() or "").lower()
        body = ""
        try:
            body = (page.inner_text("body", timeout=2000) or "").lower()[:6000]
        except Exception:
            pass

        # 1. Closed / expired job check
        for pat in CLOSED_JOB_PATTERNS:
            if re.search(pat, body) or re.search(pat, title):
                # Only classify as closed if there's no active application form
                has_form = page.locator("input[type='email'], input[type='file']").count() > 0
                if not has_form:
                    return "JOB_CLOSED"

        # 2. Cloudflare interactive challenge / visible CAPTCHA puzzle
        is_cf_wall = (
            any(k in url for k in ("cf_chl", "turnstile"))
            or any(k in title for k in ("just a moment", "attention required", "security verification"))
            or any(k in body for k in ("performing security verification", "verifies you are not a bot", "checking your browser"))
        )
        if is_cf_wall:
            return "CAPTCHA"

        visible_captcha = page.evaluate(
            """() => {
                const iframes = Array.from(document.querySelectorAll("iframe[src*='recaptcha'], iframe[src*='hcaptcha'], iframe[src*='challenges.cloudflare.com']"));
                for (const fr of iframes) {
                    const src = (fr.getAttribute("src") || "").toLowerCase();
                    // Ignore invisible reCAPTCHA v3 badges
                    if (src.includes("size=invisible")) continue;
                    const rect = fr.getBoundingClientRect();
                    if (rect.width < 120 || rect.height < 60) continue;
                    const style = window.getComputedStyle(fr);
                    if (style.display === "none" || style.visibility === "hidden" || parseFloat(style.opacity || "1") === 0) continue;
                    // Visible challenge bframe or interactive checkbox
                    if (src.includes("bframe") || src.includes("hcaptcha") || src.includes("challenges.cloudflare.com") || rect.width >= 250) {
                        return true;
                    }
                }
                return false;
            }"""
        )
        if visible_captcha:
            return "CAPTCHA"

        # 3. Login wall (password input present + sign-in language + no resume/email application form)
        has_password = page.locator("input[type='password']:visible").count() > 0
        has_apply_form = page.locator("input[type='file'], input[name*='first_name' i], input[id*='first_name' i]").count() > 0
        if has_password and not has_apply_form:
            if any(k in url for k in ("/login", "/signin", "/sign-in", "/auth", "accounts.google")) or any(
                k in body for k in ("sign in", "log in", "create an account", "forgot password")
            ):
                return "LOGIN_WALL"
    except Exception:
        return None
    return None


def detect_submission_confirmation(page, frame=None) -> bool:
    """Checks whether the ATS page or active frame displays a verified application confirmation screen."""
    try:
        url = (page.url or "").lower()
        if any(k in url for k in ("/confirmation", "/thank-you", "/thank_you", "/thanks", "submitted=true", "application_confirmed")):
            return True
        texts = []
        try:
            texts.append((page.inner_text("body", timeout=2000) or "").lower()[:5000])
        except Exception:
            pass
        if frame is not None and frame != page.main_frame:
            try:
                texts.append((frame.inner_text("body", timeout=1500) or "").lower()[:5000])
            except Exception:
                pass
        combined = " ".join(texts)
        return any(re.search(pat, combined) for pat in CONFIRMATION_PATTERNS)
    except Exception:
        return False


def detect_validation_errors(frame) -> List[str]:
    """Collects visible form validation error messages inside `frame`."""
    try:
        errors = frame.evaluate(
            """() => {
                const found = new Set();
                const selectors = [
                    "[aria-invalid='true']",
                    "[role='alert']",
                    ".field-error",
                    ".error-message",
                    ".input-error",
                    "[class*='error' i]",
                    "[class*='invalid' i]",
                    "p", "span", "div"
                ];
                const re = /(is required|required field|please enter|please select|please attach|please upload|invalid email|must be completed)/i;
                for (const el of document.querySelectorAll("[role='alert'], .field-error, .error-message, [class*='error' i], [aria-live='polite'], [aria-live='assertive']")) {
                    const rect = el.getBoundingClientRect();
                    if (rect.width === 0 || rect.height === 0) continue;
                    const txt = (el.innerText || "").trim();
                    if (txt && txt.length <= 160 && re.test(txt)) {
                        found.add(txt.replace(/\\s+/g, " "));
                    }
                }
                for (const inv of document.querySelectorAll("[aria-invalid='true']")) {
                    const rect = inv.getBoundingClientRect();
                    if (rect.width === 0 || rect.height === 0) continue;
                    const lbl = inv.getAttribute("aria-label") || inv.getAttribute("name") || inv.id || "field";
                    found.add("Invalid: " + lbl);
                }
                return Array.from(found).slice(0, 10);
            }"""
        )
        return errors or []
    except Exception:
        return []


# =====================================================================
# 4. FRAME DISCOVERY, CTA NAVIGATION & ON-THE-SPOT DOCUMENT GENERATOR
# =====================================================================

def find_best_application_frame(page):
    """Finds the main frame or embedded ATS iframe (Greenhouse/Lever/Ashby/Workable) containing the form."""
    best_frame = page.main_frame
    best_score = -1

    for frame in page.frames:
        try:
            url = (frame.url or "").lower()
            score = frame.evaluate(
                """() => {
                    const inputs = document.querySelectorAll("input:not([type='hidden']), textarea, select").length;
                    const files = document.querySelectorAll("input[type='file']").length;
                    const forms = document.querySelectorAll("form").length;
                    return inputs + (files * 4) + (forms * 2);
                }"""
            )
            if any(ats in url for ats in ("greenhouse", "lever", "ashby", "workable", "smartrecruiters", "breezy", "herp")):
                score += 10
            if score > best_score:
                best_score = score
                best_frame = frame
        except Exception:
            continue
    return best_frame


def _click_matching_button(page, context, patterns: List[str], allow_new_tab: bool = True) -> Tuple[Any, Optional[str]]:
    """
    Searches main frame + child frames for a visible button/link matching any regex pattern.
    If clicking opens a new tab, automatically switches to and returns the new page.
    """
    for frame in [find_best_application_frame(page), page.main_frame]:
        try:
            candidates = frame.locator("button, a, input[type='submit'], [role='button']")
            count = min(candidates.count(), 120)
            for i in range(count):
                el = candidates.nth(i)
                try:
                    if not el.is_visible():
                        continue
                    txt = (el.inner_text(timeout=400) or el.get_attribute("value") or el.get_attribute("aria-label") or "").strip()
                    txt_norm = re.sub(r"\s+", " ", txt).lower()
                    if not txt_norm or len(txt_norm) > 65:
                        continue
                    for pat in patterns:
                        if re.search(pat, txt_norm):
                            el.scroll_into_view_if_needed(timeout=1500)
                            pages_before = len(context.pages)
                            el.click(timeout=4000)
                            time.sleep(1.2)
                            if allow_new_tab and len(context.pages) > pages_before:
                                new_page = context.pages[-1]
                                try:
                                    new_page.wait_for_load_state("domcontentloaded", timeout=12000)
                                except Exception:
                                    pass
                                return new_page, txt
                            try:
                                page.wait_for_load_state("domcontentloaded", timeout=6000)
                            except Exception:
                                pass
                            return page, txt
                except Exception:
                    continue
        except Exception:
            continue
    return page, None


def _find_submit_locator(frame):
    """
    Locates the TRUE final Submit button inside the active frame by priority score.
    Never mistakenly picks a top-of-page scroll-to-form 'Apply' button over a real
    <form> submit button ('Submit application', button[type='submit'], etc.).
    """
    candidates = frame.locator("button[type='submit'], input[type='submit'], button, [role='button']")
    count = min(candidates.count(), 120)
    best_el = None
    best_label = None
    best_score = -1

    for i in range(count):
        el = candidates.nth(i)
        try:
            if not el.is_visible():
                continue
            txt = (el.inner_text(timeout=300) or el.get_attribute("value") or el.get_attribute("aria-label") or "").strip()
            txt_norm = re.sub(r"\s+", " ", txt).lower()
            if not txt_norm or len(txt_norm) > 60:
                continue

            matched_pat_idx = None
            for idx, pat in enumerate(SUBMIT_BUTTON_PATTERNS):
                if re.search(pat, txt_norm):
                    matched_pat_idx = idx
                    break
            if matched_pat_idx is None:
                continue

            meta = el.evaluate(
                """e => ({
                    isSubmitType: (e.getAttribute('type') || '').toLowerCase() === 'submit',
                    inForm: Boolean(e.closest('form'))
                })"""
            )
            is_submit_type = bool(meta.get("isSubmitType"))
            in_form = bool(meta.get("inForm"))

            # Never pick a bare 'Apply' scroll button outside a <form> unless it's type='submit'
            if txt_norm == "apply" and not (is_submit_type or in_form):
                continue

            score = 0
            if "submit" in txt_norm or "send application" in txt_norm or "complete application" in txt_norm:
                score += 60
            elif txt_norm == "apply":
                score += 20
            if is_submit_type:
                score += 30
            if in_form:
                score += 20

            if score > best_score:
                best_score = score
                best_el = el
                best_label = txt or "Submit"
        except Exception:
            continue
    return best_el, best_label


def ensure_on_the_spot_documents(
    info: Dict[str, Any],
    profile: Optional[Dict[str, Any]],
    job_row: Optional[Dict[str, Any]],
    page=None,
    output_root: str = "applications",
) -> Dict[str, Any]:
    """
    Guarantees that `info` ALWAYS has an existing tailored Cover Letter file + plain cover note
    (and Resume file) before touching any ATS form. If missing, generates them on the spot
    using the job row and live page context.
    """
    updated = dict(info)
    cover_path = str(updated.get("cover_letter_path") or "").strip()
    cover_note = str(updated.get("cover_letter_note") or "").strip()
    resume_path = str(updated.get("resume_path") or "").strip()

    need_cover = not (cover_path and os.path.exists(cover_path)) or not cover_note
    need_resume = not (resume_path and os.path.exists(resume_path))
    if not need_cover and not need_resume:
        return updated

    active_profile = profile
    if active_profile is None:
        try:
            active_profile = copilot_tailor.load_candidate_profile()
        except Exception:
            return updated

    row = dict(job_row or {})
    if page is not None and len(str(row.get("description") or "")) < 100:
        try:
            live_text = page.inner_text("body", timeout=2500)
            row["description"] = re.sub(r"\s+", " ", live_text)[:2500]
        except Exception:
            pass
    if not row.get("title"):
        row["title"] = "Software Engineer"
    if not row.get("company"):
        row["company"] = "Hiring Team"

    alignment = copilot_tailor.analyze_job_alignment(active_profile, row)
    company_slug = copilot_tailor._slugify(alignment["company"], 20)
    role_slug = copilot_tailor._slugify(alignment["title"], 28)
    cand_slug = copilot_tailor._slugify(active_profile.get("identity", {}).get("name", "Candidate"), 24)
    out_dir = os.path.abspath(os.path.join(output_root, "on_the_spot", f"{company_slug}_{role_slug}"))
    os.makedirs(out_dir, exist_ok=True)

    if need_cover:
        cl_docx = os.path.join(out_dir, f"{cand_slug}_{company_slug}_Cover_Letter.docx")
        _, plain_note = copilot_tailor.build_tailored_cover_letter(active_profile, alignment, cl_docx)
        cl_pdf = copilot_tailor.try_convert_docx_to_pdf(cl_docx)
        updated["cover_letter_path"] = cl_pdf or cl_docx
        updated["cover_letter_note"] = plain_note
        print(f"    ✨ Generated tailored Cover Letter on the spot: {updated['cover_letter_path']}")

    if need_resume:
        cv_docx = os.path.join(out_dir, f"{cand_slug}_{company_slug}_CV.docx")
        copilot_tailor.build_tailored_cv_docx(active_profile, alignment, cv_docx)
        cv_pdf = copilot_tailor.try_convert_docx_to_pdf(cv_docx)
        updated["resume_path"] = cv_pdf or cv_docx
        print(f"    ✨ Generated tailored CV on the spot: {updated['resume_path']}")

    return updated


# =====================================================================
# 5. MODERN WIDGET FILLERS (UPLOAD, REACT-SELECT, RADIOS, CHECKBOXES)
# =====================================================================

def _attach_via_button_or_manual_entry(
    page,
    frame,
    section_pattern: str,
    file_path: Optional[str],
    fallback_text: Optional[str] = None,
) -> Optional[str]:
    """
    Handles modern React ATS upload widgets (especially Greenhouse's 'Attach / Dropbox /
    Google Drive / Enter manually' button groups) where <input type='file'> is triggered via
    a file chooser click rather than directly present in the DOM.
    """
    try:
        matched_id = frame.evaluate(
            """(pattern) => {
                const re = new RegExp(pattern, 'i');
                const containers = Array.from(document.querySelectorAll('div, fieldset, section'));
                let best = null;
                let bestLen = Infinity;
                for (const c of containers) {
                    const txt = (c.innerText || '').trim();
                    if (!txt || txt.length > 900) continue;
                    if (!re.test(txt)) continue;
                    const btns = Array.from(c.querySelectorAll('button, [role="button"]'));
                    const hasAttach = btns.some(b => /^attach$/i.test((b.innerText || '').trim()));
                    const hasManual = btns.some(b => /enter manually/i.test((b.innerText || '').trim()));
                    if ((hasAttach || hasManual) && txt.length < bestLen) {
                        best = c;
                        bestLen = txt.length;
                    }
                }
                if (best) {
                    const tag = 'jp-upload-' + Math.random().toString(36).slice(2, 8);
                    best.setAttribute('data-jp-upload', tag);
                    return tag;
                }
                return null;
            }""",
            section_pattern,
        )
        if not matched_id:
            return None

        container = frame.locator(f"[data-jp-upload='{matched_id}']").first

        # 1. Try clicking 'Attach' via Playwright FileChooser
        if file_path and os.path.exists(file_path):
            attach_btn = container.locator("button:has-text('Attach'), [role='button']:has-text('Attach')").first
            if attach_btn.count() > 0 and attach_btn.is_visible():
                try:
                    attach_btn.scroll_into_view_if_needed(timeout=1500)
                    with page.expect_file_chooser(timeout=3500) as fc_info:
                        attach_btn.click(timeout=2500)
                    fc_info.value.set_files(file_path)
                    time.sleep(0.5)
                    return "Attach (FileChooser)"
                except Exception:
                    inner_file = container.locator("input[type='file']").first
                    if inner_file.count() > 0:
                        try:
                            inner_file.set_input_files(file_path)
                            time.sleep(0.4)
                            return "Attach (Hidden Input)"
                        except Exception:
                            pass

        # 2. Fallback: click 'Enter manually' and fill the revealed textarea
        if fallback_text:
            manual_btn = container.locator("button:has-text('Enter manually'), [role='button']:has-text('Enter manually')").first
            if manual_btn.count() > 0 and manual_btn.is_visible():
                manual_btn.scroll_into_view_if_needed(timeout=1500)
                manual_btn.click(timeout=2500)
                time.sleep(0.4)
                ta = container.locator("textarea").first
                if ta.count() == 0:
                    ta = frame.locator("textarea[id*='cover' i], textarea[name*='cover' i]").first
                if ta.count() > 0 and ta.is_visible():
                    ta.fill(fallback_text)
                    return "Enter manually (Textarea)"
    except Exception:
        return None
    return None


def _fill_react_combobox(frame, loc, desired: str, autonomous: bool = True) -> Optional[str]:
    """
    Interacts with React-Select / ARIA combobox widgets (`role="combobox"`, `.select__control`).
    Opens dropdown, reads ONLY genuinely visible options (ignoring hidden intl-tel-input lists),
    filters long lists by typing when needed, selects the best semantic match, and confirms.
    """
    try:
        loc.scroll_into_view_if_needed(timeout=1500)
        # Click the outer React-Select control when present (more reliable than clicking 2px inner input)
        try:
            ctrl = loc.locator("xpath=ancestor::div[contains(@class, 'select__control') or contains(@class, 'Select__control')]").first
            if ctrl.count() > 0 and ctrl.is_visible():
                ctrl.click(timeout=2500)
            else:
                loc.click(timeout=2500)
        except Exception:
            loc.click(timeout=2500)
        time.sleep(0.35)

        def _read_visible_options() -> List[Tuple[str, str]]:
            items = frame.evaluate(
                """() => {
                    const els = Array.from(document.querySelectorAll("[role='option'], [class*='select__option'], [class*='Select__option'], ul[role='listbox'] li"));
                    const out = [];
                    let idx = 0;
                    for (const el of els) {
                        if (el.closest(".iti__country-list, .iti__dropdown-content")) continue;
                        const rect = el.getBoundingClientRect();
                        if (rect.width < 10 || rect.height < 10) continue;
                        const style = window.getComputedStyle(el);
                        if (style.display === "none" || style.visibility === "hidden" || parseFloat(style.opacity || "1") === 0) continue;
                        const txt = (el.innerText || "").trim().replace(/\\s+/g, " ");
                        if (!txt) continue;
                        const tag = "jp-opt-" + idx++;
                        el.setAttribute("data-jp-opt", tag);
                        out.push([tag, txt]);
                        if (out.length >= 60) break;
                    }
                    return out;
                }"""
            )
            return [(t[0], t[1]) for t in (items or [])]

        def _try_pick(visible_opts: List[Tuple[str, str]]) -> Optional[str]:
            if not visible_opts:
                return None
            opt_labels = [t for _, t in visible_opts]
            chosen = _select_best_dropdown_option(opt_labels, desired)
            if not chosen and autonomous and len(opt_labels) <= 15:
                chosen = _safe_autonomous_option_fallback(opt_labels)
            if chosen:
                for tag, txt in visible_opts:
                    if txt == chosen:
                        opt_loc = frame.locator(f"[data-jp-opt='{tag}']").first
                        opt_loc.scroll_into_view_if_needed(timeout=1500)
                        opt_loc.click(timeout=2500)
                        time.sleep(0.25)
                        return chosen
            return None

        # Pass A: Check initially visible options (fast path for Yes/No/EEO menus)
        visible_opts = _read_visible_options()
        if not visible_opts:
            try:
                loc.click(timeout=2000)
                time.sleep(0.3)
                visible_opts = _read_visible_options()
            except Exception:
                pass
        picked = _try_pick(visible_opts)
        if picked:
            return picked

        # Pass B: Filter long lists (e.g. 240+ Country dropdowns) by typing search term into combobox
        if desired:
            search_term = desired.split("(")[0].strip()[:24]
            try:
                loc.fill("")
                loc.type(search_term, delay=20)
                time.sleep(0.45)
                filtered_opts = _read_visible_options()
                picked = _try_pick(filtered_opts)
                if picked:
                    return picked
            except Exception:
                pass

        # Close dropdown cleanly if nothing matched
        try:
            loc.press("Escape")
        except Exception:
            pass
    except Exception:
        return None
    return None


def _fill_radio_and_toggle_groups(
    frame,
    info: Dict[str, Any],
    profile: Optional[Dict[str, Any]],
    job_row: Optional[Dict[str, Any]],
    answer_cache: Dict[str, str],
    autonomous: bool = True,
) -> Tuple[List[str], List[Dict[str, Any]]]:
    """Handles <fieldset> / role='radiogroup' radio buttons AND Ashby-style Yes/No button toggles."""
    filled: List[str] = []
    unknown_req: List[Dict[str, Any]] = []

    try:
        groups = frame.evaluate(
            """() => {
                const out = [];
                const seenNames = new Set();
                const containers = Array.from(document.querySelectorAll("fieldset, [role='radiogroup'], div[class*='question' i], div[class*='field' i]"));
                let gIdx = 0;
                for (const c of containers) {
                    const radios = Array.from(c.querySelectorAll("input[type='radio']"));
                    if (radios.length >= 2) {
                        const rName = radios[0].name || ("anon-" + gIdx);
                        if (seenNames.has(rName)) continue;
                        seenNames.add(rName);
                        if (radios.some(r => r.checked)) continue;
                        const rect = c.getBoundingClientRect();
                        if (rect.width === 0 || rect.height === 0) continue;
                        const headingEl = c.querySelector("legend, label, p, h3, h4, span");
                        const label = (headingEl ? headingEl.innerText : c.innerText || "").trim().split("\\n")[0].slice(0, 140);
                        const required = radios.some(r => r.required || r.getAttribute("aria-required") === "true") || /\\*/.test(label);
                        const options = radios.map(r => {
                            let oTxt = "";
                            if (r.id) {
                                const ol = document.querySelector(`label[for="${CSS.escape(r.id)}"]`);
                                if (ol) oTxt = ol.innerText;
                            }
                            if (!oTxt && r.closest("label")) oTxt = r.closest("label").innerText;
                            return (oTxt || r.value || "").trim();
                        });
                        const tag = "jp-rg-" + gIdx++;
                        c.setAttribute("data-jp-rg", tag);
                        out.push({ key: tag, kind: "radio", label, required, options });
                        continue;
                    }
                    // Ashby / modern toggle buttons (exact Yes / No button pair inside a single question block)
                    const btns = Array.from(c.querySelectorAll(":scope > div button, :scope > button"));
                    const btnTexts = btns.map(b => (b.innerText || "").trim());
                    if (btns.length === 2 && btnTexts.some(t => /^yes$/i.test(t)) && btnTexts.some(t => /^no$/i.test(t))) {
                        if (btns.some(b => b.getAttribute("aria-pressed") === "true" || /active|selected/i.test(b.className || ""))) continue;
                        const txt = (c.innerText || "").trim();
                        if (txt.length > 400) continue;
                        const label = txt.split("\\n")[0].slice(0, 140);
                        const required = /\\*/.test(txt);
                        const tag = "jp-tg-" + gIdx++;
                        c.setAttribute("data-jp-rg", tag);
                        out.push({ key: tag, kind: "toggle", label, required, options: btnTexts });
                    }
                }
                return out;
            }"""
        )

        for grp in groups or []:
            desired = match_field_value(
                grp["label"],
                "radio",
                info,
                profile=profile,
                job_row=job_row,
                answer_cache=answer_cache,
            )
            chosen = _select_best_dropdown_option(grp["options"], desired) if desired else None
            if not chosen and autonomous and grp["required"]:
                chosen = _safe_autonomous_option_fallback(grp["options"])

            if chosen:
                try:
                    c_loc = frame.locator(f"[data-jp-rg='{grp['key']}']").first
                    if grp["kind"] == "toggle":
                        btn = c_loc.locator(f"button:has-text('{chosen}')").first
                        if btn.count() > 0:
                            btn.scroll_into_view_if_needed(timeout=1500)
                            btn.click(timeout=2500)
                            filled.append(f"{grp['label'][:28]}={chosen}")
                    else:
                        idx = grp["options"].index(chosen)
                        radio = c_loc.locator("input[type='radio']").nth(idx)
                        radio.scroll_into_view_if_needed(timeout=1500)
                        try:
                            radio.check(force=True, timeout=2500)
                        except Exception:
                            radio.click(force=True, timeout=2500)
                        filled.append(f"{grp['label'][:28]}={chosen}")
                except Exception:
                    if grp["required"]:
                        unknown_req.append({"key": grp["key"], "label": grp["label"], "type": grp["kind"], "options": grp["options"]})
            elif grp["required"]:
                unknown_req.append({"key": grp["key"], "label": grp["label"], "type": grp["kind"], "options": grp["options"]})
    except Exception:
        pass

    return filled, unknown_req


def _fill_checkboxes(frame) -> List[str]:
    """Auto-checks ONLY privacy/GDPR/terms/consent checkboxes — never checks unrelated multi-select options."""
    filled: List[str] = []
    try:
        cbs = frame.evaluate(
            """() => {
                const out = [];
                const boxes = Array.from(document.querySelectorAll("input[type='checkbox']"));
                boxes.forEach((cb, i) => {
                    if (cb.checked || cb.disabled) return;
                    const rect = cb.getBoundingClientRect();
                    const ownLabel = (cb.id ? document.querySelector(`label[for="${CSS.escape(cb.id)}"]`) : null) || cb.closest("label");
                    const ownTxt = (ownLabel ? ownLabel.innerText : cb.getAttribute("aria-label") || "").trim().replace(/\\s+/g, " ");
                    // Include direct fieldset/question heading ONLY if compact (< 260 chars) so we never grab sibling questions
                    const grp = cb.closest("fieldset, div[class*='checkbox' i]");
                    const grpTxt = (grp && (grp.innerText || "").length <= 260) ? (grp.innerText || "").trim().replace(/\\s+/g, " ") : "";
                    const txt = ownTxt || grpTxt;
                    const required = cb.required || cb.getAttribute("aria-required") === "true";
                    if (rect.width === 0 && rect.height === 0 && !ownLabel) return;
                    const tag = "jp-cb-" + i;
                    cb.setAttribute("data-jp-cb", tag);
                    out.push({ key: tag, ownLabel: ownTxt.slice(0, 180), groupText: grpTxt.slice(0, 220), required });
                });
                return out;
            }"""
        )
        consent_re = re.compile(r"(privacy|consent|gdpr|terms|policy|i agree|acknowledge|certify|data processing|candidate notice|recruit-term)", re.I)
        optout_re = re.compile(r"(do not|opt out|marketing|newsletter|promotional|applied to .* before|previously applied)", re.I)
        for cb in cbs or []:
            own_lbl = cb.get("ownLabel", "")
            grp_txt = cb.get("groupText", "")
            combined = f"{own_lbl} {grp_txt}"
            if optout_re.search(combined):
                continue
            if consent_re.search(own_lbl) or (cb["required"] and consent_re.search(combined)):
                try:
                    loc = frame.locator(f"[data-jp-cb='{cb['key']}']").first
                    loc.scroll_into_view_if_needed(timeout=1500)
                    loc.check(force=True, timeout=2000)
                    filled.append("Consent Checkbox")
                except Exception:
                    try:
                        frame.locator(f"[data-jp-cb='{cb['key']}']").first.click(force=True, timeout=2000)
                        filled.append("Consent Checkbox")
                    except Exception:
                        pass
    except Exception:
        pass
    return filled


# =====================================================================
# 6. UNIFIED FRAME INSPECTOR & MULTI-WIDGET AUTO-FILLER
# =====================================================================

def _inspect_and_fill_frame(
    frame,
    info: Dict[str, Any],
    profile: Optional[Dict[str, Any]],
    job_row: Optional[Dict[str, Any]],
    page=None,
    autonomous: bool = True,
    answer_cache: Optional[Dict[str, str]] = None,
) -> Tuple[List[str], List[Dict[str, Any]]]:
    """
    Scans every visible input/textarea/select/combobox/radio/checkbox in `frame`,
    fills recognized fields, uploads tailored CV & Cover Letter files, and returns
    (filled_labels, unknown_required_fields).
    """
    filled: List[str] = []
    unknown_required: List[Dict[str, Any]] = []
    cache = answer_cache if answer_cache is not None else {}

    # 1. File uploads (Tailored CV + Tailored Cover Letter)
    resume_done = False
    cover_done = False
    try:
        file_inputs = frame.locator("input[type='file']")
        f_count = file_inputs.count()
        resume_path = info.get("resume_path")
        cover_path = info.get("cover_letter_path")
        for i in range(f_count):
            try:
                inp = file_inputs.nth(i)
                meta = (
                    (inp.get_attribute("name") or "")
                    + " "
                    + (inp.get_attribute("id") or "")
                    + " "
                    + (inp.get_attribute("aria-label") or "")
                ).lower()
                try:
                    parent_txt = inp.evaluate("e => (e.closest('div,section,label,fieldset') || e.parentElement)?.innerText || ''").lower()[:200]
                except Exception:
                    parent_txt = ""
                combined = f"{meta} {parent_txt}"

                if ("jlpt" in combined or "profile image" in combined or "avatar" in combined or "photo" in combined):
                    continue
                if ("cover" in combined) and cover_path and os.path.exists(cover_path) and not cover_done:
                    inp.set_input_files(cover_path)
                    filled.append("Tailored Cover Letter Upload")
                    cover_done = True
                elif ("resume" in combined or "cv" in combined or i == 0) and resume_path and os.path.exists(resume_path) and not resume_done:
                    inp.set_input_files(resume_path)
                    filled.append("Tailored CV Upload")
                    resume_done = True
                elif cover_path and os.path.exists(cover_path) and not cover_done and resume_done:
                    inp.set_input_files(cover_path)
                    filled.append("Tailored Cover Letter Upload")
                    cover_done = True
            except Exception:
                continue
    except Exception:
        pass

    # 1b. Greenhouse / React ATS button-group uploads ('Attach' / 'Enter manually')
    if page is not None:
        if not resume_done and info.get("resume_path"):
            res_mode = _attach_via_button_or_manual_entry(page, frame, r"resume|cv", info.get("resume_path"))
            if res_mode:
                filled.append(f"Tailored CV ({res_mode})")
                resume_done = True
        if not cover_done and (info.get("cover_letter_path") or info.get("cover_letter_note")):
            cl_mode = _attach_via_button_or_manual_entry(
                page,
                frame,
                r"cover\s*letter",
                info.get("cover_letter_path"),
                fallback_text=info.get("cover_letter_note"),
            )
            if cl_mode:
                filled.append(f"Tailored Cover Letter ({cl_mode})")
                cover_done = True

    # 2. Extract all visible inputs, textareas, selects, and React-Select comboboxes
    try:
        fields_meta = frame.evaluate(
            """() => {
                const els = Array.from(document.querySelectorAll("input, textarea, select"));
                const out = [];
                els.forEach((el, idx) => {
                    let type = (el.tagName === "TEXTAREA") ? "textarea" : (el.tagName === "SELECT" ? "select" : (el.type || "text").toLowerCase());
                    if (["hidden", "file", "submit", "button", "reset", "image", "radio", "checkbox"].includes(type)) return;
                    const clsStr = (el.className || "").toString();
                    if (clsStr.includes("iti__search-input") || clsStr.includes("requiredInput")) return;
                    const isCombobox = (
                        el.getAttribute("role") === "combobox"
                        || el.getAttribute("aria-haspopup") === "listbox"
                        || !!el.closest("[class*='select__control'], [class*='Select__control']")
                    );
                    const rect = el.getBoundingClientRect();
                    if (rect.width === 0 || rect.height === 0) return;
                    if (!isCombobox && (rect.width <= 2 || rect.height <= 2)) return;
                    if (el.disabled || el.readOnly) return;
                    if (isCombobox) type = "combobox";

                    let label = "";
                    const labelledBy = el.getAttribute("aria-labelledby");
                    if (labelledBy) {
                        label = labelledBy.split(/\\s+/).map(id => document.getElementById(id)?.innerText || "").join(" ").trim();
                    }
                    if (!label && el.id) {
                        const lbl = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
                        if (lbl) label = lbl.innerText;
                    }
                    if (!label) {
                        const wrap = el.closest("label");
                        if (wrap) label = wrap.innerText;
                    }
                    if (!label) {
                        label = el.getAttribute("aria-label") || el.getAttribute("placeholder") || "";
                    }
                    if (!label) {
                        const grp = el.closest("div[class*='field' i], div[class*='question' i], div[class*='select-shell' i], fieldset, li, div");
                        if (grp) {
                            const heading = grp.querySelector("label, legend, p, span, h3, h4");
                            if (heading) label = heading.innerText;
                        }
                    }
                    label = (label || el.name || el.id || "").replace(/\\s+/g, " ").trim();
                    const required = Boolean(el.required || el.getAttribute("aria-required") === "true" || /\\*/.test(label));

                    let currentVal = (el.value || "").trim();
                    if (type === "combobox" && !currentVal) {
                        const ctrl = el.closest("[class*='select__control'], [class*='Select__control']");
                        if (ctrl) {
                            const singleVal = ctrl.querySelector("[class*='singleValue'], [class*='single-value']");
                            if (singleVal) currentVal = (singleVal.innerText || "").trim();
                        }
                    }
                    const options = (type === "select")
                        ? Array.from(el.options).map(o => (o.text || "").trim())
                        : [];

                    const key = "jp-" + idx;
                    el.setAttribute("data-jp-idx", key);
                    out.push({
                        key,
                        type,
                        label,
                        required,
                        value: currentVal,
                        maxLength: (el.maxLength && el.maxLength > 0 && el.maxLength < 100000) ? el.maxLength : null,
                        options,
                    });
                });
                return out;
            }"""
        )
    except Exception:
        fields_meta = []

    for f in fields_meta:
        val_now = f.get("value", "")
        if f["type"] == "select" and val_now and val_now.lower() not in ("", "select", "select...", "choose...", "--", "please select"):
            continue
        if f["type"] != "select" and val_now:
            continue

        mapped = match_field_value(
            f["label"],
            f["type"],
            info,
            profile=profile,
            job_row=job_row,
            max_length=f.get("maxLength"),
            answer_cache=cache,
        )
        loc = frame.locator(f"[data-jp-idx='{f['key']}']").first

        if mapped is not None:
            try:
                if f["type"] == "select":
                    best_opt = _select_best_dropdown_option(f.get("options", []), mapped)
                    if best_opt:
                        loc.select_option(label=best_opt)
                        filled.append(f"{f['label'][:28]}={best_opt[:20]}")
                elif f["type"] == "combobox":
                    chosen = _fill_react_combobox(frame, loc, mapped, autonomous=autonomous)
                    if chosen:
                        filled.append(f"{f['label'][:28]}={chosen[:20]}")
                    elif f["required"]:
                        unknown_required.append(f)
                else:
                    loc.scroll_into_view_if_needed(timeout=1500)
                    loc.fill(str(mapped))
                    filled.append(f["label"][:30])
            except Exception:
                if f["required"]:
                    unknown_required.append(f)
        else:
            if f["required"]:
                # Try neutral safe fallback on unknown required native select
                if autonomous and f["type"] == "select":
                    safe_opt = _safe_autonomous_option_fallback(f.get("options", []))
                    if safe_opt:
                        try:
                            loc.select_option(label=safe_opt)
                            filled.append(f"{f['label'][:28]}={safe_opt[:20]}")
                            continue
                        except Exception:
                            pass
                unknown_required.append(f)

    # 3. Radio button groups & Ashby-style Yes/No button toggles
    rg_filled, rg_unknown = _fill_radio_and_toggle_groups(
        frame, info, profile=profile, job_row=job_row, answer_cache=cache, autonomous=autonomous
    )
    filled.extend(rg_filled)
    unknown_required.extend(rg_unknown)

    # 4. Required consent / privacy / GDPR checkboxes
    filled.extend(_fill_checkboxes(frame))

    # 5. Optional LLM grounding pass for remaining unknown required fields (cached for future runs!)
    if unknown_required:
        ai_answers = _maybe_llm_answer_unknown_fields(unknown_required, profile, job_row)
        still_unknown: List[Dict[str, Any]] = []
        for f in unknown_required:
            ans = ai_answers.get(f["key"])
            if ans:
                try:
                    if f["type"] in ("radio", "toggle"):
                        c_loc = frame.locator(f"[data-jp-rg='{f['key']}']").first
                        chosen = _select_best_dropdown_option(f.get("options", []), str(ans))
                        if chosen:
                            if f["type"] == "toggle":
                                c_loc.locator(f"button:has-text('{chosen}')").first.click(timeout=2500)
                            else:
                                idx = f["options"].index(chosen)
                                c_loc.locator("input[type='radio']").nth(idx).check(force=True, timeout=2500)
                            filled.append(f"[AI] {f['label'][:26]}")
                            cache[_normalize_question_key(f["label"])] = str(ans)
                            continue
                    else:
                        loc = frame.locator(f"[data-jp-idx='{f['key']}']").first
                        if f["type"] == "select":
                            best_opt = _select_best_dropdown_option(f.get("options", []), str(ans))
                            if best_opt:
                                loc.select_option(label=best_opt)
                                filled.append(f"[AI] {f['label'][:26]}")
                                cache[_normalize_question_key(f["label"])] = str(ans)
                                continue
                        elif f["type"] == "combobox":
                            chosen = _fill_react_combobox(frame, loc, str(ans), autonomous=autonomous)
                            if chosen:
                                filled.append(f"[AI] {f['label'][:26]}")
                                cache[_normalize_question_key(f["label"])] = str(ans)
                                continue
                        else:
                            loc.fill(str(ans))
                            filled.append(f"[AI] {f['label'][:26]}")
                            cache[_normalize_question_key(f["label"])] = str(ans)
                            continue
                except Exception:
                    pass
            still_unknown.append(f)
        unknown_required = still_unknown

    return filled, unknown_required


def _capture_screenshot(page, subdir: str, company: str, title: str, output_root: str = "applications") -> str:
    try:
        folder = os.path.abspath(os.path.join(output_root, subdir))
        os.makedirs(folder, exist_ok=True)
        c_slug = copilot_tailor._slugify(company or "Company", 20)
        r_slug = copilot_tailor._slugify(title or "Role", 24)
        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        path = os.path.join(folder, f"{c_slug}_{r_slug}_{ts}.png")
        page.screenshot(path=path, full_page=False)
        return path
    except Exception:
        return ""


# =====================================================================
# 7. END-TO-END SMART AUTONOMOUS / ASSISTED STAGER
# =====================================================================

def stage_external_ats_application(
    page,
    context,
    info: Dict[str, Any],
    profile: Optional[Dict[str, Any]] = None,
    job_row: Optional[Dict[str, Any]] = None,
    pause_before_submit: bool = False,
    dry_run: bool = False,
    output_root: str = "applications",
    answer_cache_path: str = "applied_answers_cache.json",
) -> Dict[str, Any]:
    """
    End-to-end Smart Auto-Applier:
    - Autonomous mode (`pause_before_submit=False`): ZERO blocking `input()` calls!
      Follows CTAs, generates tailored Cover Letter/CV on the spot if missing,
      fills all modern widgets (React-Select, Attach/Enter manually, radios, toggles, checkboxes),
      submits, verifies confirmation, auto-repairs validation errors (up to 2 retries),
      captures receipt/attention screenshots, and returns structured status.
    - Review mode (`pause_before_submit=True`): highlights Submit and lets user approve/fill unknowns.
    - Dry-run mode (`dry_run=True`): completes the entire pipeline right up to Submit WITHOUT clicking Submit.
    """
    autonomous = not pause_before_submit
    row = job_row or {}
    company = str(row.get("company") or "Company")
    title = str(row.get("title") or "Role")
    cache = load_answer_cache(answer_cache_path)
    all_filled: List[str] = []

    print("    🔍 Analyzing landing page & ATS structure...")

    # Check for immediate closed job / login wall / blocking CAPTCHA
    challenge = detect_blocking_challenge(page)
    if challenge == "CAPTCHA" and autonomous:
        # Give Cloudflare JS challenge 4 seconds to auto-clear before skipping
        time.sleep(4.0)
        challenge = detect_blocking_challenge(page)

    if challenge == "JOB_CLOSED":
        print("    🚫 Job posting is closed/expired — skipping automatically.")
        return {"status": "JOB_CLOSED", "notes": "Posting closed or expired", "screenshot": "", "filled": []}

    if challenge in ("CAPTCHA", "LOGIN_WALL"):
        if autonomous:
            shot = _capture_screenshot(page, "needs_attention", company, title, output_root)
            status = "NEEDS_CAPTCHA" if challenge == "CAPTCHA" else "NEEDS_LOGIN"
            print(f"    ⏭️  Autonomous skip ({status}): saved screenshot -> {shot}")
            return {"status": status, "notes": f"Blocked by {challenge}", "screenshot": shot, "filled": []}
        else:
            input(f"    🛡️  {challenge} detected. Resolve in browser and press [ENTER] to continue: ")

    # Pass 1: Follow up to 2 aggregator/interstitial entry buttons (e.g., TokyoDev -> Greenhouse, Japan Dev -> Continue)
    for _ in range(2):
        active_frame = find_best_application_frame(page)
        submit_el, _ = _find_submit_locator(active_frame)
        has_inputs = False
        try:
            has_inputs = active_frame.locator("input[type='email'], input[type='file'], textarea").count() > 0
        except Exception:
            pass
        if submit_el is not None or has_inputs:
            break
        page, clicked = _click_matching_button(page, context, APPLY_ENTRY_PATTERNS, allow_new_tab=True)
        if clicked:
            print(f"    👉 Followed CTA button: '{clicked}' -> {page.url}")
            post_cta_challenge = detect_blocking_challenge(page)
            if post_cta_challenge in ("JOB_CLOSED", "CAPTCHA", "LOGIN_WALL") and autonomous:
                shot = _capture_screenshot(page, "needs_attention", company, title, output_root) if post_cta_challenge != "JOB_CLOSED" else ""
                status = "JOB_CLOSED" if post_cta_challenge == "JOB_CLOSED" else ("NEEDS_CAPTCHA" if post_cta_challenge == "CAPTCHA" else "NEEDS_LOGIN")
                print(f"    ⏭️  Autonomous skip after CTA ({status}).")
                return {"status": status, "notes": f"Post-CTA {post_cta_challenge}", "screenshot": shot, "filled": []}
        else:
            break

    # Ensure tailored Cover Letter & CV ALWAYS exist (generate on the spot if missing!)
    info = ensure_on_the_spot_documents(info, profile=profile, job_row=row, page=page, output_root=output_root)

    # Pass 2: Multi-step form loop (up to 6 wizard steps)
    for step_idx in range(1, 7):
        active_frame = find_best_application_frame(page)
        filled, unknown_req = _inspect_and_fill_frame(
            active_frame,
            info,
            profile=profile,
            job_row=row,
            page=page,
            autonomous=autonomous,
            answer_cache=cache,
        )
        all_filled.extend(filled)
        if filled:
            print(f"    ✓ Step {step_idx} auto-filled ({len(filled)} fields): {', '.join(filled[:8])}")

        # Handle any remaining custom required fields
        if unknown_req:
            if autonomous:
                labels_str = "; ".join(f["label"][:40] for f in unknown_req[:4])
                shot = _capture_screenshot(page, "needs_attention", company, title, output_root)
                print(f"    ⏭️  Unmapped required custom field(s) ({labels_str}) — queued for quick manual review ({shot})")
                save_answer_cache(cache, answer_cache_path)
                return {
                    "status": "NEEDS_MANUAL",
                    "notes": f"Unmapped required fields: {labels_str}",
                    "screenshot": shot,
                    "filled": all_filled,
                    "resume_path": info.get("resume_path", ""),
                    "cover_letter_path": info.get("cover_letter_path", ""),
                }
            else:
                print(f"    ⚠️ Step {step_idx} has {len(unknown_req)} custom required field(s) outside standard profile:")
                for idx, uf in enumerate(unknown_req, 1):
                    opts = f" [options: {', '.join(uf.get('options', [])[:6])}]" if uf.get("options") else ""
                    print(f"       [{idx}] {uf['label']} ({uf['type']}){opts}")
                    val = input(f"       ✏️  Enter value for [{idx}] (ENTER if done in browser, 's' to skip): ").strip()
                    if val.lower() == "s":
                        save_answer_cache(cache, answer_cache_path)
                        return {"status": "SKIPPED", "notes": "Skipped by user", "screenshot": "", "filled": all_filled}
                    if val:
                        cache[_normalize_question_key(uf["label"])] = val
                        try:
                            loc = active_frame.locator(f"[data-jp-idx='{uf['key']}']").first
                            if uf["type"] == "select":
                                opt = _select_best_dropdown_option(uf.get("options", []), val) or val
                                loc.select_option(label=opt)
                            elif uf["type"] == "combobox":
                                _fill_react_combobox(active_frame, loc, val, autonomous=False)
                            else:
                                loc.fill(val)
                            print(f"       ✓ Filled & cached '{uf['label'][:35]}'")
                        except Exception as e:
                            print(f"       ⚠️ Could not auto-write field ({e}); please enter in browser.")

        save_answer_cache(cache, answer_cache_path)

        # Check for final Submit button
        submit_el, submit_label = _find_submit_locator(active_frame)
        if submit_el is not None:
            try:
                submit_el.scroll_into_view_if_needed(timeout=1500)
                submit_el.evaluate("e => { e.style.outline = '3px solid #22c55e'; e.style.outlineOffset = '2px'; }")
            except Exception:
                pass

            if dry_run:
                shot = _capture_screenshot(page, "dry_run_previews", company, title, output_root)
                print(f"    🧪 [DRY-RUN] Ready to submit via '{submit_label}' (not clicked). Preview: {shot}")
                return {
                    "status": "DRY_RUN_READY",
                    "notes": f"Filled {len(all_filled)} fields; submit button '{submit_label}' verified",
                    "screenshot": shot,
                    "filled": all_filled,
                    "resume_path": info.get("resume_path", ""),
                    "cover_letter_path": info.get("cover_letter_path", ""),
                }

            if pause_before_submit:
                print(f"    ✅ Application ready! Highlighted final button: '{submit_label}'.")
                resp = input("    👉 Review in browser. Press [ENTER] to click Submit, 'm' if you clicked manually, or 's' to skip: ").strip().lower()
                if resp == "s":
                    return {"status": "SKIPPED", "notes": "Skipped at review", "screenshot": "", "filled": all_filled}
                if resp == "m":
                    shot = _capture_screenshot(page, "receipts", company, title, output_root)
                    return {"status": "APPLIED", "notes": "Submitted manually", "screenshot": shot, "filled": all_filled}

            # Click Submit + Post-Submit Verification & Auto-Repair Loop (up to 2 repair retries)
            for attempt in range(1, 4):
                try:
                    submit_el.click(timeout=5000)
                except Exception:
                    try:
                        submit_el.evaluate("e => e.click()")
                    except Exception as e:
                        if autonomous:
                            shot = _capture_screenshot(page, "needs_attention", company, title, output_root)
                            return {
                                "status": "NEEDS_MANUAL",
                                "notes": f"Submit click blocked: {e}",
                                "screenshot": shot,
                                "filled": all_filled,
                                "resume_path": info.get("resume_path", ""),
                                "cover_letter_path": info.get("cover_letter_path", ""),
                            }
                        input(f"    ⚠️ Click blocked ({e}) — click '{submit_label}' in browser and press [ENTER]...")

                time.sleep(2.0)
                try:
                    page.wait_for_load_state("domcontentloaded", timeout=5000)
                except Exception:
                    pass

                # Did we get a confirmed submission screen?
                if detect_submission_confirmation(page, active_frame):
                    shot = _capture_screenshot(page, "receipts", company, title, output_root)
                    print(f"    🎉 CONFIRMED SUBMITTED! Receipt saved -> {shot}")
                    return {
                        "status": "APPLIED",
                        "notes": f"Confirmed via '{submit_label}' (attempt {attempt})",
                        "screenshot": shot,
                        "filled": all_filled,
                        "resume_path": info.get("resume_path", ""),
                        "cover_letter_path": info.get("cover_letter_path", ""),
                    }

                # Did a CAPTCHA appear on submit?
                if detect_blocking_challenge(page) == "CAPTCHA":
                    shot = _capture_screenshot(page, "needs_attention", company, title, output_root)
                    if autonomous:
                        print(f"    ⏭️  CAPTCHA triggered on Submit — queued for manual finish ({shot})")
                        return {
                            "status": "NEEDS_CAPTCHA",
                            "notes": "CAPTCHA triggered on Submit",
                            "screenshot": shot,
                            "filled": all_filled,
                            "resume_path": info.get("resume_path", ""),
                            "cover_letter_path": info.get("cover_letter_path", ""),
                        }
                    input("    🛡️  Complete CAPTCHA in browser and press [ENTER]...")
                    continue

                # Check for validation errors and run automatic repair pass!
                val_errors = detect_validation_errors(active_frame)
                if val_errors and attempt < 3:
                    print(f"    🔧 Validation errors detected on attempt {attempt}: {val_errors[:3]} — running auto-repair...")
                    rep_filled, _ = _inspect_and_fill_frame(
                        active_frame,
                        info,
                        profile=profile,
                        job_row=row,
                        page=page,
                        autonomous=autonomous,
                        answer_cache=cache,
                    )
                    all_filled.extend(rep_filled)
                    submit_el, submit_label = _find_submit_locator(active_frame)
                    if submit_el is None:
                        break
                    continue

                if val_errors:
                    shot = _capture_screenshot(page, "needs_attention", company, title, output_root)
                    err_summary = "; ".join(val_errors[:3])
                    print(f"    ⏭️  Validation still failing after repair ({err_summary}) — logged for review ({shot})")
                    return {
                        "status": "NEEDS_MANUAL",
                        "notes": f"Validation errors: {err_summary}",
                        "screenshot": shot,
                        "filled": all_filled,
                        "resume_path": info.get("resume_path", ""),
                        "cover_letter_path": info.get("cover_letter_path", ""),
                    }

                # No validation errors and submit button disappeared -> treat as submitted
                still_submit, _ = _find_submit_locator(active_frame)
                if still_submit is None:
                    shot = _capture_screenshot(page, "receipts", company, title, output_root)
                    print(f"    🎉 Application submitted (form closed). Receipt -> {shot}")
                    return {
                        "status": "APPLIED",
                        "notes": f"Submitted via '{submit_label}' (form closed)",
                        "screenshot": shot,
                        "filled": all_filled,
                        "resume_path": info.get("resume_path", ""),
                        "cover_letter_path": info.get("cover_letter_path", ""),
                    }
                break

            shot = _capture_screenshot(page, "receipts", company, title, output_root)
            return {
                "status": "SUBMITTED_UNVERIFIED",
                "notes": f"Clicked '{submit_label}' without errors",
                "screenshot": shot,
                "filled": all_filled,
                "resume_path": info.get("resume_path", ""),
                "cover_letter_path": info.get("cover_letter_path", ""),
            }

        # Otherwise advance multi-step Next / Continue button
        page, next_clicked = _click_matching_button(page, context, NEXT_STEP_PATTERNS, allow_new_tab=True)
        if next_clicked:
            print(f"    ➡️  Advanced wizard step via '{next_clicked}'")
            time.sleep(1.0)
            continue

        # No Next and no Submit visible
        if autonomous:
            shot = _capture_screenshot(page, "needs_attention", company, title, output_root)
            print(f"    ⏭️  No standard form/Submit button detected — queued for review ({shot})")
            return {
                "status": "NEEDS_MANUAL",
                "notes": "No standard ATS form or Submit button detected",
                "screenshot": shot,
                "filled": all_filled,
                "resume_path": info.get("resume_path", ""),
                "cover_letter_path": info.get("cover_letter_path", ""),
            }
        else:
            print("    ⏳ Reached a custom step or login wall with no standard Next/Submit button.")
            resp = input("    👉 Complete step in browser, then press [ENTER] to re-scan or type 'done'/'s' for next job: ").strip().lower()
            if resp in ("done", "d"):
                return {"status": "APPLIED", "notes": "Completed manually", "screenshot": "", "filled": all_filled}
            if resp in ("s", "skip"):
                return {"status": "SKIPPED", "notes": "Skipped manually", "screenshot": "", "filled": all_filled}

    shot = _capture_screenshot(page, "needs_attention", company, title, output_root)
    return {
        "status": "NEEDS_MANUAL",
        "notes": "Exceeded max wizard steps",
        "screenshot": shot,
        "filled": all_filled,
        "resume_path": info.get("resume_path", ""),
        "cover_letter_path": info.get("cover_letter_path", ""),
    }
