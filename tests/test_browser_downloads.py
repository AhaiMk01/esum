"""ESUM never wants a file a page downloads.

In the managed browser patchright-cli saves such a file in `<cwd>/.patchright-cli/` and names it in
the reply to the `open`; opening the file's own URL succeeds and leaves the tab on its blank start
page. In an attached Chrome that open fails with "Download is starting" and the file goes to that
Chrome's own folder. The replies below are the daemon's own, from 0.16.0 and 0.16.2.
"""

from __future__ import annotations

import pytest

from esum.browser.daemon import BrowserError
from esum.browser.session import BrowserSession, TabLost, session_name
from esum.transport import Request, in_page

from test_browser_transports import FakeDaemon, make_site

FILE = "https://forum.example/file.zip"
PAGE = "https://forum.example/thread"
BLANK = "about:blank#patchright-ae6f810448faa97b3b30d378"


class DownloadingDaemon(FakeDaemon):
    """FakeDaemon whose named-tab `open` replies end with `lines` under `### Downloads`."""

    def __init__(self, lines=()):
        super().__init__()
        self.lines = lines

    def _run(self, command, args, name, options):
        output = super()._run(command, args, name, options)
        if command != "background-open" or "tab" not in options:
            return output
        tab = self.tabs(name)[options["tab"]]
        if args[0] == FILE:
            tab.url = BLANK
        return "\n".join([f"### Page\n- Page URL: {tab.url}\n- Page Title: Page\n### Snapshot\n[Snapshot](x.yml)",
                          *(["### Downloads", *self.lines] if self.lines else [])])


@pytest.fixture
def saved(isolated):
    """The folder patchright-cli saves in for ESUM, with a file ESUM knows nothing about."""
    folder = isolated / "browser" / ".patchright-cli"
    folder.mkdir(parents=True)
    (folder / "file.zip").write_bytes(b"someone else's")
    return folder


@pytest.mark.parametrize("line", ["- Saved to {}", "- file.zip is still downloading; run `wait 5000` to check again",
                                  "- file.zip failed: canceled"])
def test_a_url_that_is_a_file_says_so(saved, line):
    fake = DownloadingDaemon([line.format(saved / "file-1.zip")])
    with pytest.raises(BrowserError, match="is a file download, not a page") as e:
        BrowserSession(client=fake).open_tab(FILE)
    assert not isinstance(e.value, TabLost) and FILE in str(e.value) and e.value.help
    assert fake.named() == []


def test_a_url_that_is_a_file_says_so_in_an_attached_chrome(saved):
    class AttachedDaemon(FakeDaemon):
        def _run(self, command, args, name, options):
            output = super()._run(command, args, name, options)
            if args and args[0] == FILE:
                raise BrowserError(f"patchright-cli {command} (session {name!r}): Error: <module>: Download is starting")
            return output

    fake = AttachedDaemon()
    with pytest.raises(BrowserError, match="is a file download, not a page") as e:
        BrowserSession("attach", client=fake).open_tab(FILE)
    assert FILE in str(e.value) and e.value.help
    assert fake.named(session_name("attach", None)) == []


def test_a_t3_entry_page_that_is_a_file_says_so(saved):
    fake = DownloadingDaemon([f"- Saved to {saved / 'file-1.zip'}"])
    backend = in_page.make_backend(make_site(extras={"browser_home": "/file.zip"}), None, session=fake.session())
    with pytest.raises(BrowserError, match="is a file download, not a page"):
        backend.send(Request("GET", PAGE))


@pytest.mark.parametrize("url", [FILE, PAGE])
def test_a_file_esums_tab_downloaded_is_deleted_and_no_other(saved, url):
    (saved / "file-1.zip").write_bytes(b"from the page")
    session = BrowserSession(client=DownloadingDaemon([f"- Saved to {saved / 'file-1.zip'}"]))
    if url == FILE:
        with pytest.raises(BrowserError):
            session.open_tab(url)
    else:
        session.open_tab(url).close()  # the page itself loaded, so the call goes on
    assert [p.name for p in saved.iterdir()] == ["file.zip"]


def test_a_path_outside_esums_folder_is_never_deleted(saved, tmp_path):
    theirs = tmp_path / "theirs.zip"
    theirs.write_bytes(b"the user's")
    BrowserSession(client=DownloadingDaemon([f"- Saved to {theirs}",
                                            f"- Saved to {saved / '..' / '..' / '..' / 'theirs.zip'}"])).open_tab(PAGE)
    assert theirs.exists()
