import os

import pytest
from dotenv import load_dotenv

from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC


# Ensure APP_URL / credentials match the running app (same as Playwright tests)
load_dotenv()
APP_URL = os.getenv("APP_URL", "http://127.0.0.1:5000")
ADMIN_USERNAME = os.getenv("ADMIN_USERNAME", "admin")
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "admin123")


@pytest.fixture(scope="session")
def driver():
    """Session-scoped Selenium WebDriver.

    Assumes a local Chrome/Chromium + chromedriver on PATH.
    Adjust to use Firefox or remote WebDriver if needed.
    """
    drv = webdriver.Chrome()
    drv.maximize_window()
    yield drv
    drv.quit()


def wait_for_text(driver, needle: str, timeout: int = 30):
    """Wait until `needle` appears in the page body text (case-insensitive)."""
    needle_lower = needle.lower()

    def _predicate(drv):
        body_text = drv.find_element(By.TAG_NAME, "body").text.lower()
        return needle_lower in body_text

    WebDriverWait(driver, timeout).until(_predicate, message=f"Timed out waiting for text: {needle!r}")


def send_chat_message(driver, text: str):
    """Type into #chat-input and click #send-btn (matches static/index.html & app.js)."""
    textarea = driver.find_element(By.CSS_SELECTOR, "#chat-input")
    send_btn = driver.find_element(By.CSS_SELECTOR, "#send-btn")

    textarea.clear()
    textarea.send_keys(text)

    # Button becomes enabled when there is non-whitespace text in the textarea
    WebDriverWait(driver, 10).until(lambda d: send_btn.is_enabled())
    send_btn.click()


def login(driver):
    """Log into the app via /login and wait for the initial Event Planner prompt."""
    driver.get(f"{APP_URL}/login")

    # Wait for login form
    WebDriverWait(driver, 20).until(
        EC.visibility_of_element_located((By.CSS_SELECTOR, "#username"))
    )

    user_input = driver.find_element(By.CSS_SELECTOR, "#username")
    pass_input = driver.find_element(By.CSS_SELECTOR, "#password")
    login_btn = driver.find_element(By.CSS_SELECTOR, "#login-btn")

    user_input.clear()
    user_input.send_keys(ADMIN_USERNAME)
    pass_input.clear()
    pass_input.send_keys(ADMIN_PASSWORD)
    login_btn.click()

    # After successful login we should see the initial event topic prompt
    wait_for_text(
        driver,
        "What's your event topic or name?",
        timeout=30,
    )


def get_summary_date_value(driver) -> str:
    """Return the Date value from the Event Summary card."""
    summary_card = WebDriverWait(driver, 30).until(
        EC.visibility_of_element_located((By.CSS_SELECTOR, ".summary-card"))
    )

    date_value_el = summary_card.find_element(
        By.XPATH,
        """//div[contains(@class,'summary-item')]
         /span[contains(@class,'summary-label') and normalize-space()='Date:']
         /following-sibling::span[contains(@class,'summary-value')]""",
    )
    return date_value_el.text.strip()


@pytest.mark.selenium
def test_event_planner_single_date_selenium(driver):
    """Drive conversation with a single date and assert summary shows that date."""
    login(driver)

    # EVENT_TOPIC
    send_chat_message(driver, "AI Tech Conference 2026")

    # EVENT_DESCRIPTION
    wait_for_text(driver, "What's the description?", timeout=30)
    send_chat_message(
        driver,
        "A two-day conference focusing on practical AI applications for startups.",
    )

    # EVENT_CITY
    wait_for_text(driver, "Where will this event take place?", timeout=30)
    send_chat_message(driver, "San Francisco, CA")

    # TENTATIVE_DATE (single date)
    wait_for_text(driver, "either a single date (YYYY-MM-DD)", timeout=30)
    single_date = "2026-05-20"
    send_chat_message(driver, single_date)

    # EXPECTED_PARTICIPANTS
    wait_for_text(driver, "How many people are you expecting to attend?", timeout=30)
    send_chat_message(driver, "150")

    # BUDGET
    wait_for_text(driver, "What's your budget for this event in USD?", timeout=30)
    send_chat_message(driver, "75000")

    # VENUE_TYPE
    wait_for_text(driver, "type of venue are you looking for?", timeout=30)
    send_chat_message(driver, "Conference Hall")

    # We should now see the confirmation summary
    wait_for_text(driver, "Event Summary", timeout=30)

    date_value = get_summary_date_value(driver)
    assert date_value == single_date


@pytest.mark.selenium
def test_event_planner_date_range_selenium(driver):
    """Drive conversation with a date range and assert summary shows the range text."""
    # Start a fresh conversation using the UI's "New Event" button
    # (this calls resetConversation() in static/app.js)
    new_chat_btn = WebDriverWait(driver, 20).until(
        EC.element_to_be_clickable((By.CSS_SELECTOR, "#new-chat-btn"))
    )
    new_chat_btn.click()

    # Wait again for the initial prompt of a new conversation
    wait_for_text(driver, "What's your event topic or name?", timeout=30)

    # EVENT_TOPIC
    send_chat_message(driver, "AI Retreat 2026")

    # EVENT_DESCRIPTION
    wait_for_text(driver, "What's the description?", timeout=30)
    send_chat_message(driver, "A 3-day leadership and AI strategy retreat.")

    # EVENT_CITY
    wait_for_text(driver, "Where will this event take place?", timeout=30)
    send_chat_message(driver, "Austin, TX")

    # TENTATIVE_DATE (date range)
    wait_for_text(driver, "either a single date (YYYY-MM-DD)", timeout=30)
    start_date = "2026-05-20"
    end_date = "2026-05-22"
    date_range = f"{start_date} to {end_date}"
    send_chat_message(driver, date_range)

    # EXPECTED_PARTICIPANTS
    wait_for_text(driver, "How many people are you expecting to attend?", timeout=30)
    send_chat_message(driver, "60")

    # BUDGET
    wait_for_text(driver, "What's your budget for this event in USD?", timeout=30)
    send_chat_message(driver, "40000")

    # VENUE_TYPE
    wait_for_text(driver, "type of venue are you looking for?", timeout=30)
    send_chat_message(driver, "Resort")

    # Wait for the summary and check the date label
    wait_for_text(driver, "Event Summary", timeout=30)
    date_value = get_summary_date_value(driver)

    expected_range_text = f"between {start_date} and {end_date}"
    assert expected_range_text in date_value