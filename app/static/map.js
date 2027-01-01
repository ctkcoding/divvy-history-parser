/* Offline Chicago map for Divvy routes.
   MapLibre GL JS and the Protomaps PMTiles reader are vendored locally; the style
   loads from /static/vendor/map/style.json and tiles come from the Flask route
   /map/tiles.pmtiles. No external map or geocoder requests are made. */
(function () {
  "use strict";

  var canvas = document.getElementById("map");
  if (!canvas) return;
  var simpleMode = canvas.dataset.simpleMode === "1";
  var statusEl = document.getElementById("map-status");
  var toastEl = document.getElementById("map-toast");
  var toastTextEl = document.getElementById("map-toast-text");
  var toastCloseEl = document.getElementById("map-toast-close");

  function showToast(message) {
    if (!toastEl || !message) return;
    if (toastTextEl) toastTextEl.textContent = message;
    toastEl.hidden = false;
  }

  function hideToast() {
    if (toastEl) toastEl.hidden = true;
  }

  function setStatus(text) {
    if (statusEl) statusEl.textContent = text;
  }

  function reportError(message) {
    setStatus(message);
    showToast(message);
  }

  if (toastCloseEl) toastCloseEl.addEventListener("click", hideToast);

  if (!window.maplibregl || !window.pmtiles) {
    reportError(
      simpleMode
        ? "Map libraries did not load; reload the app."
        : "Map libraries did not load; enable the map backend and reload."
    );
    failLoading();
    return;
  }

  // stations.js (Explore's Stations to map view) resolves station names and
  // announces each success here; refresh the drawn ride data when a map
  // exists so newly located stations appear without a page reload.
  window.addEventListener("station-located", function () {
    if (currentMap) loadData(currentMap);
  });

  var routeMode = canvas.dataset.routeMode || "alias";
  var endpointKey = canvas.dataset.endpointKey || "";
  var endpoint = canvas.dataset.endpoint || "";
  // Zoom clamp follows the served PMTiles archive (data attributes from the
  // server); the full app archives span z10-15, the simple app bundle z11-13.
  var minZoom = parseInt(canvas.dataset.minZoom, 10);
  var maxZoom = parseInt(canvas.dataset.maxZoom, 10);
  if (!(minZoom >= 0 && maxZoom >= minZoom)) {
    minZoom = 10;
    maxZoom = 15;
  }
  // Manual-test affordance: start with the bare basemap so tile-level issues
  // (e.g. the grey-area investigation) can be checked without overlay paint.
  var overlaysVisible = false;
  var overlayLayerIds = [
    "activity-heatmap",
    "ride-end-points",
    "ride-start-points",
    "route-lines-struck",
    "route-lines-weighted",
    "route-lines",
    "alias-member-points",
    "station-points",
    "alias-points"
  ];
  // Toolbar state (session-only, like the overlays toggle): whether active
  // route lines are weighted by ride frequency, and which ride-data view is
  // drawn — per-ride markers or an activity heatmap (arrivals, departures, or
  // both endpoints combined).
  var lineStyleByFrequency = false;
  var activityMode = "markers";
  var HEAT_FILTERS = {
    arrivals: ["==", ["get", "kind"], "ride_end"],
    departures: ["==", ["get", "kind"], "ride_start"],
    all: [
      "in",
      ["get", "kind"],
      ["literal", ["ride_start", "ride_end"]]
    ]
  };
  var HEAT_LABELS = {
    arrivals: "arrivals heatmap",
    departures: "departures heatmap",
    all: "all-activity heatmap"
  };
  var protocol = new pmtiles.Protocol();

  // --- map loading progress overlay ---
  // MapLibre boot, tile streaming, and ride-data loading each take a moment,
  // leaving the canvas blank. The server-rendered overlay shows an animated
  // bar, a live tile counter, and phase text so the wait reads as "working".
  // Tile totals are not knowable up front (MapLibre streams tiles in waves per
  // viewport), so the bar is an honest indeterminate indicator while the
  // counter reports concrete progress. The overlay fades out once the map
  // settles: no pending tile requests, ride data drawn, basemap source loaded,
  // and a brief quiet period. A max-duration timer is a safety net so the
  // overlay can never stay stuck over a broken map.
  var SETTLE_QUIET_MS = 600;
  var LOADING_MAX_MS = 30000;
  var loadingPhaseText = "Loading map…";
  var dataDrawn = false;
  var loadingDone = false;
  var tilePending = 0;
  var tileKeysLoaded = new Set();
  var settleTimer = null;
  var loadingMaxTimer = null;

  function loadingEls() {
    return {
      overlay: document.getElementById("map-loading"),
      bar: document.getElementById("map-loading-bar"),
      text: document.getElementById("map-loading-text")
    };
  }

  function updateLoadingText() {
    var els = loadingEls();
    if (!els.text) return;
    var count = tileKeysLoaded.size;
    els.text.textContent =
      loadingPhaseText + (count ? " · " + count + " tiles ready" : "");
  }

  function setLoadingPhase(text) {
    loadingPhaseText = text;
    updateLoadingText();
  }

  // Called synchronously when a tile request starts and when it settles. The
  // tile key is null for non-tile (TileJSON metadata) requests, which are
  // ignored; aborted tiles decrement the pending count without counting as
  // loaded, and MapLibre may re-request the same key later.
  function noteTileRequested(key) {
    if (key == null || loadingDone) return;
    tilePending += 1;
    if (settleTimer) {
      clearTimeout(settleTimer);
      settleTimer = null;
    }
    updateLoadingText();
  }

  function noteTileSettled(key, loaded) {
    if (key == null || loadingDone) return;
    tilePending = Math.max(0, tilePending - 1);
    if (loaded) tileKeysLoaded.add(key);
    updateLoadingText();
    armSettleCheck();
  }

  function armSettleCheck() {
    if (loadingDone) return;
    if (settleTimer) clearTimeout(settleTimer);
    settleTimer = setTimeout(checkSettle, SETTLE_QUIET_MS);
  }

  function checkSettle() {
    if (loadingDone) return;
    if (tilePending > 0) return;
    if (!dataDrawn) return;
    var map = currentMap;
    if (!map || typeof map.isSourceLoaded !== "function") return;
    if (!map.isSourceLoaded("protomaps")) return;
    completeLoading();
  }

  function completeLoading() {
    if (loadingDone) return;
    loadingDone = true;
    if (settleTimer) {
      clearTimeout(settleTimer);
      settleTimer = null;
    }
    if (loadingMaxTimer) {
      clearTimeout(loadingMaxTimer);
      loadingMaxTimer = null;
    }
    var els = loadingEls();
    if (!els.overlay) return;
    els.overlay.classList.add("map-loading-complete");
    if (els.text) els.text.textContent = "Map ready";
    setTimeout(function () {
      els.overlay.classList.add("map-loading-done");
      els.overlay.setAttribute("aria-hidden", "true");
      setTimeout(function () {
        els.overlay.style.display = "none";
      }, 450);
    }, 250);
  }

  // Hide the overlay without the "ready" flourish. Used on fatal errors and as
  // the max-duration safety net. Queries the DOM directly so it is safe to call
  // before the rest of this block has run (e.g. the libraries-missing return).
  function failLoading() {
    loadingDone = true;
    if (settleTimer) {
      clearTimeout(settleTimer);
      settleTimer = null;
    }
    var overlay = document.getElementById("map-loading");
    if (overlay) overlay.style.display = "none";
  }

  function startLoadingMaxTimer() {
    if (loadingMaxTimer) clearTimeout(loadingMaxTimer);
    loadingMaxTimer = setTimeout(function () {
      failLoading();
      reportError("Map is taking longer than expected to finish loading.");
    }, LOADING_MAX_MS);
  }

  startLoadingMaxTimer();

  // --- Tile-retrieval diagnostics (grey-area investigation; remove once the
  // root cause is confirmed). Wraps the protocol handler registered with
  // MapLibre so every tile request logs its z/x/y and what the PMTiles reader
  // actually returned:
  //   FOUND <n> bytes  -> the archive has the tile and data was delivered
  //   EMPTY/MISSING    -> the reader returned no data (MapLibre paints the
  //                       beige background here -- the grey case)
  //   ERROR <msg>      -> the fetch/parse rejected
  //   ABORTED          -> the request was cancelled (normal while panning)
  //   METADATA OK      -> non-tile TileJSON response
  // Watch these in the browser DevTools console (filter on "[tile]"), or
  // inspect window.__tileDiag and call window.__tileDiagSummary() at any time.
  var tileDiag = {
    found: 0,
    missing: 0,
    errors: 0,
    aborted: 0,
    metadata: 0,
    missingTiles: [],
    errorTiles: []
  };
  window.__tileDiag = tileDiag;
  var rawTile = protocol.tile;

  function tileDiagLabel(parameters) {
    var url = (parameters && parameters.url) || "";
    var m = /(\d+)\/(\d+)\/(\d+)\/?$/.exec(url);
    if (m) return m[1] + "/" + m[2] + "/" + m[3];
    return url + (parameters && parameters.type ? " [" + parameters.type + "]" : "");
  }

  // Stable z/x/y key for a tile request, or null for non-tile (metadata)
  // requests. Used to count distinct tiles for the loading overlay.
  function tileRequestKey(parameters) {
    var url = (parameters && parameters.url) || "";
    var m = /(\d+)\/(\d+)\/(\d+)\/?$/.exec(url);
    if (m) return m[1] + "/" + m[2] + "/" + m[3];
    return null;
  }

  function loggedTile(parameters, abortController) {
    var label = tileDiagLabel(parameters);
    var tileKey = tileRequestKey(parameters);
    noteTileRequested(tileKey);
    var out = rawTile.call(protocol, parameters, abortController);
    if (out && typeof out.then === "function") {
      out.then(function (result) {
        var data = result && result.data;
        var isBinary = data != null && data.byteLength != null;
        noteTileSettled(tileKey, isBinary && data.byteLength > 0);
        try {
          if (isBinary) {
            // Binary tile payload (Uint8Array/ArrayBuffer).
            if (data.byteLength > 0) {
              tileDiag.found += 1;
              console.log("[tile] " + label + " FOUND " + data.byteLength + " bytes");
            } else {
              tileDiag.missing += 1;
              tileDiag.missingTiles.push(label);
              console.warn("[tile] " + label + " EMPTY/MISSING");
            }
          } else if (data != null) {
            // Non-tile metadata response (TileJSON object).
            tileDiag.metadata += 1;
            console.log("[tile] " + label + " METADATA OK");
          } else {
            tileDiag.missing += 1;
            tileDiag.missingTiles.push(label);
            console.warn("[tile] " + label + " EMPTY/MISSING");
          }
        } catch (e) {
          // Diagnostics must never break the map.
        }
      }, function (err) {
        noteTileSettled(tileKey, false);
        try {
          var msg = err && err.message ? err.message : String(err);
          if (err && (err.name === "AbortError" || /abort/i.test(msg))) {
            tileDiag.aborted += 1;
            console.log("[tile] " + label + " ABORTED");
          } else {
            tileDiag.errors += 1;
            tileDiag.errorTiles.push(label);
            console.error("[tile] " + label + " ERROR " + msg);
          }
        } catch (e) {
          // ignore
        }
      });
    } else {
      noteTileSettled(tileKey, false);
    }
    return out;
  }

  window.__tileDiagSummary = function () {
    console.log(
      "[tileDiag] found=" + tileDiag.found +
      " missing=" + tileDiag.missing +
      " errors=" + tileDiag.errors +
      " aborted=" + tileDiag.aborted +
      " metadata=" + tileDiag.metadata
    );
    if (tileDiag.missingTiles.length) {
      console.log("[tileDiag] missing z/x/y: " + tileDiag.missingTiles.join(", "));
    }
    if (tileDiag.errorTiles.length) {
      console.log("[tileDiag] errored z/x/y: " + tileDiag.errorTiles.join(", "));
    }
  };

  maplibregl.addProtocol("pmtiles", loggedTile);
  // --- end tile diagnostics ---

  // Visibility combines the "Show ride data" gate with the two toolbar modes:
  // in markers mode the uniform and frequency-weighted route line layers swap
  // alongside the per-ride markers; a heat mode hides all lines and dots and
  // shows only the heatmap.
  function layerVisibility(layerId) {
    if (!overlaysVisible) return "none";
    if (activityMode !== "markers") {
      return layerId === "activity-heatmap" ? "visible" : "none";
    }
    if (layerId === "activity-heatmap") return "none";
    if (layerId === "route-lines") return lineStyleByFrequency ? "none" : "visible";
    if (layerId === "route-lines-weighted") return lineStyleByFrequency ? "visible" : "none";
    return "visible";
  }

  function applyOverlayVisibility(map) {
    overlayLayerIds.forEach(function (layerId) {
      if (map.getLayer(layerId)) {
        map.setLayoutProperty(layerId, "visibility", layerVisibility(layerId));
      }
    });
    if (map.getLayer("activity-heatmap") && activityMode !== "markers") {
      map.setFilter("activity-heatmap", HEAT_FILTERS[activityMode]);
    }
  }

  function point(latitude, longitude, properties) {
    return {
      type: "Feature",
      geometry: { type: "Point", coordinates: [longitude, latitude] },
      properties: properties
    };
  }

  function line(fromLatitude, fromLongitude, toLatitude, toLongitude, properties) {
    return {
      type: "Feature",
      geometry: {
        type: "LineString",
        coordinates: [
          [fromLongitude, fromLatitude],
          [toLongitude, toLatitude]
        ]
      },
      properties: properties
    };
  }

  function located(item) {
    return item && item.latitude !== null && item.longitude !== null;
  }

  function stationFeatures(data) {
    var features = [];
    (data.aliases || []).forEach(function (alias) {
      (alias.stations || []).forEach(function (member) {
        if (located(member)) {
          features.push(
            point(member.latitude, member.longitude, {
              kind: "alias_member",
              name: member.station_raw,
              alias: alias.name,
              source: member.source || "",
              ride_count: 0
            })
          );
        }
      });
      if (located(alias)) {
        features.push(
          point(alias.latitude, alias.longitude, {
            kind: "alias",
            name: alias.name,
            alias: alias.name,
            source: "centroid",
            ride_count: 0
          })
        );
      }
    });
    (data.stations || []).forEach(function (station) {
      if (located(station)) {
        features.push(
          point(station.latitude, station.longitude, {
            kind: "station",
            name: station.station_raw,
            alias: "",
            source: station.source || "",
            ride_count: station.ride_count || 0
          })
        );
      }
    });
    return { type: "FeatureCollection", features: features };
  }

  // Canonical unordered endpoint-pair key matching the server's
  // canonical_endpoint_pair ordering (aliases numerically first, stations
  // casefold-alphabetically), used to relate rides to the drawn routes.
  function endpointKeyRank(key) {
    if (key.indexOf("alias:") === 0) {
      return { kind: 0, value: parseInt(key.slice(6), 10) || 0 };
    }
    return { kind: 1, value: key.slice(8).toLowerCase() };
  }

  function pairKey(keyA, keyB) {
    var rankA = endpointKeyRank(keyA);
    var rankB = endpointKeyRank(keyB);
    var aFirst;
    if (rankA.kind !== rankB.kind) {
      aFirst = rankA.kind < rankB.kind;
    } else if (rankA.kind === 0) {
      aFirst = rankA.value <= rankB.value;
    } else {
      aFirst = rankA.value <= rankB.value;
    }
    return aFirst ? keyA + "|" + keyB : keyB + "|" + keyA;
  }

  function allowedRoutePairs(data) {
    var pairs = {};
    (data.routes || []).forEach(function (route) {
      if (!route.endpoint_a_key || !route.endpoint_b_key) return;
      pairs[pairKey(route.endpoint_a_key, route.endpoint_b_key)] = true;
    });
    return pairs;
  }

  function ridePairKey(ride) {
    if (routeMode === "station") {
      return pairKey(
        "station:" + ride.start_station_raw,
        "station:" + ride.end_station_raw
      );
    }
    if (ride.route_key && ride.route_key.length === 2) {
      return pairKey(ride.route_key[0], ride.route_key[1]);
    }
    return "";
  }

  // Rides whose canonical pair is not among the drawn routes are dropped so
  // both the per-ride markers and the activity heatmaps follow endpoint
  // filters (route lines already do). With no endpoint filter every located
  // ride belongs to a drawn route, so nothing is dropped.
  function ridesForDrawnRoutes(data) {
    var allowed = allowedRoutePairs(data);
    return (data.rides || []).filter(function (ride) {
      var key = ridePairKey(ride);
      return key && allowed[key];
    });
  }

  function routeFeatures(data) {
    var features = [];
    var routes = (data.routes || []).filter(function (route) {
      return located(route.endpoint_a_location) && located(route.endpoint_b_location);
    });
    // Log-normalized frequency weight (0 = least-ridden drawn route, 1 = most)
    // because route counts are power-law skewed; linear scaling would flatten
    // everything but the top routes. All-equal counts get a uniform midpoint.
    var minCount = null;
    var maxCount = null;
    routes.forEach(function (route) {
      var count = route.ride_count || 0;
      if (minCount === null || count < minCount) minCount = count;
      if (maxCount === null || count > maxCount) maxCount = count;
    });
    var logMin = minCount === null ? 0 : Math.log(minCount + 1);
    var logMax = maxCount === null ? 0 : Math.log(maxCount + 1);
    routes.forEach(function (route) {
      var a = route.endpoint_a_location;
      var b = route.endpoint_b_location;
      var count = route.ride_count || 0;
      var weight = 0.5;
      if (logMax > logMin) {
        weight = (Math.log(count + 1) - logMin) / (logMax - logMin);
      }
      features.push(
        line(a.latitude, a.longitude, b.latitude, b.longitude, {
          route_id: route.id,
          endpoint_a_key: route.endpoint_a_key || "",
          endpoint_b_key: route.endpoint_b_key || "",
          endpoint_a_name: route.endpoint_a_name,
          endpoint_b_name: route.endpoint_b_name,
          ride_count: route.ride_count,
          start_count: route.start_count === undefined ? null : route.start_count,
          end_count: route.end_count === undefined ? null : route.end_count,
          struck: route.struck ? 1 : 0,
          reason: route.reason || "",
          freq_weight: weight
        })
      );
    });
    return { type: "FeatureCollection", features: features };
  }

  function rideFeatures(rides) {
    var features = [];
    (rides || []).forEach(function (ride) {
      if (ride.start_located) {
        features.push(
          point(ride.start_latitude, ride.start_longitude, {
            kind: "ride_start",
            ride_id: ride.id,
            station_raw: ride.start_station_raw,
            date_raw: ride.date_raw,
            start_time_raw: ride.start_time_raw,
            struck: ride.struck ? 1 : 0
          })
        );
      }
      if (ride.end_located) {
        features.push(
          point(ride.end_latitude, ride.end_longitude, {
            kind: "ride_end",
            ride_id: ride.id,
            station_raw: ride.end_station_raw,
            date_raw: ride.date_raw,
            start_time_raw: ride.start_time_raw,
            struck: ride.struck ? 1 : 0
          })
        );
      }
    });
    return { type: "FeatureCollection", features: features };
  }

  function boundsOf(data) {
    var coordinates = [];
    (data.routes || []).forEach(function (route) {
      var a = route.endpoint_a_location;
      var b = route.endpoint_b_location;
      if (located(a)) coordinates.push([a.longitude, a.latitude]);
      if (located(b)) coordinates.push([b.longitude, b.latitude]);
    });
    (data.rides || []).forEach(function (ride) {
      if (ride.start_located) coordinates.push([ride.start_longitude, ride.start_latitude]);
      if (ride.end_located) coordinates.push([ride.end_longitude, ride.end_latitude]);
    });
    (data.aliases || []).forEach(function (alias) {
      if (located(alias)) coordinates.push([alias.longitude, alias.latitude]);
    });
    (data.stations || []).forEach(function (station) {
      if (located(station)) coordinates.push([station.longitude, station.latitude]);
    });
    if (!coordinates.length) return null;
    var minLongitude = coordinates[0][0];
    var minLatitude = coordinates[0][1];
    var maxLongitude = minLongitude;
    var maxLatitude = minLatitude;
    coordinates.forEach(function (pair) {
      minLongitude = Math.min(minLongitude, pair[0]);
      minLatitude = Math.min(minLatitude, pair[1]);
      maxLongitude = Math.max(maxLongitude, pair[0]);
      maxLatitude = Math.max(maxLatitude, pair[1]);
    });
    return [
      [minLongitude, minLatitude],
      [maxLongitude, maxLatitude]
    ];
  }

  function routePopup(properties) {
    var rows = [];
    rows.push("<strong>" + escape(properties.endpoint_a_name) + " ↔ " + escape(properties.endpoint_b_name) + "</strong>");
    rows.push("Combined frequency: " + properties.ride_count + " rides");
    if (properties.start_count !== null) rows.push("Starts at endpoint: " + properties.start_count);
    if (properties.end_count !== null) rows.push("Ends at endpoint: " + properties.end_count);
    if (properties.struck) rows.push("<span class=\"badge warn\">Struck</span> " + escape(properties.reason || ""));
    return rows.join("<br>");
  }

  function stationPopup(properties) {
    var rows = [];
    if (properties.kind === "alias") {
      rows.push("<strong>" + escape(properties.name) + "</strong> (alias centroid)");
    } else if (properties.kind === "alias_member") {
      rows.push("<strong>" + escape(properties.name) + "</strong> in alias " + escape(properties.alias));
    } else {
      rows.push("<strong>" + escape(properties.name) + "</strong>");
      if (properties.ride_count) rows.push("Rides touching this station: " + properties.ride_count);
    }
    if (properties.source) rows.push("Coordinates: " + escape(properties.source));
    return rows.join("<br>");
  }

  function ridePopup(properties) {
    return (
      "<strong>" +
      escape(properties.station_raw) +
      "</strong> (" +
      (properties.kind === "ride_start" ? "start" : "end") +
      ")<br>" +
      escape(properties.date_raw || "") +
      " " +
      escape(properties.start_time_raw || "")
    );
  }

  function escape(value) {
    return String(value == null ? "" : value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function layerDefinitions() {
    return [
      {
        // Activity heatmap over the same ride endpoint source: arrivals use
        // ride_end points, departures ride_start points, "all" both. The layer
        // starts hidden; the toolbar mode select and applyOverlayVisibility
        // control its visibility and filter.
        id: "activity-heatmap",
        type: "heatmap",
        source: "rides",
        paint: {
          "heatmap-weight": 1,
          "heatmap-intensity": 1,
          "heatmap-radius": ["interpolate", ["linear"], ["zoom"], 10, 16, 12, 20, 15, 26],
          "heatmap-opacity": 0.85,
          "heatmap-color": [
            "interpolate",
            ["linear"],
            ["heatmap-density"],
            0, "rgba(59, 111, 181, 0)",
            0.3, "#3b6fb5",
            0.6, "#e8a33d",
            1, "#c0392b"
          ]
        }
      },
      {
        id: "ride-end-points",
        type: "circle",
        source: "rides",
        filter: ["==", ["get", "kind"], "ride_end"],
        paint: {
          "circle-radius": 3,
          "circle-color": "#c0392b",
          "circle-opacity": 0.55,
          "circle-stroke-width": 1,
          "circle-stroke-color": "#ffffff"
        }
      },
      {
        id: "ride-start-points",
        type: "circle",
        source: "rides",
        filter: ["==", ["get", "kind"], "ride_start"],
        paint: {
          "circle-radius": 3,
          "circle-color": "#147d3c",
          "circle-opacity": 0.55,
          "circle-stroke-width": 1,
          "circle-stroke-color": "#ffffff"
        }
      },
      {
        id: "route-lines-struck",
        type: "line",
        source: "routes",
        filter: ["==", ["get", "struck"], 1],
        paint: {
          "line-color": "#8f8f8f",
          "line-width": ["interpolate", ["linear"], ["zoom"], 10, 1.5, 12, 3],
          "line-opacity": ["interpolate", ["linear"], ["zoom"], 10, 0.35, 12, 0.7],
          "line-dasharray": [4, 2]
        }
      },
      {
        id: "route-lines",
        type: "line",
        source: "routes",
        filter: ["==", ["get", "struck"], 0],
        paint: {
          "line-color": "#2f5d9a",
          "line-width": ["interpolate", ["linear"], ["zoom"], 10, 1, 12, 2],
          "line-opacity": ["interpolate", ["linear"], ["zoom"], 10, 0.25, 12, 0.65]
        }
      },
      {
        // Frequency-weighted active-route lines (toolbar toggle). Width and
        // opacity scale with the log-normalized freq_weight property; the
        // zoom stops keep the same zoom scaling as the uniform layer.
        id: "route-lines-weighted",
        type: "line",
        source: "routes",
        filter: ["==", ["get", "struck"], 0],
        paint: {
          "line-color": "#2f5d9a",
          "line-width": [
            "interpolate", ["linear"], ["zoom"],
            10, ["interpolate", ["linear"], ["get", "freq_weight"], 0, 0.4, 1, 1.8],
            12, ["interpolate", ["linear"], ["get", "freq_weight"], 0, 0.8, 1, 3.6],
            15, ["interpolate", ["linear"], ["get", "freq_weight"], 0, 1.2, 1, 7]
          ],
          "line-opacity": [
            "interpolate", ["linear"], ["zoom"],
            10, ["interpolate", ["linear"], ["get", "freq_weight"], 0, 0.12, 1, 0.45],
            12, ["interpolate", ["linear"], ["get", "freq_weight"], 0, 0.25, 1, 0.85]
          ]
        }
      },
      {
        id: "alias-member-points",
        type: "circle",
        source: "stations",
        filter: ["==", ["get", "kind"], "alias_member"],
        paint: {
          "circle-radius": 4,
          "circle-color": "#eef1f5",
          "circle-stroke-width": 1,
          "circle-stroke-color": "#2f5d9a"
        }
      },
      {
        id: "station-points",
        type: "circle",
        source: "stations",
        filter: ["==", ["get", "kind"], "station"],
        paint: {
          "circle-radius": 5,
          "circle-color": "#eef1f5",
          "circle-stroke-width": 1,
          "circle-stroke-color": "#6b7280"
        }
      },
      {
        id: "alias-points",
        type: "circle",
        source: "stations",
        filter: ["==", ["get", "kind"], "alias"],
        paint: {
          "circle-radius": 8,
          "circle-color": "#ffffff",
          "circle-stroke-width": 2,
          "circle-stroke-color": "#147d3c"
        }
      }
    ];
  }

  function drawData(map, data) {
    var stations = stationFeatures(data);
    var routes = routeFeatures(data);
    var rides = rideFeatures(ridesForDrawnRoutes(data));

    var collections = { stations: stations, routes: routes, rides: rides };
    Object.keys(collections).forEach(function (sourceId) {
      var existing = map.getSource(sourceId);
      if (existing) {
        existing.setData(collections[sourceId]);
      } else {
        map.addSource(sourceId, { type: "geojson", data: collections[sourceId] });
      }
    });

    layerDefinitions().forEach(function (layer) {
      if (!map.getLayer(layer.id)) map.addLayer(layer);
    });
    applyOverlayVisibility(map);

    var popup = new maplibregl.Popup({ closeButton: true, maxWidth: 360 });
    function clickHandler(layerId, renderer) {
      if (map._divvyClickHandlers && map._divvyClickHandlers[layerId]) return;
      map._divvyClickHandlers = map._divvyClickHandlers || {};
      map._divvyClickHandlers[layerId] = true;
      map.on("click", layerId, function (event) {
        var properties = event.features[0].properties;
        popup
          .setLngLat(event.lngLat)
          .setHTML(renderer(properties))
          .addTo(map);
      });
      map.on("mouseenter", layerId, function () {
        map.getCanvas().style.cursor = "pointer";
      });
      map.on("mouseleave", layerId, function () {
        map.getCanvas().style.cursor = "";
      });
    }
    clickHandler("route-lines", routePopup);
    clickHandler("route-lines-weighted", routePopup);
    clickHandler("route-lines-struck", routePopup);
    clickHandler("alias-points", stationPopup);
    clickHandler("alias-member-points", stationPopup);
    clickHandler("station-points", stationPopup);
    clickHandler("ride-start-points", ridePopup);
    clickHandler("ride-end-points", ridePopup);

    var bounds = boundsOf(data);
    if (bounds) {
      map.fitBounds(bounds, { padding: 40, maxZoom: Math.min(14, maxZoom) });
    }
    var locatedRoutes = routes.features.length;
    var locatedRides = rides.features.length;
    setStatus(
      locatedRoutes +
        " located " +
        (routeMode === "station" ? "station routes" : "alias routes") +
        ", " +
        locatedRides +
        " ride endpoints, " +
        stations.features.length +
        " station markers." +
        (overlaysVisible && activityMode !== "markers"
          ? " Showing " + HEAT_LABELS[activityMode] + "."
          : "") +
        (overlaysVisible
          ? ""
          : ' Overlays are hidden; press "Show ride data" to draw them.')
    );
    dataDrawn = true;
    setLoadingPhase("Drawing routes…");
    armSettleCheck();
  }

  function loadData(map) {
    setLoadingPhase("Loading ride data…");
    var url = "/map/data.json";
    var query = ["route_mode=" + encodeURIComponent(routeMode)];
    if (endpointKey) query.push("endpoint_key=" + encodeURIComponent(endpointKey));
    if (endpoint) query.push("endpoint=" + encodeURIComponent(endpoint));
    if (query.length) url += "?" + query.join("&");
    fetch(url)
      .then(function (response) {
        if (!response.ok) throw new Error("Map data request failed (" + response.status + ").");
        return response.json();
      })
      .then(function (data) {
        drawData(map, data);
      })
      .catch(function (error) {
        reportError(error.message);
        failLoading();
      });
  }

  var currentMap = null;
  fetch("/static/vendor/map/style.json")
    .then(function (response) {
      if (!response.ok) throw new Error("Local map style failed to load.");
      return response.json();
    })
    .then(function (style) {
      style.sources.protomaps.url =
        "pmtiles://" + window.location.origin + "/map/tiles.pmtiles";
      // MapLibre requires absolute resource URLs when a style object is passed
      // directly (it cannot resolve them against a style document URL), so the
      // relative sprite path from style.json must become absolute here.
      if (style.sprite && style.sprite.charAt(0) === "/") {
        style.sprite = window.location.origin + style.sprite;
      }
      currentMap = new maplibregl.Map({
        container: "map",
        style: style,
        center: [-87.63, 41.88],
        zoom: 11,
        minZoom: minZoom,
        maxZoom: maxZoom,
        attributionControl: true
      });
      currentMap.addControl(new maplibregl.NavigationControl(), "top-right");
      currentMap.on("load", function () {
        loadData(currentMap);
      });
      currentMap.on("error", function (event) {
        if (event && event.error) {
          reportError("Map error: " + event.error.message);
        }
      });
      // Log the new zoom level whenever a zoom change completes (scroll, pinch,
      // double-click, +/- buttons, or programmatic setZoom/fitBounds/flyTo).
      // Filter the browser console on "[zoom]" to watch it.
      currentMap.on("zoomend", function () {
        console.log("[zoom] " + currentMap.getZoom());
      });
    })
    .catch(function (error) {
      reportError(error.message);
      failLoading();
    });

  var mapCanvas = document.getElementById("map");
  var fullscreenButton = document.getElementById("map-fullscreen");
  var fallbackFullscreen = false;

  function resizeMap() {
    if (currentMap) currentMap.resize();
  }

  function updateFullscreenButton() {
    if (!fullscreenButton) return;
    var active = document.fullscreenElement === mapCanvas || fallbackFullscreen;
    fullscreenButton.textContent = active ? "Exit full screen" : "Full screen";
    fullscreenButton.setAttribute("aria-pressed", active ? "true" : "false");
  }

  function toggleFallbackFullscreen() {
    fallbackFullscreen = !fallbackFullscreen;
    mapCanvas.classList.toggle("map-fullscreen-overlay", fallbackFullscreen);
    document.body.classList.toggle("map-fullscreen-active", fallbackFullscreen);
    updateFullscreenButton();
    resizeMap();
  }

  if (fullscreenButton && mapCanvas) {
    fullscreenButton.addEventListener("click", function () {
      if (document.fullscreenElement === mapCanvas) {
        document.exitFullscreen();
        return;
      }
      if (fallbackFullscreen) {
        toggleFallbackFullscreen();
        return;
      }
      if (mapCanvas.requestFullscreen) {
        mapCanvas.requestFullscreen().catch(function () {
          toggleFallbackFullscreen();
        });
      } else {
        toggleFallbackFullscreen();
      }
    });
    document.addEventListener("fullscreenchange", function () {
      updateFullscreenButton();
      resizeMap();
    });
  }

  var overlaysButton = document.getElementById("map-overlays-toggle");

  function updateOverlaysButton() {
    if (!overlaysButton) return;
    overlaysButton.textContent = overlaysVisible
      ? "Hide ride data"
      : "Show ride data";
    overlaysButton.setAttribute("aria-pressed", overlaysVisible ? "true" : "false");
  }

  if (overlaysButton) {
    overlaysButton.addEventListener("click", function () {
      overlaysVisible = !overlaysVisible;
      updateOverlaysButton();
      if (currentMap) applyOverlayVisibility(currentMap);
    });
    updateOverlaysButton();
  }

  var lineStyleButton = document.getElementById("map-line-style-toggle");

  function updateLineStyleButton() {
    if (!lineStyleButton) return;
    lineStyleButton.disabled = activityMode !== "markers";
    lineStyleButton.setAttribute(
      "aria-pressed",
      lineStyleByFrequency ? "true" : "false"
    );
  }

  if (lineStyleButton) {
    lineStyleButton.addEventListener("click", function () {
      lineStyleByFrequency = !lineStyleByFrequency;
      updateLineStyleButton();
      if (currentMap) applyOverlayVisibility(currentMap);
    });
    updateLineStyleButton();
  }

  var activitySelect = document.getElementById("map-activity-mode");

  if (activitySelect) {
    activitySelect.value = activityMode;
    activitySelect.addEventListener("change", function () {
      var value = activitySelect.value;
      if (!HEAT_FILTERS[value] && value !== "markers") return;
      activityMode = value;
      updateLineStyleButton();
      if (currentMap) applyOverlayVisibility(currentMap);
    });
  }

})();
