"""The fictional world the demo and the tests screen against.

Every person and organisation here is invented; any resemblance to a real one is
coincidence. Ukrainian register codes are generated with a wrong check digit, so they are
not codes the register issues, and UK company numbers use the unissued prefix "ZZ".

Three candidates, each with a story the screening should uncover:

- Oksana Lishchynska is clean. A sanctioned woman with her name in Russian spelling is a
  false positive that her birth date rules out, and so is a sanctioned namesake of her
  business partner; the analyst records why for both.
- Taras Ostapchuk declared no business interests, but the register shows him as a
  founder and beneficial owner of a company whose other founder is a sanctioned Russian
  joint-stock company.
- Veronika Savchyn's CV claims roles at a UK and a Ukrainian company before either
  existed, and a former US employer she lists sued her.

The rest is filler: near-miss names and unrelated records, so that finding the right
records among many is part of what is tested.
"""

import random
from dataclasses import dataclass, field
from datetime import date
from functools import cache

from vetlab.core.identifiers import edrpou_check_digit
from vetlab.synthetic.media import Media, build_media
from vetlab.synthetic.presence import Presence, build_presence

SEED = 20261217


def synthetic_edrpou(stem: int) -> str:
    """An 8-digit code whose check digit is deliberately wrong."""
    code = f"{stem:07d}0"
    digit = (edrpou_check_digit(code) + 1) % 10
    return f"{stem:07d}{digit}"


@dataclass(frozen=True)
class EdrCompany:
    edrpou: str
    name: str
    short_name: str
    legal_form: str
    status: str
    registered_on: date
    capital_uah: str
    founders: tuple[str, ...] = ()
    beneficiaries: tuple[str, ...] = ()
    signers: tuple[str, ...] = ()
    members: tuple[str, ...] = ()


@dataclass(frozen=True)
class SanctionsEntry:
    entity_id: str
    schema: str
    name: str
    aliases: tuple[str, ...] = ()
    birth_date: str = ""
    countries: tuple[str, ...] = ()
    identifiers: tuple[str, ...] = ()
    sanctions: tuple[str, ...] = ()
    program_ids: tuple[str, ...] = ()
    datasets: tuple[str, ...] = ()


@dataclass(frozen=True)
class UkOfficer:
    officer_id: str
    name: str  # "SURNAME, Forenames" as company officer lists write it
    role: str
    appointed_on: date
    resigned_on: date | None = None
    birth_year: int | None = None
    birth_month: int | None = None
    nationality: str | None = None


@dataclass(frozen=True)
class UkCompany:
    number: str
    name: str
    status: str
    created_on: date
    ceased_on: date | None = None
    officers: tuple[UkOfficer, ...] = ()


@dataclass(frozen=True)
class CourtCase:
    cluster_id: int
    case_name: str
    court: str
    court_id: str
    date_filed: date
    docket_number: str


@dataclass(frozen=True)
class CandidateClaim:
    organisation: str
    country: str
    registration_number: str | None
    role: str  # employee, director, founder, beneficial_owner
    start: date
    end: date | None
    position_title: str
    website: str | None = None


@dataclass(frozen=True)
class ScriptedDecision:
    """What the demo's analyst decides about a match, found by text in the record."""

    source: str
    record_contains: str
    confirm: bool
    note: str


@dataclass(frozen=True)
class Candidate:
    key: str
    surname: str
    given_name: str
    patronymic: str
    surname_latin: str
    given_name_latin: str
    birth_date: date
    citizenships: tuple[str, ...]
    position: str
    declared_no_interests: bool
    claims: tuple[CandidateClaim, ...]
    decisions: tuple[ScriptedDecision, ...]
    story: str
    usernames: tuple[str, ...] = ()


