// popup.js – popup logic
const api = (typeof browser !== 'undefined') ? browser : chrome;

// Quick links to each supported system's ride-history page. All three portals
// serve the same Lyft ride-history SPA, so the same rip buttons below work on
// whichever tab is active. Each button carries its target in data-url.
document.querySelector('.cityLinks').addEventListener('click', (event) => {
  const btn = event.target.closest('button[data-url]');
  if (!btn) return;
  try {
    const result = api.tabs.create({ url: btn.dataset.url });
    if (result && typeof result.catch === 'function') result.catch(() => {});
  } catch (e) {
    // Tab creation can fail only in exotic contexts; ignore so the popup stays usable.
  }
});

function updateProgress(count) {
  const bar = document.getElementById('progressBarFill');
  const text = document.getElementById('progressText');
  text.textContent = `${count} ${count === 1 ? "click" : "clicks"}`;
  const widthPercent = Math.min(100, count * 5); // 5% per click, cap at 100
  bar.style.width = widthPercent + '%';
}

// reset progress bar for a new operation
function resetProgress() {
  const bar = document.getElementById('progressBarFill');
  const text = document.getElementById('progressText');
  bar.style.background = '#4caf50';
  bar.style.width = '0%';
  text.textContent = '0 clicks';
}

document.getElementById('captureBtn').addEventListener('click', () => {
  resetProgress();
  document.getElementById('progressText').textContent = 'Expanding all rides...';
  api.runtime.sendMessage({ type: 'capture' });
});

document.getElementById('showMoreBtn').addEventListener('click', () => {
  resetProgress();
  api.runtime.sendMessage({ type: 'showMore' });
});

document.getElementById('rideOverviewBtn').addEventListener('click', () => {
  resetProgress();
  api.runtime.sendMessage({ type: 'rideOverview' });
});

document.getElementById('ripBtn').addEventListener('click', () => {
  api.runtime.sendMessage({ type: 'rip' });
  window.close();
});

// listen for progress and status updates
api.runtime.onMessage.addListener(msg => {
  const bar = document.getElementById('progressBarFill');
  const text = document.getElementById('progressText');

  if (msg.type === 'showMoreProgress' || msg.type === 'rideOverviewProgress') {
    updateProgress(msg.count);
  }
  if (msg.type === 'showMoreFinished') {
    bar.style.background = '#2196f3';
    text.textContent = 'Load all rides complete';
  }
  if (msg.type === 'rideOverviewFinished') {
    bar.style.background = '#2196f3';
    text.textContent = 'Ride details loaded';
  }
  if (msg.type === 'downloadStarted') {
    bar.style.background = '#2196f3';
    text.textContent = `Download started: ${msg.filename}`;
  }
  if (msg.type === 'downloadFailed') {
    bar.style.background = '#f44336';
    text.textContent = `Download failed: ${msg.message}`;
  }
});
