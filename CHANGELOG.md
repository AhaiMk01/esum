# Changelog

## Unreleased

- Fixed: `aerolopa` passed over configurations, flights and seats it couldn't read without saying so, and
  could answer "no flights listed" when AeroLOPA had changed its page. `fleet`, `schedule`, `routes`,
  `seatmap` and `seats` now say how many entries they left out (`unreadable`), and a page with no readable
  entry is an error.
- Works with patchright-cli 0.16.5; 0.16.4 is still enough. With 0.16.5, `--browser=attach` and
  `--browser=native` also keep your logins when that Chrome restarts just as ESUM opens its tab.

## 0.4.1

- Fixed: with `--browser=attach` or `--browser=native`, the first call after you closed or restarted that
  Chrome ran in a separate browser without your logins and reported success. ESUM now attaches again, or
  says that it can't.
- Now needs patchright-cli 0.16.4 or newer: run `uv tool install -U patchright-cli`, then
  `patchright-cli kill-all`.
- Files a page downloads in the managed browser are no longer saved at all, and a URL that is a file
  fails at once in an attached Chrome too, instead of after 5 seconds.

## 0.4.0

- Now needs patchright-cli 0.16.2 or newer: run `uv tool install -U patchright-cli`, then
  `patchright-cli kill-all`. If the old daemon is still running after an upgrade, ESUM says so.
- `--browser=attach` and `--browser=native` open ESUM's tabs in the background, as the default mode
  does: your Chrome no longer comes to the front on every call.
- Fixed: when ESUM couldn't attach to your Chrome (`--browser=attach` or `native`), the help said the
  site may have changed; it now says what to turn on in Chrome.
- A browser check's steps no longer have the agent scale the click on a HiDPI screen: a screenshot
  now has the page's own pixels.
- Fixed: opening a URL that turns out to be a file download now says so
  instead of "ESUM's tab ... was closed or left the site", and files a page downloads while ESUM
  opens it in the managed browser are deleted instead of piling up in
  `~/.esum/browser/.patchright-cli/`.
- A page that starts a download as it loads now opens instead of timing out after 30 seconds.
- Fixed: every `matrix search` failed with "Unknown name internalUser".
- Fixed: the first `marriott` call in a new browser profile often failed with "Execution context was
  destroyed".
- Fixed: `aerolopa schedule` had lost each flight's configuration, layout, aisle access, Wi-Fi and days.
- `aerolopa seats` and `savewise giftcards` now say when the site shows that data only after sign-in,
  as both now do, instead of answering "0 found". `aerolopa seats --rating all` still
  lists the seats.
- `esum-site-author` skill: agents follow links with a real `click` and use `goto` for addresses they
  start from or build. A click that opens a new tab is followed with `adopt`.
- `esum-site-author` skill: "observe only" while exploring is now a default you can widen for a site
  in your own words.
- Fixed: the skill's logged-in and Markdown-site steps now create their named tab with `open`;
  `goto` failed there.

## 0.3.1

- Fixed: `hyatt rates` and `hyatt search` omitted `rateFilter=woh` when calling Hyatt's
  `roomrates` endpoint, causing many properties (both US and international) to return
  `points: null` even when award rooms were open, and sent `suiteUpgrade=true`, which
  mixed voucher-only Suite Upgrade Award plans (`STEXLP`) into standalone points pricing.
  ESUM now queries award rooms with `rateFilter=woh&suiteUpgrade=false`, defensively
  ignores `STEX*` / `SUITE_UPGRADE` certificate plans when computing `points` and
  `cpp_usd`, and falls back to Standard cash rates when a property has no award rooms
  (unless `--points-only` or `--max-points` is set).

## 0.3.0

- Four new built-in hotel award sites — `ihg` (IHG One Rewards, T2 without a browser), `hyatt`
  (World of Hyatt, T3), `hilton` (Hilton Honors, T3), and `marriott` (Marriott Bonvoy, T3) — bringing
  ESUM to 28 built-in sites. All four are read-only (Tier 0) and work anonymously without login.
- Each site shares four actions: `hotels` (code lookup; Award Categories 1–8 on Hyatt, indicative
  points ranges on Hilton), `search` (dated city comparison with USD cash conversion and `cpp_usd`
  sorting; paginated up to `--max-pages` on Marriott), `rates` (room-by-room points, cash, `cpp_usd`,
  and remaining room inventory `qty` on IHG/Hyatt/Hilton; 5th Night Free on 5-night Marriott stays),
  and `calendar` (multi-date availability scan; Hyatt's native multi-tier calendar covers up to 92
  days per call).