@dataclass(frozen=True)
class World:
    edr: tuple[EdrCompany, ...]
    sanctions: tuple[SanctionsEntry, ...]
    uk_companies: tuple[UkCompany, ...]
    court_cases: tuple[CourtCase, ...]
    candidates: tuple[Candidate, ...] = field(default=())
    media: Media = field(default_factory=build_media)
    presence: Presence = field(default_factory=build_presence)

    def candidate(self, key: str) -> Candidate:
        for candidate in self.candidates:
            if candidate.key == key:
                return candidate
        raise KeyError(key)


SIVERT_DATA = synthetic_edrpou(4127390)
LISHCHYNA_CONSULT = synthetic_edrpou(4518822)
ALTAIR = synthetic_edrpou(3861275)
BOREI = synthetic_edrpou(4127391)
DATA_VECTOR = synthetic_edrpou(4703316)
NORTHGATE = "ZZ482913"

_ACTIVE = "зареєстровано"
_TOV = "ТОВАРИСТВО З ОБМЕЖЕНОЮ ВІДПОВІДАЛЬНІСТЮ"


def _story_companies() -> list[EdrCompany]:
    return [
        EdrCompany(
            SIVERT_DATA,
            f"{_TOV} «СІВЕРТ ДАТА»",
            "ТОВ «СІВЕРТ ДАТА»",
            _TOV,
            _ACTIVE,
            date(2016, 3, 14),
            "120 000,00",
            founders=(
                "БОНДАР ЛЕВ МИХАЙЛОВИЧ; громадянство: Україна; розмір частки - 120 000,00 грн.",
            ),
            beneficiaries=(
                "Бондар Лев Михайлович; громадянство: Україна; Прямий вирішальний вплив; "
                "відсоток частки - 100",
            ),
            signers=("БОНДАР ЛЕВ МИХАЙЛОВИЧ - керівник",),
        ),
        EdrCompany(
            LISHCHYNA_CONSULT,
            f"{_TOV} «ЛІЩИНА КОНСАЛТ»",
            "ТОВ «ЛІЩИНА КОНСАЛТ»",
            _TOV,
            _ACTIVE,
            date(2022, 5, 17),
            "50 000,00",
            founders=(
                "ЛІЩИНСЬКА ОКСАНА ІГОРІВНА; громадянство: Україна; розмір частки - 30 000,00 грн.",
                "КРАВЕЦЬ ДМИТРО ПЕТРОВИЧ; громадянство: Україна; розмір частки - 20 000,00 грн.",
            ),
            beneficiaries=(
                "Ліщинська Оксана Ігорівна; громадянство: Україна; Прямий вирішальний вплив; "
                "відсоток частки - 60",
            ),
            signers=("ЛІЩИНСЬКА ОКСАНА ІГОРІВНА; (згідно статуту) - керівник",),
        ),
        EdrCompany(
            ALTAIR,
            f"{_TOV} «АЛЬТАЇР ІНЖИНІРИНГ»",
            "ТОВ «АЛЬТАЇР ІНЖИНІРИНГ»",
            _TOV,
            _ACTIVE,
            date(2014, 7, 1),
            "800 000,00",
            founders=(
                "ЯРЕМЧУК СТЕПАН ОЛЕГОВИЧ; громадянство: Україна; розмір частки - 800 000,00 грн.",
            ),
            beneficiaries=(
                "Яремчук Степан Олегович; громадянство: Україна; Прямий вирішальний вплив; "
                "відсоток частки - 100",
            ),
            signers=("ЯРЕМЧУК СТЕПАН ОЛЕГОВИЧ - керівник",),
        ),
        EdrCompany(
            BOREI,
            f"{_TOV} «БОРЕЙ ТЕХПОСТАЧ»",
            "ТОВ «БОРЕЙ ТЕХПОСТАЧ»",
            _TOV,
            _ACTIVE,
            date(2019, 10, 8),
            "1 000 000,00",
            founders=(
                "ОСТАПЧУК ТАРАС МИКОЛАЙОВИЧ; громадянство: Україна; "
                "розмір частки - 350 000,00 грн.",
                "АКЦІОНЕРНЕ ТОВАРИСТВО «СЄВЄРНИЙ КОНТУР» (РОСІЙСЬКА ФЕДЕРАЦІЯ); "
                "розмір частки - 650 000,00 грн.",
            ),
            beneficiaries=(
                "Остапчук Тарас Миколайович; громадянство: Україна; Прямий вирішальний вплив; "
                "відсоток частки - 35",
            ),
            signers=("ГРИЩЕНКО ЮРІЙ ВАСИЛЬОВИЧ; (згідно статуту) - керівник",),
        ),
        EdrCompany(
            DATA_VECTOR,
            f"{_TOV} «ДАТА ВЕКТОР»",
            "ТОВ «ДАТА ВЕКТОР»",
            _TOV,
            _ACTIVE,
            date(2023, 2, 14),
            "40 000,00",
            founders=(
                "МОРОЗ АНДРІЙ ОЛЕГОВИЧ; громадянство: Україна; розмір частки - 20 000,00 грн.",
                "ТКАЧЕНКО ІРИНА ВОЛОДИМИРІВНА; громадянство: Україна; "
                "розмір частки - 20 000,00 грн.",
            ),
            beneficiaries=(
                "причина відсутності: Кінцевий бенефіціарний власник відсутній, оскільки "
                "жоден з учасників не володіє часткою 25 відсотків або більше",
            ),
            signers=("МОРОЗ АНДРІЙ ОЛЕГОВИЧ - керівник",),
        ),
        # The same code twice, as the real export has it: the terminated copy must lose.
        EdrCompany(
            BOREI,
            f"{_TOV} «БОРЕЙ»",
            "ТОВ «БОРЕЙ»",
            _TOV,
            "припинено",
            date(2011, 2, 1),
            "1 000,00",
        ),
    ]


