"""The fictional media that monitoring reads in the demo and the tests.

News sites, a forum, a Ukrainian news feed, two public channels, breach records, profile
pages and the web archive, all invented, all on reserved ".example" host names. Each
candidate gets something to find and something that only looks like them:

- Lishchynska: a conference talk and a thank-you post, both about her and both harmless.
- Ostapchuk: a post and two articles tying him to the company with the sanctioned
  co-founder, a namesake footballer, a post signed only "Т. Остапчук", and a seller with
  his surname but another first name (not a hit at all).
- Savchyn: a forum thread doubting her Northgate dates, an article on the lawsuit, and a
  public profile repeating the claims from her CV.

Dates are given as days before "now", so the items always fall inside the window that
monitoring reads.
"""

from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class Article:
    site: str
    slug: str
    title: str
    days_ago: int
    paragraphs: tuple[str, ...]
    language: str = "English"
    country: str = "Ukraine"


@dataclass(frozen=True)
class FeedEntry:
    feed: str
    entry_id: str
    title: str
    author: str
    days_ago: int
    body: str


@dataclass(frozen=True)
class Feed:
    name: str
    kind: str  # rss or atom
    title: str
    site: str


@dataclass(frozen=True)
class ChannelPost:
    channel: str
    number: int
    days_ago: int
    text: str


@dataclass(frozen=True)
class BreachRecord:
    name: str
    title: str
    domain: str
    breach_date: date
    added_date: date
    pwn_count: int
    data_classes: tuple[str, ...]
    emails: tuple[str, ...]
    verified: bool = True
    fabricated: bool = False


@dataclass(frozen=True)
class Profile:
    slug: str
    name: str
    headline: str
    experience: tuple[str, ...]
    archived_days_ago: int | None = None  # the archive's existing copy, if it has one


@dataclass(frozen=True)
class ScriptedHit:
    """What the demo's analyst decides about a hit, found by text in its title or excerpt."""

    source: str
    contains: str
    relevant: bool
    note: str
    capture: bool = False  # save the page the hit points at


@dataclass(frozen=True)
class MediaScript:
    key: str
    emails: tuple[str, ...]
    profiles: tuple[str, ...]  # slugs on profiles.example, declared by the candidate
    hits: tuple[ScriptedHit, ...]
    breach_note: str | None = None


@dataclass(frozen=True)
class Media:
    articles: tuple[Article, ...]
    feeds: tuple[Feed, ...]
    entries: tuple[FeedEntry, ...]
    channels: tuple[str, ...]
    posts: tuple[ChannelPost, ...]
    breaches: tuple[BreachRecord, ...]
    profiles: tuple[Profile, ...]
    scripts: tuple[MediaScript, ...]

    def script(self, key: str) -> MediaScript:
        for script in self.scripts:
            if script.key == key:
                return script
        raise KeyError(key)


PROFILE_HOST = "profiles.example"


def _articles() -> tuple[Article, ...]:
    return (
        Article(
            "kyiv-ledger.example",
            "drone-parts-tender-russian-cofounder",
            "Supplier with a Russian co-founder won a drone-parts tender",
            12,
            (
                "A Kyiv electronics supplier that won a regional tender for radio modules "
                "shares its founders with a Russian joint-stock company under sanctions.",
                "Registry records show that Borei Techpostach LLC was founded by engineer "
                "Taras Ostapchuk, who holds 35 percent, and by Severny Kontur JSC of Russia.",
                "The company did not answer questions about how the Russian stake is managed.",
            ),
        ),
        Article(
            "sport-daily.example",
            "polissia-double",
            "Taras Ostapchuk double sends Polissia Zhytomyr top of the table",
            40,
            (
                "Taras Ostapchuk, 23, scored twice in the second half as Polissia Zhytomyr "
                "beat Vorskla 2-0.",
            ),
        ),
        Article(
            "ledger-weekly.example",
            "brightline-settles-data-misuse-suit",
            "Brightline Ledger settles data-misuse suit with a former analyst",
            25,
            (
                "Brightline Ledger Inc. has settled the claim it filed against former junior "
                "analyst Veronika Savchyn over customer data copied before she left in 2017.",
                "Neither side disclosed the terms.",
            ),
        ),
        Article(
            "kharkiv-tech.example",
            "data-day-record-crowd",
            "Kharkiv Data Day draws a record crowd of 600",
            33,
            (
                "Speakers included Oksana Lishchynska of Lishchyna Consult, who presented "
                "a data-quality checklist for small public bodies.",
            ),
        ),
    )


