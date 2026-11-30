from flask import Blueprint, request, jsonify, session
from src.db import get_db_connection, init_database
from src.routes.auth import role_required, _set_user_session

admin_bp = Blueprint("admin", __name__)


@admin_bp.route("/admin/forecast", methods=["GET"])
@admin_bp.route("/api/admin/forecast", methods=["GET"])
@role_required("owner")
def get_forecast():
    """FR-13: Calculate algorithmic demand forecast and suggested purchase orders."""
    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT 
                    e.edition_id AS id,
                    c.course_code AS courseCode,
                    c.title AS courseTitle,
                    p.code AS programmeCode,
                    b.title,
                    e.edition_no AS edition,
                    e.new_price AS newPrice,
                    cb.expected_enrolment AS enrolment,
                    COALESCE(fp.buy_rate, 0.650) AS buyRate,
                    COALESCE(fp.buffer, 5) AS buffer,
                    COALESCE(s.qty_new, 0) AS qtyNew,
                    COALESCE(s.qty_reserved, 0) AS qtyReserved,
                    (SELECT COUNT(*) FROM used_listings ul WHERE ul.edition_id = e.edition_id AND ul.status = 'available') AS usedAvailable
                FROM course_books cb
                JOIN courses c ON cb.course_id = c.course_id
                JOIN programmes p ON c.programme_id = p.programme_id
                LEFT JOIN forecast_params fp ON p.programme_id = fp.programme_id
                JOIN editions e ON cb.edition_id = e.edition_id
                JOIN books b ON e.book_id = b.book_id
                LEFT JOIN stock s ON e.edition_id = s.edition_id
                ORDER BY c.course_code ASC;
            """)
            rows = cursor.fetchall()
            forecast = []
            for r in rows:
                enrolment = int(r["enrolment"])
                buy_rate = float(r["buyRate"])
                buffer = int(r["buffer"])
                qty_new = int(r["qtyNew"])
                used_avail = int(r["usedAvailable"])
                gross_demand = int((enrolment * buy_rate + buffer) + 0.9999)
                suggested_order = max(0, gross_demand - used_avail - qty_new)
                forecast.append({
                    **r,
                    "newPrice": float(r["newPrice"]),
                    "buyRate": buy_rate,
                    "grossDemand": gross_demand,
                    "suggestedOrder": suggested_order,
                    "estReorderCost": suggested_order * float(r["newPrice"]),
                })
            return jsonify({"success": True, "forecast": forecast})
    finally:
        conn.close()


@admin_bp.route("/api/admin/forecast/params", methods=["POST"])
@role_required("owner")
def update_forecast_params():
    """FR-13: Persist calibrated buy_rate and safety buffer into forecast_params table."""
    data = request.get_json(silent=True) or request.form.to_dict()
    try:
        buy_rate = float(data.get("buy_rate", 0.65))
        buffer = int(data.get("buffer", 5))
        if not (0.0 <= buy_rate <= 1.0) or buffer < 0:
            raise ValueError()
    except (TypeError, ValueError):
        return jsonify({"success": False, "error": "Buy rate must be 0.0–1.0 and buffer >= 0."}), 400

    programme_id = data.get("programme_id")

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            if programme_id:
                cursor.execute("""
                    INSERT INTO forecast_params (programme_id, buy_rate, buffer)
                    VALUES (%s, %s, %s)
                    ON DUPLICATE KEY UPDATE buy_rate = VALUES(buy_rate), buffer = VALUES(buffer);
                """, (int(programme_id), buy_rate, buffer))
            else:
                cursor.execute("UPDATE forecast_params SET buy_rate = %s, buffer = %s;", (buy_rate, buffer))
        conn.commit()
        return jsonify({"success": True, "buy_rate": buy_rate, "buffer": buffer})
    except Exception as e:
        conn.rollback()
        return jsonify({"success": False, "error": str(e)}), 500
    finally:
        conn.close()


@admin_bp.route("/admin/used/verify", methods=["POST"])
@admin_bp.route("/api/admin/used/verify", methods=["POST"])
@role_required("owner")
def verify_used_listing():
    """FR-14: Inspect and approve or reject a used textbook listing at the campus desk."""
    data = request.get_json(silent=True) or request.form.to_dict()
    listing_id = data.get("listing_id")
    action = (data.get("action") or "approve").lower()
    condition_grade = (data.get("condition_grade") or "good").lower()
    approved_price = data.get("approved_price")

    if not listing_id:
        return jsonify({"success": False, "error": "Listing ID is required."}), 400

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT ul.listing_id, ul.seller_id, ul.edition_id, ul.asking_price, ul.status, b.title
                FROM used_listings ul
                JOIN editions e ON ul.edition_id = e.edition_id
                JOIN books b ON e.book_id = b.book_id
                WHERE ul.listing_id = %s;
            """, (int(listing_id),))
            listing = cursor.fetchone()

            if not listing:
                return jsonify({"success": False, "error": "Used listing not found."}), 404

            if action == "reject":
                cursor.execute("UPDATE used_listings SET status = 'rejected' WHERE listing_id = %s;", (listing["listing_id"],))
                cursor.execute("""
                    INSERT INTO notifications (user_id, message, is_read)
                    VALUES (%s, %s, FALSE);
                """, (listing["seller_id"], f"Listing #LST-{listing['listing_id']} for '{listing['title']}' was rejected at inspection. Please collect your book at Level 3."))
                conn.commit()
                return jsonify({"success": True, "status": "rejected", "message": "Used listing rejected."})

            # Approve flow
            if condition_grade not in ["like_new", "good", "fair"]:
                return jsonify({"success": False, "error": "Invalid condition grade. Choose like_new, good, or fair."}), 400

            final_price = float(approved_price) if approved_price else float(listing["asking_price"])
            if final_price <= 0:
                return jsonify({"success": False, "error": "Approved price must be positive."}), 400

            cursor.execute("""
                UPDATE used_listings
                SET condition_grade = %s, approved_price = %s, status = 'available'
                WHERE listing_id = %s;
            """, (condition_grade, final_price, listing["listing_id"]))

            # Notify seller
            cursor.execute("""
                INSERT INTO notifications (user_id, message, is_read)
                VALUES (%s, %s, FALSE);
            """, (listing["seller_id"], f"Your used book '{listing['title']}' (#LST-{listing['listing_id']}) passed inspection as '{condition_grade}' and is live at BDT {final_price:,.0f}."))

            # Notify waitlisted students (FR-04)
            cursor.execute("SELECT waitlist_id, student_id FROM waitlist WHERE edition_id = %s AND notified_at IS NULL;", (listing["edition_id"],))
            waiters = cursor.fetchall()
            for w in waiters:
                cursor.execute("""
                    INSERT INTO notifications (user_id, message, is_read)
                    VALUES (%s, %s, FALSE);
                """, (w["student_id"], f"Restock Alert: A verified used copy of '{listing['title']}' is now available for BDT {final_price:,.0f}!"))
                cursor.execute("UPDATE waitlist SET notified_at = CURRENT_TIMESTAMP WHERE waitlist_id = %s;", (w["waitlist_id"],))

        conn.commit()
        return jsonify({
            "success": True,
            "status": "available",
            "approved_price": final_price,
            "condition_grade": condition_grade,
            "message": "Used book approved and listed in catalog."
        })
    except Exception as e:
        conn.rollback()
        return jsonify({"success": False, "error": str(e)}), 500
    finally:
        conn.close()


