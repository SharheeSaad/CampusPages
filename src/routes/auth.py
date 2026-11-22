from functools import wraps
from flask import Blueprint, request, jsonify, session
from werkzeug.security import check_password_hash, generate_password_hash
from src.db import get_db_connection

auth_bp = Blueprint("auth", __name__)

def login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not session.get("user_id"):
            return jsonify({"success": False, "error": "Authentication required. Please log in."}), 401
        return f(*args, **kwargs)
    return decorated_function

def role_required(*allowed_roles):
    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            if not session.get("user_id"):
                return jsonify({"success": False, "error": "Authentication required."}), 401
            role = session.get("role")
            if role not in allowed_roles:
                return jsonify({"success": False, "error": f"Forbidden: '{role}' role does not have access."}), 403
            return f(*args, **kwargs)
        return decorated_function
    return decorator

@auth_bp.route("/auth/login", methods=["POST"])
@auth_bp.route("/api/auth/login", methods=["POST"])
@auth_bp.route("/login", methods=["POST"])
def login():
    """FR-01: Authenticate users via email and password and establish role session."""
    data = request.get_json(silent=True) or request.form.to_dict()
    email = (data.get("email") or "").strip()
    password = (data.get("password") or "").strip()

    if not email or not password:
        return jsonify({"success": False, "error": "Email and password are required."}), 400

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT user_id, email, password_hash, full_name, role, student_no, programme_id, current_semester
                FROM users
                WHERE email = %s;
            """, (email,))
            user = cursor.fetchone()

        if not user or not check_password_hash(user["password_hash"], password):
            return jsonify({"success": False, "error": "Invalid email or password."}), 401

        # Establish server session
        session["user_id"] = user["user_id"]
        session["role"] = user["role"]
        session["full_name"] = user["full_name"]
        session["email"] = user["email"]
        session["student_no"] = user["student_no"]
        session["programme_id"] = user["programme_id"]
        session["current_semester"] = user["current_semester"]

        return jsonify({
            "success": True,
            "message": f"Welcome back, {user['full_name']}!",
            "user": {
                "user_id": user["user_id"],
                "email": user["email"],
                "full_name": user["full_name"],
                "role": user["role"],
                "student_no": user["student_no"],
                "programme_id": user["programme_id"],
                "current_semester": user["current_semester"]
            }
        })
    finally:
        conn.close()

@auth_bp.route("/auth/logout", methods=["GET", "POST"])
@auth_bp.route("/api/auth/logout", methods=["POST"])
@auth_bp.route("/logout", methods=["GET", "POST"])
def logout():
    """Clears user session and logs out."""
    session.clear()
    return jsonify({"success": True, "message": "Successfully logged out."})

@auth_bp.route("/api/auth/me", methods=["GET"])
def get_current_user():
    """Returns current active session profile."""
    if not session.get("user_id"):
        return jsonify({"authenticated": False, "user": None})

    return jsonify({
        "authenticated": True,
        "user": {
            "user_id": session.get("user_id"),
            "email": session.get("email"),
            "full_name": session.get("full_name"),
            "role": session.get("role"),
            "student_no": session.get("student_no"),
            "programme_id": session.get("programme_id"),
            "current_semester": session.get("current_semester")
        }
    })

@auth_bp.route("/auth/register", methods=["POST"])
@auth_bp.route("/api/auth/register", methods=["POST"])
def register():
    """FR-01: Student self-registration."""
    data = request.get_json(silent=True) or request.form.to_dict()
    email = (data.get("email") or "").strip()
    password = (data.get("password") or "").strip()
    full_name = (data.get("full_name") or "").strip()
    student_no = (data.get("student_no") or "").strip()
    programme_id = data.get("programme_id")
    current_semester = data.get("current_semester", 1)

    if not email or not password or not full_name or not student_no or not programme_id:
        return jsonify({"success": False, "error": "All fields are required for student registration."}), 400

    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            # Check unique email & student_no
            cursor.execute("SELECT user_id FROM users WHERE email = %s OR student_no = %s;", (email, student_no))
            if cursor.fetchone():
                return jsonify({"success": False, "error": "Email or student number is already registered."}), 409

            password_hash = generate_password_hash(password, method="scrypt")
            cursor.execute("""
                INSERT INTO users (email, password_hash, full_name, role, student_no, programme_id, current_semester)
                VALUES (%s, %s, %s, 'student', %s, %s, %s);
            """, (email, password_hash, full_name, student_no, programme_id, current_semester))
            user_id = cursor.lastrowid
        conn.commit()

        # Log user in directly
        session["user_id"] = user_id
        session["role"] = "student"
        session["full_name"] = full_name
        session["email"] = email
        session["student_no"] = student_no
        session["programme_id"] = programme_id
        session["current_semester"] = current_semester

        return jsonify({
            "success": True,
            "message": "Student registration successful.",
            "user": {
                "user_id": user_id,
                "email": email,
                "full_name": full_name,
                "role": "student",
                "student_no": student_no,
                "programme_id": programme_id,
                "current_semester": current_semester
            }
        }), 201
    except Exception as e:
        conn.rollback()
        return jsonify({"success": False, "error": str(e)}), 500
    finally:
        conn.close()
