# JobPulse Agent Rules (`AGENTS.md`)

## Mandatory Verification Before Giving the Go-Ahead

Whenever modifying JobPulse (`job_pulse.py`, `copilot_stager.py`, `copilot_tailor.py`, `copilot_sources.py`, or config templates):

1. **Run the full deterministic test suite** (`.venv/bin/python3 -m unittest discover -v`).
2. **Run real Playwright end-to-end tests** against realistic ATS DOM fixtures (Greenhouse React comboboxes, `Attach`/`Enter manually` widgets, checkboxes, radios, multi-step wizards, validation auto-repair, closed-job detection, CAPTCHA/login-wall graceful skip, and confirmation receipt capture) before giving the user the go-ahead.
3. **Run an actual CLI smoke test** (`python3 job_pulse.py --help` and dry-run auto-apply verification) to guarantee zero blocking `input()` stalls in autonomous mode and zero runtime regressions.
4. **Protect privacy:** Never commit `job_pulse.config`, `*.local.json`, `*.csv`, `*.pdf`, `*.docx`, `applications/`, or `applied_history.json` / `applied_answers_cache.json`.
5. **Confirm GitHub Actions CI passes green** after pushing.