def _feeds() -> tuple[tuple[Feed, ...], tuple[FeedEntry, ...]]:
    feeds = (
        Feed("it-forum", "rss", "Форум ІТ-спільноти", "forum.example"),
        Feed("kyiv-ledger-ua", "atom", "Київський реєстр", "kyiv-ledger.example"),
    )
    entries = (
        FeedEntry(
            "it-forum",
            "topic-4417",
            "Northgate Signals: хто там працював у 2019?",
            "data_lead_kyiv",
            9,
            "Вероніка Савчин пише в профілі, що з 2019 року керувала даними в Northgate "
            "Signals. Наскільки я знаю, компанію зареєстрували лише у 2021 році.",
        ),
        FeedEntry(
            "it-forum",
            "topic-4418",
            "Курси Python для початківців: що порадите?",
            "newbie42",
            8,
            "Шукаю курс із нуля, бажано з практикою на реальних даних.",
        ),
        FeedEntry(
            "it-forum",
            "topic-4420",
            "Шукаю ментора з аналітики",
            "v_savchenko",
            6,
            "Вероніка Савченко, аналітикиня-початківиця, шукаю ментора на пів року.",
        ),
        FeedEntry(
            "kyiv-ledger-ua",
            "borei-radio-modules",
            "ТОВ «Борей Техпостач» отримало замовлення на радіомодулі",
            "Редакція",
            11,
            "Серед засновників постачальника - російське АТ «Сєвєрний Контур», яке "
            "перебуває під санкціями.",
        ),
        FeedEntry(
            "kyiv-ledger-ua",
            "microelectronics-market",
            "Ринок мікроелектроніки зріс на 12%",
            "Редакція",
            14,
            "Найбільше зросли поставки мікроконтролерів і радіомодулів.",
        ),
    )
    return feeds, entries


def _posts() -> tuple[ChannelPost, ...]:
    return (
        ChannelPost(
            "kyiv_hardware_jobs",
            1201,
            5,
            "Хто працював з Тарасом Остапчуком? Кажуть, він тепер постачає мікросхеми через "
            "Борей Техпостач, а там російські співзасновники.",
        ),
        ChannelPost(
            "kyiv_hardware_jobs",
            1202,
            4,
            "Т. Остапчук, дякую за консультацію щодо паяльних станцій!",
        ),
        ChannelPost(
            "kyiv_hardware_jobs",
            1203,
            3,
            "Ігор Остапчук продає осцилограф, Київ, самовивіз.",
        ),
        ChannelPost(
            "lviv_data_community",
            877,
            20,
            "Дякуємо Оксані Ліщинській за доповідь про якість даних! Слайди в коментарях.",
        ),
        ChannelPost(
            "lviv_data_community",
            878,
            18,
            "Шукаємо спікерів на квітень. Пишіть Андрію Ліщинському.",
        ),
    )


def _breaches() -> tuple[BreachRecord, ...]:
    return (
        BreachRecord(
            "RadioPartsForum",
            "RadioParts Forum",
            "radioparts.example",
            date(2020, 6, 11),
            date(2020, 9, 2),
            48_210,
            ("Email addresses", "IP addresses", "Passwords", "Usernames"),
            ("t.ostapchuk@mail.example",),
        ),
        BreachRecord(
            "VyshyvankaMarket",
            "Vyshyvanka Market",
            "vyshyvanka-market.example",
            date(2021, 3, 2),
            date(2021, 5, 14),
            310_442,
            ("Email addresses", "Names", "Phone numbers", "Physical addresses"),
            ("v.savchyn@mail.example",),
        ),
        BreachRecord(
            "PasteBay",
            "PasteBay",
            "pastebay.example",
            date(2023, 8, 19),
            date(2023, 10, 1),
            1_204_118,
            ("Email addresses", "Passwords"),
            ("v.savchyn@mail.example", "someone.else@mail.example"),
        ),
    )


