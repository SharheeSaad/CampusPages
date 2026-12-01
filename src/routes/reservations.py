import pymysql
from flask import Blueprint, request, jsonify, session
from src.db import get_db_connection
from src.routes.auth import login_required, role_required
from src.services.qr_service import generate_secure_token, generate_qr_svg, generate_qr_png_base64

reservations_bp = Blueprint("reservations", __name__)


@reservations_bp.route("/bundle/reserve", methods=["POST"])
@reservations_bp.route("/api/bundle/reserve", methods=["POST"])
@role_required("student")
def reserve_bundle():
    """
    FR-03: Single-Step Semester Bundle Reservation.
    FR-07: Dual Payment Checkout Workflow (Cash / bKash / Nagad).
    FR-08: Cryptographic QR Pickup Pass Generation.
    Executes atomically in MySQL with stock reservation increments.
    """
    data = request.get_json(silent=True) or request.form.to_dict()
    try:
        programme_id = int(data.get("programme_id") or session.get("programme_id") or 1)
        semester = int(data.get("semester") or session.get("current_semester") or 4)
    except (TypeError, ValueError):
        return jsonify({"success": False, "error": "Invalid programme_id or semester."}), 400
    payment_method = (data.get("payment_method") or "cash").lower()
    student_id = session["user_id"]

    if payment_method not in ["cash", "bkash", "nagad"]:
        return jsonify({"success": False, "error": "Invalid payment method. Must be cash, bkash, or nagad."}), 400

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            # 1. Fetch all required syllabus textbooks for this programme and semester
            cursor.execute("""
                SELECT 
                    e.edition_id,
                    e.new_price,
                    b.title,
                    e.edition_no,
                    c.course_code,
                    COALESCE(s.qty_new, 0) AS qty_new,
                    COALESCE(s.qty_reserved, 0) AS qty_reserved
                FROM course_books cb
                JOIN courses c ON cb.course_id = c.course_id
                JOIN editions e ON cb.edition_id = e.edition_id
                JOIN books b ON e.book_id = b.book_id
                LEFT JOIN stock s ON e.edition_id = s.edition_id
                WHERE c.programme_id = %s AND c.semester_no = %s AND cb.is_required = TRUE;
            """, (programme_id, semester))
            required_books = cursor.fetchall()

            if not required_books:
                return jsonify({"success": False, "error": "No required textbooks found for the specified programme and semester."}), 404

            # 2. Check stock availability for every book in the bundle
            for book in required_books:
                available = book["qty_new"] - book["qty_reserved"]
                if available < 1:
                    return jsonify({
                        "success": False,
                        "error": f"Book '{book['title']}' ({book['course_code']}) is out of stock ({available} available). Cannot complete bundle reservation."
                    }), 400

            # 3. Generate unguessable 32-char cryptographic token (FR-08)
            qr_token = generate_secure_token(32)
            initial_status = "paid_reserved" if payment_method in ["bkash", "nagad"] else "unpaid_reserved"

            # 4. Insert Master Reservation record
            cursor.execute("""
                INSERT INTO reservations (student_id, status, payment_method, qr_token)
                VALUES (%s, %s, %s, %s);
            """, (student_id, initial_status, payment_method, qr_token))
            reservation_id = cursor.lastrowid
            reservation_code = f"RES-2026-{str(reservation_id).zfill(3)}"

            total_amount = 0.0
            reserved_items = []

            # 5. Insert Line Items and allocate stock (qty_reserved + 1)
            for book in required_books:
                price = float(book["new_price"])
                total_amount += price

                cursor.execute("""
                    INSERT INTO reservation_items (reservation_id, edition_id, listing_id, unit_price)
                    VALUES (%s, %s, NULL, %s);
                """, (reservation_id, book["edition_id"], price))

                cursor.execute("""
                    UPDATE stock 
                    SET qty_reserved = qty_reserved + 1
                    WHERE edition_id = %s AND qty_reserved < qty_new;
                """, (book["edition_id"],))
                if cursor.rowcount != 1:
                    conn.rollback()
                    return jsonify({
                        "success": False,
                        "error": f"Book '{book['title']}' ({book['course_code']}) went out of stock during reservation."
                    }), 409

                reserved_items.append({
                    "edition_id": book["edition_id"],
                    "title": book["title"],
                    "edition": book["edition_no"],
                    "courseCode": book["course_code"],
                    "isUsed": False,
                    "price": price
                })

            # 6. If digital payment (bKash/Nagad), log payment entry into immutable transactions ledger (FR-07/FR-17)
            if payment_method in ["bkash", "nagad"]:
                cursor.execute("""
                    INSERT INTO transactions (reservation_id, txn_type, amount)
                    VALUES (%s, 'payment', %s);
                """, (reservation_id, total_amount))

            # 7. Create notification for the student
            cursor.execute("""
                INSERT INTO notifications (user_id, message, is_read)
                VALUES (%s, %s, FALSE);
            """, (student_id, f"Semester bundle reserved successfully! Order {reservation_code}. Show QR pass at Level 3 campus counter."))

        conn.commit()
        qr_svg = generate_qr_svg(qr_token)

        return jsonify({
            "success": True,
            "message": "Semester bundle reserved successfully!",
            "reservation": {
                "id": reservation_code,
                "numericId": reservation_id,
                "studentId": session.get("student_no") or session.get("login_id"),
                "studentName": session.get("full_name"),
                "status": initial_status,
                "paymentMethod": payment_method,
                "totalAmount": total_amount,
                "qrToken": qr_token,
                "qrSvg": qr_svg,
                "items": reserved_items
            }
        }), 201

    except pymysql.err.IntegrityError:
        conn.rollback()
        return jsonify({"success": False, "error": "Invalid or expired user/item reference. Please refresh or log in again."}), 400
    except Exception as e:
        conn.rollback()
        return jsonify({"success": False, "error": f"Reservation failed: {str(e)}"}), 500
    finally:
        conn.close()


