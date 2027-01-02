"""Flask entry point and web UI for the local Bikeshare History app."""

from __future__ import annotations

import atexit
import json
import os
import subprocess
import sys
import threading
import time
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from flask import (
    Flask,
    Response,
    abort,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    session,
    url_for,
)

from app import branding, cities, db, export, geo, open_geocode, photon, version, wizard, zips
from app.aliases import (
    assign_station,
    create_alias,
    delete_alias,
    list_aliases,
    migrate_strike_decisions,
    rename_alias,
    station_mapping_mode,
    strike_migration_plan,
    unassign_station,
    unmapped_stations,
)
from app.cost import (
    COST_SETTING_KEYS,
    cost_context,
    cost_generated_at,
    mark_cost_generated,
    reset_cost_settings,
    save_cost_settings,
)
from app.ingest import MAX_UPLOAD_BYTES, IngestError, clean_issue, discard_issue, ingest_html
from app.routes import (
    alias_endpoint_key,
    endpoint_options,
    enrich_route_period_stats,
    get_pivot_date,
    get_pivot_label,
    get_routes,
    parse_endpoint_key,
    parse_ride_start_datetime,
    rebuild_routes_if_needed,
    route_period_stats,
    set_pivot_date,
    set_strike,
    station_endpoint_options,
    trim_routes_for_period,
    undo_strike,
)
from app.periods import detect_route_windows, global_frequency_windows

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD_BYTES
app.secret_key = "local-single-user-bikeshare-app"

# Simple (packaged) mode switches the geocoder to the public Photon service,
# moves data to the user's BikeshareHistory folder, and narrows the route surface.
SIMPLE_MODE = branding.env_flag("SIMPLE_MODE")

# ``DB_PATH`` and ``PMTILES_PATH`` are the *Chicago* (default-city) archive
# paths and stay overridable by env. Non-default cities resolve to sibling
# files in the same directory (per-city databases + tile archives), so an
# existing Chicago ``divvy.db``/``chicago.pmtiles`` is never rewritten.
DB_PATH = branding.env_value("DB_PATH", str(db.DEFAULT_DB_PATH)) or str(db.DEFAULT_DB_PATH)

PMTILES_PATH = os.environ.get(
    "PMTILES_PATH", str(Path(PROJECT_ROOT) / "app" / "data" / "chicago.pmtiles")
)
MAP_ENABLED_KEY = "map_enabled"

# Per-city database filenames (single source of truth in app/cities.py).
CITY_SESSION_KEY = "city"


def active_city() -> str:
    """Active city key from the session; defaults to chicago.

    Falls back to the default city outside a request/session context (e.g. the
    simple app seeding its Chicago database before serving).
    """
    try:
        value = session.get(CITY_SESSION_KEY)
    except RuntimeError:  # working outside of a request context
        value = None
    return value if cities.is_valid_city(value) else cities.DEFAULT_CITY


def city_db_path(city: str | None = None) -> str:
    """SQLite path for a city's database.

    Chicago (default) uses the configured ``DB_PATH`` verbatim so existing
    archives, the ``BIKESHARE_DB_PATH`` override (legacy ``DIVVY_DB_PATH`` also
    honored), and tests that set ``DB_PATH``
    keep working unchanged. Other cities use ``CityConfig.db_filename`` beside
    ``DB_PATH``.
    """
    key = city if cities.is_valid_city(city) else cities.DEFAULT_CITY
    if key == cities.DEFAULT_CITY:
        return DB_PATH
    return str(Path(DB_PATH).parent / cities.CITIES[key].db_filename)


def city_pmtiles_path(city: str | None = None) -> str:
    """PMTiles archive path for a city.

    Chicago uses the configured ``PMTILES_PATH`` verbatim (``PMTILES_PATH``
    documented as forcing one archive for every city in simple mode). Other
    cities resolve beside ``PMTILES_PATH`` using the archive naming that
    matches the base: ``*_simple.pmtiles`` bundles use the city's simple
    archive name, otherwise the full archive name.
    """
    key = city if cities.is_valid_city(city) else cities.DEFAULT_CITY
    base = Path(PMTILES_PATH)
    if key == cities.DEFAULT_CITY:
        return str(base)
    cfg = cities.CITIES[key]
    filename = cfg.simple_tiles if base.name.endswith("_simple.pmtiles") else cfg.full_tiles
    return str(base.parent / filename)


# Active geocoder. The full app lazily builds the self-hosted PhotonManager;
# the simple app installs an OpenGeocodeGeocoder (with RemoteGeocoder fallback)
# via set_geocoder(). Tests may also assign PHOTON_MANAGER directly.
PHOTON_MANAGER: photon.PhotonManager | None = None


def get_geocoder():
    """Return the active geocoder, building the default Photon manager lazily."""
    global PHOTON_MANAGER
    if PHOTON_MANAGER is None:
        PHOTON_MANAGER = photon.PhotonManager()
        atexit.register(PHOTON_MANAGER.cleanup)
    return PHOTON_MANAGER


def set_geocoder(geocoder) -> None:
    """Install a geocoder implementation (the simple app uses OpenGeocodeGeocoder)."""
    global PHOTON_MANAGER
    PHOTON_MANAGER = geocoder


def map_tiles_available() -> bool:
    """True when a PMTiles archive is present for the active city."""
    return Path(city_pmtiles_path(active_city())).exists()


# Default zoom clamp matching the full Chicago archive (z10-15); used when no
# readable archive is present.
DEFAULT_MAP_ZOOMS = (10, 15)

# PMTiles v3 header: 8-byte magic "PMTiles"+version, fixed layout, min zoom at
# byte 100 and max zoom at byte 101 — the same offsets the vendored
# pmtiles.js reader uses.
PMV3_MAGIC = b"PMTiles\x03"
PMV3_HEADER_SIZE = 127
PMV3_MIN_ZOOM_OFFSET = 100
PMV3_MAX_ZOOM_OFFSET = 101


