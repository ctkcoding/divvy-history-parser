// background.js – handles messaging, ride expansion, and HTML download
const api = (typeof browser !== 'undefined') ? browser : chrome;

if (!api.scripting) {
  console.warn('scripting API not available in this environment.');
}

console.log('Background worker initialized, api:', api);

async function getActiveTab() {
  const tabs = await api.tabs.query({ active: true, lastFocusedWindow: true });
  return tabs[0];
}

async function injectFunc(tabId, func) {
  await api.scripting.executeScript({
    target: { tabId },
    func
  });
}

async function injectContentScript(tabId) {
  await api.scripting.executeScript({
    target: { tabId },
    files: ["content.js"]
  });
}

const OFFSCREEN_DOCUMENT_PATH = "offscreen.html";
const BLOB_URL_REVOKE_DELAY_MS = 60000;
let creatingOffscreenDocument;

async function setupOffscreenDocument(path) {
  const offscreenUrl = api.runtime.getURL(path);
  const existingContexts = await api.runtime.getContexts({
    contextTypes: ["OFFSCREEN_DOCUMENT"],
    documentUrls: [offscreenUrl]
  });
  if (existingContexts.length > 0) return;

  if (creatingOffscreenDocument) {
    await creatingOffscreenDocument;
    return;
  }
  creatingOffscreenDocument = api.offscreen.createDocument({
    url: path,
    reasons: ["BLOBS"],
    justification: "MV3 service workers cannot create blob URLs; the offscreen document creates the download URL."
  });
  try {
    await creatingOffscreenDocument;
  } finally {
    creatingOffscreenDocument = null;
  }
}

function sanitizeFilename(str) {
  return str.replace(/[\/\*:?"<>{}|]/g, "_");
}

async function downloadHtml(html, filename) {
  if (typeof URL.createObjectURL === "function") {
    const blob = new Blob([html], { type: "text/html" });
    const url = URL.createObjectURL(blob);
    try {
      const downloadId = await api.downloads.download({ url, filename, saveAs: true });
      setTimeout(() => URL.revokeObjectURL(url), BLOB_URL_REVOKE_DELAY_MS);
      return downloadId;
    } catch (e) {
      URL.revokeObjectURL(url);
      throw e;
    }
  }

  await setupOffscreenDocument(OFFSCREEN_DOCUMENT_PATH);
  const response = await api.runtime.sendMessage({
    type: "createBlobUrl",
    target: "offscreen",
    html
  });
  if (!response?.url) throw new Error("Offscreen document did not return a blob URL.");
  return api.downloads.download({ url: response.url, filename, saveAs: true });
}

function notifyPopup(message) {
  try {
    const sendResult = api.runtime.sendMessage(message);
    if (sendResult && typeof sendResult.catch === 'function') {
      sendResult.catch(() => {});
    }
  } catch (e) {
    // Popup may already be closed.
  }
}

// Manual Rip Page: downloads the current page HTML without expanding rides first.
async function onRipMessage(msg, sender) {
  if (msg.type !== "rip") return;
  try {
    const activeTab = await getActiveTab();
    if (!activeTab) return;
    if (!api.scripting) {
      console.error('scripting API unavailable – cannot inject content script.');
      return;
    }
    await injectContentScript(activeTab.id);
    console.log('Injected content script into tab', activeTab.id);
  } catch (e) {
    console.error('Error in onRipMessage:', e);
  }
}

// Handle "html" from content script or the combined Rip All Rides function
async function onHtmlMessage(msg) {
  if (msg.type !== "html" || !msg.html) return;
  console.log('Received HTML message, length:', msg.html.length);
  const activeTab = await getActiveTab();
  const title = activeTab?.title || "page";
  const filename = `${sanitizeFilename(title)}-${Date.now()}.html`;
  try {
    const downloadId = await downloadHtml(msg.html, filename);
    console.log('Download started, id:', downloadId, 'file:', filename);
    notifyPopup({ type: 'downloadStarted', filename });
  } catch (e) {
    console.error('Download failed:', e);
    notifyPopup({ type: 'downloadFailed', message: e?.message || String(e) });
  }
}

// Manual Load All Rides function
function runShowMore() {
  const extApi = (typeof browser !== 'undefined') ? browser : chrome;
  const selector = 'button[data-testid="DATA_TESTID_SHOW_MORE"]';
  const CLICK_DELAY_MS = 500;
  let clickCount = 0;

  async function loop() {
    while (true) {
      const btn = document.querySelector(selector);
      if (!btn) break;
      if (btn.disabled || btn.getAttribute('aria-disabled') === 'true') break;

      btn.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true }));
      clickCount++;
      extApi.runtime.sendMessage({ type: 'showMoreProgress', count: clickCount });

      console.log('Load All Rides click', clickCount);
      await new Promise(r => setTimeout(r, CLICK_DELAY_MS));
    }
    extApi.runtime.sendMessage({ type: 'showMoreFinished', count: clickCount });
  }
  loop();
}

