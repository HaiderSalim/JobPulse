"""
First-party ATS discovery feeds (Greenhouse, Ashby, Lever, Himalayas, Jobicy) and
strict Worldwide / EOR vs. Geo-Restricted ("Fake Remote") job classification.
"""

from concurrent.futures import ThreadPoolExecutor
import re
from datetime import datetime, timedelta, timezone
from typing import Callable, Dict, List, Optional, Tuple

import pandas as pd
import requests
from bs4 import BeautifulSoup

# Verified live Greenhouse boards hiring Worldwide Remote (B2B / EOR) or English-first Japan (Visa Sponsored)
DEFAULT_GREENHOUSE_BOARDS: Dict[str, Dict[str, str]] = {
    "canonical": {"name": "Canonical", "default_scope": "Remote (Worldwide)"},
    "gitlab": {"name": "GitLab", "default_scope": "Remote (Worldwide)"},
    "grafanalabs": {"name": "Grafana Labs", "default_scope": "Remote (Worldwide)"},
    "cloudflare": {"name": "Cloudflare", "default_scope": "Remote / Global"},
    "paypay": {"name": "PayPay", "default_scope": "Tokyo, Japan"},
    "tailscale": {"name": "Tailscale", "default_scope": "Remote / Global"},
    "vercel": {"name": "Vercel", "default_scope": "Remote / Global"},
    "mozilla": {"name": "Mozilla", "default_scope": "Remote / Global"},
    "fastly": {"name": "Fastly", "default_scope": "Remote / Global"},
    "proton": {"name": "Proton", "default_scope": "Remote / Global"},
    "bitwarden": {"name": "Bitwarden", "default_scope": "Remote (Worldwide)"},
    "buildkite": {"name": "Buildkite", "default_scope": "Remote (Worldwide)"},
    "circleci": {"name": "CircleCI", "default_scope": "Remote / Global"},
    "honeycomb": {"name": "Honeycomb", "default_scope": "Remote / Global"},
    "wikimedia": {"name": "Wikimedia Foundation", "default_scope": "Remote (Worldwide)"},
    "cockroachlabs": {"name": "Cockroach Labs", "default_scope": "Remote / Global"},
    "planetscale": {"name": "PlanetScale", "default_scope": "Remote / Global"},
    "octopusdeploy": {"name": "Octopus Deploy", "default_scope": "Remote (Worldwide)"},
    "netlify": {"name": "Netlify", "default_scope": "Remote / Global"},
    "ghost": {"name": "Ghost", "default_scope": "Remote (Worldwide)"},
    "elastic": {"name": "Elastic", "default_scope": "Remote (Worldwide)"},
    "datadog": {"name": "Datadog", "default_scope": "Remote / Global"},
}

# Verified live Ashby public job-board APIs (global remote / dev-tools / cloud orgs)
DEFAULT_ASHBY_BOARDS: Dict[str, Dict[str, str]] = {
    "supabase": {"name": "Supabase", "default_scope": "Remote (Worldwide)"},
    "posthog": {"name": "PostHog", "default_scope": "Remote (Worldwide)"},
    "linear": {"name": "Linear", "default_scope": "Remote (Worldwide)"},
    "render": {"name": "Render", "default_scope": "Remote / Global"},
    "sentry": {"name": "Sentry", "default_scope": "Remote / Global"},
    "temporal": {"name": "Temporal", "default_scope": "Remote / Global"},
    "modal": {"name": "Modal", "default_scope": "Remote / Global"},
    "coder": {"name": "Coder", "default_scope": "Remote (Worldwide)"},
    "railway": {"name": "Railway", "default_scope": "Remote (Worldwide)"},
    "resend": {"name": "Resend", "default_scope": "Remote (Worldwide)"},
    "e2b": {"name": "E2B", "default_scope": "Remote (Worldwide)"},
    "firecrawl": {"name": "Firecrawl", "default_scope": "Remote (Worldwide)"},
    "composio": {"name": "Composio", "default_scope": "Remote / Global"},
    "workos": {"name": "WorkOS", "default_scope": "Remote / Global"},
    "mintlify": {"name": "Mintlify", "default_scope": "Remote / Global"},
    "clerk": {"name": "Clerk", "default_scope": "Remote / Global"},
    "inngest": {"name": "Inngest", "default_scope": "Remote (Worldwide)"},
    "neon": {"name": "Neon", "default_scope": "Remote (Worldwide)"},
}