@lru_cache(maxsize=4)
def pmtiles_zoom_bounds(path: str) -> tuple[int, int]:
    """Return (minzoom, maxzoom) from a PMTiles v3 archive header.

    The simple app bundles a shrunk zoom 11-13 archive while the full app
    mounts the zoom 10-15 one, so map zoom clamps must follow the archive
    instead of a hard-coded range. Falls back to ``DEFAULT_MAP_ZOOMS`` when
    the archive is missing or its header is unreadable.
    """
    try:
        with open(path, "rb") as handle:
            header = handle.read(PMV3_HEADER_SIZE)
    except OSError:
        return DEFAULT_MAP_ZOOMS
    if len(header) < PMV3_HEADER_SIZE or header[: len(PMV3_MAGIC)] != PMV3_MAGIC:
        return DEFAULT_MAP_ZOOMS
    min_zoom = header[PMV3_MIN_ZOOM_OFFSET]
    max_zoom = header[PMV3_MAX_ZOOM_OFFSET]
    if 0 <= min_zoom <= max_zoom <= 30:
        return min_zoom, max_zoom
    return DEFAULT_MAP_ZOOMS


def map_zoom_bounds() -> tuple[int, int]:
    """Zoom clamp for the active city's configured PMTiles archive."""
    return pmtiles_zoom_bounds(city_pmtiles_path(active_city()))


def full_app_route(rule: str, **options):
    """Register a route only in the full (containerized) app."""

    def wrap(func):
        if not SIMPLE_MODE:
            app.route(rule, **options)(func)
        return func

    return wrap


def simple_only_route(rule: str, **options):
    """Register a route only in the simple (packaged) app."""

    def wrap(func):
        if SIMPLE_MODE:
            app.route(rule, **options)(func)
        return func

    return wrap


def _delayed_exit() -> None:
    """Stop the simple app shortly after the Quit response is delivered."""
    time.sleep(0.7)
    try:
        get_geocoder().cleanup()
    except Exception:  # noqa: BLE001 - always exit after Quit
        pass
    os._exit(0)


if SIMPLE_MODE:
    import logging

    logging.getLogger("werkzeug").setLevel(logging.ERROR)

wizard.register(app)
app.jinja_env.globals["simple_mode"] = SIMPLE_MODE
app.jinja_env.globals["app_name"] = branding.APP_NAME
app.jinja_env.globals["app_version"] = version.get_version()


@app.context_processor
def _inject_city():
    """Expose the active city config + the picker/switcher list to every template."""
    key = active_city()
    cfg = cities.get_city(key)
    city_list = cities.city_list()
    geocoder_is_local = False
    if SIMPLE_MODE and PHOTON_MANAGER is not None:
        checker = getattr(PHOTON_MANAGER, "local_available", None)
        geocoder_is_local = bool(checker and checker(key))
    if SIMPLE_MODE:
        geocoder_label = (
            "offline location data (with online fallback)"
            if geocoder_is_local
            else "online location service"
        )
    else:
        geocoder_label = "self-hosted Photon geocoder"
    pack_info = open_geocode.pack_info(key) if SIMPLE_MODE else None
    return {
        "active_city_key": key,
        "city": cfg,
        "city_config": cfg,
        "cities": city_list,
        "city_labels": {c.key: c.label for c in city_list},
        "city_systems": {c.key: c.system for c in city_list},
        "geocoder_label": geocoder_label,
        "geocoder_is_local": geocoder_is_local,
        "geocode_pack_available": geocoder_is_local,
        "geocode_pack_info": pack_info,
        "geocode_pack_downloadable": bool(SIMPLE_MODE and pack_info and not geocoder_is_local),
        "geocode_pack_attribution": (
            "Offline data: © OpenStreetMap contributors (ODbL 1.0); "
            "engine: open-geocode (Apache-2.0)."
            if SIMPLE_MODE
            else ""
        ),
    }


def format_local_datetime(value: str | None) -> str:
    """Render stored local ISO timestamps as friendly Chicago-local text."""
    if not value:
        return "Unknown"
    try:
        dt = datetime.strptime(value, "%Y-%m-%d %H:%M")
    except (TypeError, ValueError):
        return value
    hour = dt.hour % 12 or 12
    meridiem = "AM" if dt.hour < 12 else "PM"
    return f"{dt.strftime('%B')} {dt.day}, {dt.year} {hour}:{dt.minute:02d} {meridiem}"


app.jinja_env.filters["format_local_datetime"] = format_local_datetime


PAGE_SIZE = 200


def db_conn():
    conn = db.connect(city_db_path(active_city()))
    db.init_db(conn)
    return conn


def paginate(items: list, page: int | None) -> tuple[list, dict[str, int]]:
    """Slice items into a page of PAGE_SIZE, clamping page bounds."""
    total = len(items)
    total_pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    current_page = max(1, min(page or 1, total_pages))
    start = (current_page - 1) * PAGE_SIZE
    end = min(start + PAGE_SIZE, total)
    page_info = {
        "total": total,
        "page": current_page,
        "total_pages": total_pages,
        "per_page": PAGE_SIZE,
        "shown_from": start + 1 if total else 0,
        "shown_to": end,
    }
    return items[start:end], page_info


@app.errorhandler(413)
def upload_too_large(error):
    flash("Upload is too large; the limit is 20 MB.", "error")
    return redirect(url_for("index"))


@app.route("/wizard/reset", methods=["POST"])
def wizard_reset():
    """Clear wizard progress and return to the first step."""
    wizard.reset_progress()
    return redirect(url_for("index"))


@app.route("/wizard/intro/dismiss", methods=["POST"])
def wizard_intro_dismiss():
    """Record that the Upload-page intro modal has been seen."""
    wizard.mark_intro_seen()
    return redirect(url_for("index"))


def _pending_issue_rows(conn) -> list[dict]:
    pending_rows = db.import_issues(conn, status="pending")
    pending_issues = []
    for row in pending_rows:
        pending_issues.append(
            {
                "id": row["id"],
                "filename": row["filename"],
                "error_reason": row["error_reason"],
                "status": row["status"],
                "cleaned_ride_id": row["cleaned_ride_id"],
                "raw_html": row["raw_html"],
                "preview": json.loads(row["parsed_preview"]),
            }
        )
    return pending_issues