- A new `hotel-awards` workflow in the `esum` skill covering cross-chain site selection, request
  budgets, pre-tax vs after-tax pricing, elite 4th/5th Night Free notes, and the opportunity-cost
  `effective_cpp` model.

## 0.2.4

- Thread output gives each post's link: when a site's post URLs follow the post number (Discourse
  forums such as USCardForum and linux.do), the header adds `Post #N: <URL with <N>>`. The `esum`
  skill now has agents cite each post as a link, `[#N](<post URL>)`, instead of a bare `#N`, which
  chat apps such as Orca turn into a link to issue N of the current GitHub repo.

## 0.2.3

- Fixed: `offerlove my-offers` kept returning the list from the last time Offer.love's My Offers
  page synced the old way, and noted that the page had not said "Offers synced". The page now says
  "Your offers are ready" and keeps your offers in a new place in its store; ESUM reads them from
  there, so the list and its `updated` time are current again.

## 0.2.2

- Fixed: T2 sites that borrow the browser's login (`curl_cffi` with your browser's cookies) sent
  Client Hints (`Sec-Ch-Ua*`) for curl_cffi's own Chrome version and Windows platform, and an
  English `Accept-Language`, next to your browser's User-Agent and cookies. They now send what
  your browser would: the hints follow its Chrome version and platform, and `Accept-Language`
  follows its languages, so a site that checks the headers against each other or against its
  clearance cookie sees one browser.

## 0.2.1

- A new workflow in the `esum` skill: which of your own card-linked offers (every bank Offer.love
  reads) pay off as gift cards you resell. It matches your offers to Aligned Incentives and
  CardCenter deals, recomputes the profit from your offer, and checks face value, standing prices
  and terms.
- Fixed: in `attach` and `native` mode, downloads you started in your own Chrome tabs while ESUM
  was connected were saved to a temporary folder and deleted, and dialogs in your tabs were
  dismissed ([#1](https://github.com/AhaiMk01/esum/issues/1)). The fix is in patchright-cli
  0.15.1, which ESUM now requires in every mode: run `uv tool install -U patchright-cli`, then
  `patchright-cli kill-all`.

## 0.2.0

- A new site, `wotp` (Wings of the Points): which US card points (Chase UR, AmEx MR, Citi TYP,
  Capital One, Bilt, Marriott Bonvoy) transfer to which airline programs and at what ratio, by
  airline, currency or alliance. `programs` compares the currencies, `changes` reads the chart's
  change log, and `notes` says what the ratios assume. That makes 24 built-in sites.
- `offerlove merchants` lists Offer.love's whole merchant directory in one request (about 5,900
  merchants with their offer counts), filtered by name or by offer count; `merchant` then reads
  one merchant's offers. The directory is a day behind at times, and the output says so and
  points to the merchant's own live page.
- Fixed: Offer.love's lists (`bank`, `latest`, `expiring`, `my-offers`) said nothing matched when
  `--offset` was past the last row; they now say how many rows there are.
- Fixed: `--fields all` prints the columns in the rows' own order, whichever row first has a value.

## 0.1.0

The first public release.

- The `esum` command: one command line for 23 built-in sites in four groups (cards, points and
  deals; flights; tech and security; communities and newsletters), on four engines (Discourse,
  WordPress, vBulletin, Discuz!) and standalone modules. `esum list` shows them, and `esum docs <site>`
  shows each one's actions and quirks.
- Whole threads in one compact format, lists as TOON tables, results in pages, large results
  written to a file, and the next commands to run under every result.
- Three ways to reach a site, set per site: plain HTTP, a Chrome-fingerprint client, and a real
  Chrome tab driven by patchright-cli, opened in the background in the default mode.
- Fare tools: `matrix ladder` finds the cheapest fare that meets a condition, `gflights fares`
  lists what the airline sells on the flights you name, `gflights search --all` reads the rows
  behind "View more flights".
- `offerlove my-offers` reads every offer on your own cards from Offer.love's My Offers page, in a
  background tab of the browser you signed in with, and says which ones are already added.
- One write, behind the user's yes and logged: a Discourse forum bookmark.
- Two skills: `esum`, which teaches an agent when and how to use the command, and
  `esum-site-author`, which lets an agent add a site of your own from its URL.
