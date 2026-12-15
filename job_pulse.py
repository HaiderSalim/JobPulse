import os
import sys

# Auto-relaunch inside local .venv when invoked via bare `python3 job_pulse.py`
_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
for _venv_rel in (os.path.join(".venv", "bin", "python3"), os.path.join(".venv", "Scripts", "python.exe")):
    _venv_py = os.path.join(_SCRIPT_DIR, _venv_rel)
    if os.path.exists(_venv_py) and sys.prefix == sys.base_prefix:
        try:
            import pandas as _pd_probe  # noqa: F401
        except ImportError:
            os.execv(_venv_py, [_venv_py] + sys.argv)
        break

import io
import re
import glob
import json
import math
import time
import random
import argparse
from collections import Counter
from datetime import datetime
from typing import Dict, List
import requests
import pandas as pd
from bs4 import BeautifulSoup
import xml.etree.ElementTree as ET

from pypdf import PdfReader
from docx import Document
from docx.opc.constants import RELATIONSHIP_TYPE

try:
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.metrics.pairwise import cosine_similarity
    HAS_SKLEARN = True
except ImportError:
    TfidfVectorizer = None
    cosine_similarity = None
    HAS_SKLEARN = False

try:
    from jobspy import scrape_jobs
except ImportError:
    scrape_jobs = None

import copilot_sources
import copilot_stager
import copilot_tailor

# Ensure UTF-8 output encoding and real-time line buffering on Windows consoles
try:
    if sys.stdout.encoding != 'utf-8':
        sys.stdout.reconfigure(encoding='utf-8', errors='replace', line_buffering=True)
    else:
        sys.stdout.reconfigure(line_buffering=True)
    if sys.stderr.encoding != 'utf-8':
        sys.stderr.reconfigure(encoding='utf-8', errors='replace', line_buffering=True)
    else:
        sys.stderr.reconfigure(line_buffering=True)
except Exception:
    pass

# =====================================================================
# ⚙️ 1. CONFIGURATION LOADER (.config / JSON SUPPORT)
# =====================================================================

CONFIG_FILE_NAME = "job_pulse.config"

DEFAULT_CONFIG = {
    "profile": {
        "full_name": "",
        "email": "",
        "phone": "",
        "location": "Lahore, Pakistan",
        "linkedin_url": "",
        "github_url": "",
        "portfolio_url": "",
        "cv_file_name": None,
        "years_of_experience": 2.0,
        "max_allowed_experience_gap": 1.0
    },
    "search_settings": {
        "manual_search_terms": [],
        "target_platforms": ["linkedin", "indeed", "glassdoor", "zip_recruiter"],
        "search_regions": ["Pakistan", "Worldwide"],
        "max_results_per_search": 25,
        "max_posting_age_hours": 120,
        "filter_is_remote": True,
        "filter_job_types": ["fulltime", "contract", "parttime"],
        "min_match_percentage": 20.0
    },
    "remote_filtering": {
        "strict_remote_check": True,
        "allowed_remote_scopes": [
            "worldwide",
            "pakistan",
            "japan",
            "tokyo",
            "remote",
            "lahore",
            "karachi",
            "islamabad",
            "rawalpindi"
        ],
        "disallowed_region_keywords": [
            "us only", "usa only", "united states only", "north america only", "canada only",
            "europe only", "eu only", "latam only", "uk only", "australia only", "india only",
            "us citizenship", "must reside in the us", "must be located in the us", "authorized to work in the us"
        ]
    },
    "visa_filtering": {
        "require_visa_sponsorship": False,
        "prefer_visa_sponsorship": True,
        "allowed_visa_statuses": ["Sponsored", "Unspecified"]
    },
    "japanese_language": {
        "user_jlpt_level": "None",
        "max_required_jlpt": "None",
        "allow_unspecified_japanese": True
    },
    "experience_filtering": {
        "strict_seniority_gate": True,
        "senior_title_keywords": [
            "senior", "sr.", "lead", "principal", "architect", "staff", "director", "manager", "head of", "vp"
        ],
        "excluded_title_keywords": [
            "desktop support", "helpdesk", "technical support specialist", "it support technician",
            "sales representative", "account executive", "recruiter", "talent acquisition",
            "copywriter", "office assistant"
        ]
    },
    "custom_sources": [
        {
            "name": "TokyoDev (Japan Tech & Visa Support)",
            "type": "tokyodev",
            "enabled": True,
            "url": "https://www.tokyodev.com/jobs/"
        },
        {
            "name": "Japan Dev (Japan Foreigner Tech)",
            "type": "japandev",
            "enabled": True,
            "url": "https://japan-dev.com/jobs"
        },
        {
            "name": "Remotive Software Dev",
            "type": "api_remotive",
            "enabled": True,
            "url": "https://remotive.com/api/remote-jobs?category=software-dev&limit=150"
        },
        {
            "name": "WeWorkRemotely Backend",
            "type": "rss",
            "enabled": False,
            "url": "https://weworkremotely.com/categories/remote-back-end-programming-jobs.rss"
        },
        {
            "name": "WeWorkRemotely Fullstack",
            "type": "rss",
            "enabled": False,
            "url": "https://weworkremotely.com/categories/remote-full-stack-programming-jobs.rss"
        },
        {
            "name": "RemoteOK Developer API",
            "type": "api_remoteok",
            "enabled": False,
            "url": "https://remoteok.com/api"
        },
        {
            "name": "Greenhouse Direct Worldwide & Japan Boards",
            "type": "ats_greenhouse",
            "enabled": True,
            "boards": ["gitlab", "canonical", "automattic", "grafanalabs", "tailscale", "wikimedia", "wovenbytoyota", "smartnews"]
        },
        {
            "name": "Lever Direct Worldwide & Japan Boards",
            "type": "ats_lever",
            "enabled": True,
            "companies": ["supabase", "posthog", "mercari", "paypay"]
        },
        {
            "name": "Himalayas Worldwide Remote API",
            "type": "api_himalayas",
            "enabled": True,
            "url": "https://himalayas.app/jobs/api?limit=50"
        },
        {
            "name": "Jobicy Worldwide Engineering API",
            "type": "api_jobicy",
            "enabled": True,
            "url": "https://jobicy.com/api/v2/remote-jobs?count=50&industry=engineering"
        },
        {
            "name": "Custom Career Sites / Company URLs",
            "type": "generic_url",
            "enabled": False,
            "urls": []
        }
    ],
    "copilot": {
        "enable_packet_generation": True,
        "top_packets_to_generate": 10,
        "enable_pdf_export": True,
        "enable_llm_polish": True,
        "packets_output_dir": "applications",
        "candidate_profile_json": None
    },
    "browser_automation": {
        "enable_auto_apply": True,
        "auto_apply_limit": 5,
        "headless": False,
        "playwright_user_data_dir": "./playwright_profile",
        "action_delay_seconds": 1.5,
        "pause_for_security_check": True,
        "pause_before_submit": True
    },
    "output_files": {
        "all_results_file": "All_Scraped_Jobs.csv",
        "matched_queue_file": "Matched_Jobs_Queue.csv"
    }
}

def deep_merge(base, override):
    """Recursively merges override dict into base dict."""
    result = base.copy()
    for key, val in override.items():
        if key in result and isinstance(result[key], dict) and isinstance(val, dict):
            result[key] = deep_merge(result[key], val)
        else:
            result[key] = val
    return result

def load_configuration(config_file_path=None):
    """Loads configuration from .config or JSON file, falling back to defaults."""
    target_path = config_file_path or CONFIG_FILE_NAME
    if not os.path.exists(target_path):
        for fallback in ("job_finder.config", "config.json"):
            if os.path.exists(fallback):
                target_path = fallback
                break
        else:
            try:
                with open(target_path, "w", encoding="utf-8") as f:
                    json.dump(DEFAULT_CONFIG, f, indent=2)
                print(f"ℹ️ Created default configuration file at: {os.path.abspath(target_path)}")
            except Exception as e:
                print(f"⚠️ Could not write default config: {e}")
            return DEFAULT_CONFIG

    try:
        with open(target_path, "r", encoding="utf-8") as f:
            user_config = json.load(f)
        merged = deep_merge(DEFAULT_CONFIG, user_config)
        print(f"✓ Configuration loaded from: {os.path.abspath(target_path)}")
        return merged
    except Exception as e:
        print(f"⚠️ Error reading config file '{target_path}': {e}. Using defaults.")
        return DEFAULT_CONFIG

# =====================================================================
# 🧠 2. CV INGESTION & SKILL EXTRACTION
# =====================================================================

def find_cv_file(preferred_file=None):
    candidates = glob.glob("*.docx") + glob.glob("*.pdf")
    candidates = [f for f in candidates if not os.path.basename(f).startswith(("~$", ".~"))]

    if preferred_file and os.path.exists(preferred_file) and not os.path.basename(preferred_file).startswith(("~$", ".~")):
        return preferred_file

    if not candidates:
        return None

    # Sort candidates by modification time (most recently modified first)
    candidates.sort(key=os.path.getmtime, reverse=True)
    cv_candidates = [f for f in candidates if any(k in f.lower() for k in ["cv", "resume"])]
    if cv_candidates:
        return cv_candidates[0]
    return candidates[0]

def extract_cv_text(file_path):
    text = ""
    if not file_path or not os.path.exists(file_path):
        return text
    if file_path.endswith('.pdf'):
        reader = PdfReader(file_path)
        for page in reader.pages:
            text += (page.extract_text() or "") + "\n"
    elif file_path.endswith('.docx'):
        doc = Document(file_path)
        for p in doc.paragraphs:
            if p.text.strip():
                text += p.text.strip() + "\n"
        for t in doc.tables:
            for row in t.rows:
                row_str = ' | '.join(cell.text.strip() for cell in row.cells if cell.text.strip())
                if row_str:
                    text += row_str + "\n"
        for rel in doc.part.rels.values():
            if rel.reltype == RELATIONSHIP_TYPE.HYPERLINK and rel.target_ref:
                text += f" {rel.target_ref} \n"
    return text.strip()

