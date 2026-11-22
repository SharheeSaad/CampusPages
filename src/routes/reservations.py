from flask import Blueprint, request, jsonify, session
from src.db import get_db_connection
from src.services.qr_service import generate_secure_token, generate_qr_svg, generate_qr_png_base64

reservations_bp = Blueprint("reservations", __name__)

@reservations_bp.route("/bundle/reserve", methods=["POST"])
@reservations_bp.route("/api/bundle/reserve", methods=["POST"])
def reserve_bundle():
    """
    FR-03: Single-Step Semester Bundle Reservation.
    FR-07: Dual Payment Checkout Workflow (Cash / bKash / Nagad).
    FR-08: Cryptographic QR Pickup Pass Generation.
    Executes atomically in MySQL with stock reservation increments.
    """
    data = request.get_json(silent=True) or request.form.to_dict()
    programme_id = int(data.get("programme_id") or session.get("programme_id") or 1)
    semester = int(data.get("semester") or session.get("current_semester") or 4)
    payment_method = (data.get("payment_method") or "cash").lower()
    student_id = session.get("user_id") or data.get("student_user_id")

    # If student is not logged in via session, fall back to Junior Enrolled Student (user_id=4, STU2025002) for prototype demo
    if not student_id:
        student_id = 4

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

                # Increment stock reservation
                cursor.execute("""
                    UPDATE stock 
                    SET qty_reserved = qty_reserved + 1
                    WHERE edition_id = %s;
                """, (book["edition_id"],))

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

        # Generate QR presentation
        qr_svg = generate_qr_svg(qr_token)

        return jsonify({
            "success": True,
            "message": "Semester bundle reserved successfully!",
            "reservation": {
                "id": reservation_code,
                "numericId": reservation_id,
                "studentId": student_id,
                "status": initial_status,
                "paymentMethod": payment_method,
                "totalAmount": total_amount,
                "qrToken": qr_token,
                "qrSvg": qr_svg,
                "items": reserved_items
            }
        }), 201

    except Exception as e:
        conn.rollback()
        return jsonify({"success": False, "error": f"Reservation failed: {str(e)}"}), 500
    finally:
        conn.close()

@reservations_bp.route("/book/reserve", methods=["POST"])
@reservations_bp.route("/api/book/reserve", methods=["POST"])
def reserve_single_book():
    """
    Reserve an individual book (new copy from stock or verified used listing).
    Supports FR-06 (Used copy reservation) and FR-07 (Dual payment).
    """
    data = request.get_json(silent=True) or request.form.to_dict()
    edition_id = data.get("edition_id")
    is_used = bool(data.get("is_used", False))
    listing_id = data.get("listing_id")
    payment_method = (data.get("payment_method") or "cash").lower()
    student_id = session.get("user_id") or data.get("student_user_id") or 4

    if not edition_id:
        return jsonify({"success": False, "error": "Edition ID is required."}), 400

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            # 1. Determine price and verify availability
            if is_used:
                if not listing_id:
                    return jsonify({"success": False, "error": "Listing ID is required for used copy."}), 400
                cursor.execute("""
                    SELECT listing_id, approved_price, asking_price, status 
                    FROM used_listings 
                    WHERE listing_id = %s;
                """, (listing_id,))
                listing = cursor.fetchone()
                if not listing or listing["status"] != "available":
                    return jsonify({"success": False, "error": "This used listing is no longer available."}), 400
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

            # 2. Generate secure token
            qr_token = generate_secure_token(32)
            initial_status = "paid_reserved" if payment_method in ["bkash", "nagad"] else "unpaid_reserved"

            # 3. Create master reservation
            cursor.execute("""
                INSERT INTO reservations (student_id, status, payment_method, qr_token)
                VALUES (%s, %s, %s, %s);
            """, (student_id, initial_status, payment_method, qr_token))
            reservation_id = cursor.lastrowid
            reservation_code = f"RES-2026-{str(reservation_id).zfill(3)}"

            # 4. Create line item
            cursor.execute("""
                INSERT INTO reservation_items (reservation_id, edition_id, listing_id, unit_price)
                VALUES (%s, %s, %s, %s);
            """, (reservation_id, edition_id, listing_id if is_used else None, price))

            # 5. Decrement inventory availability
            if is_used:
                cursor.execute("UPDATE used_listings SET status = 'reserved' WHERE listing_id = %s;", (listing_id,))
            else:
                cursor.execute("UPDATE stock SET qty_reserved = qty_reserved + 1 WHERE edition_id = %s;", (edition_id,))

            # 6. Record payment if prepaid
            if payment_method in ["bkash", "nagad"]:
                cursor.execute("""
                    INSERT INTO transactions (reservation_id, txn_type, amount)
                    VALUES (%s, 'payment', %s);
                """, (reservation_id, price))

        conn.commit()

        qr_svg = generate_qr_svg(qr_token)
        return jsonify({
            "success": True,
            "message": "Book reservation confirmed!",
            "reservation": {
                "id": reservation_code,
                "numericId": reservation_id,
                "qrToken": qr_token,
                "qrSvg": qr_svg,
                "status": initial_status,
                "paymentMethod": payment_method,
                "totalAmount": price
            }
        }), 201
    except Exception as e:
        conn.rollback()
        return jsonify({"success": False, "error": str(e)}), 500
    finally:
        conn.close()

