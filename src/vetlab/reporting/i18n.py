"""Every fixed text of the report, in Ukrainian and English."""

from collections.abc import Mapping

TEXT: dict[str, tuple[str, str]] = {
    "title": ("Звіт про перевірку кандидата", "Candidate vetting report"),
    "confidential": (
        "Конфіденційно: містить персональні дані. Обробка лише з метою, зазначеною нижче.",
        "Confidential: contains personal data. Process only for the purpose below.",
    ),
    "confidential_short": ("Конфіденційно", "Confidential"),
    "draft": ("ЧЕРНЕТКА: не затверджено керівником", "DRAFT: not approved by a supervisor"),
    "generated": ("Сформовано", "Generated"),
    "reference": ("Номер справи", "Case reference"),
    "summary": ("Підсумок", "Summary"),
    "overall": ("Загальний рівень ризику", "Overall risk"),
    "no_findings": ("Несприятливої інформації не виявлено.", "No adverse information found."),
    "decision_support": (
        "Звіт підтримує рішення, але не ухвалює його. Рішення щодо найму "
        "ухвалює уповноважена особа з урахуванням пояснень кандидата.",
        "This report supports a decision; it does not make one. The hiring "
        "decision rests with an authorised person, who hears the candidate's "
        "explanation first.",
    ),
    "case": ("Справа", "Case"),
    "position": ("Посада", "Position"),
    "purpose": ("Мета перевірки", "Purpose"),
    "legal_basis": ("Правова підстава", "Legal basis"),
    "consent": ("Згода кандидата", "Candidate's consent"),
    "consent_given": ("надана", "given"),
    "consent_scope": ("Обсяг згоди", "Consent covers"),
    "consent_document": ("Підписана форма", "Signed form"),
    "analyst": ("Аналітик", "Analyst"),
    "approver": ("Затвердив", "Approved by"),
    "retention": ("Зберігати до", "Keep until"),
    "subject": ("Особа, що перевіряється", "Person vetted"),
    "name": ("Ім'я", "Name"),
    "latin": ("Латиницею", "In Latin script"),
    "birth_date": ("Дата народження", "Date of birth"),
    "citizenship": ("Громадянство", "Citizenship"),
    "declared_interests": ("Задекларовані бізнес-інтереси", "Declared business interests"),
    "declared_none": ("Задекларовано відсутність", "Declared none"),
    "declared_listed": ("Див. заявлену історію", "See the stated history"),
    "findings": ("Висновки", "Findings"),
    "finding": ("Висновок", "Finding"),
    "category": ("Категорія", "Category"),
    "grade": ("Оцінка (Адміралтейська)", "Grade (Admiralty)"),
    "likelihood": ("Імовірність", "Likelihood"),
    "impact": ("Вплив", "Impact"),
    "level": ("Рівень", "Level"),
    "evidence": ("Докази", "Evidence"),
    "matrix": ("Матриця ризиків", "Risk matrix"),
    "matrix_note": (
        "Число в клітинці: кількість висновків з такими імовірністю і впливом.",
        "A number in a cell counts the findings with that likelihood and impact.",
    ),
    "history": ("Заявлена історія та реєстри", "Stated history against the registers"),
    "role": ("Роль", "Role"),
    "period": ("Період", "Period"),
    "number": ("Реєстраційний номер", "Registration number"),
    "other_checks": ("Інші перевірки", "Other checks"),
    "matches": ("Розглянуті збіги", "Matches reviewed"),
    "matches_note": (
        "Інструмент лише пропонує збіги; кожен підтверджує або відхиляє аналітик "
        "з письмовим обґрунтуванням. Відхилені збіги наведено, щоб було видно, "
        "що їх розглянуто.",
        "The tool only proposes matches; an analyst confirms or rejects each with "
        "a written reason. Rejected matches are listed so that it is clear they "
        "were considered.",
    ),
    "match_status": ("Рішення", "Decision"),
    "decided": ("Рішення ухвалив", "Decided by"),
    "reason_note": ("Обґрунтування", "Reason"),
    "how_linked": ("Зв'язок з особою", "Link to the person"),
    "connections": ("Зв'язки", "Connections"),
    "connections_note": (
        "Зв'язки зібрано з підтверджених і ще не вирішених збігів, заявленої історії та "
        "записів реєстрів, збережених як докази; нових пошуків не проводилося. Людей "
        "реєстри не позначають ідентифікатором, тож їх зіставлено за іменем.",
        "The connections come from the confirmed and undecided matches, the stated "
        "history and the register records kept as evidence; nothing was searched again. "
        "Registers give people no identifier, so people are joined by name.",
    ),
    "connections_legend": (
        "Коло: особа; квадрат: організація; ромб: судова справа. Червоним позначено "
        "санкції, ПЗО, державу-агресора та судові справи. Суцільна лінія спирається на "
        "запис реєстру чи суду, підтверджений аналітиком; пунктирна лінія спирається на "
        "заяву кандидата або ще не вирішений збіг.",
        "Circle: person; square: organisation; diamond: court case. Red marks sanctions, "
        "politically exposed persons, hostile states and court cases. A solid line rests "
        "on a register or court record the analyst confirmed; a dashed line on the "
        "candidate's own claim or on a match not yet decided.",
    ),
    "diagram_title": ("Схема зв'язків кандидата", "Diagram of the candidate's connections"),
    "risk_paths": ("Шляхи до ризиків", "Paths to risks"),
    "path": ("Шлях", "Path"),
    "paths_note": (
        "Найкоротший шлях від кандидата до кожного позначеного ризиком вузла. Стрілка "
        "вказує від того, хто має роль, до організації чи справи, де вона є.",
        "The shortest path from the candidate to each node marked with a risk. An arrow "
        "points from whoever holds a role to the organisation or case they hold it in.",
    ),
    "path_basis": ("Підстава", "Basis"),
    "path_firm": ("записи реєстрів і судів", "register and court records"),
    "path_weak": (
        "частково на заяві кандидата або не вирішеному збігу",
        "partly on the candidate's claim or an undecided match",
    ),
    "no_risk_paths": (
        "Серед зв'язків немає санкцій, ПЗО, держав-агресорів чи судових справ.",
        "No sanctions, politically exposed persons, hostile states or court cases "
        "among the connections.",
    ),
    "score": ("Оцінка збігу", "Match score"),
    "sources": ("Джерела", "Sources consulted"),
    "source": ("Джерело", "Source"),
    "status": ("Стан", "Status"),
    "reliability": ("Надійність", "Reliability"),
    "results": ("Результатів", "Results"),
    "snapshot": ("Знімок даних (SHA-256)", "Data snapshot (SHA-256)"),
    "limitations": ("Обмеження", "Limitations"),
    "methodology": ("Методологія", "Methodology"),
    "evidence_list": ("Перелік доказів", "Evidence"),
    "retrieved": ("Отримано", "Retrieved"),
    "locator": ("Адреса", "Location"),
    "signoff": ("Підписи", "Sign-off"),
    "reliability_scale": ("Надійність джерела", "Source reliability"),
    "credibility_scale": ("Достовірність інформації", "Information credibility"),
    "none": ("немає", "none"),
    "page": ("Сторінка", "Page"),
    "emails": ("Адреси електронної пошти (вказані кандидатом)", "Email addresses (declared)"),
    "profiles": ("Публічні профілі (вказані кандидатом)", "Public profiles (declared)"),
    "usernames": ("Імена користувачів (вказані кандидатом)", "Usernames (declared)"),
    "website": ("Вебсайт", "Website"),
    "websites": ("Вебсайти", "Websites"),
    "websites_note": (
        "Записи реєстру доменів (RDAP), журналів прозорості сертифікатів (crt.sh) та архіву "
        "інтернету (Wayback Machine). Жоден не повний: домен могли зареєструвати повторно, "
        "сертифікати рідко журналювали до 2018 року, а архів зберігає те, що встиг знайти. "
        "Тож записи можуть підтвердити, що сайт працював, але відсутність знімка чи "
        "сертифіката нічого не доводить.",
        "Records of the domain registry (RDAP), the certificate transparency logs (crt.sh) "
        "and the Internet Archive (Wayback Machine). None is complete: a domain can be "
        "registered again, certificates were rarely logged before 2018, and the archive keeps "
        "what it happened to find. So the records can confirm that a site was in use, but a "
        "missing capture or certificate proves nothing.",
    ),
    "website_of": ("сайт організації", "website of"),
    "registry": ("Реєстр доменів", "Domain registry"),
    "registered": ("зареєстровано", "registered"),
    "registrar": ("реєстратор", "registrar"),
    "certificates": ("Сертифікати", "Certificates"),
    "certificates_count": ("{count}, з {first} по {last}", "{count}, from {first} to {last}"),
    "issuers": ("видавці", "issuers"),
    "internet_archive": ("Архів інтернету", "Internet Archive"),
    "archive_months": (
        "знімки за {months} міс., з {first} по {last}",
        "captures in {months} months, from {first} to {last}",
    ),
    "accounts": ("Імена користувачів на платформах", "Usernames on platforms"),
    "accounts_note": (
        "Кожну платформу запитано через її офіційний інтерфейс. Обліковий запис під тим самим "
        "іменем не обов'язково належить кандидатові: рішення аналітика наведено серед збігів. "
        "Платформи без такого інтерфейсу перевіряються вручну (див. пошук вручну).",
        "Each platform was asked through its official interface. An account under the same "
        "name is not necessarily the candidate's: the analyst's decisions are among the "
        "matches. Platforms without such an interface are checked by hand (see the searches).",
    ),
    "username": ("Ім'я користувача", "Username"),
    "searches": ("Пошук вручну", "Searches run by hand"),
    "searches_note": (
        "Програма не надсилає запитів пошуковим системам: їхні умови забороняють "
        "автоматизовані запити, а результати однаково читає аналітик. Програма складає "
        "запити в синтаксисі кожної системи, аналітик виконує їх і записує результат. У запити "
        "не потрапляють дата народження, адреси електронної пошти чи номери документів.",
        "The program sends no queries to search engines: their terms forbid automated "
        "queries, and the analyst reads the results anyway. The program writes the queries in "
        "each engine's syntax; the analyst runs them and records what came of them. Dates of "
        "birth, email addresses and document numbers are never put into a query.",
    ),
    "search_when": ("Коли", "When"),
    "search_where": ("Де", "Where"),
    "search_query": ("Запит або адреса", "Query or address"),
    "search_outcome": ("Результат", "Outcome"),
    "search_unplanned": ("поза планом", "not from the plan"),
    "search_unlogged": (
        "З плану не записано виконання {queries} з {planned} запитів і {profiles} з "
        "{planned_profiles} адрес профілів.",
        "Of the plan, {queries} of {planned} queries and {profiles} of {planned_profiles} "
        "profile addresses have no record of being run.",
    ),
    "no_searches": ("Пошук вручну не записано.", "No searches were recorded."),
    "monitoring": ("Моніторинг медіа", "Media monitoring"),
    "monitoring_note": (
        "Новини, форуми та публічні канали переглядалися за розкладом на згадки особи та "
        "компаній, підтверджених як її. Кожну згадку аналітик визнав такою, що стосується "
        "справи, або ні, з письмовим обґрунтуванням.",
        "News, forums and public channels were read on a schedule for mentions of the person "
        "and of the companies confirmed as theirs. The analyst judged each mention relevant "
        "or not, with a written reason.",
    ),
    "watch_schedule": ("Розклад", "Schedule"),
    "every_hours": ("кожні {hours} год, до {until}", "every {hours} h, until {until}"),
    "watch_state": ("Стан", "State"),
    "watch_active": ("триває", "running"),
    "watch_stopped": ("зупинено", "stopped"),
    "runs": ("Запусків", "Runs"),
    "period_covered": ("Охоплений період", "Period covered"),
    "items_read": ("Прочитано", "Items read"),
    "hits_found": ("Згадок", "Mentions"),
    "runs_ok": ("успішно: {ok} з {runs}", "succeeded: {ok} of {runs}"),
    "relevant_hits": ("Згадки, що стосуються справи", "Mentions relevant to the vetting"),
    "dismissed_hits": ("Відхилені згадки", "Mentions set aside"),
    "pending_hits": ("Згадки, що чекають рішення", "Mentions awaiting a decision"),
    "published": ("Опубліковано", "Published"),
    "saved_page": ("збережена сторінка", "saved page"),
    "captures": ("Збережені вебсторінки", "Saved web pages"),
    "captures_note": (
        "Сторінку відкривав браузер без облікового запису та без збережених даних, тож знімок "
        "показує те, що бачив будь-який відвідувач. Повний знімок і HTML збережено як докази; "
        "тут показано верх сторінки.",
        "Each page was opened by a browser with no account and no stored data, so the capture "
        "shows what any visitor saw. The full screenshot and the HTML are kept as evidence; "
        "the top of the page is shown here.",
    ),
    "captured_at": ("Збережено", "Saved"),
    "requested_url": ("Запитана адреса", "Requested address"),
    "final_url": ("Кінцева адреса", "Final address"),
    "http_status": ("Відповідь сервера", "Server answer"),
    "incomplete": ("сторінка не завантажилася повністю", "the page did not finish loading"),
    "truncated": ("знімок обрізано знизу", "the screenshot is cut off at the bottom"),
    "refused": (
        "заблоковано запитів до непублічних адрес",
        "requests to non-public addresses refused",
    ),
    "screenshot_html": ("Знімок / HTML", "Screenshot / HTML"),
    "archive": ("Копія у Wayback Machine", "Wayback Machine copy"),
    "screening_sources": ("Джерела перевірки", "Screening sources"),
    "images": ("Зображення", "Images"),
    "images_note": (
        "Кожне зображення збережено як отримане; його розкодовано окремо від бази даних, "
        "а тут показано новий PNG, створений із пікселів. Ознаки нижче вказують, куди "
        "дивитися, але самі нічого не доводять: метадані легко видалити й не важко підробити. "
        "Кожне зображення аналітик визнав таким, що стосується справи, або ні, з письмовим "
        "обґрунтуванням.",
        "Each image is kept as received; it was decoded away from the database, and what is "
        "shown here is a new PNG made from its pixels. The signs below say where to look but "
        "prove nothing on their own: metadata is easy to remove and not hard to forge. The "
        "analyst judged each image relevant or not, with a written reason.",
    ),
    "image_what": ("Що це", "What it is"),
    "image_origin": ("Звідки", "Where it came from"),
    "image_from_hit": ("зі згадки", "from the mention"),
    "image_file": ("Файл", "File"),
    "image_signals": ("Ознаки", "Signs"),
    "image_map": ("Карта", "Map"),
    "reverse_search": ("Зворотний пошук", "Reverse image search"),
    "image_preview": ("Зображення", "The image"),
    "image_thumbnail": ("Мініатюра, вбудована у файл", "Thumbnail embedded in the file"),
    "added": ("Додано", "Added"),
    "kilobytes": ("{size} КБ", "{size} KB"),
}