@admin_bp.route("/admin/pickup/verify", methods=["POST"])
@admin_bp.route("/api/admin/pickup/verify", methods=["POST"])
@role_required("owner")
def verify_pickup_token():
    """FR-15: Look up a student QR token at the pickup desk without altering state yet."""
    data = request.get_json(silent=True) or request.form.to_dict()
    token = (data.get("qr_token") or "").strip()

    if not token:
        return jsonify({"success": False, "error": "QR token is required."}), 400

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT 
                    r.reservation_id,
                    r.status,
                    r.payment_method,
                    r.qr_token,
                    CAST(r.created_at AS CHAR) AS created_at,
                    u.full_name AS student_name,
                    COALESCE(u.student_no, u.login_id) AS student_no,
                    COALESCE(p.code, 'BCS') AS programme_code
                FROM reservations r
                JOIN users u ON r.student_id = u.user_id
                LEFT JOIN programmes p ON u.programme_id = p.programme_id
                WHERE r.qr_token = %s;
            """, (token,))
            res = cursor.fetchone()
            if not res:
                return jsonify({"success": False, "error": f"No active reservation found matching token: {token}"}), 404

            cursor.execute("""
                SELECT 
                    ri.edition_id AS bookId,
                    ri.listing_id AS listingId,
                    ri.unit_price AS price,
                    b.title,
                    e.edition_no AS edition
                FROM reservation_items ri
                JOIN editions e ON ri.edition_id = e.edition_id
                JOIN books b ON e.book_id = b.book_id
                WHERE ri.reservation_id = %s;
            """, (res["reservation_id"],))
            items = cursor.fetchall()
            total_amount = sum(float(i["price"]) for i in items)
            for i in items:
                i["price"] = float(i["price"])
                i["isUsed"] = i["listingId"] is not None

            return jsonify({
                "success": True,
                "reservation": {
                    "id": f"RES-2026-{str(res['reservation_id']).zfill(3)}",
                    "numericId": res["reservation_id"],
                    "status": res["status"],
                    "paymentMethod": res["payment_method"],
                    "qrToken": res["qr_token"],
                    "studentName": res["student_name"],
                    "studentId": res["student_no"],
                    "programCode": res["programme_code"],
                    "totalAmount": total_amount,
                    "items": items
                }
            })
    finally:
        conn.close()


@admin_bp.route("/api/admin/pickup/complete", methods=["POST"])
@role_required("owner")
def complete_pickup():
    """FR-15 & FR-17: Settle cash (if unpaid), decrement stock/sell used copies, and mark reservation completed."""
    data = request.get_json(silent=True) or request.form.to_dict()
    reservation_id = data.get("reservation_id")
    qr_token = (data.get("qr_token") or "").strip()

    if not reservation_id and not qr_token:
        return jsonify({"success": False, "error": "Reservation ID or QR token is required."}), 400

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            if reservation_id:
                cursor.execute("SELECT reservation_id, student_id, status, payment_method FROM reservations WHERE reservation_id = %s;", (int(reservation_id),))
            else:
                cursor.execute("SELECT reservation_id, student_id, status, payment_method FROM reservations WHERE qr_token = %s;", (qr_token,))
            res = cursor.fetchone()

            if not res:
                return jsonify({"success": False, "error": "Reservation not found."}), 404
            if res["status"] == "completed":
                return jsonify({"success": False, "error": "Reservation has already been completed."}), 400
            if res["status"] == "cancelled":
                return jsonify({"success": False, "error": "Cannot fulfill a cancelled reservation."}), 400

            res_id = res["reservation_id"]
            cursor.execute("SELECT edition_id, listing_id, unit_price FROM reservation_items WHERE reservation_id = %s;", (res_id,))
            items = cursor.fetchall()
            total_amount = sum(float(i["unit_price"]) for i in items)

            # 1. Record cash settlement if unpaid
            if res["status"] == "unpaid_reserved" and total_amount > 0:
                cursor.execute("""
                    INSERT INTO transactions (reservation_id, txn_type, amount)
                    VALUES (%s, 'cash_settlement', %s);
                """, (res_id, total_amount))

            # 2. Decrement physical stock or mark used listings sold + log commission/payout
            for item in items:
                if item["listing_id"]:
                    cursor.execute("UPDATE used_listings SET status = 'sold' WHERE listing_id = %s;", (item["listing_id"],))
                    unit_price = float(item["unit_price"])
                    commission = round(unit_price * 0.10, 2)
                    payout = round(unit_price * 0.90, 2)
                    if commission > 0:
                        cursor.execute("INSERT INTO transactions (listing_id, txn_type, amount) VALUES (%s, 'commission', %s);", (item["listing_id"], commission))
                    if payout > 0:
                        cursor.execute("INSERT INTO transactions (listing_id, txn_type, amount) VALUES (%s, 'payout', %s);", (item["listing_id"], payout))
                else:
                    cursor.execute("""
                        UPDATE stock
                        SET qty_new = GREATEST(0, qty_new - 1),
                            qty_reserved = GREATEST(0, qty_reserved - 1)
                        WHERE edition_id = %s;
                    """, (item["edition_id"],))

            # 3. Mark reservation completed
            cursor.execute("UPDATE reservations SET status = 'completed' WHERE reservation_id = %s;", (res_id,))

            cursor.execute("""
                INSERT INTO notifications (user_id, message, is_read)
                VALUES (%s, %s, FALSE);
            """, (res["student_id"], f"Order RES-2026-{str(res_id).zfill(3)} collected at Level 3 counter. Thank you!"))

        conn.commit()
        return jsonify({
            "success": True,
            "reservation_id": res_id,
            "status": "completed",
            "cash_collected": total_amount if res["status"] == "unpaid_reserved" else 0.0,
            "message": f"Handover complete for RES-2026-{str(res_id).zfill(3)}."
        })
    except Exception as e:
        conn.rollback()
        return jsonify({"success": False, "error": str(e)}), 500
    finally:
        conn.close()


@admin_bp.route("/api/admin/programmes", methods=["POST"])
@role_required("owner")
def add_programme():
    """Register a new degree programme and forecast defaults in MySQL."""
    data = request.get_json(silent=True) or request.form.to_dict()
    code = (data.get("code") or "").strip().upper()
    name = (data.get("name") or "").strip()
    try:
        buy_rate = float(data.get("buy_rate", 0.65))
        buffer = int(data.get("buffer", 5))
    except (TypeError, ValueError):
        return jsonify({"success": False, "error": "Invalid buy_rate or buffer."}), 400

    if not code or not name:
        return jsonify({"success": False, "error": "Programme code and full name are required."}), 400

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("SELECT programme_id FROM programmes WHERE code = %s;", (code,))
            if cursor.fetchone():
                return jsonify({"success": False, "error": f"Programme code '{code}' already exists."}), 409

            cursor.execute("SELECT MAX(total_semesters) AS max_sem FROM programmes;")
            row = cursor.fetchone()
            total_semesters = int(row["max_sem"]) if row and row["max_sem"] else 9

            cursor.execute("INSERT INTO programmes (code, name, total_semesters) VALUES (%s, %s, %s);", (code, name, total_semesters))
            prog_id = cursor.lastrowid
            cursor.execute("INSERT INTO forecast_params (programme_id, buy_rate, buffer) VALUES (%s, %s, %s);", (prog_id, buy_rate, buffer))
        conn.commit()
        return jsonify({
            "success": True,
            "programme": {"id": prog_id, "code": code, "name": name, "buyRate": buy_rate, "buffer": buffer, "totalSemesters": total_semesters}
        }), 201
    except Exception as e:
        conn.rollback()
        return jsonify({"success": False, "error": str(e)}), 500
    finally:
        conn.close()


@admin_bp.route("/api/admin/programmes/<int:programme_id>", methods=["DELETE"])
@role_required("owner")
def delete_programme(programme_id):
    """Remove a degree programme if no enrolled students depend on it."""
    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("SELECT COUNT(*) AS cnt FROM users WHERE programme_id = %s;", (programme_id,))
            if cursor.fetchone()["cnt"] > 0:
                return jsonify({"success": False, "error": "Cannot delete programme while students are enrolled in it."}), 409

            cursor.execute("DELETE FROM programmes WHERE programme_id = %s;", (programme_id,))
            if cursor.rowcount == 0:
                return jsonify({"success": False, "error": "Programme not found."}), 404
        conn.commit()
        return jsonify({"success": True, "message": "Programme deleted."})
    except Exception as e:
        conn.rollback()
        return jsonify({"success": False, "error": str(e)}), 400
    finally:
        conn.close()


@admin_bp.route("/api/admin/semesters", methods=["POST"])
@role_required("owner")
def update_total_semesters():
    """Update supported total_semesters (1–12) in MySQL programmes table."""
    data = request.get_json(silent=True) or request.form.to_dict()
    try:
        total = int(data.get("total_semesters", 9))
        if not (1 <= total <= 12):
            raise ValueError()
    except (TypeError, ValueError):
        return jsonify({"success": False, "error": "Total semesters must be between 1 and 12."}), 400

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("UPDATE programmes SET total_semesters = %s;", (total,))
        conn.commit()
        return jsonify({"success": True, "total_semesters": total})
    except Exception as e:
        conn.rollback()
        return jsonify({"success": False, "error": str(e)}), 500
    finally:
        conn.close()


@admin_bp.route("/api/admin/reset", methods=["POST"])
@role_required("owner")
def reset_demo_database():
    """Admin-only reset: re-executes database/schema.sql and database/seed.sql and keeps admin logged in."""
    try:
        init_database()
        conn = get_db_connection()
        try:
            with conn.cursor() as cursor:
                cursor.execute("""
                    SELECT user_id, login_id, email, password_hash, full_name, role, student_no, programme_id, current_semester
                    FROM users WHERE login_id = 'admin';
                """)
                admin_user = cursor.fetchone()
                if admin_user:
                    _set_user_session(admin_user)
        finally:
            conn.close()
        return jsonify({"success": True, "message": "MySQL database reset cleanly to initial seed data."})
    except Exception as e:
        return jsonify({"success": False, "error": f"Database reset failed: {str(e)}"}), 500
