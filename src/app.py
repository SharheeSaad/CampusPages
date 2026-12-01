import os
import json
from flask import Flask, render_template, send_from_directory, Response, jsonify, session, redirect, url_for
from dotenv import load_dotenv
from src.db import get_db_connection
from src.routes.auth import auth_bp, login_required, sync_session_user
from src.routes.catalogue import catalogue_bp
from src.routes.reservations import reservations_bp
from src.routes.instructor import instructor_bp
from src.routes.admin import admin_bp

load_dotenv()


def fetch_mysql_state(user_id=None, role="student"):
    """Queries MySQL tables and formats live state for the CampusPages frontend."""
    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            # 1. Programmes & Forecast Params
            cursor.execute("""
                SELECT p.programme_id AS id, p.code, p.name, p.total_semesters AS totalSemesters,
                       COALESCE(fp.buy_rate, 0.650) AS buyRate,
                       COALESCE(fp.buffer, 5) AS buffer
                FROM programmes p
                LEFT JOIN forecast_params fp ON p.programme_id = fp.programme_id
                ORDER BY p.programme_id ASC;
            """)
            programmes = cursor.fetchall()
            total_semesters = 9
            default_buy_rate = 0.65
            default_buffer = 5
            for idx, p in enumerate(programmes):
                p["buyRate"] = float(p["buyRate"])
                p["buffer"] = int(p["buffer"])
                p["totalSemesters"] = int(p.get("totalSemesters") or 9)
                if idx == 0:
                    total_semesters = p["totalSemesters"]
                    default_buy_rate = p["buyRate"]
                    default_buffer = p["buffer"]

            # 2. Courses
            cursor.execute("""
                SELECT course_id AS id, programme_id AS programmeId,
                       course_code AS code, title, semester_no AS semester, credits
                FROM courses
                ORDER BY course_id ASC;
            """)
            courses = cursor.fetchall()

            # 3. Books + Editions + Course Books + Stock
            cursor.execute("""
                SELECT 
                    e.edition_id AS id,
                    c.course_id AS courseId,
                    c.course_code AS courseCode,
                    c.title AS courseTitle,
                    c.programme_id AS programmeId,
                    c.semester_no AS semester,
                    c.credits AS credits,
                    b.title,
                    b.author,
                    e.edition_no AS edition,
                    e.isbn,
                    e.new_price AS newPrice,
                    COALESCE(s.qty_new, 0) AS qtyNew,
                    COALESCE(s.qty_reserved, 0) AS qtyReserved,
                    cb.expected_enrolment AS enrolment,
                    COALESCE(fp.buy_rate, 0.650) AS buyRate,
                    COALESCE(fp.buffer, 5) AS buffer,
                    cb.term,
                    COALESCE(u.full_name, 'Dr. Syllabus Instructor') AS confirmedBy,
                    CAST(cb.confirmed_at AS CHAR) AS confirmedAt
                FROM course_books cb
                JOIN courses c ON cb.course_id = c.course_id
                LEFT JOIN forecast_params fp ON c.programme_id = fp.programme_id
                JOIN editions e ON cb.edition_id = e.edition_id
                JOIN books b ON e.book_id = b.book_id
                LEFT JOIN stock s ON e.edition_id = s.edition_id
                LEFT JOIN users u ON cb.confirmed_by = u.user_id
                ORDER BY e.edition_id ASC;
            """)
            books = cursor.fetchall()
            for b in books:
                b["newPrice"] = float(b["newPrice"])
                b["buyRate"] = float(b["buyRate"])
                b["buffer"] = int(b["buffer"])

            # 3b. All Editions (including standalone editions not yet linked in course_books)
            cursor.execute("""
                SELECT
                    e.edition_id AS id,
                    b.title,
                    b.author,
                    e.edition_no AS edition,
                    e.isbn,
                    e.new_price AS newPrice,
                    COALESCE(s.qty_new, 0) AS qtyNew,
                    COALESCE(s.qty_reserved, 0) AS qtyReserved,
                    COALESCE((
                        SELECT GROUP_CONCAT(DISTINCT c.course_code ORDER BY c.course_code SEPARATOR ', ')
                        FROM course_books cb
                        JOIN courses c ON cb.course_id = c.course_id
                        WHERE cb.edition_id = e.edition_id
                    ), 'Unlinked / Standalone') AS courseCode,
                    (
                        SELECT c.programme_id
                        FROM course_books cb
                        JOIN courses c ON cb.course_id = c.course_id
                        WHERE cb.edition_id = e.edition_id
                        LIMIT 1
                    ) AS programmeId
                FROM editions e
                JOIN books b ON e.book_id = b.book_id
                LEFT JOIN stock s ON e.edition_id = s.edition_id
                ORDER BY e.edition_id ASC;
            """)
            all_editions = cursor.fetchall()
            for ed in all_editions:
                ed["newPrice"] = float(ed["newPrice"])
                ed["qtyNew"] = int(ed["qtyNew"])
                ed["qtyReserved"] = int(ed["qtyReserved"])

            # 4. Used Listings
            cursor.execute("""
                SELECT 
                    ul.listing_id AS id,
                    ul.edition_id AS bookId,
                    ul.seller_id AS sellerId,
                    u.full_name AS sellerName,
                    u.email AS sellerEmail,
                    COALESCE(u.student_no, u.login_id) AS sellerStudentId,
                    ul.declared_condition AS declaredCondition,
                    COALESCE(ul.condition_grade, ul.declared_condition) AS conditionGrade,
                    ul.asking_price AS askingPrice,
                    COALESCE(ul.approved_price, ul.asking_price) AS approvedPrice,
                    ul.status,
                    CAST(ul.created_at AS CHAR) AS createdAt
                FROM used_listings ul
                JOIN users u ON ul.seller_id = u.user_id
                ORDER BY ul.listing_id DESC;
            """)
            used_listings = cursor.fetchall()
            for ul in used_listings:
                ul["askingPrice"] = float(ul["askingPrice"])
                ul["approvedPrice"] = float(ul["approvedPrice"])

            # 5. Reservations & Items (scoped to current student, or all for owner)
            res_query = """
                SELECT 
                    r.reservation_id AS numericId,
                    COALESCE(u.student_no, u.login_id) AS studentId,
                    u.full_name AS studentName,
                    u.email AS studentEmail,
                    COALESCE(p.code, 'BCS') AS programCode,
                    r.status,
                    r.payment_method AS paymentMethod,
                    r.qr_token AS qrToken,
                    CAST(r.created_at AS CHAR) AS createdAt
                FROM reservations r
                JOIN users u ON r.student_id = u.user_id
                LEFT JOIN programmes p ON u.programme_id = p.programme_id
            """
            res_params = []
            if role == "student" and user_id:
                res_query += " WHERE r.student_id = %s"
                res_params.append(user_id)
            res_query += " ORDER BY r.reservation_id DESC;"
            cursor.execute(res_query, tuple(res_params))
            reservations = cursor.fetchall()

            for res in reservations:
                res["id"] = f"RES-2026-{str(res['numericId']).zfill(3)}"
                cursor.execute("""
                    SELECT 
                        ri.edition_id AS bookId,
                        b.title,
                        e.edition_no AS edition,
                        COALESCE(
                            (SELECT c.course_code
                             FROM course_books cb
                             JOIN courses c ON cb.course_id = c.course_id
                             WHERE cb.edition_id = e.edition_id
                             LIMIT 1),
                            'COURSE'
                        ) AS courseCode,
                        ri.listing_id AS listingId,
                        ri.unit_price AS price
                    FROM reservation_items ri
                    JOIN editions e ON ri.edition_id = e.edition_id
                    JOIN books b ON e.book_id = b.book_id
                    WHERE ri.reservation_id = %s;
                """, (res["numericId"],))
                items = cursor.fetchall()
                total = 0.0
                for item in items:
                    item["price"] = float(item["price"])
                    item["isUsed"] = item["listingId"] is not None
                    total += item["price"]
                res["items"] = items
                res["totalAmount"] = total

            # 6. Waitlist
            wl_query = """
                SELECT 
                    w.waitlist_id AS id,
                    w.edition_id AS bookId,
                    COALESCE(u.student_no, u.login_id) AS studentId,
                    u.email AS studentEmail,
                    CAST(w.joined_at AS CHAR) AS joinedAt
                FROM waitlist w
                JOIN users u ON w.student_id = u.user_id
            """
            wl_params = []
            if role == "student" and user_id:
                wl_query += " WHERE w.student_id = %s"
                wl_params.append(user_id)
            wl_query += " ORDER BY w.waitlist_id ASC;"
            cursor.execute(wl_query, tuple(wl_params))
            waitlist = cursor.fetchall()

            # 7. Transactions (Admin audit ledger)
            transactions = []
            net_turnover = 0.0
            if role == "owner":
                cursor.execute("""
                    SELECT 
                        t.txn_id,
                        t.reservation_id,
                        t.listing_id AS listingId,
                        t.txn_type AS type,
                        t.amount,
                        CAST(t.created_at AS CHAR) AS createdAt,
                        r.payment_method
                    FROM transactions t
                    LEFT JOIN reservations r ON t.reservation_id = r.reservation_id
                    ORDER BY t.txn_id DESC;
                """)
                for t in cursor.fetchall():
                    amt = float(t["amount"])
                    if t["type"] in ("payment", "cash_settlement"):
                        net_turnover += amt
                    elif t["type"] == "refund":
                        net_turnover -= amt
                    res_code = f"RES-2026-{str(t['reservation_id']).zfill(3)}" if t["reservation_id"] else None
                    if t["type"] == "cash_settlement":
                        method = "CASH"
                    elif t["type"] in ["commission", "payout"]:
                        method = "LEDGER"
                    else:
                        method = (t["payment_method"] or "bKash").upper()
                    ref_label = res_code or f"Listing #{t['listingId']}"
                    transactions.append({
                        "id": f"TXN-2026-{str(t['txn_id']).zfill(3)}",
                        "reservationId": res_code or (f"LST-{t['listingId']}" if t["listingId"] else "-"),
                        "listingId": t["listingId"],
                        "type": t["type"],
                        "method": method,
                        "amount": amt,
                        "fee": amt if t["type"] == "commission" else 0.0,
                        "sellerPayout": amt if t["type"] == "payout" else 0.0,
                        "createdAt": t["createdAt"],
                        "details": f"{t['type'].replace('_', ' ').title()} ({method}) for {ref_label}"
                    })
            net_turnover = round(net_turnover, 2)

            # 8. Notifications (scoped to current user)
            notif_query = """
                SELECT notification_id AS id, message, is_read, CAST(created_at AS CHAR) AS time
                FROM notifications
            """
            notif_params = []
            if user_id and role != "owner":
                notif_query += " WHERE user_id = %s"
                notif_params.append(user_id)
            notif_query += " ORDER BY notification_id DESC LIMIT 25;"
            cursor.execute(notif_query, tuple(notif_params))
            notifications = [
                {
                    "id": n["id"],
                    "title": "CampusPages Alert",
                    "message": n["message"],
                    "time": n["time"],
                    "read": bool(n["is_read"]),
                }
                for n in cursor.fetchall()
            ]

            current_user = {
                "userId": session.get("user_id"),
                "loginId": session.get("login_id"),
                "fullName": session.get("full_name"),
                "email": session.get("email"),
                "role": session.get("role"),
                "studentNo": session.get("student_no"),
                "programmeId": session.get("programme_id") or 1,
                "currentSemester": session.get("current_semester") or 4,
            }

            return {
                "role": role,
                "currentUser": current_user,
                "activeSemester": "all" if role == "student" else 4,
                "totalSemesters": total_semesters,
                "activeProgrammeId": current_user["programmeId"] if role == "student" else 1,
                "forecastParams": {"buyRate": default_buy_rate, "buffer": default_buffer},
                "programmes": programmes,
                "courses": courses,
                "books": books,
                "allEditions": all_editions,
                "usedListings": used_listings,
                "reservations": reservations,
                "waitlist": waitlist,
                "transactions": transactions,
                "netTurnover": net_turnover,
                "notifications": notifications,
            }
    finally:
        conn.close()