IMAGE_PROVENANCE = {
    "submitted": ("надав кандидат", "submitted by the candidate"),
    "found_online": ("знайдено у відкритих джерелах", "found online"),
    "other": ("додав аналітик", "added by the analyst"),
}

IMAGE_DEPICTS = {
    "document": ("документ", "document"),
    "place": ("місце", "place"),
    "object": ("предмет", "object"),
    "person": ("людина", "person"),
    "other": ("інше", "other"),
}

IMAGE_FACTS = {
    "camera": ("Камера", "Camera"),
    "software": ("Програма", "Software"),
    "creator_tool": ("Програма (XMP)", "Software (XMP)"),
    "history": ("Історія збережень (XMP)", "Save history (XMP)"),
    "taken_at": ("Знято (за годинником камери)", "Taken (by the camera's clock)"),
    "modified_at": ("Файл змінено", "File changed"),
    "gps": ("GPS", "GPS"),
    "country": ("Країна за GPS", "Country by GPS"),
    "decoder_notes": ("Зауваги декодера", "Decoder notes"),
    "fingerprints": ("Відбитки (a / d / p)", "Fingerprints (a / d / p)"),
}

IMAGE_SIGNALS = {
    "no_camera_metadata": (
        "Метаданих камери немає ({format}): їх прибирають месенджери, соцмережі й редактори, "
        "а скриншоти та скани їх не мають",
        "No camera metadata ({format}): messengers, social networks and editors remove it, "
        "and screenshots and scans never had it",
    ),
    "editing_software": (
        "Збережено програмою для редагування: {software}",
        "Saved by image-editing software: {software}",
    ),
    "modified_after_taken": (
        "Файл змінено {modified}, після зйомки {taken}",
        "The file was changed on {modified}, after it was taken on {taken}",
    ),
    "thumbnail_differs": (
        "Вбудована мініатюра відрізняється від зображення: {changed_percent}% блоків",
        "The embedded thumbnail differs from the image: {changed_percent}% of blocks",
    ),
    "location": ("Місце зйомки за GPS: {country_uk}", "Place taken, by GPS: {country_en}"),
    "location_none": (
        "Місце зйомки за GPS поза контурами країн (море або прикордонна похибка)",
        "The GPS position is outside every country outline (sea, or error at a border)",
    ),
    "location_near": (
        "Місце зйомки за GPS: {country_uk}; за кілька кілометрів також: {nearby_uk}",
        "Place taken, by GPS: {country_en}; within a few kilometres also: {nearby_en}",
    ),
    "location_none_near": (
        "Місце зйомки за GPS поза контурами країн; за кілька кілометрів: {nearby_uk}",
        "The GPS position is outside every country outline; within a few kilometres: {nearby_en}",
    ),
    "location_coast": (
        "Місце зйомки за GPS: {country_uk} (біля узбережжя, за найближчим суходолом)",
        "Place taken, by GPS: {country_en} (by the coast, from the nearest land)",
    ),
    "hostile_state_location": (
        "Знято в державі-агресорі: {country_uk}",
        "Taken in a hostile state: {country_en}",
    ),
    "near_hostile_state": (
        "Знято за кілька кілометрів від кордону держави-агресора: {nearby_uk}",
        "Taken a few kilometres from the border of a hostile state: {nearby_en}",
    ),
    "gps_unusable": (
        "Поля GPS є, але місця не дають: {note}",
        "GPS fields are present but give no position: {note}",
    ),
    "near_duplicate": (
        "Майже збігається з іншим зображенням справи: {label} (відрізняються {distance} з 64 біт)",
        "Nearly the same as another image in the case: {label} ({distance} of 64 bits differ)",
    ),
    "reference_match": (
        "Майже збігається із записом бібліотеки еталонів: {label} "
        "(відрізняються {distance} з 64 біт)",
        "Nearly matches the reference library entry: {label} ({distance} of 64 bits differ)",
    ),
}