def _story_sanctions() -> list[SanctionsEntry]:
    return [
        SanctionsEntry(
            "syn-sk-0001",
            "Company",
            "Severny Kontur JSC",
            aliases=(
                "АО «Северный контур»",
                "Акціонерне товариство «Сєвєрний контур»",
                "Severnyi Kontur",
            ),
            countries=("ru",),
            identifiers=("1027700000000",),
            sanctions=(
                "Synthetic NSDC list - blocking sanctions (fictional)",
                "Synthetic EU list - asset freeze (fictional)",
            ),
            program_ids=("SYN-UA-NSDC", "SYN-EU-FSF"),
            datasets=("synthetic_ua_nsdc", "synthetic_eu_fsf"),
        ),
        # A namesake of Oksana's business partner: a second-hop false positive.
        SanctionsEntry(
            "syn-dk-0003",
            "Person",
            "Dmitriy Petrovich KRAVETS",
            aliases=("Кравец Дмитрий Петрович",),
            birth_date="1975",
            countries=("ru",),
            sanctions=("Synthetic NSDC list - blocking sanctions (fictional)",),
            program_ids=("SYN-UA-NSDC",),
            datasets=("synthetic_ua_nsdc",),
        ),
        SanctionsEntry(
            "syn-ol-0002",
            "Person",
            "Oksana LISHCHINSKAYA",
            aliases=("Лищинская Оксана Викторовна", "Lishchinskaya Oksana Viktorovna"),
            birth_date="1968-02-02",
            countries=("ru",),
            sanctions=("Synthetic EU list - asset freeze (fictional)",),
            program_ids=("SYN-EU-FSF",),
            datasets=("synthetic_eu_fsf",),
        ),
    ]


def _story_uk() -> list[UkCompany]:
    return [
        UkCompany(
            NORTHGATE,
            "NORTHGATE SIGNALS LTD",
            "active",
            date(2021, 6, 2),
            officers=(
                UkOfficer(
                    "syn-hale-jp",
                    "HALE, Jonathan Peter",
                    "director",
                    date(2021, 6, 2),
                    birth_year=1979,
                    birth_month=11,
                    nationality="British",
                ),
                UkOfficer(
                    "syn-amin-r",
                    "AMIN, Rahul",
                    "secretary",
                    date(2021, 6, 2),
                    nationality="British",
                ),
            ),
        ),
    ]