@app.route("/")
def index():
    conn = db_conn()
    try:
        imports = db.recent_imports(conn)
        pending_issues = _pending_issue_rows(conn)
        city_key = active_city()
        geo.sync_station_locations(conn, city=city_key)
        conn.commit()
        unlocated = geo.unlocated_stations(conn, city=city_key)
        return render_template(
            "upload.html",
            imports=imports,
            pending_issue_count=len(pending_issues),
            unlocated_count=len(unlocated),
            show_intro=not wizard.intro_seen(),
            has_imports=bool(imports),
        )
    finally:
        conn.close()


@app.route("/upload", methods=["GET", "POST"])
def upload_page():
    if request.method == "POST":
        uploaded = request.files.get("file")
        if uploaded is None or not uploaded.filename:
            flash("Choose an HTML file to upload.", "error")
            return redirect(url_for("index"))
        # Uploads always target the active city workspace; the header city
        # switcher is the single place to choose a city.
        city = active_city()
        raw = uploaded.read()
        try:
            html = raw.decode("utf-8")
        except UnicodeDecodeError:
            flash("Uploaded file is not UTF-8 HTML text.", "error")
            return redirect(url_for("index"))
        try:
            result = ingest_html(
                uploaded.filename, html, db_path=city_db_path(city), city=city
            )
        except IngestError as exc:
            flash(str(exc), "error")
            return redirect(url_for("index"))
        flash(result["message"], "error" if result["status"] == "duplicate_import" else "message")
        return redirect(url_for("index"))
    return redirect(url_for("index"))


@app.route("/fix")
def fix_page():
    """Fix data step: ride-card cleanup and station locating in one queue."""
    conn = db_conn()
    try:
        city_key = active_city()
        geo.sync_station_locations(conn, city=city_key)
        conn.commit()
        pending_issues = _pending_issue_rows(conn)
        unlocated = geo.unlocated_stations(conn, city=city_key)
        queued_unlocated = [item for item in unlocated if item.get("manual_queue")]
        pending_unlocated = [item for item in unlocated if not item.get("manual_queue")]
        located_stations = geo.located_stations(conn, city=city_key)
        map_available = map_tiles_available()
        map_min_zoom, map_max_zoom = map_zoom_bounds()
        backend_status = None if SIMPLE_MODE else get_geocoder().status()
        return render_template(
            "fix.html",
            pending_issues=pending_issues,
            unlocated=unlocated,
            queued_unlocated=queued_unlocated,
            pending_unlocated=pending_unlocated,
            located_stations=located_stations,
            location_progress=geo.location_progress(conn),
            map_enabled=map_available,
            map_available=map_available,
            map_min_zoom=map_min_zoom,
            map_max_zoom=map_max_zoom,
            backend_status=backend_status,
        )
    finally:
        conn.close()


@full_app_route("/fix/geocoder/retry", methods=["POST"])
def fix_geocoder_retry():
    """Restart the local Photon service from Fix data (full mode only)."""
    geocoder = get_geocoder()
    geocoder.stop()
    status = geocoder.start()
    if status.get("healthy") and not status.get("error"):
        flash("Location service restarted and is healthy.", "message")
    else:
        message = "Location service restart failed."
        if status.get("error"):
            message += f" {status['error']}"
        flash(message, "error")
    return redirect(url_for("fix_page", _anchor="stations"))


@app.route("/city/select", methods=["GET", "POST"])
def city_select():
    """Switch the active city workspace without uploading.

    City selection is orthogonal to wizard progress, so ``wizard_visited`` is
    preserved untouched. Redirects back to the referring page (or index).
    """
    city = request.values.get("city")
    if not cities.is_valid_city(city):
        flash("Unknown city.", "error")
    else:
        session[CITY_SESSION_KEY] = city
        flash(f"Switched to {cities.get_city(city).label} ({cities.get_city(city).system}).", "message")
    # Only follow same-origin referrers (avoid an open redirect); otherwise
    # fall back to the index.
    target = request.referrer
    if target:
        parsed = urlsplit(target)
        if parsed.scheme in ("", "http", "https") and parsed.netloc in ("", request.host):
            return redirect(target)
    return redirect(url_for("index"))