GPS_NOTES = {
    "incomplete": ("неповні", "incomplete"),
    "zero": ("нулі, як пише телефон без супутників", "zeros, as a phone writes without a fix"),
    "out_of_range": ("поза можливими значеннями", "out of range"),
}

SEARCH_WITHHELD = {
    "person": (
        "не пропонується для зображень людей: пошук за обличчям є розпізнаванням облич",
        "not offered for images of people: searching by a face is face recognition",
    ),
    "not_public": (
        "не пропонується для непублічних зображень, щоб не передавати їх пошуковим системам",
        "not offered for images that are not public, so that none is passed to a search engine",
    ),
}

STATUS = {
    "ok": ("перевірено", "consulted"),
    "skipped": ("не перевірялося", "not consulted"),
    "failed": ("збій", "failed"),
    "confirmed": ("підтверджено", "confirmed"),
    "rejected": ("відхилено", "rejected"),
    "pending": ("очікує рішення", "awaiting decision"),
    "relevant": ("стосується справи", "relevant"),
    "irrelevant": ("не стосується справи", "not relevant"),
}

STOP_REASONS = {
    "case_approved": ("справу затверджено", "the case was approved"),
    "consent_withdrawn": ("згоду відкликано", "consent was withdrawn"),
    "ended": ("настала дата завершення", "the end date passed"),
    "stopped_by_analyst": ("зупинив аналітик", "stopped by the analyst"),
}

