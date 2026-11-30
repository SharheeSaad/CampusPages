import unittest
from src.app import app
from src.db import get_db_connection, init_database


class TestPhase3CoreFlow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        init_database()
        cls.app = app
        cls.app.config["TESTING"] = True

    def setUp(self):
        self.client = self.app.test_client()
        conn = get_db_connection()
        with conn.cursor() as cursor:
            cursor.execute("UPDATE used_listings SET status = 'available' WHERE listing_id = 1;")
        conn.commit()
        conn.close()

    def _login_student(self, login_id="1702500002", password="123"):
        return self.client.post("/api/auth/login", json={
            "login_id": login_id,
            "password": password,
        })

    def test_tc01_authentication_login_success(self):
        """TC-01: Authenticate enrolled student (170... / 123)."""
        response = self._login_student()
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertTrue(data["success"])
        self.assertEqual(data["user"]["role"], "student")
        self.assertEqual(data["user"]["login_id"], "1702500002")
        self.assertEqual(data["redirect_url"], "/")

    def test_tc01_authentication_login_invalid_password(self):
        """TC-01: Reject login with incorrect password."""
        response = self._login_student(password="wrong")
        self.assertEqual(response.status_code, 401)
        data = response.get_json()
        self.assertFalse(data["success"])

    def test_tc02_catalogue_browsing(self):
        """TC-02: Browse catalogue filtered by programme and semester."""
        response = self.client.get("/api/catalogue?programme_id=1&semester=4")
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertTrue(data["success"])
        self.assertGreater(data["count"], 0)
        first_book = data["books"][0]
        self.assertIn("title", first_book)
        self.assertIn("newPrice", first_book)
        self.assertIn("qtyAvailable", first_book)
        self.assertIn("courseCode", first_book)

    def test_tc02_bundle_info_preview(self):
        """TC-02/03: Preview 1-click semester bundle package for BCS Sem 4."""
        response = self.client.get("/api/bundle?programme_id=1&semester=4")
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertTrue(data["success"])
        self.assertGreater(data["totalPrice"], 0)
        self.assertGreater(len(data["items"]), 0)

    def test_tc03_tc07_tc08_bundle_reservation_lifecycle(self):
        """TC-03/07/08: Reserve full semester bundle, pay via bKash, and retrieve QR slip."""
        login_res = self._login_student()
        self.assertEqual(login_res.status_code, 200)

        conn = get_db_connection()
        with conn.cursor() as cursor:
            cursor.execute("SELECT qty_new, qty_reserved FROM stock WHERE edition_id = 2;")
            initial_stock = cursor.fetchone()
        conn.close()

        response = self.client.post("/api/bundle/reserve", json={
            "programme_id": 1,
            "semester": 4,
            "payment_method": "bkash",
        })
        self.assertEqual(response.status_code, 201)
        res_data = response.get_json()
        self.assertTrue(res_data["success"])
        reservation = res_data["reservation"]
        res_numeric_id = reservation["numericId"]
        qr_token = reservation["qrToken"]

        self.assertEqual(reservation["status"], "paid_reserved")
        self.assertEqual(reservation["paymentMethod"], "bkash")
        self.assertGreater(len(qr_token), 20)

        conn = get_db_connection()
        with conn.cursor() as cursor:
            cursor.execute("SELECT status, qr_token FROM reservations WHERE reservation_id = %s;", (res_numeric_id,))
            db_res = cursor.fetchone()
            self.assertEqual(db_res["status"], "paid_reserved")
            self.assertEqual(db_res["qr_token"], qr_token)

            cursor.execute("SELECT qty_reserved FROM stock WHERE edition_id = 2;")
            updated_stock = cursor.fetchone()
            self.assertEqual(updated_stock["qty_reserved"], initial_stock["qty_reserved"] + 1)

            cursor.execute("SELECT txn_type, amount FROM transactions WHERE reservation_id = %s;", (res_numeric_id,))
            txn = cursor.fetchone()
            self.assertIsNotNone(txn)
            self.assertEqual(txn["txn_type"], "payment")
        conn.close()

        slip_response = self.client.get(f"/api/reservations/slip/{res_numeric_id}")
        self.assertEqual(slip_response.status_code, 200)
        slip = slip_response.get_json()["slip"]
        self.assertEqual(slip["qrToken"], qr_token)
        self.assertIn("<svg", slip["qrSvg"])
        self.assertIn("data:image/png;base64,", slip["qrPng"])

    def test_tc06_reserve_used_book(self):
        """TC-06: Reserve an available verified used copy."""
        self._login_student()
        response = self.client.post("/api/book/reserve", json={
            "edition_id": 2,
            "is_used": True,
            "listing_id": 1,
            "payment_method": "cash",
        })
        self.assertEqual(response.status_code, 201)
        data = response.get_json()
        self.assertTrue(data["success"])
        self.assertEqual(data["reservation"]["status"], "unpaid_reserved")

        conn = get_db_connection()
        with conn.cursor() as cursor:
            cursor.execute("SELECT status FROM used_listings WHERE listing_id = 1;")
            self.assertEqual(cursor.fetchone()["status"], "reserved")
        conn.close()


if __name__ == "__main__":
    unittest.main()
