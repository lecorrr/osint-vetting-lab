# Architecture

About 24,000 lines of Python in one package, `vetlab` (an eighth of it the fictional world),
with PostgreSQL behind it. One developer maintains it; the structure exists so that a new
source, a new country's register or a new risk category lands in one place.

## What changes, and where it lands

| When this changes | This changes |
|---|---|
| a source's API or file format | its module in `sources/` (and its fake in `synthetic/`) |
| a new source | a module in `sources/`, a step in `services/screening.py` or a reader in `services/monitoring.py`, an entry in `policy.yaml` |
| which feeds and channels are monitored | `deploy/monitoring.yaml` only |
| how mentions in free text are recognised | `core/mentions.py` |
| what the capture browser and image downloads may connect to | `sources/netguard.py` (the rule), `sources/egress.py` (where it is enforced) |
| what an image's metadata says, which formats and sizes are decoded | `imaging/inspect.py` |
| which image signals there are and when they fire; which engines reverse search links to | `core/images.py` |
| how a GPS position is placed in a country | `core/geo.py`; the outlines are rebuilt by `scripts/build_countries.py` |
| what the connections graph is built from | `services/graph.py`; paths and the layout in `core/graph.py` |
| a new export format | a module in `exports/` and an entry in `exports.FORMATS` |
| a new country's company register for history checks | `services/verification.py` |
| which platforms usernames are looked up on, or linked to | `core/accounts.py` (the table), a class in `sources/accounts.py` for a looked-up one |
| what a website's records say about a stated job | `core/websites.py` |
| which searches the plan writes | `policy.yaml` under `searches` |
| which operators an engine is offered | `core/search.py`, from the engine's own documentation |
| risk categories, levels, the matrix, source grades, hostile states | `policy.yaml` only |
| how names are compared | `core/translit.py`, `core/names.py`, `core/matching.py` |
| the report's wording | `reporting/i18n.py` and `services/drafting.py` |
| where the API, database or evidence live | settings (`VETLAB_*`) |

## Modules

```
cli                  entry points: parse arguments, call services
api | demo | capture_service
wiring               builds adapters from settings; the one place that picks implementations
settings             environment variables and the policy file, validated at startup
services             use cases: access rules, one transaction each, the audit log
db | sources | reporting | blobs | synthetic | imaging | exports
                     adapters; none imports another
core                 pure logic: names, matching, grading, risk, claims, image signals,
                     perceptual hashes, country lookup, the graph, record types
errors
```

A module may import only from the layers below it. `import-linter` enforces the layers,
the independence of the adapters, and that `core` imports nothing that does I/O (Pillow
included: the core gets pixel grids and facts, never files); `make check` fails otherwise.

