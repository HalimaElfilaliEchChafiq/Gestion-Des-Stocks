"""The main journeys of the people who use the application."""

import re

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.conftest import AXE, SignIn

PAGES = (
    "/",
    "/products/",
    "/products/1/",
    "/movements/",
    "/scan/",
    "/replenishment/",
    "/orders/",
    "/orders/1/",
    "/insights/",
    "/insights/forecasts/",
    "/insights/unusual/",
    "/imports/",
    "/labels/?id=1",
    "/setup/",
    "/people/",
    "/audit/",
    "/account/",
)


def pieces(page: Page) -> int:
    return int(page.locator("[data-on-hand]").inner_text().replace(",", ""))


def test_receive_by_scanning_then_find_it_in_the_ledger(sign_in: SignIn) -> None:
    page = sign_in("sam")
    page.goto("/scan/")
    # A handheld scanner types the code and presses Enter.
    page.get_by_label("Barcode or SKU").fill("BRG-B07")
    page.keyboard.press("Enter")
    expect(page.locator("#scanned-title")).to_contain_text("bearing", ignore_case=True)
    before = pieces(page)
    page.locator("label.choice", has_text="Receive").click()
    page.get_by_label("Pieces").fill("20")
    page.locator("#found button[type=submit]").click()
    expect(page.locator("#found").get_by_role("status")).to_be_visible()
    assert pieces(page) == before + 20
    expect(page.locator("#found li").first).to_contain_text("Sam Ortiz")
    expect(page.locator("#found li").first).to_contain_text("+20")


def test_forecast_then_purchase_order(sign_in: SignIn) -> None:
    page = sign_in("nora")
    page.goto("/replenishment/")
    line = page.locator("[data-line]").first
    name = line.locator("td a .font-medium").inner_text()
    line.locator("a").first.click()
    expect(page.get_by_role("heading", level=1)).to_contain_text(name)
    chart = page.locator("[data-chart] canvas, [data-chart] svg").first
    expect(chart).to_be_visible()
    page.go_back()
    line = page.locator("[data-line]").first
    line.get_by_role("checkbox").check()
    quantity = line.get_by_role("spinbutton")
    pack = int(quantity.get_attribute("step") or 1)
    chosen = f"{int(quantity.input_value()) + pack}"
    quantity.fill(chosen)
    page.get_by_role("button", name=re.compile("purchase order")).click()
    page.wait_for_url(re.compile(r"/orders/"))
    expect(page.locator("main")).to_contain_text("PO-")
    expect(page.locator("main")).to_contain_text(name)
    expect(page.locator(f"main input[value='{chosen}']").first).to_be_visible()


def test_the_last_piece_is_sold_once(sign_in: SignIn) -> None:
    left, right = sign_in("sam"), sign_in("ines")
    for page in (left, right):
        page.goto("/scan/?code=LUB-O02")
    # Leave exactly one piece on the shelf in Fès.
    extra = pieces(left) - 1
    if extra < 0:
        left.locator("label.choice", has_text="Receive").click()
    elif extra:
        left.locator("label.choice", has_text="Sell").click()
    if extra:
        left.get_by_label("Pieces").fill(str(abs(extra)))
        left.locator("#found button[type=submit]").click()
        expect(left.locator("[data-on-hand]")).to_have_text("1")
    for page in (left, right):
        page.goto("/scan/?code=LUB-O02")
        if page.get_by_label("Warehouse").count():
            page.get_by_label("Warehouse").select_option("FES")
        expect(page.locator("[data-on-hand]")).to_have_text("1")
        page.locator("label.choice", has_text="Sell").click()
    for page in (left, right):
        page.locator("#found button[type=submit]").click(no_wait_after=True)
    for page in (left, right):
        expect(page.locator("[data-on-hand]")).to_have_text("0")
    accepted = [page.locator("#found .note-success").count() for page in (left, right)]
    refused = [page.locator("#found .note-error").count() for page in (left, right)]
    assert sum(accepted) == 1
    assert sum(refused) == 1


def test_command_palette_and_assistant(sign_in: SignIn) -> None:
    page = sign_in("nora")
    page.keyboard.press("Control+k")
    page.keyboard.type("safety glasses")
    option = page.get_by_role("option").first
    expect(option).to_contain_text("afety glasses")
    page.keyboard.press("Enter")
    page.wait_for_url("**/products/*/")

    page.keyboard.press("Control+j")
    page.get_by_label("Your question").fill("What will run out in Fes in the next 14 days?")
    page.keyboard.press("Enter")
    answer = page.locator("[data-answer]")
    expect(answer).to_contain_text("Looked up: products running out", timeout=60_000)
    expect(answer.locator("table a").first).to_be_visible()


def test_a_viewer_sees_no_actions(sign_in: SignIn) -> None:
    page = sign_in("paul")
    page.goto("/products/1/")
    expect(page.get_by_role("button", name="Receive")).to_have_count(0)
    page.goto("/replenishment/")
    expect(page.get_by_role("checkbox")).to_have_count(0)


@pytest.mark.parametrize("width", [1440, 390])
def test_pages_are_accessible_and_fit(sign_in: SignIn, width: int) -> None:
    page = sign_in("admin")
    page.set_viewport_size({"width": width, "height": 900})
    found = []
    for path in PAGES:
        page.goto(path)
        page.wait_for_load_state("networkidle")
        if page.evaluate("document.documentElement.scrollWidth > innerWidth"):
            found.append(f"{path}: wider than the screen")
        page.evaluate(AXE.read_text("utf8"))
        report = page.evaluate(
            "axe.run({runOnly: ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa']})"
        )
        found += [
            f"{path}: {violation['id']} {violation['nodes'][0]['html'][:160]}"
            for violation in report["violations"]
        ]
    assert found == []
