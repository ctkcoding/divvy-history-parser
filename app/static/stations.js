/* Stations-to-map walkthrough for the Explore step.
   Loaded only on the stations view (explore.html gates it), independent of
   the map backend toggle: station locations commit for every view and the
   bulk loop must work even when the map or bundled tiles are unavailable.

   Two flows share the existing per-row endpoints:
   - per-row "Look up" / manual-override forms (native POST fallback works
     without JS; the submit handler below adds the AJAX row removal), and
   - a bulk "Resolve all remaining" button that walks the table one name at
     a time, so the online fallback geocoder's 1 req/s throttle is respected
     (downloaded offline location packs answer immediately) and the user sees
     live progress. Individual failures stay in the table with their error
     for a manual override.
   - the optional offline-pack download form (simple mode), which posts to
     /geocode/pack/download and reports progress while the pack downloads.

   Every successful resolution dispatches a "station-located" window event;
   map.js listens for it and refreshes drawn ride data when a map exists. */
(function () {
  "use strict";

  var packForm = document.getElementById("geocode-pack-download-form");
  if (packForm) {
    packForm.addEventListener("submit", function (event) {
      event.preventDefault();
      var button = packForm.querySelector("button");
      var status = document.getElementById("geocode-pack-status");
      if (!button) return;
      var originalLabel = button.textContent;
      button.disabled = true;
      button.textContent = "Downloading…";
      if (status) status.textContent = "Downloading and verifying offline locations…";
      var city = (packForm.querySelector("input[name=city]") || {}).value || "";
      fetch(packForm.action, {
        method: "POST",
        headers: { "Content-Type": "application/x-www-form-urlencoded" },
        body: "ajax=1&city=" + encodeURIComponent(city)
      })
        .then(function (response) {
          return response.json().then(function (payload) {
            return { ok: response.ok, payload: payload };
          });
        })
        .then(function (result) {
          var payload = result.payload || {};
          if (result.ok && payload.ok) {
            if (status) status.textContent = payload.message || "Offline locations ready.";
            window.setTimeout(function () { window.location.reload(); }, 600);
            return;
          }
          if (status) status.textContent = payload.error || "Download failed.";
          button.disabled = false;
          button.textContent = originalLabel;
        })
        .catch(function (error) {
          if (status) status.textContent = error.message;
          button.disabled = false;
          button.textContent = originalLabel;
        });
    });
  }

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

  // A manual pin save from the map dialog reports its own message; surface it
  // in the stations status line instead of leaving the lookup prompt there.
  window.addEventListener("station-located", function (event) {
    var detail = event.detail || {};
    if (detail.location && detail.location.source === "manual" && detail.message) {
      setStatus(detail.message);
    }
  });

  // Swap the (now empty) table for the success hint and retire the bulk
  // controls; guarded so it can only run once even if the bulk loop holds
  // detached row references afterwards. When the manual mapping queue still
  // has rows, keep the progress header and point at the queue instead of
  // claiming every location is fixed.
  function markAllLocated() {
    if (tableGone) return;
    tableGone = true;
    var queue = document.getElementById("manual-queue");
    var hint = document.createElement("p");
    hint.className = "hint";
    hint.textContent = queue
      ? "All other station names have coordinates — the remaining locations are in the manual mapping queue above."
      : completeText();
    table.parentNode.replaceChild(hint, table);
    var controls = document.getElementById("unlocated-controls");
    if (controls) controls.remove();
    var progress = document.getElementById("unlocated-progress");
    if (progress && !queue) progress.remove();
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

  // --- manual mapping queue ---
  // A lookup that fails the zip-code gate is persisted with manual_queue=1
  // server-side; move its row into the manual mapping queue in place so the
  // user sees where it went without reloading.
  function ensureManualQueue() {
    var existing = document.getElementById("manual-queue");
    if (existing) return existing;
    var section = table.closest("section.card") || table.parentNode;
    var card = document.createElement("div");
    card.id = "manual-queue";
    card.className = "manual-queue";
    var heading = document.createElement("h3");
    heading.textContent = "Manual mapping queue (0)";
    card.appendChild(heading);
    var hint = document.createElement("p");
    hint.className = "hint";
    hint.textContent =
      "These locations failed the ZIP-code check — the geocoder returned a point outside the address's ZIP. Use “Place pin on map” to drop the pin inside the shaded ZIP boundary, or enter coordinates with the override form.";
    card.appendChild(hint);
    var queueTable = document.createElement("table");
    queueTable.id = "manual-queue-table";
    var header = document.createElement("tr");
    [
      "Raw location",
      "Rides",
      "ZIP",
      "Why it needs a pin",
      "Map pin / override"
    ].forEach(function (label) {
      var th = document.createElement("th");
      th.textContent = label;
      header.appendChild(th);
    });
    queueTable.appendChild(header);
    card.appendChild(queueTable);
    var progress = document.getElementById("unlocated-progress");
    if (progress && progress.parentNode === section) {
      progress.insertAdjacentElement("afterend", card);
    } else {
      section.insertBefore(card, section.firstChild);
    }
    return card;
  }

  function updateQueueHeading(card) {
    var heading = card.querySelector("h3");
    if (!heading) return;
    var queueTable = card.querySelector("table");
    var count = queueTable
      ? Array.prototype.filter.call(queueTable.querySelectorAll("tr"), function (tr) {
          return tr.querySelector("td");
        }).length
      : 0;
    heading.textContent = "Manual mapping queue (" + count + ")";
  }

  function moveRowToQueue(row, form, result) {
    if (!row) return false;
    var payload = result.payload || {};
    var trigger = row.querySelector(".manual-map-trigger");
    var card = ensureManualQueue();
    var queueTable = card.querySelector("table");
    var newRow = document.createElement("tr");

    var stationCell = document.createElement("td");
    stationCell.textContent = row.querySelector("td").textContent.trim();
    newRow.appendChild(stationCell);

    var ridesCell = document.createElement("td");
    var ridesBadge = document.createElement("span");
    ridesBadge.className = "badge";
    ridesBadge.textContent = row.children[1].textContent.trim();
    ridesCell.appendChild(ridesBadge);
    newRow.appendChild(ridesCell);

    var zip = payload.zip || (trigger && trigger.dataset.zip) || "";
    var zipCell = document.createElement("td");
    zipCell.textContent = zip || "—";
    newRow.appendChild(zipCell);

    var errorCell = document.createElement("td");
    errorCell.className = "station-error";
    errorCell.textContent = errorTextOf(result);
    newRow.appendChild(errorCell);

    var actionCell = document.createElement("td");
    if (trigger) {
      var button = trigger.cloneNode(true);
      if (zip) button.dataset.zip = zip;
      actionCell.appendChild(button);
    }
    var overrideForm = row.querySelector("form.row");
    if (overrideForm) actionCell.appendChild(overrideForm.cloneNode(true));
    newRow.appendChild(actionCell);

    queueTable.appendChild(newRow);
    updateQueueHeading(card);
    removeRow(form);
    return true;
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
            var location = payload.location || {};
            var latitude = location.latitude;
            var longitude = location.longitude;
            // When the pin mapper is available, let the user review the
            // looked-up point on the map. Closing the dialog accepts the
            // already-committed lookup; dragging the pin and saving replaces
            // it with a manual override.
            if (
              typeof window.openManualPinDialog === "function" &&
              latitude != null &&
              longitude != null
            ) {
              window.openManualPinDialog({
                stationRaw: payload.station_raw || stationName,
                name: stationName,
                zip: payload.zip || "",
                latitude: latitude,
                longitude: longitude,
                mode: "lookup",
                row: row,
                trigger: form,
                onCloseAccept: function () {
                  setStatus(payload.message || "Saved location.");
                  removeRow(form);
                  window.dispatchEvent(
                    new CustomEvent("station-located", { detail: payload })
                  );
                }
              });
              setStatus(
                "Looked up " + stationName +
                  " — drag the pin to adjust, or close to accept."
              );
              return;
            }
            setStatus(payload.message || "Saved location.");
            removeRow(form);
            window.dispatchEvent(
              new CustomEvent("station-located", { detail: payload })
            );
            return;
          }
          if (payload.location && payload.location.manual_queue) {
            moveRowToQueue(row, form, result);
            setStatus(
              "Queued for manual mapping: " + errorTextOf(result)
            );
            return;
          }
          var errorCell = row ? row.querySelector(".station-error") : null;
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
            var location = payload.location || {};
            if (location.manual_queue) {
              moveRowToQueue(row, form, result);
            } else {
              var errorCell = row ? row.querySelector(".station-error") : null;
              if (errorCell) {
                errorCell.textContent = errorTextOf(result);
              }
            }
          }
        })
        .catch(function (error) {
          failed += 1;
          var errorCell = row ? row.querySelector(".station-error") : null;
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