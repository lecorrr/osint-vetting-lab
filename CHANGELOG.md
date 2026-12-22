# Changelog

## 0.5.1 (2026-12-22)

- The dependency audit in CI accepts CVE-2026-137940 (GHSA-rr9w-vmjp-9cg9) until
  2027-02-01: an integer overflow in Pillow's ImageMath divide and modulo, fixed upstream
  for Pillow 13.1.0, which is not released yet. Nothing in the program or its dependencies
  loads ImageMath, and a new test imports every module and checks that. The audit step
  fails once the date passes, so the exception is reviewed rather than forgotten.

## 0.5.0 (2026-12-22)

Search toolkit.

- Websites: the candidate gives each stated employer's website, and the analyst adds
  websites their research finds, with a note saying where (`POST /v1/cases/{id}/identifiers`).
  Each screening asks the domain registry through RDAP (servers from IANA's bootstrap file,
  HTTPS only), the certificate transparency logs through crt.sh, and the Internet
  Archive's capture index, and keeps what each said (`GET .../websites`) with links to the
  first, the last and all captures.
- Each employer's website is compared with the stated period: registered after the start
  (a low-severity discrepancy, drafted at B3 with the caveat that a domain can be registered
  again), unknown to the registry, in use during the period (confirmed), or not seen in use
  (cannot be checked). A website check does not change a role's status in the graph.
- Usernames: declared by the candidate, taken from declared profile addresses on known
  platforms, or found by the analyst. Each is looked up on GitHub, GitLab, Codeberg,
  Bluesky, Mastodon (mastodon.social) and Hacker News through their own interfaces, and
  only where the platform's rules allow the name. A found account is a match with reasons
  for the analyst to confirm or reject; every lookup, found or not, is kept as evidence.
  An optional GitHub token raises its hourly limit.
- Search plans (`GET .../search-plan`): the policy's search templates (`searches` in
  `policy.yaml`: the name, the name with each employer, the surname on each employer's
  site, documents, a professional profile, adverse terms in Ukrainian and English, each
  username and website) written for every spelling of the name in the syntax Google, Bing,
  DuckDuckGo and Brave document, with each engine's language limit. A query an engine
  cannot run as written is not offered to it. Values that look like an email address, a
  date or a long number never reach a query. The plan also lists the profile addresses to
  open by hand on Telegram, X, LinkedIn, Facebook, Instagram, Threads, TikTok, YouTube,
  Reddit and DOU.
- The search log (`POST/GET .../search-log`): each search run by hand, from the plan or as
  typed, with its outcome and, for a relevant one, a note. Audited (`search.logged`).
- New consent scopes: `domain_records`, `online_accounts` and `web_search`.
- The report's new sections: Websites, Usernames on platforms (each username against each
  platform: found, none, not allowed there, not checked) and Searches run by hand, with
  how much of the plan has no record of being run; declared usernames and employer
  websites appear with the candidate and the stated history.
- The demo declares websites and usernames for the three candidates, runs and logs two
  searches each, adds the website the analyst finds for one of them, and prints the number
  of websites, accounts and searches per case. The synthetic server answers like RDAP,
  crt.sh, the CDX server and the six platforms, including how each says "no such user".
- Migration 0004 adds the `identifiers`, `website_records` and `search_log` tables and the
  employer's website on claims; the 0.4 code still runs against the new schema.
- Fixed: an empty value in the environment now counts as unset. Compose passes a key that
  is not in `.env` as an empty string, so Companies House, CourtListener and Have I Been
  Pwned ran with an empty key and failed on credentials instead of being reported as not
  configured.
- A test's image generator now draws one byte string instead of a thousand integers, so it
  no longer trips Hypothesis's slow-input check on a busy two-core machine. The tests' HTTP
  clients wait up to 30 seconds for the synthetic server instead of httpx's default 5.

## 0.4.0 (2026-12-18)

Link analysis.

- A case's connections as a graph of people, organisations and court cases
  (`GET /v1/cases/{id}/graph`), built from what the case holds: the candidate's register
  and court matches, the companies they name expanded from the register records kept as
  evidence (other founders, beneficial owners with their shares, heads), the stated history
  with the officers or founders its checks found, second-hop listings and relevant
  mentions. Nothing is searched again.
