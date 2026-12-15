import types

import instaloader
import pytest

from reel_vault.fetch import session
from reel_vault.fetch.session import SessionError, explain_instagram_error

exc = instaloader.exceptions


@pytest.mark.parametrize(
    "err",
    [
        exc.TooManyRequestsException("429"),
        exc.ConnectionException("JSON Query to graphql/query: Expecting value: line 1 column 1 (char 0)"),
        exc.ConnectionException('{"message":"Please wait a few minutes before you try again."}'),
        exc.LoginException('Login error: "fail" status, message "".'),
    ],
)
def test_throttling_is_named(err):
    assert "rate-limiting" in explain_instagram_error(err)


def test_feedback_required_is_named():
    err = exc.AbortDownloadException('400 Bad Request - "fail" status, message "feedback_required"')
    assert "flagged" in explain_instagram_error(err)


def test_other_errors_pass_through():
    assert explain_instagram_error(exc.BadCredentialsException("Wrong password.")) == "Wrong password."


def _loader(query):
    return types.SimpleNamespace(context=types.SimpleNamespace(graphql_query=query))


def test_check_raises_clear_error_instead_of_not_logged_in():
    def blocked(*_):
        raise exc.ConnectionException("JSON Query to graphql/query: Expecting value")

    with pytest.raises(SessionError, match="rate-limiting"):
        session._test_login(_loader(blocked))


def test_check_returns_username_or_none():
    assert session._test_login(_loader(lambda *_: {"data": {"user": {"username": "me"}}})) == "me"
    assert session._test_login(_loader(lambda *_: {"data": {"user": None}})) is None
