# Job Hunting System (Clean Shared Template)

A local-first job hunting engine (Python standard library only) that scans company ATS feeds & Himalayas, screens roles against your own bio, tracks outreach drafts, verifies 1-page ATS resumes against your own fact bank, and builds a local HTML board.

> **Zero data mixing:** Personal profiles, API keys, databases, resumes, drafts, and role statuses are all **gitignored**. Only the generic engine and `*.example.*` templates are tracked in git, so multiple people can share this repo without ever colliding or seeing each other's data.

## Shared Code vs. Your Personal Data

| Tracked in git (shared engine) | Ignored by git (stays only on your machine) |
|---|---|
| `run.py`, `jobhunt/`, `tools/`, `plan_b/*.py`, `plan_b/page_template.html` | `.env` (your API keys) |
| `config/models.json`, `config/lookup_providers.json`, `config/web_providers.json` | `config/settings.json`, `config/alumni_companies.csv`, `config/lookup_queue.csv` |
| `config/*.example.*`, `profile/*.example.json`, `.env.example` | `profile/*.json` (your fact bank, resume bank, form defaults) |
| `templates/cover_letters/cover.cls`, `cover_example.tex`, `OpenFonts/` | `data/jobhunt.db`, `output/`, `plan_b/pages/`, `plan_b/work/`, `plan_b/*.jsonl`, `handoff/` |

## Quick Start (5–10 minutes)

1. **Copy the example config files** (PowerShell):
   ```powershell
   Copy-Item .env.example .env
   Copy-Item config\settings.example.json config\settings.json
   Copy-Item config\alumni_companies.example.csv config\alumni_companies.csv
   Copy-Item config\lookup_queue.example.csv config\lookup_queue.csv
   Copy-Item profile\fact_bank.example.json profile\fact_bank.json
   Copy-Item profile\form_defaults.example.json profile\form_defaults.json
   Copy-Item profile\resume_bank.example.json profile\resume_bank.json
   ```
   *(On macOS/Linux, use `cp` instead of `Copy-Item`.)*

2. **Fill in your own details**:
   - `.env`: add at least `GEMINI_API_KEY` (optional: Groq/OpenRouter/Hunter/Telegram keys).
   - `config/settings.json`: update `candidate_summary`, `location_rule`, `outreach_from_email`, and pay thresholds. Optional: set `alumni_school` + `alumni_regex` to prioritize alumni founders.
   - `profile/fact_bank.json`, `profile/form_defaults.json`, `profile/resume_bank.json`: replace every placeholder with your own real facts and resume lines.

3. **Build your local database and scan jobs**:
   ```powershell
   python run.py seed    # downloads public ATS company directory + YC hiring list
   python run.py scan    # scans feeds + Himalayas (add --max 200 for a quick first test)
   python run.py screen  # screens roles against your candidate_summary
   python run.py report  # writes output/report.md
   ```

4. **Build your local board & master resume**:
   ```powershell
   python plan_b\refresh_board.py   # generates plan_b/pages/index.html
   python run.py resume --master    # builds a 1-page resume (PDF via LaTeX or Edge/Chrome HTML print)
   ```

5. **Optional Plan B workflow** (human-in-the-loop batch screening):
   ```powershell
   python plan_b\pb.py roles 60     # exports unread roles to plan_b/work/roles_*.json
   python plan_b\pb.py targets 12   # exports top outreach targets to plan_b/work/targets.json
   python plan_b\pb.py summary      # summarizes your recorded roles & outreach
   ```

## Verify Your Setup

```powershell
python tools\smoke_test.py       # verifies schema, rules, and resume rendering on the example templates
python plan_b\refresh_board.py   # generates plan_b/pages/index.html
```

## Safety Rules

- **No auto-sending:** Outreach commands only write drafts for your review.
- **No hallucinated claims:** Tailored resumes only pull lines from your local `profile/resume_bank.json`.
- **Browser helper (optional):** `tools/cdp_inspect_lever.py` uses a local `.chrome_profile/` folder (or `JOBHUNT_CHROME_PROFILE` env var) on port `9222`.