DEFAULT_LEVER_BOARDS: Dict[str, Dict[str, str]] = {
    "toptal": {"name": "Toptal", "default_scope": "Remote (Worldwide)"},
    "kinsta": {"name": "Kinsta", "default_scope": "Remote (Worldwide)"},
}

TARGET_ENGINEERING_KEYWORDS = (
    "software engineer", "devops", "cloud engineer", "site reliability", "sre",
    "platform engineer", "infrastructure engineer", "backend engineer", "back-end",
    "full stack", "full-stack", "fullstack", "systems engineer", "python engineer",
    "python developer", "typescript", "web developer", "frontend engineer", "front-end",
    "application engineer", "kubernetes", "terraform", "aws engineer", "release engineer",
    "developer experience", "solutions engineer", "support engineer", "cloud architect",
    "software developer", "engineer, infrastructure", "engineer, backend", "engineer, platform",
)

NON_TARGET_TITLE_KEYWORDS = (
    "nurse", "transcription", "adjudicator", "annotation", "annotator", "linguist",
    "translator", "copywriter", "sales", "account executive", "recruiter", "talent",
    "marketing", "designer", "product manager", "project manager", "scrum master",
    "robotics", "perception", "mechanical", "electrical", "hardware", "firmware",
    "embedded", "embedded linux", "ios ", "android ", "swift", "kotlin", "mobile (ios)",
    "analista", "desenvolvedor", "ingeniero", "qa engineer", "quality assurance",
    "evaluation specialist", "prompt engineer", "helpdesk", "desktop support",
    "data scientist", "machine learning researcher", "ai researcher", "field ",
    "director", "vp ", "vice president", "head of ", "chief ", "principal ", "staff ",
    "distinguished", "fellow", "engineering manager", "group manager",
    "finance ", "erp ", "salesforce ", "sap ", "workday ",
)


def is_target_engineering_role(title: str) -> bool:
    """Strict software/cloud/devops/fullstack title filter rejecting non-tech, hardware, and exec/staff noise."""
    t = f" {str(title or '').lower()} "
    if any(bad in t for bad in NON_TARGET_TITLE_KEYWORDS):
        return False
    return any(good in t for good in TARGET_ENGINEERING_KEYWORDS)


# Explicit patterns indicating a "Remote" listing is geo-locked and NOT open worldwide
FAKE_REMOTE_PATTERNS: List[Tuple[str, str]] = [
    (r"\b(us only|u\.s\. only|united states only|usa only|canada only|uk only|brazil only|india only)\b", "Single-Country Restricted"),
    (r"\b(?:remote|home[\s-]*based)\s*[\(\-–—:,]\s*(?:us|usa|u\.s\.|united states|canada|uk|united kingdom|eu|europe|germany|france|spain|portugal|poland|netherlands|ireland|israel|australia|brazil|latam|north america|americas|emea)\b", "Region-Locked Remote"),
    (r"\bmust (reside|be located|live|be based) in (the )?(us|u\.s\.|united states|canada|uk|united kingdom|eu|europe|australia)\b", "US/UK/EU/CA Residency Required"),
    (r"\b(w-2 only|w2 only|no corp-to-corp|no c2c|us work authorization required)\b", "US W-2 / Work Auth Only"),
    (r"\b(us citizen(s)? only|active (secret|top secret|ts/sci) clearance)\b", "US Citizenship / Clearance"),
    (r"\b(eu only|european union only|must have right to work in (the )?(uk|eu|eea|us|united states|canada))\b", "EU/UK/US Work Rights Only"),
    (r"\b(japan residents only|must currently reside in japan)\b", "Japan Residents Only"),
]