@app.route("/explore")
def explore_page():
    """Explore step: map card, unified filters, and Rides/Routes/Aliases sub-views."""
    conn = db_conn()
    try:
        view = request.args.get("view")
        if view == "stations":
            return redirect(url_for("fix_page", _anchor="stations"))
        if view not in {"rides", "routes", "aliases"}:
            view = "rides"

        rebuild_routes_if_needed(conn)
        conn.commit()
        geo.sync_station_locations(conn, city=active_city())
        conn.commit()

        # Both modes show the map whenever tiles are available. The geocoder
        # starts on demand when a lookup needs it; there is no routine toggle.
        map_available = map_tiles_available()
        enabled = map_available
        backend_status = None if SIMPLE_MODE else get_geocoder().status()

        route_mode = request.args.get("route_mode", "station")
        if route_mode not in {"alias", "station"}:
            route_mode = "station"

        endpoint_key = request.args.get("endpoint_key")
        alias_id = request.args.get("alias_id", type=int)
        if endpoint_key is None and alias_id is not None:
            endpoint_key = alias_endpoint_key(alias_id)

        endpoint = request.args.get("endpoint")
        kind = None
        value = None
        if endpoint_key is not None:
            try:
                kind, value = parse_endpoint_key(endpoint_key)
            except ValueError:
                endpoint_key = None
                endpoint = None
            else:
                if endpoint not in {"start", "end", "both"}:
                    endpoint = "both"

        period = request.args.get("period", "all")
        if period not in {"all", "before", "after"}:
            period = "all"

        trend_filter = request.args.get("trend")
        if trend_filter not in {"more before", "more after", "about even"}:
            trend_filter = None

        # The picker always offers alias + unmapped options; the map canvas
        # only receives endpoint keys valid for the current route mode, so an
        # invalid combination shows the unfiltered map instead of erroring.
        options = endpoint_options(conn)
        selected_endpoint_label = None
        map_endpoint_key = None
        if endpoint_key is not None:
            for option in options:
                if option["key"] == endpoint_key:
                    selected_endpoint_label = option["label"]
                    break
            if route_mode == "station":
                if kind == "station":
                    map_endpoint_key = endpoint_key
            elif kind == "alias":
                map_endpoint_key = endpoint_key
            else:
                mapped = conn.execute(
                    "SELECT 1 FROM alias_stations WHERE station_raw = ?",
                    (value,),
                ).fetchone()
                if mapped is None:
                    map_endpoint_key = endpoint_key

        # Rides sub-view data.
        import_id = request.args.get("import_id", type=int)
        if import_id is not None:
            exists = conn.execute("SELECT 1 FROM imports WHERE id = ?", (import_id,)).fetchone()
            if exists is None:
                import_id = None

        import_options = db.import_options(conn)
        selected_import_filename = None
        for option in import_options:
            if option["id"] == import_id:
                selected_import_filename = option["filename"]
                break

        rides = db.rides_table(conn, import_id)
        rides.sort(
            key=lambda row: (
                parse_ride_start_datetime(row["date_raw"], row["start_time_raw"]) or datetime.min,
                row["id"],
            ),
            reverse=True,
        )

        rides_page_arg = request.args.get("page", type=int) if view == "rides" else None
        sliced_rides, rides_page_info = paginate(rides, rides_page_arg)

        # Routes sub-view data.
        routes = get_routes(
            conn,
            endpoint_key=endpoint_key,
            endpoint=endpoint,
            period=None if period == "all" else period,
        )
        period_stats = route_period_stats(conn)
        routes = enrich_route_period_stats(routes, period_stats)
        routes = trim_routes_for_period(routes, period)
        if trend_filter:
            routes = [route for route in routes if route["trend"] == trend_filter]
        routes_page_arg = request.args.get("page", type=int) if view == "routes" else None
        sliced_routes, routes_page_info = paginate(routes, routes_page_arg)

        # Aliases sub-view data.
        aliases = list_aliases(conn)
        unmapped = unmapped_stations(conn)

        map_min_zoom, map_max_zoom = map_zoom_bounds()
        city_key = active_city()
        unlocated = geo.unlocated_stations(conn, city=city_key)
        pending_issue_count = len(_pending_issue_rows(conn))
        return render_template(
            "explore.html",
            view=view,
            rides=sliced_rides,
            import_options=import_options,
            selected_import_id=import_id,
            selected_import_filename=selected_import_filename,
            rides_page_info=rides_page_info,
            routes=sliced_routes,
            routes_page_info=routes_page_info,
            endpoint_options=options,
            selected_endpoint_key=endpoint_key,
            selected_endpoint_label=selected_endpoint_label,
            selected_endpoint=endpoint,
            selected_trend=trend_filter,
            selected_period=period,
            route_mode=route_mode,
            map_endpoint_key=map_endpoint_key,
            aliases=aliases,
            unmapped=unmapped,
            map_enabled=enabled,
            map_available=map_available,
            map_min_zoom=map_min_zoom,
            map_max_zoom=map_max_zoom,
            backend_status=backend_status,
            unlocated=unlocated,
            pending_issue_count=pending_issue_count,
            pivot_label=get_pivot_label(conn),
        )
    finally:
        conn.close()


@app.route("/rides")
def rides_page():
    """Redirect shim: the Rides view now lives in the Explore step."""
    return redirect(url_for("explore_page", view="rides"))


@app.route("/aliases")
def aliases_page():
    """Redirect shim: the Aliases view now lives in the Explore step."""
    return redirect(url_for("explore_page", view="aliases"))


@app.route("/aliases/map.json")
def aliases_map_data():
    conn = db_conn()
    try:
        alias_id = request.args.get("alias_id", type=int)
        station_raw = request.args.get("station_raw")
        if alias_id is not None and station_raw:
            return jsonify({"error": "Provide alias_id or station_raw, not both."}), 400
        if alias_id is None and not station_raw:
            return jsonify({"error": "Provide alias_id or station_raw."}), 400
        try:
            data = geo.alias_map_focus(conn, alias_id=alias_id, station_raw=station_raw, city=active_city())
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        conn.commit()
        return jsonify(data)
    finally:
        conn.close()


@app.route("/aliases/create", methods=["POST"])
def aliases_create():
    conn = db_conn()
    try:
        name = request.form.get("name", "")
        try:
            create_alias(conn, name)
            conn.commit()
            flash(f"Created alias '{name.strip()}'.", "message")
        except ValueError as exc:
            flash(str(exc), "error")
    finally:
        conn.close()
    return redirect(url_for("explore_page", view="aliases"))


@app.route("/aliases/<int:alias_id>/rename", methods=["POST"])
def alias_rename(alias_id):
    conn = db_conn()
    try:
        name = request.form.get("name", "")
        try:
            rename_alias(conn, alias_id, name)
            conn.commit()
            flash("Alias renamed.", "message")
        except ValueError as exc:
            flash(str(exc), "error")
    finally:
        conn.close()
    return redirect(url_for("explore_page", view="aliases"))


@app.route("/aliases/<int:alias_id>/delete", methods=["POST"])
def alias_delete(alias_id):
    conn = db_conn()
    try:
        delete_alias(conn, alias_id)
        conn.commit()
        flash("Alias deleted and routes recomputed.", "message")
    finally:
        conn.close()
    return redirect(url_for("explore_page", view="aliases"))