def _profiles() -> tuple[Profile, ...]:
    return (
        Profile(
            "veronika-savchyn",
            "Veronika Savchyn",
            "Product manager. Ex-Head of Data at Northgate Signals.",
            (
                "Northgate Signals Ltd - Head of Data, board director (2019-2023)",
                "Data Vector LLC - co-founder (2017-2019)",
                "Brightline Ledger Inc. - junior data analyst (2015-2017)",
            ),
            archived_days_ago=210,
        ),
        Profile(
            "oksana-lishchynska",
            "Oksana Lishchynska",
            "Data analyst. Founder of Lishchyna Consult.",
            (
                "Lishchyna Consult - founder, director (2022-)",
                "Sivert Data LLC - data analyst (2018-2022)",
            ),
        ),
    )


def _scripts() -> tuple[MediaScript, ...]:
    return (
        MediaScript(
            "lishchynska",
            ("o.lishchynska@mail.example",),
            ("oksana-lishchynska",),
            (
                ScriptedHit(
                    "gdelt",
                    "Kharkiv Data Day",
                    False,
                    "Про кандидатку, але нічого, що стосується ризиків: виступ на конференції.",
                ),
                ScriptedHit(
                    "telegram",
                    "Дякуємо Оксані",
                    False,
                    "Подяка за доповідь; нічого, що стосується ризиків.",
                ),
            ),
        ),
        MediaScript(
            "ostapchuk",
            ("t.ostapchuk@mail.example",),
            (),
            (
                ScriptedHit(
                    "gdelt",
                    "drone-parts tender",
                    True,
                    "Стаття описує ту саму частку в ТОВ «Борей Техпостач» і того самого "
                    "російського співзасновника, що й реєстр.",
                    capture=True,
                ),
                ScriptedHit(
                    "gdelt",
                    "Polissia",
                    False,
                    "Футболіст 23 років, тезка; кандидатові 39 років.",
                ),
                ScriptedHit(
                    "telegram",
                    "Тарасом Остапчуком",
                    True,
                    "Повне ім'я разом із назвою його компанії; пост повторює зв'язок із "
                    "російськими співзасновниками.",
                ),
                ScriptedHit(
                    "telegram",
                    "Т. Остапчук",
                    False,
                    "Лише ініціал; ніщо інше не пов'язує допис із кандидатом.",
                ),
                ScriptedHit(
                    "feeds",
                    "Борей Техпостач",
                    True,
                    "Новина про компанію кандидата та її санкційного співзасновника.",
                ),
            ),
            breach_note="Адресу кандидат указав в анкеті сам; витік перевірений HIBP, "
            "серед даних є паролі.",
        ),
        MediaScript(
            "savchyn",
            ("v.savchyn@mail.example",),
            ("veronika-savchyn",),
            (
                ScriptedHit(
                    "feeds",
                    "Northgate Signals",
                    True,
                    "Учасник форуму помітив ту саму розбіжність у датах, що й перевірка за "
                    "реєстром Companies House.",
                ),
                ScriptedHit(
                    "gdelt",
                    "Brightline Ledger",
                    True,
                    "Той самий спір, що й у судовій справі; стаття додає, що його врегульовано.",
                ),
            ),
            breach_note="Адресу кандидатка вказала в анкеті сама; обидва витоки перевірені HIBP.",
        ),
    )


def build_media() -> Media:
    feeds, entries = _feeds()
    return Media(
        articles=_articles(),
        feeds=feeds,
        entries=entries,
        channels=("kyiv_hardware_jobs", "lviv_data_community"),
        posts=_posts(),
        breaches=_breaches(),
        profiles=_profiles(),
        scripts=_scripts(),
    )
