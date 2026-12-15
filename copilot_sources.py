"""
First-party ATS discovery feeds (Greenhouse, Lever, Himalayas, Jobicy) and
strict Worldwide / EOR vs. Geo-Restricted ("Fake Remote") job classification.
"""

import json
import re
from datetime import datetime, timedelta, timezone
from typing import Callable, Dict, List, Optional, Tuple

import pandas as pd
import requests
from bs4 import BeautifulSoup

# Curated engineering orgs hiring Worldwide Remote (B2B / EOR) or English-first Japan (Visa Sponsored)
DEFAULT_GREENHOUSE_BOARDS: Dict[str, Dict[str, str]] = {
    "gitlab": {"name": "GitLab", "default_scope": "Remote (Worldwide)"},
    "canonical": {"name": "Canonical", "default_scope": "Remote (Worldwide)"},
    "automattic": {"name": "Automattic", "default_scope": "Remote (Worldwide)"},
    "grafanalabs": {"name": "Grafana Labs", "default_scope": "Remote (Worldwide)"},
    "tailscale": {"name": "Tailscale", "default_scope": "Remote (Worldwide)"},
    "wikimedia": {"name": "Wikimedia Foundation", "default_scope": "Remote (Worldwide)"},
    "cloudflare": {"name": "Cloudflare", "default_scope": "Remote / Global"},
    "sentry": {"name": "Sentry", "default_scope": "Remote / Global"},
    "render": {"name": "Render", "default_scope": "Remote (Worldwide)"},
    "wovenbytoyota": {"name": "Woven by Toyota", "default_scope": "Tokyo, Japan"},
    "smartnews": {"name": "SmartNews", "default_scope": "Tokyo, Japan"},
}

TARGET_ENGINEERING_KEYWORDS = (
    "software engineer", "devops", "cloud engineer", "site reliability", "sre",
    "platform engineer", "infrastructure engineer", "backend engineer", "back-end",
    "full stack", "full-stack", "fullstack", "systems engineer", "python engineer",
    "python developer", "typescript", "web developer", "frontend engineer", "front-end",
    "application engineer", "kubernetes", "terraform", "aws engineer", "release engineer",
)

NON_TARGET_TITLE_KEYWORDS = (
    "nurse", "transcription", "adjudicator", "annotation", "annotator", "linguist",
    "translator", "copywriter", "sales", "account executive", "recruiter", "talent",
    "marketing", "designer", "product manager", "project manager", "scrum master",
    "robotics", "perception", "mechanical", "electrical", "hardware", "firmware",
    "embedded", "embedded linux", "ios ", "android ", "swift", "kotlin", "mobile (ios)",
    "analista", "desenvolvedor", "ingeniero", "qa engineer", "quality assurance",
    "evaluation specialist", "prompt engineer", "helpdesk", "desktop support",
    "data scientist", "machine learning researcher", "ai researcher",
)


def is_target_engineering_role(title: str) -> bool:
    """Strict software/cloud/devops/fullstack title filter rejecting non-tech and hardware noise."""
    t = f" {str(title or '').lower()} "
    if any(bad in t for bad in NON_TARGET_TITLE_KEYWORDS):
        return False
    return any(good in t for good in TARGET_ENGINEERING_KEYWORDS)

DEFAULT_LEVER_BOARDS: Dict[str, Dict[str, str]] = {
    "supabase": {"name": "Supabase", "default_scope": "Remote (Worldwide)"},
    "posthog": {"name": "PostHog", "default_scope": "Remote (Worldwide)"},
    "mercari": {"name": "Mercari", "default_scope": "Tokyo, Japan"},
    "paypay": {"name": "PayPay", "default_scope": "Tokyo, Japan"},
}

# Explicit patterns indicating a "Remote" listing is geo-locked and NOT open worldwide
FAKE_REMOTE_PATTERNS: List[Tuple[str, str]] = [
    (r"\b(us only|u\.s\. only|united states only|usa only|canada only|uk only)\b", "US/CA/UK Only"),
    (r"\bremote\s*[\(\-–—]\s*(us|usa|u\.s\.|united states|canada|uk|united kingdom|eu|europe|germany|france|australia|brazil|latam|north america|americas|emea)\b", "Region-Locked Remote"),
    (r"\bmust (reside|be located|live|be based) in (the )?(us|u\.s\.|united states|canada|uk|united kingdom)\b", "US/UK/CA Residency Required"),
    (r"\b(w-2 only|w2 only|no corp-to-corp|no c2c|us work authorization required)\b", "US W-2 / Work Auth Only"),
    (r"\b(us citizen(s)? only|active (secret|top secret|ts/sci) clearance)\b", "US Citizenship / Clearance"),
    (r"\b(eu only|european union only|must have right to work in (the )?(uk|eu|eea))\b", "EU/UK Work Rights Only"),
    (r"\b(japan residents only|must currently reside in japan)\b", "Japan Residents Only"),
]

TRUE_WORLDWIDE_EOR_PATTERNS: List[Tuple[str, str]] = [
    (r"\b(work from anywhere|anywhere in the world|remote[\s-]+worldwide|global remote|100% distributed)\b", "Worldwide Anywhere"),
    (r"\b(deel|remote\.com|oyster|employer of record|\beor\b)\b", "EOR Supported (Deel/Remote/Oyster)"),
    (r"\b(b2b contract(or)?|independent contractor(s)? worldwide|hire globally)\b", "Global B2B Contractor"),
]

