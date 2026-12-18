import pytest

from reel_vault.fetch.session import InstagramError, LoginRequired, media_id, parse_response


def test_media_id_matches_instaloader():
    # Reference values from instaloader.Post.shortcode_to_mediaid before it was removed.
    assert media_id("DgnAPfgt0eq") == 4046203854842709930
    assert media_id("B") == 1
    # Private-account posts: 11-char id part + 28-char suffix (checked against Instagram).
    assert media_id("DbFtIpYT-MSFX7RAtsEaRLY1YJplE3qE-vArSg0") == media_id("DbFtIpYT-MS")


@pytest.mark.parametrize(
    "status,redirected,text",
    [
        (200, True, "<html>"),  # logged out: api call redirected to the homepage
        (401, False, '{"message":"Please wait a few minutes"}'),
        (400, False, '{"message":"checkpoint_required","status":"fail"}'),
    ],
)
def test_logged_out_answers_raise_login_required(status, redirected, text):
    with pytest.raises(LoginRequired):
        parse_response("feed/saved/posts/", status, redirected, text)


def test_rate_limit_and_html_are_instagram_errors():
    with pytest.raises(InstagramError, match="429"):
        parse_response("x/", 429, False, "")
    with pytest.raises(InstagramError, match="page instead of data"):
        parse_response("x/", 200, False, "<!DOCTYPE html>")


def test_ok_json_is_returned():
    assert parse_response("x/", 200, False, '{"status":"ok","items":[]}') == {"status": "ok", "items": []}


def _browser(evaluate):
    from types import SimpleNamespace

    from reel_vault.fetch.session import Browser

    browser = Browser.__new__(Browser)  # no real browser
    browser.page = SimpleNamespace(evaluate=evaluate, goto=lambda url: None)
    return browser


def test_browser_failure_retries_then_reports_network_down(monkeypatch):
    from playwright.sync_api import Error

    from reel_vault import network

    monkeypatch.setattr(network.time, "sleep", lambda s: None)
    answers = [Error("Failed to fetch"), Error("Failed to fetch"), {"status": 200, "redirected": False, "text": '{"items": []}'}]

    def flaky(js, arg):
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    assert _browser(flaky).api("media/1/info/") == {"items": []}

    def broken(js, arg):
        raise Error("Failed to fetch")

    with pytest.raises(network.NetworkDown, match="media/1/info/"):
        _browser(broken).api("media/1/info/")