TITLE_COUNTRY_LOCK_PATTERN = re.compile(
    r"\((?:[^)]*\b(?:turkey|argentina|mexico|chile|colombia|brazil|peru|poland|romania|ukraine|spain|portugal|germany|france|italy|netherlands|ireland|israel|india|singapore|philippines|nigeria|egypt|kenya|south africa|vietnam|indonesia|uk|united kingdom|us|usa|canada|australia|emea|latam|americas)\b[^)]*)\)",
    re.I,
)

TRUE_WORLDWIDE_EOR_PATTERNS: List[Tuple[str, str]] = [
    (r"\b(work from anywhere|anywhere in the world|remote[\s-]+worldwide|remote[\s-]+global|home[\s-]*based[\s-]*(?:worldwide|global|anywhere)|global remote|100% distributed)\b", "Worldwide Anywhere"),
    (r"\b(deel|remote\.com|oyster|employer of record|\beor\b)\b", "EOR Supported (Deel/Remote/Oyster)"),
    (r"\b(b2b contract(or)?|independent contractor(s)? worldwide|hire globally)\b", "Global B2B Contractor"),
]

JAPAN_SPONSORED_PATTERNS: List[Tuple[str, str]] = [
    (r"\b(visa sponsorship|sponsor a work visa|relocation to (tokyo|japan)|overseas applicants welcome|apply from abroad)\b", "Japan Visa Sponsorship"),
]


def _default_get_json(url: str, timeout: int = 12):
    headers = {
        "User-Agent": "JobPulse-CareerCopilot/2.1 (+https://github.com/HaiderSalim/JobPulse)",
        "Accept": "application/json",
    }
    resp = requests.get(url, headers=headers, timeout=timeout)
    if resp.status_code != 200:
        return None
    return resp.json()


def strip_html_to_text(raw_html: str) -> str:
    if not raw_html:
        return ""
    unescaped = raw_html
    if "&lt;" in raw_html and "<p" not in raw_html:
        import html
        unescaped = html.unescape(raw_html)
    soup = BeautifulSoup(unescaped, "html.parser")
    return re.sub(r"\s+", " ", soup.get_text(separator=" ", strip=True)).strip()


