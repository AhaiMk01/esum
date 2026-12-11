// Page script (D-95) for Offer.love's My Offers page. The page gets the signed-in user's offers
// from the site's database over a WebSocket, keeps them in the site's own IndexedDB store and
// shows them 50 to a page; no request a client could send returns the whole list. This waits
// until the page says the user is signed in and the offers are ready, then reads that store and
// hands back a fixed set of fields per offer. It leaves out the store's tokens and account ids,
// and it types, clicks, submits and signs in to nothing. Parsing is in parse.py.
async (a) => {
  const deadline = Date.now() + a.timeout_ms;
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const visible = (el) => !!el && el.offsetParent !== null;
  const body = () => document.body.innerText;
  const header = () => (body().match(/[\d,]+ offers? from [\d,]+ merchants?/) || [""])[0];
  const signedIn = () => visible(document.getElementById("logout-btn"));
  const signedOut = () => visible(document.getElementById("login-btn"));
  // "Offers synced" until 2026-12; "Your offers are ready" since
  const synced = () => /Offers synced|Your offers are ready/i.test(body());
  const FIELDS = ["bank", "merchantName", "domainSld", "title", "details", "expiresAt", "startedAt",
                  "cardNumber", "accountLabel", "enrollmentStatus", "offerStatus", "activationRequired",
                  "isActivated"];

  while (Date.now() < deadline && !signedOut() && !(signedIn() && header() && synced())) await sleep(250);
  // signed out only when the sign-in form shows: a page showing neither is not a sign-out
  const state = {signed_in: signedIn(), signed_out: signedOut(), synced: synced(), header: header()};
  if (!state.signed_in) return {...state, offers: null};

  // opening a database that doesn't exist would create it: check first
  const DB = "OFFER_LOVE_DB", STORE = "OFFER_LOVE_OFFERS_DATA_PERSONAL";
  if (!(await indexedDB.databases()).some((d) => d.name === DB)) return {...state, offers: null};
  const db = await new Promise((resolve, reject) => {
    const open = indexedDB.open(DB);
    open.onsuccess = () => resolve(open.result);
    open.onerror = () => reject(open.error);
  });
  const ask = (call) => new Promise((resolve, reject) => {
    const req = call(db.transaction(STORE, "readonly").objectStore(STORE));
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
  const get = (key) => ask((s) => s.get(key));
  try {
    if (!db.objectStoreNames.contains(STORE)) return {...state, offers: null};
    // Since 2026-12 the page keeps the offers under "library:<uid>" as {uid, data, version, digest}
    // and leaves the older "offersData" / "offersDataUpdatedAt" keys as they last were. A profile
    // that signed in to another account keeps that one's entry too: take the signed-in user's, or
    // else the newest.
    const user = (body().match(/Signed in as (\S+)/) || [])[1];
    const libs = [];
    for (const k of await ask((s) => s.getAllKeys())) {
      if (!String(k).startsWith("library:")) continue;
      const v = await get(k);
      if (v && v.data && typeof v.data === "object") libs.push(v);
    }
    const stamp = (v) => Date.parse(v.version) || 0;
    const lib = libs.find((v) => user && v.uid === user) || libs.sort((x, y) => stamp(y) - stamp(x))[0];
    const data = lib ? lib.data : await get("offersData");
    const updated = lib ? lib.version : await get("offersDataUpdatedAt");
    const offers = [];
    for (const [merchant, list] of Object.entries(data || {})) {
      for (const o of list || []) {
        const kept = {merchant: merchant};
        for (const f of FIELDS) if (o[f] !== undefined && o[f] !== null) kept[f] = o[f];
        offers.push(kept);
      }
    }
    const when = updated instanceof Date ? updated : updated ? new Date(updated) : null;
    const iso = when && !isNaN(when) ? when.toISOString() : null;
    return {...state, updated: iso, offers: data ? offers : null};
  } finally {
    db.close();
  }
}