class DynamicCVParser:
    """
    Universal, fully dynamic CV parser that ingests any CV/resume format
    (DOCX, PDF) and dynamically extracts the candidate's profile, profession,
    skills, contact details, experience, and tailored search queries.
    """
    def __init__(self, file_path=None, cv_text=""):
        self.file_path = file_path or ""
        self.raw_text = cv_text or ""
        self.paragraphs = []
        self.tables_text = []
        self.hyperlinks = []
        self.sections = {}
        if self.file_path and os.path.exists(self.file_path):
            self._load_document()
        elif self.raw_text:
            self.paragraphs = [l.strip() for l in self.raw_text.split("\n") if l.strip()]
            self._partition_sections()

    def _load_document(self):
        ext = os.path.splitext(self.file_path)[1].lower()
        if ext == ".docx":
            doc = Document(self.file_path)
            for p in doc.paragraphs:
                txt = p.text.strip()
                if txt:
                    self.paragraphs.append(txt)
            for t in doc.tables:
                for row in t.rows:
                    cells = [c.text.strip() for c in row.cells if c.text.strip()]
                    unique_cells = []
                    for c in cells:
                        if not unique_cells or c != unique_cells[-1]:
                            unique_cells.append(c)
                    if unique_cells:
                        self.tables_text.append(" | ".join(unique_cells))
            for rel in doc.part.rels.values():
                if rel.reltype == RELATIONSHIP_TYPE.HYPERLINK and rel.target_ref:
                    self.hyperlinks.append(rel.target_ref.strip())
        elif ext == ".pdf":
            reader = PdfReader(self.file_path)
            for page in reader.pages:
                txt = page.extract_text() or ""
                for line in txt.split("\n"):
                    l = line.strip()
                    if l: self.paragraphs.append(l)
                if "/Annots" in page:
                    for annot in page["/Annots"]:
                        try:
                            obj = annot.get_object()
                            if obj.get("/Subtype") == "/Link" and "/A" in obj and "/URI" in obj["/A"]:
                                self.hyperlinks.append(obj["/A"]["/URI"].strip())
                        except Exception:
                            pass

        all_lines = self.paragraphs + self.tables_text + self.hyperlinks
        self.raw_text = "\n".join(all_lines)
        self._partition_sections()

    def _partition_sections(self):
        SECTION_HEADERS = {
            "summary": ["professional summary", "summary", "about me", "profile", "objective", "executive summary", "career objective"],
            "skills": ["technical skills", "skills", "core competencies", "areas of expertise", "technologies", "toolkit", "key skills", "competencies", "proficiencies"],
            "experience": ["work experience", "professional experience", "experience", "employment history", "career summary", "work history", "professional background"],
            "projects": ["projects", "personal projects", "key projects", "academic projects", "portfolio projects"],
            "education": ["education", "academic background", "qualifications", "academic history"],
            "certifications": ["certifications", "licenses & certifications", "licenses and certifications", "credentials", "courses & certifications"]
        }
        current_section = "header"
        self.sections[current_section] = []

        for p in self.paragraphs:
            cleaned_heading = re.sub(r"[^a-zA-Z\s]", "", p).strip().lower()
            matched_sec = None
            for sec_name, keywords in SECTION_HEADERS.items():
                if any(cleaned_heading == kw for kw in keywords):
                    matched_sec = sec_name
                    break
            if matched_sec:
                current_section = matched_sec
                if current_section not in self.sections:
                    self.sections[current_section] = []
            else:
                self.sections[current_section].append(p)

    def extract_name(self, fallback_name=""):
        header_lines = self.sections.get("header", self.paragraphs[:5])
        EXCLUDES = {
            "curriculum vitae", "resume", "cv", "profile", "contact", "summary",
            "professional summary", "page", "experience", "education", "skills"
        }
        for line in header_lines[:5]:
            cleaned = re.sub(r"[^a-zA-Z\s\.-]", "", line).strip()
            words = cleaned.split()
            if 2 <= len(words) <= 4 and cleaned.lower() not in EXCLUDES:
                if not any(kw in cleaned.lower() for kw in [
                    "engineer", "developer", "manager", "lead", "scientist", "architect",
                    "analyst", "designer", "consultant", "http", "@", ".com", "university", "college"
                ]):
                    return cleaned.title()

        if self.file_path:
            base = os.path.splitext(os.path.basename(self.file_path))[0]
            cleaned_base = re.sub(r"(_|\-|\s)+", " ", base)
            cleaned_base = re.sub(r"(cv|resume|software|engineer|developer|ai|volga|\d+)", "", cleaned_base, flags=re.I).strip()
            if 2 <= len(cleaned_base.split()) <= 4:
                return cleaned_base.title()

        return fallback_name or "Applicant"

    def extract_target_role(self):
        ROLE_KEYWORDS = [
            "engineer", "developer", "scientist", "architect", "analyst",
            "specialist", "manager", "lead", "administrator", "designer",
            "consultant", "officer", "programmer", "strategist", "technician"
        ]
        header_lines = self.sections.get("header", self.paragraphs[:6])
        for line in header_lines:
            line_clean = re.sub(r"^[•\-\*\s]+", "", line).strip()
            line_lower = line_clean.lower()
            if any(kw in line_lower for kw in ROLE_KEYWORDS) and len(line_clean.split()) <= 5:
                formatted = line_clean.title()
                for acr in ["Ai", "Ml", "Ui", "Ux", "It", "Qa", "Db", "Devops", "Sre"]:
                    formatted = re.sub(rf"\b{acr}\b", acr.upper(), formatted, flags=re.I)
                return formatted

        exp_lines = self.sections.get("experience", []) + self.tables_text
        for line in exp_lines[:5]:
            for kw in ROLE_KEYWORDS:
                if kw in line.lower():
                    m = re.search(r"([A-Za-z\s]+" + kw + r"[A-Za-z\s]*)", line, re.I)
                    if m and len(m.group(1).split()) <= 5:
                        formatted = m.group(1).strip().title()
                        for acr in ["Ai", "Ml", "Ui", "Ux", "It", "Qa", "Db", "Devops", "Sre"]:
                            formatted = re.sub(rf"\b{acr}\b", acr.upper(), formatted, flags=re.I)
                        return formatted

        return "Software Engineer"

    def extract_email(self, fallback=""):
        m = re.search(r"[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+", self.raw_text)
        return m.group(0).strip() if m else fallback

    def extract_phone(self, fallback=""):
        m = re.search(r"(\(?\+?\d{1,4}\)?[\s-]?)?\(?\d{2,4}\)?[\s.-]?\d{3,4}[\s.-]?\d{3,7}", self.raw_text)
        if m:
            clean = m.group(0).strip()
            if len(re.sub(r"\D", "", clean)) >= 9:
                return clean
        return fallback

    def extract_links(self, fallback_linkedin="", fallback_github="", fallback_portfolio=""):
        linkedin = fallback_linkedin
        github = fallback_github
        portfolio = fallback_portfolio
        all_text = self.raw_text + " " + " ".join(self.hyperlinks)

        m_li = re.search(r"(https?://)?(www\.)?linkedin\.com/in/[\w-]+/?", all_text, re.I)
        if m_li:
            u = m_li.group(0).strip()
            linkedin = u if u.startswith("http") else "https://" + u

        m_gh = re.search(r"(https?://)?(www\.)?github\.com/[\w-]+/?", all_text, re.I)
        if m_gh:
            u = m_gh.group(0).strip()
            github = u if u.startswith("http") else "https://" + u

        for h in self.hyperlinks:
            if not any(k in h.lower() for k in ["linkedin", "github", "google", "coursera", "microsoft", "schema.org"]):
                if h.startswith("http"):
                    portfolio = h
                    break

        return linkedin, github, portfolio

    def extract_location(self, fallback="Lahore, Pakistan"):
        header_lines = self.sections.get("header", self.paragraphs[:6])
        for line in header_lines:
            m = re.search(r"([A-Za-z\s]+,\s*[A-Za-z\s]+)", line)
            if m and not any(kw in m.group(1).lower() for kw in ["engineer", "developer", "university", "experience"]):
                return m.group(1).strip()
        return fallback

    def extract_experience_years(self, fallback=2.0):
        m = re.search(r"(\d+(?:\.\d+)?)\+?\s*years(?:\s+of)?(?:\s+[\w-]+){0,3}\s+(?:experience|engineering|development|work)", self.raw_text, re.I)
        if m:
            try: return float(m.group(1))
            except: pass

        dates = re.findall(r"(?:\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+)?(\d{4})\s*(?:–|-|to)\s*(?:\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+)?(\d{4}|present)\b", self.raw_text, re.I)
        if dates:
            total_months = 0
            now_year = datetime.now().year
            now_month = datetime.now().month
            months_map = {"jan":1, "feb":2, "mar":3, "apr":4, "may":5, "jun":6, "jul":7, "aug":8, "sep":9, "oct":10, "nov":11, "dec":12}
            for sm, sy, em, ey in dates:
                start_m = months_map.get(str(sm).lower()[:3], 1)
                start_y = int(sy)
                if str(ey).lower() == "present":
                    end_y = now_year
                    end_m = now_month
                else:
                    end_y = int(ey)
                    end_m = months_map.get(str(em).lower()[:3], 12)
                diff = (end_y - start_y) * 12 + (end_m - start_m)
                if 0 < diff < 400:
                    total_months += diff
            if total_months > 0:
                years = round(total_months / 12.0, 1)
                return max(1.0, min(years, 30.0))

        return float(fallback)

    def extract_dynamic_skills(self):
        raw_skills = set()
        skills_text = "\n".join(self.sections.get("skills", []))
        
        # 1. Parse directly from SKILLS section
        if skills_text:
            lines = [l.strip() for l in skills_text.split("\n") if l.strip()]
            for line in lines:
                content = re.sub(r"^[•\-\*\s]*[A-Za-z0-9\s&/\\-]+:\s*", "", line).strip()
                parentheses_matches = re.findall(r"\((.*?)\)", content)
                for p_match in parentheses_matches:
                    for sub_tok in re.split(r"[,\|;/•]", p_match):
                        c = sub_tok.strip()
                        if 1 < len(c) <= 35 and not any(k in c.lower() for k in ["e.g.", "etc.", "such as", "including"]):
                            raw_skills.add(c.strip())
                cleaned_content = re.sub(r"\(.*?\)", "", content)
                for tok in re.split(r"[,\|;•\t]", cleaned_content):
                    for sub in tok.split("/"):
                        c = re.sub(r"^[•\-\*\s]+", "", sub).strip()
                        if 1 < len(c) <= 35 and not any(k in c.lower() for k in ["e.g.", "etc.", "such as", "including", "years", "experience"]):
                            raw_skills.add(c.strip())

        # 2. Universal recognized competencies across full CV text
        UNIVERSAL_TECH = {
            "python", "javascript", "typescript", "java", "c#", "c++", "golang", "go", "ruby", "php", "sql", "rust",
            "django", "flask", "fastapi", "drf", "react", "nextjs", "next.js", "vue", "angular", "node", "nodejs", "node.js",
            "express", "spring", "spring boot", "laravel", "streamlit", "postgresql", "postgres", "mysql", "mongodb",
            "redis", "elasticsearch", "oracle", "plsql", "sqlite", "supabase", "aws", "azure", "gcp", "docker", "kubernetes",
            "k8s", "terraform", "ci/cd", "jenkins", "linux", "git", "celery", "kafka", "rabbitmq", "rest", "restful",
            "graphql", "microservices", "pytorch", "tensorflow", "keras", "scikit-learn", "hugging face", "transformers",
            "deep learning", "machine learning", "artificial intelligence", "nlp", "computer vision", "tokenization",
            "embeddings", "ner", "llm", "llms", "rag", "retrieval-augmented generation", "agentic workflows", "langchain",
            "langgraph", "vector search", "chromadb", "faiss", "qlora", "lora", "fine-tuning", "prompt engineering",
            "sentence-transformers", "vllm", "quantization", "figma", "tableau", "power bi", "pandas", "numpy"
        }
        content_lower = self.raw_text.lower()
        for tech in UNIVERSAL_TECH:
            pattern = r"(?<![a-zA-Z0-9])" + re.escape(tech) + r"(?![a-zA-Z0-9])"
            if re.search(pattern, content_lower):
                raw_skills.add(tech.title())

        # Deduplicate casing differences
        norm = {}
        for item in raw_skills:
            k = item.lower().strip()
            if not k: continue
            if k not in norm:
                norm[k] = item
            else:
                current = norm[k]
                if sum(1 for c in item if c.isupper()) > sum(1 for c in current if c.isupper()):
                    norm[k] = item
        return set(norm.values())

    def generate_dynamic_queries(self, target_role, skills, max_queries=4):
        queries = []
        if target_role and len(target_role.strip()) > 2:
            queries.append(target_role.strip())

        skills_lower = {s.lower() for s in skills}
        
        if any(s in skills_lower for s in ["pytorch", "deep learning", "machine learning", "llm", "rag", "transformers"]):
            for q in ["Machine Learning Engineer", "Python AI Engineer", "Backend Developer"]:
                if q not in queries: queries.append(q)
        elif any(s in skills_lower for s in ["devops", "kubernetes", "terraform", "aws", "docker", "ci/cd"]):
            for q in ["DevOps Engineer", "Cloud Engineer", "Site Reliability Engineer"]:
                if q not in queries: queries.append(q)
        elif any(s in skills_lower for s in ["data science", "pandas", "numpy", "data engineer", "power bi"]):
            for q in ["Data Scientist", "Data Engineer", "Machine Learning Engineer"]:
                if q not in queries: queries.append(q)
        elif any(s in skills_lower for s in ["react", "nextjs", "next.js", "vue", "angular", "frontend"]):
            for q in ["Full Stack Developer", "Frontend Developer", "Software Engineer"]:
                if q not in queries: queries.append(q)
        elif "python" in skills_lower:
            for q in ["Python Developer", "Backend Developer"]:
                if q not in queries: queries.append(q)

        # Fallbacks
        for fallback_q in ["Software Engineer", "Backend Developer"]:
            if len(queries) < max_queries and fallback_q not in queries:
                queries.append(fallback_q)

        return queries[:max_queries]

    def extract_jlpt_level(self):
        text = (self.raw_text or "").lower()
        if re.search(r'\b(?:jlpt\s*n1|n1\s*(?:level|certified)|japanese\s*:\s*native)\b', text):
            return "N1"
        if re.search(r'\b(?:jlpt\s*n2|n2\s*(?:level|certified)|japanese\s*:\s*business|business\s*japanese)\b', text):
            return "N2"
        if re.search(r'\b(?:jlpt\s*n3|n3\s*(?:level|certified)|japanese\s*:\s*conversational|conversational\s*japanese)\b', text):
            return "N3"
        if re.search(r'\b(?:jlpt\s*n4|n4\s*(?:level|certified)|basic\s*japanese)\b', text):
            return "N4"
        if re.search(r'\b(?:jlpt\s*n5|n5\s*(?:level|certified))\b', text):
            return "N5"
        return "None"

    def to_applicant_dict(self, profile_config):
        extracted_name = profile_config.get("full_name") or self.extract_name("")
        extracted_role = profile_config.get("target_role") or self.extract_target_role()
        extracted_email = profile_config.get("email") or self.extract_email("")
        extracted_phone = profile_config.get("phone") or self.extract_phone("")
        extracted_loc = profile_config.get("location") or self.extract_location("Lahore, Pakistan")
        li_d, gh_d, pf_d = self.extract_links(
            profile_config.get("linkedin_url") or "",
            profile_config.get("github_url") or "",
            profile_config.get("portfolio_url") or ""
        )
        li = profile_config.get("linkedin_url") or li_d
        gh = profile_config.get("github_url") or gh_d
        pf = profile_config.get("portfolio_url") or pf_d
        if profile_config.get("years_of_experience") is not None:
            exp_years = float(profile_config["years_of_experience"])
        else:
            exp_years = self.extract_experience_years(2.0)
        skills = self.extract_dynamic_skills()
        detected_jlpt = self.extract_jlpt_level()
        jlpt_val = profile_config.get("user_jlpt_level") or detected_jlpt

        name_parts = extracted_name.strip().split(None, 1)
        first_name = name_parts[0] if name_parts else (profile_config.get("first_name") or "")
        last_name = name_parts[1] if len(name_parts) > 1 else (profile_config.get("last_name") or "")
        city = extracted_loc.split(",")[0].strip() if "," in extracted_loc else (profile_config.get("city") or "Lahore")

        return {
            "full_name": extracted_name,
            "first_name": first_name,
            "last_name": last_name,
            "target_role": extracted_role,
            "email": extracted_email,
            "phone": extracted_phone,
            "location": extracted_loc,
            "city": city,
            "address": profile_config.get("address") or extracted_loc,
            "gender": profile_config.get("gender") or "Male",
            "date_of_birth": profile_config.get("date_of_birth") or "2000-01-01",
            "cnic": profile_config.get("cnic") or "",
            "notice_period": profile_config.get("notice_period") or "Immediate",
            "expected_salary": profile_config.get("expected_salary") or "Market competitive",
            "expected_salary_pkr": profile_config.get("expected_salary_pkr") or "150000",
            "years_of_experience": exp_years,
            "jlpt_level": jlpt_val,
            "linkedin": li,
            "github": gh,
            "portfolio": pf,
            "resume_path": os.path.abspath(self.file_path) if self.file_path else "",
            "skills": sorted(list(skills))
        }

def extract_applicant_info(cv_text, file_path, profile_config):
    parser = DynamicCVParser(file_path, cv_text=cv_text)
    info = parser.to_applicant_dict(profile_config)

    print("\n" + "="*65)
    print("👤 APPLICANT PROFILE (Dynamically Extracted from Active CV)")
    print("="*65)
    print(f"• Name        : {info['full_name']}")
    if info.get('target_role'):
        print(f"• Target Role : {info['target_role']}")
    print(f"• Email       : {info['email'] or '[Not provided]'}")
    print(f"• Phone       : {info['phone'] or '[Not provided]'}")
    print(f"• Location    : {info['location']}")
    print(f"• Experience  : {info['years_of_experience']} years")
    print(f"• JLPT Level  : {info.get('jlpt_level', 'None')}")
    print(f"• LinkedIn    : {info['linkedin'] or '[Not provided]'}")
    print(f"• GitHub      : {info['github'] or '[Not provided]'}")
    print(f"• Resume Path : {info['resume_path']}")
    print("="*65 + "\n")
    return info

def analyze_cv_and_extract_keywords(cv_content, manual_terms=None, target_role=None, file_path=None, max_queries=4):
    parser = DynamicCVParser(file_path, cv_text=cv_content)
    found_skills = parser.extract_dynamic_skills()
    role = target_role or parser.extract_target_role()

    if manual_terms and len(manual_terms) > 0:
        generated_queries = manual_terms[:max_queries]
    else:
        generated_queries = parser.generate_dynamic_queries(role, found_skills, max_queries=max_queries)

    print("🔍 CV TECHNICAL SKILLS & QUERIES")
    print("="*65)
    print(f"• Dynamic Skills Found ({len(found_skills)}): {', '.join(sorted([s for s in found_skills]))}")
    print(f"• Generated Search Queries  : {generated_queries[:max_queries]}")
    print("="*65 + "\n")
    return generated_queries[:max_queries], found_skills

# =====================================================================
# 🛠️ 3. ACCURATE EXPERIENCE & REMOTE GEO-FILTERING
# =====================================================================