def classify_global_accessibility(
    title: str,
    location: str,
    candidate_location: str,
    description: str,
) -> Dict[str, str]:
    """
    Distinguishes True Worldwide / EOR-ready, APAC-remote, and Visa-Sponsored Japan roles
    from geo-locked 'Fake Remote' roles (e.g., Remote - US Only, Home based - EMEA).
    """
    loc_meta = f"{location} {candidate_location}".lower().strip()
    meta = f"{title} {loc_meta}".lower()
    full_text = f"{meta} {(description or '')[:2500]}".lower()

    # 0. Country-locked title check (e.g. 'Junior Software Engineer (Turkey)' on WeWorkRemotely)
    title_low = (title or "").lower()
    if TITLE_COUNTRY_LOCK_PATTERN.search(title_low) and not any(w in title_low for w in ("worldwide", "global", "anywhere", "pakistan", "apac")):
        return {
            "eligibility": "Restricted",
            "reason": "Country-Locked Title",
            "hiring_track": "restricted",
            "remote_scope": f"Remote (Restricted: {title})",
        }

    # 1. Hard geo-lock check first (contradiction wins over vague 'remote' label)
    has_worldwide_override = any(w in loc_meta for w in ("worldwide", "anywhere", "global"))
    for pattern, reason in FAKE_REMOTE_PATTERNS:
        if re.search(pattern, full_text):
            # Allow multi-region listings that explicitly include Worldwide or APAC alongside EMEA/Americas
            if has_worldwide_override and reason == "Region-Locked Remote":
                continue
            return {
                "eligibility": "Restricted",
                "reason": reason,
                "hiring_track": "restricted",
                "remote_scope": f"Remote (Restricted: {reason})",
            }

    # 2. Japan Relocation / Visa-Sponsored Track
    is_japan = any(k in full_text for k in ("tokyo", "japan", "osaka", "fukuoka"))
    for pattern, signal in JAPAN_SPONSORED_PATTERNS:
        if re.search(pattern, full_text):
            return {
                "eligibility": "Eligible",
                "reason": signal,
                "hiring_track": "japan_sponsored",
                "remote_scope": "Japan (Visa Sponsored)" if is_japan else "Relocation (Visa Sponsored)",
            }

    # 3. True Worldwide / EOR-Supported Track (including Canonical 'Home based - Worldwide')
    for pattern, signal in TRUE_WORLDWIDE_EOR_PATTERNS:
        if re.search(pattern, full_text):
            return {
                "eligibility": "Eligible",
                "reason": signal,
                "hiring_track": "worldwide_eor",
                "remote_scope": "Remote (Worldwide)",
            }

    # 4. Metadata-level country/region restriction check
    us_eu_locks = (
        "united states", "usa", "u.s.", "remote - us", "remote, us", "us remote",
        "canada", "uk", "united kingdom", "germany", "france", "spain", "portugal",
        "netherlands", "ireland", "poland", "israel", "australia", "brazil", "argentina",
        "mexico", "colombia", "americas", "emea", "europe", "north america", "latam",
        "san francisco", "new york", "seattle", "austin", "boston", "london", "berlin", "dublin",
    )
    if any(re.search(rf"\b{re.escape(lock)}\b", loc_meta) for lock in us_eu_locks) and not has_worldwide_override and "apac" not in loc_meta and "asia" not in loc_meta:
        return {
            "eligibility": "Restricted",
            "reason": f"Geo-locked ({location or candidate_location})",
            "hiring_track": "restricted",
            "remote_scope": f"Remote (Restricted: {location or candidate_location})",
        }

    # 5. APAC / Asia Remote (Pakistan is in Asia / APAC)
    is_remote_meta = any(k in loc_meta for k in ("remote", "home based", "home-based", "anywhere", "distributed"))
    if is_remote_meta and any(k in loc_meta for k in ("apac", "asia")):
        return {
            "eligibility": "Eligible",
            "reason": "APAC / Asia Remote",
            "hiring_track": "worldwide_eor",
            "remote_scope": "Remote (APAC / Worldwide)",
        }

    if is_japan:
        return {
            "eligibility": "Eligible",
            "reason": "Japan Tech Role",
            "hiring_track": "japan_sponsored",
            "remote_scope": "On-site / Hybrid (Tokyo, Japan)",
        }

    if "pakistan" in meta or "lahore" in meta:
        return {
            "eligibility": "Eligible",
            "reason": "Local / Pakistan Remote",
            "hiring_track": "worldwide_eor",
            "remote_scope": "Remote (Pakistan)",
        }

    return {
        "eligibility": "Unverified",
        "reason": "Unspecified Geography",
        "hiring_track": "worldwide_eor",
        "remote_scope": "Remote (Worldwide)" if is_remote_meta else f"On-site / Hybrid ({location or 'Unspecified'})",
    }


def _is_within_age(iso_str: Optional[str], max_age_hours: int) -> bool:
    if not iso_str or max_age_hours <= 0:
        return True
    try:
        cleaned = iso_str.replace("Z", "+00:00")
        dt = datetime.fromisoformat(cleaned)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        cutoff = datetime.now(timezone.utc) - timedelta(hours=max_age_hours)
        return dt >= cutoff
    except Exception:
        return True