@app.route("/aliases/assign", methods=["POST"])
def alias_assign():
    conn = db_conn()
    try:
        alias_id = request.form.get("alias_id", type=int)
        station_raw = request.form.get("station_raw", "")
        if alias_id is None:
            flash("Choose an alias before submitting.", "error")
        else:
            mode = station_mapping_mode(conn, station_raw)
            try:
                plan = strike_migration_plan(conn, station_raw, alias_id, mode)
            except ValueError as exc:
                flash(str(exc), "error")
            else:
                if plan:
                    return render_template(
                        "alias_mapping_confirm.html",
                        mode=mode,
                        alias_id=alias_id,
                        station_raw=station_raw,
                        groups=plan,
                        action_url=url_for("alias_mapping_confirm"),
                        heading=f"Confirm mapping '{station_raw.strip()}'",
                    )
                try:
                    assign_station(conn, alias_id, station_raw)
                    conn.commit()
                    flash(f"Mapped '{station_raw.strip()}' to the selected alias.", "message")
                except ValueError as exc:
                    flash(str(exc), "error")
    finally:
        conn.close()
    return redirect(url_for("explore_page", view="aliases"))


@app.route("/aliases/reassign", methods=["POST"])
def alias_reassign():
    conn = db_conn()
    try:
        alias_id = request.form.get("alias_id", type=int)
        station_raw = request.form.get("station_raw", "")
        if alias_id is None:
            flash("Choose an alias before submitting.", "error")
        else:
            try:
                plan = strike_migration_plan(conn, station_raw, alias_id, "reassign")
            except ValueError as exc:
                flash(str(exc), "error")
            else:
                if plan:
                    return render_template(
                        "alias_mapping_confirm.html",
                        mode="reassign",
                        alias_id=alias_id,
                        station_raw=station_raw,
                        groups=plan,
                        action_url=url_for("alias_mapping_confirm"),
                        heading=f"Confirm reassigning '{station_raw.strip()}'",
                    )
                try:
                    assign_station(conn, alias_id, station_raw)
                    conn.commit()
                    flash(f"Reassigned '{station_raw.strip()}' to the selected alias.", "message")
                except ValueError as exc:
                    flash(str(exc), "error")
    finally:
        conn.close()
    return redirect(url_for("explore_page", view="aliases"))


@app.route("/aliases/unassign", methods=["POST"])
def alias_unassign():
    conn = db_conn()
    try:
        station_raw = request.form.get("station_raw", "")
        try:
            plan = strike_migration_plan(conn, station_raw, None, "unassign")
        except ValueError as exc:
            flash(str(exc), "error")
        else:
            if plan:
                return render_template(
                    "alias_mapping_confirm.html",
                    mode="unassign",
                    alias_id=None,
                    station_raw=station_raw,
                    groups=plan,
                    action_url=url_for("alias_mapping_confirm"),
                    heading=f"Confirm unmapping '{station_raw.strip()}'",
                )
            try:
                unassign_station(conn, station_raw)
                conn.commit()
                flash(f"Unmapped '{station_raw.strip()}' and recomputed routes.", "message")
            except ValueError as exc:
                flash(str(exc), "error")
    finally:
        conn.close()
    return redirect(url_for("explore_page", view="aliases"))


@app.route("/aliases/mapping/confirm", methods=["POST"])
def alias_mapping_confirm():
    conn = db_conn()
    try:
        mode = request.form.get("mode", "")
        alias_id = request.form.get("alias_id", type=int)
        station_raw = request.form.get("station_raw", "")
        choice = request.form.get("strike_migration", "discard")
        if mode not in {"assign", "reassign", "unassign"}:
            flash("Unknown mapping mode.", "error")
            return redirect(url_for("explore_page", view="aliases"))
        if mode != "unassign" and alias_id is None:
            flash("Choose an alias before submitting.", "error")
            return redirect(url_for("explore_page", view="aliases"))
        try:
            plan = strike_migration_plan(conn, station_raw, alias_id, mode)
        except ValueError as exc:
            flash(str(exc), "error")
            return redirect(url_for("explore_page", view="aliases"))

        with conn:
            if mode == "unassign":
                unassign_station(conn, station_raw)
            else:
                assign_station(conn, alias_id, station_raw)
            if choice == "migrate":
                migrate_strike_decisions(conn, plan)

        if mode == "unassign":
            message = f"Unmapped '{station_raw.strip()}' and recomputed routes."
        else:
            message = f"Mapped '{station_raw.strip()}' to the selected alias."
        if plan:
            message += " Strike decisions migrated." if choice == "migrate" else " Strike decisions discarded."
        flash(message, "message")
    finally:
        conn.close()
    return redirect(url_for("explore_page", view="aliases"))


@app.route("/routes")
def routes_page():
    """Redirect shim: the Routes view now lives in the Explore step."""
    return redirect(url_for("explore_page", view="routes"))


@app.route("/routes/pivot", methods=["POST"])
def routes_pivot():
    """Save the configurable before/after trend pivot date."""
    conn = db_conn()
    try:
        value = (request.form.get("pivot_date") or "").strip()
        try:
            set_pivot_date(conn, value)
        except ValueError:
            flash("Pivot date must be a valid calendar date (YYYY-MM-DD).", "error")
        else:
            conn.commit()
            flash(f"Trend pivot date set to {get_pivot_label(conn)}.", "message")
    finally:
        conn.close()
    return redirect(url_for("explore_page", view="routes"))


@full_app_route("/patterns")
def patterns_page():
    conn = db_conn()
    try:
        rebuild_routes_if_needed(conn)
        conn.commit()
        route_results = detect_route_windows(conn)
        global_windows = global_frequency_windows(conn)
        eligible_routes = [route for route in route_results if route["eligible"]]
        skipped_count = len(route_results) - len(eligible_routes)
        page = request.args.get("page", type=int)
        sliced_routes, page_info = paginate(eligible_routes, page)
        return render_template(
            "patterns.html",
            routes=sliced_routes,
            global_windows=global_windows,
            skipped_count=skipped_count,
            page_info=page_info,
        )
    finally:
        conn.close()


@full_app_route("/review")
def review_page():
    conn = db_conn()
    try:
        rebuild_routes_if_needed(conn)
        conn.commit()
        routes = get_routes(conn)
        page = request.args.get("page", type=int)
        sliced_routes, page_info = paginate(routes, page)
        enabled = db.get_setting(conn, MAP_ENABLED_KEY, "0") == "1"
        map_min_zoom, map_max_zoom = map_zoom_bounds()
        return render_template(
            "review.html",
            routes=sliced_routes,
            page_info=page_info,
            map_enabled=enabled,
            map_min_zoom=map_min_zoom,
            map_max_zoom=map_max_zoom,
        )
    finally:
        conn.close()