def _story_cases() -> list[CourtCase]:
    return [
        CourtCase(
            9100412,
            "Brightline Ledger Inc. v. Savchyn",
            "District Court, D. Delaware",
            "ded",
            date(2018, 3, 9),
            "1:18-cv-00412",
        ),
        CourtCase(
            9100077,
            "Savchyn v. Ortega",
            "Court of Appeals of Ohio",
            "ohioctapp",
            date(2009, 11, 20),
            "08-CA-0193",
        ),
    ]


def _candidates() -> list[Candidate]:
    return [
        Candidate(
            key="lishchynska",
            surname="Ліщинська",
            given_name="Оксана",
            patronymic="Ігорівна",
            surname_latin="Lishchynska",
            given_name_latin="Oksana",
            birth_date=date(1991, 4, 12),
            citizenships=("UA",),
            position="Аналітик даних",
            declared_no_interests=False,
            claims=(
                CandidateClaim(
                    "ТОВ «Сіверт Дата»",
                    "UA",
                    SIVERT_DATA,
                    "employee",
                    date(2018, 9, 1),
                    date(2022, 2, 1),
                    "Аналітик даних",
                    "https://sivert-data.example",
                ),
                CandidateClaim(
                    "ТОВ «Ліщина Консалт»",
                    "UA",
                    LISHCHYNA_CONSULT,
                    "founder",
                    date(2022, 5, 1),
                    None,
                    "Співзасновниця, директорка",
                    "lishchyna-consult.example",
                ),
            ),
            decisions=(
                ScriptedDecision(
                    "opensanctions",
                    "LISHCHINSKAYA",
                    confirm=False,
                    note="Інша особа: дата народження 1968 проти 1991, громадянство РФ, "
                    "інше по батькові.",
                ),
                ScriptedDecision(
                    "ua_edr",
                    "ЛІЩИНСЬКА ОКСАНА",
                    confirm=True,
                    note="Збігаються прізвище, ім'я та по батькові; компанію кандидатка "
                    "задекларувала сама.",
                ),
                ScriptedDecision(
                    "opensanctions",
                    "KRAVETS",
                    confirm=False,
                    note="Співзасновник у реєстрі - громадянин України; санкційний запис - "
                    "громадянин РФ 1975 р. н.; збіг лише за ім'ям.",
                ),
                ScriptedDecision(
                    "ua_edr",
                    "Ліщинська Оксана",
                    confirm=True,
                    note="Та сама компанія, що й у деклараціях кандидатки.",
                ),
                ScriptedDecision(
                    "github",
                    "Oksana Lishchynska",
                    confirm=True,
                    note="Ім'я користувача з анкети, ім'я в профілі збігається; репозиторії "
                    "про аналітику даних.",
                ),
                ScriptedDecision(
                    "bluesky",
                    "Оксана Ліщинська",
                    confirm=True,
                    note="Ім'я користувача з анкети, ім'я в профілі збігається.",
                ),
            ),
            story="Clean; sanctioned namesakes of her and of her business partner are ruled out.",
            usernames=("olishchynska",),
        ),
        Candidate(
            key="ostapchuk",
            surname="Остапчук",
            given_name="Тарас",
            patronymic="Миколайович",
            surname_latin="Ostapchuk",
            given_name_latin="Taras",
            birth_date=date(1987, 9, 30),
            citizenships=("UA",),
            position="Інженер вбудованих систем",
            declared_no_interests=True,
            claims=(
                CandidateClaim(
                    "ТОВ «Альтаїр Інжиніринг»",
                    "UA",
                    ALTAIR,
                    "employee",
                    date(2016, 2, 1),
                    date(2021, 11, 1),
                    "Інженер-електронік",
                    "www.altair-eng.example",
                ),
            ),
            decisions=(
                ScriptedDecision(
                    "ua_edr",
                    "ОСТАПЧУК ТАРАС",
                    confirm=True,
                    note="Збігаються прізвище, ім'я та по батькові; на співбесіді "
                    "кандидат підтвердив частку, не зазначену в анкеті.",
                ),
                ScriptedDecision(
                    "ua_edr",
                    "Остапчук Тарас",
                    confirm=True,
                    note="Та сама компанія; кандидат підтвердив.",
                ),
                ScriptedDecision(
                    "opensanctions",
                    "Severny Kontur",
                    confirm=True,
                    note="Назва збігається з урахуванням транслітерації та правової "
                    "форми; країна реєстрації - РФ в обох джерелах.",
                ),
                ScriptedDecision(
                    "github",
                    "Taras Ostapchuk",
                    confirm=True,
                    note="Ім'я користувача з анкети, ім'я в профілі збігається; проєкти з "
                    "мікроконтролерами відповідають фаху.",
                ),
            ),
            story="Undisclosed stake in a company co-founded by a sanctioned Russian company.",
            usernames=("tostapchuk",),
        ),
        Candidate(
            key="savchyn",
            surname="Савчин",
            given_name="Вероніка",
            patronymic="Олександрівна",
            surname_latin="Savchyn",
            given_name_latin="Veronika",
            birth_date=date(1994, 1, 19),
            citizenships=("UA",),
            position="Менеджерка продукту",
            declared_no_interests=False,
            claims=(
                CandidateClaim(
                    "Brightline Ledger Inc.",
                    "US",
                    None,
                    "employee",
                    date(2015, 6, 1),
                    date(2017, 3, 1),
                    "Junior data analyst",
                    "brightline-ledger.example",
                ),
                CandidateClaim(
                    "ТОВ «Дата Вектор»",
                    "UA",
                    DATA_VECTOR,
                    "founder",
                    date(2017, 4, 1),
                    date(2019, 1, 1),
                    "Співзасновниця",
                    "datavector.example",
                ),
                CandidateClaim(
                    "Northgate Signals Ltd",
                    "GB",
                    NORTHGATE,
                    "director",
                    date(2019, 3, 1),
                    date(2023, 6, 1),
                    "Head of Data, board director",
                    "https://northgate-signals.example/about",
                ),
            ),
            decisions=(
                ScriptedDecision(
                    "us_courtlistener",
                    "Brightline Ledger",
                    confirm=True,
                    note="Позивач - колишній роботодавець із резюме кандидатки; "
                    "справу подано через рік після її звільнення звідти.",
                ),
                ScriptedDecision(
                    "us_courtlistener",
                    "Ortega",
                    confirm=False,
                    note="Справа 2009 року, кандидатці тоді було 15 років; спільне лише прізвище.",
                ),
                ScriptedDecision(
                    "github",
                    "Victor Savchyn",
                    confirm=False,
                    note="Інша особа: у профілі ім'я Victor, обліковий запис створено 2011 "
                    "року, коли кандидатці було 17.",
                ),
                ScriptedDecision(
                    "gitlab",
                    "Veronika Savchyn",
                    confirm=True,
                    note="Ім'я користувача з анкети, ім'я в профілі збігається.",
                ),
            ),
            story="CV roles at companies that did not yet exist; sued by a former employer.",
            usernames=("vsavchyn",),
        ),
    ]


