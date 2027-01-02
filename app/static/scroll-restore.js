// Preserve the reader's scroll position across full-page navigations
// (Explore sub-tabs, Filter/Clear, wizard Back/Next, and any other same-origin
// link or form submit). The scroll percentage is saved to sessionStorage
// before the navigation starts and restored on the next page, so button
// clicks no longer bounce the reader back to the top.
//
// Hash-targeted navigations (e.g. clean/discard -> #data-cleanup, review
// strike redirects to a route-row anchor) keep their native anchor jump:
// restoration is skipped when the landing URL has a hash. Back/forward via
// bfcache keeps the browser's own restoration because this only restores on
// DOMContentLoaded/load, which bfcache pages do not re-fire.
(function () {
  "use strict";

  var KEY = "bikeshare:scroll-pct";

  function maxScroll() {
    var doc = document.documentElement;
    return Math.max(0, doc.scrollHeight - window.innerHeight);
  }

  function save() {
    var ms = maxScroll();
    if (ms > 0) {
      try {
        sessionStorage.setItem(KEY, String(window.scrollY / ms));
      } catch (err) {
        // Storage unavailable: restoration is a nicety, never a failure.
      }
    }
  }

  function restore() {
    if (window.location.hash) return; // anchor navigations keep their target
    var raw;
    try {
      raw = sessionStorage.getItem(KEY);
    } catch (err) {
      return;
    }
    if (raw === null) return;
    var pct = parseFloat(raw);
    if (!isFinite(pct)) return;
    var ms = maxScroll();
    if (ms > 0) window.scrollTo(0, Math.min(ms, pct * ms));
  }

  function isNavigableAnchor(anchor) {
    if (!anchor || anchor.target === "_blank" || anchor.hasAttribute("download")) {
      return false;
    }
    var href = anchor.getAttribute("href") || "";
    if (href === "" || href.charAt(0) === "#") return false;
    return !/^(javascript:|mailto:|tel:)/i.test(href);
  }

  document.addEventListener(
    "click",
    function (event) {
      if (
        event.defaultPrevented ||
        event.button !== 0 ||
        event.metaKey ||
        event.ctrlKey ||
        event.shiftKey ||
        event.altKey
      ) {
        return;
      }
      var anchor = event.target && event.target.closest ? event.target.closest("a") : null;
      if (anchor && isNavigableAnchor(anchor)) save();
    },
    true
  );

  document.addEventListener(
    "submit",
    function (event) {
      var form = event.target;
      if (!form || form.target === "_blank") return;
      save();
    },
    true
  );

  document.addEventListener("DOMContentLoaded", restore);
  window.addEventListener("load", restore);
})();