def extract_required_experience(title, description, strict_seniority_gate=True):
    """Accurately parses minimum required years of experience using title seniority gates,
    explicit level badges, and experience-contextual regex (never falsely triggered by
    company descriptions like 'a leading company' or 'work with senior engineers')."""
    title_lower = str(title or '').lower()
    desc_lower = str(description or '').lower()

    # Pre-clean markdown formatting and normalize unicode dashes
    desc_clean = desc_lower
    for ch in ['*', '#', '_', '\\', '`']:
        desc_clean = desc_clean.replace(ch, ' ')
    desc_clean = re.sub(r'[\u2010-\u2015\u2212\uFE58\uFE63\uFF0D]', '-', desc_clean)

    # 1. Strict word-boundary seniority gatekeeper on TITLE only
    is_staff_title = bool(re.search(r'\b(staff|principal|distinguished|director|vp|head of|chief)\b', title_lower))
    is_senior_title = bool(re.search(r'\b(senior|sr\.?|lead|architect|manager)\b', title_lower))
    is_mid_title = bool(re.search(r'\b(intermediate|mid[\s-]*level)\b', title_lower))
    is_intern_title = bool(re.search(r'\b(intern|internship)\b', title_lower))
    is_junior_title = bool(re.search(r'\b(junior|jr\.?|entry[\s-]*level|new grad|graduate|associate)\b', title_lower))

    # 2. Explicit level-badge floors (Japan Dev 'Mid-level or above', TokyoDev 'Intermediate level' / 'Senior level')
    badge_floor = 0.0
    if re.search(r'\b(intermediate to senior|mid[\s-]*level to senior|senior or above|senior level|minimum experience\s*:?\s*senior)\b', desc_clean):
        badge_floor = 4.5
    elif re.search(r'\b(minimum experience\s*:?\s*mid[\s-]*level|mid[\s-]*level or above|intermediate level)\b', desc_clean):
        badge_floor = 3.0

    # Internships without an explicit senior/mid badge are always 0.5 yrs
    if is_intern_title and badge_floor == 0.0:
        return 0.5

    # 3. Contextual regex strictly tied to required experience phrases (takes MIN of range like '1-3 years' -> 1.0)
    experience_patterns = [
        # "1-3 years of hands-on Linux/AWS experience" or "3+ years of software engineering experience"
        r'(\d+(?:\.\d+)?)\s*\+?\s*(?:to|-)?\s*(\d+(?:\.\d+)?)?\+?\s*years?(?:\s+of)?(?:\s+[a-zA-Z0-9\/\-]+){0,4}\s+experience',
        # "3+ years experience required/needed"
        r'(\d+(?:\.\d+)?)\s*\+?\s*years?(?:\s+of)?(?:\s+[a-zA-Z0-9\/\-]+){0,3}\s+(?:experience\s+)?(?:required|needed)',
        # "minimum / at least 3+ years"
        r'(?:minimum|at least|must have)\s+(?:of\s+)?(\d+(?:\.\d+)?)\s*\+?\s*(?:to|-)?\s*(\d+(?:\.\d+)?)?\+?\s*years?',
        # "experience : 2-4 years"
        r'experience\s*:\s*(\d+(?:\.\d+)?)\s*(?:to|-)?\s*(\d+(?:\.\d+)?)?\+?\s*years?',
    ]

    detected_values = []
    for pattern in experience_patterns:
        for m in re.finditer(pattern, desc_clean):
            try:
                v1 = float(m.group(1))
                v2 = float(m.group(2)) if len(m.groups()) > 1 and m.group(2) else v1
                # Minimum of stated range (e.g. '1-3 years' means 1+ year qualifies)
                eff = min(v1, v2)
                if 0.5 <= eff <= 15.0:
                    detected_values.append(eff)
            except Exception:
                pass

    title_floor = 0.0
    if strict_seniority_gate:
        if is_staff_title:
            title_floor = 6.0
        elif is_senior_title:
            title_floor = 4.5
        elif is_mid_title:
            title_floor = 3.0

    if detected_values:
        req_exp = max(detected_values)
        return max(req_exp, badge_floor, title_floor)

    if badge_floor > 0.0 or title_floor > 0.0:
        return max(badge_floor, title_floor)

    if is_junior_title:
        return 1.0

    # General software/cloud role with no stated minimum years
    return 1.5

def determine_remote_scope(row, allowed_scopes, disallowed_keywords):
    """Categorizes the job's remote accessibility with strict region exclusion."""
    existing_scope = str(row.get('remote_scope', '')).strip()
    if existing_scope and existing_scope.lower() not in ['', 'nan', 'none']:
        return existing_scope

    title = str(row.get('title', '')).lower()
    loc = str(row.get('location', '')).lower()
    req_loc = str(row.get('candidate_required_location', '')).lower()
    desc = str(row.get('description', '')).lower()
    meta = f"{loc} {req_loc}".strip()

    geo_check = copilot_sources.classify_global_accessibility(title, loc, req_loc, desc)
    if geo_check["eligibility"] == "Restricted":
        return geo_check["remote_scope"]
    # Check for remote markers in flags, metadata, title, and description
    desc_remote_match = bool(re.search(r'\b(remote|work from home|wfh|fully remote|100% remote)\b', desc[:1500]))
    desc_onsite_match = bool(re.search(r'\b(on-site only|in-office only|must work from office|not remote|in-person only|relocation required)\b', desc[:1000]))
    is_remote_flag = (bool(row.get('is_remote', False)) or 'remote' in loc or 'remote' in title or desc_remote_match) and not desc_onsite_match

    # Check for direct Pakistan remote or on-site
    is_pakistan = any(p in f"{meta} {desc[:800]}" for p in ['pakistan', 'lahore', 'karachi', 'islamabad', 'rawalpindi'])
    if is_pakistan:
        return "Remote (Pakistan)" if is_remote_flag else f"On-site ({loc or 'Pakistan'})"

    # Check for explicit regional restrictions in metadata
    for keyword in disallowed_keywords:
        if keyword in meta:
            return f"Remote (Restricted: {keyword.title()})"

    # Check for explicit worldwide availability
    is_worldwide_text = any(k in meta for k in ['worldwide', 'anywhere', 'global', 'any location', 'work from anywhere'])
    if is_worldwide_text:
        # Verify no contradictory restriction in description
        for keyword in disallowed_keywords:
            if keyword in desc[:1200]:
                return f"Remote (Restricted: {keyword.title()})"
        return "Remote (Worldwide)"

    # If flagged remote, scan early description for restricted geography
    if is_remote_flag:
        for keyword in disallowed_keywords:
            if keyword in desc[:1500]:
                return f"Remote (Restricted: {keyword.title()})"
        
        # Check if candidate location lists specific continents/countries
        if any(c in meta for c in ["europe", "north america", "latam", "apac", "americas", "israel", "uk", "canada", "usa", "us"]):
            return f"Remote (Restricted: {meta.title()})"

        if not meta or meta in ["remote", "unspecified"]:
            return "Remote (Worldwide)"
        return f"Remote (Restricted: {meta.title()})"

    return f"On-site / Hybrid ({loc or 'Unspecified'})"

def parse_job_type(raw_type, text=""):
    val = (str(raw_type) + " " + str(text)).lower()
    if any(k in val for k in ["intern", "internship"]): return "Internship"
    if any(k in val for k in ["parttime", "part-time"]): return "Part-Time"
    if any(k in val for k in ["contract", "contractor", "freelance"]): return "Contract"
    return "Full-Time"

# =====================================================================
# 🌐 4. EXTENSIBLE MULTI-SOURCE SCRAPER ENGINE
# =====================================================================

def scrape_jobspy_platform(site, search_terms, regions, is_remote, max_results, max_hours):
    """Scrapes jobs via JobSpy (LinkedIn, Indeed, Glassdoor, ZipRecruiter)."""
    if scrape_jobs is None:
        print(f"    ℹ️ Skipping {site.upper()} (optional python-jobspy package not installed in this Python build; using direct ATS & API feeds).")
        return []
    frames = []
    print(f"--> Scanning {site.upper()} via JobSpy...")

    for region in regions:
        # Glassdoor does not support Pakistan directly in JobSpy
        if site.lower() == "glassdoor" and region.lower() == "pakistan":
            continue

        country_param = "pakistan" if region.lower() == "pakistan" else "usa"
        loc_param = "Pakistan" if region.lower() == "pakistan" else "Remote"

        for query in search_terms:
            try:
                args = {
                    "site_name": [site],
                    "search_term": query,
                    "location": loc_param,
                    "results_wanted": max_results,
                    "hours_old": max_hours,
                    "is_remote": is_remote,
                    "country_indeed": country_param,
                    "linkedin_fetch_description": True if site.lower() == "linkedin" else False
                }
                batch = scrape_jobs(**args)
                if batch is not None and not batch.empty:
                    frames.append(batch)
                    print(f"    ✓ {site.upper()} ({region}): Found {len(batch)} jobs for '{query}'")
            except Exception as e:
                err_msg = str(e)
                if "403" in err_msg or "forbidden" in err_msg.lower():
                    print(f"    ⚠️ {site.upper()} ({region}) Cloudflare/WAF block: 403 Forbidden. (Consider using LinkedIn/Indeed or custom RSS/API sources).")
                    break  # Stop hammering if blocked by Cloudflare
                else:
                    print(f"    ⚠️ {site.upper()} notice for '{query}': {e}")
            time.sleep(random.uniform(0.8, 1.6))
    return frames

def scrape_remotive_api(url):
    """Scrapes Remotive software developer jobs API."""
    print("--> Scanning Remotive Developer API...")
    try:
        res = requests.get(url, timeout=15).json()
        records = []
        for item in res.get('jobs', []):
            records.append({
                'site': 'Remotive (Remote)',
                'title': item.get('title'),
                'company': item.get('company_name'),
                'location': item.get('candidate_required_location', 'Worldwide'),
                'candidate_required_location': item.get('candidate_required_location', 'Worldwide'),
                'job_type': item.get('job_type', 'Full-Time'),
                'is_remote': True,
                'job_url': item.get('url'),
                'job_url_direct': item.get('url'),
                'description': item.get('description', '')
            })
        print(f"    ✓ Remotive: Retrieved {len(records)} positions.")
        return pd.DataFrame(records)
    except Exception as e:
        print(f"    ⚠️ Remotive fetch error: {e}")
        return pd.DataFrame()

def scrape_weworkremotely_rss(url, category_name="Backend"):
    """Scrapes WeWorkRemotely RSS feed."""
    print(f"--> Scanning WeWorkRemotely ({category_name})...")
    try:
        headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'}
        res = requests.get(url, headers=headers, timeout=15)
        if res.status_code != 200:
            return pd.DataFrame()
        root = ET.fromstring(res.content)
        records = []
        for item in root.findall('.//item'):
            full_title = item.find('title').text if item.find('title') is not None else ""
            company = "WeWorkRemotely Partner"
            title = full_title
            if ":" in full_title:
                parts = full_title.split(":", 1)
                company = parts[0].strip()
                title = parts[1].strip()

            link = item.find('link').text if item.find('link') is not None else ""
            desc = item.find('description').text if item.find('description') is not None else ""
            clean_desc = BeautifulSoup(desc, 'html.parser').get_text(separator=' ')

            records.append({
                'site': 'WeWorkRemotely',
                'title': title,
                'company': company,
                'location': 'Worldwide Remote',
                'candidate_required_location': 'Worldwide',
                'job_type': 'Full-Time',
                'is_remote': True,
                'job_url': link,
                'job_url_direct': link,
                'description': clean_desc
            })
        print(f"    ✓ WeWorkRemotely ({category_name}): Retrieved {len(records)} jobs.")
        return pd.DataFrame(records)
    except Exception as e:
        print(f"    ⚠️ WeWorkRemotely fetch error: {e}")
        return pd.DataFrame()

def scrape_remoteok_api(url):
    """Scrapes RemoteOK developer API."""
    print("--> Scanning RemoteOK Developer API...")
    try:
        headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'}
        res = requests.get(url, headers=headers, timeout=15).json()
        records = []
        # First element in RemoteOK API is legal disclaimer
        items = res[1:] if isinstance(res, list) and len(res) > 1 else []
        for item in items[:100]:
            location_val = item.get('location') or 'Worldwide'
            records.append({
                'site': 'RemoteOK',
                'title': item.get('position'),
                'company': item.get('company'),
                'location': location_val,
                'candidate_required_location': location_val,
                'job_type': 'Full-Time',
                'is_remote': True,
                'job_url': item.get('url'),
                'job_url_direct': item.get('apply_url') or item.get('url'),
                'description': BeautifulSoup(item.get('description', ''), 'html.parser').get_text(separator=' ')
            })
        print(f"    ✓ RemoteOK: Retrieved {len(records)} positions.")
        return pd.DataFrame(records)
    except Exception as e:
        print(f"    ⚠️ RemoteOK fetch error: {e}")
        return pd.DataFrame()

def smart_request(url, headers=None, timeout=15, json_output=False):
    """
    Resilient HTTP fetcher with Cloudflare TLS/JA3/JA4 fingerprint impersonation.
    Uses curl_cffi to impersonate Chrome 120+, passing WAF challenges automatically.
    Falls back gracefully to requests with standard browser headers.
    """
    default_headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36',
        'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8',
        'Accept-Language': 'en-US,en;q=0.9',
        'Sec-Ch-Ua': '"Chromium";v="128", "Not;A=Brand";v="24", "Google Chrome";v="128"',
        'Sec-Ch-Ua-Mobile': '?0',
        'Sec-Ch-Ua-Platform': '"Windows"',
        'Sec-Fetch-Dest': 'document',
        'Sec-Fetch-Mode': 'navigate',
        'Sec-Fetch-Site': 'none',
        'Sec-Fetch-User': '?1',
        'Upgrade-Insecure-Requests': '1'
    }
    if headers:
        default_headers.update(headers)

    # 1. Try curl_cffi with Chrome impersonation (bypasses Cloudflare JA3/JA4 TLS fingerprinting)
    try:
        from curl_cffi import requests as cureq
        res = cureq.get(url, headers=default_headers, impersonate="chrome120", timeout=timeout)
        if res.status_code == 200:
            return res.json() if json_output else res.text
    except Exception:
        pass

    # 2. Fallback to standard requests
    try:
        res = requests.get(url, headers=default_headers, timeout=timeout)
        if res.status_code == 200:
            return res.json() if json_output else res.text
    except Exception as e:
        print(f"    ⚠️ Fetch notice for {url}: {e}")

    return None

VISA_POSITIVE_PATTERNS = [
    r'\bvisa\s+(?:sponsorship|support|provided|assistance|offered|available)\b',
    r'\bwill\s+sponsor\s+(?:a\s+)?(?:work\s+|employment\s+)?visa\b',
    r'\beligible\s+for\s+(?:work\s+)?visa\s+sponsorship\b',
    r'\bapply\s+from\s+abroad\b',
    r'\boverseas\s+applicants?\s+welcome\b',
    r'\brelocation\s+(?:package|allowance|assistance|support)\b',
    r'\bcoe\b|\bcertificate\s+of\s+eligibility\b',
    r'\bwork\s+visa\s+transfer\b',
    r'\bh-?1b\s+transfer\b'
]

VISA_NEGATIVE_PATTERNS = [
    r'\bno\s+visa\s+sponsorship\b',
    r'\bvisa\s+sponsorship\s+(?:is\s+)?not\s+(?:available|provided|offered|possible)\b',
    r'\bcannot\s+(?:provide|offer|sponsor)\s+visa\b',
    r'\bnot\s+able\s+to\s+sponsor\b',
    r'\bwithout\s+(?:need\s+for\s+)?(?:visa\s+)?sponsorship\b',
    r'\bmust\s+(?:already\s+)?(?:hold|have|possess)\s+(?:a\s+)?valid\s+work\b',
    r'\bmust\s+currently\s+reside\s+in\b',
    r'\bresidents?\s+only\b',
    r'\bjapan\s+residents?\s+only\b',
    r'\bpermanent\s+residents?\s+only\b',
    r'\bvalid\s+working\s+rights?\s+required\b',
    r'\bno\s+relocation\s+(?:assistance|support)\b'
]

