/* Offline Chicago map for Divvy routes.
   MapLibre GL JS and the Protomaps PMTiles reader are vendored locally; the style
   loads from /static/vendor/map/style.json and tiles come from the Flask route
   /map/tiles.pmtiles. No external map or geocoder requests are made. */
(function () {
  "use strict";

  var unlocatedTable = document.getElementById("unlocated-table");
  var unlocatedStatus = document.getElementById("unlocated-status");

  function setUnlocatedStatus(text) {
    if (unlocatedStatus) unlocatedStatus.textContent = text;
  }

  function removeUnlocatedRow(form) {
    var row = form.closest("tr");
    if (row) row.remove();
    if (!unlocatedTable) return;
    var remainingRows = Array.prototype.filter.call(
      unlocatedTable.querySelectorAll("tr"),
      function (candidate) { return candidate.querySelector("td"); }
    );
    if (!remainingRows.length) {
      var hint = document.createElement("p");
      hint.className = "hint";
      hint.textContent = "All raw locations currently have coordinates.";
      unlocatedTable.parentNode.replaceChild(hint, unlocatedTable);
    }
  }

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
      setUnlocatedStatus("Looking up " + stationName + "…");

      fetch(form.action, {
        method: "POST",
        headers: { "Content-Type": "application/x-www-form-urlencoded" },
        body: "ajax=1"
      })
        .then(function (response) {
          return response.json().then(function (payload) {
            return { ok: response.ok, payload: payload };
          });
        })
        .then(function (result) {
          var payload = result.payload || {};
          if (!result.ok) {
            setUnlocatedStatus(payload.error || "Lookup failed.");
            return;
          }
          if (payload.ok) {
            setUnlocatedStatus(payload.message || "Saved location.");
            removeUnlocatedRow(form);
            if (currentMap) loadData(currentMap);
            return;
          }
          var errorText =
            (payload.location && payload.location.geocode_error) ||
            payload.message ||
            "No coordinates found.";
          var errorCell = row ? row.children[2] : null;
          if (errorCell) errorCell.textContent = errorText;
          setUnlocatedStatus(payload.message || errorText);
        })
        .catch(function (error) {
          setUnlocatedStatus(error.message);
        })
        .then(function () {
          button.disabled = false;
          button.textContent = originalLabel;
        });
    });
  });

  var canvas = document.getElementById("map");
  if (!canvas) return;
  if (!window.maplibregl || !window.pmtiles) {
    setStatus("Map libraries did not load; enable the map backend and reload.");
    failLoading();
    return;
  }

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
    "ride-end-points",
    "ride-start-points",
    "route-lines-struck",
    "route-lines",
    "alias-member-points",
    "station-points",
    "alias-points"
  ];
  var statusEl = document.getElementById("map-status");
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
    loadingMaxTimer = setTimeout(failLoading, LOADING_MAX_MS);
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

  function setStatus(text) {
    if (statusEl) statusEl.textContent = text;
  }

  function applyOverlayVisibility(map) {
    overlayLayerIds.forEach(function (layerId) {
      if (map.getLayer(layerId)) {
        map.setLayoutProperty(
          layerId,
          "visibility",
          overlaysVisible ? "visible" : "none"
        );
      }
    });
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

  function routeFeatures(data) {
    var features = [];
    (data.routes || []).forEach(function (route) {
      var a = route.endpoint_a_location;
      var b = route.endpoint_b_location;
      if (!located(a) || !located(b)) return;
      features.push(
        line(a.latitude, a.longitude, b.latitude, b.longitude, {
          route_id: route.id,
          endpoint_a_name: route.endpoint_a_name,
          endpoint_b_name: route.endpoint_b_name,
          ride_count: route.ride_count,
          start_count: route.start_count === undefined ? null : route.start_count,
          end_count: route.end_count === undefined ? null : route.end_count,
          struck: route.struck ? 1 : 0,
          reason: route.reason || ""
        })
      );
    });
    return { type: "FeatureCollection", features: features };
  }

  function rideFeatures(data) {
    var features = [];
    (data.rides || []).forEach(function (ride) {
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
    var rides = rideFeatures(data);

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
        setStatus(error.message);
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
        if (event && event.error) setStatus("Map error: " + event.error.message);
      });
      // Log the new zoom level whenever a zoom change completes (scroll, pinch,
      // double-click, +/- buttons, or programmatic setZoom/fitBounds/flyTo).
      // Filter the browser console on "[zoom]" to watch it.
      currentMap.on("zoomend", function () {
        console.log("[zoom] " + currentMap.getZoom());
      });
    })
    .catch(function (error) {
      setStatus(error.message);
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

})();
