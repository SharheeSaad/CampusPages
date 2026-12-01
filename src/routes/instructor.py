from flask import Blueprint, request, jsonify, session
from src.db import get_db_connection
from src.routes.auth import role_required

instructor_bp = Blueprint("instructor", __name__)


@instructor_bp.route("/instructor/booklist", methods=["POST"])
@instructor_bp.route("/api/instructor/booklist", methods=["POST"])
@role_required("instructor")
def submit_booklist():
    """FR-11: Submit and confirm required course textbook edition and projected enrolment."""
    data = request.get_json(silent=True) or request.form.to_dict()
    course_id = data.get("course_id")
    title = (data.get("title") or "").strip()
    author = (data.get("author") or "").strip()
    edition = (data.get("edition") or "").strip()
    isbn = (data.get("isbn") or "").strip() or None
    term = (data.get("term") or "September 2026").strip()
    expected_enrolment = data.get("expected_enrolment", 45)
    new_price = data.get("new_price", 1900.00)

    if not course_id or not title or not author or not edition:
        return jsonify({"success": False, "error": "Course, book title, author, and edition are required."}), 400

    try:
        course_id = int(course_id)
        expected_enrolment = int(expected_enrolment)
        new_price = float(new_price)
        if expected_enrolment < 0 or new_price <= 0:
            raise ValueError()
    except (TypeError, ValueError):
        return jsonify({"success": False, "error": "Invalid numeric inputs for enrolment or price."}), 400

    instructor_id = session["user_id"]

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("SELECT course_id, course_code FROM courses WHERE course_id = %s;", (course_id,))
            course = cursor.fetchone()
            if not course:
                return jsonify({"success": False, "error": "Course not found."}), 404

            # 1. Find or create book
            cursor.execute("SELECT book_id FROM books WHERE title = %s AND author = %s;", (title, author))
            book_row = cursor.fetchone()
            if book_row:
                book_id = book_row["book_id"]
            else:
                cursor.execute("INSERT INTO books (title, author) VALUES (%s, %s);", (title, author))
                book_id = cursor.lastrowid

            # 2. Find or create edition (handle unique ISBN cleanly)
            edition_row = None
            if isbn:
                cursor.execute("SELECT edition_id, book_id FROM editions WHERE isbn = %s;", (isbn,))
                edition_row = cursor.fetchone()
                if edition_row and edition_row["book_id"] != book_id:
                    conn.rollback()
                    return jsonify({"success": False, "error": "ISBN already registered to another textbook."}), 409
            if not edition_row:
                cursor.execute("SELECT edition_id FROM editions WHERE book_id = %s AND edition_no = %s;", (book_id, edition))
                edition_row = cursor.fetchone()

            if edition_row:
                edition_id = edition_row["edition_id"]
            else:
                cursor.execute("""
                    INSERT INTO editions (book_id, isbn, edition_no, new_price)
                    VALUES (%s, %s, %s, %s);
                """, (book_id, isbn, edition, new_price))
                edition_id = cursor.lastrowid

                # Ensure 1:1 stock row exists
                cursor.execute("INSERT INTO stock (edition_id, qty_new, qty_reserved) VALUES (%s, 0, 0);", (edition_id,))

            # 3. Upsert course_books adoption
            cursor.execute("""
                INSERT INTO course_books (course_id, edition_id, term, expected_enrolment, is_required, confirmed_by, confirmed_at)
                VALUES (%s, %s, %s, %s, TRUE, %s, CURRENT_TIMESTAMP)
                ON DUPLICATE KEY UPDATE
                    expected_enrolment = VALUES(expected_enrolment),
                    confirmed_by = VALUES(confirmed_by),
                    confirmed_at = CURRENT_TIMESTAMP;
            """, (course_id, edition_id, term, expected_enrolment, instructor_id))

            cursor.execute("""
                INSERT INTO notifications (user_id, message, is_read)
                VALUES (%s, %s, FALSE);
            """, (instructor_id, f"Syllabus locked for {course['course_code']}: '{title}' ({edition}). Forecast updated."))

        conn.commit()
        return jsonify({
            "success": True,
            "edition_id": edition_id,
            "message": f"Syllabus adoption locked for {course['course_code']}."
        }), 201
    except Exception as e:
        conn.rollback()
        return jsonify({"success": False, "error": f"Failed to submit syllabus: {str(e)}"}), 500
    finally:
        conn.close()
