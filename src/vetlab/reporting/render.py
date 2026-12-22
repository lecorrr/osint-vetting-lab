"""HTML from the report template, and PDF from the HTML.

The template is autoescaped: names, notes and statements come from people and from the
sources, and none of them may become markup. WeasyPrint gets a URL fetcher that refuses
everything except the PNG previews embedded as data: URLs, so nothing in a report can make
the renderer reach out to the network or the disk.
"""

import base64
import binascii
from collections.abc import Mapping
from datetime import UTC, date, datetime
from functools import cache
from importlib.resources import files

import weasyprint
from jinja2 import Environment, PackageLoader, StrictUndefined, select_autoescape
from markupsafe import Markup
from weasyprint.urls import URLFetcherResponse

from vetlab.core.risk import Label
from vetlab.errors import InvalidInputError
from vetlab.reporting import i18n
from vetlab.reporting.diagram import connections_svg
from vetlab.reporting.model import (
    CaptureItem,
    CheckItem,
    ImageSignalItem,
    Monitoring,
    MonitorLine,
    PathStep,
    Reason,
    ReportData,
)

LANGUAGES = ("uk", "en")
_MONTHS_EN = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)


@cache
def _environment() -> Environment:
    return Environment(
        loader=PackageLoader("vetlab.reporting", "templates"),
        autoescape=select_autoescape(["html", "j2"]),
        undefined=StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
    )


@cache
def _css() -> str:
    return files("vetlab.reporting").joinpath("templates/report.css").read_text(encoding="utf-8")


def render_html(data: ReportData, language: str) -> str:
    if language not in LANGUAGES:
        raise InvalidInputError(f"report language must be one of {LANGUAGES}")
    environment = _environment().overlay()
    environment.filters.update(_filters(language))
    template = environment.get_template("report.html.j2")
    return template.render(
        data=data,
        lang=language,
        css=_css(),
        t=lambda key: i18n.text(key, language),
        scale=list(zip("ABCDEF", range(1, 7), strict=True)),
        limitations=[i18n.pick(pair, language) for pair in i18n.LIMITATIONS],
    )


PNG_DATA = "data:image/png;base64,"
MAX_IMAGE_BYTES = 8 * 1024 * 1024


class _NoFetching(weasyprint.URLFetcher):  # type: ignore[misc]  # untyped library
    """Refuses every URL but an embedded PNG: a report is self-contained, and nothing in
    one may make the renderer read a file or reach the network."""

    def fetch(self, url: str, headers: object = None) -> object:
        if url.startswith(PNG_DATA) and len(url) < MAX_IMAGE_BYTES * 4 // 3 + 64:
            try:
                body = base64.b64decode(url[len(PNG_DATA) :], validate=True)
            except binascii.Error as error:
                raise ValueError("an embedded image is not valid base64") from error
            if body.startswith(b"\x89PNG\r\n\x1a\n"):
                return URLFetcherResponse(url, body, {"Content-Type": "image/png"})
        raise ValueError(f"reports load no external resources ({url[:40]})")


def render_pdf(html: str) -> bytes:
    document = weasyprint.HTML(string=html, url_fetcher=_NoFetching())
    pdf: bytes = document.write_pdf()
    return pdf


