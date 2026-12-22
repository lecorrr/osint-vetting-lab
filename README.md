# osint-vetting-lab

A workbench for pre-employment vetting with open sources: the checks an OSINT analyst at a
defence company runs before a candidate gets access to sensitive work, done the way they
must be done to stand up later.

A case starts with the candidate's written consent and a stated purpose. The screening
runs the candidate through sanctions and PEP lists, company registers and court records,
then follows every company the registers link them to and screens its co-owners too. It
checks the candidate's stated work history against what the registers record, and the
email addresses they declared against known data breaches. While the vetting runs, news,
forums and public Telegram channels are monitored for mentions of the candidate and their
companies, and pages worth keeping are saved as hashed screenshots by a browser that cannot
reach the internal network. Images the candidate submits or the analyst finds are read for
what their files say about them: the camera, the editing software, the dates, the GPS
position and its country, an embedded thumbnail that no longer matches the picture, and
perceptual hashes that recognise a known forged template. The websites of the candidate's
stated employers are checked against the domain registry, certificate transparency logs and
the Internet Archive, and their usernames against the platforms that publish an interface
for it; the searches an analyst runs by hand are written for each engine's syntax and
logged with what came of them. The people, companies and court
cases a case turns up are drawn as a graph, with the shortest path from the candidate to
everyone sanctioned, politically exposed or registered in a hostile state, and the graph
goes on to Gephi or Maltego for further work. Every record raised comes with the reasons it
was raised; an analyst confirms or rejects each one in writing. Findings carry an Admiralty grade (A1 to
F6) and a likelihood and impact, the policy's risk matrix gives each a level, and the
report comes out in Ukrainian and English with every claim tied to numbered, hashed
evidence.

Version 0.5.1. The roadmap at the end lists the parts still to come.

## Ground rules

- **Every person and company in this repository is invented.** The synthetic world uses
  Ukrainian register codes with a deliberately wrong check digit and UK company numbers with
  the unissued prefix `ZZ`, so they cannot be real ones.
- **No screening without consent.** A case records the candidate's consent, its date, the
  signed form and which kinds of source it covers. Sources outside it are not consulted, and
  the report says so. Withdrawn consent stops further screening.
- **Official sources, not people-search sites.** Registers, sanctions lists and court
  records; nothing scraped from data brokers.
- **No fake accounts and no face recognition.** Sock puppets, where an employer's policy
  allows them at all, are a matter for a written policy, not for tooling here. Pages are
  saved as an anonymous visitor sees them; nothing logs in anywhere. Images are compared by
  what they show as a whole, never by faces, and reverse image search is not offered for
  a photo of a person.
- **Nothing private goes to a search engine.** The program sends no queries to search
  engines: it writes them in each engine's documented syntax, and the analyst runs them by
  hand and logs what came of them. Names, employers, websites and usernames go into a
  query; a date of birth, an email address or a document number never does, whatever field
  it was typed into. Reverse image search is offered only for images already public, as
  links the analyst opens by hand; the engine fetches the image from where it was found.
  Images the candidate submitted are never offered. Yandex is left out: Ukraine has
  sanctioned it since 2017 and blocks its sites.
- **Platforms are asked through their own interfaces.** A username is looked up only where
  the platform publishes an interface for it: GitHub, GitLab, Codeberg, Bluesky, Mastodon
  (mastodon.social) and Hacker News. For the rest (Telegram, X, LinkedIn, Facebook and
  others) the program gives the profile address and the analyst opens it. Services of
  companies under Ukrainian sanctions, VK, OK and the other Mail.ru services, are left out.
  An account under the same name is a match for the analyst to decide, never a finding by
  itself: anyone may have taken the name.
- **Connections come from records.** The graph links people and companies only through
  register entries, court records and the candidate's own claims. A match the analyst
  rejected leaves nothing in it, a link nobody has decided is drawn as such, and a listing
  marks someone only once an analyst confirmed it. Registers publish no identifier for
  people, so people are joined by name; two namesakes could merge, and the report says so.
- **Sources' terms are kept.** Automated dark-web search through Ahmia was planned and
  dropped, because its terms forbid it. Breach exposure goes through Have I Been Pwned's
  API instead.
