# Logins, keys and browsers

**English** · [简体中文](logins.zh-CN.md)

The short version is in the [README](../README.md#logins-and-browsers): ESUM reports `LOGIN NEEDED`,
you log in yourself, and ESUM and the agent never handle passwords. This page has the details.

## Which sites start Chrome

FlyerTalk, Reddit, LINUX DO, NodeSeek, NGA, Kanxue, 52pojie, 1point3acres, CardCenter, Aligned
Incentives, Hyatt, Hilton, Marriott and the Discourse bookmarks go through Chrome, which needs
patchright-cli 0.15.1 or newer (`uv tool install -U patchright-cli`). ESUM rejects an older daemon
before opening Chrome.

```sh
uv tool run --from patchright-cli patchright install chrome   # only if Chrome is missing
```

- **Never:** Doctor of Credit, 美国信用卡指南, Miles Earn and Burn, Savewise, Wings of the Points, IHG,
  Hacker News, V2EX, Substack, ITA Matrix and AeroLOPA.
- **For some actions:** Google Flights for `fares` and `search --all`; Offer.love for `my-offers`
  (your own offers, read from its My Offers page).
- **Only after a bot check:** USCardForum and Offer.love when Cloudflare challenges a read,
  FlightConnections when its AWS WAF does. USCardForum also starts one for a bookmark its saved key
  can't make.

## Which Chrome ESUM uses

| Mode | Browser | When to use |
|---|---|---|
| `managed` *(default)* | ESUM's own Chrome profile | Log in once there; it stays separate from your everyday browsing |
| `native` | Your everyday Chrome, with all its logins | Turn on remote debugging once at `chrome://inspect/#remote-debugging` (Chrome 144+); Chrome asks you to allow the connection |
| `attach` | A Chrome you started with `--remote-debugging-port` | A dedicated profile you control; pass `--cdp=<url>` for a port other than 9222 |

> [!WARNING]
> In `native` mode ESUM's tabs open in your real browser, and any program that drives that session can act on every site you're logged in to. That's why you have to turn it on yourself.
>
> ESUM leaves your own tabs alone: their downloads, dialogs and requests are untouched. For up to 30 minutes after the last call, while ESUM stays connected, a page in a background tab may see itself as focused.

## A key for a Discourse forum

Discourse forums (USCardForum, LINUX DO) can keep a key, so reads see your account without a
browser. Run `esum uscf login` in your own terminal: it asks for the scopes (`read`, or
`read,write` for bookmarks), opens the page in your browser, and takes the payload you copy after
approving.

- The key is saved in your OS credential store (Windows Credential Manager, macOS Keychain, Linux
  Secret Service; `~/.esum/auth/` where there is none), and is never printed.
- To revoke it, use the forum's Preferences, Apps page (`/my/preferences/apps`). ESUM never
  revokes a key for you.
- `esum keys` lists the saved keys, never a key itself.
- `esum keys ui` opens a local page to add, replace or remove ESUM's copy, after Windows Hello,
  Touch ID or a fingerprint confirms it's you.

## Logging out of a site in ESUM's browser

Ask your agent. It deletes that site's cookies in ESUM's own Chrome profile, never in your
everyday Chrome. This needs patchright-cli 0.13.0 or newer, whose `cookie-clear` takes `--domain`
([AhaiMk01/patchright-cli#54](https://github.com/AhaiMk01/patchright-cli/issues/54)); with an older
one the agent asks you to upgrade.

## Why not just copy my Chrome cookies?

On Windows, Chrome's App-Bound Encryption ties cookies to your real profile, so Chrome treats a
copied profile or cookie file as logged out. `native` mode asks your running Chrome instead, with
your consent.
