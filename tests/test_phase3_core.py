import unittest
import json
from src.app import app
from src.db import get_db_connection

class TestPhase3CoreFlow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = app
        cls.app.config["TESTING"] = True
        cls.client = cls.app.test_client()

    def setUp(self):
        """Ensures test idempotency by restoring baseline listing state."""
        conn = get_db_connection()
        with conn.cursor() as cursor:
            cursor.execute("UPDATE used_listings SET status = 'available' WHERE listing_id = 1;")
        conn.commit()
        conn.close()

    def test_tc01_authentication_login_success(self):
        """TC-01: Authenticate enrolled student with correct credentials."""
        response = self.client.post("/api/auth/login", json={
            "email": "student2@campuspages.test",
            "password": "Password123!"
        })
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertTrue(data["success"])
        self.assertEqual(data["user"]["role"], "student")
        self.assertEqual(data["user"]["email"], "student2@campuspages.test")
        self.assertEqual(data["user"]["student_no"], "STU2025002")

    def test_tc01_authentication_login_invalid_password(self):
        """TC-01: Reject login with incorrect password."""
        response = self.client.post("/api/auth/login", json={
            "email": "student2@campuspages.test",
            "password": "WrongPassword!"
        })
        self.assertEqual(response.status_code, 401)
        data = response.get_json()
        self.assertFalse(data["success"])
        self.assertIn("Invalid", data["error"])

    def test_tc02_catalogue_browsing(self):
        """TC-02: Browse catalogue filtered by programme and semester."""
        response = self.client.get("/api/catalogue?programme_id=1&semester=4")
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertTrue(data["success"])
        self.assertGreater(data["count"], 0)
        # Verify book attributes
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
        """
        TC-03: Reserve full semester bundle in one step.
        TC-07: Pay by mobile wallet (bKash) and record ledger transaction.
        TC-08: Generate reservation pickup slip with cryptographic QR code.
        """
        # Step 1: Query initial stock level for BCS Sem 4 primary textbook (edition_id = 2)
        conn = get_db_connection()
        with conn.cursor() as cursor:
            cursor.execute("SELECT qty_new, qty_reserved FROM stock WHERE edition_id = 2;")
            initial_stock = cursor.fetchone()
        conn.close()

        # Step 2: Reserve semester bundle with bKash payment
        response = self.client.post("/api/bundle/reserve", json={
            "programme_id": 1,
            "semester": 4,
            "payment_method": "bkash",
            "student_user_id": 4
        })
        self.assertEqual(response.status_code, 201)
        res_data = response.get_json()
        self.assertTrue(res_data["success"])
        reservation = res_data["reservation"]
        res_numeric_id = reservation["numericId"]
        qr_token = reservation["qrToken"]

        self.assertEqual(reservation["status"], "paid_reserved")
        self.assertEqual(reservation["paymentMethod"], "bkash")
        self.assertIsNotNone(qr_token)
        self.assertGreater(len(qr_token), 20)

        # Step 3: Verify MySQL database persistence and stock reservation increment
        conn = get_db_connection()
        with conn.cursor() as cursor:
            # Check reservation record
            cursor.execute("SELECT status, payment_method, qr_token FROM reservations WHERE reservation_id = %s;", (res_numeric_id,))
            db_res = cursor.fetchone()
            self.assertEqual(db_res["status"], "paid_reserved")
            self.assertEqual(db_res["qr_token"], qr_token)

            # Check reservation items
            cursor.execute("SELECT COUNT(*) AS item_count FROM reservation_items WHERE reservation_id = %s;", (res_numeric_id,))
            items_count = cursor.fetchone()["item_count"]
            self.assertGreater(items_count, 0)

            # Check stock incremented by exactly 1
            cursor.execute("SELECT qty_reserved FROM stock WHERE edition_id = 2;")
            updated_stock = cursor.fetchone()
            self.assertEqual(updated_stock["qty_reserved"], initial_stock["qty_reserved"] + 1)

            # Check transactions ledger entry (FR-07 / FR-17)
            cursor.execute("SELECT txn_type, amount FROM transactions WHERE reservation_id = %s;", (res_numeric_id,))
            txn = cursor.fetchone()
            self.assertIsNotNone(txn)
            self.assertEqual(txn["txn_type"], "payment")
            self.assertGreater(float(txn["amount"]), 0)
        conn.close()

        # Step 4: Verify QR Pickup Slip retrieval (FR-08)
        slip_response = self.client.get(f"/api/reservations/slip/{res_numeric_id}")
        self.assertEqual(slip_response.status_code, 200)
        slip_data = slip_response.get_json()
        self.assertTrue(slip_data["success"])
        slip = slip_data["slip"]
        self.assertEqual(slip["qrToken"], qr_token)
        self.assertIn("<svg", slip["qrSvg"])
        self.assertIn("data:image/png;base64,", slip["qrPng"])

    def test_tc06_reserve_used_book(self):
        """TC-06: Reserve an available verified used copy."""
        response = self.client.post("/api/book/reserve", json={
            "edition_id": 2,
            "is_used": True,
            "listing_id": 1,
            "payment_method": "cash",
            "student_user_id": 4
        })
        self.assertEqual(response.status_code, 201)
        data = response.get_json()
        self.assertTrue(data["success"])
        self.assertEqual(data["reservation"]["status"], "unpaid_reserved")
        self.assertEqual(data["reservation"]["paymentMethod"], "cash")

        # Verify used listing marked 'reserved' in MySQL
        conn = get_db_connection()
        with conn.cursor() as cursor:
            cursor.execute("SELECT status FROM used_listings WHERE listing_id = 1;")
            listing_status = cursor.fetchone()["status"]
            self.assertEqual(listing_status, "reserved")
        conn.close()

if __name__ == "__main__":
    unittest.main()
