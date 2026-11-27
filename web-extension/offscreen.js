// offscreen.js – creates blob URLs for Chrome MV3 service-worker downloads.
// Firefox never loads this document.
const api = chrome;

api.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (msg.target !== "offscreen" || msg.type !== "createBlobUrl") return;

  const blob = new Blob([msg.html], { type: "text/html" });
  const url = URL.createObjectURL(blob);
  sendResponse({ url });

  // Keep the URL alive long enough for the save-location prompt.
  setTimeout(() => URL.revokeObjectURL(url), 60000);
});