- **Monitoring ends with the vetting.** A watch stops when consent is withdrawn, the case
  is approved or its end date passes. Monitoring an employee needs its own legal basis
  and a new case.
- **The tool proposes; an analyst decides; a second person approves.** A name alone never
  makes a strong match. Rejected matches stay in the report with the reason, because ruling
  a namesake out is part of the work.
- **The report supports a decision; it does not make one.** The hiring decision rests with a
  person who has heard the candidate's explanation.
- **Personal data is kept for the purpose and no longer.** Each case has a retention date;
  `vetlab purge-expired` deletes expired cases with their evidence. The audit log keeps ids
  and counts only, so it can outlive them.

## The demo

`make demo` imports the synthetic world, screens three fictional candidates, monitors
fictional news sites, a forum, a news feed and two public channels for them, saves the
pages worth keeping, analyses the images in each case and writes each case's connections
for Gephi and Maltego beside its reports. Sample reports and exports from a run are in
[docs/samples](docs/samples).

| Candidate | What the screening and monitoring find | Overall |
|---|---|---|
| Оксана Ліщинська | A sanctioned woman with her name in Russian spelling, ruled out by birth date and citizenship; a sanctioned namesake of her business partner, ruled out too. Her declared company is confirmed. Monitoring finds a conference talk and a thank-you post: about her, and set aside as harmless. The photo of her diploma is an ordinary phone photo from Kharkiv. Both employers' websites were in use through her stated periods, and her username finds her own GitHub and Bluesky accounts. | No adverse findings |
| Тарас Остапчук | He declared no business interests. The register shows him as founder and 35% beneficial owner of a company whose other founder is a Russian joint-stock company on two sanctions lists. An article, a news item and a channel post say the same; a footballer with his name and a post signed "Т. Остапчук" are set aside. His address is in a breach with passwords. The article's photo of his company's warehouse carries a GPS position in Belgorod, Russia. The analyst's searches find the company's website, which is added to the case and looked up too. | Critical |
| Вероніка Савчин | Her CV places her at a UK and a Ukrainian company years before either was registered, in roles neither register shows her in. A US court case: her former employer sued her. A forum thread doubts the same dates; her public profile, saved as evidence, repeats the claims. Her address is in two breaches. Her reference letter was saved by Photoshop two years after it was photographed, its embedded thumbnail shows another job title and no seal, and it nearly matches a forged-letter template in the reference library. The two companies' websites were registered in 2021 and 2023, after she says she started there. A GitHub account under her username belongs to a namesake; a GitLab one is hers. | High |

## Quick start

Needs uv, Docker with Compose, `make`, `openssl`, and the Pango and HarfBuzz libraries
that WeasyPrint uses for PDFs (`libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0` on
Ubuntu; a desktop install has them).

```bash
make install   # dependencies from uv.lock
make browser   # the headless Chromium that page captures use
make env       # .env with generated database passwords and a capture token
make db        # PostgreSQL in Compose, then the migrations as the owner role
make demo      # the three cases; reports and connection exports in out/
make check     # format, lint, import rules, strict types, tests, coverage
```

Without `make browser` the demo still runs and says that it skipped the page captures.

One image file on its own, no database needed:

```bash
uv run vetlab image inspect photo.jpg          # camera, software, dates, GPS and country, signals
uv run vetlab image inspect photo.jpg --json
```

The whole stack in containers: database, migrations, the API on 127.0.0.1:8000, the
capture service and the monitoring scheduler.

```bash
make up
docker compose run --rm api user add alice --role analyst
```

## Using the API

Users are created from the command line, which prints their key once. Keys go in an
`Authorization: Bearer` header. Analysts see their own cases; supervisors see all and
approve, never their own.

