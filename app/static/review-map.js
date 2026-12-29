/* Offline route focus map for the Review tab.
   Reuses the vendored MapLibre GL JS and PMTiles assets served locally by Flask.
   No external map or geocoder requests are made. */
(function () {
  "use strict";

  var triggers = document.querySelectorAll(".review-map-trigger");
  if (!triggers.length) return;

  var dialog = document.getElementById("review-map-dialog");
  var notice = document.getElementById("review-map-notice");

  if (!dialog) {
    triggers.forEach(function (trigger) {
      trigger.addEventListener("click", function () {
        if (notice) {
          notice.innerHTML =
            "Enable the map backend on the <a href=\"/map\">Map tab</a> to view route maps.";
        }
      });
    });
    return;
  }

  if (!window.maplibregl || !window.pmtiles) {
    triggers.forEach(function (trigger) {
      trigger.addEventListener("click", function () {
        if (notice) {
          notice.textContent =
            "Map libraries did not load; enable the map backend and reload.";
        }
      });
    });
    return;
  }

  var titleEl = document.getElementById("review-map-title");
  var captionEl = document.getElementById("review-map-caption");
  var statusEl = document.getElementById("review-map-status");
  var closeButton = document.getElementById("review-map-close");
  var dialogCanvas = document.getElementById("review-map-canvas");
  // Zoom clamp follows the served PMTiles archive (data-min-zoom/max-zoom).
  var minZoom = parseInt(dialogCanvas.dataset.minZoom, 10);
  var maxZoom = parseInt(dialogCanvas.dataset.maxZoom, 10);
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

  function endpointFeatures(focus) {
    var features = [];
    (focus.endpoints || []).forEach(function (endpoint) {
      if (endpoint.kind === "alias") {
        (endpoint.stations || []).forEach(function (member) {
          if (!located(member)) return;
          features.push(
            point(member.latitude, member.longitude, {
              kind: "alias_member",
              name: member.station_raw,
              alias: endpoint.name,
              source: member.source || ""
            })
          );
        });
        if (located(endpoint)) {
          features.push(
            point(endpoint.latitude, endpoint.longitude, {
              kind: "alias_centroid",
              name: endpoint.name,
              alias: endpoint.name,
              source: "centroid"
            })
          );
        }
      } else if (located(endpoint)) {
        features.push(
          point(endpoint.latitude, endpoint.longitude, {
            kind: "station",
            name: endpoint.station_raw,
            alias: "",
            source: endpoint.source || ""
          })
        );
      }
    });
    return { type: "FeatureCollection", features: features };
  }

  function routeFeatures(focus) {
    if (!focus.route_line) {
      return { type: "FeatureCollection", features: [] };
    }
    return { type: "FeatureCollection", features: [focus.route_line] };
  }

  function boundsOf(focus) {
    if (focus.frame_bounds && focus.frame_bounds.length === 2) {
      return focus.frame_bounds;
    }
    var coordinates = [];
    (focus.endpoints || []).forEach(function (endpoint) {
      if (located(endpoint)) coordinates.push([endpoint.longitude, endpoint.latitude]);
      (endpoint.stations || []).forEach(function (member) {
        if (located(member)) coordinates.push([member.longitude, member.latitude]);
      });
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

  function endpointPopup(properties) {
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

  function routePopup(properties) {
    var rows = [];
    rows.push(
      "<strong>" +
        escape(properties.endpoint_a_name) +
        " ↔ " +
        escape(properties.endpoint_b_name) +
        "</strong>"
    );
    rows.push("All-time rides: " + properties.ride_count);
    if (properties.struck) {
      rows.push(
        "<span class=\"badge warn\">Struck</span> " + escape(properties.reason || "")
      );
    } else {
      rows.push("<span class=\"badge ok\">Active</span>");
    }
    return rows.join("<br>");
  }

  function layerDefinitions() {
    return [
      {
        id: "review-route-lines-struck",
        type: "line",
        source: "review-route",
        filter: ["==", ["get", "struck"], 1],
        paint: {
          "line-color": "#8f8f8f",
          "line-width": 3,
          "line-opacity": 0.7,
          "line-dasharray": [4, 2]
        }
      },
      {
        id: "review-route-lines",
        type: "line",
        source: "review-route",
        filter: ["==", ["get", "struck"], 0],
        paint: {
          "line-color": "#2f5d9a",
          "line-width": 2,
          "line-opacity": 0.75
        }
      },
      {
        id: "review-alias-member-points",
        type: "circle",
        source: "review-endpoints",
        filter: ["==", ["get", "kind"], "alias_member"],
        paint: {
          "circle-radius": 5,
          "circle-color": "#eef1f5",
          "circle-stroke-width": 1,
          "circle-stroke-color": "#2f5d9a"
        }
      },
      {
        id: "review-alias-centroid-points",
        type: "circle",
        source: "review-endpoints",
        filter: ["==", ["get", "kind"], "alias_centroid"],
        paint: {
          "circle-radius": 8,
          "circle-color": "#ffffff",
          "circle-stroke-width": 2,
          "circle-stroke-color": "#147d3c"
        }
      },
      {
        id: "review-station-points",
        type: "circle",
        source: "review-endpoints",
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
    function clickHandler(layerId, renderer) {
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
    clickHandler("review-route-lines", routePopup);
    clickHandler("review-route-lines-struck", routePopup);
    clickHandler("review-alias-member-points", endpointPopup);
    clickHandler("review-alias-centroid-points", endpointPopup);
    clickHandler("review-station-points", endpointPopup);
  }

  function drawFocus(map, focus) {
    var collections = {
      "review-endpoints": endpointFeatures(focus),
      "review-route": routeFeatures(focus)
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

    var unlocatedNames = (focus.unlocated || []).map(function (item) {
      return escape(item.name);
    }).join(", ");
    if (focus.located) {
      setStatus("Route endpoints located.");
      if (unlocatedNames) {
        setStatusHtml(
          "Route endpoints located.<br>Unlocated alias members: " +
            unlocatedNames +
            " — open the <a href=\"/map\">Map tab</a> to geocode or set overrides."
        );
      }
    } else {
      setStatusHtml(
        "One or more route endpoints lack coordinates" +
          (unlocatedNames ? " (" + unlocatedNames + ")" : "") +
          ". Open the <a href=\"/map\">Map tab</a> to geocode them or set manual overrides."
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
        container: "review-map-canvas",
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
    return "/review/map.json?route_id=" + encodeURIComponent(trigger.dataset.routeId || "");
  }

  function openFocus(trigger) {
    if (notice) notice.textContent = "";
    titleEl.textContent = trigger.dataset.routeLabel || trigger.textContent;
    captionEl.textContent = "Loading route map…";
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
              throw new Error(result.payload.error || "Route map request failed.");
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