- Every link has a basis (register, court record, the candidate's claim), a status
  (confirmed, undecided, unverified, contradicted) and the evidence it rests on. A rejected
  match leaves nothing behind, and a listing found through it goes with it; a listing marks
  someone only once confirmed. Undeclared companies are marked.
- Path questions: the shortest paths from the candidate to any node, firm ones first
  (`GET .../graph/paths?to=`), and the best path to every node flagged for sanctions, PEP
  status, a hostile state or a court case.
- The report's new Connections section draws the graph as inline SVG, the candidate in the
  middle, and lists the paths to risks with their evidence, in Ukrainian and English.
- Exports (`GET .../graph/export?format=`): GEXF 1.3 for Gephi with the layout and colours,
  validated in the tests against the published schema; CSV tables for Maltego's
  "Import a 3rd Party Table" wizard, one per kind of link, with a README; GraphML for other
  tools. Exports are rate-limited and audited (`graph.exported`). Text XML cannot carry is
  replaced, and CSV cells that would start a spreadsheet formula get an apostrophe.
- The demo writes each case's GEXF and Maltego files beside its reports and prints the size
  of each graph and its number of paths to risks.
- Which register entries count as someone other than the candidate, and where an owner is
  from, are now decided in one place for the screening and the graph.
- `lxml` joins the development dependencies, for schema validation in the tests.

## 0.3.0 (2026-12-18)

Images.

- Images in a case: a file the candidate submitted or the analyst saved
  (`POST /v1/cases/{id}/images`), or one downloaded from the public page where it was found
  (`.../images/download`), through the same egress guard as page captures. Each needs the
  new consent scope `image_analysis`.
- What the file says about itself: the camera, the software (EXIF and XMP, with the XMP
  save history), when it was taken and when the file was saved again, and the GPS position
  with the country it lies in. The country comes from Natural Earth's 1:50m outlines,
  bundled, with Crimea as Ukraine; other countries within about 5 km are named.
- Signals: editing software; a file saved again after it was taken; an embedded thumbnail
  that no longer matches the picture (compared block by block, letterbox bars trimmed);
  a position in or near a hostile state; GPS fields that give no position; no camera
  metadata at all. Each is worded as a pointer, not a proof.
- Perceptual hashes (average, difference and DCT) find near-duplicates within a case and
  matches with a reference library of images known to be forged or reused. The library
  keeps fingerprints only and is kept from the command line (`vetlab reference ...`).
- Images are decoded only within limits (20 MB, 50 megapixels, five formats, 8-bit), and in
  the Compose stack only in the capture service's container; the API keeps the original as
  evidence and shows a PNG the decoder made. Truncated files are refused even after
  WeasyPrint has switched on Pillow's lenient loading for the process.
- Reverse image search: links to Google Lens, Bing Visual Search and TinEye for public
  images that do not show a person, opened by hand. Yandex, in the plan, was dropped:
  Ukraine has sanctioned it and blocks its sites.
- Images are judged relevant or not with a reason; approval waits for every image. Relevant
  ones draft findings: links to a hostile state, identity inconsistencies for submitted
  documents, adverse media otherwise, citing the file, the differing thumbnail and the
  mention whose page showed it.
- The report has an Images section: facts, signs, a map link, reverse-search links or why
  there are none, and the picture beside its embedded thumbnail when they differ. The
  candidate's own photos are placed by country only; their coordinates stay in the
  evidence.
- `vetlab image inspect FILE [--json]` reads one file without a database.
- The demo: a diploma photo (nothing to see), a warehouse photo whose GPS says Belgorod,
  and a reference letter edited in Photoshop after it was photographed, whose thumbnail
  shows another job title and no seal, and which matches a forged-letter template.
- Every request body has a ceiling of 24 MB, checked before a route reads it: multipart
  uploads used to be spooled whole first.
- The capture service tells an unreachable site from a refused address.
- The Makefile no longer prints database URLs with their passwords.
- Schema migration 0003 only adds; 0.2 code keeps working against it during a deploy. A
  policy file copied from 0.2 fails at startup until it defines the `images` source.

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