@full_app_route("/review/map.json")
def review_map_data():
    conn = db_conn()
    try:
        route_id = request.args.get("route_id", type=int)
        if route_id is None:
            return jsonify({"error": "Provide route_id."}), 400
        try:
            data = geo.route_map_focus(conn, route_id, city=active_city())
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        conn.commit()
        return jsonify(data)
    finally:
        conn.close()


@full_app_route("/review/<int:route_id>/strike", methods=["POST"])
def review_strike(route_id):
    conn = db_conn()
    try:
        reason = request.form.get("reason", "").strip() or None
        try:
            set_strike(conn, route_id, reason)
            conn.commit()
            flash("Route struck from future needs.", "message")
        except ValueError as exc:
            flash(str(exc), "error")
    finally:
        conn.close()
    page = request.form.get("page", type=int)
    anchor = f"route-{route_id}"
    if page is not None:
        return redirect(url_for("review_page", page=page, _anchor=anchor))
    return redirect(url_for("review_page", _anchor=anchor))


@full_app_route("/review/<int:route_id>/undo", methods=["POST"])
def review_undo(route_id):
    conn = db_conn()
    try:
        undo_strike(conn, route_id)
        conn.commit()
        flash("Route restored.", "message")
    finally:
        conn.close()
    page = request.form.get("page", type=int)
    anchor = f"route-{route_id}"
    if page is not None:
        return redirect(url_for("review_page", page=page, _anchor=anchor))
    return redirect(url_for("review_page", _anchor=anchor))


@app.route("/issues")
def issues_page():
    """Redirect shim: cleanup now lives on the Fix data step."""
    return redirect(url_for("fix_page", _anchor="ride-cards"))


@app.route("/issues/<int:issue_id>/clean", methods=["POST"])
def issue_clean(issue_id):
    try:
        result = clean_issue(issue_id, db_path=city_db_path(active_city()))
        flash(f"Issue cleaned into ride {result['ride_id']}.", "message")
    except IngestError as exc:
        flash(str(exc), "error")
    return redirect(url_for("fix_page", _anchor="ride-cards"))


@app.route("/issues/<int:issue_id>/discard", methods=["POST"])
def issue_discard(issue_id):
    try:
        discard_issue(issue_id, db_path=city_db_path(active_city()))
        flash("Issue discarded but retained in import issues.", "message")
    except IngestError as exc:
        flash(str(exc), "error")
    return redirect(url_for("fix_page", _anchor="ride-cards"))


@app.route("/map")
def map_page():
    """Redirect shim: the map now lives in the Explore step."""
    return redirect(url_for("explore_page", _anchor="map-card"))


@app.route("/map/toggle", methods=["POST"])
def map_toggle():
    if SIMPLE_MODE:
        # The simple app has no map backend to start or stop.
        return redirect(url_for("explore_page", _anchor="map-card"))
    conn = db_conn()
    try:
        enabled = request.form.get("map_enabled") == "1"
        db.set_setting(conn, MAP_ENABLED_KEY, "1" if enabled else "0")
        conn.commit()
        if enabled:
            status = get_geocoder().start()
            message = "Map backend enabled."
        else:
            status = get_geocoder().stop()
            message = "Map backend disabled."
        if status.get("error"):
            message += f" {status['error']}"
        flash(message, "message" if not status.get("error") else "error")
    finally:
        conn.close()
    return redirect(url_for("explore_page", _anchor="map-card"))


@app.route("/map/backend/start", methods=["POST"])
def map_backend_start():
    if SIMPLE_MODE:
        return jsonify(get_geocoder().status())
    return jsonify(get_geocoder().start())


@app.route("/map/backend/stop", methods=["POST"])
def map_backend_stop():
    if SIMPLE_MODE:
        return jsonify(get_geocoder().status())
    return jsonify(get_geocoder().stop())


@app.route("/map/backend/status")
def map_backend_status():
    return jsonify(get_geocoder().status())


def _request_value(name: str, default: str | None = None) -> str | None:
    return request.args.get(name) or request.form.get(name) or default


@app.route("/map/geocode", methods=["GET", "POST"])
def map_geocode():
    conn = db_conn()
    try:
        # Start the geocoder lazily on the first lookup, even if the map
        # toggle is disabled; failures surface through the proxy/unlocated
        # path. A RemoteGeocoder in simple mode reports itself running.
        geocoder = get_geocoder()
        if not geocoder.status().get("running"):
            geocoder.start()

        cfg = cities.get_city(active_city())

        station_raw = _request_value("station_raw")
        if station_raw:
            try:
                location = geo.resolve_station(conn, station_raw, geocoder, city=cfg.key)
            except ValueError as exc:
                return jsonify({"error": str(exc)}), 400
            conn.commit()
            return jsonify(
                {
                    "station_raw": geo.normalize_station(station_raw),
                    "location": location,
                }
            )

        endpoint = _request_value("endpoint", "api")
        params: dict[str, object] = {}
        if endpoint == "structured":
            street = _request_value("street")
            housenumber = _request_value("housenumber")
            if not street:
                return jsonify({"error": "Structured search requires a street."}), 400
            params.update(
                {
                    "city": _request_value("city", cfg.city),
                    "street": street,
                    "state": _request_value("state", cfg.state),
                    "countrycode": _request_value("countrycode", cfg.country),
                    "bbox": cfg.bbox_text,
                    "lat": str(cfg.center[0]),
                    "lon": str(cfg.center[1]),
                    "zoom": "12",
                    "location_bias_scale": "0.8",
                    "limit": _request_value("limit", "1"),
                }
            )
            if housenumber:
                params["housenumber"] = housenumber
            postcode = _request_value("postcode")
            if postcode:
                params["postcode"] = postcode
        elif endpoint == "api":
            query = _request_value("q")
            if not query:
                return jsonify({"error": "Free-text search requires q."}), 400
            params.update(
                {
                    "q": query,
                    "bbox": cfg.bbox_text,
                    "lat": str(cfg.center[0]),
                    "lon": str(cfg.center[1]),
                    "zoom": "12",
                    "location_bias_scale": "0.8",
                    "countrycode": cfg.country,
                    "limit": _request_value("limit", "1"),
                }
            )
        elif endpoint == "reverse":
            latitude = _request_value("lat")
            longitude = _request_value("lon")
            if latitude is None or longitude is None:
                return jsonify({"error": "Reverse search requires lat and lon."}), 400
            params.update({"lat": latitude, "lon": longitude})
            radius = _request_value("radius")
            if radius:
                params["radius"] = radius
        else:
            return jsonify({"error": f"Unsupported geocode endpoint '{endpoint}'."}), 400

        try:
            result = geocoder.proxy(endpoint, params)
        except photon.PhotonError as exc:
            return jsonify({"error": str(exc)}), 503
        return jsonify(result)
    finally:
        conn.close()


