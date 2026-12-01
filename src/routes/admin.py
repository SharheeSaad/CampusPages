import math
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
                gross_demand = math.ceil(round(enrolment * buy_rate + buffer, 6))
                suggested_order = max(0, gross_demand - used_avail - qty_new)
                forecast.append({
                    **r,
                    "newPrice": float(r["newPrice"]),
                    "buyRate": buy_rate,
                    "grossDemand": gross_demand,
                    "suggestedOrder": suggested_order,
                    "estReorderCost": round(suggested_order * float(r["newPrice"]) * 0.7, 2),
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

            # 2. Decrement physical stock or mark used listings sold + log 10% commission (payout happens separately in FR-17)
            for item in items:
                if item["listing_id"]:
                    cursor.execute("UPDATE used_listings SET status = 'sold' WHERE listing_id = %s;", (item["listing_id"],))
                    unit_price = float(item["unit_price"])
                    commission = round(unit_price * 0.10, 2)
                    if commission > 0:
                        cursor.execute("INSERT INTO transactions (listing_id, txn_type, amount) VALUES (%s, 'commission', %s);", (item["listing_id"], commission))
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


@admin_bp.route("/admin/payout", methods=["POST"])
@admin_bp.route("/api/admin/payout", methods=["POST"])
@role_required("owner")
def disburse_payout():
    """FR-17: Disburse 90% net seller payout for a sold used book listing."""
    data = request.get_json(silent=True) or request.form.to_dict()
    listing_id = data.get("listing_id")
    if not listing_id:
        return jsonify({"success": False, "error": "Listing ID is required."}), 400

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT ul.listing_id, ul.seller_id, ul.approved_price, ul.status, b.title
                FROM used_listings ul
                JOIN editions e ON ul.edition_id = e.edition_id
                JOIN books b ON e.book_id = b.book_id
                WHERE ul.listing_id = %s;
            """, (int(listing_id),))
            listing = cursor.fetchone()
            if not listing:
                return jsonify({"success": False, "error": "Used listing not found."}), 404
            if listing["status"] != "sold":
                return jsonify({
                    "success": False,
                    "error": f"Listing must be in 'sold' status before payout (current status: '{listing['status']}')."
                }), 400

            approved_price = float(listing["approved_price"])
            payout_amount = round(approved_price * 0.90, 2)

            cursor.execute("""
                INSERT INTO transactions (listing_id, txn_type, amount)
                VALUES (%s, 'payout', %s);
            """, (listing["listing_id"], payout_amount))

            cursor.execute("UPDATE used_listings SET status = 'paid_out' WHERE listing_id = %s;", (listing["listing_id"],))

            cursor.execute("""
                INSERT INTO notifications (user_id, message, is_read)
                VALUES (%s, %s, FALSE);
            """, (
                listing["seller_id"],
                f"Seller payout of BDT {payout_amount:,.2f} (90% of BDT {approved_price:,.2f}) disbursed for '{listing['title']}' (#LST-{listing['listing_id']})."
            ))

        conn.commit()
        return jsonify({
            "success": True,
            "listing_id": listing["listing_id"],
            "status": "paid_out",
            "payout_amount": payout_amount,
            "message": f"Seller payout of BDT {payout_amount:,.2f} recorded."
        })
    except Exception as e:
        conn.rollback()
        return jsonify({"success": False, "error": str(e)}), 500
    finally:
        conn.close()


@admin_bp.route("/admin/catalog", methods=["POST"])
@admin_bp.route("/api/admin/catalog", methods=["POST"])
@role_required("owner")
def manage_catalog():
    """
    FR-12 & FR-04: Inventory & Catalog Administration.
    (a) Restock existing edition_id (add_qty or qty_new, optional new_price) and notify un-notified waitlist students.
    (b) Add a new book + edition + stock (+ optional course_books link).
    """
    data = request.get_json(silent=True) or request.form.to_dict()
    edition_id = data.get("edition_id")

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            if edition_id:
                edition_id = int(edition_id)
                cursor.execute("""
                    SELECT e.edition_id, e.new_price, b.title, COALESCE(s.qty_new, 0) AS qty_new, COALESCE(s.qty_reserved, 0) AS qty_reserved
                    FROM editions e
                    JOIN books b ON e.book_id = b.book_id
                    LEFT JOIN stock s ON e.edition_id = s.edition_id
                    WHERE e.edition_id = %s;
                """, (edition_id,))
                ed = cursor.fetchone()
                if not ed:
                    return jsonify({"success": False, "error": "Edition not found."}), 404

                old_qty_new = int(ed["qty_new"])
                if "add_qty" in data and data.get("add_qty") is not None:
                    new_qty_new = old_qty_new + int(data["add_qty"])
                elif "qty_new" in data and data.get("qty_new") is not None:
                    new_qty_new = int(data["qty_new"])
                else:
                    new_qty_new = old_qty_new

                if new_qty_new < int(ed["qty_reserved"]):
                    return jsonify({"success": False, "error": "qty_new cannot be less than qty_reserved."}), 400

                if "new_price" in data and data.get("new_price") is not None:
                    new_price = float(data["new_price"])
                    if new_price <= 0:
                        return jsonify({"success": False, "error": "new_price must be positive."}), 400
                    cursor.execute("UPDATE editions SET new_price = %s WHERE edition_id = %s;", (new_price, edition_id))
                else:
                    new_price = float(ed["new_price"])

                cursor.execute("""
                    INSERT INTO stock (edition_id, qty_new, qty_reserved)
                    VALUES (%s, %s, 0)
                    ON DUPLICATE KEY UPDATE qty_new = VALUES(qty_new);
                """, (edition_id, new_qty_new))

                notified_count = 0
                if new_qty_new > old_qty_new:
                    cursor.execute("SELECT waitlist_id, student_id FROM waitlist WHERE edition_id = %s AND notified_at IS NULL;", (edition_id,))
                    waiters = cursor.fetchall()
                    for w in waiters:
                        cursor.execute("""
                            INSERT INTO notifications (user_id, message, is_read)
                            VALUES (%s, %s, FALSE);
                        """, (w["student_id"], f"Restock Alert: '{ed['title']}' is back in stock ({new_qty_new - int(ed['qty_reserved'])} available)!"))
                        cursor.execute("UPDATE waitlist SET notified_at = CURRENT_TIMESTAMP WHERE waitlist_id = %s;", (w["waitlist_id"],))
                        notified_count += 1

                conn.commit()
                return jsonify({
                    "success": True,
                    "edition_id": edition_id,
                    "qty_new": new_qty_new,
                    "new_price": new_price,
                    "waitlist_notified": notified_count,
                    "message": f"Updated inventory for '{ed['title']}' (qty_new={new_qty_new})."
                })

            # Create new book + edition + stock (+ optional course_books)
            title = (data.get("title") or "").strip()
            author = (data.get("author") or "").strip()
            edition_no = (data.get("edition_no") or data.get("edition") or "").strip()
            isbn = (data.get("isbn") or "").strip() or None
            new_price = data.get("new_price")
            qty_new = int(data.get("qty_new", 0))

            if not title or not author or not edition_no or new_price is None:
                return jsonify({"success": False, "error": "title, author, edition_no, and new_price are required to add a new edition."}), 400

            new_price = float(new_price)
            if new_price <= 0 or qty_new < 0:
                return jsonify({"success": False, "error": "new_price must be > 0 and qty_new >= 0."}), 400

            if isbn:
                cursor.execute("SELECT edition_id FROM editions WHERE isbn = %s;", (isbn,))
                if cursor.fetchone():
                    conn.rollback()
                    return jsonify({"success": False, "error": f"An edition with ISBN '{isbn}' already exists."}), 409

            cursor.execute("SELECT book_id FROM books WHERE title = %s AND author = %s;", (title, author))
            book_row = cursor.fetchone()
            if book_row:
                book_id = book_row["book_id"]
            else:
                cursor.execute("INSERT INTO books (title, author) VALUES (%s, %s);", (title, author))
                book_id = cursor.lastrowid

            cursor.execute("""
                INSERT INTO editions (book_id, isbn, edition_no, new_price)
                VALUES (%s, %s, %s, %s);
            """, (book_id, isbn, edition_no, new_price))
            new_edition_id = cursor.lastrowid

            cursor.execute("INSERT INTO stock (edition_id, qty_new, qty_reserved) VALUES (%s, %s, 0);", (new_edition_id, qty_new))

            course_id = data.get("course_id")
            if course_id:
                term = (data.get("term") or "September 2026").strip()
                expected_enrolment = int(data.get("expected_enrolment", 40))
                cursor.execute("""
                    INSERT INTO course_books (course_id, edition_id, term, expected_enrolment, is_required, confirmed_by)
                    VALUES (%s, %s, %s, %s, TRUE, %s)
                    ON DUPLICATE KEY UPDATE
                        expected_enrolment = VALUES(expected_enrolment),
                        confirmed_by = VALUES(confirmed_by),
                        confirmed_at = CURRENT_TIMESTAMP;
                """, (int(course_id), new_edition_id, term, expected_enrolment, session["user_id"]))

            conn.commit()
            return jsonify({
                "success": True,
                "edition_id": new_edition_id,
                "book_id": book_id,
                "qty_new": qty_new,
                "new_price": new_price,
                "message": f"Added '{title}' ({edition_no}) to catalog."
            }), 201
    except Exception as e:
        conn.rollback()
        return jsonify({"success": False, "error": str(e)}), 500
    finally:
        conn.close()


@admin_bp.route("/admin/dashboard", methods=["GET"])
@admin_bp.route("/api/admin/dashboard", methods=["GET"])
@role_required("owner")
def get_admin_dashboard():
    """FR-16: Executive Analytics Dashboard metrics (stock vs demand, reservations by status, revenue & commissions)."""
    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            # 1. Stock vs demand per syllabus book
            cursor.execute("""
                SELECT 
                    e.edition_id,
                    c.course_code AS courseCode,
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
                LEFT JOIN forecast_params fp ON c.programme_id = fp.programme_id
                JOIN editions e ON cb.edition_id = e.edition_id
                JOIN books b ON e.book_id = b.book_id
                LEFT JOIN stock s ON e.edition_id = s.edition_id
                ORDER BY c.course_code ASC;
            """)
            stock_vs_demand = []
            for r in cursor.fetchall():
                qty_new = int(r["qtyNew"])
                qty_res = int(r["qtyReserved"])
                used_avail = int(r["usedAvailable"])
                enrolment = int(r["enrolment"])
                buy_rate = float(r["buyRate"])
                buffer = int(r["buffer"])
                gross_demand = math.ceil(round(enrolment * buy_rate + buffer, 6))
                suggested_order = max(0, gross_demand - used_avail - qty_new)
                stock_vs_demand.append({
                    "edition_id": r["edition_id"],
                    "courseCode": r["courseCode"],
                    "title": r["title"],
                    "edition": r["edition"],
                    "qtyNew": qty_new,
                    "qtyReserved": qty_res,
                    "qtyAvailable": max(0, qty_new - qty_res),
                    "usedAvailable": used_avail,
                    "enrolment": enrolment,
                    "grossDemand": gross_demand,
                    "suggestedOrder": suggested_order,
                })

            # 2. Reservation counts by status
            cursor.execute("SELECT status, COUNT(*) AS cnt FROM reservations GROUP BY status;")
            res_counts = {"unpaid_reserved": 0, "paid_reserved": 0, "completed": 0, "cancelled": 0}
            for row in cursor.fetchall():
                res_counts[row["status"]] = int(row["cnt"])

            # 3. Revenue, refunds, commissions, payouts
            cursor.execute("SELECT txn_type, COALESCE(SUM(amount), 0) AS total FROM transactions GROUP BY txn_type;")
            txn_totals = {"payment": 0.0, "cash_settlement": 0.0, "refund": 0.0, "commission": 0.0, "payout": 0.0}
            for row in cursor.fetchall():
                txn_totals[row["txn_type"]] = float(row["total"])

            gross_turnover = round(txn_totals["payment"] + txn_totals["cash_settlement"], 2)
            net_turnover = round(gross_turnover - txn_totals["refund"], 2)

            return jsonify({
                "success": True,
                "stockVsDemand": stock_vs_demand,
                "reservationsByStatus": res_counts,
                "financials": {
                    "grossTurnover": gross_turnover,
                    "refunds": round(txn_totals["refund"], 2),
                    "netTurnover": net_turnover,
                    "totalCommission": round(txn_totals["commission"], 2),
                    "totalPayouts": round(txn_totals["payout"], 2),
                },
            })
    finally:
        conn.close()