```bash
KEY=vl_...   # from `vetlab user add`
curl -s -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
  -d @case.json http://127.0.0.1:8000/v1/cases
curl -s -H "Authorization: Bearer $KEY" -F given_on=2026-12-17 \
  -F scopes=sanctions_pep -F scopes=company_registers -F scopes=court_records \
  -F document=@consent.pdf http://127.0.0.1:8000/v1/cases/$CASE/consent
curl -s -X POST -H "Authorization: Bearer $KEY" http://127.0.0.1:8000/v1/cases/$CASE/screenings
curl -s -H "Authorization: Bearer $KEY" http://127.0.0.1:8000/v1/cases/$CASE/matches
curl -s -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
  -d '{"confirm": false, "reason": "Born 1968; the candidate was born in 1991."}' \
  http://127.0.0.1:8000/v1/cases/$CASE/matches/$MATCH/decision
curl -s -X PUT -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
  -d '{"sources": ["gdelt", "feeds", "telegram"], "interval_hours": 24, "ends_on": "2027-01-31"}' \
  http://127.0.0.1:8000/v1/cases/$CASE/watch
curl -s -H "Authorization: Bearer $KEY" http://127.0.0.1:8000/v1/alerts
curl -s -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
  -d '{"url": "https://news.example.org/article", "hit_id": "'$HIT'", "archive": true}' \
  http://127.0.0.1:8000/v1/cases/$CASE/captures
curl -s -H "Authorization: Bearer $KEY" -F file=@letter.jpg -F provenance=submitted \
  -F depicts=document -F "note=Reference letter from the candidate" \
  http://127.0.0.1:8000/v1/cases/$CASE/images
curl -s -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
  -d '{"url": "https://news.example.org/media/photo.jpg", "depicts": "place", "note": "Photo in the article", "hit_id": "'$HIT'"}' \
  http://127.0.0.1:8000/v1/cases/$CASE/images/download
curl -s -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
  -d '{"kind": "domain", "value": "borei-tech.example", "note": "Company site from the article"}' \
  http://127.0.0.1:8000/v1/cases/$CASE/identifiers
curl -s -H "Authorization: Bearer $KEY" http://127.0.0.1:8000/v1/cases/$CASE/search-plan
curl -s -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
  -d '{"kind": "search", "target": "google", "plan_key": "'$PLAN_KEY'", "outcome": "nothing_relevant"}' \
  http://127.0.0.1:8000/v1/cases/$CASE/search-log
curl -s -H "Authorization: Bearer $KEY" http://127.0.0.1:8000/v1/cases/$CASE/graph
curl -s -o connections.gexf -H "Authorization: Bearer $KEY" \
  "http://127.0.0.1:8000/v1/cases/$CASE/graph/export?format=gexf"
curl -s -X POST -H "Authorization: Bearer $KEY" http://127.0.0.1:8000/v1/cases/$CASE/findings/draft
curl -s -o report.pdf -H "Authorization: Bearer $KEY" \
  "http://127.0.0.1:8000/v1/cases/$CASE/report?language=uk&format=pdf"
```

| Route | What it does |
|---|---|
| `POST /v1/cases` | open a case: purpose, legal basis, the candidate, their stated history |
| `POST /v1/cases/{id}/consent` | record consent (form fields and an optional signed PDF or image) |
| `POST /v1/cases/{id}/consent/withdrawal` | record that consent was withdrawn |
| `POST /v1/cases/{id}/screenings` | screen every source the consent covers (rate-limited) |
| `POST/GET /v1/cases/{id}/identifiers` | the case's usernames and websites; the analyst adds those they found, saying where |
| `GET /v1/cases/{id}/websites` | what the registry, the certificate logs and the archive said about each website at the last screening |
| `GET /v1/cases/{id}/search-plan` | queries in each search engine's syntax, and profile addresses to open by hand |
| `POST/GET /v1/cases/{id}/search-log` | record a search that was run by hand and what came of it |
| `GET /v1/cases/{id}/matches`, `.../checks` | what the latest screening raised |
| `POST /v1/cases/{id}/matches/{match}/decision` | confirm or reject, with a reason |
| `GET/PUT/DELETE /v1/cases/{id}/watch` | the case's monitoring: sources, interval, end date |
| `POST /v1/cases/{id}/watch/runs` | run the watch now (rate-limited) |
| `GET /v1/cases/{id}/hits?status=` | mentions monitoring found, with reasons |
| `POST /v1/cases/{id}/hits/{hit}/decision` | relevant or not, with a reason |
| `GET /v1/alerts` | undecided strong and possible mentions in the cases you can see |
| `POST /v1/cases/{id}/captures`, `GET .../captures` | save a public page as evidence (rate-limited) |
| `POST /v1/cases/{id}/images` | add an image file (multipart): provenance, what it shows, a note (rate-limited) |
| `POST /v1/cases/{id}/images/download` | download an image found on a public page (rate-limited) |
| `GET /v1/cases/{id}/images?status=` | the case's images, with facts, signals and reverse-search links |
| `POST /v1/cases/{id}/images/{image}/decision` | relevant or not, with a reason |
| `GET /v1/cases/{id}/graph` | the case's connections: people, companies, court cases, each link with its basis, status and evidence, and the paths to risks |
| `GET /v1/cases/{id}/graph/paths?to=` | the shortest paths from the candidate to one node, firm ones first |
| `GET /v1/cases/{id}/graph/export?format=gexf\|graphml\|maltego` | the connections as a file for Gephi, other graph tools or Maltego (rate-limited, audited) |
| `POST /v1/cases/{id}/findings/draft` | draft graded findings from confirmed matches, discrepancies, relevant mentions and relevant images |
| `GET/POST/PUT/DELETE /v1/cases/{id}/findings...` | review and edit findings |
| `POST /v1/cases/{id}/approval` | a supervisor's sign-off; the case is read-only after it |
| `GET /v1/cases/{id}/report?language=uk\|en&format=pdf\|html` | the report |
| `GET /v1/cases/{id}/evidence/{evidence}` | an evidence file, with its SHA-256 in a header |
| `GET /v1/audit/verification` | check the audit log's hash chain (supervisors) |