_SURNAMES = (
    "Бондаренко",
    "Ковальчук",
    "Мельник",
    "Шевчук",
    "Поліщук",
    "Кравчук",
    "Гнатюк",
    "Лисенко",
    "Остапенко",
    "Ліщинський",
    "Савченко",
    "Головко",
    "Гуменюк",
    "Дячук",
    "Карпенко",
    "Литвин",
    "Марченко",
    "Онищенко",
    "Петрук",
    "Руденко",
    "Семенюк",
    "Тимошенко",
    "Федорчук",
    "Чорновол",
)
_MALE = (
    "Андрій",
    "Богдан",
    "Василь",
    "Дмитро",
    "Ігор",
    "Микола",
    "Олег",
    "Петро",
    "Роман",
    "Тарас",
    "Юрій",
)
_FEMALE = ("Анна", "Ірина", "Катерина", "Наталія", "Оксана", "Олена", "Тетяна", "Юлія")
_FATHERS = ("Андрій", "Василь", "Іван", "Михайло", "Олег", "Петро", "Сергій", "Юрій")
_WORDS = (
    "АГРО",
    "БУД",
    "ЕНЕРГО",
    "ІНВЕСТ",
    "КОМ",
    "ЛОГІСТИК",
    "МЕТАЛ",
    "ПРОМ",
    "СЕРВІС",
    "ТРАНС",
    "ТЕХ",
    "ФУД",
    "ДНІПРО",
    "КАРПАТИ",
    "ПОЛІССЯ",
    "СЛОБОДА",
    "ВЕКТОР",
    "СТЕП",
)
_RU_SURNAMES = ("Кузнецов", "Смирнов", "Волков", "Зайцев", "Лебедев", "Морозов", "Павлов")
_RU_GIVEN = ("Алексей", "Дмитрий", "Игорь", "Николай", "Сергей", "Андрей", "Виктор")