@reservations_bp.route("/book/reserve", methods=["POST"])
@reservations_bp.route("/api/book/reserve", methods=["POST"])
@reservations_bp.route("/used/reserve", methods=["POST"])
@reservations_bp.route("/api/used/reserve", methods=["POST"])
@role_required("student")
def reserve_single_book():
    """
    Reserve an individual book (new copy from stock or verified used listing).
    Supports FR-06 (Used copy reservation) and FR-07 (Dual payment).
    """
    data = request.get_json(silent=True) or request.form.to_dict()
    edition_id = data.get("edition_id")
    listing_id = data.get("listing_id")
    if "is_used" in data:
        is_used = bool(data.get("is_used"))
    else:
        is_used = bool(listing_id)
    payment_method = (data.get("payment_method") or "cash").lower()
    student_id = session["user_id"]

    if not edition_id and not (is_used and listing_id):
        return jsonify({"success": False, "error": "Edition ID is required."}), 400

    try:
        if edition_id is not None and str(edition_id).strip() != "":
            edition_id = int(edition_id)
        if listing_id is not None and str(listing_id).strip() != "":
            listing_id = int(listing_id)
    except (TypeError, ValueError):
        return jsonify({"success": False, "error": "Invalid edition_id or listing_id."}), 400

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            if is_used:
                if not listing_id:
                    return jsonify({"success": False, "error": "Listing ID is required for used copy."}), 400
                cursor.execute("""
                    SELECT listing_id, edition_id, approved_price, asking_price, status 
                    FROM used_listings 
                    WHERE listing_id = %s;
                """, (listing_id,))
                listing = cursor.fetchone()
                if not listing or listing["status"] != "available":
                    return jsonify({"success": False, "error": "This used listing is no longer available."}), 400
                if not edition_id:
                    edition_id = listing["edition_id"]
                price = float(listing["approved_price"] or listing["asking_price"])
            else:
                cursor.execute("""
                    SELECT e.edition_id, e.new_price, COALESCE(s.qty_new, 0) AS qty_new, COALESCE(s.qty_reserved, 0) AS qty_reserved
                    FROM editions e
                    LEFT JOIN stock s ON e.edition_id = s.edition_id
                    WHERE e.edition_id = %s;
                """, (edition_id,))
                ed = cursor.fetchone()
                if not ed:
                    return jsonify({"success": False, "error": "Book edition not found."}), 404
                available = ed["qty_new"] - ed["qty_reserved"]
                if available < 1:
                    return jsonify({"success": False, "error": "This book is currently out of stock."}), 400
                price = float(ed["new_price"])

            qr_token = generate_secure_token(32)
            initial_status = "paid_reserved" if payment_method in ["bkash", "nagad"] else "unpaid_reserved"

            cursor.execute("""
                INSERT INTO reservations (student_id, status, payment_method, qr_token)
                VALUES (%s, %s, %s, %s);
            """, (student_id, initial_status, payment_method, qr_token))
            reservation_id = cursor.lastrowid
            reservation_code = f"RES-2026-{str(reservation_id).zfill(3)}"

            cursor.execute("""
                INSERT INTO reservation_items (reservation_id, edition_id, listing_id, unit_price)
                VALUES (%s, %s, %s, %s);
            """, (reservation_id, edition_id, listing_id if is_used else None, price))

            if is_used:
                # Atomic reservation guard
                cursor.execute("UPDATE used_listings SET status = 'reserved' WHERE listing_id = %s AND status = 'available';", (listing_id,))
                if cursor.rowcount != 1:
                    conn.rollback()
                    return jsonify({"success": False, "error": "Used copy was already reserved."}), 409
            else:
                cursor.execute("UPDATE stock SET qty_reserved = qty_reserved + 1 WHERE edition_id = %s AND qty_reserved < qty_new;", (edition_id,))
                if cursor.rowcount != 1:
                    conn.rollback()
                    return jsonify({"success": False, "error": "This book is currently out of stock."}), 409

            if payment_method in ["bkash", "nagad"]:
                cursor.execute("""
                    INSERT INTO transactions (reservation_id, txn_type, amount)
                    VALUES (%s, 'payment', %s);
                """, (reservation_id, price))

            cursor.execute("""
                INSERT INTO notifications (user_id, message, is_read)
                VALUES (%s, %s, FALSE);
            """, (student_id, f"Pickup pass {reservation_code} ready! Present QR at Level 3 Campus Store."))

        conn.commit()
        qr_svg = generate_qr_svg(qr_token)

        return jsonify({
            "success": True,
            "message": "Book reservation confirmed!",
            "reservation": {
                "id": reservation_code,
                "numericId": reservation_id,
                "studentId": session.get("student_no") or session.get("login_id"),
                "studentName": session.get("full_name"),
                "qrToken": qr_token,
                "qrSvg": qr_svg,
                "status": initial_status,
                "paymentMethod": payment_method,
                "totalAmount": price
            }
        }), 201
    except pymysql.err.IntegrityError:
        conn.rollback()
        return jsonify({"success": False, "error": "Invalid or expired user/item reference. Please refresh or log in again."}), 400
    except Exception as e:
        conn.rollback()
        return jsonify({"success": False, "error": str(e)}), 500
    finally:
        conn.close()