ARCHIVE_STATES = {
    "none": ("немає", "none"),
    "existing": ("наявна копія архіву від {at}", "the archive's existing copy of {at}"),
    "pending": ("архів ще зберігає сторінку", "the archive is still saving the page"),
    "saved": ("збережено архівом {at}", "saved by the archive on {at}"),
    "failed": ("архів не зберіг сторінку", "the archive did not save the page"),
}

# The kinds of data Have I Been Pwned reports, in Ukrainian; others stay in English.
DATA_CLASSES = {
    "Email addresses": "адреси електронної пошти",
    "Passwords": "паролі",
    "Names": "імена",
    "Usernames": "імена користувачів",
    "Phone numbers": "номери телефонів",
    "Physical addresses": "поштові адреси",
    "IP addresses": "IP-адреси",
    "Dates of birth": "дати народження",
    "Genders": "стать",
    "Geographic locations": "місцезнаходження",
}

SKIP_REASONS = {
    "outside_consent": ("поза обсягом згоди", "outside the consent"),
    "not_imported": ("дані не імпортовано", "no data imported"),
    "not_configured": ("не налаштовано на цьому сервері", "not configured on this server"),
    "no_emails": ("кандидат не вказав адрес", "no addresses were declared"),
    "no_websites": ("у справі немає вебсайтів", "no websites in the case"),
    "no_usernames": ("у справі немає імен користувачів", "no usernames in the case"),
    "source_error": ("джерело не відповіло належним чином", "the source did not answer properly"),
    "not_run": ("перевірку не запускали", "no screening was run"),
}

