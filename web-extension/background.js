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
function onHtmlMessage(msg, sender) {
  if (msg.type !== "html" || !msg.html) return;
  console.log('Received HTML message, length:', msg.html.length);
  const { html } = msg;
  const blob = new Blob([html], { type: "text/html" });
  const url = URL.createObjectURL(blob);
  const sanitize = str => str.replace(/[\/\*:?"<>{}|]/g, "_");
  api.tabs.query({ active: true, lastFocusedWindow: true }).then(tabs => {
    const title = tabs[0]?.title || "page";
    const filename = `${sanitize(title)}-${Date.now()}.html`;
    api.downloads.download({ url, filename, saveAs: true })
      .then(downloadId => {
        console.log('Download started, id:', downloadId, 'file:', filename);
        try {
          const sendResult = api.runtime.sendMessage({ type: 'downloadStarted', filename });
          if (sendResult && typeof sendResult.catch === 'function') {
            sendResult.catch(() => {});
          }
        } catch (e) {
          // Popup may already be closed; download still proceeds.
        }
      })
      .catch(e => {
        console.error('Download failed:', e);
        try {
          const sendResult = api.runtime.sendMessage({ type: 'downloadFailed', message: e?.message || String(e) });
          if (sendResult && typeof sendResult.catch === 'function') {
            sendResult.catch(() => {});
          }
        } catch (sendError) {
          // Popup may already be closed.
        }
      })
      .finally(() => {
        setTimeout(() => URL.revokeObjectURL(url), 10000);
      });
  });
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

// Cleanup helper to release any overlay or scroll lock left after ride expansion
function cleanupRideOverview() {
  const overlaySelectors = [
    '.modal-backdrop',
    '.full-screen-overlay',
    'div[aria-modal="true"]',
    'div[data-layer="overlay"]'
  ];
  for (const sel of overlaySelectors) {
    const overlay = document.querySelector(sel);
    if (overlay) {
      try {
        overlay.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true }));
        console.log('Ride Details: dismissed overlay', sel);
      } catch (e) {
        console.warn('Ride Details: failed to dismiss overlay', sel, e);
      }
    }
  }
  if (document.body.style.overflow === 'hidden') {
    document.body.style.overflow = 'auto';
    console.log('Ride Details: reset body overflow');
  }
}

// Manual Ride Details function
function runRideOverview() {
  const extApi = (typeof browser !== 'undefined') ? browser : chrome;
  const selector = 'button[data-testid="core-ui-icon-button"]';
  const CLICK_DELAY_MS = 500;
  let clickCount = 0;

  async function sequence() {
    const buttons = Array.from(document.querySelectorAll(selector));
    if (buttons.length === 0) {
      cleanupRideOverview();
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
    cleanupRideOverview();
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

  function cleanup() {
    const overlaySelectors = [
      '.modal-backdrop',
      '.full-screen-overlay',
      'div[aria-modal="true"]',
      'div[data-layer="overlay"]'
    ];
    for (const sel of overlaySelectors) {
      const overlay = document.querySelector(sel);
      if (overlay) {
        try {
          overlay.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true }));
          console.log('Rip All Rides: dismissed overlay', sel);
        } catch (e) {
          console.warn('Rip All Rides: failed to dismiss overlay', sel, e);
        }
      }
    }
    if (document.body.style.overflow === 'hidden') {
      document.body.style.overflow = 'auto';
      console.log('Rip All Rides: reset body overflow');
    }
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
      cleanup();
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
    cleanup();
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

// Dispatch messages
api.runtime.onMessage.addListener(async (msg, sender) => {
  switch (msg.type) {
    case 'showMore':
      return handleShowMore();
    case 'rideOverview':
      return handleRideOverview();
    case 'capture':
      return handleCapture();
    case 'rip':
      return onRipMessage(msg, sender);
    case 'html':
      return onHtmlMessage(msg, sender);
  }
});