// Manual Ride Details function
function runRideOverview() {
  const extApi = (typeof browser !== 'undefined') ? browser : chrome;
  const selector = 'button[data-testid="core-ui-icon-button"]';
  const CLICK_DELAY_MS = 500;
  let clickCount = 0;

  // Defined inside the injected function so it is serialized into the page
  // context by both Firefox and Chrome scripting.executeScript.
  function cleanupModalAndScrollLock() {
    document.dispatchEvent(new KeyboardEvent('keydown', {
      key: 'Escape', code: 'Escape', bubbles: true
    }));
    document.dispatchEvent(new KeyboardEvent('keyup', {
      key: 'Escape', code: 'Escape', bubbles: true
    }));

    const overlaySelectors = [
      '.modal-backdrop',
      '.full-screen-overlay',
      'div[aria-modal="true"]',
      'div[data-layer="overlay"]',
      '[role="dialog"]',
      '[class*="modal"]',
      '[class*="overlay"]',
      '[class*="backdrop"]'
    ];
    for (const sel of overlaySelectors) {
      document.querySelectorAll(sel).forEach(el => {
        el.style.display = 'none';
        el.style.pointerEvents = 'none';
      });
    }

    for (const el of [document.documentElement, document.body]) {
      el.style.setProperty('overflow', 'auto', 'important');
      el.style.setProperty('overflow-x', 'auto', 'important');
      el.style.setProperty('overflow-y', 'auto', 'important');
      el.style.removeProperty('position');
      el.style.removeProperty('top');
      el.style.removeProperty('left');
      el.classList.remove(
        'modal-open',
        'scroll-lock',
        'scrollLock',
        'overflow-hidden',
        'no-scroll',
        'body-scroll-lock',
        'is-scroll-locked'
      );
    }

    const active = document.activeElement;
    if (active && active !== document.body && active !== document.documentElement) {
      active.blur();
    }
    window.focus();
  }

  async function sequence() {
    const buttons = Array.from(document.querySelectorAll(selector));
    if (buttons.length === 0) {
      cleanupModalAndScrollLock();
      extApi.runtime.sendMessage({ type: 'rideOverviewFinished', count: 0 });
      return;
    }

    const firstBtn = buttons[0];
    if (!firstBtn.disabled && firstBtn.getAttribute('aria-disabled') !== 'true') {
      firstBtn.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true }));
      clickCount++;
      extApi.runtime.sendMessage({ type: 'rideOverviewProgress', count: clickCount });
      console.log('Ride Details click', clickCount, '(first)');
      await new Promise(r => setTimeout(r, CLICK_DELAY_MS));
    }

    for (let i = 1; i < buttons.length; i++) {
      const btn = buttons[i];
      if (btn.disabled || btn.getAttribute('aria-disabled') === 'true') break;
      btn.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true }));
      clickCount++;
      extApi.runtime.sendMessage({ type: 'rideOverviewProgress', count: clickCount });

      console.log('Ride Details click', clickCount);
      await new Promise(r => setTimeout(r, CLICK_DELAY_MS));
    }

    await new Promise(r => setTimeout(r, 100));
    cleanupModalAndScrollLock();
    extApi.runtime.sendMessage({ type: 'rideOverviewFinished', count: clickCount });
  }
  sequence();
}