def scrape_greenhouse_boards(
    boards: Optional[List[str]] = None,
    request_json_fn: Optional[Callable[[str], Optional[dict]]] = None,
    max_age_hours: int = 720,
    role_keywords: Optional[List[str]] = None,
) -> pd.DataFrame:
    """Concurrently polls public Greenhouse board JSON endpoints directly for eligible postings."""
    fetch = request_json_fn or _default_get_json
    board_tokens = boards or list(DEFAULT_GREENHOUSE_BOARDS.keys())

    def _fetch_one(token: str) -> List[dict]:
        meta = DEFAULT_GREENHOUSE_BOARDS.get(token, {"name": token.replace("-", " ").title(), "default_scope": ""})
        api_url = f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true"
        try:
            payload = fetch(api_url)
        except Exception:
            return []
        if not payload or "jobs" not in payload:
            return []

        out: List[dict] = []
        for item in payload.get("jobs", []):
            title = str(item.get("title", "")).strip()
            if not title or not is_target_engineering_role(title):
                continue
            if not _is_within_age(item.get("updated_at"), max_age_hours):
                continue

            loc_name = str((item.get("location") or {}).get("name", "") or meta["default_scope"])
            desc_text = strip_html_to_text(str(item.get("content", "")))
            geo = classify_global_accessibility(title, loc_name, loc_name, desc_text)
            if geo["eligibility"] == "Restricted":
                continue

            job_url = str(item.get("absolute_url", ""))
            out.append(
                {
                    "site": "Greenhouse",
                    "title": title,
                    "company": meta["name"],
                    "location": loc_name,
                    "candidate_required_location": loc_name,
                    "job_type": "Full-Time",
                    "is_remote": "remote" in geo["remote_scope"].lower(),
                    "remote_scope": geo["remote_scope"],
                    "visa_status": "Sponsored" if geo["hiring_track"] == "japan_sponsored" else "Unspecified",
                    "required_jlpt": "Unspecified",
                    "hiring_track": geo["hiring_track"],
                    "eligibility_signal": geo["reason"],
                    "job_url": job_url,
                    "job_url_direct": job_url,
                    "description": desc_text[:4000],
                }
            )
        return out

    rows: List[dict] = []
    if request_json_fn is not None or len(board_tokens) <= 2:
        for tok in board_tokens:
            rows.extend(_fetch_one(tok))
    else:
        with ThreadPoolExecutor(max_workers=12) as ex:
            for chunk in ex.map(_fetch_one, board_tokens):
                rows.extend(chunk)

    return pd.DataFrame(rows)


def scrape_ashby_boards(
    boards: Optional[List[str]] = None,
    request_json_fn: Optional[Callable[[str], Optional[dict]]] = None,
    max_age_hours: int = 720,
) -> pd.DataFrame:
    """Concurrently polls public Ashby job-board JSON endpoints (Supabase, PostHog, Linear, Render, Sentry, etc.)."""
    fetch = request_json_fn or _default_get_json
    board_tokens = boards or list(DEFAULT_ASHBY_BOARDS.keys())

    def _fetch_one(token: str) -> List[dict]:
        meta = DEFAULT_ASHBY_BOARDS.get(token, {"name": token.replace("-", " ").title(), "default_scope": ""})
        api_url = f"https://api.ashbyhq.com/posting-api/job-board/{token}"
        try:
            payload = fetch(api_url)
        except Exception:
            return []
        if not payload or "jobs" not in payload:
            return []

        out: List[dict] = []
        for item in payload.get("jobs", []):
            if item.get("isListed") is False:
                continue
            title = str(item.get("title", "")).strip()
            if not title or not is_target_engineering_role(title):
                continue
            if not _is_within_age(item.get("publishedAt"), max_age_hours):
                continue

            is_rem = bool(item.get("isRemote", False))
            raw_loc = str(item.get("location") or "").strip()
            sec_locs = [str(s.get("location", "")) for s in (item.get("secondaryLocations") or []) if isinstance(s, dict)]
            combined_loc = ", ".join([x for x in [raw_loc] + sec_locs if x]) or meta["default_scope"]
            if is_rem and "remote" not in combined_loc.lower():
                combined_loc = f"Remote ({combined_loc})" if combined_loc else "Remote (Worldwide)"

            desc_text = str(item.get("descriptionPlain") or strip_html_to_text(str(item.get("descriptionHtml", ""))))
            geo = classify_global_accessibility(title, combined_loc, combined_loc, desc_text)
            if geo["eligibility"] == "Restricted":
                continue

            job_url = str(item.get("jobUrl") or "")
            apply_url = str(item.get("applyUrl") or job_url)
            out.append(
                {
                    "site": "Ashby",
                    "title": title,
                    "company": meta["name"],
                    "location": combined_loc,
                    "candidate_required_location": combined_loc,
                    "job_type": str(item.get("employmentType") or "Full-Time"),
                    "is_remote": is_rem or "remote" in geo["remote_scope"].lower(),
                    "remote_scope": geo["remote_scope"],
                    "visa_status": "Sponsored" if geo["hiring_track"] == "japan_sponsored" else "Unspecified",
                    "required_jlpt": "Unspecified",
                    "hiring_track": geo["hiring_track"],
                    "eligibility_signal": geo["reason"],
                    "job_url": job_url,
                    "job_url_direct": apply_url,
                    "description": desc_text[:4000],
                }
            )
        return out

    rows: List[dict] = []
    if request_json_fn is not None or len(board_tokens) <= 2:
        for tok in board_tokens:
            rows.extend(_fetch_one(tok))
    else:
        with ThreadPoolExecutor(max_workers=12) as ex:
            for chunk in ex.map(_fetch_one, board_tokens):
                rows.extend(chunk)

    return pd.DataFrame(rows)


