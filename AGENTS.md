# Workspace Guidelines (Job Hunting System)

- **User data isolation:** Keep all personal details inside `.env`, `config/settings.json`, `profile/*.json`, `data/`, `output/`, and `plan_b/work/` (all gitignored). Never commit personal data.
- **Zero auto-sending:** Never send emails or submit job applications automatically. Always draft/pause for human review.
- **Fact-bank grounding:** Every resume bullet and outreach claim must come strictly from the user's own `profile/fact_bank.json` and `profile/resume_bank.json`.
- **Read-only board reads:** `plan_b/build_page.py` and `plan_b/pb.py` open `data/jobhunt.db` read-only.