// Combined Rip All Rides function:
// Load All Rides -> wait for rendered rides -> Ride Details -> wait for expansion -> send HTML.
// Running this in the page context avoids relying on background state that MV3
// service workers/event pages can lose between messages.
function runExpandAll() {
  const extApi = (typeof browser !== 'undefined') ? browser : chrome;
  const showMoreSelector = 'button[data-testid="DATA_TESTID_SHOW_MORE"]';
  const rideOverviewSelector = 'button[data-testid="core-ui-icon-button"]';
  const CLICK_DELAY_MS = 500;
  let showMoreClicks = 0;
  let rideOverviewClicks = 0;

  // Defined inside the injected function so it is serialized into the page
  // context by both Firefox and Chrome scripting.executeScript.
  function cleanupModalAndScrollLock() {
    document.dispatchEvent(new KeyboardEvent('keydown', {
      key: 'Escape', code: 'Escape', bubbles: true
    }));
    document.dispatchEvent(new KeyboardEvent('keyup', {
      key: 'Escape', code: 'Escape', bubbles: true
    }));

    const overlaySelectors = [
      '.modal-backdrop',
      '.full-screen-overlay',
      'div[aria-modal="true"]',
      'div[data-layer="overlay"]',
      '[role="dialog"]',
      '[class*="modal"]',
      '[class*="overlay"]',
      '[class*="backdrop"]'
    ];
    for (const sel of overlaySelectors) {
      document.querySelectorAll(sel).forEach(el => {
        el.style.display = 'none';
        el.style.pointerEvents = 'none';
      });
    }

    for (const el of [document.documentElement, document.body]) {
      el.style.setProperty('overflow', 'auto', 'important');
      el.style.setProperty('overflow-x', 'auto', 'important');
      el.style.setProperty('overflow-y', 'auto', 'important');
      el.style.removeProperty('position');
      el.style.removeProperty('top');
      el.style.removeProperty('left');
      el.classList.remove(
        'modal-open',
        'scroll-lock',
        'scrollLock',
        'overflow-hidden',
        'no-scroll',
        'body-scroll-lock',
        'is-scroll-locked'
      );
    }

    const active = document.activeElement;
    if (active && active !== document.body && active !== document.documentElement) {
      active.blur();
    }
    window.focus();
  }

  async function clickShowMore() {
    while (true) {
      const btn = document.querySelector(showMoreSelector);
      if (!btn) break;
      if (btn.disabled || btn.getAttribute('aria-disabled') === 'true') break;

      btn.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true }));
      showMoreClicks++;
      extApi.runtime.sendMessage({ type: 'showMoreProgress', count: showMoreClicks });

      console.log('Rip All Rides: Load All Rides click', showMoreClicks);
      await new Promise(r => setTimeout(r, CLICK_DELAY_MS));
    }
    extApi.runtime.sendMessage({ type: 'showMoreFinished', count: showMoreClicks });
  }

  async function expandRides() {
    const buttons = Array.from(document.querySelectorAll(rideOverviewSelector));
    if (buttons.length === 0) {
      cleanupModalAndScrollLock();
      extApi.runtime.sendMessage({ type: 'rideOverviewFinished', count: 0 });
      return;
    }

    const firstBtn = buttons[0];
    if (!firstBtn.disabled && firstBtn.getAttribute('aria-disabled') !== 'true') {
      firstBtn.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true }));
      rideOverviewClicks++;
      extApi.runtime.sendMessage({ type: 'rideOverviewProgress', count: rideOverviewClicks });
      console.log('Rip All Rides: Ride Details click', rideOverviewClicks, '(first)');
      await new Promise(r => setTimeout(r, CLICK_DELAY_MS));
    }

    for (let i = 1; i < buttons.length; i++) {
      const btn = buttons[i];
      if (btn.disabled || btn.getAttribute('aria-disabled') === 'true') break;
      btn.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true }));
      rideOverviewClicks++;
      extApi.runtime.sendMessage({ type: 'rideOverviewProgress', count: rideOverviewClicks });

      console.log('Rip All Rides: Ride Details click', rideOverviewClicks);
      await new Promise(r => setTimeout(r, CLICK_DELAY_MS));
    }

    await new Promise(r => setTimeout(r, 100));
    cleanupModalAndScrollLock();
    extApi.runtime.sendMessage({ type: 'rideOverviewFinished', count: rideOverviewClicks });
  }

  async function sequence() {
    await clickShowMore();
    // Let the page render newly loaded rides before expanding them.
    await new Promise(r => setTimeout(r, 500));
    await expandRides();
    // Let the page settle after cleanup before capturing the HTML.
    await new Promise(r => setTimeout(r, 300));

    const doctype = document.doctype ? document.doctype.outerHTML + "\n" : "";
    const html = doctype + document.documentElement.outerHTML;
    extApi.runtime.sendMessage({ type: 'html', html });
  }

  sequence();
}

async function handleShowMore() {
  console.log('handleShowMore called');
  const activeTab = await getActiveTab();
  if (!activeTab) return;
  console.log('Active tab id:', activeTab.id);
  await injectFunc(activeTab.id, runShowMore);
  console.log('runShowMore injected');
}

async function handleRideOverview() {
  console.log('handleRideOverview called');
  const activeTab = await getActiveTab();
  if (!activeTab) return;
  console.log('Active tab id:', activeTab.id);
  await injectFunc(activeTab.id, runRideOverview);
  console.log('runRideOverview injected');
}

async function handleCapture() {
  console.log('handleCapture called');
  const activeTab = await getActiveTab();
  if (!activeTab) return;
  if (!api.scripting) {
    console.error('scripting API unavailable – cannot start Rip All Rides.');
    return;
  }
  console.log('Starting Rip All Rides for tab', activeTab.id);
  await injectFunc(activeTab.id, runExpandAll);
  console.log('runExpandAll injected');
}

// Dispatch messages. This listener is deliberately synchronous so it does not
// respond to messages targeted at the offscreen document or popup.
api.runtime.onMessage.addListener((msg, sender) => {
  switch (msg.type) {
    case 'showMore':
      handleShowMore();
      break;
    case 'rideOverview':
      handleRideOverview();
      break;
    case 'capture':
      handleCapture();
      break;
    case 'rip':
      onRipMessage(msg, sender);
      break;
    case 'html':
      onHtmlMessage(msg);
      break;
  }
});