def _serve_pmtiles(path: str) -> Response:
    archive = Path(path)
    if not archive.exists():
        abort(404)
    return send_file(
        archive,
        mimetype="application/vnd.pmtiles",
        conditional=True,
        etag=True,
        last_modified=True,
    )


@app.route("/map/tiles/chicago.pmtiles")
def map_tiles():
    # Chicago/compatibility path: always serves the configured Chicago archive.
    return _serve_pmtiles(PMTILES_PATH)


@app.route("/map/tiles.pmtiles")
def map_tiles_active():
    # Serves the *active* city's configured archive (range requests reused).
    return _serve_pmtiles(city_pmtiles_path(active_city()))


@app.route("/map/tiles/<city_key>.pmtiles")
def map_tiles_city(city_key):
    if not cities.is_valid_city(city_key):
        abort(404)
    return _serve_pmtiles(city_pmtiles_path(city_key))


@app.route("/map/data.json")
def map_data():
    conn = db_conn()
    try:
        rebuild_routes_if_needed(conn)
        conn.commit()

        route_mode = request.args.get("route_mode", "station")
        if route_mode not in {"alias", "station"}:
            return jsonify({"error": "route_mode must be 'alias' or 'station'."}), 400

        endpoint_key = request.args.get("endpoint_key")
        alias_id = request.args.get("alias_id", type=int)
        if endpoint_key is None and alias_id is not None:
            endpoint_key = alias_endpoint_key(alias_id)

        endpoint = request.args.get("endpoint")
        if endpoint_key is None:
            endpoint = None
        else:
            try:
                parse_endpoint_key(endpoint_key)
            except ValueError as exc:
                return jsonify({"error": str(exc)}), 400
            kind, value = parse_endpoint_key(endpoint_key)
            if route_mode == "station" and kind != "station":
                return jsonify(
                    {"error": "Station route filtering requires a station endpoint key."}
                ), 400
            if route_mode == "alias" and kind == "station":
                mapped = conn.execute(
                    "SELECT 1 FROM alias_stations WHERE station_raw = ?",
                    (value,),
                ).fetchone()
                if mapped is not None:
                    return jsonify(
                        {"error": "Alias route filtering cannot use an alias-mapped station endpoint."}
                    ), 400
            if endpoint not in {"start", "end", "both"}:
                endpoint = "both"

        period = request.args.get("period", "all")
        if period not in {"all", "before", "after"}:
            return jsonify({"error": "period must be 'all', 'before', or 'after'."}), 400

        data = geo.route_map_data(
            conn,
            endpoint_key=endpoint_key,
            endpoint=endpoint,
            period=None if period == "all" else period,
            route_mode=route_mode,
            city=active_city(),
        )
        conn.commit()
        return jsonify(data)
    finally:
        conn.close()


@app.route("/stations/<station_raw>/location", methods=["POST"])
def station_location_override(station_raw):
    ajax = request.form.get("ajax") == "1"
    conn = db_conn()
    try:
        latitude = request.form.get("latitude", type=float)
        longitude = request.form.get("longitude", type=float)
        if latitude is None or longitude is None:
            if ajax:
                return jsonify({"ok": False, "error": "Enter numeric latitude and longitude."}), 400
            flash("Enter numeric latitude and longitude.", "error")
        else:
            try:
                location = geo.manual_override(conn, station_raw, latitude, longitude)
                conn.commit()
                station = geo.normalize_station(station_raw)
                message = f"Saved manual location for '{station}'."
                if ajax:
                    return jsonify(
                        {
                            "ok": True,
                            "station_raw": station,
                            "location": location,
                            "message": message,
                        }
                    )
                flash(message, "message")
            except ValueError as exc:
                if ajax:
                    return jsonify({"ok": False, "error": str(exc)}), 400
                flash(str(exc), "error")
    finally:
        conn.close()
    return redirect(url_for("fix_page", _anchor="stations"))


@app.route("/zips/<zip_code>.json")
def zip_boundary(zip_code):
    """Bundled ZCTA polygon/centroid/bbox for the manual pin-placement mapper."""
    city_key = active_city()
    info = zips.zip_info(zip_code, city_key)
    if info is None:
        return (
            jsonify({"error": f"ZIP {zip_code} is not in the bundled map data."}),
            404,
        )
    return jsonify({"zip": zip_code, "city": city_key, **info})


