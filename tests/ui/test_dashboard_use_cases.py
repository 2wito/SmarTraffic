"""What people do with the dashboard, performed in a real browser."""

import re
from datetime import timedelta

import pytest
from playwright.sync_api import Locator, Page, expect
from tests.ui.conftest import Site, SiteFactory

from smart_traffic.api.system import LiveSettings
from smart_traffic.application.city import CityPart
from smart_traffic.domain.identifiers import JunctionId

pytestmark = pytest.mark.ui


def junction(page: Page, junction_id: str = "center") -> Locator:
    return page.locator(f'[data-junction="{junction_id}"]')


def lane_queue(page: Page, name: str) -> Locator:
    """The cell of the table that shows the queue of a lane."""
    row = junction(page).get_by_role("row", name=re.compile(f"^{name} ")).first
    return row.get_by_role("cell").nth(1)


def open_page(page: Page, site: Site, *, after: float = 60) -> None:
    site.pass_time(simulated=after)
    page.goto(site.url)
    expect(junction(page).locator(".score span")).to_have_text(re.compile("זורם|עמוס|פקוק"))


# Watching


def test_all_junctions_are_shown_from_north_to_south(page: Page, site: Site) -> None:
    open_page(page, site)

    expect(page.get_by_role("heading", level=2)).to_have_text(
        ["צומת המרכז", "צומת התחנה", "צומת הפארק"]
    )
    for item in page.locator(".junction").all():
        score = float(item.locator(".score strong").inner_text())
        assert 1 <= score <= 10
        expect(item.locator(".signal")).to_have_text(re.compile("^(ירוק|מתחלף)"))


def test_every_waiting_vehicle_is_drawn(page: Page, site: Site) -> None:
    open_page(page, site)
    shown = site.city.read_overview()

    for status in shown:
        assert status.congestion is not None
        waiting = sum(item.measurement.queue_length for item in status.congestion.movements)
        cars = junction(page, status.junction.junction_id).locator(".car")
        expect(cars).to_have_count(waiting)


def test_details_stay_open_while_the_numbers_change(page: Page, site: Site) -> None:
    open_page(page, site)
    details = junction(page).locator("details")
    details.locator("summary").click()
    site.pass_time(simulated=30)
    page.wait_for_timeout(1200)

    expect(details.get_by_role("row")).to_have_count(9)


def test_system_before_its_first_measurement(page: Page, site: Site) -> None:
    page.goto(site.url)

    expect(junction(page).locator(".score")).to_have_text(re.compile("ממתין למדידה"))
    expect(junction(page).locator(".queue-editor")).to_be_hidden()


# The clock


def test_clock_shows_real_utc_date_and_time_at_the_top_centre(page: Page, site: Site) -> None:
    open_page(page, site)
    clock = page.locator("#clock")

    # Half past ten in the evening in UTC is already the next day in Israel.
    expect(clock).to_contain_text("05.03.2026")
    expect(clock).to_contain_text(re.compile(r"22:30:\d\d"))
    expect(clock).to_contain_text("UTC")
    box, width = clock.bounding_box(), page.viewport_size
    assert box is not None
    assert width is not None
    assert box["y"] < 120
    assert abs(box["x"] + box["width"] / 2 - width["width"] / 2) < 5


def test_clock_does_not_depend_on_the_computer_of_the_viewer(page: Page, site: Site) -> None:
    page.add_init_script("Date.now = () => 0;")
    open_page(page, site)

    expect(page.locator("#clock")).to_contain_text(re.compile(r"22:30:\d\d"))


def test_simulated_time_is_shown_apart_from_the_real_time(page: Page, site: Site) -> None:
    open_page(page, site, after=600)

    expect(page.locator("#clock")).to_contain_text(re.compile(r"22:31:\d\d"))
    expect(page.locator("#simulated-clock")).to_contain_text(re.compile(r"22:39:59|22:40:00"))


# Controlling