def scrape_lever_boards(
    companies: Optional[List[str]] = None,
    request_json_fn: Optional[Callable[[str], Optional[list]]] = None,
    max_age_hours: int = 720,
) -> pd.DataFrame:
    """Concurrently polls public Lever postings JSON APIs directly."""
    fetch = request_json_fn or _default_get_json
    slugs = companies or list(DEFAULT_LEVER_BOARDS.keys())
    cutoff_ms = (datetime.now(timezone.utc) - timedelta(hours=max_age_hours)).timestamp() * 1000

    def _fetch_one(slug: str) -> List[dict]:
        meta = DEFAULT_LEVER_BOARDS.get(slug, {"name": slug.replace("-", " ").title(), "default_scope": ""})
        api_url = f"https://api.lever.co/v0/postings/{slug}?mode=json"
        try:
            payload = fetch(api_url)
        except Exception:
            return []
        if not isinstance(payload, list):
            return []

        out: List[dict] = []
        for item in payload:
            title = str(item.get("text", "")).strip()
            if not title or not is_target_engineering_role(title):
                continue

            created_at = item.get("createdAt")
            if max_age_hours > 0 and isinstance(created_at, (int, float)) and created_at < cutoff_ms:
                continue

            cats = item.get("categories") or {}
            loc_name = str(cats.get("location") or cats.get("allLocations") or meta["default_scope"])
            desc_plain = str(item.get("descriptionPlain") or strip_html_to_text(str(item.get("description", ""))))
            lists_text = " ".join(
                f"{lst.get('text', '')}: {strip_html_to_text(str(lst.get('content', '')))}"
                for lst in (item.get("lists") or [])
                if isinstance(lst, dict)
            )
            full_desc = f"{desc_plain} {lists_text}".strip()

            geo = classify_global_accessibility(title, loc_name, loc_name, full_desc)
            if geo["eligibility"] == "Restricted":
                continue

            hosted_url = str(item.get("hostedUrl", ""))
            apply_url = str(item.get("applyUrl") or hosted_url)
            out.append(
                {
                    "site": "Lever",
                    "title": title,
                    "company": meta["name"],
                    "location": loc_name,
                    "candidate_required_location": loc_name,
                    "job_type": str(cats.get("commitment") or "Full-Time"),
                    "is_remote": "remote" in geo["remote_scope"].lower() or str(item.get("workplaceType", "")).lower() == "remote",
                    "remote_scope": geo["remote_scope"],
                    "visa_status": "Sponsored" if geo["hiring_track"] == "japan_sponsored" else "Unspecified",
                    "required_jlpt": "Unspecified",
                    "hiring_track": geo["hiring_track"],
                    "eligibility_signal": geo["reason"],
                    "job_url": hosted_url,
                    "job_url_direct": apply_url,
                    "description": full_desc[:4000],
                }
            )
        return out

    rows: List[dict] = []
    if request_json_fn is not None or len(slugs) <= 2:
        for slug in slugs:
            rows.extend(_fetch_one(slug))
    else:
        with ThreadPoolExecutor(max_workers=8) as ex:
            for chunk in ex.map(_fetch_one, slugs):
                rows.extend(chunk)

    return pd.DataFrame(rows)