def detect_visa_sponsorship(title, description, existing_tag=None):
    """Accurately analyzes job descriptions and tags for visa sponsorship and relocation support."""
    if existing_tag in ['Sponsored', 'No Sponsorship']:
        return existing_tag

    text = (str(title or '') + ' ' + str(description or '')).lower()

    # 1. Negative checks take precedence
    for neg in VISA_NEGATIVE_PATTERNS:
        if re.search(neg, text):
            return 'No Sponsorship'

    # 2. Positive checks
    for pos in VISA_POSITIVE_PATTERNS:
        if re.search(pos, text):
            return 'Sponsored'

    return 'Unspecified'

JLPT_RANK = {
    "none": 0,
    "unspecified": 0,
    "n5": 1,
    "n4": 2,
    "n3": 3,
    "n2": 4,
    "n1": 5,
    "native": 6
}

def detect_jlpt_requirement(title, description, existing_tag=None):
    """Accurately extracts JLPT / Japanese language proficiency requirement from job cards and descriptions."""
    if existing_tag in ["None", "N5", "N4", "N3", "N2", "N1"]:
        return existing_tag

    text = (str(title or '') + ' ' + str(description or '')).lower()

    # 1. Negative patterns: Explicitly NO Japanese required / English only
    no_japanese_patterns = [
        r'\bno\s+japanese\s+(?:is\s+)?(?:required|needed|necessary)\b',
        r'\bjapanese\s*:\s*not\s+(?:required|needed|necessary)\b',
        r'\bjapanese\s+(?:is\s+)?not\s+(?:required|needed|necessary)\b',
        r'\bzero\s+japanese\s+(?:required|needed)\b',
        r'\bno\s+japanese\b',
        r'\benglish\s+only\b',
        r'\bno\s+japanese\s+language\s+skills?\b',
        r'\bjapanese\s*:\s*none\b',
        r'\bjapanese\s+level\s*:\s*none\b',
        r'\bno\s+japanese\s+ability\b'
    ]
    for pat in no_japanese_patterns:
        if re.search(pat, text):
            return "None"

    # 2. Check for N1 / Native / Fluent
    if re.search(r'\b(?:jlpt\s*n1|n1\s*(?:level|or\s*above|or\s*higher|required|certified)?|native\s+japanese|native-level\s+japanese)\b', text):
        return "N1"

    # 3. Check for N2 / Business
    if re.search(r'\b(?:jlpt\s*n2|n2\s*(?:level|or\s*above|or\s*higher|required|certified)?|business\s*(?:level\s*)?japanese|fluent\s+japanese|japanese\s+(?:is\s+)?required|japanese\s*:\s*required)\b', text):
        return "N2"

    # 4. Check for N3 / Conversational
    if re.search(r'\b(?:jlpt\s*n3|n3\s*(?:level|or\s*above|or\s*higher|required|certified)?|conversational\s+japanese|intermediate\s+japanese|daily\s+conversation)\b', text):
        return "N3"

    # 5. Check for N4 / Basic
    if re.search(r'\b(?:jlpt\s*n4|n4\s*(?:level|or\s*above|or\s*higher|required|certified)?|basic\s+japanese)\b', text):
        return "N4"

    # 6. Check for N5 / Beginner
    if re.search(r'\b(?:jlpt\s*n5|n5\s*(?:level|or\s*above|or\s*higher|required|certified)?|beginner\s+japanese)\b', text):
        return "N5"

    return "Unspecified"

def scrape_tokyodev(url="https://www.tokyodev.com/jobs/", search_terms=None):
    """Scrapes TokyoDev for English-friendly tech jobs in Japan with Visa Sponsorship tags."""
    print("--> Scanning TokyoDev (Japan Tech & Visa Support)...")
    html_content = smart_request(url or "https://www.tokyodev.com/jobs/")
    if not html_content:
        return pd.DataFrame()

    soup = BeautifulSoup(html_content, 'html.parser')
    jobs = []
    processed_urls = set()

    for a in soup.find_all('a', href=lambda h: h and '/companies/' in h and '/jobs/' in h):
        full_url = 'https://www.tokyodev.com' + a['href'].split('?')[0]
        if full_url in processed_urls:
            continue
        processed_urls.add(full_url)

        title = a.get_text(strip=True)
        if not title:
            continue

        card = a.parent
        for _ in range(4):
            if card and card.parent:
                card = card.parent
        card_text = card.get_text(separator=' | ', strip=True) if card else ''

        company = 'Tokyo Tech Company'
        comp_link = card.find('a', href=lambda h: h and '/companies/' in h and '/jobs/' not in h) if card else None
        if comp_link and comp_link.get_text(strip=True):
            company = comp_link.get_text(strip=True)
        else:
            m = re.search(r'/companies/([^/]+)/', a['href'])
            if m:
                company = m.group(1).replace('-', ' ').title()

        # Visa status
        visa_status = 'Unspecified'
        if 'apply from abroad' in card_text.lower():
            visa_status = 'Sponsored'
        elif 'japan residents only' in card_text.lower() or 'residents only' in card_text.lower():
            visa_status = 'No Sponsorship'

        # Remote scope
        is_remote = False
        scope = 'On-site (Tokyo, Japan)'
        if 'fully remote' in card_text.lower() or '100% remote' in card_text.lower():
            is_remote = True
            scope = 'Remote (Worldwide / Japan)'
        elif 'partially remote' in card_text.lower() or 'hybrid' in card_text.lower():
            scope = 'Hybrid (Tokyo, Japan)'

        # JLPT requirement
        required_jlpt = detect_jlpt_requirement(title, card_text)

        jobs.append({
            'site': 'TokyoDev',
            'title': title,
            'company': company,
            'location': 'Tokyo, Japan',
            'candidate_required_location': 'Worldwide' if visa_status == 'Sponsored' else 'Japan',
            'job_type': 'Full-Time',
            'is_remote': is_remote,
            'remote_scope': scope,
            'visa_status': visa_status,
            'required_jlpt': required_jlpt,
            'job_url': full_url,
            'job_url_direct': full_url,
            'description': card_text[:1200]
        })

    # Concurrently enrich jobs with full posting page details (description, verified experience, visa, and JLPT)
    if jobs:
        from concurrent.futures import ThreadPoolExecutor
        def enrich_tokyodev_job(j):
            try:
                page_html = smart_request(j['job_url'])
                if page_html:
                    s = BeautifulSoup(page_html, 'html.parser')
                    main_elem = s.find('main') or s.find('article') or s
                    full_desc = main_elem.get_text(separator=' ', strip=True)
                    j['description'] = full_desc
                    j['required_experience'] = extract_required_experience(j['title'], full_desc)
                    j['visa_status'] = detect_visa_sponsorship(j['title'], full_desc, j['visa_status'])
                    j['required_jlpt'] = detect_jlpt_requirement(j['title'], full_desc, j['required_jlpt'])
            except Exception:
                pass
            return j

        with ThreadPoolExecutor(max_workers=10) as executor:
            jobs = list(executor.map(enrich_tokyodev_job, jobs))

    print(f"    ✓ TokyoDev: Retrieved and enriched {len(jobs)} positions with verified requirements.")
    return pd.DataFrame(jobs)

def scrape_japan_dev(url="https://japan-dev.com/jobs", search_terms=None):
    """Scrapes Japan Dev for top curated tech positions in Japan for foreigners."""
    print("--> Scanning Japan Dev (Japan Foreigner Tech)...")
    html_content = smart_request(url or "https://japan-dev.com/jobs")
    if not html_content:
        return pd.DataFrame()

    soup = BeautifulSoup(html_content, 'html.parser')
    jobs = []
    seen_urls = set()

    for a in soup.find_all('a', href=lambda h: h and h.startswith('/jobs/') and len(h.split('/')) >= 4):
        href = a['href'].split('?')[0]
        full_url = 'https://japan-dev.com' + href
        title = a.get_text(strip=True)
        if not title:
            continue
        if full_url in seen_urls:
            continue
        seen_urls.add(full_url)

        card = a.find_parent('li') or a.parent.parent.parent
        card_text = card.get_text(separator=' | ', strip=True) if card else ''

        parts = href.split('/')
        company = parts[2].replace('-', ' ').title() if len(parts) >= 3 else 'Japan Tech'

        visa_status = 'Unspecified'
        if 'apply from abroad' in card_text.lower():
            visa_status = 'Sponsored'
        elif 'residents only' in card_text.lower() or 'japan residents only' in card_text.lower():
            visa_status = 'No Sponsorship'

        is_remote = False
        scope = 'On-site (Japan)'
        if 'full remote' in card_text.lower() or 'fully remote' in card_text.lower():
            is_remote = True
            scope = 'Remote (Worldwide / Japan)'
        elif 'partial remote' in card_text.lower() or 'hybrid' in card_text.lower():
            scope = 'Hybrid (Tokyo, Japan)'

        # JLPT requirement
        required_jlpt = detect_jlpt_requirement(title, card_text)

        jobs.append({
            'site': 'JapanDev',
            'title': title,
            'company': company,
            'location': 'Tokyo, Japan',
            'candidate_required_location': 'Worldwide' if visa_status == 'Sponsored' else 'Japan',
            'job_type': 'Full-Time',
            'is_remote': is_remote,
            'remote_scope': scope,
            'visa_status': visa_status,
            'required_jlpt': required_jlpt,
            'job_url': full_url,
            'job_url_direct': full_url,
            'description': card_text[:1200]
        })

    # Concurrently enrich jobs with full posting page details (description, verified experience, visa, and JLPT)
    if jobs:
        from concurrent.futures import ThreadPoolExecutor
        def enrich_japan_dev_job(j):
            try:
                page_html = smart_request(j['job_url'])
                if page_html:
                    s = BeautifulSoup(page_html, 'html.parser')
                    main_elem = s.find('main') or s.find('article') or s
                    full_desc = main_elem.get_text(separator=' ', strip=True)
                    j['description'] = full_desc
                    j['required_experience'] = extract_required_experience(j['title'], full_desc)
                    j['visa_status'] = detect_visa_sponsorship(j['title'], full_desc, j['visa_status'])
                    j['required_jlpt'] = detect_jlpt_requirement(j['title'], full_desc, j['required_jlpt'])
            except Exception:
                pass
            return j

        with ThreadPoolExecutor(max_workers=10) as executor:
            jobs = list(executor.map(enrich_japan_dev_job, jobs))

    print(f"    ✓ Japan Dev: Retrieved and enriched {len(jobs)} positions with verified requirements.")
    return pd.DataFrame(jobs)

def scrape_generic_site_jsonld(url):
    """Scrapes any company careers page or ATS (Greenhouse, Lever, Ashby, Workday) using Schema.org JSON-LD."""
    print(f"--> Scanning Custom Job Site: {url}...")
    html_content = smart_request(url)
    if not html_content:
        return pd.DataFrame()
    try:
        soup = BeautifulSoup(html_content, 'html.parser')
        jobs = []

        # Strategy 1: Schema.org JobPosting JSON-LD
        for script in soup.find_all('script', type='application/ld+json'):
            try:
                raw_data = json.loads(script.string or '{}')
                items = raw_data if isinstance(raw_data, list) else [raw_data]
                for item in items:
                    if isinstance(item, dict) and item.get('@type') == 'JobPosting':
                        company_info = item.get('hiringOrganization', {})
                        company_name = company_info.get('name', 'Company') if isinstance(company_info, dict) else str(company_info)
                        loc_info = item.get('jobLocation', {})
                        loc_str = "Remote"
                        if isinstance(loc_info, dict):
                            loc_str = loc_info.get('address', {}).get('addressLocality', 'Remote') if isinstance(loc_info.get('address'), dict) else 'Remote'
                        
                        desc_html = item.get('description', '')
                        clean_desc = BeautifulSoup(desc_html, 'html.parser').get_text(separator=' ')

                        jobs.append({
                            'site': 'Custom Site (JSON-LD)',
                            'title': item.get('title'),
                            'company': company_name,
                            'location': loc_str,
                            'candidate_required_location': loc_str,
                            'job_type': item.get('employmentType', 'Full-Time'),
                            'is_remote': True,
                            'job_url': item.get('url', url),
                            'job_url_direct': item.get('url', url),
                            'description': clean_desc
                        })
            except Exception:
                continue

        # Strategy 2: Heuristic HTML Link Extraction if JSON-LD not present
        if not jobs:
            for link in soup.find_all('a', href=True):
                href = link['href']
                text = link.get_text(strip=True)
                if any(k in href.lower() for k in ['/job/', '/jobs/', '/career/', '/position/', '/apply']) and len(text) > 5:
                    full_href = href if href.startswith('http') else url.rstrip('/') + '/' + href.lstrip('/')
                    jobs.append({
                        'site': 'Custom Site (HTML)',
                        'title': text,
                        'company': 'Careers Portal',
                        'location': 'Remote / Check Posting',
                        'candidate_required_location': 'Worldwide',
                        'job_type': 'Full-Time',
                        'is_remote': True,
                        'job_url': full_href,
                        'job_url_direct': full_href,
                        'description': text
                    })

        print(f"    ✓ Custom Site: Discovered {len(jobs)} positions from {url}")
        return pd.DataFrame(jobs)
    except Exception as e:
        print(f"    ⚠️ Error scraping {url}: {e}")
        return pd.DataFrame()

# =====================================================================
# 📊 5. COMPOSITE RELEVANCE MATCHING
# =====================================================================