BANDS = {
    "strong": ("сильний", "strong"),
    "possible": ("можливий", "possible"),
    "weak": ("слабкий", "weak"),
}

ROLES = {
    "employee": ("працівник", "employee"),
    "director": ("керівник", "director"),
    "founder": ("засновник", "founder"),
    "beneficial_owner": ("кінцевий бенефіціарний власник", "beneficial owner"),
    "beneficiary": ("кінцевий бенефіціарний власник", "beneficial owner"),
    "signer": ("підписант", "signatory"),
    "member": ("член органу управління", "board member"),
    "co_owner": ("співвласник", "co-owner"),
    "signatory": ("підписант", "signatory"),
    "secretary": ("секретар", "secretary"),
    "officer": ("посадова особа", "officer"),
    "party": ("сторона справи", "party to the case"),
}

FLAGS = {
    "sanctioned": ("під санкціями", "sanctioned"),
    "pep": ("публічно значуща особа", "politically exposed person"),
    "hostile_state": ("держава-агресор", "hostile state"),
    "litigation": ("судова справа", "court case"),
}

FACTS = {
    "name": ("Ім'я в записі", "Name on record"),
    "aliases": ("Інші імена", "Other names"),
    "birth": ("Народження", "Born"),
    "birth_dates": ("Дати народження", "Dates of birth"),
    "countries": ("Країни", "Countries"),
    "datasets": ("Списки", "Lists"),
    "sanctions": ("Санкції", "Sanctions"),
    "role": ("Роль", "Role"),
    "company": ("Компанія", "Company"),
    "share": ("Частка", "Share"),
    "citizenship": ("Громадянство", "Citizenship"),
    "appointments": ("Призначення", "Appointments"),
    "court": ("Суд", "Court"),
    "date_filed": ("Подано", "Filed"),
    "docket": ("Номер справи", "Docket"),
    "url": ("Посилання", "Link"),
    "register_status": ("Стан у реєстрі", "Register status"),
    "breaches": ("Витоки", "Breaches"),
    "platform": ("Платформа", "Platform"),
    "profile": ("Профіль", "Profile"),
    "account_created": ("Створено", "Created"),
    "looked_up_as": ("Шукали за іменем", "Looked up as"),
}

ORIGINS = {
    "declared": ("указав кандидат", "given by the candidate"),
    "found": ("знайшов аналітик", "found by the analyst"),
}

REGISTRY_STATES = {
    "not_registered": ("запису немає", "no record"),
    "no_service": (
        "реєстр цієї доменної зони не надає RDAP",
        "this domain's registry offers no RDAP",
    ),
    "not_consulted": ("не перевірявся", "not consulted"),
}

LOOKUPS = {
    "found": ("знайдено", "found"),
    "not_found": ("немає", "none"),
    "not_applicable": ("ім'я не допускається", "name not allowed there"),
    "not_checked": ("не перевірялось", "not checked"),
}