@reservations_bp.route("/checkout/pay", methods=["POST"])
@reservations_bp.route("/api/checkout/pay", methods=["POST"])
@role_required("student")
def checkout_pay():
    """FR-07: Settle or prepay reservation via mobile wallet (bKash/Nagad)."""
    data = request.get_json(silent=True) or request.form.to_dict()
    reservation_id = data.get("reservation_id")
    payment_method = (data.get("payment_method") or "bkash").lower()

    if not reservation_id:
        return jsonify({"success": False, "error": "Reservation ID is required."}), 400

    try:
        reservation_id = int(reservation_id)
    except (TypeError, ValueError):
        return jsonify({"success": False, "error": "Invalid reservation_id."}), 400

    if payment_method not in ("bkash", "nagad"):
        return jsonify({"success": False, "error": "Invalid payment method. Must be bkash or nagad."}), 400

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT r.reservation_id, r.status, r.student_id,
                       COALESCE(SUM(ri.unit_price), 0) AS total_amount
                FROM reservations r
                LEFT JOIN reservation_items ri ON r.reservation_id = ri.reservation_id
                WHERE r.reservation_id = %s
                GROUP BY r.reservation_id;
            """, (reservation_id,))
            res = cursor.fetchone()

            if not res:
                return jsonify({"success": False, "error": "Reservation not found."}), 404
            if res["student_id"] != session["user_id"]:
                return jsonify({"success": False, "error": "Forbidden."}), 403
            if res["status"] in ("completed", "cancelled"):
                return jsonify({"success": False, "error": f"Cannot pay for a reservation in '{res['status']}' state."}), 400
            if res["status"] == "paid_reserved":
                return jsonify({"success": False, "error": "Reservation is already prepaid."}), 400

            total_amount = float(res["total_amount"])

            cursor.execute("""
                UPDATE reservations 
                SET status = 'paid_reserved', payment_method = %s
                WHERE reservation_id = %s;
            """, (payment_method, reservation_id))

            cursor.execute("""
                INSERT INTO transactions (reservation_id, txn_type, amount)
                VALUES (%s, 'payment', %s);
            """, (reservation_id, total_amount))

        conn.commit()
        return jsonify({
            "success": True,
            "message": f"Prepayment of BDT {total_amount:,.2f} recorded via {payment_method.upper()}.",
            "reservation_id": reservation_id,
            "status": "paid_reserved"
        })
    except pymysql.err.IntegrityError:
        conn.rollback()
        return jsonify({"success": False, "error": "Invalid or expired user/item reference. Please refresh or log in again."}), 400
    except Exception as e:
        conn.rollback()
        return jsonify({"success": False, "error": str(e)}), 500
    finally:
        conn.close()


@reservations_bp.route("/reservations/cancel", methods=["POST"])
@reservations_bp.route("/api/reservations/cancel", methods=["POST"])
@role_required("student")
def cancel_reservation():
    """FR-09: Cancel an active reservation, release stock/used listings, and log refund if prepaid."""
    data = request.get_json(silent=True) or request.form.to_dict()
    reservation_id = data.get("reservation_id")
    if not reservation_id:
        return jsonify({"success": False, "error": "Reservation ID is required."}), 400
    try:
        reservation_id = int(reservation_id)
    except (TypeError, ValueError):
        return jsonify({"success": False, "error": "Invalid reservation_id."}), 400

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT reservation_id, student_id, status
                FROM reservations
                WHERE reservation_id = %s;
            """, (reservation_id,))
            res = cursor.fetchone()
            if not res:
                return jsonify({"success": False, "error": "Reservation not found."}), 404
            if res["student_id"] != session["user_id"]:
                return jsonify({"success": False, "error": "Forbidden."}), 403
            if res["status"] in ["completed", "cancelled"]:
                return jsonify({"success": False, "error": f"Cannot cancel reservation in '{res['status']}' state."}), 400

            cursor.execute("SELECT edition_id, listing_id, unit_price FROM reservation_items WHERE reservation_id = %s;", (reservation_id,))
            items = cursor.fetchall()
            total_amount = sum(float(i["unit_price"]) for i in items)

            for item in items:
                if item["listing_id"]:
                    cursor.execute("UPDATE used_listings SET status = 'available' WHERE listing_id = %s;", (item["listing_id"],))
                else:
                    cursor.execute("UPDATE stock SET qty_reserved = GREATEST(0, qty_reserved - 1) WHERE edition_id = %s;", (item["edition_id"],))

            was_paid = res["status"] == "paid_reserved"
            cursor.execute("UPDATE reservations SET status = 'cancelled' WHERE reservation_id = %s;", (reservation_id,))

            if was_paid and total_amount > 0:
                cursor.execute("INSERT INTO transactions (reservation_id, txn_type, amount) VALUES (%s, 'refund', %s);", (reservation_id, total_amount))

            cursor.execute("""
                INSERT INTO notifications (user_id, message, is_read)
                VALUES (%s, %s, FALSE);
            """, (session["user_id"], f"Reservation RES-2026-{str(reservation_id).zfill(3)} cancelled.{' Refund recorded.' if was_paid else ''}"))

        conn.commit()
        return jsonify({"success": True, "message": "Reservation cancelled.", "refunded": was_paid})
    except pymysql.err.IntegrityError:
        conn.rollback()
        return jsonify({"success": False, "error": "Invalid or expired user/item reference. Please refresh or log in again."}), 400
    except Exception as e:
        conn.rollback()
        return jsonify({"success": False, "error": str(e)}), 500
    finally:
        conn.close()