def _filters(language: str) -> dict[str, object]:
    return {
        "label": lambda label: label.get(language) if isinstance(label, Label) else str(label),
        "when": lambda value: _when(value, language),
        "day": lambda value: _day(value, language),
        "role": lambda code: i18n.from_table(i18n.ROLES, code, language),
        "status": lambda code: i18n.from_table(i18n.STATUS, code, language),
        "band": lambda code: i18n.from_table(i18n.BANDS, code, language),
        "outcome": lambda code: i18n.from_table(i18n.OUTCOMES, code, language),
        "severity": lambda code: i18n.from_table(i18n.SEVERITY, code, language),
        "skip_reason": lambda code: i18n.from_table(i18n.SKIP_REASONS, code, language),
        "fact": lambda code: i18n.from_table(i18n.FACTS, code, language),
        "check": lambda check: _check(check, language),
        "reason": lambda reason: _reason(reason, language),
        "reliability": lambda letter: i18n.from_table(i18n.RELIABILITY, letter, language),
        "credibility": lambda digit: i18n.pick(i18n.CREDIBILITY[int(digit)], language),
        "fact_value": lambda value, key: _fact_value(value, key, language),
        "evidence_description": lambda text: i18n.from_table(i18n.EVIDENCE, text, language),
        "stop_reason": lambda code: i18n.from_table(i18n.STOP_REASONS, code, language),
        "archive": lambda item: _archive(item, language),
        "schedule": lambda watch: _schedule(watch, language),
        "runs": lambda line: _runs(line, language),
        "css_string": _css_string,
        "provenance": lambda code: i18n.from_table(i18n.IMAGE_PROVENANCE, code, language),
        "depicts": lambda code: i18n.from_table(i18n.IMAGE_DEPICTS, code, language),
        "image_fact": lambda code: i18n.from_table(i18n.IMAGE_FACTS, code, language),
        "image_signal": lambda signal: _image_signal(signal, language),
        "withheld": lambda code: i18n.from_table(i18n.SEARCH_WITHHELD, code or "", language),
        "quoted": lambda text: f"«{text}»" if language == "uk" else f"\u201c{text}\u201d",
        "diagram": lambda connections: connections_svg(connections, language),
        "flags": lambda codes: "; ".join(i18n.from_table(i18n.FLAGS, c, language) for c in codes),
        "step_arrow": lambda step: _step_arrow(step, language),
        "origin": lambda code: i18n.from_table(i18n.ORIGINS, code, language),
        "registry": lambda code: i18n.from_table(i18n.REGISTRY_STATES, code, language),
        "lookup": lambda code: i18n.from_table(i18n.LOOKUPS, code, language),
        "archive_link": lambda code: i18n.from_table(i18n.ARCHIVE_LINKS, code, language),
        "search_outcome": lambda code: i18n.from_table(i18n.SEARCH_OUTCOMES, code, language),
        "iso_day": lambda text: _day(date.fromisoformat(text), language) if text else "-",
        "phrase": lambda values, key: i18n.formatted(i18n.TEXT, key, values, language),
        "kilobytes": lambda size: i18n.formatted(
            i18n.TEXT, "kilobytes", {"size": f"{max(1, round(size / 1024)):,}"}, language
        ),
    }


def _css_string(text: str) -> Markup:
    """Text for a double-quoted CSS string inside <style>, where HTML escaping does not apply."""
    escaped = text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")
    escaped = escaped.replace("<", "\\3C ").replace(">", "\\3E ")
    return Markup(escaped)  # noqa: S704 - quotes and angle brackets are escaped above


def _fact_value(value: str, key: str, language: str) -> str:
    if key == "role":
        return i18n.from_table(i18n.ROLES, value, language)
    if key == "register_status":
        return i18n.from_table(i18n.REGISTER_STATUS, value.lower(), language)
    if key == "breaches" and language == "uk":
        for english, ukrainian in i18n.DATA_CLASSES.items():
            value = value.replace(english, ukrainian)
        return value.replace("[fabricated]", "[сфабрикований]")
    return value


def _archive(item: CaptureItem, language: str) -> str:
    when = _when(item.archived_at, language)
    shown = i18n.formatted(i18n.ARCHIVE_STATES, item.archive_state, {"at": when}, language)
    return f"{shown}: {item.archive_note}" if item.archive_note else shown


def _runs(line: MonitorLine, language: str) -> str:
    values = {"ok": str(line.runs_ok), "runs": str(line.runs)}
    return i18n.formatted(i18n.TEXT, "runs_ok", values, language)


def _schedule(watch: Monitoring, language: str) -> str:
    values = {"hours": str(watch.interval_hours), "until": _day(watch.ends_on, language)}
    return i18n.formatted(i18n.TEXT, "every_hours", values, language)


def _image_signal(signal: ImageSignalItem, language: str) -> str:
    values = dict(signal.values)
    key = signal.code
    if key == "location":
        near = "_near" if values.get("nearby") else ""
        if not values.get("country"):
            key = f"location_none{near}"
        elif values.get("on_coast") == "True":
            key = "location_coast"
        else:
            key = f"location{near}"
    if key == "gps_unusable":
        values["note"] = i18n.from_table(i18n.GPS_NOTES, values.get("note", ""), language)
    return i18n.formatted(i18n.IMAGE_SIGNALS, key, values, language)


def _step_arrow(step: PathStep, language: str) -> str:
    """The arrow points from whoever holds a role to where they hold it."""
    roles = ", ".join(i18n.from_table(i18n.ROLES, code, language) for code in step.relations)
    return f"\u2192 ({roles})" if step.forward else f"\u2190 ({roles})"


def _check(check: CheckItem, language: str) -> str:
    return i18n.formatted(i18n.CHECKS, check.code, check.values, language)


def _reason(reason: Reason, language: str) -> str:
    values: Mapping[str, str] = reason.values
    return i18n.formatted(i18n.REASONS, reason.code, values, language)


def _day(value: date | None, language: str) -> str:
    if value is None:
        return "-"
    if language == "uk":
        return f"{value:%d.%m.%Y}"
    return f"{value.day} {_MONTHS_EN[value.month - 1]} {value.year}"


def _when(value: datetime | None, language: str) -> str:
    if value is None:
        return "-"
    moment = value.astimezone(UTC)
    return f"{_day(moment.date(), language)} {moment:%H:%M} UTC"
