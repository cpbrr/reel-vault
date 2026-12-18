"""Instagram session: a real browser with its own saved profile.

Since Nov 2026 Instagram answers scripted HTTP clients that carry a valid session
cookie with its logged-out page (instaloader#2804, #2818). So every Instagram API
call here runs as fetch() inside a logged-in browser page, with the website's own
cookies, headers and TLS. Media files then come from the CDN with plain requests.

The profile folder holds live IG cookies: anyone with it can act as the account,
so it is created 0700 and must never be committed or shared.
"""

from __future__ import annotations

import json
import os
import re
import time
from base64 import b64decode
from contextlib import suppress
from pathlib import Path
from urllib.parse import urlencode

from reel_vault.network import retry_network

HOME_URL = "https://www.instagram.com/"
# Instagram's web app id; the website sends it with every api/v1 call.
WEB_APP_ID = "936619743392459"
LOGIN_TIMEOUT_S = 600

FETCH_JS = """async ([url, appId]) => {
  const r = await fetch(url, {
    credentials: "include",
    headers: {"X-IG-App-ID": appId, "X-Requested-With": "XMLHttpRequest"},
  });
  return {status: r.status, redirected: r.redirected, text: await r.text()};
}"""


class SessionError(RuntimeError):
    pass


class InstagramError(RuntimeError):
    """Instagram refused or failed a request."""


class LoginRequired(InstagramError):
    pass


def media_id(shortcode: str) -> int:
    """The numeric id api/v1 wants, from a post's shortcode (base64 over A-Z a-z 0-9 - _)."""
    # Posts from private accounts have a 39-char code: the 11-char id part plus a 28-char suffix.
    shortcode = shortcode[:11]
    return int.from_bytes(b64decode(("A" * (12 - len(shortcode)) + shortcode).encode(), b"-_"), "big")


class Browser:
    """Microsoft Edge when installed, else Playwright's Chromium, on a persistent profile."""

    def __init__(self, profile_dir: Path, headless: bool = True):
        from playwright.sync_api import Error, sync_playwright

        profile_dir.mkdir(parents=True, exist_ok=True)
        if os.name == "posix":
            os.chmod(profile_dir, 0o700)
        self._pw = sync_playwright().start()
        try:
            try:
                self._ctx = self._pw.chromium.launch_persistent_context(
                    str(profile_dir), channel="msedge", headless=headless
                )
            except Error:
                # No Edge here (e.g. the homelab): needs `uv run playwright install chromium`.
                self._ctx = self._pw.chromium.launch_persistent_context(str(profile_dir), headless=headless)
            self.page = self._ctx.pages[0] if self._ctx.pages else self._ctx.new_page()
            retry_network(lambda: self.page.goto(HOME_URL), (Error,), "opening instagram.com")
        except Exception:
            self._pw.stop()
            raise
        self.username = ""

    def __enter__(self) -> Browser:
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def close(self) -> None:
        self._ctx.close()
        self._pw.stop()

    def logged_in_user_id(self) -> str | None:
        return next((c["value"] for c in self._ctx.cookies(HOME_URL) if c["name"] == "ds_user_id"), None)

    def api(self, path: str, params: dict | None = None) -> dict:
        """GET instagram.com/api/v1/<path> from inside the page, as the website does."""
        from playwright.sync_api import Error

        url = f"/api/v1/{path}" + (f"?{urlencode(params)}" if params else "")

        def call() -> dict:
            try:
                return self.page.evaluate(FETCH_JS, [url, WEB_APP_ID])
            except Error:
                # "Failed to fetch": the connection dropped. Start the next try on a fresh page.
                with suppress(Error):
                    self.page.goto(HOME_URL)
                raise

        res = retry_network(call, (Error,), path)
        return parse_response(path, res["status"], res["redirected"], res["text"])

    def whoami(self) -> str:
        user_id = self.logged_in_user_id()
        if not user_id:
            raise LoginRequired("no Instagram login in this browser profile")
        self.api("accounts/edit/web_form_data/")  # raises unless Instagram accepts the session
        # Display only: the homepage embeds the viewer's username next to its id.
        found = re.search(r'"username":"([^"]+)"[^{}]{0,200}?' + user_id, self.page.content())
        self.username = found.group(1) if found else f"user {user_id}"
        return self.username


def parse_response(path: str, status: int, redirected: bool, text: str) -> dict:
    # Logged out, Instagram redirects api calls to its homepage or login page.
    if redirected or status in (401, 403):
        raise LoginRequired(f"{path}: Instagram wants a login (HTTP {status})")
    if status == 429:
        raise InstagramError(f"{path}: Instagram is rate-limiting requests (HTTP 429)")
    try:
        data = json.loads(text)
    except ValueError:
        raise InstagramError(f"{path}: Instagram sent a page instead of data (HTTP {status})") from None
    message = data.get("message") or ""
    if message in ("login_required", "checkpoint_required", "challenge_required"):
        raise LoginRequired(f"{path}: {message}. Open Instagram in the browser and confirm any prompt.")
    if status != 200 or data.get("status") == "fail":
        raise InstagramError(f"{path}: HTTP {status} {message}".rstrip())
    return data


def open_session(profile_dir: Path) -> Browser:
    """Headless browser on the saved profile, confirmed logged in."""
    if not profile_dir.is_dir():
        raise SessionError("No Instagram login yet. Run `reel-vault login` first.")
    browser = Browser(profile_dir)
    try:
        browser.whoami()
    except LoginRequired as e:
        browser.close()
        raise SessionError(f"Instagram login expired ({e}). Run `reel-vault login` again.") from e
    except Exception:
        browser.close()
        raise
    return browser


def login(profile_dir: Path) -> str:
    """Opens a browser window; you log in there yourself (password and 2FA never pass through here)."""
    with Browser(profile_dir, headless=False) as browser:
        browser.page.goto(HOME_URL + "accounts/login/")
        print("Log in to Instagram in the browser window that just opened. Waiting up to 10 minutes...")
        deadline = time.monotonic() + LOGIN_TIMEOUT_S
        while not browser.logged_in_user_id():
            if time.monotonic() > deadline:
                raise SessionError("Timed out waiting for the Instagram login.")
            browser.page.wait_for_timeout(2000)
        browser.page.wait_for_timeout(3000)  # let the website finish setting its cookies
        browser.page.goto(HOME_URL)
        try:
            return browser.whoami()
        except InstagramError as e:
            raise SessionError(f"Logged in, but Instagram refused the check: {e}") from e