@app.route("/stations/<station_raw>/location/lookup", methods=["POST"])
def station_location_lookup(station_raw):
    ajax = request.form.get("ajax") == "1"
    conn = db_conn()
    try:
        # Start the geocoder lazily, even if the map toggle is disabled;
        # failures surface through the proxy/unlocated path like /map/geocode.
        geocoder = get_geocoder()
        if not geocoder.status().get("running"):
            geocoder.start()
        try:
            location = geo.resolve_station(conn, station_raw, geocoder, city=active_city())
        except ValueError as exc:
            if ajax:
                return jsonify({"error": str(exc)}), 400
            flash(str(exc), "error")
        else:
            conn.commit()
            station = geo.normalize_station(station_raw)
            latitude = location.get("latitude")
            longitude = location.get("longitude")
            ok = latitude is not None and longitude is not None
            if ok:
                message = (
                    f"Saved {'location' if SIMPLE_MODE else 'Photon lookup'} for '{station}': "
                    f"{latitude:.5f}, {longitude:.5f} ({location.get('source')})."
                )
            else:
                message = (
                    f"{'Location' if SIMPLE_MODE else 'Photon'} lookup failed for '{station}': "
                    f"{location.get('geocode_error') or 'No coordinates found'}."
                )
            if ajax:
                return jsonify(
                    {
                        "ok": ok,
                        "station_raw": station,
                        "location": location,
                        "zip": zips.extract_zip(station_raw, active_city()),
                        "message": message,
                    }
                )
            flash(message, "message" if ok else "error")
    finally:
        conn.close()
    return redirect(url_for("fix_page", _anchor="stations"))


@simple_only_route("/geocode/pack/download", methods=["POST"])
def geocode_pack_download():
    """Download the active city's offline location pack (simple app only)."""
    ajax = request.form.get("ajax") == "1"
    city_key = request.form.get("city") or active_city()
    if not cities.is_valid_city(city_key):
        city_key = active_city()
    cfg = cities.get_city(city_key)
    geocoder = get_geocoder()
    downloader = getattr(geocoder, "download_pack", None)
    try:
        if downloader is not None:
            path = downloader(city_key)
        else:
            path = open_geocode.download_pack(city_key)
    except photon.PhotonError as exc:
        if ajax:
            return jsonify({"ok": False, "error": str(exc)}), 502
        flash(str(exc), "error")
        return redirect(url_for("fix_page", _anchor="stations"))
    message = f"Offline locations for {cfg.label} are ready ({path.stat().st_size // (1024 * 1024)} MB)."
    if ajax:
        return jsonify(
            {
                "ok": True,
                "city": city_key,
                "size": path.stat().st_size,
                "message": message,
            }
        )
    flash(message, "message")
    return redirect(url_for("fix_page", _anchor="stations"))


@app.route("/version")
def version_info():
    """Version + mode marker; the simple app's single-instance probe uses it."""
    return jsonify(
        {
            "app": branding.APP_MARKER,
            "mode": "simple" if SIMPLE_MODE else "full",
            "version": version.get_version(),
        }
    )


@app.route("/export.kml")
def export_kml():
    """Download stations and routes as a KML document (Google Earth/My Maps)."""
    conn = db_conn()
    try:
        rebuild_routes_if_needed(conn)
        conn.commit()
        payload = export.build_kml(conn).encode("utf-8")
        return Response(
            payload,
            mimetype="application/vnd.google-earth.kml+xml",
            headers={"Content-Disposition": 'attachment; filename="bikeshare-history.kml"'},
        )
    finally:
        conn.close()


@app.route("/export.geojson")
def export_geojson():
    """Download stations and routes as a GeoJSON FeatureCollection."""
    conn = db_conn()
    try:
        rebuild_routes_if_needed(conn)
        conn.commit()
        payload = json.dumps(export.build_geojson(conn)).encode("utf-8")
        return Response(
            payload,
            mimetype="application/geo+json",
            headers={"Content-Disposition": 'attachment; filename="bikeshare-history.geojson"'},
        )
    finally:
        conn.close()


@simple_only_route("/data/open", methods=["POST"])
def open_data_folder():
    """Open the user's BikeshareHistory data folder (Finder / Explorer)."""
    folder = Path(city_db_path(active_city())).parent
    try:
        folder.mkdir(parents=True, exist_ok=True)
        if sys.platform == "darwin":
            subprocess.Popen(["open", str(folder)])
        elif os.name == "nt":
            os.startfile(str(folder))  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["xdg-open", str(folder)])
    except OSError as exc:
        flash(f"Could not open the data folder ({folder}): {exc}", "error")
        return redirect(url_for("index"))
    flash(f"Opened your data folder: {folder}", "message")
    return redirect(url_for("index"))


@simple_only_route("/quit", methods=["POST"])
def quit_app():
    """Stop the simple app; the frozen bundle has no console window to close."""
    threading.Thread(target=_delayed_exit, daemon=True).start()
    return Response(
        f"<!DOCTYPE html><html><head><title>{branding.APP_NAME}</title></head>"
        "<body style='font-family:sans-serif;padding:2rem'>"
        f"<h2>{branding.APP_NAME} has stopped.</h2>"
        "<p>You can close this tab. Open the app again whenever you need it.</p>"
        "</body></html>",
        mimetype="text/html",
    )


@app.route("/cost", methods=["GET", "POST"])
def cost_page():
    conn = db_conn()
    city = active_city()
    try:
        if request.method == "POST":
            action = request.form.get("action", "generate")
            page = request.form.get("page", type=int)
            if action == "reset":
                reset_cost_settings(conn, city)
                conn.commit()
                flash("Cost assumptions reset to city defaults. Generate a prediction when ready.", "message")
                return redirect(url_for("cost_page"))
            values = {
                key: request.form.get(key) or None
                for key in COST_SETTING_KEYS
            }
            try:
                save_cost_settings(conn, values, city)
                mark_cost_generated(conn)
                conn.commit()
                flash("Cost prediction generated.", "message")
            except ValueError as exc:
                flash(str(exc), "error")
                return redirect(url_for("cost_page", page=page))
            return redirect(url_for("cost_page", page=page, _anchor="prediction"))

        rebuild_routes_if_needed(conn)
        conn.commit()
        context = cost_context(conn, city)
        context["generated_at"] = cost_generated_at(conn)
        context["generated"] = bool(context["generated_at"])
        page = request.args.get("page", type=int)
        sliced_routes, page_info = paginate(context["future_routes"], page)
        context["future_routes"] = sliced_routes
        return render_template("cost.html", context=context, page_info=page_info)
    finally:
        conn.close()


if __name__ == "__main__":
    app.run(debug=True)