JAPAN_SPONSORED_PATTERNS: List[Tuple[str, str]] = [
    (r"\b(visa sponsorship|sponsor a work visa|relocation to (tokyo|japan)|overseas applicants welcome|apply from abroad)\b", "Japan Visa Sponsorship"),
]


def _default_get_json(url: str, timeout: int = 15):
    headers = {
        "User-Agent": "JobPulse-CareerCopilot/2.0 (+https://github.com/HaiderSalim/JobPulse)",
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
    Distinguishes True Worldwide / EOR-ready and Visa-Sponsored Japan roles
    from geo-locked 'Fake Remote' roles (e.g., Remote - US Only).
    """
    meta = f"{title} {location} {candidate_location}".lower()
    full_text = f"{meta} {(description or '')[:2500]}".lower()

    # 1. Hard geo-lock check first (contradiction wins over vague 'remote' label)
    for pattern, reason in FAKE_REMOTE_PATTERNS:
        if re.search(pattern, full_text):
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

    # 3. True Worldwide / EOR-Supported Track
    for pattern, signal in TRUE_WORLDWIDE_EOR_PATTERNS:
        if re.search(pattern, full_text):
            return {
                "eligibility": "Eligible",
                "reason": signal,
                "hiring_track": "worldwide_eor",
                "remote_scope": "Remote (Worldwide)",
            }

    # 4. Metadata-level country restriction check (e.g., location="Remote - US" or "United States")
    us_eu_locks = (
        "united states", "usa", "u.s.", "remote - us", "remote, us", "us remote",
        "canada only", "uk only", "united kingdom", "germany only", "australia only",
    )
    if any(lock in meta for lock in us_eu_locks) and "worldwide" not in meta and "global" not in meta:
        return {
            "eligibility": "Restricted",
            "reason": f"Geo-locked ({location or candidate_location})",
            "hiring_track": "restricted",
            "remote_scope": f"Remote (Restricted: {location or candidate_location})",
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
        "remote_scope": "Remote (Worldwide)" if "remote" in meta else f"On-site / Hybrid ({location or 'Unspecified'})",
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
    max_age_hours: int = 168,
    role_keywords: Optional[List[str]] = None,
) -> pd.DataFrame:
    """Polls public Greenhouse board JSON endpoints directly for fresh postings."""
    fetch = request_json_fn or _default_get_json
    board_tokens = boards or list(DEFAULT_GREENHOUSE_BOARDS.keys())
    kw_filters = [k.lower() for k in (role_keywords or []) if k]
    rows: List[dict] = []

    for token in board_tokens:
        meta = DEFAULT_GREENHOUSE_BOARDS.get(token, {"name": token.replace("-", " ").title(), "default_scope": ""})
        api_url = f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true"
        try:
            payload = fetch(api_url)
        except Exception:
            continue
        if not payload or "jobs" not in payload:
            continue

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
            rows.append(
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

    return pd.DataFrame(rows)


def scrape_lever_boards(
    companies: Optional[List[str]] = None,
    request_json_fn: Optional[Callable[[str], Optional[list]]] = None,
    max_age_hours: int = 168,
) -> pd.DataFrame:
    """Polls public Lever postings JSON APIs directly."""
    fetch = request_json_fn or _default_get_json
    slugs = companies or list(DEFAULT_LEVER_BOARDS.keys())
    rows: List[dict] = []
    cutoff_ms = (datetime.now(timezone.utc) - timedelta(hours=max_age_hours)).timestamp() * 1000

    for slug in slugs:
        meta = DEFAULT_LEVER_BOARDS.get(slug, {"name": slug.replace("-", " ").title(), "default_scope": ""})
        api_url = f"https://api.lever.co/v0/postings/{slug}?mode=json"
        try:
            payload = fetch(api_url)
        except Exception:
            continue
        if not isinstance(payload, list):
            continue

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
            rows.append(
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

    return pd.DataFrame(rows)


def scrape_himalayas_api(
    url: str = "https://himalayas.app/jobs/api?limit=50",
    request_json_fn: Optional[Callable[[str], Optional[dict]]] = None,
) -> pd.DataFrame:
    """Fetches remote roles from Himalayas.app, keeping Worldwide ('Anywhere') or allowed locations."""
    fetch = request_json_fn or _default_get_json
    try:
        payload = fetch(url)
    except Exception:
        return pd.DataFrame()

    if not payload or "jobs" not in payload:
        return pd.DataFrame()

    rows: List[dict] = []
    for item in payload.get("jobs", []):
        title = str(item.get("title", "")).strip()
        if not title or not is_target_engineering_role(title):
            continue
        restrictions = item.get("locationRestrictions") or []
        if isinstance(restrictions, list) and len(restrictions) == 0:
            req_loc = "Worldwide"
        else:
            req_loc = ", ".join(str(r) for r in restrictions)

        desc_text = strip_html_to_text(str(item.get("description") or item.get("excerpt") or ""))
        geo = classify_global_accessibility(title, req_loc, req_loc, desc_text)
        if geo["eligibility"] == "Restricted":
            continue

        job_url = str(item.get("applicationLink") or item.get("guid") or "")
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
                "job_url": str(item.get("guid") or job_url),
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