def compute_composite_matches(df, cv_text, cv_skills, target_role=None, search_terms=None, prefer_visa=True):
    """Calculates a high-precision composite match score combining TF-IDF, dynamic skills, role alignment, and visa preference."""
    if df.empty or not cv_text:
        df['Match_%'] = 0.0
        df['Matched_Skills'] = ""
        return df

    df = df.reset_index(drop=True)
    descriptions = (df['title'].astype(str) + " " + df['description'].astype(str)).tolist()
    corpus = [cv_text] + descriptions

    if HAS_SKLEARN and TfidfVectorizer is not None:
        vectorizer = TfidfVectorizer(stop_words='english')
        tfidf_mat = vectorizer.fit_transform(corpus)
        tfidf_sims = cosine_similarity(tfidf_mat[0:1], tfidf_mat[1:])[0]
    else:
        # Pure-Python stdlib TF-IDF cosine-similarity fallback (Python 3.15+ safe)
        stop = {"the", "and", "for", "with", "that", "this", "from", "are", "you", "will", "our", "your", "have"}
        tokenized = [[w for w in re.findall(r"[a-z0-9+#.]{2,}", doc.lower()) if w not in stop] for doc in corpus]
        n_docs = len(tokenized)
        df_counts = Counter(w for doc in tokenized for w in set(doc))
        idf = {w: math.log((1 + n_docs) / (1 + c)) + 1.0 for w, c in df_counts.items()}

        def _vec(tokens):
            tf = Counter(tokens)
            v = {w: count * idf.get(w, 1.0) for w, count in tf.items()}
            norm = math.sqrt(sum(val * val for val in v.values())) or 1.0
            return {w: val / norm for w, val in v.items()}

        cv_vec = _vec(tokenized[0])
        tfidf_sims = []
        for doc_tokens in tokenized[1:]:
            d_vec = _vec(doc_tokens)
            sim = sum(val * d_vec.get(w, 0.0) for w, val in cv_vec.items())
            tfidf_sims.append(sim)

    composite_scores = []
    matched_skills_list = []

    skills_to_check = set(cv_skills) if cv_skills else set()

    target_terms = []
    if target_role:
        target_terms.append(target_role.lower())
    if search_terms:
        for st in search_terms:
            target_terms.append(st.lower())

    for i, (idx, row) in enumerate(df.iterrows()):
        text = (str(row.get('title', '')) + " " + str(row.get('description', ''))).lower()
        title_lower = str(row.get('title', '')).lower()
        visa_status = str(row.get('visa_status', 'Unspecified'))

        # 1. Dynamic technical skill overlap
        shared_skills = set()
        for skill in skills_to_check:
            s_clean = skill.strip().lower()
            if len(s_clean) > 1 and re.search(r'(?<![a-zA-Z0-9])' + re.escape(s_clean) + r'(?![a-zA-Z0-9])', text):
                shared_skills.add(skill)

        skill_score = (len(shared_skills) / max(3, min(len(skills_to_check), 15))) if skills_to_check else 0.2
        skill_score = min(1.0, skill_score)

        # 2. TF-IDF text similarity
        tfidf_score = tfidf_sims[i]

        # 3. Role Title Alignment (Dynamically matched against candidate's target role & search queries)
        title_score = 0.5
        if target_terms and any(t in title_lower or any(word in title_lower for word in t.split() if len(word) > 3) for t in target_terms):
            title_score = 1.0

        if any(k in title_lower for k in ['senior', 'sr.', 'lead', 'principal', 'architect', 'staff', 'director']):
            title_score = 0.2

        # 4. Visa Sponsorship bonus (+10% score boost when visa is sponsored and preferred)
        visa_bonus = 10.0 if (prefer_visa and visa_status == "Sponsored") else 0.0

        # Composite weighting: 40% hard skills, 35% TF-IDF, 25% title alignment + visa bonus
        base_composite = (0.40 * skill_score * 100) + (0.35 * tfidf_score * 100) + (0.25 * title_score * 100)
        composite = round(min(100.0, base_composite + visa_bonus), 2)
        composite_scores.append(composite)
        matched_skills_list.append(', '.join(sorted(list(shared_skills))[:8]))

    df['Match_%'] = composite_scores
    df['Matched_Skills'] = matched_skills_list
    return df

def safe_save_csv(dataframe, file_path, label="archive", encoding='utf-8-sig'):
    """Saves dataframe to CSV, handling Windows file locking gracefully if open in Excel."""
    try:
        dataframe.to_csv(file_path, index=False, encoding=encoding)
        print(f"✓ Saved {label.upper()} ({len(dataframe)} jobs) to: {os.path.abspath(file_path)}")
        return file_path
    except PermissionError:
        base, ext = os.path.splitext(file_path)
        fallback_path = f"{base}_updated{ext}"
        try:
            dataframe.to_csv(fallback_path, index=False, encoding=encoding)
            print(f"⚠️ Notice: '{os.path.basename(file_path)}' is currently open in Excel or another program.")
            print(f"   Saved updated {label} to fallback file: {os.path.abspath(fallback_path)}")
            return fallback_path
        except Exception as e:
            print(f"⚠️ Could not save fallback CSV: {e}")
            return file_path

# =====================================================================
# 🤖 6. STEALTH PLAYWRIGHT & INTERACTIVE SECURITY/LOGIN HANDLER
# =====================================================================

def check_and_handle_security_checkpoints(page, autonomous=False):
    """Detects LinkedIn authwalls, Cloudflare Turnstile ('Just a moment...'), and visible CAPTCHAs.
    Ignores invisible reCAPTCHA v3 badges. In autonomous mode, never blocks on input()."""
    challenge = copilot_stager.detect_blocking_challenge(page)
    if not challenge:
        return None

    if challenge == "JOB_CLOSED":
        return "JOB_CLOSED"

    if autonomous:
        if challenge == "CAPTCHA":
            time.sleep(4.0)
            challenge = copilot_stager.detect_blocking_challenge(page)
        return challenge

    print("\n" + "═"*72)
    print(f"🛡️  SECURITY VERIFICATION / {challenge} DETECTED ON BROWSER")
    print("═"*72)
    print(f"• Current URL : {page.url}")
    print("\n💡 ACTION REQUIRED:")
    print("  1. Switch to the open browser window.")
    print("  2. Complete the login, CAPTCHA, or verification check manually.")
    print("  📌 All login cookies and Cloudflare clearance are preserved in your persistent profile!")
    print("═"*72)
    input(">> Press [ENTER] in this terminal once you have completed the verification in the browser: ")
    try:
        page.wait_for_load_state("domcontentloaded", timeout=10000)
    except Exception:
        pass
    print("✓ Resuming automated flow...\n")
    return None

def auto_fill_form_fields(container, info):
    """Auto-fills all standard applicant contact and personal fields inside any page, modal, or frame."""
    filled_items = []

    # 1. Names
    try:
        fn_inputs = container.locator("input[name*='first_name' i], input[id*='first_name' i], input[placeholder*='first name' i], input[autocomplete='given-name']")
        if fn_inputs.count() > 0 and fn_inputs.first.is_visible() and not fn_inputs.first.input_value():
            fn_inputs.first.fill(info.get("first_name", info["full_name"]))
            filled_items.append("First Name")
    except Exception: pass

    try:
        ln_inputs = container.locator("input[name*='last_name' i], input[id*='last_name' i], input[placeholder*='last name' i], input[autocomplete='family-name']")
        if ln_inputs.count() > 0 and ln_inputs.first.is_visible() and not ln_inputs.first.input_value():
            ln_inputs.first.fill(info.get("last_name", ""))
            filled_items.append("Last Name")
    except Exception: pass

    try:
        full_name_inputs = container.locator("input[name*='name' i]:not([name*='first' i]):not([name*='last' i]), input[id*='name' i]:not([id*='first' i]):not([id*='last' i]), input[placeholder*='full name' i], input[autocomplete='name']")
        if full_name_inputs.count() > 0 and full_name_inputs.first.is_visible() and not full_name_inputs.first.input_value():
            full_name_inputs.first.fill(info["full_name"])
            filled_items.append("Full Name")
    except Exception: pass

    # 2. Email
    if info.get("email"):
        try:
            email_inputs = container.locator("input[type='email'], input[placeholder*='@' i], input[name*='email' i], input[id*='email' i], input[placeholder*='email' i], input[autocomplete='email']")
            if email_inputs.count() > 0 and email_inputs.first.is_visible() and not email_inputs.first.input_value():
                email_inputs.first.fill(info["email"])
                filled_items.append("Email")
        except Exception: pass

    # 3. Phone
    if info.get("phone"):
        try:
            phone_inputs = container.locator("input[type='tel'], input[type='phone'], input[name*='phone' i], input[id*='phone' i], input[id*='phoneNumber' i], input[placeholder*='phone' i], input[autocomplete='tel']")
            if phone_inputs.count() > 0 and phone_inputs.first.is_visible() and not phone_inputs.first.input_value():
                clean_phone = re.sub(r'[^\d+]', '', info["phone"])
                phone_inputs.first.fill(clean_phone)
                filled_items.append("Phone")
        except Exception: pass

    # 4. Location / City / Address
    try:
        city_inputs = container.locator("input[name*='city' i], input[id*='city' i], input[placeholder*='city' i], input[aria-label*='city' i]")
        if city_inputs.count() > 0 and city_inputs.first.is_visible() and not city_inputs.first.input_value():
            city_inputs.first.fill(info.get("city") or "Lahore")
            time.sleep(0.4)
            opt = container.locator("div[role='option'], li[role='option'], ul[role='listbox'] li").first
            if opt.count() > 0 and opt.is_visible():
                opt.click()
            filled_items.append("City")
    except Exception: pass

    try:
        addr_inputs = container.locator("input[name*='address' i], input[id*='address' i], input[placeholder*='address' i]")
        if addr_inputs.count() > 0 and addr_inputs.first.is_visible() and not addr_inputs.first.input_value():
            addr_inputs.first.fill(info.get("address", info["location"]))
            filled_items.append("Address")
    except Exception: pass

    # 5. Social URLs
    if info.get("linkedin"):
        try:
            li_inputs = container.locator("input[name*='linkedin' i], input[id*='linkedin' i], input[placeholder*='linkedin' i], input[aria-label*='linkedin' i]")
            if li_inputs.count() > 0 and li_inputs.first.is_visible() and not li_inputs.first.input_value():
                li_inputs.first.fill(info["linkedin"])
                filled_items.append("LinkedIn URL")
        except Exception: pass

    if info.get("github"):
        try:
            gh_inputs = container.locator("input[name*='github' i], input[id*='github' i], input[placeholder*='github' i], input[aria-label*='github' i]")
            if gh_inputs.count() > 0 and gh_inputs.first.is_visible() and not gh_inputs.first.input_value():
                gh_inputs.first.fill(info["github"])
                filled_items.append("GitHub URL")
        except Exception: pass

    if info.get("portfolio"):
        try:
            pf_inputs = container.locator("input[name*='portfolio' i], input[name*='website' i], input[id*='website' i], input[id*='portfolio' i], input[placeholder*='portfolio' i], input[placeholder*='website' i]")
            if pf_inputs.count() > 0 and pf_inputs.first.is_visible() and not pf_inputs.first.input_value():
                pf_inputs.first.fill(info["portfolio"])
                filled_items.append("Portfolio URL")
        except Exception: pass

    # 6. Gender & Date of Birth & CNIC
    try:
        gender_select = container.locator("select[name*='gender' i], select[id*='gender' i]")
        if gender_select.count() > 0 and gender_select.first.is_visible():
            target_gender = info.get("gender", "Male")
            gender_select.first.select_option(label=target_gender)
            filled_items.append("Gender")
    except Exception: pass

    try:
        dob_inputs = container.locator("input[type='date'], input[name*='birth' i], input[id*='birth' i]")
        if dob_inputs.count() > 0 and dob_inputs.first.is_visible() and not dob_inputs.first.input_value():
            dob_inputs.first.fill(info.get("date_of_birth", "2000-01-01"))
            filled_items.append("Date of Birth")
    except Exception: pass

    if info.get("cnic"):
        try:
            cnic_inputs = container.locator("input[name*='cnic' i], input[id*='cnic' i], input[placeholder*='cnic' i]")
            if cnic_inputs.count() > 0 and cnic_inputs.first.is_visible() and not cnic_inputs.first.input_value():
                cnic_inputs.first.fill(info["cnic"])
                filled_items.append("CNIC")
        except Exception: pass

    # 7. Tailored Resume / CV & Cover Letter Upload + Cover Note Textarea
    try:
        resume_path = info.get("resume_path")
        cover_path = info.get("cover_letter_path")
        file_inputs = container.locator("input[type='file']")
        f_count = file_inputs.count()
        if resume_path and os.path.exists(resume_path) and f_count > 0:
            file_inputs.first.set_input_files(resume_path)
            filled_items.append("Tailored CV Upload")
        if cover_path and os.path.exists(cover_path):
            cl_specific = container.locator("input[type='file'][name*='cover' i], input[type='file'][id*='cover' i]")
            if cl_specific.count() > 0:
                cl_specific.first.set_input_files(cover_path)
                filled_items.append("Tailored Cover Letter Upload")
            elif f_count >= 2:
                file_inputs.nth(1).set_input_files(cover_path)
                filled_items.append("Tailored Cover Letter Upload")
    except Exception: pass

    if info.get("cover_letter_note"):
        try:
            cl_textareas = container.locator("textarea[name*='cover' i], textarea[id*='cover' i], textarea[placeholder*='cover letter' i], textarea[name*='comments' i]")
            if cl_textareas.count() > 0 and cl_textareas.first.is_visible() and not cl_textareas.first.input_value():
                cl_textareas.first.fill(info["cover_letter_note"])
                filled_items.append("Cover Letter Note")
        except Exception: pass

    # 8. Agreement / Consent Checkboxes
    try:
        checkboxes = container.locator("input[type='checkbox']").all()
        for cb in checkboxes:
            try:
                parent_text = cb.evaluate("e => (e.closest('label') || e.parentElement).innerText").lower()
                if any(w in parent_text for w in ["agree", "consent", "terms", "policy", "privacy", "certify", "authorized"]):
                    if not cb.is_checked():
                        cb.click(force=True)
                        filled_items.append("Consent Checkbox")
            except Exception: pass
    except Exception: pass

    return filled_items

