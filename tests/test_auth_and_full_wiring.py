import unittest
from src.app import app
from src.db import get_db_connection, init_database


class TestAuthRoleSeparationAndFullWiring(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        init_database()
        cls.app = app
        cls.app.config["TESTING"] = True

    def setUp(self):
        self.client = self.app.test_client()

    # ------------------------------------------------------------------
    # 1. Authentication Pattern Rules & Auto-Provisioning
    # ------------------------------------------------------------------
    def test_auth_student_auto_provision(self):
        """New student ID starting with 170 (max 10 digits) + pass '123' auto-provisions in MySQL."""
        res = self.client.post("/api/auth/login", json={"login_id": "1702400203", "password": "123"})
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(data["success"])
        self.assertEqual(data["user"]["role"], "student")
        self.assertEqual(data["redirect_url"], "/")

        conn = get_db_connection()
        with conn.cursor() as cur:
            cur.execute("SELECT role, student_no FROM users WHERE login_id = '1702400203';")
            row = cur.fetchone()
            self.assertIsNotNone(row)
            self.assertEqual(row["role"], "student")
            self.assertEqual(row["student_no"], "1702400203")
        conn.close()

    def test_auth_faculty_auto_provision(self):
        """New faculty ID starting with 180 (max 10 digits) + pass '123' auto-provisions in MySQL."""
        res = self.client.post("/api/auth/login", json={"login_id": "18099887", "password": "123"})
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(data["success"])
        self.assertEqual(data["user"]["role"], "instructor")
        self.assertEqual(data["redirect_url"], "/")

    def test_auth_admin_login(self):
        """Admin login_id 'admin' + password 'admin' logs in as owner and redirects to /admin."""
        res = self.client.post("/api/auth/login", json={"login_id": "admin", "password": "admin"})
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(data["success"])
        self.assertEqual(data["user"]["role"], "owner")
        self.assertEqual(data["redirect_url"], "/admin")

    def test_auth_rejects_invalid_ids_and_passwords(self):
        """Rejects invalid prefix, >10 digits, 3-digit prefix alone, non-digits, and wrong passwords."""
        invalid_cases = [
            ("1901234567", "123"),   # wrong prefix
            ("170", "123"),          # missing remaining digits
            ("17012345678", "123"),  # 11 digits (> max 10)
            ("18012345678", "123"),  # 11 digits (> max 10)
            ("1702400abc", "123"),   # non-digit chars
            ("1702500002", "admin"), # wrong password for student
            ("1800001", "admin"),    # wrong password for faculty
            ("admin", "123"),        # wrong password for admin
        ]
        for login_id, pwd in invalid_cases:
            res = self.client.post("/api/auth/login", json={"login_id": login_id, "password": pwd})
            self.assertEqual(res.status_code, 401, f"Expected 401 for {login_id}/{pwd}")

    # ------------------------------------------------------------------
    # 2. Separate Admin Window, View Isolation & RBAC
    # ------------------------------------------------------------------
    def test_unauthenticated_redirects_to_login(self):
        res_home = self.client.get("/")
        self.assertEqual(res_home.status_code, 302)
        self.assertIn("/login", res_home.location)

        res_admin = self.client.get("/admin")
        self.assertEqual(res_admin.status_code, 302)
        self.assertIn("/login", res_admin.location)

        res_login = self.client.get("/login")
        self.assertEqual(res_login.status_code, 200)
        html = res_login.get_data(as_text=True)
        self.assertIn("bg-red-600", html)

    def test_student_isolated_from_faculty_and_admin(self):
        self.client.post("/api/auth/login", json={"login_id": "1702500002", "password": "123"})

        home = self.client.get("/")
        self.assertEqual(home.status_code, 200)
        html = home.get_data(as_text=True)
        self.assertIn('id="view-student"', html)
        self.assertNotIn('id="view-instructor"', html)
        self.assertNotIn('id="view-owner"', html)
        self.assertNotIn("switchRole", html)
        self.assertNotIn("blue-", html)

        # Student cannot open /admin or call admin/faculty APIs
        admin_page = self.client.get("/admin")
        self.assertEqual(admin_page.status_code, 302)
        self.assertEqual(self.client.post("/api/admin/forecast/params", json={"buy_rate": 0.5, "buffer": 2}).status_code, 403)
        self.assertEqual(self.client.post("/api/instructor/booklist", json={"course_id": 5}).status_code, 403)

    def test_faculty_isolated_from_student_and_admin(self):
        self.client.post("/api/auth/login", json={"login_id": "1800001", "password": "123"})

        home = self.client.get("/")
        self.assertEqual(home.status_code, 200)
        html = home.get_data(as_text=True)
        self.assertIn('id="view-instructor"', html)
        self.assertNotIn('id="view-student"', html)
        self.assertNotIn('id="view-owner"', html)

        admin_page = self.client.get("/admin")
        self.assertEqual(admin_page.status_code, 302)
        self.assertEqual(self.client.post("/api/bundle/reserve", json={"programme_id": 1, "semester": 4}).status_code, 403)

    def test_admin_dedicated_window_and_redirect(self):
        self.client.post("/api/auth/login", json={"login_id": "admin", "password": "admin"})

        # Admin visiting / is redirected to dedicated /admin window
        home = self.client.get("/")
        self.assertEqual(home.status_code, 302)
        self.assertIn("/admin", home.location)

        admin_page = self.client.get("/admin")
        self.assertEqual(admin_page.status_code, 200)
        html = admin_page.get_data(as_text=True)
        self.assertIn('id="view-owner"', html)
        self.assertNotIn('id="view-student"', html)
        self.assertNotIn('id="view-instructor"', html)
        self.assertNotIn("blue-", html)

    # ------------------------------------------------------------------
    # 3. Full End-to-End MySQL Wiring Across All Roles
    # ------------------------------------------------------------------
    def test_full_end_to_end_mysql_workflows(self):
        # A. Faculty submits new textbook adoption -> persisted in MySQL
        self.client.post("/api/auth/login", json={"login_id": "1800001", "password": "123"})
        fac_res = self.client.post("/api/instructor/booklist", json={
            "course_id": 5,
            "title": "Clean Architecture",
            "author": "Robert C. Martin",
            "edition": "1st Edition",
            "isbn": "978-0134494166",
            "term": "September 2026",
            "expected_enrolment": 50,
            "new_price": 2200,
        })
        self.assertEqual(fac_res.status_code, 201)
        new_edition_id = fac_res.get_json()["edition_id"]

        # B. Student joins waitlist on out-of-stock book (edition 4) & submits used book for resale
        self.client.post("/api/auth/login", json={"login_id": "1702400001", "password": "123"})
        wl_res = self.client.post("/api/waitlist/join", json={"edition_id": new_edition_id})
        self.assertEqual(wl_res.status_code, 201)

        sell_res = self.client.post("/api/used/list", json={
            "edition_id": new_edition_id,
            "declared_condition": "good",
            "asking_price": 1200,
        })
        self.assertEqual(sell_res.status_code, 201)
        new_listing_id = sell_res.get_json()["listing_id"]

        # C. Admin updates forecast params, approves used listing (notifying waitlist), adds & deletes programme, updates semesters
        self.client.post("/api/auth/login", json={"login_id": "admin", "password": "admin"})

        fp_res = self.client.post("/api/admin/forecast/params", json={"buy_rate": 0.75, "buffer": 8})
        self.assertEqual(fp_res.status_code, 200)

        intake_res = self.client.post("/api/admin/used/verify", json={
            "listing_id": new_listing_id,
            "action": "approve",
            "condition_grade": "like_new",
            "approved_price": 1150,
        })
        self.assertEqual(intake_res.status_code, 200)
        self.assertEqual(intake_res.get_json()["status"], "available")

        sem_res = self.client.post("/api/admin/semesters", json={"total_semesters": 8})
        self.assertEqual(sem_res.status_code, 200)

        prog_res = self.client.post("/api/admin/programmes", json={
            "code": "BSE",
            "name": "BSc (Hons) Software Engineering",
            "buy_rate": 0.70,
            "buffer": 4,
        })
        self.assertEqual(prog_res.status_code, 201)
        new_prog_id = prog_res.get_json()["programme"]["id"]

        del_prog = self.client.delete(f"/api/admin/programmes/{new_prog_id}")
        self.assertEqual(del_prog.status_code, 200)

        # D. Admin verifies & completes cash pickup for Reservation #1 (qr_token = oGoqycNl5zbLiPk9oCswKEZC7AelYNvJ)
        verify_res = self.client.post("/api/admin/pickup/verify", json={"qr_token": "oGoqycNl5zbLiPk9oCswKEZC7AelYNvJ"})
        self.assertEqual(verify_res.status_code, 200)
        self.assertEqual(verify_res.get_json()["reservation"]["status"], "unpaid_reserved")

        complete_res = self.client.post("/api/admin/pickup/complete", json={"qr_token": "oGoqycNl5zbLiPk9oCswKEZC7AelYNvJ"})
        self.assertEqual(complete_res.status_code, 200)
        self.assertEqual(complete_res.get_json()["status"], "completed")
        self.assertGreater(complete_res.get_json()["cash_collected"], 0)

        # Verify MySQL state reflects all changes
        conn = get_db_connection()
        with conn.cursor() as cur:
            cur.execute("SELECT status FROM reservations WHERE reservation_id = 1;")
            self.assertEqual(cur.fetchone()["status"], "completed")
            cur.execute("SELECT notified_at FROM waitlist WHERE edition_id = %s;", (new_edition_id,))
            self.assertIsNotNone(cur.fetchone()["notified_at"])
            cur.execute("SELECT buy_rate, buffer FROM forecast_params WHERE programme_id = 1;")
            fp = cur.fetchone()
            self.assertEqual(float(fp["buy_rate"]), 0.75)
            self.assertEqual(fp["buffer"], 8)
        conn.close()

        # E. Student cancels Reservation #2 (prepaid) -> verifies refund logged
        self.client.post("/api/auth/login", json={"login_id": "1702500002", "password": "123"})
        cancel_res = self.client.post("/api/reservations/cancel", json={"reservation_id": 2})
        self.assertEqual(cancel_res.status_code, 200)
        self.assertTrue(cancel_res.get_json()["refunded"])

        # F. Admin resets demo DB cleanly and remains logged in
        self.client.post("/api/auth/login", json={"login_id": "admin", "password": "admin"})
        reset_res = self.client.post("/api/admin/reset")
        self.assertEqual(reset_res.status_code, 200)
        me_res = self.client.get("/api/auth/me")
        self.assertEqual(me_res.status_code, 200)
        self.assertEqual(me_res.get_json()["user"]["role"], "owner")

    def test_catalog_restock_waitlist_payout_analytics_and_ledger_triggers(self):
        """Verify FR-04/12 restock waitlist, FR-17 payout, FR-10/16 endpoints, and MySQL ledger immutability triggers."""
        init_database()
        self.client.post("/api/auth/login", json={"login_id": "admin", "password": "admin"})

        # 1. Restock out-of-stock edition_id=4 -> stamps waitlist.notified_at
        restock = self.client.post("/api/admin/catalog", json={"edition_id": 4, "add_qty": 8})
        self.assertEqual(restock.status_code, 200)
        self.assertEqual(restock.get_json()["waitlist_notified"], 1)

        conn = get_db_connection()
        with conn.cursor() as cur:
            cur.execute("SELECT notified_at FROM waitlist WHERE edition_id = 4;")
            self.assertIsNotNone(cur.fetchone()["notified_at"])
        conn.close()

        # 2. Disburse seeded 'sold' listing (listing_id=4, approved_price=1100.00 -> 90% = 990.00)
        payout = self.client.post("/api/admin/payout", json={"listing_id": 4})
        self.assertEqual(payout.status_code, 200)
        self.assertEqual(payout.get_json()["status"], "paid_out")
        self.assertEqual(payout.get_json()["payout_amount"], 990.0)

        conn = get_db_connection()
        with conn.cursor() as cur:
            cur.execute("SELECT status FROM used_listings WHERE listing_id = 4;")
            self.assertEqual(cur.fetchone()["status"], "paid_out")
            cur.execute("SELECT txn_type, amount FROM transactions WHERE listing_id = 4;")
            txn = cur.fetchone()
            self.assertIsNotNone(txn)
            self.assertEqual(txn["txn_type"], "payout")
            self.assertEqual(float(txn["amount"]), 990.0)
        conn.close()

        # 3. FR-10 Recommendations & FR-16 Executive Dashboard
        rec_res = self.client.get("/api/catalogue/recommendations?programme_id=1&semester=4")
        self.assertEqual(rec_res.status_code, 200)
        self.assertGreater(len(rec_res.get_json()["recommendations"]), 0)

        dash_res = self.client.get("/api/admin/dashboard")
        self.assertEqual(dash_res.status_code, 200)
        dash = dash_res.get_json()
        self.assertIn("stockVsDemand", dash)
        self.assertIn("reservationsByStatus", dash)
        self.assertEqual(dash["financials"]["totalPayouts"], 990.0)

        # 4. Database trigger immutability test (UPDATE and DELETE on transactions raise SQLSTATE 45000)
        import pymysql
        conn = get_db_connection()
        try:
            with conn.cursor() as cur:
                with self.assertRaises(pymysql.err.OperationalError) as upd_err:
                    cur.execute("UPDATE transactions SET amount = 1.00 WHERE txn_id = 1;")
                self.assertIn("Ledger is immutable", str(upd_err.exception))

                with self.assertRaises(pymysql.err.OperationalError) as del_err:
                    cur.execute("DELETE FROM transactions WHERE txn_id = 1;")
                self.assertIn("Ledger is immutable", str(del_err.exception))
        finally:
            conn.rollback()
            conn.close()


if __name__ == "__main__":
    unittest.main()