| Module | Owns |
|---|---|
| `core.translit`, `core.names` | romanisation, folding, given-name equivalents, patronymics |
| `core.matching` | person, organisation and court-case scoring, with reasons |
| `core.mentions` | the person or a company in free text, in any grammatical case, with a snippet |
| `core.claims` | stated history against register facts; undisclosed roles; hostile-state links |
| `core.grading`, `core.risk` | the Admiralty grades; the policy and the risk matrix |
| `core.records` | record types the bulk registers produce, shared by `sources` and `db` |
| `sources.*` | one module per source; the HTTP layer (pace, retries, size limits); downloads |
| `sources.capture`, `sources.egress`, `sources.netguard` | the headless browser, the proxy every one of its connections goes through, and the address rule |
| `sources.capture_client`, `capture_service` | the capture service's wire format, its client, and the service itself |
| `core.images`, `core.imagehash`, `core.geo` | image facts and signals, reverse-search links; average, difference and DCT hashes; point in polygon |
| `imaging.inspect`, `imaging.countries` | decoding a file within limits into facts, fingerprints and a fresh PNG; the bundled outlines |
| `sources.images`, `sources.imaging_client` | downloading an image through the egress proxy; the capture service's image endpoints and their client |
| `core.graph` | nodes, links with their basis and status, shortest paths, paths to risks, the radial layout |
| `core.websites`, `core.accounts`, `core.search` | domains and what their records say about a stated period; platforms, usernames and how far an account is the candidate's; search templates, each engine's operators and the plan |
| `sources.rdap`, `sources.crtsh`, `sources.wayback`, `sources.accounts` | the registry through IANA's bootstrap file, the certificate logs, the archive's capture index, and each platform's user lookup |
| `services.presence`, `services.identifiers`, `services.searches` | the screening steps for websites and usernames; usernames and websites found by the analyst; the search plan and log |
| `services.graph` | a case's graph from its matches, checks, claims, stored register records and mentions; audited exports |
| `exports.*` | GEXF 1.3 with layout and colours, GraphML, CSV tables for Maltego |
| `reporting.diagram` | the connections diagram as escaped inline SVG |
| `db.registry` | loading snapshots with COPY; trigram searches over them |
| `services.screening` | running the sources the consent covers; the second hop; history checks; breaches |
| `services.monitoring`, `services.hits` | watches, runs and their schedule; judging mentions; alerts |
| `services.captures` | saving pages within the consent; archive copies |
| `services.images`, `services.references` | images in a case: checks, comparison, signals, decisions; the reference library |
| `services.evidence` | writing evidence: the blob and its catalogue entry, once per run |
| `services.review` | decisions, drafted and edited findings |
| `services.reports` | the report's content; `reporting` turns it into HTML and PDF |
| `services.audit` | the hash-chained audit log |
| `synthetic` | the fictional world and its media in each source's own format, and a server for it |

## Data flow

```
case + candidate + stated history
  -> consent (date, scopes, signed form)                     no consent, no screening
  -> screening
       person sources: ЄДР, Companies House, CourtListener, OpenSanctions
       second hop: each company the candidate owns or runs, and its co-owners,
                   against sanctions; co-owners from hostile states
       history checks: each claim against the register of its country
       undisclosed roles: register roles the candidate did not declare
       breach exposure: each declared email address against Have I Been Pwned
       websites: each against RDAP, crt.sh and the archive's index; each employer's
                 website against the stated period
       usernames: each against six platforms' own lookups
     = matches (with reasons and evidence) and checks (with evidence)
  -> searches by hand, while the case is open: a plan in each engine's syntax and
     profile addresses to open; each search run is logged with its outcome
  -> monitoring, while the case is open: a watch with sources, an interval and an end
       GDELT, feeds, public channels -> items that mention the candidate or a confirmed
       company -> hits (stored once per case, with reasons and evidence)
     stops by itself on withdrawn consent, approval or the end date
  -> saved pages: screenshot + HTML through the capture browser; the archive's copy
  -> images: uploaded, or downloaded through the egress proxy; decoded in the capture
     container into facts, fingerprints and a preview; placed in a country; compared with
     the case's images and the reference library = signals
  -> review: confirm or reject each match, judge each hit and each image, in writing
  -> findings: drafted from confirmed matches, standing discrepancies, relevant hits and
     relevant images, then edited; each with an Admiralty grade, likelihood and impact
  -> approval by a supervisor who did not run the case; the case is then read-only
  -> connections, on demand: a graph from the matches as decided, the register records kept
     as evidence, the stated history and its checks, and relevant mentions; paths from the
     candidate to every flagged node; exported as GEXF, GraphML or Maltego tables (audited)
  -> report in Ukrainian or English, PDF or HTML, with the connections drawn
  -> purge when the retention date passes
```

A new screening of the same case keeps the earlier ones; decisions carry over to records
that come back unchanged.

## Data model

