"""Browser tests against a running application with the demo company.

uv run pytest tests/e2e --base-url http://127.0.0.1:8280

Every request to another host is blocked, so each test also proves that the application works
without internet. A message in the browser console fails the test.
"""

import os
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Browser, ConsoleMessage, Page, Route

PASSWORD = "norda-demo-2026"
AXE = Path(__file__).parents[2] / "frontend/node_modules/axe-core/axe.min.js"

SignIn = Callable[[str], Page]


@pytest.fixture(scope="session")
def base_url(base_url: str) -> str:
    return base_url or os.environ.get("E2E_URL", "http://127.0.0.1:8280")


@pytest.fixture
def sign_in(browser: Browser, base_url: str) -> Iterator[SignIn]:
    """Open a session for a person of the demo company."""
    contexts, problems = [], []

    def offline(route: Route) -> None:
        if route.request.url.startswith((base_url, "data:", "blob:")):
            route.continue_()
        else:
            problems.append(f"request to {route.request.url}")
            route.abort()

    def message(entry: ConsoleMessage) -> None:
        # A refused form comes back with status 422, which the browser also reports.
        if entry.type in {"error", "warning"} and "status of 422" not in entry.text:
            problems.append(f"{entry.type}: {entry.text}")

    def start(username: str) -> Page:
        context = browser.new_context(
            base_url=base_url, viewport={"width": 1440, "height": 900}, reduced_motion="reduce"
        )
        contexts.append(context)
        context.set_default_timeout(8_000)
        context.route("**/*", offline)
        page = context.new_page()
        page.on("console", message)
        page.on("pageerror", lambda error: problems.append(str(error)))
        page.goto("/login/")
        page.locator("[name=username]").fill(username)
        page.locator("[name=password]").fill(PASSWORD)
        page.get_by_role("button", name="Sign in").click()
        page.wait_for_url(f"{base_url}/")
        # Leaving a page while a part of it still loads is reported as an error by htmx.
        page.wait_for_load_state("networkidle")
        return page

    yield start
    for context in contexts:
        context.close()
    assert problems == []