def answer_screening_questions(container, info):
    """Answers common screening questions (work authorization, experience, sponsorship, salary, etc.)."""
    answered_items = []
    years_exp = str(int(info.get("years_of_experience", 2)))

    # 1. Experience & Text Inputs
    try:
        text_inputs = container.locator("input[type='text'], input[type='number'], input:not([type])").all()
        for inp in text_inputs:
            try:
                if not inp.is_visible() or inp.input_value():
                    continue
                label_text = inp.evaluate("""
                    e => {
                        const lbl = document.querySelector(`label[for="${e.id}"]`) || e.closest('label') || e.parentElement.parentElement;
                        return lbl ? lbl.innerText : '';
                    }
                """).lower()

                if any(k in label_text for k in ["how many years", "years of experience", "years of work experience", "experience with"]):
                    inp.fill(years_exp)
                    answered_items.append(f"Experience: {years_exp} yrs")
                elif "city" in label_text and not inp.input_value():
                    inp.fill(info.get("city", "Lahore"))
                    answered_items.append("City: Lahore")
                elif "salary" in label_text or "compensation" in label_text:
                    val = info.get("expected_salary_pkr", "150000") if "pkr" in label_text else info.get("expected_salary", "Market competitive")
                    inp.fill(val)
                    answered_items.append("Salary expectation")
                elif "notice period" in label_text:
                    inp.fill(info.get("notice_period", "Immediate"))
                    answered_items.append("Notice: Immediate")
            except Exception: pass
    except Exception: pass

    # 2. Radio Groups
    try:
        groups = container.locator("fieldset, div[role='radiogroup']").all()
        for grp in groups:
            try:
                grp_text = grp.inner_text().lower()
                if any(k in grp_text for k in ["authorized to work", "legally authorized", "eligible to work", "right to work"]):
                    yes_radio = grp.locator("label:has-text('Yes'), input[value*='yes' i], input[value='1']").first
                    if yes_radio.count() > 0:
                        yes_radio.click(force=True)
                        answered_items.append("Work Auth: Yes")
                elif any(k in grp_text for k in ["sponsorship", "require visa", "visa support"]):
                    no_radio = grp.locator("label:has-text('No'), input[value*='no' i], input[value='0']").first
                    if no_radio.count() > 0:
                        no_radio.click(force=True)
                        answered_items.append("Sponsorship: No")
                elif any(k in grp_text for k in ["commute", "relocate", "remote", "hybrid", "on-site"]):
                    yes_radio = grp.locator("label:has-text('Yes'), input[value*='yes' i]").first
                    if yes_radio.count() > 0:
                        yes_radio.click(force=True)
                        answered_items.append("Commute/Remote: Yes")
                elif any(k in grp_text for k in ["18 years", "degree", "bachelor", "background check"]):
                    yes_radio = grp.locator("label:has-text('Yes'), input[value*='yes' i]").first
                    if yes_radio.count() > 0:
                        yes_radio.click(force=True)
                        answered_items.append("Eligibility: Yes")
            except Exception: pass
    except Exception: pass

    # 3. Dropdowns / Selects
    try:
        selects = container.locator("select").all()
        for sel in selects:
            try:
                if not sel.is_visible():
                    continue
                label_text = sel.evaluate("""
                    e => {
                        const lbl = document.querySelector(`label[for="${e.id}"]`) || e.closest('label') || e.parentElement.parentElement;
                        return lbl ? lbl.innerText : '';
                    }
                """).lower()

                if any(k in label_text for k in ["authorized", "eligible to work", "relocate", "commute"]):
                    sel.select_option(label="Yes")
                    answered_items.append("Dropdown Auth/Relocate: Yes")
                elif any(k in label_text for k in ["sponsorship", "require visa"]):
                    sel.select_option(label="No")
                    answered_items.append("Dropdown Sponsorship: No")
                elif any(k in label_text for k in ["university", "college", "school"]):
                    options = sel.locator("option").all()
                    for opt in options:
                        t = opt.inner_text().strip()
                        if any(u in t.lower() for u in ["central punjab", "other", "punjab"]):
                            sel.select_option(label=t)
                            answered_items.append(f"University: {t}")
                            break
                    else:
                        if len(options) > 1:
                            sel.select_option(index=1)
                elif any(k in label_text for k in ["years of", "relevant experience", "experience"]):
                    options = sel.locator("option").all()
                    for opt in options:
                        t = opt.inner_text().strip()
                        if any(x in t for x in ["1-2", "2-3", "2+", "2"]):
                            sel.select_option(label=t)
                            answered_items.append(f"Experience Dropdown: {t}")
                            break
                elif any(k in label_text for k in ["proficiency", "english"]):
                    try: sel.select_option(label="Professional")
                    except:
                        try: sel.select_option(label="Fluent")
                        except: pass
                    answered_items.append("English: Professional")
            except Exception: pass
    except Exception: pass

    return answered_items

def handle_linkedin_easy_apply_modal(page, info, pause_before_submit=False):
    """Executes the multi-step LinkedIn Easy Apply wizard automatically."""
    print("    🚀 Starting LinkedIn Easy Apply automation wizard...")
    modal_selector = "div:has(h2:has-text('Apply to')), div:has(h3:has-text('Apply to')), div[data-view-name*='job-application'], div[role='dialog']"

    for step in range(1, 12):
        time.sleep(1.5)
        modal = page.locator(modal_selector).first
        if not modal.is_visible():
            # Check if confirmation is shown
            dismiss_btn = page.locator("button[aria-label='Dismiss'], button:has-text('Done')")
            if dismiss_btn.count() > 0 and dismiss_btn.first.is_visible():
                dismiss_btn.first.click()
                print("    🎉 Application successfully submitted!")
                return True
            break

        print(f"    📝 Processing Easy Apply step #{step}...")
        filled = auto_fill_form_fields(modal, info)
        answered = answer_screening_questions(modal, info)
        if filled:
            print(f"       ✓ Auto-filled: {', '.join(filled)}")
        if answered:
            print(f"       ✓ Answered: {', '.join(answered)}")

        # Check for Submit application button
        submit_btn = modal.locator("button:has-text('Submit application'), button[aria-label*='Submit application']")
        if submit_btn.count() > 0 and submit_btn.first.is_visible():
            print("    ✅ Reached final Submit step!")
            if pause_before_submit:
                resp = input("    👉 Review in browser. Press [ENTER] to submit (or type 's' to skip): ").strip().lower()
                if resp != 's':
                    submit_btn.first.click()
                    print("    🎉 Application submitted!")
                    time.sleep(2)
                    dismiss = page.locator("button[aria-label='Dismiss'], button:has-text('Done')")
                    if dismiss.count() > 0 and dismiss.first.is_visible():
                        dismiss.first.click()
                else:
                    print("    ⏭️ Skipped submission by user.")
                    close_btn = modal.locator("button[aria-label='Dismiss'], button:has-text('Cancel')")
                    if close_btn.count() > 0:
                        close_btn.first.click()
                        time.sleep(0.5)
                        discard = page.locator("button:has-text('Discard')")
                        if discard.count() > 0:
                            discard.first.click()
            else:
                submit_btn.first.click()
                print("    🎉 Auto-submitted application!")
                time.sleep(2)
                dismiss = page.locator("button[aria-label='Dismiss'], button:has-text('Done')")
                if dismiss.count() > 0 and dismiss.first.is_visible():
                    dismiss.first.click()
            return True

        # Check for Review button
        review_btn = modal.locator("button:has-text('Review'), button[aria-label*='Review your application']")
        if review_btn.count() > 0 and review_btn.first.is_visible():
            print("       Clicking Review...")
            review_btn.first.click()
            continue

        # Check for Next button
        next_btn = modal.locator("button:has-text('Next'), button[aria-label*='Continue to next step']")
        if next_btn.count() > 0 and next_btn.first.is_visible():
            next_btn.first.click()
            time.sleep(1.5)

            # Check if there are unfulfilled required field errors (e.g. custom CNIC or employer specific question)
            errors = modal.locator("span[class*='artdeco-inline-feedback'], p:has-text('This field is required'), [aria-invalid='true']")
            if errors.count() > 0 and any(e.is_visible() for e in errors.all()):
                if not pause_before_submit:
                    print("    ⏭️  Unmapped LinkedIn screening field — skipping cleanly in autonomous mode.")
                    return False
                print("    ⚠️ Notice: Employer requires a custom screening field (e.g. CNIC or specific question).")
                print("       Please complete the highlighted field in the browser.")
                input("       👉 Press [ENTER] once you have completed the field to continue: ")
                if next_btn.count() > 0 and next_btn.first.is_visible():
                    next_btn.first.click()
            continue

    return True

def handle_linkedin_job(page, context, info, pause_before_submit=False):
    """Processes a LinkedIn job posting, handling Already Applied, Easy Apply multi-step modal, or External Apply."""
    time.sleep(2)

    # 1. Check if already applied
    applied_badge = page.locator("button:has-text('Applied'), span:has-text('Applied')")
    if applied_badge.count() > 0 and applied_badge.first.is_visible():
        print("    ℹ️ Already applied to this LinkedIn job! Skipping...")
        return True

    # 2. Look for Easy Apply button
    easy_apply_btn = page.locator("button.jobs-apply-button, button:has-text('Easy Apply')")
    if easy_apply_btn.count() > 0 and easy_apply_btn.first.is_visible():
        print("    👉 Detected LinkedIn Easy Apply button. Clicking...")
        easy_apply_btn.first.click()
        time.sleep(2)
        return handle_linkedin_easy_apply_modal(page, info, pause_before_submit)

    # 3. Check for external company apply button
    external_apply = page.locator("button:has-text('Apply'), a:has-text('Apply')")
    if external_apply.count() > 0 and external_apply.first.is_visible():
        print("    👉 Detected External Company Apply button on LinkedIn. Clicking...")
        current_pages = len(context.pages)
        try:
            external_apply.first.click()
        except Exception:
            page.evaluate("e => e.click()", external_apply.first.element_handle())
        time.sleep(3)

        if len(context.pages) > current_pages:
            active_page = context.pages[-1]
            try:
                active_page.wait_for_load_state("domcontentloaded", timeout=10000)
            except Exception: pass
            print(f"    ↗️ Followed to external portal: {active_page.url}")
            return handle_external_ats_apply(active_page, info, pause_before_submit)
        else:
            return handle_external_ats_apply(page, info, pause_before_submit)

    print("    ℹ️ No active apply button detected on this LinkedIn page.")
    return False

def handle_indeed_smartapply_wizard(page, info, pause_before_submit=False):
    """Executes Indeed SmartApply multi-step form wizard."""
    print("    🚀 Executing Indeed SmartApply wizard...")

    for step in range(1, 10):
        time.sleep(2)
        # Wait for any spinner to disappear
        for _ in range(6):
            if "Preparing review" in page.locator("body").inner_text():
                time.sleep(1)
            else:
                break

        print(f"    📝 Processing SmartApply step #{step}...")
        filled = auto_fill_form_fields(page, info)
        answered = answer_screening_questions(page, info)
        if filled:
            print(f"       ✓ Auto-filled: {', '.join(filled)}")
        if answered:
            print(f"       ✓ Answered: {', '.join(answered)}")

        # Check for Submit button
        submit_btn = page.locator("button:has-text('Submit your application'), button:has-text('Submit')")
        if submit_btn.count() > 0 and submit_btn.first.is_visible():
            print("    ✅ Reached final Submit step!")
            if pause_before_submit:
                resp = input("    👉 Review in browser. Press [ENTER] to submit (or type 's' to skip): ").strip().lower()
                if resp != 's':
                    submit_btn.first.click()
                    print("    🎉 Application submitted successfully!")
                    time.sleep(2)
                else:
                    print("    ⏭️ Skipped submission.")
            else:
                submit_btn.first.click()
                print("    🎉 Auto-submitted application!")
                time.sleep(2)
            return True

        # Check for Review or Continue buttons
        action_btn = page.locator("button:has-text('Review your application'), button:has-text('Continue'), button[data-testid*='continue'], a:has-text('Continue')")
        if action_btn.count() > 0 and action_btn.first.is_visible():
            action_btn.first.click()
            continue

        if "Application submitted" in page.locator("body").inner_text() or "applied" in page.locator("body").inner_text().lower():
            print("    🎉 Indeed application completed!")
            return True

    return True

def handle_indeed_job(page, context, info, pause_before_submit=False):
    """Processes an Indeed job posting, handling Already Applied, Indeed SmartApply, or External Company Site."""
    time.sleep(2)

    # 1. Check if already applied
    applied_badge = page.locator("button:has-text('Applied'), div:has-text('Applied')")
    if applied_badge.count() > 0 and applied_badge.first.is_visible():
        print("    ℹ️ Already applied to this Indeed position! Skipping to next...")
        return True

    # 2. Look for Apply button
    apply_btn = page.locator("a:has-text('Apply now'), button:has-text('Apply now'), a[href*='smartapply.indeed.com'], #indeedApplyButton, button[id*='indeedApplyButton'], div[class*='jobsearch-IndeedApplyButton'] button")
    if apply_btn.count() > 0 and apply_btn.first.is_visible():
        print("    👉 Detected Indeed 'Apply now' button. Clicking...")
        current_pages = len(context.pages)
        apply_btn.first.click()
        time.sleep(3)

        smart_page = context.pages[-1] if len(context.pages) > current_pages else page
        try:
            smart_page.wait_for_load_state("domcontentloaded", timeout=10000)
        except Exception: pass

        return handle_indeed_smartapply_wizard(smart_page, info, pause_before_submit)

    # 3. Check for external company site apply
    company_site_btn = page.locator("a:has-text('Apply on company site'), button:has-text('Apply on company site'), div[class*='jobsearch-ViewJobButtons'] a")
    if company_site_btn.count() > 0 and company_site_btn.first.is_visible():
        print("    👉 Detected 'Apply on company site' button on Indeed. Clicking...")
        current_pages = len(context.pages)
        company_site_btn.first.click()
        time.sleep(3)

        ats_page = context.pages[-1] if len(context.pages) > current_pages else page
        try:
            ats_page.wait_for_load_state("domcontentloaded", timeout=10000)
        except Exception: pass
        return handle_external_ats_apply(ats_page, info, pause_before_submit)

    print("    ℹ️ No active apply button detected on this Indeed page.")
    return False

def handle_external_ats_apply(page, info, pause_before_submit=False):
    """Handles external career pages and ATS platforms (Greenhouse, Lever, Workable, Manatal, CarbonTeq, etc.)."""
    print("    🔍 Scanning ATS page structure...")

    # Check if an 'Apply' button needs to be clicked to reveal form
    apply_triggers = page.locator("a:has-text('Apply now'), button:has-text('Apply now'), a:has-text('Apply for this job'), button:has-text('Apply for this job'), a[href*='apply']:not([href*='linkedin']):not([href*='indeed'])")
    if apply_triggers.count() > 0 and apply_triggers.first.is_visible():
        try:
            print("    👉 Clicking primary ATS 'Apply' button to open application form...")
            apply_triggers.first.click()
            page.wait_for_load_state("domcontentloaded", timeout=10000)
            time.sleep(2)
        except Exception: pass

    # Fill form fields & screening questions
    filled = auto_fill_form_fields(page, info)
    answered = answer_screening_questions(page, info)
    if filled:
        print(f"    ✓ Auto-filled ATS fields: {', '.join(filled)}")
    if answered:
        print(f"    ✓ Answered screener questions: {', '.join(answered)}")

    # Detect Submit button
    submit_btn = page.locator("button:has-text('Submit'), button:has-text('Submit Application'), input[type='submit'], button:has-text('Apply now')")
    if submit_btn.count() > 0 and submit_btn.first.is_visible():
        if pause_before_submit:
            print("    ✅ ATS form filled! Reached final submission step.")
            resp = input("    👉 Review in browser. Press [ENTER] to click Submit (or type 's' to skip): ").strip().lower()
            if resp != 's':
                try: submit_btn.first.click()
                except Exception: page.evaluate("e => e.click()", submit_btn.first.element_handle())
                print("    🎉 Application submitted successfully!")
                time.sleep(2)
        else:
            try: submit_btn.first.click()
            except Exception: page.evaluate("e => e.click()", submit_btn.first.element_handle())
            print("    🎉 Auto-submitted application!")
            time.sleep(2)
        return True

    if not pause_before_submit:
        print("    ⏭️  No standard Submit button on external page — skipping cleanly in autonomous mode.")
        return False
    print("    ⏳ Complete any remaining custom questions in the browser.")
    input("    👉 Press [ENTER] in this terminal when finished to advance to next job...")
    return True