def test_smart_lights_can_be_switched_off_and_on(page: Page, site: Site) -> None:
    open_page(page, site)
    smart = page.get_by_role("switch", name="רמזור חכם")
    wave = page.get_by_role("switch", name="גל ירוק")
    expect(smart).to_be_checked()

    smart.click()
    expect(wave).to_be_disabled()
    expect(wave).not_to_be_checked()
    assert not site.city.get_settings().smart_lights
    site.pass_time(simulated=130)
    expect(junction(page).locator(".signal")).to_contain_text("זמנים קבועים")

    page.reload()
    expect(smart).not_to_be_checked()
    smart.click()
    expect(wave).to_be_checked()
    site.pass_time(simulated=130)
    expect(junction(page).locator(".signal")).not_to_contain_text("זמנים קבועים")


def test_green_wave_can_be_switched_off(page: Page, site: Site) -> None:
    open_page(page, site)
    page.get_by_role("switch", name="גל ירוק").click()

    expect(page.get_by_role("switch", name="גל ירוק")).not_to_be_checked()
    page.wait_for_timeout(700)
    assert site.city.get_settings() == LiveSettings(speed=10, green_wave=False)


def test_speed_can_be_set_from_one_to_ten(page: Page, site: Site) -> None:
    open_page(page, site)
    speed, value = page.get_by_role("slider", name="מהירות"), page.locator("#speed-value")
    expect(value).to_have_text("פי 10")

    speed.press("Home")
    expect(value).to_have_text("זמן אמת")
    page.wait_for_timeout(700)
    assert site.city.get_settings().speed == 1

    speed.press("End")
    expect(value).to_have_text("פי 10")
    speed.fill("4")
    expect(value).to_have_text("פי 4")
    page.wait_for_timeout(700)
    assert site.city.get_settings().speed == 4


def test_change_made_elsewhere_appears_here(page: Page, site: Site) -> None:
    open_page(page, site)
    site.city.change_settings(LiveSettings(speed=3, smart_lights=False))

    expect(page.locator("#speed-value")).to_have_text("פי 3")
    expect(page.get_by_role("switch", name="רמזור חכם")).not_to_be_checked()


def test_vehicles_can_be_added_and_removed(page: Page, site: Site) -> None:
    open_page(page, site)
    editor = junction(page).locator(".queue-editor")
    result = editor.get_by_role("status")
    editor.get_by_role("combobox", name="שינוי תור").select_option(label="שמאלה ממזרח")
    remove = editor.get_by_role("button", name="הורד רכב")
    for _ in range(11):
        remove.click()
        page.wait_for_timeout(100)
    expect(result).to_have_text("אין רכבים בנתיב.")

    editor.get_by_role("button", name="הוסף 5").click()
    expect(result).to_have_text("הוספת 5 רכבים.")
    editor.get_by_role("button", name="הוסף 5").click()
    expect(result).to_have_text("הוספת 3 רכבים, והנתיב מלא.")
    editor.get_by_role("button", name="הוסף רכב").click()
    expect(result).to_have_text("הנתיב מלא.")
    remove.click()
    expect(result).to_have_text("הורדת רכב אחד.")

    junction(page).locator("summary").click()
    site.pass_time(simulated=1)
    expect(lane_queue(page, "שמאלה ממזרח")).to_have_text(re.compile("^[67]/8$"))


def test_click_on_the_map_chooses_the_lane(page: Page, site: Site) -> None:
    open_page(page, site)
    lane = junction(page).locator(".map svg g g", has=page.locator("title", has_text="שמאלה מדרום"))
    lane.locator("rect").first.click()

    expect(junction(page).get_by_role("combobox")).to_have_value("south_left")


# Trouble


def test_accident_raises_an_alert_that_later_disappears(page: Page, make_site: SiteFactory) -> None:
    site = make_site(accident=True)
    with site.serving():
        open_page(page, site, after=170)
        expect(page.locator(".alert")).to_have_count(0)

        site.pass_time(simulated=340)
        alert = page.locator(".alert", has_text="חשד לתאונה")
        expect(alert).to_contain_text("צומת הפארק, ישר או ימינה ממזרח")
        expect(junction(page, "park").locator(".blocked")).to_have_count(1)
        expect(page).to_have_title(re.compile(r"^\(\d+\) התראות"))

        site.pass_time(simulated=600)
        expect(alert).to_have_count(0)


