# Changelog

## 0.2.0 (2026-12-18)

Monitoring, breach exposure and saved pages.

- Monitoring per case: a watch reads GDELT (world news, no key), news and forum feeds (RSS
  and Atom) and public Telegram channels through their web preview, every few hours until
  an end date. The operator lists feeds and channels in `deploy/monitoring.yaml`; API users
  cannot add sources.
- Mentions are found in any grammatical case ("Тараса Остапчука", "Оксані Ліщинській"), a
  surname with an initial counts as weak, a namesake with another first name does not
  count, and a confirmed company in the same text makes a mention strong. Each item is
  stored once per case with its reasons and the source response as evidence.
- Hits are judged relevant or not with a written reason; undecided strong and possible hits
  are the alerts (`GET /v1/alerts`). Approval waits for every hit. Relevant hits draft
  adverse-media findings.
- A watch stops by itself when consent is withdrawn, the case is approved or the end date
  passes. `vetlab monitor run-due` runs due watches (a timer, or `--every` in the new
  scheduler container).
- Breach exposure: the candidate's declared email addresses are checked with Have I Been
  Pwned (a paid key), with a new consent scope; breaches draft security-hygiene findings.
- Saved pages: a headless browser saves a page as a screenshot and its HTML, both hashed
  evidence. Every connection the browser makes goes through an egress proxy that resolves
  the host, refuses non-public addresses and connects to the address it checked, so
  redirects, subresources and DNS rebinding cannot reach the internal network. In Compose
  the browser runs in its own capture container with no database access.
- The Wayback Machine's newest copy of a saved page is looked up; asking it to save a new
  public copy is a separate choice per capture (Save Page Now keys).
- The report has a monitoring section (schedule, sources, relevant and set-aside mentions
  with reasons) and a saved-pages section with a preview of each page.
- Automated dark-web search was planned and dropped: Ahmia's terms forbid automated
  queries. The report says that dark-web sources were not searched automatically.
- Schema migration 0002 only adds; 0.1 code keeps working against it during a deploy.
- A policy file copied from 0.1 now fails at startup, naming the sources and categories it
  lacks.

## 0.1.0 (2026-12-17)

First version: cases, consent, screening, review, graded findings and reports.

- Cases with purpose, legal basis, retention date, the candidate and their stated history.
- Consent with scopes and a signed form; screening refuses to run without it and skips
  sources outside it.
- Sources: OpenSanctions bulk data and Ukraine's Unified State Register (imported, screened
  locally), Companies House and CourtListener (queried per case).
- Name matching across Ukrainian, Russian and English spellings, with given-name
  equivalents, patronymics and birth dates at the record's precision; every score has its
  reasons.
- The second hop: companies a register links the candidate to, and their co-owners, against
  sanctions; co-owners from hostile states.
- Stated history checked against the registers; register roles the candidate did not
  declare.
- Review: written decisions, linked matches after their parent, decisions carried over to
  a new screening.
- Findings with Admiralty grades, drafted in Ukrainian and English; a risk matrix and policy
  in `policy.yaml`.
- Supervisor approval by someone other than the case's analyst.
- Reports in Ukrainian and English, PDF and HTML, with numbered, hashed evidence.
- Content-addressed evidence store, hash-chained append-only audit log, retention purge.
- API with per-case access control, rate limits and security headers; CLI for setup,
  imports, the demo and operations.
- A synthetic world of three fictional candidates in each source's own format, served
  locally; `make demo`.
- Compose stack with separate owner and application database roles; CI with PostgreSQL,
  dependency audit, the image built and the demo run inside it, and a secrets scan.