_PATRONYMICS = {  # father: (son's, daughter's)
    "Андрій": ("Андрійович", "Андріївна"),
    "Василь": ("Васильович", "Василівна"),
    "Іван": ("Іванович", "Іванівна"),
    "Михайло": ("Михайлович", "Михайлівна"),
    "Олег": ("Олегович", "Олегівна"),
    "Петро": ("Петрович", "Петрівна"),
    "Сергій": ("Сергійович", "Сергіївна"),
    "Юрій": ("Юрійович", "Юріївна"),
}


def _person(rng: random.Random) -> tuple[str, str, str]:
    female = rng.random() < 0.4
    # Adjectival surnames change with gender; the filler keeps those male only.
    surnames = [s for s in _SURNAMES if not (female and s.endswith("ий"))]
    surname = rng.choice(surnames)
    given = rng.choice(_FEMALE if female else _MALE)
    return surname, given, _PATRONYMICS[rng.choice(_FATHERS)][int(female)]


def _filler_edr(rng: random.Random, count: int) -> list[EdrCompany]:
    companies = []
    for number in range(count):
        title = f"{rng.choice(_WORDS)}{rng.choice(_WORDS)}"
        people = [_person(rng) for _ in range(rng.randint(1, 3))]
        capital = rng.choice((10_000, 50_000, 100_000, 250_000))
        share = capital // len(people)
        founders = tuple(
            f"{s.upper()} {g.upper()} {p.upper()}; громадянство: Україна; "
            f"розмір частки - {share:,}".replace(",", " ")
            + ",00 грн."
            for s, g, p in people
        )
        owner = people[0]
        companies.append(
            EdrCompany(
                synthetic_edrpou(3000000 + number * 7919),
                f"{_TOV} «{title}»",
                f"ТОВ «{title}»",
                _TOV,
                rng.choice((_ACTIVE, _ACTIVE, _ACTIVE, "припинено")),
                date(rng.randint(2000, 2025), rng.randint(1, 12), rng.randint(1, 28)),
                f"{capital:,}".replace(",", " ") + ",00",
                founders=founders,
                beneficiaries=(
                    f"{owner[0]} {owner[1]} {owner[2]}; громадянство: Україна; "
                    f"Прямий вирішальний вплив; відсоток частки - {100 // len(people)}",
                ),
                signers=(f"{owner[0].upper()} {owner[1].upper()} {owner[2].upper()} - керівник",),
            )
        )
    return companies


