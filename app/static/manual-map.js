/* Manual pin-placement mapper for the Stations to map tab.
   Reuses the vendored MapLibre GL JS and PMTiles assets served locally by
   Flask; no external map or geocoder requests are made. Each trigger
   (.manual-map-trigger) opens the modal map focused on the address's bundled
   ZIP polygon (when known), lets the user click/drag a pin, and saves through
   the existing manual-override endpoint (source='manual'). Zip-gate failures
   in the manual mapping queue and every located station use the same dialog. */
(function () {
  "use strict";

  var triggers = document.querySelectorAll(".manual-map-trigger");

  var dialog = document.getElementById("manual-map-dialog");
  var notice = document.getElementById("manual-map-notice");
  var simpleMode = notice && notice.dataset.simpleMode === "1";

  if (!dialog) {
    triggers.forEach(function (trigger) {
      trigger.addEventListener("click", function () {
        if (!notice) return;
        if (simpleMode) {
          notice.textContent =
            "This build doesn't include the bundled map tiles — enter coordinates with the override form instead.";
        } else {
          notice.innerHTML =
            "Enable the map backend on the <a href=\"/map\">Map tab</a> to place pins on the map.";
        }
      });
    });
    return;
  }

  if (!window.maplibregl || !window.pmtiles) {
    triggers.forEach(function (trigger) {
      trigger.addEventListener("click", function () {
        if (notice) {
          notice.textContent = simpleMode
            ? "Map libraries did not load; reload the app."
            : "Map libraries did not load; enable the map backend and reload.";
        }
      });
    });
    return;
  }

  var titleEl = document.getElementById("manual-map-title");
  var captionEl = document.getElementById("manual-map-caption");
  var coordsEl = document.getElementById("manual-map-coords");
  var statusEl = document.getElementById("manual-map-status");
  var closeButton = document.getElementById("manual-map-close");
  var saveButton = document.getElementById("manual-map-save");
  var canvas = document.getElementById("manual-map-canvas");
  // Zoom clamp follows the served PMTiles archive (data-min-zoom/max-zoom).
  var minZoom = parseInt(canvas.dataset.minZoom, 10);
  var maxZoom = parseInt(canvas.dataset.maxZoom, 10);
  if (!(minZoom >= 0 && maxZoom >= minZoom)) {
    minZoom = 10;
    maxZoom = 15;
  }
  var cityCenter = (canvas.dataset.cityCenter || "41.88,-87.63")
    .split(",")
    .map(Number);
  var cityBbox = (canvas.dataset.cityBbox || "-87.95,41.60,-87.50,42.15")
    .split(",")
    .map(Number);

  var protocol = new pmtiles.Protocol();
  maplibregl.addProtocol("pmtiles", protocol.tile);

  var currentMap = null;
  var marker = null;
  var currentContext = null;
  var pendingCloseAccept = null;
  var currentPin = null;
  var clickHandlerRegistered = false;
  var stylePromise = fetch("/static/vendor/map/style.json")
    .then(function (response) {
      if (!response.ok) throw new Error("Local map style failed to load.");
      return response.json();
    })
    .then(function (style) {
      style.sources.protomaps.url =
        "pmtiles://" + window.location.origin + "/map/tiles.pmtiles";
      // MapLibre requires absolute resource URLs when a style object is passed
      // directly, so the relative sprite path from style.json must become
      // absolute here.
      if (style.sprite && style.sprite.charAt(0) === "/") {
        style.sprite = window.location.origin + style.sprite;
      }
      return style;
    });

  function setStatus(text) {
    if (statusEl) statusEl.textContent = text;
  }

  function setCoordsText(latitude, longitude) {
    if (!coordsEl) return;
    if (latitude === null || longitude === null) {
      coordsEl.textContent = "Click the map to place the pin.";
    } else {
      coordsEl.textContent =
        "Pin: " + latitude.toFixed(5) + ", " + longitude.toFixed(5);
    }
  }

  function emptyZipData() {
    return { type: "FeatureCollection", features: [] };
  }

  function zipData(info) {
    return {
      type: "FeatureCollection",
      features: [
        {
          type: "Feature",
          properties: { zip: info.zip },
          geometry: info.geometry
        }
      ]
    };
  }

  function addZipLayers(map) {
    if (!map.getSource("manual-zip")) {
      map.addSource("manual-zip", {
        type: "geojson",
        data: emptyZipData()
      });
    }
    if (!map.getLayer("manual-zip-fill")) {
      map.addLayer({
        id: "manual-zip-fill",
        type: "fill",
        source: "manual-zip",
        paint: { "fill-color": "#2f5d9a", "fill-opacity": 0.1 }
      });
    }
    if (!map.getLayer("manual-zip-line")) {
      map.addLayer({
        id: "manual-zip-line",
        type: "line",
        source: "manual-zip",
        paint: { "line-color": "#2f5d9a", "line-width": 2 }
      });
    }
  }

  function setZipPolygon(map, info) {
    var source = map.getSource("manual-zip");
    if (source) source.setData(info ? zipData(info) : emptyZipData());
  }

  function setPin(latitude, longitude) {
    currentPin = { latitude: latitude, longitude: longitude };
    if (marker) {
      marker.setLngLat([longitude, latitude]);
    } else if (currentMap) {
      marker = new maplibregl.Marker({ draggable: true, color: "#b91c1c" })
        .setLngLat([longitude, latitude])
        .addTo(currentMap);
      marker.on("dragend", function () {
        var lngLat = marker.getLngLat();
        currentPin = { latitude: lngLat.lat, longitude: lngLat.lng };
        setCoordsText(currentPin.latitude, currentPin.longitude);
        if (saveButton) saveButton.disabled = false;
      });
    }
    setCoordsText(latitude, longitude);
    if (saveButton) saveButton.disabled = false;
  }

  function removeMarker() {
    if (marker) {
      marker.remove();
      marker = null;
    }
    currentPin = null;
  }

  function ensureMap() {
    return stylePromise.then(function (style) {
      if (currentMap) return currentMap;
      currentMap = new maplibregl.Map({
        container: "manual-map-canvas",
        style: style,
        center: [cityCenter[1], cityCenter[0]],
        zoom: 11,
        minZoom: minZoom,
        maxZoom: maxZoom,
        attributionControl: true
      });
      currentMap.addControl(new maplibregl.NavigationControl(), "top-right");
      return new Promise(function (resolve) {
        currentMap.on("load", function () {
          addZipLayers(currentMap);
          if (!clickHandlerRegistered) {
            clickHandlerRegistered = true;
            currentMap.on("click", function (event) {
              setPin(event.lngLat.lat, event.lngLat.lng);
              setStatus("");
            });
          }
          resolve(currentMap);
        });
        currentMap.on("error", function (event) {
          if (event && event.error) {
            setStatus("Map error: " + event.error.message);
          }
        });
      });
    });
  }

  function fitPoint(map, latitude, longitude) {
    map.fitBounds(
      [
        [longitude - 0.004, latitude - 0.004],
        [longitude + 0.004, latitude + 0.004]
      ],
      { padding: 40, maxZoom: Math.min(15, maxZoom) }
    );
  }

  function fitCity(map) {
    map.fitBounds(
      [
        [cityBbox[0], cityBbox[1]],
        [cityBbox[2], cityBbox[3]]
      ],
      { padding: 20 }
    );
  }

  // Open the pin dialog for either an existing .manual-map-trigger or a
  // lookup result supplied by stations.js. Lookup mode pre-places the pin at
  // the geocoded point; closing the dialog accepts that already-committed
  // location via onCloseAccept, while dragging the pin and saving replaces it
  // with a manual override.
  function openMapper(options) {
    if (notice) notice.textContent = "";
    var trigger = options.trigger || null;
    currentContext = {
      stationRaw: options.stationRaw || "",
      name: options.name || "",
      zip: (options.zip || "").trim(),
      trigger: trigger,
      row: options.row || (trigger ? trigger.closest("tr") : null),
      lookup: options.mode === "lookup"
    };
    pendingCloseAccept = options.onCloseAccept || null;
    var stationName = currentContext.name;
    var zip = currentContext.zip;
    var existingLat = options.latitude;
    var existingLon = options.longitude;
    if (existingLat === undefined || existingLat === null) {
      existingLat = trigger && trigger.dataset.latitude
        ? parseFloat(trigger.dataset.latitude)
        : null;
    }
    if (existingLon === undefined || existingLon === null) {
      existingLon = trigger && trigger.dataset.longitude
        ? parseFloat(trigger.dataset.longitude)
        : null;
    }
    var hasExisting =
      existingLat !== null &&
      existingLon !== null &&
      isFinite(existingLat) &&
      isFinite(existingLon);

    removeMarker();
    if (saveButton) saveButton.disabled = true;
    setCoordsText(null, null);
    setStatus("");
    titleEl.textContent =
      (currentContext.lookup
        ? "Confirm location for "
        : hasExisting
          ? "Adjust location for "
          : "Place pin for ") + stationName;
    captionEl.textContent = "Loading map context…";
    dialog.showModal();

    ensureMap()
      .then(function (map) {
        map.resize();
        setZipPolygon(map, null);
        if (hasExisting) setPin(existingLat, existingLon);

        var zipRequest = zip
          ? fetch("/zips/" + encodeURIComponent(zip) + ".json").then(function (response) {
              if (!response.ok) return null;
              return response.json();
            }).catch(function () { return null; })
          : Promise.resolve(null);

        return zipRequest.then(function (info) {
          setZipPolygon(map, info);
          if (currentContext && currentContext.lookup) {
            if (info) {
              captionEl.textContent =
                "ZIP " + info.zip +
                " is shaded — pin is at the looked-up location. Drag the pin and save to adjust, or close to accept the lookup.";
            } else {
              captionEl.textContent =
                "Pin is at the looked-up location. Drag the pin and save to adjust, or close to accept the lookup.";
            }
          } else if (info) {
            captionEl.textContent =
              "ZIP " + info.zip +
              " is shaded — click inside it (or drag the pin) to set the location.";
          } else if (zip) {
            captionEl.textContent =
              "ZIP " + zip +
              " is not in the bundled boundaries — click the map to place the pin.";
          } else {
            captionEl.textContent =
              "No ZIP found in the address — click the map to place the pin.";
          }
          if (hasExisting) {
            fitPoint(map, existingLat, existingLon);
          } else if (info && info.bbox && info.bbox.length === 4) {
            map.fitBounds(
              [
                [info.bbox[0], info.bbox[1]],
                [info.bbox[2], info.bbox[3]]
              ],
              { padding: 20, maxZoom: Math.min(14, maxZoom) }
            );
          } else {
            fitCity(map);
          }
        });
      })
      .catch(function (error) {
        captionEl.textContent = "";
        setStatus(error.message);
      });
  }

  function removeDataRow(table) {
    if (!table) return true;
    var remaining = Array.prototype.filter.call(
      table.querySelectorAll("tr"),
      function (candidate) { return candidate.querySelector("td"); }
    );
    return remaining.length === 0;
  }

  function afterSaved(payload) {
    var row = currentContext ? currentContext.row : null;
    var trigger = currentContext ? currentContext.trigger : null;
    var queueTable = document.getElementById("manual-queue-table");
    var unlocatedTable = document.getElementById("unlocated-table");

    if (row && queueTable && queueTable.contains(row)) {
      row.remove();
      if (removeDataRow(queueTable)) {
        var queueCard = document.getElementById("manual-queue");
        var section = queueCard ? queueCard.parentNode : null;
        if (queueCard) queueCard.remove();
        if (!document.getElementById("unlocated-table")) {
          var progress = document.getElementById("unlocated-progress");
          if (progress) progress.remove();
          if (section) {
            var doneHint = document.createElement("p");
            doneHint.className = "hint";
            doneHint.innerHTML = '<span class="badge ok">All located ✓</span>';
            section.appendChild(doneHint);
          }
        }
      }
    } else if (row && unlocatedTable && unlocatedTable.contains(row)) {
      row.remove();
      if (removeDataRow(unlocatedTable)) {
        var queue = document.getElementById("manual-queue");
        var hint = document.createElement("p");
        hint.className = "hint";
        hint.textContent = queue
          ? "All other station names have coordinates — the remaining locations are in the manual mapping queue above."
          : (unlocatedTable.dataset.completeText ||
            "All raw locations currently have coordinates.");
        unlocatedTable.parentNode.replaceChild(hint, unlocatedTable);
        var controls = document.getElementById("unlocated-controls");
        if (controls) controls.remove();
        if (!queue) {
          var progressEl = document.getElementById("unlocated-progress");
          if (progressEl) progressEl.remove();
        }
        var failureHint = document.getElementById("unlocated-failure-hint");
        if (failureHint) failureHint.remove();
      }
    } else if (row && row.classList.contains("located-station-row")) {
      var coordsCell = row.querySelector(".station-coords");
      if (coordsCell && currentPin) {
        coordsCell.textContent =
          currentPin.latitude.toFixed(5) + ", " + currentPin.longitude.toFixed(5);
      }
      var sourceCell = row.querySelector(".station-source");
      if (sourceCell) sourceCell.textContent = "manual";
      if (trigger && currentPin) {
        trigger.dataset.latitude = String(currentPin.latitude);
        trigger.dataset.longitude = String(currentPin.longitude);
      }
    }

    window.dispatchEvent(
      new CustomEvent("station-located", { detail: payload })
    );
  }

  function savePin() {
    if (!currentContext || !currentPin) return;
    var stationRaw = currentContext.stationRaw || "";
    if (!stationRaw) {
      setStatus("Missing station name.");
      return;
    }
    var originalLabel = saveButton ? saveButton.textContent : "Save location";
    if (saveButton) {
      saveButton.disabled = true;
      saveButton.textContent = "Saving…";
    }
    setStatus("");
    var body =
      "latitude=" + encodeURIComponent(String(currentPin.latitude)) +
      "&longitude=" + encodeURIComponent(String(currentPin.longitude)) +
      "&ajax=1";
    fetch("/stations/" + encodeURIComponent(stationRaw) + "/location", {
      method: "POST",
      headers: { "Content-Type": "application/x-www-form-urlencoded" },
      body: body
    })
      .then(function (response) {
        return response.json().then(function (payload) {
          return { ok: response.ok, payload: payload };
        });
      })
      .then(function (result) {
        var payload = result.payload || {};
        if (!result.ok || !payload.ok) {
          setStatus(payload.error || payload.message || "Save failed.");
          return;
        }
        pendingCloseAccept = null;
        afterSaved(payload);
        dialog.close();
      })
      .catch(function (error) {
        setStatus(error.message);
      })
      .then(function () {
        if (saveButton) {
          saveButton.textContent = originalLabel;
          saveButton.disabled = !currentPin;
        }
      });
  }

  triggers.forEach(function (trigger) {
    trigger.addEventListener("click", function () {
      openMapper({
        trigger: trigger,
        stationRaw: trigger.dataset.stationRaw || "",
        name: trigger.dataset.name || trigger.textContent,
        zip: trigger.dataset.zip || "",
        row: trigger.closest("tr"),
        mode: trigger.dataset.latitude && trigger.dataset.longitude ? "adjust" : "place"
      });
    });
  });

  if (closeButton) {
    closeButton.addEventListener("click", function () {
      dialog.close();
    });
  }
  if (saveButton) {
    saveButton.addEventListener("click", savePin);
  }
  dialog.addEventListener("click", function (event) {
    if (event.target === dialog) dialog.close();
  });
  dialog.addEventListener("close", function () {
    if (notice) notice.textContent = "";
    var accept = pendingCloseAccept;
    pendingCloseAccept = null;
    currentContext = null;
    if (accept) accept();
  });

  window.openManualPinDialog = function (options) {
    openMapper(options || {});
  };
})();
