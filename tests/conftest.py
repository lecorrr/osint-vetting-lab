import os
import shutil
from functools import cache
from pathlib import Path

import pytest
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
INTEGRATION = ROOT / "tests" / "integration"


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        if INTEGRATION in item.path.parents:
            item.add_marker(pytest.mark.integration)


def required_env(name: str) -> str:
    """A service URL for integration tests: skipped on a laptop without it, fatal in CI."""
    value = os.environ.get(name, "")
    if value:
        return value
    if os.environ.get("CI"):
        pytest.fail(f"{name} is not set in the pipeline")
    pytest.skip(f"set {name} to run the integration tests")


@cache
def _playwright_has_its_browser() -> bool:
    """Whether the Chromium this Playwright version expects is installed. A browsers
    folder can hold other versions' builds, so the test is to start one."""
    try:
        with sync_playwright() as playwright:
            playwright.chromium.launch(chromium_sandbox=False).close()
    except PlaywrightError:
        return False
    return True


def browser_path() -> str | None:
    """A Chromium for the capture tests: VETLAB_BROWSER_PATH, Playwright's own (None), or
    one on PATH. Skipped on a laptop without any, fatal in CI."""
    configured = os.environ.get("VETLAB_BROWSER_PATH", "")
    if configured:
        return configured
    if _playwright_has_its_browser():
        return None
    for name in ("google-chrome", "chromium", "chromium-browser"):
        found = shutil.which(name)
        if found:
            return found
    if os.environ.get("CI"):
        pytest.fail("no browser for the capture tests in the pipeline")
    pytest.skip("install a browser (uv run playwright install chromium) to run capture tests")