ARCHIVE_LINKS = {
    "first": ("перший знімок", "first capture"),
    "last": ("останній знімок", "last capture"),
    "calendar": ("усі знімки", "all captures"),
}

SEARCH_OUTCOMES = {
    "nothing_relevant": ("нічого суттєвого", "nothing relevant"),
    "relevant": ("суттєве", "relevant"),
}

REGISTER_STATUS = {
    "зареєстровано": ("зареєстровано", "registered"),
    "припинено": ("припинено", "terminated"),
    "в стані припинення": ("в стані припинення", "being terminated"),
    "порушено справу про банкрутство": ("порушено справу про банкрутство", "in bankruptcy"),
    "скасовано": ("скасовано", "cancelled"),
    "active": ("діє", "active"),
    "dissolved": ("ліквідовано", "dissolved"),
}

EVIDENCE = {
    "Company record": ("Запис про компанію", "Company record"),
    "Sanctions or PEP list entry": (
        "Запис у санкційному списку або списку ПЗО",
        "Sanctions or PEP list entry",
    ),
    "Officer search": ("Пошук посадових осіб", "Officer search"),
    "Officer appointments": ("Призначення посадової особи", "Officer appointments"),
    "Company profile": ("Профіль компанії", "Company profile"),
    "Company officers": ("Посадові особи компанії", "Company officers"),
    "Case-name search": ("Пошук за назвою справи", "Case-name search"),
    "Signed consent form": ("Підписана форма згоди", "Signed consent form"),
    "Breach search": ("Пошук у витоках даних", "Breach search"),
    "Domain registry record": ("Запис реєстру доменів", "Domain registry record"),
    "Certificate transparency search": (
        "Пошук у журналах прозорості сертифікатів",
        "Certificate transparency search",
    ),
    "Archive capture index": ("Покажчик знімків архіву інтернету", "Archive capture index"),
    "Account lookup": ("Пошук облікового запису на платформі", "Account lookup on a platform"),
    "News article list": ("Перелік статей у новинах", "News article list"),
    "Feed": ("Стрічка новин або форуму", "News or forum feed"),
    "Channel search": ("Пошук у публічному каналі", "Public channel search"),
    "Screenshot of a web page": ("Знімок вебсторінки", "Screenshot of a web page"),
    "Web page as rendered": ("Вебсторінка (HTML)", "Web page as rendered (HTML)"),
    "Image submitted by the candidate": (
        "Зображення, надане кандидатом",
        "Image submitted by the candidate",
    ),
    "Image found online": ("Зображення, знайдене у відкритих джерелах", "Image found online"),
    "Image added by the analyst": ("Зображення, додане аналітиком", "Image added by the analyst"),
    "Preview of the image, re-encoded from its pixels": (
        "Перегляд зображення, перекодований із пікселів",
        "Preview of the image, re-encoded from its pixels",
    ),
    "Thumbnail embedded in the image file, re-encoded": (
        "Мініатюра, вбудована у файл зображення, перекодована",
        "Thumbnail embedded in the image file, re-encoded",
    ),
}

REASONS = {
    "surname_same": ("прізвище збігається", "surname matches"),
    "surname_similar": ("прізвище схоже ({record})", "surname is similar ({record})"),
    "surname_differs": ("прізвище інше ({record})", "surname differs ({record})"),
    "given_name_same": ("ім'я збігається", "given name matches"),
    "given_name_equivalent": ("ім'я відповідає ({record})", "given name is equivalent ({record})"),
    "given_name_initial": (
        "у записі лише ініціал ({record})",
        "record has an initial only ({record})",
    ),
    "given_name_similar": ("ім'я схоже ({record})", "given name is similar ({record})"),
    "given_name_differs": ("ім'я інше ({record})", "given name differs ({record})"),
    "patronymic_same": ("по батькові збігається", "patronymic matches"),
    "patronymic_differs": ("по батькові інше ({record})", "patronymic differs ({record})"),
    "patronymic_not_on_record": ("по батькові в записі немає", "no patronymic on record"),
    "birth_date_same": ("дата народження збігається", "date of birth matches"),
    "birth_month_same": ("місяць і рік народження збігаються", "month and year of birth match"),
    "birth_year_same": ("рік народження збігається", "year of birth matches"),
    "birth_date_conflict": ("дата народження інша ({record})", "date of birth differs ({record})"),
    "birth_date_unknown": ("дати народження в записі немає", "no date of birth on record"),
    "country_agrees": ("країна збігається ({record})", "country agrees ({record})"),
    "country_differs": ("країна інша ({record})", "country differs ({record})"),
    "org_name_same": ("назва збігається", "name matches"),
    "org_name_similar": ("назва схожа", "name is similar"),
    "org_name_differs": ("назва інша", "name differs"),
    "identifier_same": ("реєстраційний номер збігається", "registration number matches"),
    "identifier_differs": ("реєстраційний номер інший", "registration number differs"),
    "surname_only_in_case": (
        "у назві справи лише прізвище",
        "the case name gives only the surname",
    ),
    "known_org_is_party": (
        "інша сторона - організація з історії кандидата ({record})",
        "the other party is an organisation from the candidate's history ({record})",
    ),
    "name_in_text": ("ім'я та прізвище поруч у тексті", "given name and surname appear together"),
    "surname_and_initial_in_text": (
        "у тексті лише прізвище з ініціалом",
        "the text gives only the surname and an initial",
    ),
    "known_org_in_text": (
        "у тексті також названо компанію особи ({record})",
        "the text also names the person's company ({record})",
    ),
    "org_name_in_text": (
        "у тексті названо компанію особи ({record})",
        "the text names the person's company ({record})",
    ),
    "found_by_source_search": (
        "пошук джерела знайшов «{query}» у повному тексті статті",
        "the source's search found \"{query}\" in the article's full text",
    ),
    "email_in_breach": (
        "адреса {email} є у витоках: {breaches}",
        "{email} is in {breaches} breaches",
    ),
    "profile_declared": (
        "кандидат сам указав цей профіль ({url})",
        "the candidate declared this profile ({url})",
    ),
    "username_declared": (
        "кандидат указав ім'я користувача {username}",
        "the candidate declared the username {username}",
    ),
    "username_found": (
        "ім'я користувача {username} знайшов аналітик",
        "the analyst found the username {username}",
    ),
    "account_has_no_name": ("в обліковому записі не вказано імені", "the account shows no name"),
}

