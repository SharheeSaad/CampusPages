import re
from functools import wraps
from flask import Blueprint, request, jsonify, session, render_template, redirect, url_for
from werkzeug.security import check_password_hash, generate_password_hash
from src.db import get_db_connection

auth_bp = Blueprint("auth", __name__)

STUDENT_ID_RE = re.compile(r"^170\d{1,7}$")
FACULTY_ID_RE = re.compile(r"^180\d{1,7}$")


def sync_session_user():
    """
    Verifies that session['user_id'] still exists in MySQL users table.
    If DB was reset (e.g. init_database()), re-links by login_id or re-provisions
    valid 170... student / 180... faculty accounts so FK constraints never fail.
    """
    user_id = session.get("user_id")
    login_id = (session.get("login_id") or "").strip()
    if not user_id or not login_id:
        session.clear()
        return False

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT user_id, login_id, email, full_name, role, student_no, programme_id, current_semester
                FROM users
                WHERE user_id = %s AND login_id = %s;
            """, (user_id, login_id))
            user = cursor.fetchone()
            if user:
                return True

            # Fallback 1: look up by login_id (user_id may have changed after DB reseed)
            cursor.execute("""
                SELECT user_id, login_id, email, full_name, role, student_no, programme_id, current_semester
                FROM users
                WHERE login_id = %s;
            """, (login_id,))
            user = cursor.fetchone()
            if user:
                _set_user_session(user)
                return True

            # Fallback 2: auto-reprovision valid 170... student or 180... faculty account
            if STUDENT_ID_RE.fullmatch(login_id):
                role = "student"
                email = f"{login_id}@student.campuspages.test"
                full_name = f"Student {login_id}"
                student_no = login_id
                programme_id = session.get("programme_id") or 1
                current_semester = session.get("current_semester") or 4
            elif FACULTY_ID_RE.fullmatch(login_id):
                role = "instructor"
                email = f"{login_id}@faculty.campuspages.test"
                full_name = f"Faculty {login_id}"
                student_no = None
                programme_id = None
                current_semester = None
            else:
                session.clear()
                return False

            password_hash = generate_password_hash("123", method="scrypt")
            cursor.execute("""
                INSERT INTO users (login_id, email, password_hash, full_name, role, student_no, programme_id, current_semester)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s);
            """, (login_id, email, password_hash, full_name, role, student_no, programme_id, current_semester))
            new_user_id = cursor.lastrowid
            conn.commit()

            _set_user_session({
                "user_id": new_user_id,
                "login_id": login_id,
                "email": email,
                "full_name": full_name,
                "role": role,
                "student_no": student_no,
                "programme_id": programme_id,
                "current_semester": current_semester,
            })
            return True
    finally:
        conn.close()


def login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not session.get("user_id") or not sync_session_user():
            return jsonify({"success": False, "error": "Authentication required. Please log in."}), 401
        return f(*args, **kwargs)
    return decorated_function


def role_required(*allowed_roles):
    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            if not session.get("user_id") or not sync_session_user():
                return jsonify({"success": False, "error": "Authentication required."}), 401
            role = session.get("role")
            if role not in allowed_roles:
                return jsonify({"success": False, "error": f"Forbidden: '{role}' role does not have access."}), 403
            return f(*args, **kwargs)
        return decorated_function
    return decorator


def _set_user_session(user):
    session["user_id"] = user["user_id"]
    session["login_id"] = user["login_id"]
    session["role"] = user["role"]
    session["full_name"] = user["full_name"]
    session["email"] = user["email"]
    session["student_no"] = user["student_no"]
    session["programme_id"] = user["programme_id"]
    session["current_semester"] = user["current_semester"]


def _format_user_payload(user):
    return {
        "user_id": user["user_id"],
        "login_id": user["login_id"],
        "email": user["email"],
        "full_name": user["full_name"],
        "role": user["role"],
        "student_no": user["student_no"],
        "programme_id": user["programme_id"],
        "current_semester": user["current_semester"],
    }


@auth_bp.route("/login", methods=["GET"])
def login_page():
    """Renders the dedicated login screen, or redirects authenticated users."""
    if session.get("user_id"):
        if session.get("role") == "owner":
            return redirect(url_for("admin_page"))
        return redirect(url_for("index"))
    return render_template("login.html")


@auth_bp.route("/login", methods=["POST"])
@auth_bp.route("/auth/login", methods=["POST"])
@auth_bp.route("/api/auth/login", methods=["POST"])
def login():
    """
    FR-01: Authenticate users via Login ID and password:
    - Student: first 3 digits '170', digits only, max 10 digits, password '123'
    - Faculty: first 3 digits '180', digits only, max 10 digits, password '123'
    - Admin:   login_id 'admin', password 'admin'
    Auto-provisions valid new 170/180 accounts into MySQL users table on first login.
    """
    data = request.get_json(silent=True) or request.form.to_dict()
    login_id = (data.get("login_id") or data.get("email") or "").strip()
    password = (data.get("password") or "").strip()

    if not login_id or not password:
        return jsonify({"success": False, "error": "Login ID and password are required."}), 400

    # Determine expected role and rule-check format + password
    normalized_id = login_id.lower() if login_id.lower() == "admin" else login_id
    if normalized_id == "admin":
        expected_role = "owner"
        expected_password = "admin"
    elif STUDENT_ID_RE.fullmatch(login_id):
        expected_role = "student"
        expected_password = "123"
    elif FACULTY_ID_RE.fullmatch(login_id):
        expected_role = "instructor"
        expected_password = "123"
    else:
        return jsonify({
            "success": False,
            "error": "Invalid Login ID format. Use a Student ID (170..., max 10 digits), Faculty ID (180..., max 10 digits), or 'admin'."
        }), 401

    if password != expected_password:
        return jsonify({"success": False, "error": "Invalid Login ID or password."}), 401

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT user_id, login_id, email, password_hash, full_name, role, student_no, programme_id, current_semester
                FROM users
                WHERE login_id = %s;
            """, (normalized_id,))
            user = cursor.fetchone()

            if user:
                if not check_password_hash(user["password_hash"], password):
                    return jsonify({"success": False, "error": "Invalid Login ID or password."}), 401
            else:
                # Auto-provision valid 170xxxxxxx or 180xxxxxxx user into MySQL on first login
                password_hash = generate_password_hash(password, method="scrypt")
                if expected_role == "student":
                    email = f"{normalized_id}@student.campuspages.test"
                    full_name = f"Student {normalized_id}"
                    student_no = normalized_id
                    programme_id = 1
                    current_semester = 4
                else:
                    email = f"{normalized_id}@faculty.campuspages.test"
                    full_name = f"Faculty {normalized_id}"
                    student_no = None
                    programme_id = None
                    current_semester = None

                cursor.execute("""
                    INSERT INTO users (login_id, email, password_hash, full_name, role, student_no, programme_id, current_semester)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s);
                """, (normalized_id, email, password_hash, full_name, expected_role, student_no, programme_id, current_semester))
                user_id = cursor.lastrowid
                conn.commit()

                user = {
                    "user_id": user_id,
                    "login_id": normalized_id,
                    "email": email,
                    "full_name": full_name,
                    "role": expected_role,
                    "student_no": student_no,
                    "programme_id": programme_id,
                    "current_semester": current_semester,
                }

        _set_user_session(user)
        redirect_url = "/admin" if user["role"] == "owner" else "/"

        return jsonify({
            "success": True,
            "message": f"Welcome, {user['full_name']}!",
            "redirect_url": redirect_url,
            "user": _format_user_payload(user),
        })
    except Exception as e:
        conn.rollback()
        return jsonify({"success": False, "error": f"Login error: {str(e)}"}), 500
    finally:
        conn.close()


@auth_bp.route("/logout", methods=["GET", "POST"])
@auth_bp.route("/auth/logout", methods=["GET", "POST"])
@auth_bp.route("/api/auth/logout", methods=["POST"])
def logout():
    """Clears user session and redirects browser navigation or returns JSON."""
    session.clear()
    if request.method == "GET" and not request.is_json:
        return redirect(url_for("auth.login_page"))
    return jsonify({"success": True, "message": "Successfully logged out.", "redirect_url": "/login"})


@auth_bp.route("/api/auth/me", methods=["GET"])
def get_current_user():
    """Returns current active session profile."""
    if not session.get("user_id"):
        return jsonify({"authenticated": False, "user": None}), 401

    return jsonify({
        "authenticated": True,
        "user": {
            "user_id": session.get("user_id"),
            "login_id": session.get("login_id"),
            "email": session.get("email"),
            "full_name": session.get("full_name"),
            "role": session.get("role"),
            "student_no": session.get("student_no"),
            "programme_id": session.get("programme_id"),
            "current_semester": session.get("current_semester"),
        }
    })
