# 0004. Never auto-apply or log into job sites

Date: 2026-09-27
Status: Accepted, amended by [0010](0010-opt-in-form-autofill.md) (opt-in form auto-fill; the never-submit rule stands)

## Context
Tools that submit applications automatically can spam employers, submit inaccurate information, break
job sites' terms of service, and get users' accounts banned. Many job sites (LinkedIn, Handshake, Indeed,
Glassdoor) forbid automated access or require a login.

## Decision
auto-job only finds, scores, and helps tailor. It never submits applications, never logs into job sites
with a user's account, never bypasses CAPTCHAs or bot protection, and only uses public APIs and feeds.
The user applies manually and tracks status in the dashboard. Tailored resumes must stay truthful to the
master resume.

## Alternatives considered
- Auto-apply with user confirmation — still automates submission on sites that forbid it and risks the
  user's accounts and reputation.
- Scraping login-walled boards for more coverage — against those sites' terms and fragile; the manual
  "paste a URL + description" form covers jobs found there.

## Consequences
Fewer listings than a scraper would find, and the user does the final step by hand. In exchange the tool
is legal to share, respectful of job sites, and keeps a human in charge of every application. This is a
product boundary, not a technical one — revisit only if a site offers an official application API.
