"""
Resilient Human-in-the-Loop Playwright ATS Form Stager for JobPulse.

Fixes common automation failures on real-world job boards & ATS platforms:
1. Follows aggregator redirect buttons (TokyoDev 'APPLY FOR THIS POSITION',
   Japan Dev 'APPLY NOW' / 'Continue to ...', 'Apply on company site') across
   both same-tab navigation AND newly opened popup tabs.
2. Detects embedded ATS iframes (Greenhouse grnhse_iframe, Lever, Ashby, Workable).
3. Scans visible DOM inputs/textareas/selects/radios by their actual human labels
   and maps 30+ standard & custom fields (source, visa, JLPT, EOR, current company,
   university, cover note respecting textarea maxlength, tailored CV + CL uploads).
4. Never silently stalls on unknown required fields: optionally drafts grounded
   answers via Gemini/OpenAI if an API key is set, or prompts interactively for
   only the remaining custom fields before advancing multi-step forms & highlighting Submit.
"""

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


def match_field_value(
    label: str,
    field_type: str,
    info: Dict[str, Any],
    profile: Optional[Dict[str, Any]] = None,
    job_row: Optional[Dict[str, Any]] = None,
    max_length: Optional[int] = None,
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

    # 1. Textarea / open-ended message / cover letter fields
    if field_type == "textarea" or any(
        k in lbl
        for k in (
            "message to ",
            "cover letter",
            "cover note",
            "why are you interested",
            "why do you want to work",
            "additional information",
            "tell us about yourself",
            "summary",
        )
    ):
        note = info.get("cover_letter_note") or ""
        if not note:
            company = row.get("company", "your team")
            note = (
                f"Hi {company} team, I am a Cloud, DevOps, and Full-Stack Software Engineer experienced with "
                f"AWS, Terraform, Kubernetes, Docker, Linux CI/CD (7-8 weekly Production and Integration Jenkins releases), "
                f"Python, and TypeScript. Portfolio: {info.get('portfolio') or identity.get('portfolio_url', '')}"
            )
        if max_length and max_length > 20 and len(note) > max_length:
            note = note[: max_length - 3].rstrip() + "..."
        return note

    # 2. Core identity & contact
    if any(k in lbl for k in ("first name", "given name")):
        return first_name
    if any(k in lbl for k in ("last name", "family name", "surname")):
        return last_name
    if any(k in lbl for k in ("full name", "your name")) or lbl in ("name", "name *"):
        return full_name
    if "email" in lbl or field_type == "email":
        return info.get("email") or identity.get("email", "")
    if any(k in lbl for k in ("phone", "mobile", "telephone")) or field_type == "tel":
        return info.get("phone") or identity.get("phone", "")

    # 3. Links (LinkedIn, GitHub, Portfolio/Website)
    if "linkedin" in lbl:
        return info.get("linkedin") or identity.get("linkedin_url", "")
    if "github" in lbl:
        return info.get("github") or identity.get("github_url", "")
    if any(k in lbl for k in ("portfolio", "website", "personal site", "blog", "other url")):
        return info.get("portfolio") or identity.get("portfolio_url", "")

    # 4. Geography & residency
    if any(k in lbl for k in ("country of residence", "current country", "country")):
        return "Pakistan"
    if any(k in lbl for k in ("city", "current city")):
        return info.get("city") or "Lahore"
    if any(k in lbl for k in ("location", "address", "where are you based")):
        return info.get("location") or identity.get("location") or "Lahore, Pakistan"

    # 5. Current role, company, experience & education
    if any(k in lbl for k in ("current company", "current employer", "company name", "organization")):
        return current_exp.get("company", "New Elevation")
    if any(k in lbl for k in ("current title", "current role", "job title", "headline")):
        return current_exp.get("role", "Software / Support Consultant")
    if any(k in lbl for k in ("years of experience", "how many years", "total experience")):
        return str(info.get("years_of_experience", "1.5"))
    if any(k in lbl for k in ("university", "school", "college", "institution")):
        return identity.get("university_name", "University of Central Punjab")
    if any(k in lbl for k in ("degree", "major", "field of study")):
        return "BS Software Engineering"
    if "gpa" in lbl or "cgpa" in lbl:
        return "3.50"
    if any(k in lbl for k in ("graduation year", "year of graduation")):
        return "2026"

    # 6. Attribution / Source (e.g. "Please mention Japan Dev on the application")
    if any(k in lbl for k in ("how did you hear", "where did you hear", "where did you find", "referred by", "source")):
        site_name = str(row.get("site") or "").strip()
        if site_name.lower() in ("japandev", "japan dev"):
            return "Japan Dev"
        if site_name.lower() in ("tokyodev", "tokyo dev"):
            return "TokyoDev"
        return site_name or "Company Careers Page"

    # 7. Languages (Japanese / JLPT & English)
    if any(k in lbl for k in ("japanese", "jlpt")):
        return "Basic / JLPT N5 (studying toward N4/N3)"
    if "english" in lbl:
        return "Fluent / Business"

    # 8. Visa, Relocation, Remote/EOR & Notice Period
    if any(k in lbl for k in ("visa sponsorship", "require sponsorship", "need sponsorship", "sponsor")):
        return "Yes"
    if any(k in lbl for k in ("relocate", "relocation")):
        return "Yes"
    if any(k in lbl for k in ("notice period", "when can you start", "earliest start", "availability")):
        return "2 weeks (flexible)"
    if any(k in lbl for k in ("contractor", "b2b", "employer of record", "eor", "work remotely")):
        return "Yes — available as B2B contractor or via Deel / Remote.com EOR"

    return None


def _select_best_dropdown_option(options: List[str], desired: str) -> Optional[str]:
    """Finds the best matching <option> label for a desired string."""
    if not options or not desired:
        return None
    d_low = desired.lower()
    # Exact or substring match
    for opt in options:
        o_low = opt.strip().lower()
        if not o_low or o_low in ("select", "select...", "choose...", "--", "please select"):
            continue
        if o_low == d_low or d_low in o_low or o_low in d_low:
            return opt
    # Semantic synonyms for common dropdowns
    synonyms = {
        "fluent": ["fluent", "business", "professional", "full professional", "advanced", "c1", "c2", "native"],
        "basic": ["basic", "beginner", "elementary", "n5", "none", "conversational"],
        "yes": ["yes", "true", "i do", "willing"],
        "pakistan": ["pakistan", "pk"],
        "2 weeks": ["immediately", "2 weeks", "within 1 month", "1 month", "less than 1 month"],
    }
    for key, syns in synonyms.items():
        if key in d_low:
            for opt in options:
                o_low = opt.strip().lower()
                if any(s in o_low for s in syns):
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
        {"key": f["key"], "label": f["label"], "type": f["type"], "options": f.get("options", [])[:15]}
        for f in unknown_fields
    ]
    prompt = (
        "Answer these custom job-application form fields truthfully using ONLY the candidate profile JSON below. "
        "Return strict JSON mapping each field 'key' to a concise string answer (if 'options' is non-empty, pick one exact option). "
        "If a field asks for private/unverified info like salary expectations not in the profile, omit its key.\n"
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
    regex_sources = [p for p in patterns]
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
                    for pat in regex_sources:
                        if re.search(pat, txt_norm):
                            el.scroll_into_view_if_needed(timeout=1500)
                            pages_before = len(context.pages)
                            el.click(timeout=4000)
                            time.sleep(1.5)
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
    """Locates the final Submit button inside the active frame using broad semantic & DOM heuristics."""
    candidates = frame.locator("button[type='submit'], input[type='submit'], button, [role='button']")
    count = min(candidates.count(), 100)
    for i in range(count):
        el = candidates.nth(i)
        try:
            if not el.is_visible():
                continue
            txt = (el.inner_text(timeout=300) or el.get_attribute("value") or el.get_attribute("aria-label") or "").strip()
            txt_norm = re.sub(r"\s+", " ", txt).lower()
            for pat in SUBMIT_BUTTON_PATTERNS:
                if re.search(pat, txt_norm):
                    return el, txt or "Submit"
        except Exception:
            continue
    return None, None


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
        # Mark the tightest section container matching section_pattern (e.g. 'cover letter' or 'resume')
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
                    with page.expect_file_chooser(timeout=4000) as fc_info:
                        attach_btn.click(timeout=3000)
                    fc_info.value.set_files(file_path)
                    time.sleep(0.8)
                    return "Attach (FileChooser)"
                except Exception:
                    # Sometimes clicking Attach reveals a hidden input[type='file'] inside the container
                    inner_file = container.locator("input[type='file']").first
                    if inner_file.count() > 0:
                        try:
                            inner_file.set_input_files(file_path)
                            time.sleep(0.6)
                            return "Attach (Hidden Input)"
                        except Exception:
                            pass

        # 2. Fallback: click 'Enter manually' and fill the revealed textarea
        if fallback_text:
            manual_btn = container.locator("button:has-text('Enter manually'), [role='button']:has-text('Enter manually')").first
            if manual_btn.count() > 0 and manual_btn.is_visible():
                manual_btn.scroll_into_view_if_needed(timeout=1500)
                manual_btn.click(timeout=3000)
                time.sleep(0.5)
                ta = container.locator("textarea").first
                if ta.count() == 0:
                    ta = frame.locator("textarea[id*='cover' i], textarea[name*='cover' i]").first
                if ta.count() > 0 and ta.is_visible():
                    ta.fill(fallback_text)
                    return "Enter manually (Textarea)"
    except Exception:
        return None
    return None


def _inspect_and_fill_frame(
    frame,
    info: Dict[str, Any],
    profile: Optional[Dict[str, Any]],
    job_row: Optional[Dict[str, Any]],
    page=None,
) -> Tuple[List[str], List[Dict[str, Any]]]:
    """
    Scans every visible input/textarea/select in `frame`, fills recognized fields,
    uploads tailored CV & Cover Letter files, and returns (filled_labels, unknown_required_fields).
    """
    filled: List[str] = []
    unknown_required: List[Dict[str, Any]] = []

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

    # 1b. Greenhouse / React ATS button-group uploads ('Attach' / 'Enter manually') when file inputs aren't directly attached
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

    # 2. Extract all visible text/email/tel/number/url/textarea/select elements with resolved human labels
    try:
        fields_meta = frame.evaluate(
            """() => {
                const els = Array.from(document.querySelectorAll("input, textarea, select"));
                const out = [];
                els.forEach((el, idx) => {
                    const type = (el.tagName === "TEXTAREA") ? "textarea" : (el.tagName === "SELECT" ? "select" : (el.type || "text").toLowerCase());
                    if (["hidden", "file", "submit", "button", "reset", "image"].includes(type)) return;
                    const rect = el.getBoundingClientRect();
                    if (rect.width === 0 || rect.height === 0) return;
                    if (el.disabled || el.readOnly) return;

                    let label = "";
                    if (el.id) {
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
                        const grp = el.closest("div, fieldset, li");
                        if (grp) {
                            const heading = grp.querySelector("label, legend, p, span, h3, h4");
                            if (heading) label = heading.innerText;
                        }
                    }
                    if (!label) label = el.name || el.id || "";

                    const options = (type === "select")
                        ? Array.from(el.options).map(o => o.text.trim())
                        : [];

                    const isRequired = Boolean(
                        el.required ||
                        el.getAttribute("aria-required") === "true" ||
                        (label && label.includes("*"))
                    );

                    const currentVal = (type === "checkbox" || type === "radio") ? (el.checked ? "checked" : "") : (el.value || "");
                    el.setAttribute("data-jp-idx", String(idx));
                    out.push({
                        key: String(idx),
                        type,
                        label: (label || "").trim().slice(0, 140),
                        value: currentVal,
                        required: isRequired,
                        maxLength: el.maxLength > 0 ? el.maxLength : null,
                        options,
                    });
                });
                return out;
            }"""
        )
    except Exception:
        fields_meta = []

    for f in fields_meta:
        key = f["key"]
        ftype = f["type"]
        label = f["label"]
        cur_val = str(f.get("value") or "").strip()

        # Auto-check consent / privacy checkboxes
        if ftype == "checkbox":
            if not cur_val and any(w in label.lower() for w in ("agree", "consent", "privacy", "terms", "certify", "allow companies")):
                try:
                    frame.locator(f"[data-jp-idx='{key}']").first.click(force=True)
                    filled.append(f"Checkbox: {label[:35]}")
                except Exception:
                    pass
            continue

        if ftype == "radio":
            continue

        # Skip fields already pre-filled (e.g., Japan Dev profile fields)
        if cur_val:
            continue

        mapped = match_field_value(label, ftype, info, profile=profile, job_row=job_row, max_length=f.get("maxLength"))
        loc = frame.locator(f"[data-jp-idx='{key}']").first

        if mapped is not None:
            try:
                if ftype == "select":
                    best_opt = _select_best_dropdown_option(f.get("options", []), mapped)
                    if best_opt:
                        loc.select_option(label=best_opt)
                        filled.append(f"{label[:30]}={best_opt}")
                else:
                    loc.scroll_into_view_if_needed(timeout=1000)
                    loc.fill(str(mapped))
                    filled.append(label[:35] or ftype)
            except Exception:
                pass
        elif f.get("required"):
            unknown_required.append(f)

    # 3. Optional LLM auto-fill for unknown required fields (when API key is set)
    if unknown_required:
        ai_answers = _maybe_llm_answer_unknown_fields(unknown_required, profile, job_row)
        still_unknown = []
        for f in unknown_required:
            ans = ai_answers.get(f["key"])
            if ans:
                try:
                    loc = frame.locator(f"[data-jp-idx='{f['key']}']").first
                    if f["type"] == "select":
                        best_opt = _select_best_dropdown_option(f.get("options", []), str(ans))
                        if best_opt:
                            loc.select_option(label=best_opt)
                            filled.append(f"[AI] {f['label'][:28]}")
                            continue
                    else:
                        loc.fill(str(ans))
                        filled.append(f"[AI] {f['label'][:28]}")
                        continue
                except Exception:
                    pass
            still_unknown.append(f)
        unknown_required = still_unknown

    return filled, unknown_required


def stage_external_ats_application(
    page,
    context,
    info: Dict[str, Any],
    profile: Optional[Dict[str, Any]] = None,
    job_row: Optional[Dict[str, Any]] = None,
    pause_before_submit: bool = True,
) -> bool:
    """
    End-to-end resilient stager:
    - Clicks through TokyoDev / Japan Dev / Company landing buttons (following new tabs!)
    - Detects embedded ATS iframes (Greenhouse/Lever/Ashby/Workable)
    - Fills all recognized fields + uploads tailored CV & Cover Letter across multi-step wizards
    - Prompts cleanly for any unknown custom required field instead of silently stopping
    - Highlights the final Submit button and pauses for human confirmation
    """
    print("    🔍 Analyzing landing page & ATS structure...")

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
        else:
            break

    # Ensure tailored Cover Letter & CV always exist (generate on the spot if missing!)
    info = ensure_on_the_spot_documents(info, profile=profile, job_row=job_row, page=page)

    # Pass 2: Multi-step form loop (up to 6 wizard steps)
    for step_idx in range(1, 7):
        active_frame = find_best_application_frame(page)
        filled, unknown_req = _inspect_and_fill_frame(active_frame, info, profile=profile, job_row=job_row, page=page)
        if filled:
            print(f"    ✓ Step {step_idx} auto-filled ({len(filled)} fields): {', '.join(filled[:8])}")

        # Interactive recovery for any remaining custom required fields (never silently stalls!)
        if unknown_req:
            print(f"    ⚠️ Step {step_idx} has {len(unknown_req)} custom required field(s) outside standard profile:")
            for idx, uf in enumerate(unknown_req, 1):
                opts = f" [options: {', '.join(uf['options'][:6])}]" if uf.get("options") else ""
                print(f"       [{idx}] {uf['label']} ({uf['type']}){opts}")
                val = input(f"       ✏️  Enter value for [{idx}] (or press ENTER if you filled it in browser, 's' to skip job): ").strip()
                if val.lower() == "s":
                    print("    ⏭️  Skipped job by user.")
                    return False
                if val:
                    try:
                        loc = active_frame.locator(f"[data-jp-idx='{uf['key']}']").first
                        if uf["type"] == "select":
                            opt = _select_best_dropdown_option(uf.get("options", []), val) or val
                            loc.select_option(label=opt)
                        else:
                            loc.fill(val)
                        print(f"       ✓ Filled '{uf['label'][:35]}'")
                    except Exception as e:
                        print(f"       ⚠️ Could not auto-write field ({e}); please enter in browser.")

        # Check for final Submit button first
        submit_el, submit_label = _find_submit_locator(active_frame)
        if submit_el is not None:
            try:
                submit_el.scroll_into_view_if_needed(timeout=1500)
                submit_el.evaluate("e => { e.style.outline = '3px solid #22c55e'; e.style.outlineOffset = '2px'; }")
            except Exception:
                pass

            if pause_before_submit:
                print(f"    ✅ Application ready! Highlighted final button: '{submit_label}'.")
                resp = input("    👉 Review in browser. Press [ENTER] to click Submit, 'm' if you clicked manually, or 's' to skip: ").strip().lower()
                if resp == "s":
                    return False
                if resp == "m":
                    return True
            try:
                submit_el.click(timeout=5000)
                print(f"    🎉 Clicked '{submit_label}'!")
                time.sleep(2)
            except Exception:
                try:
                    submit_el.evaluate("e => e.click()")
                    print(f"    🎉 Triggered '{submit_label}'!")
                    time.sleep(2)
                except Exception as e:
                    print(f"    ⚠️ Click blocked ({e}) — please click '{submit_label}' in the browser and press ENTER.")
                    input("    👉 Press [ENTER] when submitted...")
            return True

        # Otherwise advance multi-step Next / Continue button
        page, next_clicked = _click_matching_button(page, context, NEXT_STEP_PATTERNS, allow_new_tab=True)
        if next_clicked:
            print(f"    ➡️  Advanced wizard step via '{next_clicked}'")
            time.sleep(1.2)
            continue

        # No Next and no Submit visible — wait cleanly for manual assistance instead of crashing
        print("    ⏳ Reached a custom step or login wall with no standard Next/Submit button.")
        resp = input("    👉 Complete step in browser, then press [ENTER] to re-scan or type 'done' to move to next job: ").strip().lower()
        if resp in ("done", "d", "s", "skip"):
            return resp in ("done", "d")

    return True
