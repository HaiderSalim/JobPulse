# JobPulse — Career Copilot

**Multi-Protocol Global & Japan Job Discovery, Hybrid ATS Resume/Cover-Letter Tailoring Engine & Human-in-the-Loop Playwright Stager**

[![Python](https://img.shields.io/badge/Python-3.12+-3776AB?style=flat-square&logo=python&logoColor=white)](./job_pulse.py)
[![Docker](https://img.shields.io/badge/Docker-Non--Root_Runtime-2496ED?style=flat-square&logo=docker&logoColor=white)](./Dockerfile)
[![NLP](https://img.shields.io/badge/NLP-TF--IDF_&_Keyword_Alignment-F7931E?style=flat-square)](./copilot_tailor.py)
[![ATS](https://img.shields.io/badge/Direct_ATS-Greenhouse_·_Lever_·_Himalayas-10B981?style=flat-square)](./copilot_sources.py)
[![CI](https://github.com/HaiderSalim/JobPulse/actions/workflows/ci.yml/badge.svg)](https://github.com/HaiderSalim/JobPulse/actions/workflows/ci.yml)

JobPulse is a containerized **Career Copilot** built on Linux to solve the two biggest problems in international engineering job searches: **geo-locked "Fake Remote" noise** (listings labeled *Remote* that secretly require US/UK/EU W-2 residency) and **generic one-size-fits-all applications**.

It polls **first-party company ATS JSON endpoints** (`Greenhouse`, `Lever`) alongside **true Worldwide ("Anywhere")** and **Japan Visa-Sponsored** engineering boards (`Himalayas`, `Jobicy`, `TokyoDev`, `Japan Dev`, `Remotive`, `RemoteOK`), ranks matches via **TF-IDF cosine similarity**, auto-generates **per-job 1-page ATS `.docx` / `.pdf` CVs, Cover Letters, and Zero-Ban X-Ray Referral Outreach Kits**, and stages applications in **Playwright** pausing right before `Submit` for human verification.

---

## End-to-End Architecture

```mermaid
flowchart LR
    subgraph Discovery["1. Multi-Protocol Discovery & Fake-Remote Gate"]
        ATS["Direct ATS JSON APIs\n(Greenhouse · Lever)"]
        WW["Worldwide Anywhere APIs\n(Himalayas · Jobicy · RemoteOK)"]
        JP["Japan Visa-Sponsored Boards\n(TokyoDev · Japan Dev)"]
        Gate["Geo-Lock & Visa/JLPT Classifier\n(Kills US/EU-Only W-2 Noise)"]
    end

    subgraph Rank["2. NLP & Hybrid Tailoring Engine"]
        TFIDF["TF-IDF Cosine Similarity\n+ Seniority Gate (scikit-learn)"]
        Tailor["Hybrid Packet Builder\n(Deterministic + Optional Gemini/OpenAI)"]
    end

    subgraph Packet["3. Per-Job Application Packet"]
        CV["1-Page Tailored ATS CV\n(.docx + auto .pdf)"]
        CL["1-Page Tailored Cover Letter\n(B2B/EOR or Japan Visa Track)"]
        Kit["Zero-Ban X-Ray Referral &\n3-Sentence Engineer Pitch (.md)"]
    end

    subgraph Stage["4. Human-in-the-Loop Execution"]
        PW["Playwright Form Stager\n(Attaches Tailored CV & CL)"]
        Human["Human Review & 1-Click Submit"]
    end

    ATS & WW & JP --> Gate --> TFIDF --> Tailor
    Tailor --> CV & CL & Kit
    CV & CL --> PW --> Human
```

---

## Core Engineering Capabilities

- **Direct First-Party ATS Polling (`copilot_sources.py`):** Queries public `boards-api.greenhouse.io` and `api.lever.co` JSON feeds for true global-remote/EOR engineering teams (`GitLab`, `Canonical`, `Supabase`, `PostHog`, `Automattic`, `Grafana Labs`, `Tailscale`) and English-first Japan sponsors (`Mercari`, `PayPay`, `Woven by Toyota`, `SmartNews`) within minutes of posting.
- **"Fake-Remote" Geo-Restriction Killer (`classify_global_accessibility`):** Regex + contradiction resolution filters out `"US Only"`, `"W-2 only"`, `"Must reside in UK/EU/US"`, and `"Security Clearance"` listings while tagging eligible roles as `worldwide_eor` (*Deel / Remote.com / B2B Contractor*) or `japan_sponsored` (*Engineer Visa + JLPT hierarchy*).
- **Zero-Hallucination 1-Page OOXML Document Builder (`copilot_tailor.py`):** Dynamically reorders verified skill categories and flagship repositories to mirror each job description's exact stack (never inventing unverified skills), builds spec-compliant 1-page `.docx` CVs and Cover Letters via pure-Python WordprocessingML, and auto-exports `.pdf` when LibreOffice or ONLYOFFICE `x2t` is present.
- **Hybrid Offline + Optional LLM Mode:** Runs **100% free and offline** out-of-the-box; if `GEMINI_API_KEY` or `OPENAI_API_KEY` is exported (and `--no-llm` is not passed), refines the 2-sentence cover hook and 3-sentence peer-engineer cold pitch via stdlib REST.
- **Zero-Ban Referral Discovery:** Generates clickable Google X-Ray queries to locate university alumni, team engineers, and company engineering blog posts without scraping LinkedIn or risking account restrictions.
- **Human-in-the-Loop Playwright Stager (`job_pulse.py`):** Pre-fills Greenhouse, Lever, and external ATS forms, uploads that specific company's tailored CV and Cover Letter, and pauses before final submission (`pause_before_submit = true`).

---

## Quick Start

```bash
# 1. Configure your local profile (gitignored automatically)
cp job_pulse.example.config job_pulse.config
cp candidate_profile.example.json candidate_profile.local.json

# 2. Discover Worldwide + Japan roles & generate tailored 1-page CV/CL/Referral packets (scrape + tailor only)
python3 job_pulse.py --copilot --scrape-only --tailor-top 5

# 3. Optional: export GEMINI_API_KEY for LLM-polished hooks, or pass --no-llm for 100% offline mode
GEMINI_API_KEY="..." python3 job_pulse.py --copilot --scrape-only

# 4. Launch 100% hands-free Smart Auto-Applier (zero babysitting, on-the-spot cover letter, auto-repair & tracker)
python3 job_pulse.py --smart-apply

# Optional: preview/verify form fills without clicking Submit, or run invisibly in the background
python3 job_pulse.py --smart-apply --dry-run --headless --limit 5

# Optional: pause right before Submit for manual 1-click review
python3 job_pulse.py --apply-only --review-first

# 5. Run the deterministic offline unit test suite (host or Docker)
python3 -m unittest discover -v
docker build -t jobpulse:latest .
docker run --rm --entrypoint python3 jobpulse:latest -m unittest discover -v
```

---

## Repository Structure

```text
JobPulse/
├── job_pulse.py                     # CLI orchestrator, TF-IDF ranker & Playwright form stager
├── copilot_sources.py               # Direct Greenhouse/Lever/Himalayas/Jobicy feeds & Fake-Remote classifier
├── copilot_tailor.py                # Hybrid 1-page DOCX/PDF CV, Cover Letter & X-Ray Referral Kit builder
├── candidate_profile.example.json   # Sanitized structured profile schema for dynamic document tailoring
├── job_pulse.example.config         # Example discovery, EOR/Visa/JLPT & Copilot configuration
├── test_system.py                   # Deterministic offline unit test suite (mocked HTTP + OOXML assertions)
├── Dockerfile                       # Slim non-root Python 3.12 container image
└── .github/workflows/ci.yml         # Automated host + in-container unit test CI pipeline
```