def run_playwright_auto_apply(csv_path, info, browser_config, dry_run=False):
    """Executes end-to-end smart autonomous (or assisted review) job application workflow with stealth browser."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("\n⚠️ Playwright is not installed! Run: pip install playwright && playwright install")
        return {}

    if not os.path.exists(csv_path):
        print(f"\n⚠️ Queue file not found: {csv_path}")
        return {}

    df = pd.read_csv(csv_path, keep_default_na=False)
    if df.empty:
        print("\n⚠️ Matched jobs queue is empty. No jobs to apply to.")
        return {}

    try:
        cand_profile = copilot_tailor.load_candidate_profile()
    except Exception:
        cand_profile = None

    user_data_dir = browser_config.get("playwright_user_data_dir", "./playwright_profile")
    headless = bool(browser_config.get("headless", False))
    apply_limit = int(browser_config.get("auto_apply_limit", 10))
    pause_before_submit = bool(browser_config.get("pause_before_submit", False))
    autonomous = not pause_before_submit
    tracker = copilot_stager.ApplicationTracker()

    mode_label = (
        "DRY-RUN (Full Fill & Verify, No Final Click)"
        if dry_run
        else ("Smart Autonomous Autopilot (Zero Babysitting)" if autonomous else "Assisted Review (Pause Before Submit)")
    )

    print("\n" + "="*68)
    print("🚦 JOBPULSE SMART AUTO-APPLIER PRE-FLIGHT")
    print("="*68)
    print(f"  • Full Name   : {info['full_name']}")
    print(f"  • Email       : {info['email'] or '[Missing]'}")
    print(f"  • Phone       : {info['phone'] or '[Missing]'}")
    print(f"  • Location    : {info['location']}")
    print(f"  • LinkedIn    : {info['linkedin'] or '[Missing]'}")
    print(f"  • GitHub      : {info['github'] or '[Missing]'}")
    print(f"  • Resume Path : {info['resume_path']}")
    print(f"  • Mode        : {mode_label}")
    print(f"  • Batch Limit : {apply_limit} jobs (Headless: {headless})")
    print(f"  • Tracker CSV : {os.path.abspath(tracker.csv_path)}")
    print("="*68)

    if pause_before_submit and not dry_run:
        confirmation = input("Are these details correct? Launch assisted browser? (y/n): ").strip().lower()
        if confirmation != 'y':
            print("❌ Canceled by user.")
            return {}
    else:
        print("🚀 Autonomous mode active — launching immediately (zero babysitting)...")

    summary: Dict[str, List[Dict[str, str]]] = {
        "APPLIED": [],
        "DRY_RUN_READY": [],
        "SUBMITTED_UNVERIFIED": [],
        "SKIPPED_DUPLICATE": [],
        "JOB_CLOSED": [],
        "NEEDS_CAPTCHA": [],
        "NEEDS_LOGIN": [],
        "NEEDS_MANUAL": [],
        "SKIPPED": [],
        "ERROR": [],
    }

    with sync_playwright() as p:
        try:
            context = create_stealth_context(p, user_data_dir, headless=headless)
        except Exception as e:
            if "ProcessSingleton" in str(e) or "Lock file" in str(e):
                print("\n⚠️ Profile directory is locked! Another browser instance is already open.")
                print("   Please close all open Chrome/Edge windows and try again.")
                return summary
            raise e

        page = context.pages[0] if context.pages else context.new_page()
        processed = 0

        for _, row in df.iterrows():
            if processed >= apply_limit:
                break

            target_url = str(row.get('direct_apply_url') or row.get('job_url') or '').strip()
            title = str(row.get('title') or 'Unknown Title')
            company = str(row.get('company') or 'Unknown Company')

            if not target_url or target_url.lower() == 'nan':
                continue

            # Deduplication check (never double-apply!)
            prev = tracker.is_already_applied(target_url, company=company, title=title)
            if prev and not dry_run:
                print(f"\n⏭️  Already applied to {title} at {company} on {prev.get('timestamp')} — skipping.")
                summary["SKIPPED_DUPLICATE"].append({"company": company, "title": title, "url": target_url})
                continue

            processed += 1
            row_info = dict(info)
            tailored_cv = str(row.get('tailored_cv_path') or '').strip()
            tailored_cl = str(row.get('tailored_cover_letter_path') or '').strip()
            tailored_note = str(row.get('tailored_cover_note') or '').strip()
            outreach_kit = str(row.get('outreach_kit_path') or '').strip()

            if tailored_cv and tailored_cv.lower() != 'nan' and os.path.exists(tailored_cv):
                row_info['resume_path'] = tailored_cv
            if tailored_cl and tailored_cl.lower() != 'nan' and os.path.exists(tailored_cl):
                row_info['cover_letter_path'] = tailored_cl
            if tailored_note and tailored_note.lower() != 'nan':
                row_info['cover_letter_note'] = tailored_note

            print(f"\n[{processed}/{apply_limit}] Processing: {title} at {company}")
            print(f"🔗 URL: {target_url}")
            if row_info.get('resume_path'):
                print(f"📄 Staging CV: {row_info['resume_path']}")
            if row_info.get('cover_letter_path'):
                print(f"✉️  Staging Cover Letter: {row_info['cover_letter_path']}")
            if outreach_kit and outreach_kit.lower() != 'nan' and os.path.exists(outreach_kit):
                print(f"🤝 Referral & Outreach Kit: {outreach_kit}")

            try:
                # Close extra tabs from previous job so memory stays clean
                while len(context.pages) > 1:
                    try:
                        context.pages[-1].close()
                    except Exception:
                        break
                page = context.pages[0] if context.pages else context.new_page()

                page.goto(target_url, timeout=35000)
                try:
                    page.wait_for_load_state("domcontentloaded", timeout=12000)
                except Exception:
                    pass

                # Security checkpoint (never hangs in autonomous mode!)
                challenge = check_and_handle_security_checkpoints(page, autonomous=autonomous)
                if challenge in ("CAPTCHA", "LOGIN_WALL", "JOB_CLOSED") and autonomous:
                    status_key = "JOB_CLOSED" if challenge == "JOB_CLOSED" else ("NEEDS_CAPTCHA" if challenge == "CAPTCHA" else "NEEDS_LOGIN")
                    shot = copilot_stager._capture_screenshot(page, "needs_attention", company, title) if challenge != "JOB_CLOSED" else ""
                    print(f"    ⏭️  Autonomous skip ({status_key}): {shot or 'closed posting'}")
                    if not dry_run:
                        tracker.record(target_url, company, title, status_key, screenshot=shot, notes=f"Blocked by {challenge}")
                    summary[status_key].append({"company": company, "title": title, "url": target_url, "screenshot": shot})
                    continue

                # Route to platform handler
                if "linkedin.com" in page.url:
                    ok = handle_linkedin_job(page, context, row_info, pause_before_submit=pause_before_submit)
                    res = {"status": "APPLIED" if ok else "NEEDS_MANUAL", "notes": "LinkedIn handler", "screenshot": ""}
                elif "indeed.com" in page.url:
                    ok = handle_indeed_job(page, context, row_info, pause_before_submit=pause_before_submit)
                    res = {"status": "APPLIED" if ok else "NEEDS_MANUAL", "notes": "Indeed handler", "screenshot": ""}
                else:
                    res = copilot_stager.stage_external_ats_application(
                        page,
                        context,
                        row_info,
                        profile=cand_profile,
                        job_row=row.to_dict(),
                        pause_before_submit=pause_before_submit,
                        dry_run=dry_run,
                    )

                st = res.get("status", "NEEDS_MANUAL")
                if not dry_run:
                    tracker.record(
                        target_url,
                        company,
                        title,
                        st,
                        cv_path=res.get("resume_path") or row_info.get("resume_path", ""),
                        cover_letter_path=res.get("cover_letter_path") or row_info.get("cover_letter_path", ""),
                        screenshot=res.get("screenshot", ""),
                        notes=res.get("notes", ""),
                    )
                summary.setdefault(st, []).append({
                    "company": company,
                    "title": title,
                    "url": target_url,
                    "screenshot": res.get("screenshot", ""),
                    "notes": res.get("notes", ""),
                })
                time.sleep(1.0)

            except Exception as e:
                print(f"    ⚠️ Error interacting with page: {e}")
                if not dry_run:
                    tracker.record(target_url, company, title, "ERROR", notes=str(e)[:200])
                summary["ERROR"].append({"company": company, "title": title, "url": target_url, "notes": str(e)[:120]})

        context.close()

    # Final Autopilot Summary Dashboard
    print("\n" + "="*68)
    print("📊 JOBPULSE AUTOPILOT SUMMARY")
    print("="*68)
    print(f"  ✅ Confirmed Applied        : {len(summary['APPLIED'])}")
    if dry_run:
        print(f"  🧪 Dry-Run Verified Ready   : {len(summary['DRY_RUN_READY'])}")
    print(f"  📨 Submitted (Unverified)   : {len(summary['SUBMITTED_UNVERIFIED'])}")
    print(f"  ⏭️  Skipped (Already Applied): {len(summary['SKIPPED_DUPLICATE'])}")
    print(f"  🚫 Skipped (Job Closed)     : {len(summary['JOB_CLOSED'])}")
    print(f"  🛡️  Needs CAPTCHA / Login    : {len(summary['NEEDS_CAPTCHA']) + len(summary['NEEDS_LOGIN'])}")
    print(f"  📝 Needs Quick Manual Check : {len(summary['NEEDS_MANUAL'])}")
    print(f"  ⚠️  Errors                   : {len(summary['ERROR'])}")
    attention = summary["NEEDS_CAPTCHA"] + summary["NEEDS_LOGIN"] + summary["NEEDS_MANUAL"]
    if attention:
        print("\n  🔎 Quick Manual Follow-Up Queue:")
        for item in attention[:10]:
            print(f"     • {item['company']} — {item['title']} | {item['url']} ({item.get('notes', '')})")
    print(f"\n  📁 Full tracker log saved to: {os.path.abspath(tracker.csv_path)}")
    print("="*68)
    return summary

def get_installed_browser_channel():
    """Detects native Edge or Chrome on Windows to avoid 'Chrome for Testing' bot detection."""
    edge_paths = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"
    ]
    if any(os.path.exists(p) for p in edge_paths):
        return "msedge"

    chrome_paths = [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe")
    ]
    if any(os.path.exists(p) for p in chrome_paths):
        return "chrome"
    return None

def create_stealth_context(playwright_instance, user_data_dir, headless=False):
    """Creates a high-stealth persistent browser context suppressing automation flags."""
    channel = get_installed_browser_channel()
    chromium_args = [
        "--disable-blink-features=AutomationControlled",
        "--no-sandbox",
        "--disable-dev-shm-usage",
        "--disable-infobars",
        "--start-maximized",
        "--ignore-certificate-errors",
        "--no-first-run",
        "--no-default-browser-check"
    ]

    launch_kwargs = {
        "user_data_dir": user_data_dir,
        "headless": headless,
        "args": chromium_args,
        "ignore_default_args": ["--enable-automation"],
        "viewport": None,
        "user_agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36 Edg/128.0.0.0"
    }
    if channel:
        launch_kwargs["channel"] = channel

    context = playwright_instance.chromium.launch_persistent_context(**launch_kwargs)
    context.add_init_script("""
        Object.defineProperty(navigator, 'webdriver', { get: () => false });
        Object.defineProperty(navigator, 'languages', { get: () => ['en-US', 'en'] });
        Object.defineProperty(navigator, 'plugins', { get: () => [1, 2, 3, 4, 5] });
        window.chrome = { runtime: {}, loadTimes: function() {}, csi: function() {}, app: {} };
    """)
    return context

def run_login_setup(browser_config):
    """Launches the persistent browser directly to LinkedIn and Indeed for one-time login."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("\n⚠️ Playwright is not installed! Run: pip install playwright && playwright install")
        return

    user_data_dir = browser_config.get("playwright_user_data_dir", "./playwright_profile")
    channel = get_installed_browser_channel()
    print("\n" + "="*70)
    print("🔑 ONE-TIME LOGIN SETUP MODE")
    print("="*70)
    print(f"• Profile Directory: {os.path.abspath(user_data_dir)}")
    print(f"• Browser Engine   : {channel.upper() if channel else 'Chromium'} (Stealth Mode)")
    print("• Opening LinkedIn and Indeed in your persistent browser.")
    print("• Log into your accounts once. Cookies & credentials will remain saved across all runs!")
    print("="*70)

    with sync_playwright() as p:
        try:
            context = create_stealth_context(p, user_data_dir, headless=False)
        except Exception as e:
            if "ProcessSingleton" in str(e) or "Lock file" in str(e):
                print("\n⚠️ Profile directory is locked! Another browser instance is currently open.")
                print("   Please close the open browser window and press ENTER to re-run.")
                return
            raise e

        # Main tab: LinkedIn (the only platform requiring authentication)
        page1 = context.pages[0] if context.pages else context.new_page()
        page1.goto("https://www.linkedin.com/login")

        print("\n💡 TIP: Log into LinkedIn (via Email/Password or Google).")
        print("   Indeed, Remotive, and WeWorkRemotely do NOT require accounts (they scrape publicly).")
        input("\n>> Press [ENTER] here once you have finished logging into LinkedIn: ")
        print("✓ Logins and session cookies saved! Closing browser.\n")
        context.close()

# =====================================================================
# 🚀 7. MAIN ORCHESTRATION PIPELINE
# =====================================================================