def scrape_himalayas_api(
    url: str = "https://himalayas.app/jobs/api?limit=50",
    request_json_fn: Optional[Callable[[str], Optional[dict]]] = None,
    pages: int = 3,
) -> pd.DataFrame:
    """Fetches remote roles from Himalayas.app (paginated across multiple pages), keeping Worldwide ('Anywhere') or allowed locations."""
    fetch = request_json_fn or _default_get_json
    urls = [url]
    if request_json_fn is None and "offset=" not in url and pages > 1:
        sep = "&" if "?" in url else "?"
        urls = [f"{url}{sep}offset={i * 50}" for i in range(pages)]

    rows: List[dict] = []
    seen: set = set()
    for page_url in urls:
        try:
            payload = fetch(page_url)
        except Exception:
            continue
        if not payload or "jobs" not in payload:
            continue

        for item in payload.get("jobs", []):
            title = str(item.get("title", "")).strip()
            if not title or not is_target_engineering_role(title):
                continue
            guid = str(item.get("guid") or item.get("applicationLink") or "")
            if guid and guid in seen:
                continue
            seen.add(guid)

            restrictions = item.get("locationRestrictions") or []
            if isinstance(restrictions, list) and len(restrictions) == 0:
                req_loc = "Worldwide"
            else:
                req_loc = ", ".join(str(r) for r in restrictions)

            desc_text = strip_html_to_text(str(item.get("description") or item.get("excerpt") or ""))
            geo = classify_global_accessibility(title, req_loc, req_loc, desc_text)
            if geo["eligibility"] == "Restricted":
                continue

            job_url = str(item.get("applicationLink") or guid)
            rows.append(
                {
                    "site": "Himalayas",
                    "title": title,
                    "company": str(item.get("companyName", "Remote Company")),
                    "location": req_loc,
                    "candidate_required_location": req_loc,
                    "job_type": str(item.get("employmentType") or "Full-Time"),
                    "is_remote": True,
                    "remote_scope": "Remote (Worldwide)" if req_loc == "Worldwide" else geo["remote_scope"],
                    "visa_status": "Unspecified",
                    "required_jlpt": "Unspecified",
                    "hiring_track": geo["hiring_track"],
                    "eligibility_signal": "Himalayas Anywhere" if req_loc == "Worldwide" else geo["reason"],
                    "job_url": guid or job_url,
                    "job_url_direct": job_url,
                    "description": desc_text[:4000],
                }
            )

    return pd.DataFrame(rows)


def scrape_jobicy_api(
    url: str = "https://jobicy.com/api/v2/remote-jobs?count=50&industry=engineering",
    request_json_fn: Optional[Callable[[str], Optional[dict]]] = None,
) -> pd.DataFrame:
    """Fetches Worldwide remote engineering postings from Jobicy public JSON API."""
    fetch = request_json_fn or _default_get_json
    try:
        payload = fetch(url)
    except Exception:
        return pd.DataFrame()

    if not payload or "jobs" not in payload:
        return pd.DataFrame()

    rows: List[dict] = []
    for item in payload.get("jobs", []):
        title = str(item.get("jobTitle", "")).strip()
        if not title or not is_target_engineering_role(title):
            continue
        job_geo = str(item.get("jobGeo", "Anywhere")).strip()
        desc_text = strip_html_to_text(str(item.get("jobDescription") or item.get("jobExcerpt") or ""))
        geo = classify_global_accessibility(title, job_geo, job_geo, desc_text)
        if geo["eligibility"] == "Restricted":
            continue

        job_url = str(item.get("url", ""))
        rows.append(
            {
                "site": "Jobicy",
                "title": title,
                "company": str(item.get("companyName", "Remote Company")),
                "location": job_geo,
                "candidate_required_location": job_geo,
                "job_type": ", ".join(item.get("jobType", [])) if isinstance(item.get("jobType"), list) else str(item.get("jobType", "Full-Time")),
                "is_remote": True,
                "remote_scope": "Remote (Worldwide)" if job_geo.lower() == "anywhere" else geo["remote_scope"],
                "visa_status": "Unspecified",
                "required_jlpt": "Unspecified",
                "hiring_track": geo["hiring_track"],
                "eligibility_signal": "Jobicy Anywhere" if job_geo.lower() == "anywhere" else geo["reason"],
                "job_url": job_url,
                "job_url_direct": job_url,
                "description": desc_text[:4000],
            }
        )

    return pd.DataFrame(rows)