OUTCOMES = {
    "confirmed": ("підтверджено", "confirmed"),
    "discrepancy": ("невідповідність", "discrepancy"),
    "not_verifiable": ("неможливо перевірити", "cannot be checked"),
}

CHECKS = {
    "organisation_registered": (
        "організацію зареєстровано {registered_on}",
        "the organisation was registered on {registered_on}",
    ),
    "role_on_register": ("реєстр підтверджує роль: {name}", "the register lists the role: {name}"),
    "organisation_not_found": (
        "організацію не знайдено в реєстрі",
        "the organisation is not in the register",
    ),
    "started_before_registration": (
        "заявлений початок {claimed_start} раніше реєстрації {registered_on}",
        "the stated start {claimed_start} is before registration on {registered_on}",
    ),
    "ended_after_dissolution": (
        "заявлене завершення {claimed_end} пізніше припинення {dissolved_on}",
        "the stated end {claimed_end} is after dissolution on {dissolved_on}",
    ),
    "role_not_on_register": (
        "реєстр не підтверджує роль (у цій ролі: {listed})",
        "the register does not list the person in that role ({listed} listed)",
    ),
    "role_period_differs": (
        "дати ролі за реєстром: {appointed_on} - {resigned_on}",
        "the register's dates for the role: {appointed_on} - {resigned_on}",
    ),
    "role_not_recorded_by_register": (
        "реєстр не містить відомостей про таку роль",
        "the register does not record this kind of role",
    ),
    "no_register_for_country": (
        "для цієї країни реєстр не підключено",
        "no register is connected for this country",
    ),
    "register_not_consulted": ("реєстр не перевірявся", "the register was not consulted"),
    "registration_number_missing": (
        "кандидат не вказав реєстраційний номер",
        "the candidate gave no registration number",
    ),
    "undisclosed_affiliation": (
        "незадекларована роль: {organisation} ({identifier})",
        "undeclared role: {organisation} ({identifier})",
    ),
    "hostile_state_link": (
        "співвласник {organisation}: {co_owner}; країна реєстрації: {country}",
        "co-owner of {organisation}: {co_owner}; registered in {country}",
    ),
    "website_not_registered": (
        "реєстр доменів не має запису про {website}",
        "the domain registry has no record of {website}",
    ),
    "website_registered_after_start": (
        "домен {website} зареєстровано {registered_on}, пізніше заявленого початку {claimed_start}",
        "{website} was registered on {registered_on}, after the stated start {claimed_start}",
    ),
    "website_active_in_period": (
        "сайт {website} працював у заявлений період: уперше помічено {first_seen}, "
        "востаннє {last_seen}",
        "{website} was in use during the stated period: first seen {first_seen}, "
        "last seen {last_seen}",
    ),
    "website_no_activity_in_period": (
        "записи не показують роботи сайту {website} у заявлений період",
        "the records do not show {website} in use during the stated period",
    ),
    "website_records_unavailable": (
        "записи про сайт {website} не вдалося отримати",
        "no records about {website} could be consulted",
    ),
}

SEVERITY = {
    "low": ("низька", "low"),
    "medium": ("середня", "medium"),
    "high": ("висока", "high"),
}

RELIABILITY = {
    "A": ("Цілком надійне", "Completely reliable"),
    "B": ("Зазвичай надійне", "Usually reliable"),
    "C": ("Досить надійне", "Fairly reliable"),
    "D": ("Зазвичай ненадійне", "Not usually reliable"),
    "E": ("Ненадійне", "Unreliable"),
    "F": ("Надійність неможливо оцінити", "Reliability cannot be judged"),
}