@reservations_bp.route("/reservations/slip/<int:reservation_id>", methods=["GET"])
@reservations_bp.route("/api/reservations/slip/<int:reservation_id>", methods=["GET"])
@login_required
def get_reservation_slip(reservation_id):
    """FR-08: Retrieve complete reservation pickup slip with scannable QR code."""
    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT 
                    r.reservation_id,
                    r.student_id,
                    r.status,
                    r.payment_method,
                    r.qr_token,
                    CAST(r.created_at AS CHAR) AS created_at,
                    u.full_name AS student_name,
                    u.email AS student_email,
                    COALESCE(u.student_no, u.login_id) AS student_no,
                    p.code AS programme_code
                FROM reservations r
                JOIN users u ON r.student_id = u.user_id
                LEFT JOIN programmes p ON u.programme_id = p.programme_id
                WHERE r.reservation_id = %s;
            """, (reservation_id,))
            res = cursor.fetchone()

            if not res:
                return jsonify({"success": False, "error": "Pickup slip not found."}), 404
            if session.get("role") == "student" and res["student_id"] != session["user_id"]:
                return jsonify({"success": False, "error": "Forbidden."}), 403

            cursor.execute("""
                SELECT 
                    ri.item_id,
                    ri.edition_id,
                    ri.listing_id,
                    ri.unit_price AS price,
                    b.title,
                    e.edition_no AS edition,
                    COALESCE(
                        (SELECT c.course_code
                         FROM course_books cb
                         JOIN courses c ON cb.course_id = c.course_id
                         WHERE cb.edition_id = e.edition_id
                         LIMIT 1),
                        'CORE'
                    ) AS course_code
                FROM reservation_items ri
                JOIN editions e ON ri.edition_id = e.edition_id
                JOIN books b ON e.book_id = b.book_id
                WHERE ri.reservation_id = %s;
            """, (reservation_id,))
            items = cursor.fetchall()

            total_amount = sum(float(i["price"]) for i in items)
            for i in items:
                i["price"] = float(i["price"])
                i["isUsed"] = i["listing_id"] is not None

            qr_svg = generate_qr_svg(res["qr_token"])
            qr_png = generate_qr_png_base64(res["qr_token"])
            res_code = f"RES-2026-{str(res['reservation_id']).zfill(3)}"

            return jsonify({
                "success": True,
                "slip": {
                    "reservationId": res["reservation_id"],
                    "reservationCode": res_code,
                    "status": res["status"],
                    "paymentMethod": res["payment_method"],
                    "qrToken": res["qr_token"],
                    "qrSvg": qr_svg,
                    "qrPng": qr_png,
                    "createdAt": res["created_at"],
                    "studentName": res["student_name"],
                    "studentEmail": res["student_email"],
                    "studentNo": res["student_no"],
                    "programmeCode": res["programme_code"],
                    "totalAmount": total_amount,
                    "items": items
                }
            })
    finally:
        conn.close()


@reservations_bp.route("/api/reservations/my", methods=["GET"])
@role_required("student")
def get_my_reservations():
    """Lists all active and past pickup slips for the current student."""
    student_id = session["user_id"]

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
                    COALESCE(SUM(ri.unit_price), 0) AS total_amount,
                    COUNT(ri.item_id) AS item_count
                FROM reservations r
                LEFT JOIN reservation_items ri ON r.reservation_id = ri.reservation_id
                WHERE r.student_id = %s
                GROUP BY r.reservation_id
                ORDER BY r.reservation_id DESC;
            """, (student_id,))
            slips = cursor.fetchall()

            for s in slips:
                s["reservationCode"] = f"RES-2026-{str(s['reservation_id']).zfill(3)}"
                s["totalAmount"] = float(s["total_amount"])

            return jsonify({"success": True, "reservations": slips})
    finally:
        conn.close()


