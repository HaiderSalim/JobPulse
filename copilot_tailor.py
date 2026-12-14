"""
Hybrid Career Copilot Tailoring Engine:
- 100% free offline deterministic ATS keyword & track alignment (Worldwide B2B/EOR vs. Japan Visa-Sponsored)
- Optional Gemini / OpenAI REST polish when GEMINI_API_KEY or OPENAI_API_KEY is configured
- Self-contained 1-page ATS OOXML (.docx) CV & Cover Letter generator + automatic PDF export (LibreOffice / ONLYOFFICE)
- Safe X-Ray Referral & 3-Sentence Engineer Outreach Kit generator (zero LinkedIn bot-ban risk)
"""

import json
import os
import re
import shutil
import subprocess
import tempfile
import urllib.request
import zipfile
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote_plus
from xml.sax.saxutils import escape

CONTENT_TYPES_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
  <Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>
</Types>"""

ROOT_RELS_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
</Relationships>"""

STYLES_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
  <w:docDefaults>
    <w:rPrDefault>
      <w:rPr>
        <w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:cs="Calibri"/>
        <w:sz w:val="18"/>
        <w:szCs w:val="18"/>
      </w:rPr>
    </w:rPrDefault>
  </w:docDefaults>
  <w:style w:type="paragraph" w:default="1" w:styleId="Normal">
    <w:name w:val="Normal"/>
    <w:qFormat/>
  </w:style>