@reservations_bp.route("/checkout/pay", methods=["POST"])
@reservations_bp.route("/api/checkout/pay", methods=["POST"])
def checkout_pay():
    """FR-07: Settle or prepay reservation via mobile wallet (bKash/Nagad)."""
    data = request.get_json(silent=True) or request.form.to_dict()
    reservation_id = data.get("reservation_id")
    payment_method = (data.get("payment_method") or "bkash").lower()

    if not reservation_id:
        return jsonify({"success": False, "error": "Reservation ID is required."}), 400

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            # Look up reservation and calculate total amount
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

            if res["status"] == "paid_reserved":
                return jsonify({"success": False, "error": "Reservation is already prepaid."}), 400

            total_amount = float(res["total_amount"])

            # Update reservation status to paid_reserved
            cursor.execute("""
                UPDATE reservations 
                SET status = 'paid_reserved', payment_method = %s
                WHERE reservation_id = %s;
            """, (payment_method, reservation_id))

            # Record into immutable transactions ledger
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
    except Exception as e:
        conn.rollback()
        return jsonify({"success": False, "error": str(e)}), 500
    finally:
        conn.close()

@reservations_bp.route("/reservations/slip/<int:reservation_id>", methods=["GET"])
@reservations_bp.route("/api/reservations/slip/<int:reservation_id>", methods=["GET"])
def get_reservation_slip(reservation_id):
    """FR-08: Retrieve complete reservation pickup slip with scannable QR code."""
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
                    u.email AS student_email,
                    COALESCE(u.student_no, 'STU2025002') AS student_no,
                    p.code AS programme_code
                FROM reservations r
                JOIN users u ON r.student_id = u.user_id
                LEFT JOIN programmes p ON u.programme_id = p.programme_id
                WHERE r.reservation_id = %s;
            """, (reservation_id,))
            res = cursor.fetchone()

            if not res:
                return jsonify({"success": False, "error": "Pickup slip not found."}), 404

            # Fetch line items
            cursor.execute("""
                SELECT 
                    ri.item_id,
                    ri.edition_id,
                    ri.listing_id,
                    ri.unit_price AS price,
                    b.title,
                    e.edition_no AS edition,
                    COALESCE(c.course_code, 'CORE') AS course_code
                FROM reservation_items ri
                JOIN editions e ON ri.edition_id = e.edition_id
                JOIN books b ON e.book_id = b.book_id
                LEFT JOIN course_books cb ON e.edition_id = cb.edition_id
                LEFT JOIN courses c ON cb.course_id = c.course_id
                WHERE ri.reservation_id = %s;
            """, (reservation_id,))
            items = cursor.fetchall()

            total_amount = sum(float(i["price"]) for i in items)
            for i in items:
                i["price"] = float(i["price"])
                i["isUsed"] = i["listing_id"] is not None

            # Generate SVG and base64 PNG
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
def get_my_reservations():
    """Lists all active and past pickup slips for the current student."""
    student_id = session.get("user_id") or 4  # Default to student2 for demo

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