| Table | Holds |
|---|---|
| `users` | analysts and supervisors; key hashes; never deleted, only disabled |
| `cases`, `subjects`, `claims`, `consents` | the case, the candidate (with declared emails and profiles), their stated history (with each employer's website), the consent |
| `identifiers` | usernames and websites: declared at intake, or found by the analyst with a note |
| `website_records` | what the registry, the certificate logs and the archive said about a website at one screening, each with its evidence |
| `search_log` | a search run by hand: engine or platform, the query or address, the planned query it was, the outcome and a note |
| `screenings` | one run: when, by whom, each source's outcome |
| `matches` | a record a source raised: score, band, reasons, link path, decision |
| `checks` | a history or disclosure check: confirmed, discrepancy, or not verifiable, and why |
| `findings`, `finding_evidence` | graded findings and the evidence each cites |
| `watches` | one per case: sources, interval, end date, next run, why it stopped |
| `monitor_runs` | one run: the window it read, each source's outcome |
| `hits` | an item that mentions the candidate: where, when, the snippet, reasons, decision |
| `captures` | a saved page: addresses, status, screenshot and HTML evidence, archive copy |
| `images` | an image in a case: provenance, what it shows, the original, preview and thumbnail evidence, facts, signals, fingerprints, decision |
| `reference_images` | the reference library: a label, a note and fingerprints; never the picture |
| `evidence` | catalogue of stored files: hash, source, address, time, snapshot |
| `source_snapshots` | each imported bulk file: hash, size, records, status |
| `os_entities`, `os_names` | the active OpenSanctions snapshot; names folded for trigram search |
| `edr_companies`, `edr_roles` | the active register snapshot; one row per company and per role |
| `audit_log` | the hash chain |

The SQL in `db/migrations` is the source of truth; a test fails when the ORM mapping drifts
from it.

## Conventions

- Identifiers across sources are `SCHEME:value`: `UA-EDR:41273915`, `GB-COH:ZZ482913`.
- Countries are ISO 3166-1 alpha-2 codes.
- Bands: strong (names and an independent identifier agree), possible (names agree),
  weak (names are close). Only strong and possible matches link the candidate to a company.
- Times are stored in UTC and shown in UTC.

## Threat model

**What are we working on?** A service holding personal data about job candidates, some of
it adverse, used by a few analysts and supervisors at one employer.

**Trust boundaries:** an analyst's client and the API; the API and PostgreSQL; the
application and the external sources; imported bulk files and the importer; the capture
browser and the pages it opens; image files and the decoder; the API and the capture
service; the evidence store on disk; reports and graph exports leaving the system.

**What can go wrong, and what we do about it:**

| Threat | Decision |
|---|---|
| Someone reads a case that is not theirs | Every query is made through the services, which load a case only for its owner or a supervisor and answer "not found" otherwise. Tests cover each route with another analyst's key. |
| A client sets fields it should not (an owner, a status, an approval) | Request models forbid unknown fields; owners, statuses and approvals are set by the services only. |
| An analyst approves their own work, or changes it after approval | Approval needs a supervisor who did not run the case, and every match decided. An approved case refuses changes. |
| Someone denies having made a decision | Every action is in the audit log with its actor; decisions need a written reason. |
| The audit log is altered | A hash chain detects it; a trigger refuses UPDATE, DELETE and TRUNCATE; the application's role has no such rights. |
| Evidence is swapped or corrupted | Files are named by their SHA-256 and checked on every read; the report prints the hashes. |
| A stolen key | Keys are random, stored as hashes, sent only in a header; `user rotate-key` and `user disable` revoke them. Accepted for 0.1: no second factor; run the API behind a VPN (0.6). |
| Personal data leaks through logs or third parties | Logs and the audit log carry ids and counts, never names, usernames or websites. Bulk sources are screened locally. API sources receive the name (GDELT, Companies House, CourtListener), the declared addresses (Have I Been Pwned), the surname's stem (Telegram's channel search), the websites (RDAP, crt.sh, the archive) or the usernames (six platforms); each has a consent scope, and the consent form must cover it. Responses are `Cache-Control: no-store`. |
| A search engine learns more than it needs | The program queries no search engine. The plan it writes holds names, employers, websites and usernames only; a value that looks like an email address, a date or a long number is dropped from it whatever field it came from. Queries are links the analyst opens. |
| An account under the candidate's username is taken as theirs | An account is a match with reasons, never a finding by itself: a declared profile is strong, a declared username is strong only with the candidate's name on the account, and anything else is possible or weak. The analyst decides, in writing, and a rejected account stays in the report with the reason. |
| A website's records are read as more than they are | A registration after the stated start is a low-severity discrepancy, drafted at "possibly true" (B3), and the finding says a domain can be registered again; a missing capture or certificate is "cannot be checked", never a discrepancy. A website check neither confirms nor contradicts a role in the graph. |
| A registry is reached over plain HTTP | RDAP servers from the bootstrap file are used over HTTPS only, plain HTTP only on this machine for the synthetic registry. |
| Saving a page publishes it | A new Wayback Machine copy is public and permanent, so it is asked for per capture and meant for public records such as news; a candidate's profile is looked up in the archive, not saved to it. |
| Monitoring outlives its purpose | A watch stops by itself on withdrawn consent, on approval and on its end date, which cannot be later than the case's retention date or a year away. |
| Content from monitored sources carries markup | Feed and channel HTML is reduced to plain text by a parser before anything else sees it; feeds are parsed with defusedxml; reports autoescape. |
| Data kept longer than needed | Retention dates on every case; `purge-expired` deletes cases and their evidence files. |
| A malicious or broken bulk file | XML through defusedxml (no entities, no external references); zip size and compression-ratio limits; CSV field size limit; the import is one transaction, and a failed one leaves the previous snapshot in service. |
| Markup injected through names, notes or source data | Templates autoescape; the PDF renderer refuses every URL except the embedded PNG previews of saved pages, so nothing in a report can read a file or reach the network. |
| Server-side request forgery | Page captures are the one place a client's URL is fetched. The URL must be http or https on a web port, without credentials, and every address its host resolves to must be public. Then every connection the browser makes, for redirects and subresources too, goes through a loopback proxy that resolves the host itself, applies the same rule and connects to the address it checked, so a redirect or a DNS answer that changes between check and connect cannot reach the internal network. In Compose the browser runs in the capture container, which is not on the database's network. Unit tests send redirects and subresources at internal addresses; CI tries the database, the cloud metadata address and the API itself through the running stack. Import URLs come from the operator's command line, feeds from the operator's file; links from a source's own responses are checked against the expected path before they are followed. |
| A hostile page attacks the browser | The browser has no cookies, no stored state and no account; downloads, service workers and WebSockets are refused. In Compose it runs alone in the capture container: no database credentials, no evidence volume, read-only, no capabilities, a memory limit. The saved HTML is never rendered by this program, and evidence is downloaded as an attachment. |
| A screenshot built to exhaust memory | Screenshots come from the capture browser and are cut at 12,000 pixels; the report decodes them with Pillow's decompression-bomb limit. |
| A hostile image file attacks the decoder | Image decoders have a long record of security bugs, so the API never decodes an image: it checks the size and the first bytes, keeps the file as evidence and sends it to the capture service, which decodes it beside the browser, one at a time. Only JPEG, PNG, WebP, GIF and TIFF are opened, each by its own decoder; files over 20 MB, 50 megapixels or 20,000 pixels a side, 16-bit and float images, and truncated files are refused (even where WeasyPrint has told Pillow to load truncated ones). XMP is parsed with defusedxml. What the service sends back is validated again, and its preview must be a PNG within a size limit. Without a capture service (development, the demo) the same code decodes in the API's process. |
| A downloaded image reaches the internal network | Image downloads use the page captures' guard and egress proxy: public addresses, web ports, every redirect checked at the address that is connected to; the media type and the size are checked while the body arrives. |
| Image metadata exposes the candidate | A photo the candidate sent usually carries the place it was taken, which is often their home. The report shows such an image's country, not its coordinates or a map; the coordinates stay in the evidence for whoever is allowed to open it. |
| Reverse image search leaks or identifies | Links are offered only for images already public and not showing a person; the analyst opens them by hand and the engine fetches the public address. Nothing is uploaded to a search engine, there is no face search, and Yandex is not offered: Ukraine sanctions it. |
| Signals are taken as proof | Every signal is a pointer, worded as such in the report, which also says that metadata is easy to strip and forge. An image becomes a finding only when an analyst marks it relevant with a reason; drafted image findings start at "possibly true" (D3), or "probably true" when two or more warnings agree. |
| Exports carry personal data out of the system | A GEXF, GraphML or Maltego file holds the names of the candidate and of the people linked to them, and once downloaded it is beyond the access rules and the retention date. Exports go only to those who may see the case, are rate-limited, and each is written to the audit log with its format and size; the Maltego README says to keep the files under the case file's rules. |
| A name in register data attacks the tool it is exported to | Text XML cannot carry (control characters) is replaced before it is written, so a file always parses; every other character is escaped by the XML writer. CSV cells that start with `=`, `+`, `-` or `@` get an apostrophe, so a spreadsheet does not run them. The report's diagram escapes every name. |
| A link is read as more than it is | Links say what they rest on (a register, a court record, a claim) and whether the analyst confirmed it; the diagram dashes the rest, and a path that rests on a claim or an undecided match says so. People are joined by name, and the report says that too. |
| A stored register record is not what it says | The graph reads register records back from the evidence store, hash-checked; one that does not parse as a register record stops the graph with an integrity error rather than leaving a company out. |
| A forged capture result | The API and the capture service share a token; the service listens only on the internal browsing network. |
| Abuse or overload | Screening, captures, image uploads and downloads are rate-limited per user; every request body has a ceiling, checked by its declared length before it is read and counted when it has none, so an upload cannot fill memory before its route checks it; response and download sizes are bounded; every outbound call has a timeout. |
| A poisoned dependency or action | Installs only from `uv.lock`; CI actions pinned to commit hashes with a read-only token; `pip-audit` and gitleaks in CI. An advisory the audit accepts is listed in the CI step with its reason and an expiry date after which the step fails, and its reason has a test (`tests/unit/test_dependencies.py`). |

