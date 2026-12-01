from flask import Blueprint, request, jsonify
from src.db import get_db_connection

catalogue_bp = Blueprint("catalogue", __name__)

@catalogue_bp.route("/api/programmes", methods=["GET"])
def get_programmes():
    """Returns all accredited academic programmes with forecast parameters."""
    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT p.programme_id AS id, p.code, p.name,
                       COALESCE(fp.buy_rate, 0.650) AS buyRate,
                       COALESCE(fp.buffer, 5) AS buffer
                FROM programmes p
                LEFT JOIN forecast_params fp ON p.programme_id = fp.programme_id
                ORDER BY p.programme_id ASC;
            """)
            progs = cursor.fetchall()
            for p in progs:
                p["buyRate"] = float(p["buyRate"])
            return jsonify({"success": True, "programmes": progs})
    finally:
        conn.close()

@catalogue_bp.route("/catalogue", methods=["GET"])
@catalogue_bp.route("/api/catalogue", methods=["GET"])
def get_catalogue():
    """FR-02: Browse and filter book titles by Degree Programme, Semester Number, and Course."""
    programme_id = request.args.get("programme_id", type=int)
    semester = request.args.get("semester")

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            # Base query joining courses, course_books, editions, books, and stock
            query = """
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
                    (COALESCE(s.qty_new, 0) - COALESCE(s.qty_reserved, 0)) AS qtyAvailable,
                    cb.expected_enrolment AS enrolment,
                    cb.is_required AS isRequired,
                    cb.term,
                    COALESCE(u.full_name, 'Dr. Syllabus Instructor (FAC001)') AS confirmedBy,
                    CAST(cb.confirmed_at AS CHAR) AS confirmedAt
                FROM course_books cb
                JOIN courses c ON cb.course_id = c.course_id
                JOIN editions e ON cb.edition_id = e.edition_id
                JOIN books b ON e.book_id = b.book_id
                LEFT JOIN stock s ON e.edition_id = s.edition_id
                LEFT JOIN users u ON cb.confirmed_by = u.user_id
                WHERE 1=1
            """
            params = []
            if programme_id:
                query += " AND c.programme_id = %s"
                params.append(programme_id)
            if semester and semester != "all":
                try:
                    sem_int = int(semester)
                except (TypeError, ValueError):
                    return jsonify({"success": False, "error": "Invalid semester parameter."}), 400
                query += " AND c.semester_no = %s"
                params.append(sem_int)

            query += " ORDER BY c.semester_no ASC, c.course_code ASC;"
            cursor.execute(query, tuple(params))
            books = cursor.fetchall()

            # Attach active verified used listings to each book
            for b in books:
                b["newPrice"] = float(b["newPrice"])
                b["isRequired"] = bool(b["isRequired"])

                cursor.execute("""
                    SELECT 
                        ul.listing_id AS id,
                        ul.edition_id AS bookId,
                        ul.seller_id AS sellerId,
                        u.full_name AS sellerName,
                        COALESCE(u.student_no, 'STU2024001') AS sellerStudentId,
                        ul.declared_condition AS declaredCondition,
                        ul.condition_grade AS conditionGrade,
                        ul.asking_price AS askingPrice,
                        ul.approved_price AS approvedPrice,
                        ul.status
                    FROM used_listings ul
                    JOIN users u ON ul.seller_id = u.user_id
                    WHERE ul.edition_id = %s AND ul.status = 'available'
                    ORDER BY ul.approved_price ASC;
                """, (b["id"],))
                used = cursor.fetchall()
                for u_item in used:
                    u_item["askingPrice"] = float(u_item["askingPrice"])
                    u_item["approvedPrice"] = float(u_item["approvedPrice"]) if u_item["approvedPrice"] else None
                b["usedListings"] = used

            return jsonify({
                "success": True,
                "count": len(books),
                "books": books
            })
    finally:
        conn.close()

@catalogue_bp.route("/api/bundle", methods=["GET"])
def get_bundle_info():
    """Calculates 1-Click semester bundle package details for a specific programme and semester."""
    programme_id = request.args.get("programme_id", default=1, type=int)
    semester = request.args.get("semester", default=4, type=int)

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            # Query programme info
            cursor.execute("SELECT programme_id, code, name FROM programmes WHERE programme_id = %s;", (programme_id,))
            prog = cursor.fetchone()
            if not prog:
                return jsonify({"success": False, "error": "Programme not found."}), 404

            # Query required course books for this semester
            cursor.execute("""
                SELECT 
                    e.edition_id AS id,
                    c.course_id AS courseId,
                    c.course_code AS courseCode,
                    c.title AS courseTitle,
                    b.title,
                    b.author,
                    e.edition_no AS edition,
                    e.new_price AS newPrice,
                    COALESCE(s.qty_new, 0) AS qtyNew,
                    COALESCE(s.qty_reserved, 0) AS qtyReserved,
                    (COALESCE(s.qty_new, 0) - COALESCE(s.qty_reserved, 0)) AS qtyAvailable
                FROM course_books cb
                JOIN courses c ON cb.course_id = c.course_id
                JOIN editions e ON cb.edition_id = e.edition_id
                JOIN books b ON e.book_id = b.book_id
                LEFT JOIN stock s ON e.edition_id = s.edition_id
                WHERE c.programme_id = %s AND c.semester_no = %s AND cb.is_required = TRUE
                ORDER BY c.course_code ASC;
            """, (programme_id, semester))
            required_books = cursor.fetchall()

            total_price = 0.0
            all_in_stock = True
            for b in required_books:
                b["newPrice"] = float(b["newPrice"])
                total_price += b["newPrice"]
                if b["qtyAvailable"] < 1:
                    all_in_stock = False

            return jsonify({
                "success": True,
                "programme": prog,
                "semester": semester,
                "courseCount": len(required_books),
                "totalPrice": total_price,
                "allInStock": all_in_stock,
                "items": required_books
            })
    finally:
        conn.close()


@catalogue_bp.route("/catalogue/recommendations", methods=["GET"])
@catalogue_bp.route("/api/catalogue/recommendations", methods=["GET"])
def get_recommendations():
    """FR-10: Academic Cohort Recommendations ('Students Also Reserved') from reservation_items & cohort syllabi."""
    programme_id = request.args.get("programme_id", type=int)
    semester = request.args.get("semester", type=int)

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            # 1. Co-reserved / most reserved titles from reservation_items in the cohort
            co_query = """
                SELECT 
                    e.edition_id AS id,
                    b.title,
                    b.author,
                    e.edition_no AS edition,
                    e.isbn,
                    e.new_price AS newPrice,
                    COALESCE(
                        (SELECT c.course_code
                         FROM course_books cb
                         JOIN courses c ON cb.course_id = c.course_id
                         WHERE cb.edition_id = e.edition_id
                         LIMIT 1),
                        'CORE'
                    ) AS courseCode,
                    COUNT(ri.item_id) AS reserveCount,
                    (COALESCE(s.qty_new, 0) - COALESCE(s.qty_reserved, 0)) AS qtyAvailable
                FROM reservation_items ri
                JOIN reservations r ON ri.reservation_id = r.reservation_id
                JOIN users u ON r.student_id = u.user_id
                JOIN editions e ON ri.edition_id = e.edition_id
                JOIN books b ON e.book_id = b.book_id
                LEFT JOIN stock s ON e.edition_id = s.edition_id
                WHERE r.status <> 'cancelled'
            """
            co_params = []
            if programme_id:
                co_query += " AND u.programme_id = %s"
                co_params.append(programme_id)
            co_query += """
                GROUP BY e.edition_id, b.title, b.author, e.edition_no, e.isbn, e.new_price, s.qty_new, s.qty_reserved
                ORDER BY reserveCount DESC, e.edition_id ASC
                LIMIT 6;
            """
            cursor.execute(co_query, tuple(co_params))
            co_reserved = cursor.fetchall()
            for item in co_reserved:
                item["newPrice"] = float(item["newPrice"])
                item["reserveCount"] = int(item["reserveCount"])
                item["source"] = "co_reserved"

            # 2. Popular required titles in the same programme/semester cohort
            pop_query = """
                SELECT 
                    e.edition_id AS id,
                    b.title,
                    b.author,
                    e.edition_no AS edition,
                    e.isbn,
                    e.new_price AS newPrice,
                    c.course_code AS courseCode,
                    c.semester_no AS semester,
                    cb.expected_enrolment AS enrolment,
                    (COALESCE(s.qty_new, 0) - COALESCE(s.qty_reserved, 0)) AS qtyAvailable
                FROM course_books cb
                JOIN courses c ON cb.course_id = c.course_id
                JOIN editions e ON cb.edition_id = e.edition_id
                JOIN books b ON e.book_id = b.book_id
                LEFT JOIN stock s ON e.edition_id = s.edition_id
                WHERE cb.is_required = TRUE
            """
            pop_params = []
            if programme_id:
                pop_query += " AND c.programme_id = %s"
                pop_params.append(programme_id)
            if semester:
                pop_query += " AND c.semester_no = %s"
                pop_params.append(semester)
            pop_query += " ORDER BY cb.expected_enrolment DESC, e.edition_id ASC LIMIT 6;"
            cursor.execute(pop_query, tuple(pop_params))
            cohort_popular = cursor.fetchall()
            for item in cohort_popular:
                item["newPrice"] = float(item["newPrice"])
                item["enrolment"] = int(item["enrolment"])
                item["source"] = "cohort_required"

            # Merge deduplicated recommendations
            seen_ids = set()
            recommendations = []
            for item in co_reserved + cohort_popular:
                if item["id"] not in seen_ids:
                    seen_ids.add(item["id"])
                    recommendations.append(item)

            return jsonify({
                "success": True,
                "count": len(recommendations),
                "coReserved": co_reserved,
                "cohortPopular": cohort_popular,
                "recommendations": recommendations,
            })
    finally:
        conn.close()
