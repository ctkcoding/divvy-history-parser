/* Offline station/alias focus map for the Aliases tab.
   Reuses the vendored MapLibre GL JS and PMTiles assets served locally by Flask.
   No external map or geocoder requests are made. */
(function () {
  "use strict";

  var triggers = document.querySelectorAll(".alias-map-trigger");
  if (!triggers.length) return;

  var dialog = document.getElementById("alias-map-dialog");
  var notice = document.getElementById("alias-map-notice");
  var simpleMode = notice && notice.dataset.simpleMode === "1";

  if (!dialog) {
    triggers.forEach(function (trigger) {
      trigger.addEventListener("click", function () {
        if (!notice) return;
        if (simpleMode) {
          notice.textContent =
            "This build doesn't include the bundled map tiles, so station maps are unavailable.";
        } else {
          notice.innerHTML =
            "Enable the map backend on the <a href=\"/map\">Map tab</a> to view station maps.";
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

  var titleEl = document.getElementById("alias-map-title");
  var captionEl = document.getElementById("alias-map-caption");
  var statusEl = document.getElementById("alias-map-status");
  var closeButton = document.getElementById("alias-map-close");
  var canvas = document.getElementById("alias-map-canvas");
  // Zoom clamp follows the served PMTiles archive (data-min-zoom/max-zoom).
  var minZoom = parseInt(canvas.dataset.minZoom, 10);
  var maxZoom = parseInt(canvas.dataset.maxZoom, 10);
  if (!(minZoom >= 0 && maxZoom >= minZoom)) {
    minZoom = 10;
    maxZoom = 15;
  }

  var protocol = new pmtiles.Protocol();
  maplibregl.addProtocol("pmtiles", protocol.tile);

  var currentMap = null;
  var clickHandlersRegistered = false;
  var stylePromise = fetch("/static/vendor/map/style.json")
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
      return style;
    });

  function setStatus(text) {
    if (statusEl) statusEl.textContent = text;
  }

  function setStatusHtml(html) {
    if (statusEl) statusEl.innerHTML = html;
  }

  function escape(value) {
    return String(value == null ? "" : value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function located(item) {
    return item && item.latitude !== null && item.longitude !== null;
  }

  function point(latitude, longitude, properties) {
    return {
      type: "Feature",
      geometry: { type: "Point", coordinates: [longitude, latitude] },
      properties: properties
    };
  }

  function stationFeatures(focus) {
    var features = [];
    (focus.stations || []).forEach(function (member) {
      if (!located(member)) return;
      features.push(
        point(member.latitude, member.longitude, {
          kind: focus.kind === "alias" ? "alias_member" : "station",
          name: member.station_raw,
          alias: focus.kind === "alias" ? focus.name : "",
          source: member.source || ""
        })
      );
    });
    if (focus.centroid && located(focus.centroid)) {
      features.push(
        point(focus.centroid.latitude, focus.centroid.longitude, {
          kind: "alias_centroid",
          name: focus.name,
          alias: focus.name,
          source: "centroid"
        })
      );
    }
    return { type: "FeatureCollection", features: features };
  }

  function boundsOf(focus) {
    if (focus.frame_bounds && focus.frame_bounds.length === 2) {
      return focus.frame_bounds;
    }
    var coordinates = [];
    (focus.stations || []).forEach(function (member) {
      if (located(member)) coordinates.push([member.longitude, member.latitude]);
    });
    if (focus.centroid && located(focus.centroid)) {
      coordinates.push([focus.centroid.longitude, focus.centroid.latitude]);
    }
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

  function stationPopup(properties) {
    var rows = [];
    if (properties.kind === "alias_centroid") {
      rows.push("<strong>" + escape(properties.name) + "</strong> (alias centroid)");
    } else if (properties.kind === "alias_member") {
      rows.push(
        "<strong>" + escape(properties.name) + "</strong> in alias " + escape(properties.alias)
      );
    } else {
      rows.push("<strong>" + escape(properties.name) + "</strong>");
    }
    if (properties.source) rows.push("Coordinates: " + escape(properties.source));
    return rows.join("<br>");
  }

  function layerDefinitions() {
    return [
      {
        id: "focus-alias-member-points",
        type: "circle",
        source: "focus-stations",
        filter: ["==", ["get", "kind"], "alias_member"],
        paint: {
          "circle-radius": 5,
          "circle-color": "#eef1f5",
          "circle-stroke-width": 1,
          "circle-stroke-color": "#2f5d9a"
        }
      },
      {
        id: "focus-alias-centroid-point",
        type: "circle",
        source: "focus-stations",
        filter: ["==", ["get", "kind"], "alias_centroid"],
        paint: {
          "circle-radius": 8,
          "circle-color": "#ffffff",
          "circle-stroke-width": 2,
          "circle-stroke-color": "#147d3c"
        }
      },
      {
        id: "focus-station-point",
        type: "circle",
        source: "focus-stations",
        filter: ["==", ["get", "kind"], "station"],
        paint: {
          "circle-radius": 7,
          "circle-color": "#eef1f5",
          "circle-stroke-width": 2,
          "circle-stroke-color": "#6b7280"
        }
      }
    ];
  }

  function registerClickHandlers(map) {
    if (clickHandlersRegistered) return;
    clickHandlersRegistered = true;
    var popup = new maplibregl.Popup({ closeButton: true, maxWidth: 360 });
    function clickHandler(layerId) {
      map.on("click", layerId, function (event) {
        var properties = event.features[0].properties;
        popup
          .setLngLat(event.lngLat)
          .setHTML(stationPopup(properties))
          .addTo(map);
      });
      map.on("mouseenter", layerId, function () {
        map.getCanvas().style.cursor = "pointer";
      });
      map.on("mouseleave", layerId, function () {
        map.getCanvas().style.cursor = "";
      });
    }
    clickHandler("focus-alias-member-points");
    clickHandler("focus-alias-centroid-point");
    clickHandler("focus-station-point");
  }

  function drawFocus(map, focus) {
    var collections = {
      "focus-stations": stationFeatures(focus)
    };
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

    registerClickHandlers(map);

    titleEl.textContent = focus.title;
    captionEl.textContent = focus.caption || "";

    var locatedCount = (focus.stations || []).filter(located).length;
    var unlocatedCount = (focus.unlocated || []).length;
    if (focus.located) {
      var parts = [locatedCount + " located station(s) shown"];
      if (focus.spread_miles !== null) {
        parts.push("Farthest from centroid: " + focus.spread_miles.toFixed(2) + " mi");
      }
      setStatus(parts.join(" · "));
      if (unlocatedCount) {
        var names = (focus.unlocated || []).map(function (member) {
          return escape(member.station_raw);
        }).join(", ");
        setStatusHtml(
          parts.join(" · ") +
            "<br>Unlocated: " +
            names +
            " — open the <a href=\"/map\">Map tab</a> to geocode or set overrides."
        );
      }
    } else {
      setStatusHtml(
        "No coordinates yet. Open the <a href=\"/map\">Map tab</a> to geocode this location or set a manual override."
      );
    }

    var bounds = boundsOf(focus);
    if (bounds) {
      map.fitBounds(bounds, { padding: 40, maxZoom: Math.min(15, maxZoom) });
    }
    map.resize();
  }

  function ensureMap() {
    return stylePromise.then(function (style) {
      if (currentMap) return currentMap;
      currentMap = new maplibregl.Map({
        container: "alias-map-canvas",
        style: style,
        center: [-87.63, 41.88],
        zoom: 11,
        minZoom: minZoom,
        maxZoom: maxZoom,
        attributionControl: true
      });
      currentMap.addControl(new maplibregl.NavigationControl(), "top-right");
      return new Promise(function (resolve) {
        currentMap.on("load", function () {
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

  function focusUrl(trigger) {
    if (trigger.dataset.aliasId) {
      return "/aliases/map.json?alias_id=" + encodeURIComponent(trigger.dataset.aliasId);
    }
    return "/aliases/map.json?station_raw=" + encodeURIComponent(trigger.dataset.stationRaw || "");
  }

  function openFocus(trigger) {
    if (notice) notice.textContent = "";
    titleEl.textContent = trigger.dataset.name || trigger.textContent;
    captionEl.textContent = "Loading map context…";
    setStatus("");
    dialog.showModal();

    ensureMap()
      .then(function (map) {
        map.resize();
        fetch(focusUrl(trigger))
          .then(function (response) {
            return response.json().then(function (payload) {
              return { ok: response.ok, payload: payload };
            });
          })
          .then(function (result) {
            if (!result.ok) {
              throw new Error(result.payload.error || "Map data request failed.");
            }
            drawFocus(map, result.payload.focus);
          })
          .catch(function (error) {
            captionEl.textContent = "";
            setStatus(error.message);
          });
      })
      .catch(function (error) {
        captionEl.textContent = "";
        setStatus(error.message);
      });
  }

  triggers.forEach(function (trigger) {
    trigger.addEventListener("click", function () {
      openFocus(trigger);
    });
  });

  if (closeButton) {
    closeButton.addEventListener("click", function () {
      dialog.close();
    });
  }
  dialog.addEventListener("click", function (event) {
    if (event.target === dialog) dialog.close();
  });
  dialog.addEventListener("close", function () {
    if (notice) notice.textContent = "";
  });
})();