def _filler_sanctions(rng: random.Random, count: int) -> list[SanctionsEntry]:
    entries = []
    for number in range(count):
        if number % 3 == 0:
            title = f"{rng.choice(_WORDS)}{rng.choice(_WORDS)}"
            entries.append(
                SanctionsEntry(
                    f"syn-org-{number:04d}",
                    "Company",
                    f"{title.title()} LLC",
                    aliases=(f"ООО «{title}»",),
                    countries=("ru",),
                    sanctions=("Synthetic NSDC list - blocking sanctions (fictional)",),
                    datasets=("synthetic_ua_nsdc",),
                )
            )
            continue
        surname, given = rng.choice(_RU_SURNAMES), rng.choice(_RU_GIVEN)
        kind_pep = number % 5 == 1
        entries.append(
            SanctionsEntry(
                f"syn-per-{number:04d}",
                "Person",
                f"{given} {surname}",
                aliases=(f"{surname} {given}",),
                birth_date=date(
                    rng.randint(1950, 1995), rng.randint(1, 12), rng.randint(1, 28)
                ).isoformat(),
                countries=("ru",),
                sanctions=() if kind_pep else ("Synthetic EU list - asset freeze (fictional)",),
                datasets=("synthetic_peps",) if kind_pep else ("synthetic_eu_fsf",),
            )
        )
    entries.append(SanctionsEntry("syn-vessel-0001", "Vessel", "SEVERNY VETER"))
    return entries


def _filler_uk(rng: random.Random, count: int) -> list[UkCompany]:
    names = (
        "Harbour",
        "Kestrel",
        "Linden",
        "Marlow",
        "Oakridge",
        "Pembroke",
        "Quarry",
        "Redwood",
        "Sterling",
        "Thornbury",
    )
    people = (
        "CARTER, Emily Rose",
        "PATEL, Sanjay",
        "OKAFOR, Chidi",
        "WALSH, Niamh",
        "BROOKS, Daniel James",
        "SAVAGE, Helen",
        "NOWAK, Piotr",
    )
    companies = []
    for number in range(count):
        officer = rng.choice(people)
        created = date(rng.randint(2005, 2024), rng.randint(1, 12), rng.randint(1, 28))
        companies.append(
            UkCompany(
                f"ZZ{700000 + number:06d}",
                f"{rng.choice(names).upper()} {rng.choice(names).upper()} LTD",
                "active",
                created,
                officers=(
                    UkOfficer(
                        f"syn-uk-{number:04d}",
                        officer,
                        "director",
                        created,
                        birth_year=rng.randint(1960, 1995),
                        birth_month=rng.randint(1, 12),
                        nationality="British",
                    ),
                ),
            )
        )
    return companies


def _filler_cases(rng: random.Random, count: int) -> list[CourtCase]:
    parties = (
        "Acme Holdings LLC",
        "State of Ohio",
        "United States",
        "Ortega",
        "Nakamura",
        "Delgado",
        "Brightwater Capital Inc.",
        "Kowalski",
        "Fitzgerald",
        "Savchenko",
    )
    return [
        CourtCase(
            9200000 + number,
            f"{rng.choice(parties)} v. {rng.choice(parties)}",
            "District Court, S.D. New York",
            "nysd",
            date(rng.randint(1995, 2025), rng.randint(1, 12), rng.randint(1, 28)),
            f"1:{rng.randint(95, 125) % 100:02d}-cv-{rng.randint(1, 9999):05d}",
        )
        for number in range(count)
    ]


@cache
def build_world() -> World:
    # A fixed seed keeps the world the same on every run; nothing secret depends on it.
    rng = random.Random(SEED)  # noqa: S311
    return World(
        edr=tuple(_story_companies() + _filler_edr(rng, 160)),
        sanctions=tuple(_story_sanctions() + _filler_sanctions(rng, 120)),
        uk_companies=tuple(_story_uk() + _filler_uk(rng, 25)),
        court_cases=tuple(_story_cases() + _filler_cases(rng, 20)),
        candidates=tuple(_candidates()),
    )