def test_removed_vehicle_ends_the_suspected_accident(page: Page, make_site: SiteFactory) -> None:
    site = make_site(accident=True)
    with site.serving():
        open_page(page, site, after=510)
        expect(page.locator(".alert", has_text="חשד לתאונה")).to_have_count(1)
        editor = junction(page, "park").locator(".queue-editor")
        editor.get_by_role("combobox").select_option(label="ישר או ימינה ממזרח")
        editor.get_by_role("button", name="הורד רכב").click()
        site.pass_time(simulated=10)

        expect(page.locator(".alert", has_text="חשד לתאונה")).to_have_count(0)


def test_lost_connection_is_announced_and_recovers(page: Page, make_site: SiteFactory) -> None:
    site = make_site()
    message = page.locator("#connection")
    with site.serving():
        open_page(page, site)
        expect(message).to_be_hidden()
    expect(message).to_contain_text("אין קשר עם המערכת", timeout=10_000)
    junction(page).get_by_role("button", name="הוסף רכב").click()
    expect(junction(page).get_by_role("status")).to_contain_text("השינוי לא בוצע")

    with site.serving():
        expect(message).to_be_hidden(timeout=10_000)


# Layout and accessibility


def test_person_switches_to_the_real_junction_and_back(page: Page, site: Site) -> None:
    page.goto(site.url)
    city, zurich = page.locator("#junctions"), page.locator("#zurich-view")
    expect(page.locator("#junctions .junction")).to_have_count(3)
    expect(zurich).to_be_hidden()

    page.get_by_role("link", name="צומת אמיתי בציריך").click()
    expect(zurich).to_contain_text("חסכנו 3.1 שניות לכל רכב")
    expect(zurich).to_contain_text("קובץ הנתונים לא הותקן")
    expect(city).to_be_hidden()
    page.reload()
    expect(zurich).to_be_visible()

    page.go_back()
    expect(city).to_be_visible()
    expect(zurich).to_be_hidden()


def test_stopped_service_is_named_until_it_works_again(
    page: Page, site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    message = page.locator("#connection")
    page.goto(site.url)
    expect(page.locator(".junction")).to_have_count(3)
    expect(message).to_be_hidden()

    with monkeypatch.context() as failure:
        failure.setattr(site.city, "list_stopped_parts", lambda: [CityPart.INGEST])
        expect(message).to_contain_text("קליטת האירועים")

    expect(message).to_be_hidden()


@pytest.mark.parametrize("width", [320, 375, 768, 1360, 1920])
def test_page_fits_every_screen(page: Page, site: Site, width: int) -> None:
    page.set_viewport_size({"width": width, "height": 800})
    open_page(page, site)

    assert page.evaluate("document.documentElement.scrollWidth") <= width
    for control in page.locator("button, select, .switch, .speed").all():
        box = control.bounding_box()
        assert box is not None
        assert box["height"] >= 40
        assert box["x"] >= 0
        assert box["x"] + box["width"] <= width


def test_everything_can_be_reached_with_the_keyboard(page: Page, site: Site) -> None:
    open_page(page, site)
    reached = []
    for _ in range(10):
        page.keyboard.press("Tab")
        reached.append(page.evaluate("document.activeElement.id || document.activeElement.tagName"))

    assert reached[:2] == ["A", "A"]
    assert reached[2:6] == ["smart-lights", "green-wave", "speed", "SELECT"]
    assert reached[6:10] == ["BUTTON", "BUTTON", "BUTTON", "SUMMARY"]


def test_junction_ids_match_the_system(site: Site) -> None:
    site.pass_time(simulated=5)
    ids = [status.junction.junction_id for status in site.city.read_overview()]

    assert ids == [JunctionId("center"), JunctionId("station"), JunctionId("park")]
    assert site.city.real_now() - site.clock.current == timedelta(0)