@reservations_bp.route("/waitlist/join", methods=["POST"])
@reservations_bp.route("/api/waitlist/join", methods=["POST"])
@role_required("student")
def join_waitlist():
    """FR-04: Join waitlist for an out-of-stock textbook edition."""
    data = request.get_json(silent=True) or request.form.to_dict()
    edition_id = data.get("edition_id")
    student_id = session["user_id"]

    if not edition_id:
        return jsonify({"success": False, "error": "Edition ID is required."}), 400

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("SELECT waitlist_id FROM waitlist WHERE student_id = %s AND edition_id = %s;", (student_id, edition_id))
            if cursor.fetchone():
                return jsonify({"success": False, "error": "You are already on the waitlist for this textbook."}), 409

            cursor.execute("INSERT INTO waitlist (student_id, edition_id) VALUES (%s, %s);", (student_id, edition_id))
            waitlist_id = cursor.lastrowid

            cursor.execute("""
                SELECT b.title FROM editions e JOIN books b ON e.book_id = b.book_id WHERE e.edition_id = %s;
            """, (edition_id,))
            book = cursor.fetchone()
            title = book["title"] if book else "Textbook"

            cursor.execute("""
                INSERT INTO notifications (user_id, message, is_read)
                VALUES (%s, %s, FALSE);
            """, (student_id, f"Waitlist confirmed for '{title}'. We will notify you upon restock or used intake."))

        conn.commit()
        return jsonify({"success": True, "waitlist_id": waitlist_id, "message": "Added to restock waitlist!"}), 201
    except pymysql.err.IntegrityError:
        conn.rollback()
        return jsonify({"success": False, "error": "Invalid or expired user/item reference. Please refresh or log in again."}), 400
    except Exception as e:
        conn.rollback()
        return jsonify({"success": False, "error": str(e)}), 500
    finally:
        conn.close()