</w:styles>"""

DOC_OPEN = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<w:document xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
    'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
)


def _run(text: str, sz: int = 17, bold: bool = False, italic: bool = False, color: str = "1E293B", underline: bool = False) -> str:
    rpr = '<w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:cs="Calibri"/>'
    if bold:
        rpr += "<w:b/>"
    if italic:
        rpr += "<w:i/>"
    if underline:
        rpr += '<w:u w:val="single"/>'
    rpr += f'<w:color w:val="{color}"/><w:sz w:val="{sz}"/><w:szCs w:val="{sz}"/>'
    return f'<w:r><w:rPr>{rpr}</w:rPr><w:t xml:space="preserve">{escape(str(text))}</w:t></w:r>'


def _link(rid: str, text: str, sz: int = 16, bold: bool = False, color: str = "0B57D0") -> str:
    rpr = '<w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:cs="Calibri"/>'
    if bold:
        rpr += "<w:b/>"
    rpr += f'<w:u w:val="single"/><w:color w:val="{color}"/><w:sz w:val="{sz}"/><w:szCs w:val="{sz}"/>'
    return f'<w:hyperlink r:id="{rid}" w:history="1"><w:r><w:rPr>{rpr}</w:rPr><w:t xml:space="preserve">{escape(str(text))}</w:t></w:r></w:hyperlink>'


def _para(
    inner: str,
    before: int = 0,
    after: int = 24,
    line: int = 226,
    jc: Optional[str] = None,
    left: int = 0,
    hanging: int = 0,
    keep_next: bool = False,
    bottom_border: bool = False,
    right_tab: Optional[int] = None,
) -> str:
    ppr = ""
    if keep_next:
        ppr += '<w:keepNext w:val="true"/>'
    if bottom_border:
        ppr += '<w:pBdr><w:bottom w:val="single" w:color="1F2937" w:sz="6" w:space="2"/></w:pBdr>'
    if right_tab:
        ppr += f'<w:tabs><w:tab w:val="right" w:pos="{right_tab}"/></w:tabs>'
    ppr += f'<w:spacing w:before="{before}" w:after="{after}" w:line="{line}" w:lineRule="auto"/>'
    if left or hanging:
        ind = f'w:left="{left}"'
        if hanging:
            ind += f' w:hanging="{hanging}"'
        ppr += f"<w:ind {ind}/>"
    if jc:
        ppr += f'<w:jc w:val="{jc}"/>'
    return f"<w:p><w:pPr>{ppr}</w:pPr>{inner}</w:p>"


def _section_heading(title: str) -> str:
    return _para(_run(title, sz=19, bold=True, color="0F172A"), before=72, after=28, line=226, keep_next=True, bottom_border=True)


def _role_row(left_bold: str, left_extra: str, right_italic: str, tab_pos: int = 11080) -> str:
    inner = (
        _run(left_bold, sz=18, bold=True, color="0F172A")
        + left_extra
        + "<w:r><w:tab/></w:r>"
        + _run(right_italic, sz=17, italic=True, color="334155")
    )
    return _para(inner, before=36, after=14, line=224, keep_next=True, right_tab=tab_pos)


def _bullet(text: str, sz: int = 17) -> str:
    inner = _run("•  ", sz=sz, bold=True, color="0F172A") + _run(text, sz=sz, color="1E293B")
    return _para(inner, before=0, after=18, line=222, left=220, hanging=160)


def _skill_line(label: str, items: str, sz: int = 17) -> str:
    inner = _run(f"•  {label}: ", sz=sz, bold=True, color="0F172A") + _run(items, sz=sz, color="1E293B")
    return _para(inner, before=0, after=16, line=220, left=140, hanging=140)


def _write_standalone_docx(out_path: str, document_xml: str, hyperlinks: Dict[str, str]) -> str:
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    rel_lines = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">',
        '  <Relationship Id="rIdStyles" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>',
    ]
    for rid, url in hyperlinks.items():
        if url:
            rel_lines.append(
                f'  <Relationship Id="{rid}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink" Target="{escape(url)}" TargetMode="External"/>'
            )
    rel_lines.append("</Relationships>")
    doc_rels_xml = "\n".join(rel_lines)

    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as zout:
        zout.writestr("[Content_Types].xml", CONTENT_TYPES_XML.encode("utf-8"))
        zout.writestr("_rels/.rels", ROOT_RELS_XML.encode("utf-8"))
        zout.writestr("word/styles.xml", STYLES_XML.encode("utf-8"))
        zout.writestr("word/_rels/document.xml.rels", doc_rels_xml.encode("utf-8"))
        zout.writestr("word/document.xml", document_xml.encode("utf-8"))
    return out_path


def try_convert_docx_to_pdf(docx_path: str) -> Optional[str]:
    """
    Converts a generated .docx to .pdf automatically if LibreOffice or
    ONLYOFFICE DesktopEditors Flatpak (x2t) is installed on the host.
    Returns the PDF path if successful, else None.
    """
    abs_docx = os.path.abspath(docx_path)
    pdf_path = os.path.splitext(abs_docx)[0] + ".pdf"
    out_dir = os.path.dirname(abs_docx)

    # 1. Try LibreOffice headless if installed
    soffice = shutil.which("libreoffice") or shutil.which("soffice")
    if soffice:
        try:
            subprocess.run(
                [soffice, "--headless", "--convert-to", "pdf", "--outdir", out_dir, abs_docx],
                check=True,
                capture_output=True,
                timeout=30,
            )
            if os.path.exists(pdf_path):
                return pdf_path
        except Exception:
            pass

    # 2. Try ONLYOFFICE Flatpak x2t converter on Linux
    flatpak = shutil.which("flatpak")
    all_fonts = os.path.expanduser(
        "~/.var/app/org.onlyoffice.desktopeditors/data/onlyoffice/desktopeditors/data/fonts/AllFonts.js"
    )
    if flatpak and os.path.exists(all_fonts):
        try:
            with tempfile.TemporaryDirectory() as tmpdir:
                xml_cfg = os.path.join(tmpdir, "convert.xml")
                with open(xml_cfg, "w", encoding="utf-8") as f:
                    f.write(
                        '<?xml version="1.0" encoding="utf-8"?>\n'
                        "<TaskQueueDataConvert>\n"
                        f"  <m_sFileFrom>{escape(abs_docx)}</m_sFileFrom>\n"
                        f"  <m_sFileTo>{escape(pdf_path)}</m_sFileTo>\n"
                        "  <m_nFormatTo>513</m_nFormatTo>\n"
                        f"  <m_sAllFontsPath>{escape(all_fonts)}</m_sAllFontsPath>\n"
                        "</TaskQueueDataConvert>\n"
                    )
                subprocess.run(
                    [
                        flatpak,
                        "run",
                        f"--filesystem={out_dir}",
                        f"--filesystem={tmpdir}",
                        "--command=sh",
                        "org.onlyoffice.desktopeditors",
                        "-c",
                        f"/app/bin/opt/onlyoffice/desktopeditors/converter/x2t {xml_cfg}",
                    ],
                    check=True,
                    capture_output=True,
                    timeout=30,
                )
            if os.path.exists(pdf_path):
                return pdf_path
        except Exception:
            pass

    return None


def load_candidate_profile(profile_path: Optional[str] = None, base_dir: Optional[str] = None) -> Dict[str, Any]:
    """Loads candidate_profile.local.json -> custom path -> candidate_profile.example.json."""
    root = base_dir or os.path.dirname(os.path.abspath(__file__))
    candidates = [
        profile_path,
        os.path.join(root, "candidate_profile.local.json"),
        os.path.join(root, "candidate_profile.example.json"),
    ]
    for path in candidates:
        if path and os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
    raise FileNotFoundError("No candidate profile JSON found (expected candidate_profile.local.json or candidate_profile.example.json).")


def analyze_job_alignment(profile: Dict[str, Any], job_row: Dict[str, Any]) -> Dict[str, Any]:
    """
    Deterministically selects headline, hiring track (Japan Visa-Sponsored vs. Worldwide B2B/EOR),
    reorders skill categories & projects by JD keyword overlap, and extracts verified matched keywords.
    Never fabricates skills outside the candidate's verified profile.
    """
    title = str(job_row.get("title", "Software Engineer")).strip()
    company = str(job_row.get("company", "Hiring Team")).strip()
    location = str(job_row.get("location", "")).strip()
    remote_scope = str(job_row.get("remote_scope", "")).strip()
    desc = str(job_row.get("description", "")).strip()
    jd_blob = f"{title} {location} {remote_scope} {desc}".lower()

    # 1. Detect Japan vs Worldwide Remote track
    is_japan = (
        str(job_row.get("hiring_track", "")) == "japan_sponsored"
        or any(k in jd_blob for k in ("tokyo", "japan", "jlpt", "tokyodev", "japan dev"))
    )
    track = "japan_sponsored" if is_japan else "worldwide_eor"

    # 2. Select calibrated headline variant
    identity = profile.get("identity", {})
    devops_hits = sum(1 for k in ("devops", "cloud", "sre", "platform", "infrastructure", "terraform", "kubernetes", "aws", "ci/cd") if k in title.lower())
    fullstack_hits = sum(1 for k in ("full stack", "fullstack", "frontend", "react", "typescript", "product", "web") if k in title.lower())
    if devops_hits > fullstack_hits:
        headline = identity.get("devops_headline") or identity.get("default_headline", "CLOUD & DEVOPS SOFTWARE ENGINEER")
        focus_label = "cloud infrastructure, CI/CD automation, and resilient production operations"
    elif fullstack_hits > devops_hits:
        headline = identity.get("fullstack_headline") or identity.get("default_headline", "FULL-STACK & CLOUD SOFTWARE ENGINEER")
        focus_label = "typed full-stack web engineering, clean REST contracts, and automated cloud delivery"
    else:
        headline = identity.get("default_headline", "CLOUD, DEVOPS & FULL-STACK SOFTWARE ENGINEER")
        focus_label = "cloud-native infrastructure, DevOps automation, and typed full-stack systems"

    # 3. Score and reorder verified skill categories
    scored_skills: List[Tuple[int, int, Dict[str, Any]]] = []
    matched_tags: List[str] = []
    for idx, cat in enumerate(profile.get("skill_categories", [])):
        hits = 0
        for tag in cat.get("tags", []):
            if re.search(r"(?<![a-z0-9])" + re.escape(tag.lower()) + r"(?![a-z0-9])", jd_blob):
                hits += 1
                if tag not in matched_tags:
                    matched_tags.append(tag)
        scored_skills.append((-hits, idx, cat))
    scored_skills.sort(key=lambda t: (t[0], t[1]))
    ordered_skills = [item[2] for item in scored_skills]

    # 4. Score and reorder verified projects so the best-matching flagship leads
    scored_projects: List[Tuple[int, int, Dict[str, Any]]] = []
    for idx, proj in enumerate(profile.get("projects", [])):
        hits = sum(
            1
            for tag in proj.get("tags", [])
            if re.search(r"(?<![a-z0-9])" + re.escape(tag.lower()) + r"(?![a-z0-9])", jd_blob)
        )
        scored_projects.append((-hits, idx, proj))
    scored_projects.sort(key=lambda t: (t[0], t[1]))
    ordered_projects = [item[2] for item in scored_projects]

    pretty_map = {
        "aws": "AWS",
        "sql": "SQL",
        "pl/sql": "PL/SQL",
        "ci/cd": "CI/CD",
        "iac": "IaC",
        "sre": "SRE",
        "api": "REST APIs",
        "e2e": "E2E",
        "devops": "DevOps",
        "typescript": "TypeScript",
        "javascript": "JavaScript",
        "postgresql": "PostgreSQL",
        "postgres": "PostgreSQL",
        "fastapi": "FastAPI",
        "dynamodb": "DynamoDB",
        "mongodb": "MongoDB",
        "github actions": "GitHub Actions",
        "k8s": "Kubernetes",
    }
    top_keywords = [pretty_map.get(t.lower(), t.title()) for t in matched_tags[:6]]
    if not top_keywords:
        top_keywords = ["Python", "TypeScript", "AWS", "Docker", "Terraform", "CI/CD"]

    return {
        "title": title,
        "company": company,
        "track": track,
        "headline": headline,
        "focus_label": focus_label,
        "ordered_skills": ordered_skills,
        "ordered_projects": ordered_projects,
        "top_keywords": top_keywords,
        "lead_project": ordered_projects[0] if ordered_projects else None,
    }


def _maybe_llm_polish_outreach_and_hook(
    profile: Dict[str, Any],
    alignment: Dict[str, Any],
    job_row: Dict[str, Any],
    enable_llm: bool = True,
) -> Optional[Dict[str, str]]:
    """
    Optional hybrid LLM hook using stdlib urllib (zero extra pip packages).
    Activates only when enable_llm=True AND GEMINI_API_KEY or OPENAI_API_KEY is present in env.
    """
    if not enable_llm:
        return None

    gemini_key = os.environ.get("GEMINI_API_KEY", "").strip()
    openai_key = os.environ.get("OPENAI_API_KEY", "").strip()
    if not gemini_key and not openai_key:
        return None

    identity = profile.get("identity", {})
    lead_proj = (alignment.get("lead_project") or {}).get("name", "NimbusOps")
    prompt = (
        "Return strict JSON with keys 'cover_hook' (2 crisp sentences, <=55 words, zero clichés, no em-dashes) "
        "and 'engineer_dm' (3 short sentences, <=65 words, peer-to-peer engineering tone referencing 1 concrete problem "
        f"from the job description and my project '{lead_proj}'). Never invent skills.\n"
        f"Candidate: {identity.get('name')} | Verified matched stack: {', '.join(alignment['top_keywords'])}\n"
        f"Target Role: {alignment['title']} at {alignment['company']}\n"
        f"Hiring Track: {alignment['track']}\n"
        f"Job Description Excerpt: {str(job_row.get('description', ''))[:1400]}"
    )

    try:
        if gemini_key:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={gemini_key}"
            body = {
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {"responseMimeType": "application/json", "temperature": 0.3},
            }
            req = urllib.request.Request(
                url,
                data=json.dumps(body).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=15) as resp:
                raw = json.loads(resp.read().decode("utf-8"))
                txt = raw["candidates"][0]["content"]["parts"][0]["text"]
                parsed = json.loads(txt)
                if "cover_hook" in parsed and "engineer_dm" in parsed:
                    return {"cover_hook": str(parsed["cover_hook"]).strip(), "engineer_dm": str(parsed["engineer_dm"]).strip()}
        elif openai_key:
            url = "https://api.openai.com/v1/chat/completions"
            body = {
                "model": "gpt-4o-mini",
                "response_format": {"type": "json_object"},
                "temperature": 0.3,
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
                parsed = json.loads(raw["choices"][0]["message"]["content"])
                if "cover_hook" in parsed and "engineer_dm" in parsed:
                    return {"cover_hook": str(parsed["cover_hook"]).strip(), "engineer_dm": str(parsed["engineer_dm"]).strip()}
    except Exception:
        return None
    return None


def build_tailored_cv_docx(profile: Dict[str, Any], alignment: Dict[str, Any], out_path: str) -> str:
    identity = profile["identity"]
    pos = profile.get("positioning", {})
    creds = profile.get("credentials_and_community", {})

    links: Dict[str, str] = {
        "rIdEmail": f"mailto:{identity['email']}",
        "rIdPort": identity.get("portfolio_url", ""),
        "rIdGH": identity.get("github_url", ""),
        "rIdLI": identity.get("linkedin_url", ""),
    }
    for idx, proj in enumerate(alignment["ordered_projects"]):
        links[f"rIdProj{idx}"] = proj.get("url", "")

    out = [DOC_OPEN]
    out.append(_para(_run(identity["name"].upper(), sz=34, bold=True, color="0F172A"), before=0, after=10, line=228, jc="center"))
    out.append(_para(_run(alignment["headline"].upper(), sz=19, bold=True, color="1E3A8A"), before=0, after=16, line=222, jc="center"))

    loc_badge = (
        f"{identity['location']} (Japan Relocation & Visa-Ready)"
        if alignment["track"] == "japan_sponsored"
        else f"{identity['location']} (Global Remote · B2B / EOR Ready)"
    )
    line1 = (
        _run(f"{loc_badge}  •  {identity['phone']}  •  ", sz=16, color="334155")
        + _link("rIdEmail", identity["email"], sz=16)
    )
    port_clean = re.sub(r"^https?://", "", identity.get("portfolio_url", "")).rstrip("/")
    gh_clean = re.sub(r"^https?://", "", identity.get("github_url", "")).rstrip("/")
    li_clean = re.sub(r"^https?://(www\.)?", "", identity.get("linkedin_url", "")).rstrip("/")
    line2_parts = []
    if port_clean:
        line2_parts.append(_link("rIdPort", port_clean, sz=16))
    if gh_clean:
        line2_parts.append(_link("rIdGH", gh_clean, sz=16))
    if li_clean:
        line2_parts.append(_link("rIdLI", li_clean, sz=16))
    line2 = _run("  •  ", sz=16, color="334155").join(line2_parts)

    out.append(_para(line1, before=0, after=8, line=212, jc="center"))
    out.append(_para(line2, before=0, after=32, line=212, jc="center"))

    # PROFESSIONAL SUMMARY tailored to role keywords & hiring track
    out.append(_section_heading("PROFESSIONAL SUMMARY"))
    track_sentence = (
        pos.get("japan_relocation_line", "")
        if alignment["track"] == "japan_sponsored"
        else pos.get("worldwide_eor_line", "")
    )
    kw_str = ", ".join(alignment["top_keywords"])
    summary_xml = (
        _run(f"Software Engineer ({pos.get('years_summary', '1.5+ years of experience')}) focused on {alignment['focus_label']}. Strong hands-on alignment in ", sz=17)
        + _run(kw_str, sz=17, bold=True, color="0F172A")
        + _run(f". {track_sentence}", sz=17)
    )
    out.append(_para(summary_xml, before=8, after=22, line=224))

    # TECHNICAL SKILLS (reordered so highest JD overlap leads)
    out.append(_section_heading("TECHNICAL SKILLS"))
    for cat in alignment["ordered_skills"]:
        out.append(_skill_line(cat["label"], cat["items"]))

    # WORK EXPERIENCE
    out.append(_section_heading("WORK EXPERIENCE"))
    for exp in profile.get("experience", []):
        out.append(_role_row(f"{exp['role']} — {exp['company']}", "", exp["dates"]))
        for b in exp.get("bullets", []):
            out.append(_bullet(b))

    # PROJECTS (reordered so strongest JD match leads)
    out.append(_section_heading("SELECTED ENGINEERING & INFRASTRUCTURE PROJECTS"))
    for idx, proj in enumerate(alignment["ordered_projects"][:3]):
        extra = _run("  |  ", sz=17, color="64748B") + _link(f"rIdProj{idx}", "GitHub", sz=17) if proj.get("url") else ""
        out.append(_role_row(proj["name"], extra, proj["stack"]))
        for b in proj.get("bullets", []):
            out.append(_bullet(b))

    # EDUCATION
    out.append(_section_heading("EDUCATION"))
    out.append(_role_row(identity.get("university_name", ""), "", identity.get("graduation_span", "")))
    edu_line = _run(identity.get("degree", ""), sz=17, bold=True, color="1E293B")
    if identity.get("coursework"):
        edu_line += _run(f"  •  Coursework: {identity['coursework']}", sz=17, color="334155")
    out.append(_para(edu_line, before=0, after=16, line=218, left=140))

    # CREDENTIALS & LANGUAGES
    out.append(_section_heading("CERTIFICATIONS, LANGUAGES & COMMUNITY"))
    if creds.get("spoken_languages"):
        out.append(_skill_line("Spoken Languages", creds["spoken_languages"]))
    if creds.get("certifications"):
        out.append(_skill_line("Credentials", creds["certifications"]))
    if creds.get("hackathons"):
        out.append(_skill_line("Hackathons", creds["hackathons"]))

    out.append(
        '<w:sectPr><w:pgSz w:w="12240" w:h="15840" w:orient="portrait"/>'
        '<w:pgMar w:top="400" w:right="580" w:bottom="400" w:left="580" w:header="380" w:footer="380" w:gutter="0"/></w:sectPr>'
        "</w:body></w:document>"
    )
    return _write_standalone_docx(out_path, "".join(out), links)


def build_tailored_cover_letter(
    profile: Dict[str, Any],
    alignment: Dict[str, Any],
    out_docx_path: str,
    custom_hook: Optional[str] = None,
) -> Tuple[str, str]:
    """Writes a 1-page tailored Cover Letter (.docx) and returns (docx_path, plain_text_body)."""
    identity = profile["identity"]
    company = alignment["company"]
    role = alignment["title"]
    kw_list = ", ".join(alignment["top_keywords"][:5])
    lead_proj = alignment.get("lead_project") or {"name": "NimbusOps", "bullets": [""]}
    lead_proj_short = lead_proj["name"].split("—")[0].strip()

    opening = custom_hook or (
        f"I am writing to apply for the {role} role at {company}. "
        f"My background combines daily production operations across Linux and AWS with hands-on systems building in {kw_list}."
    )

    exp_list = profile.get("experience", [])
    lead_company = exp_list[0]["company"] if exp_list else "my current team"
    lead_bullet = lead_proj["bullets"][0].rstrip(".") if lead_proj.get("bullets") else "an automated cloud reference stack"
    if lead_bullet:
        lead_bullet = lead_bullet[0].lower() + lead_bullet[1:]
    p2 = (
        f"In my current remote role at {lead_company}, I work with international enterprise clients managing multi-stage "
        f"Linux CI/CD releases (7 to 8 weekly Integration and Production deployments via Jenkins and Git), troubleshooting "
        f"distributed AWS workloads, and resolving latency bottlenecks through CloudWatch, Splunk Cloud, and SQL/caching optimizations. "
        f"Outside client work, I built {lead_proj_short} ({lead_bullet}) backed by automated CI/CD verification."
    )

    if alignment["track"] == "japan_sponsored":
        p3 = (
            f"Building a long-term engineering career in Japan is a deliberate commitment for me: alongside fluent English "
            f"communication across distributed teams, I am actively studying Japanese (sitting JLPT N5 in December 2026 and "
            f"targeting JLPT N4/N3 in July 2027) and am ready for relocation with Engineer Visa sponsorship."
        )
    else:
        p3 = (
            f"Having worked asynchronously across distributed international teams, I document architectural trade-offs clearly in ADRs "
            f"and pull requests and can onboard seamlessly anywhere in the world as an independent B2B contractor or via Employer of Record "
            f"platforms such as Deel, Remote.com, or Oyster."
        )

    p4 = (
        f"Thank you for considering my application for {company}. I would welcome the opportunity to walk through my production "
        f"workflow and open-source architecture repositories with your engineering team."
    )

    plain_note = f"Dear {company} Engineering Team,\n\n{opening}\n\n{p2}\n\n{p3}\n\n{p4}\n\nSincerely,\n{identity['name']}\n{identity.get('portfolio_url', '')}"

    links = {
        "rIdEmail": f"mailto:{identity['email']}",
        "rIdPort": identity.get("portfolio_url", ""),
        "rIdGH": identity.get("github_url", ""),
        "rIdLI": identity.get("linkedin_url", ""),
    }
    today_str = datetime.now().strftime("%B %d, %Y")
    port_clean = re.sub(r"^https?://", "", identity.get("portfolio_url", "")).rstrip("/")
    gh_clean = re.sub(r"^https?://", "", identity.get("github_url", "")).rstrip("/")
    li_clean = re.sub(r"^https?://(www\.)?", "", identity.get("linkedin_url", "")).rstrip("/")

    out = [DOC_OPEN]
    out.append(_para(_run(identity["name"].upper(), sz=34, bold=True, color="0F172A"), before=0, after=12, line=235, jc="center"))
    out.append(_para(_run(alignment["headline"].upper(), sz=19, bold=True, color="1E3A8A"), before=0, after=20, line=230, jc="center"))
    out.append(
        _para(
            _run(f"{identity['location']}  •  {identity['phone']}  •  ", sz=17, color="334155")
            + _link("rIdEmail", identity["email"], sz=17),
            before=0,
            after=10,
            line=220,
            jc="center",
        )
    )
    out.append(
        _para(
            _link("rIdPort", port_clean, sz=17)
            + _run("  •  ", sz=17, color="334155")
            + _link("rIdLI", li_clean, sz=17)
            + _run("  •  ", sz=17, color="334155")
            + _link("rIdGH", gh_clean, sz=17),
            before=0,
            after=50,
            line=220,
            jc="center",
        )
    )
    out.append(_para(_run("", sz=4), before=0, after=110, line=60, bottom_border=True))
    out.append(_para(_run(today_str, sz=20, color="334155"), before=0, after=100, line=240))
    out.append(_para(_run(f"Engineering Hiring Team — {company}", sz=20, bold=True, color="0F172A"), before=0, after=120, line=240))
    out.append(_para(_run(f"Subject: Application for {role} — {company}", sz=20, bold=True, color="1E3A8A"), before=0, after=130, line=240))
    out.append(_para(_run(f"Dear {company} Engineering Team,", sz=20, bold=True, color="0F172A"), before=0, after=120, line=240))

    for paragraph in (opening, p2, p3, p4):
        out.append(_para(_run(paragraph, sz=20, color="1E293B"), before=0, after=135, line=260))

    out.append(_para(_run("Sincerely,", sz=20, color="1E293B"), before=40, after=130, line=240))
    out.append(_para(_run(identity["name"], sz=22, bold=True, color="0F172A"), before=0, after=16, line=240))
    pretty_role_signoff = alignment["headline"].title().replace("Devops", "DevOps").replace("Full-Stack", "Full-Stack")
    out.append(_para(_run(pretty_role_signoff, sz=18, color="475569"), before=0, after=0, line=240))
    out.append(
        '<w:sectPr><w:pgSz w:w="12240" w:h="15840" w:orient="portrait"/>'
        '<w:pgMar w:top="740" w:right="940" w:bottom="740" w:left="940" w:header="500" w:footer="500" w:gutter="0"/></w:sectPr>'
        "</w:body></w:document>"
    )
    _write_standalone_docx(out_docx_path, "".join(out), links)
    return out_docx_path, plain_note


def build_outreach_and_referral_kit(
    profile: Dict[str, Any],
    alignment: Dict[str, Any],
    job_row: Dict[str, Any],
    out_md_path: str,
    custom_dm: Optional[str] = None,
) -> str:
    """
    Creates a human-in-the-loop Referral, X-Ray Discovery & ATS Screener Kit (.md)
    so the candidate never risks LinkedIn bot bans while cutting outreach research to 60 seconds.
    """
    identity = profile["identity"]
    company = alignment["company"]
    role = alignment["title"]
    uni = identity.get("university_name", "University of Central Punjab")
    lead_proj = alignment.get("lead_project") or {"name": "NimbusOps", "url": identity.get("github_url", "")}
    lead_proj_short = lead_proj["name"].split("—")[0].strip()
    top_kw = ", ".join(alignment["top_keywords"][:4])
    job_url = str(job_row.get("direct_apply_url") or job_row.get("job_url", ""))

    q_alumni = quote_plus(f'site:linkedin.com/in "{company}" "{uni}"')
    q_team = quote_plus(f'site:linkedin.com/in "{company}" ("DevOps" OR "Platform Engineer" OR "Engineering Manager" OR "Backend")')
    q_blog = quote_plus(f'"{company}" ("engineering blog" OR "tech blog" OR "architecture") {alignment["top_keywords"][0]}')

    peer_pitch = custom_dm or (
        f"Hi [Name] — I saw {company} is hiring for {role} ({top_kw}). "
        f"I currently run 7–8 weekly Linux/Jenkins releases and AWS troubleshooting in production, and recently open-sourced "
        f"{lead_proj_short} ({lead_proj.get('url', '')}) covering a very similar stack. "
        f"If you're open to a quick pointer or referral link before I submit, I'd really appreciate it!"
    )

    alumni_pitch = (
        f"Hi [Name] — fellow {uni} Software Engineering grad here! I noticed you're working at {company} and saw the open "
        f"{role} position matching my AWS/Linux/Python background ({identity.get('portfolio_url', '')}). "
        f"Would you be comfortable sharing a referral or 1 tip on what your team values most in applicants?"
    )

    contract_answer = (
        "Yes — I can work globally as an independent B2B contractor or through Employer of Record platforms "
        "(Deel, Remote.com, Oyster) with immediate invoicing readiness and flexible UTC overlap."
        if alignment["track"] == "worldwide_eor"
        else "Yes — I am ready to relocate to Japan upon Engineer Visa sponsorship and am actively studying Japanese "
             "(sitting JLPT N5 in December 2026, targeting JLPT N4/N3 in July 2027)."
    )

    md = f"""# Application & Referral Copilot Packet — {company} ({role})

