/* Stations-to-map walkthrough for the Explore step.
   Loaded only on the stations view (explore.html gates it), independent of
   the map backend toggle: station locations commit for every view and the
   bulk loop must work even when the map or bundled tiles are unavailable.

   Two flows share the existing per-row endpoints:
   - per-row "Look up" / manual-override forms (native POST fallback works
     without JS; the submit handler below adds the AJAX row removal), and
   - a bulk "Resolve all remaining" button that walks the table one name at
     a time, so simple mode's remote geocoder throttle (1 req/s) is respected
     and the user sees live progress. Individual failures stay in the table
     with their error for a manual override.

   Every successful resolution dispatches a "station-located" window event;
   map.js listens for it and refreshes drawn ride data when a map exists. */
(function () {
  "use strict";

  var table = document.getElementById("unlocated-table");
  var statusEl = document.getElementById("unlocated-status");
  var resolveAllButton = document.getElementById("resolve-all-stations");
  if (!table) return;

  var tableGone = false;

  function setStatus(text) {
    if (statusEl) statusEl.textContent = text;
  }

  function completeText() {
    return (
      table.dataset.completeText ||
      "All raw locations currently have coordinates."
    );
  }

  // Swap the (now empty) table for the success hint and retire the bulk
  // controls; guarded so it can only run once even if the bulk loop holds
  // detached row references afterwards.
  function markAllLocated() {
    if (tableGone) return;
    tableGone = true;
    var hint = document.createElement("p");
    hint.className = "hint";
    hint.textContent = completeText();
    table.parentNode.replaceChild(hint, table);
    var controls = document.getElementById("unlocated-controls");
    if (controls) controls.remove();
    var progress = document.getElementById("unlocated-progress");
    if (progress) progress.remove();
    var failureHint = document.getElementById("unlocated-failure-hint");
    if (failureHint) failureHint.remove();
  }

  function removeRow(form) {
    var row = form.closest("tr");
    if (row) row.remove();
    var remainingRows = Array.prototype.filter.call(
      table.querySelectorAll("tr"),
      function (candidate) { return candidate.querySelector("td"); }
    );
    if (!remainingRows.length) markAllLocated();
  }

  function lookup(form) {
    return fetch(form.action, {
      method: "POST",
      headers: { "Content-Type": "application/x-www-form-urlencoded" },
      body: "ajax=1"
    }).then(function (response) {
      return response.json().then(function (payload) {
        return { ok: response.ok, payload: payload };
      });
    });
  }

  function errorTextOf(result) {
    var payload = result.payload || {};
    return (
      (payload.location && payload.location.geocode_error) ||
      payload.message ||
      "No coordinates found."
    );
  }

  // --- per-row lookup ---
  var lookupForms = document.querySelectorAll(".photon-lookup-form");
  lookupForms.forEach(function (form) {
    form.addEventListener("submit", function (event) {
      event.preventDefault();
      var button = form.querySelector("button");
      if (!button) return;
      var row = form.closest("tr");
      var stationName = row ? row.querySelector("td").textContent.trim() : "";
      var originalLabel = button.textContent;
      button.disabled = true;
      button.textContent = "Looking up…";
      setStatus("Looking up " + stationName + "…");

      lookup(form)
        .then(function (result) {
          var payload = result.payload || {};
          if (!result.ok) {
            setStatus(payload.error || "Lookup failed.");
            return;
          }
          if (payload.ok) {
            setStatus(payload.message || "Saved location.");
            removeRow(form);
            window.dispatchEvent(
              new CustomEvent("station-located", { detail: payload })
            );
            return;
          }
          var errorCell = row ? row.children[2] : null;
          if (errorCell) errorCell.textContent = errorTextOf(result);
          setStatus(payload.message || errorTextOf(result));
        })
        .catch(function (error) {
          setStatus(error.message);
        })
        .then(function () {
          button.disabled = false;
          button.textContent = originalLabel;
        });
    });
  });

  // --- bulk resolve-all loop ---
  if (!resolveAllButton) return;

  var running = false;
  var stopRequested = false;

  function runBulk() {
    running = true;
    stopRequested = false;
    var originalLabel = resolveAllButton.textContent;
    resolveAllButton.textContent = "Stop";

    var forms = Array.prototype.slice.call(
      table.querySelectorAll(".photon-lookup-form")
    );
    var total = forms.length;
    if (!total) {
      running = false;
      resolveAllButton.textContent = originalLabel;
      return;
    }
    var resolved = 0;
    var failed = 0;
    var index = 0;
    var rowButtons = [];
    forms.forEach(function (form) {
      var button = form.querySelector("button");
      if (button) {
        button.disabled = true;
        rowButtons.push(button);
      }
    });

    function summary() {
      var text = "Resolved " + resolved + " of " + total;
      if (failed) text += ", " + failed + " failed";
      return text + ".";
    }

    function finish(stopped) {
      running = false;
      // The button may already be detached if the last row resolved and
      // markAllLocated retired the controls; setting properties on a
      // detached node is harmless either way.
      resolveAllButton.textContent = originalLabel;
      resolveAllButton.disabled = false;
      rowButtons.forEach(function (button) { button.disabled = false; });
      setStatus(stopped ? "Stopped — " + summary() : summary());
      if (resolved > 0) {
        window.dispatchEvent(
          new CustomEvent("station-located", { detail: { count: resolved } })
        );
      }
    }

    function step() {
      if (stopRequested) {
        finish(true);
        return;
      }
      if (index >= forms.length) {
        finish(false);
        return;
      }
      var form = forms[index];
      var row = form.closest("tr");
      var stationName = row ? row.querySelector("td").textContent.trim() : "";
      setStatus(
        "Looking up " + (index + 1) + " of " + total + ": " + stationName + "…"
      );

      lookup(form)
        .then(function (result) {
          var payload = result.payload || {};
          if (result.ok && payload.ok) {
            resolved += 1;
            removeRow(form);
          } else {
            failed += 1;
            var errorCell = row ? row.children[2] : null;
            if (errorCell) {
              errorCell.textContent = errorTextOf(result);
            }
          }
        })
        .catch(function (error) {
          failed += 1;
          var errorCell = row ? row.children[2] : null;
          if (errorCell) errorCell.textContent = error.message;
        })
        .then(function () {
          index += 1;
          step();
        });
    }

    step();
  }

  resolveAllButton.addEventListener("click", function () {
    if (running) {
      // Second click while running: finish after the in-flight lookup.
      stopRequested = true;
      resolveAllButton.disabled = true;
      setStatus("Stopping after the current lookup…");
      return;
    }
    runBulk();
  });
})();