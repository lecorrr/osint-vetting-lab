"""Draft wording for findings, in Ukrainian and English.

Drafts start the analyst off; they edit or delete them before the case is approved. The
Ukrainian sentences name "the person being vetted" (особа, що перевіряється) so that they
read correctly whatever the candidate's gender.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from vetlab.reporting.i18n import DATA_CLASSES

ROLES = {
    "founder": ("засновник", "founder"),
    "beneficial_owner": ("кінцевий бенефіціарний власник", "beneficial owner"),
    "director": ("керівник", "director"),
    "employee": ("працівник", "employee"),
    "co_owner": ("співвласник", "co-owner"),
    "beneficiary": ("кінцевий бенефіціарний власник", "beneficial owner"),
}
# The same roles after "є" (is), which takes the instrumental case in Ukrainian.
ROLES_AS = {
    "founder": "засновником",
    "beneficial_owner": "кінцевим бенефіціарним власником",
    "director": "керівником",
    "employee": "працівником",
    "co_owner": "співвласником",
    "beneficiary": "кінцевим бенефіціарним власником",
}
COUNTRIES = {
    "RU": ("Російській Федерації", "the Russian Federation"),
    "BY": ("Республіці Білорусь", "Belarus"),
    "IR": ("Ірані", "Iran"),
    "KP": ("КНДР", "North Korea"),
}


@dataclass(frozen=True)
class Draft:
    title_uk: str
    title_en: str
    statement_uk: str
    statement_en: str


def role(code: str) -> tuple[str, str]:
    return ROLES.get(code, (code, code))


def direct_listing(record: Mapping[str, object]) -> Draft:
    name, datasets = str(record.get("name")), _joined(record.get("datasets"))
    if record.get("kind") == "pep":
        return Draft(
            "Збіг зі списком публічно значущих осіб",
            "Match with a list of politically exposed persons",
            f"Особа, що перевіряється, відповідає запису «{name}» у списках: {datasets}.",
            f'The person being vetted matches the entry "{name}" in: {datasets}.',
        )
    return Draft(
        "Збіг із санкційним списком",
        "Match with a sanctions list",
        f"Особа, що перевіряється, відповідає запису «{name}» у списках: {datasets}. "
        f"Санкції: {_joined(record.get('sanctions'))}.",
        f'The person being vetted matches the entry "{name}" in: {datasets}. '
        f"Sanctions: {_joined(record.get('sanctions'))}.",
    )


def linked_listing(record: Mapping[str, object], link: Sequence[Mapping[str, object]]) -> Draft:
    """A sanctions entry found through a company the candidate owns or runs."""
    company = link[0]
    organisation, identifier = company.get("organisation"), company.get("identifier")
    relation = str(company.get("relation"))
    relation_uk, relation_en = ROLES_AS.get(relation, relation), role(relation)[1]
    name, datasets = record.get("name"), _joined(record.get("datasets"))
    if len(link) > 1:
        owner = link[1].get("name")
        uk_tail = f"її співвласник {owner} відповідає запису «{name}» під санкціями ({datasets})."
        en_tail = f'its co-owner {owner} matches the sanctioned entry "{name}" ({datasets}).'
    else:
        uk_tail = f"сама компанія відповідає запису «{name}» під санкціями ({datasets})."
        en_tail = f'the company itself matches the sanctioned entry "{name}" ({datasets}).'
    return Draft(
        "Пов'язана компанія має санкційний зв'язок",
        "A linked company has a sanctions link",
        f"За реєстром особа, що перевіряється, є {relation_uk} {organisation} ({identifier}); "
        + uk_tail,
        f"The register records the person being vetted as {relation_en} of {organisation} "
        f"({identifier}); " + en_tail,
    )


def court_case(record: Mapping[str, object]) -> Draft:
    case, court = record.get("case_name"), record.get("court")
    filed, docket = record.get("date_filed"), record.get("docket_number")
    return Draft(
        "Судова справа за участю особи",
        "Court case involving the person",
        f"Сторона справи відповідає особі, що перевіряється: {case}, {court}, подано {filed}, "
        f"справа № {docket}.",
        f"A party to the case matches the person being vetted: {case}, {court}, filed {filed}, "
        f"docket {docket}.",
    )


def breach_exposure(record: Mapping[str, object]) -> Draft:
    email = str(record.get("email"))
    breaches = [b for b in _list(record.get("breaches")) if isinstance(b, Mapping)]
    uk_items, en_items, passwords = [], [], False
    for breach in breaches:
        classes = [str(item) for item in _list(breach.get("data_classes"))]
        passwords = passwords or "Passwords" in classes
        flags_uk = " (позначено як сфабрикований)" if breach.get("fabricated") else ""
        flags_en = " (flagged as fabricated)" if breach.get("fabricated") else ""
        uk_classes = ", ".join(DATA_CLASSES.get(item, item) for item in classes)
        uk_items.append(
            f"{breach.get('title')}, {breach.get('breach_date')}: {uk_classes}{flags_uk}"
        )
        en_items.append(
            f"{breach.get('title')}, {breach.get('breach_date')}: {', '.join(classes)}{flags_en}"
        )
    advice_uk = (
        " Серед даних є паролі: варто з'ясувати, чи кандидат змінив їх і чи використовує "
        "двофакторну автентифікацію."
        if passwords
        else ""
    )
    advice_en = (
        " The data includes passwords: establish whether the candidate changed them and "
        "uses two-factor authentication."
        if passwords
        else ""
    )
    return Draft(
        "Адреса електронної пошти у витоках даних",
        "Email address in data breaches",
        f"Адреса {email}, яку вказала особа, що перевіряється, є у відомих витоках даних "
        f"({len(breaches)}): {'; '.join(uk_items)}.{advice_uk}",
        f"The address {email}, declared by the person being vetted, appears in known data "
        f"breaches ({len(breaches)}): {'; '.join(en_items)}.{advice_en}",
    )


def media_mention(item: Mapping[str, object], source: tuple[str, str]) -> Draft:
    """A monitoring hit the analyst found relevant: where it appeared and what it says."""
    title, snippet, published = item.get("title"), item.get("snippet"), item.get("published")
    when_uk = f", {published}" if published else ""
    when_en = f", {published}" if published else ""
    if item.get("target") == "organisation":
        heading = ("Згадка пов'язаної компанії в медіа", "Media mention of a linked company")
        subject_uk = f"Згадано компанію {item.get('matched')}, пов'язану з особою, що перевіряється"
        subject_en = (
            f"The company {item.get('matched')}, linked to the person being vetted, is mentioned"
        )
    else:
        heading = ("Згадка особи в медіа", "Media mention of the person")
        subject_uk = "Згадано особу, що перевіряється"
        subject_en = "The person being vetted is mentioned"
    return Draft(
        heading[0],
        heading[1],
        f"{subject_uk}: «{title}» ({source[0]}{when_uk}). Фрагмент: «{snippet}».",
        f'{subject_en}: "{title}" ({source[1]}{when_en}). Excerpt: "{snippet}".',
    )


def discrepancy(
    code: str, values: Mapping[str, str], organisation: str, declared_no_interests: bool
) -> Draft | None:
    """Wording for a register check that contradicts the candidate; None for other codes."""
    writer = _DISCREPANCIES.get(code)
    return writer(values, organisation, declared_no_interests) if writer else None


def _started_early(values: Mapping[str, str], organisation: str, _: bool) -> Draft:
    return Draft(
        "Робота в організації до її реєстрації",
        "Role claimed before the organisation existed",
        f"Особа, що перевіряється, зазначає початок роботи в {organisation} з "
        f"{values['claimed_start']}, але організацію зареєстровано {values['registered_on']}.",
        f"The person being vetted states they started at {organisation} on "
        f"{values['claimed_start']}, but it was registered on {values['registered_on']}.",
    )


def _role_missing(values: Mapping[str, str], organisation: str, _: bool) -> Draft:
    uk, en = role(values.get("role", ""))
    return Draft(
        "Заявлена роль не підтверджена реєстром",
        "Claimed role not on the register",
        f"Особа, що перевіряється, зазначає роль «{uk}» в {organisation}, але реєстр її не "
        f"підтверджує (осіб у цій ролі: {values.get('listed', '0')}).",
        f"The person being vetted states the role of {en} at {organisation}, but the register "
        f"does not list them ({values.get('listed', '0')} listed in that role).",
    )


def _not_found(values: Mapping[str, str], organisation: str, _: bool) -> Draft:
    number = values.get("number") or "-"
    return Draft(
        "Організацію не знайдено в реєстрі",
        "Organisation not found in the register",
        f"Організацію {organisation} ({number}) з історії особи не знайдено в реєстрі.",
        f"The organisation {organisation} ({number}) from the person's history is not in the "
        "register.",
    )


def _ended_late(values: Mapping[str, str], organisation: str, _: bool) -> Draft:
    return Draft(
        "Робота після припинення організації",
        "Role claimed after the organisation closed",
        f"Особа, що перевіряється, зазначає роботу в {organisation} до {values['claimed_end']}, "
        f"але організацію припинено {values['dissolved_on']}.",
        f"The person being vetted states they were at {organisation} until "
        f"{values['claimed_end']}, but it was dissolved on {values['dissolved_on']}.",
    )


def _period(values: Mapping[str, str], organisation: str, _: bool) -> Draft:
    register = f"{values.get('appointed_on') or '?'} - {values.get('resigned_on') or '...'}"
    stated = f"{values.get('claimed_start') or '?'} - {values.get('claimed_end') or '...'}"
    return Draft(
        "Дати ролі не збігаються",
        "Role dates differ",
        f"Дати ролі в {organisation} за реєстром ({register}) відрізняються від заявлених "
        f"({stated}).",
        f"The register's dates for the role at {organisation} ({register}) differ from the "
        f"stated ones ({stated}).",
    )


def _undisclosed(values: Mapping[str, str], _: str, declared_none: bool) -> Draft:
    code = values.get("role", "")
    uk, en = ROLES_AS.get(code, code), role(code)[1]
    organisation, identifier = values.get("organisation"), values.get("identifier")
    uk_extra = " Особа задекларувала відсутність бізнес-інтересів." if declared_none else ""
    en_extra = " The person declared having no business interests." if declared_none else ""
    return Draft(
        "Незадекларований бізнес-інтерес",
        "Undeclared business interest",
        f"За реєстром особа, що перевіряється, є {uk} {organisation} ({identifier}); у декларації "
        f"цього не вказано.{uk_extra}",
        f"The register records the person being vetted as {en} of {organisation} ({identifier}); "
        f"this was not declared.{en_extra}",
    )


def _hostile(values: Mapping[str, str], _: str, __: bool) -> Draft:
    country = values.get("country", "")
    uk, en = COUNTRIES.get(country, (country, country))
    organisation, owner = values.get("organisation"), values.get("co_owner")
    return Draft(
        "Співвласник із держави-агресора",
        "Co-owner from a hostile state",
        f"{organisation}, пов'язана з особою, що перевіряється, має співвласника, "
        f"зареєстрованого в {uk}: {owner}.",
        f"{organisation}, linked to the person being vetted, has a co-owner registered in {en}: "
        f"{owner}.",
    )


_DISCREPANCIES = {
    "started_before_registration": _started_early,
    "role_not_on_register": _role_missing,
    "organisation_not_found": _not_found,
    "ended_after_dissolution": _ended_late,
    "role_period_differs": _period,
    "undisclosed_affiliation": _undisclosed,
    "hostile_state_link": _hostile,
}


def _list(value: object) -> list[object]:
    return list(value) if isinstance(value, list | tuple) else []


def _joined(value: object) -> str:
    if isinstance(value, list | tuple):
        return "; ".join(str(item) for item in value) or "-"
    return str(value) if value else "-"