- **Apply URL:** {job_url}
- **Detected Track:** `{alignment['track']}`
- **Matched Verified Keywords:** `{', '.join(alignment['top_keywords'])}`
- **Lead Proof-of-Work Repo:** [{lead_proj_short}]({lead_proj.get('url', '')})

---

## 1. Zero-Ban X-Ray Contact Discovery (Click in Normal Browser)

1. **Find {uni} Alumni at {company}:**
   https://www.google.com/search?q={q_alumni}
2. **Find Peer Engineers / Hiring Managers at {company}:**
   https://www.google.com/search?q={q_team}
3. **Find {company}'s Engineering Blog Posts on `{alignment['top_keywords'][0]}` (Reel #1 Hook):**
   https://www.google.com/search?q={q_blog}

---

## 2. Ready-to-Send 3-Sentence Outreach Messages *(Review & Personalize `[Name]`)*

### Option A — Peer Engineer / Hiring Manager Pitch
```text
{peer_pitch}
```

### Option B — University Alumnus Referral Pitch
```text
{alumni_pitch}
```

---

## 3. Pre-Drafted ATS Screening Answers

- **Why {company} / Cover Note:**
  `I operate multi-stage Linux CI/CD pipelines (7-8 weekly Integration and Production deployments) and AWS services in production, and built {lead_proj_short} ({lead_proj.get('url', '')}) using {top_kw}. I value clean written documentation, ADRs, and observable systems.`
