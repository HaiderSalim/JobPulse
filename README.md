# JobPulse

**Containerized Multi-Source Tech Job Aggregator & NLP Semantic Matching Pipeline**

[![Python](https://img.shields.io/badge/Python-3.12+-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![Docker](https://img.shields.io/badge/Docker-Containerized-2496ED?style=flat-square&logo=docker&logoColor=white)](./Dockerfile)
[![CI](https://img.shields.io/badge/GitHub_Actions-Automated_CI-2088FF?style=flat-square&logo=githubactions&logoColor=white)](./.github/workflows/ci.yml)
[![NLP](https://img.shields.io/badge/scikit--learn-TF--IDF_Cosine-F7931E?style=flat-square)](https://scikit-learn.org/)

JobPulse is a modular, **2,300+ line Python ingestion and ranking pipeline** designed for Linux environments and containerized execution. It aggregates engineering roles across global and Japan-focused tech job boards (including **TokyoDev**, **Japan Dev**, Remotive, RemoteOK, RSS feeds, LinkedIn, and Indeed), parses candidate `.docx` / `.pdf` CVs, and ranks roles using **TF-IDF vectorization and cosine-similarity scoring**.

---

## Pipeline Architecture

```mermaid
flowchart LR
    subgraph Sources["Multi-Source Ingestion"]
        REST["REST & JSON APIs (Remotive / RemoteOK)"]
        Scraper["HTML Parsers (TokyoDev / Japan Dev)"]
        RSS["RSS & JobSpy Connectors"]
    end

    subgraph Core["Normalization & Policy Engine (Python)"]
        Dedup["Deduplication & Schema Normalizer"]
        Gates["Visa, JLPT, Region & Seniority Gates"]
        Parser["DOCX / PDF Resume Extractor"]
        NLP["TF-IDF Vectorizer & Cosine Matcher"]
    end

    subgraph Output["Structured Artifacts & Runtime"]
        CSV[("Ranked Match Queue (CSV)")]
        Docker["Docker Container & GitHub Actions CI"]
    end

    REST --> Dedup
    Scraper --> Dedup
    RSS --> Dedup
    Dedup --> Gates
    Parser --> NLP
    Gates --> NLP
    NLP --> CSV
    Docker -.-> Core
```

---

## Key Engineering Highlights

- **Multi-Protocol Connectors:** Unified ingestion across JSON REST APIs, RSS XML feeds, and `BeautifulSoup` HTML scrapers with retry backoff and schema normalization.
- **Deterministic Filtering Gates:** Configurable JSON policy rules (`job_finder.example.config`) enforcing seniority boundaries, remote/relocation region constraints, visa sponsorship preferences, and JLPT language thresholds.
- **NLP Resume-to-Role Ranking:** Extracts plain text from `.docx` and `.pdf` resumes and computes weighted TF-IDF cosine similarity via `scikit-learn` to surface high-signal engineering matches.
- **Containerized & CI-Verified:** Packaged with a lightweight `python:3.12-slim` `Dockerfile` and automated `GitHub Actions` syntax, import, and system verification workflow.

---

## Quick Start

### Run with Docker

```bash
cp job_finder.example.config job_finder.config
docker build -t jobpulse:latest .
docker run --rm -v "$(pwd)/output:/app/output" jobpulse:latest --dry-run
```

### Run Locally on Linux

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp job_finder.example.config job_finder.config
python3 test_system.py
python3 job_pulse.py
```