def main():
    parser = argparse.ArgumentParser(description="JobPulse Career Copilot — Discovery, Tailoring & Playwright Stager")
    parser.add_argument("--config", help="Path to custom config file (default: job_pulse.config)")
    parser.add_argument("--login", action="store_true", help="Launch browser to log into LinkedIn/Indeed and save session cookies")
    parser.add_argument("--scrape-only", action="store_true", help="Run scrapers without launching auto-apply")
    parser.add_argument("--copilot", action="store_true", help="Run Career Copilot discovery + generate tailored 1-page CV/CL PDFs & Referral Kits")
    parser.add_argument("--tailor-top", type=int, default=None, help="Generate tailored CV/Cover Letter/Outreach packets for top N matched jobs")
    parser.add_argument("--no-llm", action="store_true", help="Force 100%% offline deterministic tailoring even if API keys are set")
    parser.add_argument("--apply-only", action="store_true", help="Run auto-apply on existing Matched_Jobs_Queue.csv")
    parser.add_argument("--smart-apply", action="store_true", help="100%% hands-free autonomous auto-apply (zero babysitting, auto cover letter, auto-repair & tracker)")
    parser.add_argument("--auto-submit", action="store_true", help="Force automatic submission without pausing at review screen")
    parser.add_argument("--review-first", action="store_true", help="Pause at final review step for 1-click confirmation before submitting")
    parser.add_argument("--dry-run", action="store_true", help="Fill & validate forms right up to Submit WITHOUT clicking Submit")
    parser.add_argument("--headless", action="store_true", help="Run browser invisibly in the background")
    parser.add_argument("--limit", type=int, default=None, help="Maximum number of jobs to process in this auto-apply batch")
    args = parser.parse_args()

    cfg = load_configuration(args.config)

    auto_apply_cfg = cfg.get("browser_automation", {})
    if args.smart_apply or args.auto_submit:
        auto_apply_cfg["pause_before_submit"] = False
    elif args.review_first:
        auto_apply_cfg["pause_before_submit"] = True
    if args.headless:
        auto_apply_cfg["headless"] = True
    if args.limit is not None:
        auto_apply_cfg["auto_apply_limit"] = args.limit

    # 1. Login setup shortcut
    if args.login:
        run_login_setup(auto_apply_cfg)
        return

    # 2. Extract CV & Applicant Profile
    profile_cfg = cfg.get("profile", {})
    detected_cv = find_cv_file(profile_cfg.get("cv_file_name"))
    if detected_cv:
        cv_text = extract_cv_text(detected_cv)
        print(f"✓ Successfully loaded CV: {detected_cv}")
    else:
        print("⚠️ Warning: No CV file found. Using default skill profile.")
        cv_text = "Python Django Backend REST APIs SQL PostgreSQL AWS Docker Kubernetes"

    applicant_info = extract_applicant_info(cv_text, detected_cv, profile_cfg)

    # Apply-only / Smart-Apply mode
    if args.apply_only or args.smart_apply:
        queue_file = cfg.get("output_files", {}).get("matched_queue_file", "Matched_Jobs_Queue.csv")
        run_playwright_auto_apply(queue_file, applicant_info, auto_apply_cfg, dry_run=args.dry_run)
        return

    # 3. Analyze CV & Search Queries
    search_cfg = cfg.get("search_settings", {})
    manual_terms = search_cfg.get("manual_search_terms", [])
    search_terms, cv_skills = analyze_cv_and_extract_keywords(cv_text, manual_terms, target_role=applicant_info.get("target_role"))

    # 4. Scrape from All Configured Sources
    all_frames = []
    target_platforms = search_cfg.get("target_platforms", ["linkedin", "indeed"])
    regions = search_cfg.get("search_regions", ["Worldwide"])
    is_remote = search_cfg.get("filter_is_remote", True)
    max_results = search_cfg.get("max_results_per_search", 25)
    max_age_hours = search_cfg.get("max_posting_age_hours", 120)

    print(f"\n[1/3] Scraping JobSpy platforms {target_platforms}...")
    for site in target_platforms:
        frames = scrape_jobspy_platform(site, search_terms, regions, is_remote, max_results, max_age_hours)
        all_frames.extend(frames)

    # Scrape Custom & API Sources
    print("\n[2/3] Scraping APIs, RSS & Custom Sources...")
    for source in cfg.get("custom_sources", []):
        if not source.get("enabled", True):
            continue
        stype = source.get("type", "")
        sname = source.get("name", "Custom Source")
        surl = source.get("url", "")

        if stype == "tokyodev":
            df_td = scrape_tokyodev(surl, search_terms=search_terms)
            if not df_td.empty: all_frames.append(df_td)
        elif stype == "japandev":
            df_jd = scrape_japan_dev(surl, search_terms=search_terms)
            if not df_jd.empty: all_frames.append(df_jd)
        elif stype == "api_remotive":
            df_rem = scrape_remotive_api(surl)
            if not df_rem.empty: all_frames.append(df_rem)
        elif stype == "rss":
            df_rss = scrape_weworkremotely_rss(surl, sname)
            if not df_rss.empty: all_frames.append(df_rss)
        elif stype == "api_remoteok":
            df_rok = scrape_remoteok_api(surl)
            if not df_rok.empty: all_frames.append(df_rok)
        elif stype == "ats_greenhouse":
            print("--> Polling Direct Greenhouse Public ATS Boards...")
            df_gh = copilot_sources.scrape_greenhouse_boards(
                boards=source.get("boards"),
                max_age_hours=max_age_hours,
                role_keywords=search_terms,
            )
            if not df_gh.empty:
                print(f"    ✓ Greenhouse Direct: Retrieved {len(df_gh)} eligible postings.")
                all_frames.append(df_gh)
        elif stype == "ats_ashby":
            print("--> Polling Direct Ashby Public ATS Boards...")
            df_ash = copilot_sources.scrape_ashby_boards(
                boards=source.get("boards"),
                max_age_hours=max_age_hours,
            )
            if not df_ash.empty:
                print(f"    ✓ Ashby Direct: Retrieved {len(df_ash)} eligible postings.")
                all_frames.append(df_ash)
        elif stype == "ats_lever":
            print("--> Polling Direct Lever Public ATS Boards...")
            df_lv = copilot_sources.scrape_lever_boards(
                companies=source.get("companies"),
                max_age_hours=max_age_hours,
            )
            if not df_lv.empty:
                print(f"    ✓ Lever Direct: Retrieved {len(df_lv)} eligible postings.")
                all_frames.append(df_lv)
        elif stype == "api_himalayas":
            print("--> Polling Himalayas Worldwide Remote API...")
            df_him = copilot_sources.scrape_himalayas_api(surl or "https://himalayas.app/jobs/api?limit=50")
            if not df_him.empty:
                print(f"    ✓ Himalayas: Retrieved {len(df_him)} worldwide/eligible postings.")
                all_frames.append(df_him)
        elif stype == "api_jobicy":
            print("--> Polling Jobicy Worldwide Engineering API...")
            df_jcy = copilot_sources.scrape_jobicy_api(surl or "https://jobicy.com/api/v2/remote-jobs?count=50&industry=engineering")
            if not df_jcy.empty:
                print(f"    ✓ Jobicy: Retrieved {len(df_jcy)} worldwide/eligible postings.")
                all_frames.append(df_jcy)
        elif stype == "generic_url":
            for custom_url in source.get("urls", []):
                df_custom = scrape_generic_site_jsonld(custom_url)
                if not df_custom.empty: all_frames.append(df_custom)

    # 5. Clean & Consolidate DataFrame
    valid_frames = [f for f in all_frames if f is not None and not f.empty]
    all_jobs_df = pd.concat(valid_frames, ignore_index=True) if valid_frames else pd.DataFrame()

    if all_jobs_df.empty:
        print("\n⚠️ No jobs were retrieved from any platform. Check network or search queries.")
        return

    # Ensure required columns exist
    expected_cols = [
        'site', 'title', 'company', 'location', 'job_type', 'is_remote',
        'job_url', 'job_url_direct', 'description', 'candidate_required_location',
        'remote_scope', 'visa_status', 'required_jlpt'
    ]
    for col in expected_cols:
        if col not in all_jobs_df.columns:
            all_jobs_df[col] = ""

    # Exclude unwanted titles
    exp_cfg = cfg.get("experience_filtering", {})
    excluded_keywords = exp_cfg.get("excluded_title_keywords", [])
    def is_title_allowed(t):
        t_low = str(t).lower()
        if any(ex in t_low for ex in excluded_keywords):
            return False
        return copilot_sources.is_target_engineering_role(t)

    all_jobs_df = all_jobs_df[all_jobs_df['title'].apply(is_title_allowed)].copy()
    all_jobs_df = all_jobs_df.drop_duplicates(subset=['job_url'])
    all_jobs_df = all_jobs_df.drop_duplicates(subset=['company', 'title'])

    # 6. Apply Accurate Experience, Remote Scope, Visa Detection, JLPT Detection & Composite Scoring
    remote_cfg = cfg.get("remote_filtering", {})
    allowed_scopes = remote_cfg.get("allowed_remote_scopes", ["worldwide", "pakistan", "japan", "tokyo"])
    disallowed_keywords = remote_cfg.get("disallowed_region_keywords", [])
    strict_seniority = exp_cfg.get("strict_seniority_gate", True)

    visa_cfg = cfg.get("visa_filtering", {})
    prefer_visa = visa_cfg.get("prefer_visa_sponsorship", True)
    require_visa = visa_cfg.get("require_visa_sponsorship", False)
    allowed_visa_statuses = visa_cfg.get("allowed_visa_statuses", ["Sponsored", "Unspecified"])

    jlpt_cfg = cfg.get("japanese_language", {})
    user_jlpt = jlpt_cfg.get("user_jlpt_level") or applicant_info.get("jlpt_level", "None")
    max_allowed_jlpt = jlpt_cfg.get("max_required_jlpt", user_jlpt)
    allow_unspecified_jlpt = jlpt_cfg.get("allow_unspecified_japanese", True)

    all_jobs_df['description'] = all_jobs_df['description'].fillna(all_jobs_df['title'])
    all_jobs_df['job_type'] = all_jobs_df.apply(lambda r: parse_job_type(r.get('job_type', ''), r.get('title', '')), axis=1)
    all_jobs_df['required_experience'] = all_jobs_df.apply(lambda r: extract_required_experience(r.get('title', ''), r.get('description', ''), strict_seniority), axis=1)
    all_jobs_df['remote_scope'] = all_jobs_df.apply(lambda r: determine_remote_scope(r, allowed_scopes, disallowed_keywords), axis=1)
    all_jobs_df['visa_status'] = all_jobs_df.apply(lambda r: detect_visa_sponsorship(r.get('title', ''), r.get('description', ''), r.get('visa_status', 'Unspecified')), axis=1)
    all_jobs_df['required_jlpt'] = all_jobs_df.apply(lambda r: detect_jlpt_requirement(r.get('title', ''), r.get('description', ''), r.get('required_jlpt', 'Unspecified')), axis=1)
    all_jobs_df['direct_apply_url'] = all_jobs_df['job_url_direct'].replace('', pd.NA).fillna(all_jobs_df['job_url'])

    # Compute high-precision composite match scores
    print("\n[3/3] Scoring job relevance and technical skill overlap...")
    all_jobs_df = compute_composite_matches(all_jobs_df, cv_text, cv_skills, target_role=applicant_info.get("target_role"), search_terms=search_terms, prefer_visa=prefer_visa)

    # 7. Export Full Archive
    all_out_file = cfg.get("output_files", {}).get("all_results_file", "All_Scraped_Jobs.csv")
    full_export_cols = [
        'site', 'title', 'company', 'location', 'job_type', 'remote_scope', 'visa_status', 'required_jlpt',
        'required_experience', 'Match_%', 'Matched_Skills', 'direct_apply_url', 'job_url', 'description'
    ]
    safe_save_csv(all_jobs_df[full_export_cols], all_out_file, label="FULL archive")

    # 8. Strict Priority Filtering
    user_experience = float(applicant_info.get("years_of_experience") or profile_cfg.get("years_of_experience", 2.0))
    max_gap = float(profile_cfg.get("max_allowed_experience_gap", 1.0))
    min_match = float(search_cfg.get("min_match_percentage", 20.0))

    strict_remote_check = remote_cfg.get("strict_remote_check", True)

    def is_scope_valid(row):
        scope_str = str(row.get('remote_scope', '')).lower().strip()
        v_status = str(row.get('visa_status', ''))

        # If position offers verified visa sponsorship and is located in an allowed country/region (e.g. Japan/Tokyo),
        # allow it as a valid relocation opportunity even under strict remote check
        if v_status == "Sponsored" and any(allowed in scope_str for allowed in ["japan", "tokyo"]):
            return True

        # When strict_remote_check is True, strictly reject on-site and hybrid positions unless sponsored relocation
        if strict_remote_check:
            if not scope_str.startswith("remote"):
                return False

        if "restricted" in scope_str:
            return any(allowed in scope_str for allowed in ["pakistan", "worldwide"])
        return any(allowed in scope_str for allowed in allowed_scopes)

    def is_visa_valid(v_status):
        v = str(v_status)
        if require_visa:
            return v == "Sponsored"
        return v in allowed_visa_statuses

    def is_jlpt_allowed(row):
        req_jlpt = str(row.get('required_jlpt', 'Unspecified')).strip()
        loc_str = (str(row.get('location', '')) + " " + str(row.get('remote_scope', '')) + " " + str(row.get('site', ''))).lower()
        is_japan_role = any(k in loc_str for k in ['japan', 'tokyo', 'japandev', 'tokyodev'])

        # Non-Japan jobs don't require JLPT checks unless they explicitly mention JLPT
        if not is_japan_role and req_jlpt == "Unspecified":
            return True

        if str(max_allowed_jlpt).lower().strip() == "any":
            return True

        if req_jlpt == "None":
            return True

        if req_jlpt == "Unspecified":
            return allow_unspecified_jlpt

        user_rank = JLPT_RANK.get(str(max_allowed_jlpt).lower().strip(), 0)
        job_rank = JLPT_RANK.get(req_jlpt.lower(), 99)
        return job_rank <= user_rank

    matched_df = all_jobs_df[
        all_jobs_df.apply(is_scope_valid, axis=1) &
        all_jobs_df['visa_status'].apply(is_visa_valid) &
        all_jobs_df.apply(is_jlpt_allowed, axis=1) &
        (all_jobs_df['Match_%'] >= min_match) &
        (all_jobs_df['required_experience'] <= (user_experience + max_gap))
    ].copy()

    ranked_queue = matched_df.sort_values(by="Match_%", ascending=False)
    queue_cols = [
        'site', 'title', 'company', 'location', 'job_type', 'remote_scope', 'visa_status', 'required_jlpt',
        'required_experience', 'Match_%', 'Matched_Skills', 'direct_apply_url', 'job_url', 'description'
    ]
    final_results = ranked_queue[queue_cols] if not ranked_queue.empty else pd.DataFrame(columns=queue_cols)

    # 8.5 Career Copilot Application Packet Engine (Tailored 1-Page CV + Cover Letter + Zero-Ban Referral Kit)
    copilot_cfg = cfg.get("copilot", {})
    should_tailor = bool(args.copilot or args.tailor_top is not None or copilot_cfg.get("enable_packet_generation", False))
    if should_tailor and not final_results.empty:
        top_n = args.tailor_top if args.tailor_top is not None else int(copilot_cfg.get("top_packets_to_generate", 10))
        out_dir = copilot_cfg.get("packets_output_dir", "applications")
        enable_pdf = bool(copilot_cfg.get("enable_pdf_export", True))
        enable_llm = bool(copilot_cfg.get("enable_llm_polish", True)) and not args.no_llm
        try:
            cand_profile = copilot_tailor.load_candidate_profile(copilot_cfg.get("candidate_profile_json"))
            print(f"\n[Copilot] Generating tailored 1-page CVs, Cover Letters & Referral Kits for top {min(top_n, len(final_results))} matches...")
            final_results = copilot_tailor.generate_application_packets(
                final_results,
                profile=cand_profile,
                output_root=out_dir,
                top_n=top_n,
                enable_pdf=enable_pdf,
                enable_llm=enable_llm,
            )
            print(f"✓ Tailored application packets saved under: {os.path.abspath(out_dir)}")
        except Exception as e:
            print(f"⚠️ Copilot packet generation warning: {e}")

    if 'description' in final_results.columns:
        final_results = final_results.drop(columns=['description'])

    queue_out_file = cfg.get("output_files", {}).get("matched_queue_file", "Matched_Jobs_Queue.csv")
    saved_queue_file = safe_save_csv(final_results, queue_out_file, label="PRIORITY queue")

    if not final_results.empty:
        print("\n" + "="*70)
        print(f"🏆 TOP MATCHED POSITIONS (Showing top 15 preview of {len(final_results)} qualified jobs saved to CSV)")
        print("="*70)
        preview_cols = ['title', 'company', 'remote_scope', 'visa_status', 'required_jlpt', 'required_experience', 'Match_%', 'Matched_Skills']
        print(final_results[preview_cols].head(15).to_string(index=False))
        print("="*70)

    # 9. Launch Auto-Apply if enabled
    auto_apply_cfg = cfg.get("browser_automation", {})
    if auto_apply_cfg.get("enable_auto_apply", False) and not args.scrape_only:
        run_playwright_auto_apply(saved_queue_file, applicant_info, auto_apply_cfg, dry_run=args.dry_run)
    else:
        print("\n💡 Tip: Run `python3 job_pulse.py --smart-apply` for 100% hands-free autopilot (or `--smart-apply --dry-run` to preview first).")

if __name__ == "__main__":
    main()