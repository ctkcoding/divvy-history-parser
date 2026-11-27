"""Flask entry point and web UI for the local Divvy history app."""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from flask import Flask, flash, redirect, render_template, request, url_for

from app import db
from app.aliases import (
    assign_station,
    create_alias,
    delete_alias,
    list_aliases,
    rename_alias,
    unassign_station,
    unmapped_stations,
)
from app.cost import cost_context
from app.ingest import MAX_UPLOAD_BYTES, IngestError, clean_issue, discard_issue, ingest_html
from app.routes import get_routes, set_strike, undo_strike

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD_BYTES
app.secret_key = "local-single-user-divvy-app"

DB_PATH = os.environ.get("DIVVY_DB_PATH", str(db.DEFAULT_DB_PATH))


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


def db_conn():
    conn = db.connect(DB_PATH)
    db.init_db(conn)
    return conn


@app.errorhandler(413)
def upload_too_large(error):
    flash("Upload is too large; the limit is 20 MB.", "error")
    return redirect(url_for("index"))


@app.route("/")
def index():
    conn = db_conn()
    try:
        imports = db.recent_imports(conn)
        pending_issues = db.import_issues(conn, status="pending")
        return render_template("upload.html", imports=imports, pending_issues=pending_issues)
    finally:
        conn.close()


@app.route("/upload", methods=["GET", "POST"])
def upload_page():
    if request.method == "POST":
        uploaded = request.files.get("file")
        if uploaded is None or not uploaded.filename:
            flash("Choose an HTML file to upload.", "error")
            return redirect(url_for("index"))
        raw = uploaded.read()
        try:
            html = raw.decode("utf-8")
        except UnicodeDecodeError:
            flash("Uploaded file is not UTF-8 HTML text.", "error")
            return redirect(url_for("index"))
        try:
            result = ingest_html(uploaded.filename, html, db_path=DB_PATH)
        except IngestError as exc:
            flash(str(exc), "error")
            return redirect(url_for("index"))
        flash(result["message"], "error" if result["status"] == "duplicate_import" else "message")
        return redirect(url_for("index"))
    return redirect(url_for("index"))


@app.route("/aliases")
def aliases_page():
    conn = db_conn()
    try:
        aliases = list_aliases(conn)
        unmapped = unmapped_stations(conn)
        return render_template("aliases.html", aliases=aliases, unmapped=unmapped)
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
    return redirect(url_for("aliases_page"))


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
    return redirect(url_for("aliases_page"))


@app.route("/aliases/<int:alias_id>/delete", methods=["POST"])
def alias_delete(alias_id):
    conn = db_conn()
    try:
        delete_alias(conn, alias_id)
        conn.commit()
        flash("Alias deleted and routes recomputed.", "message")
    finally:
        conn.close()
    return redirect(url_for("aliases_page"))


@app.route("/aliases/assign", methods=["POST"])
def alias_assign():
    conn = db_conn()
    try:
        alias_id = request.form.get("alias_id", type=int)
        station_raw = request.form.get("station_raw", "")
        if alias_id is None:
            flash("Choose an alias before submitting.", "error")
        else:
            try:
                assign_station(conn, alias_id, station_raw)
                conn.commit()
                flash(f"Mapped '{station_raw.strip()}' to the selected alias.", "message")
            except ValueError as exc:
                flash(str(exc), "error")
    finally:
        conn.close()
    return redirect(url_for("aliases_page"))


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
                assign_station(conn, alias_id, station_raw)
                conn.commit()
                flash(f"Reassigned '{station_raw.strip()}' to the selected alias.", "message")
            except ValueError as exc:
                flash(str(exc), "error")
    finally:
        conn.close()
    return redirect(url_for("aliases_page"))


@app.route("/aliases/unassign", methods=["POST"])
def alias_unassign():
    conn = db_conn()
    try:
        station_raw = request.form.get("station_raw", "")
        try:
            unassign_station(conn, station_raw)
            conn.commit()
            flash(f"Unmapped '{station_raw.strip()}' and recomputed routes.", "message")
        except ValueError as exc:
            flash(str(exc), "error")
    finally:
        conn.close()
    return redirect(url_for("aliases_page"))


@app.route("/routes")
def routes_page():
    conn = db_conn()
    try:
        alias_id = request.args.get("alias_id", type=int)
        endpoint = request.args.get("endpoint")
        if alias_id is None:
            endpoint = None
        elif endpoint not in {"start", "end", "both"}:
            endpoint = "both"
        routes = get_routes(conn, endpoint_alias_id=alias_id, endpoint=endpoint)
        aliases = list_aliases(conn)
        return render_template(
            "routes.html",
            routes=routes,
            aliases=aliases,
            selected_alias_id=alias_id,
            selected_endpoint=endpoint,
        )
    finally:
        conn.close()


@app.route("/review")
def review_page():
    conn = db_conn()
    try:
        routes = get_routes(conn)
        return render_template("review.html", routes=routes)
    finally:
        conn.close()


@app.route("/review/<int:route_id>/strike", methods=["POST"])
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
    return redirect(url_for("review_page"))


@app.route("/review/<int:route_id>/undo", methods=["POST"])
def review_undo(route_id):
    conn = db_conn()
    try:
        undo_strike(conn, route_id)
        conn.commit()
        flash("Route restored.", "message")
    finally:
        conn.close()
    return redirect(url_for("review_page"))


@app.route("/issues")
def issues_page():
    conn = db_conn()
    try:
        rows = db.import_issues(conn)
        issues = []
        for row in rows:
            preview = json.loads(row["parsed_preview"])
            issues.append(
                {
                    "id": row["id"],
                    "filename": row["filename"],
                    "error_reason": row["error_reason"],
                    "status": row["status"],
                    "cleaned_ride_id": row["cleaned_ride_id"],
                    "raw_html": row["raw_html"],
                    "preview": preview,
                }
            )
        return render_template("issues.html", issues=issues)
    finally:
        conn.close()


@app.route("/issues/<int:issue_id>/clean", methods=["POST"])
def issue_clean(issue_id):
    try:
        result = clean_issue(issue_id, db_path=DB_PATH)
        flash(f"Issue cleaned into ride {result['ride_id']}.", "message")
    except IngestError as exc:
        flash(str(exc), "error")
    return redirect(url_for("issues_page"))


@app.route("/issues/<int:issue_id>/discard", methods=["POST"])
def issue_discard(issue_id):
    try:
        discard_issue(issue_id, db_path=DB_PATH)
        flash("Issue discarded but retained in import issues.", "message")
    except IngestError as exc:
        flash(str(exc), "error")
    return redirect(url_for("issues_page"))


@app.route("/cost")
def cost_page():
    conn = db_conn()
    try:
        context = cost_context(conn)
        return render_template("cost.html", context=context)
    finally:
        conn.close()


if __name__ == "__main__":
    app.run(debug=True)
