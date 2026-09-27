---
name: security-check
description: Run auto-job's automated security checks (dependency audit, secret scan, gitignore check) and then a threat-model review. Use before finishing a stage, before pushing to GitHub, or when the user asks for a security check.
---

# Security check

1. **Dependencies:** `cd codebase/backend && uv run --with pip-audit pip-audit`; `cd codebase/frontend && npm audit --omit=dev`.
   Report high/critical issues with the fix version.
2. **Secrets in git:** `git grep -nE "sk-ant-|api[_-]?key\s*=\s*['\"][^'\"]+|BEGIN (RSA|OPENSSH) PRIVATE KEY"`
   and check `git log -p` for `.env` ever being committed. Anything found must be removed and the key rotated.
3. **Ignore rules:** `git check-ignore -v .env data/private/test generated/test codebase/backend/app.db` — each must be ignored.
4. **Personal data:** grep fixtures and tests for real names, emails, phone numbers.
5. **Threat model:** hand off to the `security-analyst` agent for a review of the code changed in this stage.
6. Summarize: what was checked, what was found, what was fixed, what remains.
