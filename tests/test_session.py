import pytest

from reel_vault.fetch.session import InstagramError, LoginRequired, media_id, parse_response


def test_media_id_matches_instaloader():
    # Reference values from instaloader.Post.shortcode_to_mediaid before it was removed.
    assert media_id("DgnAPfgt0eq") == 4046203854842709930
    assert media_id("B") == 1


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
