"""How ESUM tells failures apart. Every failed daemon reply becomes a `BrowserError` with the daemon's
own `code`; only a refused token has none, and is told by its message (`reply_code`). The rest of ESUM
reads only codes. If patchright-cli renames a code or rewords that message, update browser/daemon.py
and this file."""

import pytest

from esum.browser.daemon import AUTH_REJECTED, BrowserError, DaemonClient, reply_code
from esum.browser.session import cookie_jar, is_closed, is_not_open, is_tab_gone


def failed(output: str, **extra) -> dict:
    return {"success": False, "output": output, **extra}


CLOSED = "Error: Target page, context or browser has been closed"
TOKEN = "Error: the patchright-cli daemon on port 9321 rejected the auth token. Run the client as the same user"


def test_only_a_refused_token_is_told_by_its_message():
    assert reply_code(failed(TOKEN)) == AUTH_REJECTED
    assert reply_code(failed(CLOSED)) is None


@pytest.mark.parametrize("output", [
    "Error: Error: The stream has been closed",                      # a page's own exception
    "Error: page.evaluate: Error: Session 'chat' is not open",       # page text, not the daemon's
    "Error: page.evaluate: Error: Tab 'news' is not open yet",
    "Error: page.evaluate: Error: server rejected the auth token",
])
def test_page_errors_that_sound_alike_get_no_code(output):
    """eval passes a page's exception through; only the daemon's own messages imply a code."""
    assert reply_code(failed(output)) is None


def test_the_daemons_own_code_wins():
    # 0.11.1: a default-tab page that closed outside the daemon; the text never says "has been closed"
    gone = failed("This tab's page closed or crashed outside the daemon.", code="target_closed")
    assert reply_code(gone) == "target_closed"
    # a code ESUM doesn't act on beats text that would imply another
    assert reply_code(failed("No page open; Session 'x' is not open", code="no_page")) == "no_page"
    assert reply_code(failed(TOKEN, code=7)) == AUTH_REJECTED  # a non-string code is ignored
    assert reply_code({"success": True, "output": TOKEN}) is None  # only failures have codes


def test_codes_classify_the_failure():
    def err(code):
        return BrowserError("x", code=code)
    assert is_not_open(err("session_not_open")) and not is_tab_gone(err("session_not_open"))
    assert is_tab_gone(err("tab_not_open")) and is_not_open(err("tab_not_open"))
    assert is_closed(err("target_closed")) and not is_not_open(err("target_closed"))
    for other in ("no_page", None):
        assert not (is_closed(err(other)) or is_not_open(err(other)) or is_tab_gone(err(other)))
    # text alone decides nothing outside the daemon client
    assert not is_closed(BrowserError("patchright-cli eval (session 'esum'): " + CLOSED))


@pytest.mark.parametrize("reply, code", [
    (failed("Error: x", code="tab_not_open"), "tab_not_open"),
    (failed("Error: x"), None),
])
def test_the_client_raises_with_the_code(reply, code):
    client = DaemonClient(port=1)
    client.ensure_running = lambda: None
    client._send_with_token = lambda msg: reply
    with pytest.raises(BrowserError) as e:
        client.command("eval", ["1"], session="esum")
    assert e.value.code == code and str(e.value).endswith(reply["output"])


def test_cookie_list_reads_an_empty_jar():
    assert cookie_jar("0 cookies in this session") == []
    assert cookie_jar('[{"name": "a", "value": "b"}]') == [{"name": "a", "value": "b"}]