The OpenAPI description is at `/openapi.json`.

## Sources

| Source | Covers | Access | How it is used |
|---|---|---|---|
| OpenSanctions | sanctions lists of many countries (Ukraine's NSDC, EU, UK, US and others), PEPs, wanted and debarment lists | bulk file, no key | imported; screened locally |
| Ukraine's Unified State Register (ЄДР) | legal entities, founders with their shares, beneficial owners, heads | bulk file (UO.zip), no key | imported; screened locally |
| Companies House | UK companies and their officers | free API key | queried per case |
| CourtListener | United States case law | free API token | queried per case |
| Have I Been Pwned | known data breaches | paid API key | the candidate's declared addresses, per case |
| GDELT DOC 2.0 | worldwide online news of the last three months | no key | monitoring |
| News and forum feeds | RSS and Atom feeds the operator lists | none | monitoring |
| Telegram | public channels the operator lists, through `t.me/s/` | no key, no account | monitoring |
| Wayback Machine | archived copies of web pages, and the capture index of a site | free keys to save; none to look up | saved pages; a website's captures by month |
| RDAP (registries, through IANA's bootstrap file) | domain registrations: dates, registrar, name servers | no key | the case's websites |
| crt.sh | certificates logged for a domain (certificate transparency) | no key | the case's websites |
| GitHub, GitLab, Codeberg, Bluesky, Mastodon, Hacker News | whether a username exists, its shown name and creation date | no key (a GitHub token raises the hourly limit) | the case's usernames |

Bulk sources are screened against a local import, so the candidate's name never leaves the
machine for them. The other sources do receive the name, the address, the website or the
username; the consent form should say so, and the consent scopes (`breach_exposure`,
`media`, `web_pages`, `domain_records`, `online_accounts`, `web_search`) decide which run.

**Monitoring.** List feeds and public channels in `deploy/monitoring.yaml` (the API and the
scheduler read it). GDELT is searched for the candidate's name in Latin script, and for the
Latin names of their confirmed companies; GDELT matches the full text, so a title that does
not show the name still counts, as a possible mention. Channels are searched with the part
of the surname every grammatical case keeps ("Ліщинськ" for Ліщинська), and every item is
then checked for the full name in any case, or a confirmed company. `vetlab monitor run-due`
runs what is due; Compose runs it hourly in the `scheduler` container.

**Breaches.** Set `VETLAB_HIBP_API_KEY`. Only addresses the candidate declared are checked.
`make contract` uses HIBP's free test key against its test accounts.

**Saved pages.** `POST .../captures` opens the page in a headless Chromium with no cookies
and no account, and stores a full-page screenshot and the rendered HTML. The Wayback
Machine's newest copy is looked up; `"archive": true` asks it for a new public copy, which
needs `VETLAB_WAYBACK_ACCESS_KEY` and `VETLAB_WAYBACK_SECRET_KEY` and suits news articles
rather than a candidate's own profile. Sites such as Instagram and X refuse the archive.

**Images.** An image is added as a file (`submitted` by the candidate, or saved by the
analyst) or downloaded from the public page where it was found, through the same egress
guard as page captures. The original is kept as evidence and never decoded by the API: in
the Compose stack the capture service's container downloads and decodes it, within limits
(20 MB, 50 megapixels, JPEG, PNG, WebP, GIF and TIFF only), and sends back its facts and a
fresh PNG preview. What it reports:

- the camera, the software (EXIF and XMP), when the photo was taken and when the file was
  saved again;
- the GPS position and the country it lies in, from Natural Earth's outlines, with Crimea
  as Ukraine; a hostile state, or one within about 5 km, is flagged;
- the thumbnail cameras embed in the file, compared block by block with the picture: an
  editor that does not rewrite it leaves the original there;
- perceptual hashes (average, difference and DCT), compared with the case's other images
  and with the reference library.

The reference library holds fingerprints of images known to be forged or reused (a
document template sold online, a stock photo behind fake profiles), never the pictures:
`vetlab reference add FILE --label "..." --note "..."`, `vetlab reference list`,
`vetlab reference remove ID`. For a public image that does not show a person, the report
links to Google Lens, Bing Visual Search and TinEye with the image's address. The report
places the candidate's own photos by country only, because their coordinates are usually
the candidate's home; the coordinates stay in the evidence. Like a mention, each image is
judged relevant or not with a reason, and none may wait when the case is approved.

**Websites and usernames.** The candidate gives a website with each stated employer and
the usernames they use online; a username in a declared profile address on a known
platform (`https://github.com/name`) counts too. The analyst adds what their research turns
up, with a note saying where. At each screening the registry, the certificate logs and the
archive are asked about every website, and each employer's website is compared with the
stated period: a registration after the stated start is a discrepancy of low severity,
since a domain can be registered again or an employer may have used another one, and
captures or certificates within the period confirm that the site was in use. Each platform
is asked about each username; a name the platform's rules do not allow is not sent to it.
crt.sh is a busy community service and is asked once per domain, five seconds apart.

**Searches by hand.** `GET .../search-plan` writes the policy's search templates (in
`policy.yaml` under `searches`) for every spelling of the name, every stated employer,
website and username, in the syntax each engine documents: phrases, `site:`, `filetype:`,
and `intitle:` where the engine has it (Bing, DuckDuckGo, Brave; Google's help does not
lists it), with a language limit where one exists (`language:` on Bing, `lang:` on Brave).
A query an engine cannot run as written is not offered to it, and the plan says why. Each
search the analyst runs is logged with its outcome, and a relevant one with a note; the
report lists the log and how much of the plan has no record of being run.

**The dark web.** Ahmia's terms of service forbid automated queries, so this tool does not
search it. Where a dark-web search is part of the vetting, an analyst does it by hand in Tor
Browser from the research environment (0.6) and records the result as a finding with its
evidence.

**OpenSanctions.** Download `targets.simple.csv` of the default collection and import it:
`uv run vetlab import opensanctions https://data.opensanctions.org/datasets/latest/default/targets.simple.csv`.
The bulk data is free for non-commercial use; screening for an employer is commercial use
and needs [their data licence](https://www.opensanctions.org/licensing/).

**ЄДР.** The Ministry of Justice publishes UO.zip on [data.gov.ua](https://data.gov.ua/dataset/a1799820-195b-4982-8141-6e84f58103e7)
(CC BY 4.0). Since 19 January 2026 it leaves out addresses, contacts and activity codes.
data.gov.ua refuses downloads from data centre addresses, so fetch it from a home
connection. Check the file against the parser before importing it, then import it:

```bash
uv run vetlab inspect-edr ~/Downloads/UO.zip --limit 50000   # field shapes, no names
uv run vetlab import edr ~/Downloads/UO.zip
```

The parser reads the register's own small grammars: founders with their hryvnia shares,
beneficial owners with direct and indirect percentages, a filed reason when there is no
beneficial owner, heads marked "- керівник". A company can appear twice in the export, live
and terminated; the live record is kept.

**Companies House and CourtListener.** Set `VETLAB_COMPANIES_HOUSE_API_KEY` and
`VETLAB_COURTLISTENER_TOKEN` in `.env`. `make contract` checks these adapters and the new
ones against the real services with public records only: a long-dissolved company, a
landmark case, an institution's name in the news, an official channel, a government home
page, HIBP's test account, the reserved domain example.com, the platforms' own accounts and
a username no one holds.

## How matching works

Names are folded before they are compared, so that the usual differences between Ukrainian,
Russian and English spellings of one name disappear: "Ліщинська", "Лищинская" and
"Lishchinskaya" all become `lisinska`. Romanisation follows the official Ukrainian system
of 2010. Given names are compared through a table of equivalents (Олена, Елена, Helen),
patronymics through the father's name they are built from (Миколайович and Николаевич
agree). The parts of a name are matched in whatever order the record writes them.

A surname or given name that differs is not made up for by the other parts agreeing. A birth
date is compared at the record's own precision: a year, a month or a day. A strong match
needs an independent identifier to agree: a birth date, or for organisations a register
code. Organisation names are compared without legal forms, quotes or the country notes the
Ukrainian register adds ("(РОСІЙСЬКА ФЕДЕРАЦІЯ)"), which it also reads as the country.

In free text (news, posts) a mention needs the surname and the given name, or an equivalent,
within two words of each other, in any grammatical case: "Тарасом Остапчуком" is found,
"Ігор Остапчук" and "Тарас Остапенко" are not. A surname with an initial is a weak
mention; a confirmed company named in the same text makes a mention strong.

An account found under a username is strong when the candidate declared its profile, or
declared the username and the account shows their name; possible when a declared username
has no name on it, or a username the analyst found shows the name; weak when it shows
another name. A birth date is never on an account, so its absence is not a reason.

## Grading and risk

Each source has a reliability grade in `policy.yaml` (registers get B, not A: companies
file their own data and registrars do not verify it). A finding drafted from a match gets a
credibility from how well the record matched; the analyst can change both. Likelihood and
impact default per risk category and go through the policy's 5x5 matrix to a level: low,
medium, high or critical, each with its suggested handling. The overall rating is the
highest level found. Copy `src/vetlab/policy.yaml`, change it and point
`VETLAB_POLICY_FILE` at the copy; it is validated at startup.

## Connections

A case's graph is built from what the case already holds, and nothing is searched again:

- the candidate's matches in the registers and court records, confirmed or still undecided;
- the companies those matches name, expanded from the register records kept as evidence,
  so their other founders, beneficial owners and heads appear with their shares;
- the stated history, with each claimed employer and, from the evidence its check kept,
  the company's officers or founders;
- second-hop listings: a company the candidate is linked to, or its co-owner, on a
  sanctions or PEP list;
- relevant mentions, counted on the person or company they name.

Each link has a basis (a register, a court record, the candidate's claim) and a status:
confirmed, waiting for the analyst, unverified (a claim no register can check) or
contradicted (a claim a register contradicts). A link is firm when it rests on a register or
court record the analyst confirmed. Nodes are flagged for sanctions, PEP status, a hostile
state (from the country the register records) and court cases. A path question asks for the
shortest paths from the candidate to a node, up to four steps, firm ones first; the report
and the API give the best path to every flagged node, with the evidence each step rests on.

The report's Connections section draws the graph, the candidate in the middle and each ring
one step further out, and lists the paths to risks.

**Gephi.** `format=gexf` gives GEXF 1.3 with the report's layout and colours; open it with
File, Open. Every node and edge carries its attributes (kind, identifier, country, flags,
distance, basis, status, evidence) for filters and the Data Laboratory. The tests validate
the file against the format's published RELAX NG schema.

**Maltego.** `format=maltego` gives a ZIP of CSV tables, one per kind of link (person to
company, company to company, person to court case), for the "Import a 3rd Party Table"
wizard of Maltego Graph (Desktop); the README.txt inside walks through it. The first two
columns are the two entities, headed by their Maltego type (`maltego.Person`,
`maltego.Company`, and `maltego.Phrase` for court cases); the rest belong on the link. A
cell that a spreadsheet would run as a formula starts with an apostrophe.

**Other tools.** `format=graphml` gives GraphML for yEd, Cytoscape, NetworkX or Neo4j.

An exported file leaves the system's access rules and retention behind, so each export is
written to the audit log with its format and size.

## Evidence and the audit log

Every source response, register record, screenshot, saved page and image a match, mention
or finding rests on is stored once,
under its SHA-256, and checked against the hash whenever it is read. Imported register files
are recorded with their hash too, so a finding traces back to the exact file. The audit log
is a hash chain: changing or removing an entry breaks every hash after it, and
`vetlab audit-verify` says where. The database refuses UPDATE, DELETE and TRUNCATE on it, and
the application's role has no such rights anyway.

## Layout

```
src/vetlab/
  core/        names, matching, grading, risk, claims, image signals, perceptual hashes,
               country lookup, the connections graph and its paths, websites, accounts
               and search plans: pure functions, no I/O
  sources/     one adapter per source, plus the HTTP layer, the egress guard and downloaders
  imaging/     decoding image files within limits; the bundled country outlines
  db/          schema, migrations, imports and searches over the registers
  reporting/   the report as data, its translations, the connections diagram, HTML and PDF
  exports/     the connections as GEXF, GraphML and CSV tables for Maltego
  synthetic/   the fictional world and media in each source's format, and a local server
  services/    the use cases: access rules, transactions, audit
  api/         HTTP routes over the services
  capture_service.py   pages, image downloads and image decoding, for its own container
  cli.py       setup, imports, demo, monitoring timer, image inspection, operations
scripts/build_countries.py   rebuilds the country outlines from their sources
config, Compose, CI: policy.yaml, deploy/monitoring.yaml, compose.yaml, deploy/postgres,
.github/workflows
```

[ARCHITECTURE.md](ARCHITECTURE.md) has the module rules, the data model and the threat
model.

## Roadmap

1. **0.1** Cases, consent, screening of registers and sanctions, review, graded findings,
   risk matrix, bilingual reports, evidence and audit.
2. **0.2** Monitoring of GDELT, news and forum feeds and public Telegram channels, with
   alerts and judged mentions; breach exposure through Have I Been Pwned; public pages and
   profiles saved as hashed evidence with a Wayback copy. The dark web through Ahmia was
   dropped: its terms forbid automated queries.
3. **0.3** Images: EXIF, XMP and GPS with the country, embedded thumbnails checked against
   the picture, perceptual hashes against the case and a reference library, decoding in the
   capture service's container, reverse-search links for Google Lens, Bing and TinEye.
   Yandex was dropped: Ukraine has sanctioned it.
4. **0.4** Link analysis: a graph of people, companies, court cases and roles built from the
   case's records, path questions, a diagram in the report, export to Gephi (GEXF), Maltego
   (CSV tables) and GraphML.
5. **0.5** Search toolkit: employers' websites checked against RDAP, certificate
   transparency and the Wayback Machine's capture index; usernames looked up on six
   platforms through their own interfaces, with profile addresses for the rest; search
   plans in each engine's operator syntax and a log of the searches run by hand. *This
   version.*
6. **0.6** Research environment: an isolated VM whose traffic leaves only through WireGuard
   or Tor, per-source rate limits, leak tests, built with Ansible; the capture service
   moves there, and manual dark-web work is recorded from it.
7. Ukrainian court decisions and tax debtors, as far as their open data allows; then 1.0.

## Licence

MIT. The synthetic world is free to reuse. Real data you import keeps its own licence.

The country outlines in `src/vetlab/imaging/countries.json.gz` are derived from
[Natural Earth](https://www.naturalearthdata.com/) 1:50m admin-0 countries (public domain)
through [world-atlas](https://github.com/topojson/world-atlas) 2.0.2 (ISC, Mike Bostock),
with country names from [i18n-iso-countries](https://github.com/michaelwittig/node-i18n-iso-countries)
7.14.0 (MIT, widdix GmbH).
