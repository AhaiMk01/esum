"""ESUM never wants a file a page downloads.

It opens its tabs in the managed browser with `no-downloads`, so patchright-cli saves none. Opening
a file's own URL succeeds and leaves the tab on its blank start page, in every mode; in an attached
Chrome the file goes to that Chrome's own folder. The address below is the daemon's own (0.16.4).
"""

from __future__ import annotations

import pytest

from esum.browser.daemon import BrowserError
from esum.browser.session import BrowserSession, TabLost, session_name
from esum.transport import Request, in_page

from test_browser_transports import FakeDaemon, make_site

FILE = "https://forum.example/file.zip"
BLANK = "about:blank#patchright-ae6f810448faa97b3b30d378"


class FileDaemon(FakeDaemon):
    """FakeDaemon where `FILE` is a file."""

    def _run(self, command, args, name, options):
        output = super()._run(command, args, name, options)
        if command == "background-open" and args and args[0] == FILE:
            self.tabs(name)[options["tab"]].url = BLANK
        return output


@pytest.mark.parametrize("mode", ["managed", "attach"])
def test_a_url_that_is_a_file_says_so(mode):
    fake = FileDaemon()
    with pytest.raises(BrowserError, match="is a file download, not a page") as e:
        BrowserSession(mode, client=fake).open_tab(FILE)
    assert not isinstance(e.value, TabLost) and FILE in str(e.value) and e.value.help
    assert fake.named(session_name(mode, None)) == []


def test_a_t3_entry_page_that_is_a_file_says_so():
    backend = in_page.make_backend(make_site(extras={"browser_home": "/file.zip"}), None, session=FileDaemon().session())
    with pytest.raises(BrowserError, match="is a file download, not a page"):
        backend.send(Request("GET", "https://forum.example/thread"))