@reservations_bp.route("/used/list", methods=["POST"])
@reservations_bp.route("/api/used/list", methods=["POST"])
@role_required("student")
def submit_used_listing():
    """FR-05: Senior student submits a used textbook listing for counter inspection."""
    data = request.get_json(silent=True) or request.form.to_dict()
    edition_id = data.get("edition_id")
    declared_condition = (data.get("declared_condition") or "good").lower()
    asking_price = data.get("asking_price")
    seller_id = session["user_id"]

    # Map UI 'like_new' -> schema 'good' if needed (schema ENUM is 'good', 'fair', 'acceptable')
    if declared_condition == "like_new":
        declared_condition = "good"

    if declared_condition not in ["good", "fair", "acceptable"]:
        return jsonify({"success": False, "error": "Invalid condition. Choose good, fair, or acceptable."}), 400

    try:
        asking_price = float(asking_price)
        if asking_price <= 0:
            raise ValueError()
    except (TypeError, ValueError):
        return jsonify({"success": False, "error": "Asking price must be a positive number."}), 400

    if not edition_id:
        return jsonify({"success": False, "error": "Course book edition is required."}), 400

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT e.edition_id, b.title
                FROM editions e
                JOIN books b ON e.book_id = b.book_id
                WHERE e.edition_id = %s;
            """, (edition_id,))
            ed = cursor.fetchone()
            if not ed:
                return jsonify({"success": False, "error": "Selected textbook edition not found."}), 404

            cursor.execute("""
                INSERT INTO used_listings (seller_id, edition_id, declared_condition, asking_price, status)
                VALUES (%s, %s, %s, %s, 'pending_inspection');
            """, (seller_id, edition_id, declared_condition, asking_price))
            listing_id = cursor.lastrowid

            cursor.execute("""
                INSERT INTO notifications (user_id, message, is_read)
                VALUES (%s, %s, FALSE);
            """, (seller_id, f"Used listing #LST-{listing_id} for '{ed['title']}' submitted. Drop off at Level 3 counter for grading."))

        conn.commit()
        return jsonify({
            "success": True,
            "listing_id": listing_id,
            "message": "Book submitted for physical inspection at Level 3 counter."
        }), 201
    except pymysql.err.IntegrityError:
        conn.rollback()
        return jsonify({"success": False, "error": "Invalid or expired user/item reference. Please refresh or log in again."}), 400
    except Exception as e:
        conn.rollback()
        return jsonify({"success": False, "error": str(e)}), 500
    finally:
        conn.close()


@reservations_bp.route("/api/notifications/read", methods=["POST"])
@login_required
def mark_notifications_read():
    """Marks all notifications for the current user (or all for owner) as read in MySQL."""
    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            if session.get("role") == "owner":
                cursor.execute("UPDATE notifications SET is_read = TRUE;")
            else:
                cursor.execute("UPDATE notifications SET is_read = TRUE WHERE user_id = %s;", (session["user_id"],))
        conn.commit()
        return jsonify({"success": True})
    finally:
        conn.close()