CREDIBILITY = {
    1: ("Підтверджено іншими джерелами", "Confirmed by other sources"),
    2: ("Імовірно правдива", "Probably true"),
    3: ("Можливо правдива", "Possibly true"),
    4: ("Сумнівна", "Doubtful"),
    5: ("Малоймовірна", "Improbable"),
    6: ("Достовірність неможливо оцінити", "Truth cannot be judged"),
}

LIMITATIONS = (
    (
        "Збіг лише за ім'ям не встановлює особу; такі збіги підтверджено або відхилено аналітиком.",
        "A match on name alone does not establish identity; such matches were confirmed or "
        "rejected by an analyst.",
    ),
    (
        "Реєстри містять відомості, які подають самі компанії; реєстратори їх не перевіряють.",
        "Registers hold what companies file about themselves; registrars do not verify it.",
    ),
    (
        "Відкриті дані ЄДР з 2026 року не містять адрес, контактів і видів діяльності.",
        "Since 2026 the open EDR data has no addresses, contacts or activity codes.",
    ),
    (
        "Companies House містить посадових осіб, а не працівників і не всіх власників.",
        "Companies House lists officers, not employees, and not every owner.",
    ),
    (
        "Судові справи перевірено лише в базі судів США (CourtListener); у рішеннях судів України "
        "імена фізичних осіб знеособлено.",
        "Court records were searched in United States courts only (CourtListener); Ukrainian court "
        "decisions remove the names of private persons.",
    ),
    (
        "Моніторинг охоплює лише перелічені джерела: новини, які індексує GDELT (останні три "
        "місяці), та стрічки й публічні канали, обрані оператором. Відсутність згадок не "
        "доводить, що їх немає.",
        "Monitoring covers only the sources listed: news indexed by GDELT (the last three "
        "months) and the feeds and public channels the operator chose. Finding no mention "
        "does not prove there is none.",
    ),
    (
        "Ресурси даркнету автоматично не переглядалися: основна пошукова система для них "
        "забороняє автоматизовані запити. Наявність адрес кандидата у витоках перевірено через "
        "Have I Been Pwned; ручний пошук, якщо він був, задокументовано окремо.",
        "Dark-web sources were not searched automatically: the main search engine for them "
        "forbids automated queries. Exposure of the candidate's addresses in breaches was "
        "checked through Have I Been Pwned; any manual search is documented separately.",
    ),
    (
        "Збережені сторінки показують те, що бачив анонімний відвідувач; сторінки за входом не "
        "відкривалися, і жоден обліковий запис не використовувався.",
        "Saved pages show what an anonymous visitor saw; pages behind a login were not opened, "
        "and no account was used.",
    ),
    (
        "Метадані зображень легко видалити й не важко підробити. Країну за GPS визначено за "
        "спрощеними контурами (масштаб 1:50 млн), тож поблизу кордонів і узбережжя вона може "
        "бути хибною; Крим показано як Україну.",
        "Image metadata is easy to remove and not hard to forge. The country of a GPS position "
        "comes from simplified outlines (1:50m scale), so near borders and coasts it may be "
        "wrong; Crimea is shown as Ukraine.",
    ),
    (
        "Облич не розпізнавали. Зворотний пошук зображень пропонується лише для публічних "
        "зображень без людей і лише як посилання для ручної перевірки; Yandex не "
        "використовується, бо в Україні він під санкціями.",
        "No face recognition was used. Reverse image search is offered only for public images "
        "that do not show a person, and only as links for a manual check; Yandex is not used, "
        "because it is under sanctions in Ukraine.",
    ),
)

COUNTRY_NAMES = {
    "RU": ("Російська Федерація", "the Russian Federation"),
    "BY": ("Республіка Білорусь", "Belarus"),
    "IR": ("Іран", "Iran"),
    "KP": ("КНДР", "North Korea"),
}


def pick(pair: tuple[str, str], language: str) -> str:
    return pair[0] if language == "uk" else pair[1]


def text(key: str, language: str) -> str:
    return pick(TEXT[key], language)


def from_table(table: Mapping[str, tuple[str, str]], key: str, language: str) -> str:
    pair = table.get(key)
    return pick(pair, language) if pair else key


def formatted(
    table: Mapping[str, tuple[str, str]], key: str, values: Mapping[str, str], language: str
) -> str:
    """A phrase with its placeholders filled; a missing value shows as "?"."""
    template = from_table(table, key, language)
    shown = {name: _localised(name, value, language) for name, value in values.items()}
    try:
        return template.format_map(_Defaulted(shown))
    except (ValueError, IndexError):
        return template


def _localised(name: str, value: str, language: str) -> str:
    if name == "role":
        return from_table(ROLES, value, language)
    if name == "country":
        return from_table(COUNTRY_NAMES, value, language)
    return value or "-"


class _Defaulted(dict[str, str]):
    def __missing__(self, key: str) -> str:
        return "?"