**Accepted risks.** The rate limiter is per process. Evidence files written in a transaction
that later rolls back stay on disk unreferenced (harmless, content-addressed). Evidence at
rest is not encrypted by the application: use disk encryption. One organisation per
deployment. In Compose, Chromium runs without its own sandbox, because Docker's default
seccomp profile does not allow the namespaces it needs; the capture container is the
boundary instead (`VETLAB_BROWSER_SANDBOX` stays on everywhere else). Telegram's channel
preview is a web page, not an API: a change in its markup shows up as a failed source and
in `make contract`. The embedded-thumbnail check misses edits by software that rewrites the
thumbnail, and small edits that do not show at thumbnail size. Country outlines are
generalised (1:50m), so a position within a few kilometres of a border or a coast may be
placed in the wrong country; the report says when another country is that close. The
reference library is compared when an image is added, not again when the library grows.

**Did we do a good job?** The access rules, the audit chain, the privileges of the
application role and the refusal of unsafe input each have tests (`tests/integration`); the
egress proxy, the capture browser and image downloads are tested against redirects,
subresources and addresses that must be refused (`tests/unit/test_netguard.py`,
`tests/unit/test_capture.py`, `tests/unit/test_image_download.py`); the decoder against
truncated, oversized, damaged and unsupported files (`tests/unit/test_inspect.py`); the
exports against the published GEXF schema, control characters and formula cells
(`tests/unit/test_exports.py`).
What is not tested here: a real attacker, the production network, and the real APIs beyond
the contract tests.

## Testing

- Unit tests for the core, with Hypothesis properties for folding, scoring, the perceptual
  hashes (each ignores a change of brightness) and the graph (every path is real and as short
  as any).
- Parsers tested against files the synthetic world writes independently from the published
  formats; HTTP adapters tested against the synthetic server over real HTTP; the capture
  browser tested with a real headless Chromium against a local site.
- Integration tests against PostgreSQL with the production roles, migrated through the real
  CLI command; in CI a missing database fails the run.
- The demo runs end to end in the tests and, inside the built image, in CI.
- Contract tests against the real APIs: `make contract`.
- Branch coverage has a floor in `pyproject.toml` that only moves up.