- **Global Employment / Visa / Relocation Eligibility:**
  `{contract_answer}`
- **Portfolio & GitHub:**
  `Portfolio: {identity.get('portfolio_url', '')} | GitHub: {identity.get('github_url', '')} | LinkedIn: {identity.get('linkedin_url', '')}`
"""
    os.makedirs(os.path.dirname(os.path.abspath(out_md_path)), exist_ok=True)
    with open(out_md_path, "w", encoding="utf-8") as f:
        f.write(md)
    return out_md_path


def _slugify(text: str, max_len: int = 36) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "_", str(text)).strip("_")
    return (cleaned[:max_len].rstrip("_")) or "Job"


def generate_application_packets(
    jobs_df,
    profile: Dict[str, Any],
    output_root: str = "applications",
    top_n: int = 10,
    enable_pdf: bool = True,
    enable_llm: bool = True,
):
    """
    Generates per-job folders under applications/<YYYY-MM-DD>/<Company>_<Role>/ containing:
    - Tailored 1-page CV (.docx + optional .pdf)
    - Tailored 1-page Cover Letter (.docx + optional .pdf)
    - Zero-Ban Referral & Outreach Kit (.md)
    Attaches 'tailored_cv_path', 'tailored_cover_letter_path', 'tailored_cover_note', and 'outreach_kit_path'
    columns back onto a copy of jobs_df for Playwright 1-click staging.
    """
    df = jobs_df.copy()
    for col in ("tailored_cv_path", "tailored_cover_letter_path", "tailored_cover_note", "outreach_kit_path", "hiring_track"):
        if col not in df.columns:
            df[col] = ""

    if df.empty:
        return df

    date_batch = datetime.now().strftime("%Y-%m-%d")
    cand_slug = _slugify(profile.get("identity", {}).get("name", "Candidate"), 24)

    for idx in list(df.index)[:top_n]:
        row = df.loc[idx].to_dict()
        alignment = analyze_job_alignment(profile, row)
        llm_polish = _maybe_llm_polish_outreach_and_hook(profile, alignment, row, enable_llm=enable_llm)

        folder_name = f"{_slugify(alignment['company'], 24)}_{_slugify(alignment['title'], 32)}"
        packet_dir = os.path.abspath(os.path.join(output_root, date_batch, folder_name))
        os.makedirs(packet_dir, exist_ok=True)

        cv_docx = os.path.join(packet_dir, f"{cand_slug}_{_slugify(alignment['company'], 18)}_CV.docx")
        cl_docx = os.path.join(packet_dir, f"{cand_slug}_{_slugify(alignment['company'], 18)}_Cover_Letter.docx")
        kit_md = os.path.join(packet_dir, "Outreach_and_Referral_Kit.md")

        build_tailored_cv_docx(profile, alignment, cv_docx)
        _, plain_note = build_tailored_cover_letter(
            profile,
            alignment,
            cl_docx,
            custom_hook=(llm_polish or {}).get("cover_hook"),
        )
        build_outreach_and_referral_kit(
            profile,
            alignment,
            row,
            kit_md,
            custom_dm=(llm_polish or {}).get("engineer_dm"),
        )

        cv_final = try_convert_docx_to_pdf(cv_docx) if enable_pdf else None
        cl_final = try_convert_docx_to_pdf(cl_docx) if enable_pdf else None

        df.at[idx, "tailored_cv_path"] = cv_final or cv_docx
        df.at[idx, "tailored_cover_letter_path"] = cl_final or cl_docx
        df.at[idx, "tailored_cover_note"] = plain_note
        df.at[idx, "outreach_kit_path"] = kit_md
        df.at[idx, "hiring_track"] = alignment["track"]

    return df