WEBSITE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "website"))


def create_app():
    app = Flask(__name__, template_folder=WEBSITE_DIR)
    app.config["SECRET_KEY"] = os.getenv("SECRET_KEY", "campuspages-dev-secret-key-2026")

    # Register Modular Blueprints
    app.register_blueprint(auth_bp)
    app.register_blueprint(catalogue_bp)
    app.register_blueprint(reservations_bp)
    app.register_blueprint(instructor_bp)
    app.register_blueprint(admin_bp)

    @app.route("/")
    @app.route("/portal")
    def index():
        if not session.get("user_id") or not sync_session_user():
            return redirect(url_for("auth.login_page"))
        if session.get("role") == "owner":
            return redirect(url_for("admin_page"))
        return render_template("index.html", current_role=session.get("role"), user=session)

    @app.route("/admin")
    def admin_page():
        if not session.get("user_id") or not sync_session_user():
            return redirect(url_for("auth.login_page"))
        if session.get("role") != "owner":
            return redirect(url_for("index"))
        return render_template("admin.html", user=session)

    @app.route("/css/<path:filename>")
    def serve_css(filename):
        return send_from_directory(os.path.join(WEBSITE_DIR, "css"), filename)

    @app.route("/js/data.js")
    @login_required
    def serve_dynamic_data_js():
        """Injects live MySQL database records directly into the frontend store (no stale localStorage cache)."""
        db_state = fetch_mysql_state(user_id=session.get("user_id"), role=session.get("role"))
        js_code = f"""
const INITIAL_SEED_DATA = {json.dumps(db_state, indent=2)};

class StateManager {{
  constructor() {{
    this.state = JSON.parse(JSON.stringify(INITIAL_SEED_DATA));
  }}
  load() {{
    return this.state;
  }}
  save() {{
    // All mutations persist directly to MySQL via REST endpoints; keep UI filter state in memory.
  }}
  async refresh() {{
    const res = await fetch('/api/state');
    if (res.ok) {{
      const fresh = await res.json();
      const prevProg = this.state.activeProgrammeId;
      const prevSem = this.state.activeSemester;
      this.state = fresh;
      if (prevProg && fresh.programmes.some(p => p.id === prevProg)) {{
        this.state.activeProgrammeId = prevProg;
      }}
      if (prevSem !== undefined) {{
        this.state.activeSemester = prevSem;
      }}
    }}
    return this.state;
  }}
  get() {{
    return this.state;
  }}
}}
window.CampusPagesStore = new StateManager();
"""
        return Response(js_code, mimetype="application/javascript")

    @app.route("/js/<path:filename>")
    def serve_js(filename):
        return send_from_directory(os.path.join(WEBSITE_DIR, "js"), filename)

    @app.route("/api/state")
    @login_required
    def api_state():
        return jsonify(fetch_mysql_state(user_id=session.get("user_id"), role=session.get("role")))

    return app


app = create_app()

if __name__ == "__main__":
    app.run(debug=True, port=5000)
