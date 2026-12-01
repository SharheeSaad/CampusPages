import unittest
from src.app import app
from src.db import get_db_connection, init_database


class TestSRSEndpointsAndFixes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        init_database()
        cls.app = app
        cls.app.config["TESTING"] = True

    def setUp(self):
        self.client = self.app.test_client()

    def test_01_no_duplication_when_edition_shared_across_courses(self):
        """Scalar subquery prevents duplicate reservation_items when edition is shared in course_books."""
        init_database()
        # Link edition_id = 1 to a second course (course_id = 5) in course_books
        conn = get_db_connection()
        with conn.cursor() as cur:
            cur.execute("""
                INSERT INTO course_books (course_id, edition_id, term, expected_enrolment, is_required, confirmed_by)
                VALUES (5, 1, 'September 2026', 30, TRUE, 2);
            """)
        conn.commit()
        conn.close()

        self.client.post("/api/auth/login", json={"login_id": "admin", "password": "admin"})
        state_res = self.client.get("/api/state")
        self.assertEqual(state_res.status_code, 200)
        res_1 = next(r for r in state_res.get_json()["reservations"] if r["numericId"] == 1)
        # Reservation #1 has 2 items (1850 + 1600 = 3450), must NOT duplicate edition 1
        self.assertEqual(len(res_1["items"]), 2)
        self.assertEqual(res_1["totalAmount"], 3450.0)

        slip_res = self.client.get("/api/reservations/slip/1")
        self.assertEqual(slip_res.status_code, 200)
        slip = slip_res.get_json()["slip"]
        self.assertEqual(len(slip["items"]), 2)
        self.assertEqual(slip["totalAmount"], 3450.0)

    def test_02_atomic_stock_guard_and_used_reserve_alias(self):
        """Atomic stock guard returns 409 when out of stock; /used/reserve reserves used listing."""
        init_database()
        self.client.post("/api/auth/login", json={"login_id": "1702500002", "password": "123"})

        # Edition 4 has qty_new = 0, qty_reserved = 0 -> pre-check returns 400
        oos_res = self.client.post("/api/book/reserve", json={"edition_id": 4, "payment_method": "cash"})
        self.assertEqual(oos_res.status_code, 400)

        # /used/reserve alias with listing_id=1 (defaults is_used=True)
        used_res = self.client.post("/used/reserve", json={"listing_id": 1, "payment_method": "cash"})
        self.assertEqual(used_res.status_code, 201)
        self.assertTrue(used_res.get_json()["success"])

        # Second attempt on same listing returns 400/409
        used_res2 = self.client.post("/api/used/reserve", json={"listing_id": 1, "payment_method": "cash"})
        self.assertIn(used_res2.status_code, (400, 409))

    def test_03_payout_lifecycle_and_ledger_fees(self):
        """complete_pickup inserts only commission; /admin/payout inserts payout & sets paid_out; fee/netTurnover accurate."""
        init_database()
        self.client.post("/api/auth/login", json={"login_id": "admin", "password": "admin"})

        # Complete Reservation #2 (contains used listing_id=2 at approved_price=1300)
        comp_res = self.client.post("/api/admin/pickup/complete", json={"reservation_id": 2})
        self.assertEqual(comp_res.status_code, 200)
        self.assertEqual(comp_res.get_json()["status"], "completed")

        conn = get_db_connection()
        with conn.cursor() as cur:
            cur.execute("SELECT status FROM used_listings WHERE listing_id = 2;")
            self.assertEqual(cur.fetchone()["status"], "sold")

            cur.execute("SELECT txn_type, amount FROM transactions WHERE listing_id = 2;")
            txns = cur.fetchall()
            self.assertEqual(len(txns), 1)
            self.assertEqual(txns[0]["txn_type"], "commission")
            self.assertEqual(float(txns[0]["amount"]), 130.0)
        conn.close()

        # Now disburse payout via FR-17 POST /admin/payout
        pay_res = self.client.post("/admin/payout", json={"listing_id": 2})
        self.assertEqual(pay_res.status_code, 200)
        pay_data = pay_res.get_json()
        self.assertEqual(pay_data["status"], "paid_out")
        self.assertEqual(pay_data["payout_amount"], 1170.0)

        # Duplicate payout rejected
        pay_res2 = self.client.post("/api/admin/payout", json={"listing_id": 2})
        self.assertEqual(pay_res2.status_code, 400)

        # Verify /api/state fee/sellerPayout/netTurnover
        state = self.client.get("/api/state").get_json()
        self.assertEqual(state["netTurnover"], 1300.0)
        total_fees = sum(t["fee"] for t in state["transactions"])
        total_payouts = sum(t["sellerPayout"] for t in state["transactions"])
        self.assertEqual(total_fees, 130.0)
        self.assertEqual(total_payouts, 1170.0)

    def test_04_admin_notifications_clear_and_forecast_wholesale_cost(self):
        """Owner clearing notifications clears all; forecast uses 70% wholesale cost."""
        init_database()
        self.client.post("/api/auth/login", json={"login_id": "admin", "password": "admin"})

        # Clear all notifications as owner
        read_res = self.client.post("/api/notifications/read")
        self.assertEqual(read_res.status_code, 200)
        conn = get_db_connection()
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) AS unread FROM notifications WHERE is_read = FALSE;")
            self.assertEqual(cur.fetchone()["unread"], 0)
        conn.close()

        # Check 70% wholesale cost in forecast
        fc_res = self.client.get("/admin/forecast")
        self.assertEqual(fc_res.status_code, 200)
        fc = fc_res.get_json()["forecast"]
        for row in fc:
            expected_cost = round(row["suggestedOrder"] * row["newPrice"] * 0.7, 2)
            self.assertEqual(row["estReorderCost"], expected_cost)

    def test_05_fr12_catalog_restock_waitlist_and_new_book(self):
        """FR-12: Restocking edition_id=4 notifies waitlisted student; adding new book+edition+stock works."""
        init_database()
        self.client.post("/api/auth/login", json={"login_id": "admin", "password": "admin"})

        # Restock edition 4 (student user_id=4 is on waitlist)
        restock_res = self.client.post("/admin/catalog", json={
            "edition_id": 4,
            "add_qty": 10,
            "new_price": 2450,
        })
        self.assertEqual(restock_res.status_code, 200)
        rdata = restock_res.get_json()
        self.assertEqual(rdata["qty_new"], 10)
        self.assertEqual(rdata["new_price"], 2450.0)
        self.assertEqual(rdata["waitlist_notified"], 1)

        conn = get_db_connection()
        with conn.cursor() as cur:
            cur.execute("SELECT notified_at FROM waitlist WHERE edition_id = 4 AND student_id = 4;")
            self.assertIsNotNone(cur.fetchone()["notified_at"])
        conn.close()

        # Add brand new book + edition + stock
        add_res = self.client.post("/api/admin/catalog", json={
            "title": "Designing Data-Intensive Applications",
            "author": "Martin Kleppmann",
            "edition_no": "1st Edition",
            "isbn": "978-1449373320",
            "new_price": 2800,
            "qty_new": 12,
            "course_id": 5,
        })
        self.assertEqual(add_res.status_code, 201)
        self.assertEqual(add_res.get_json()["qty_new"], 12)

    def test_06_fr16_dashboard_and_fr10_recommendations(self):
        """FR-16 /admin/dashboard and FR-10 /catalogue/recommendations return expected structures."""
        init_database()
        self.client.post("/api/auth/login", json={"login_id": "admin", "password": "admin"})

        dash_res = self.client.get("/admin/dashboard")
        self.assertEqual(dash_res.status_code, 200)
        dash = dash_res.get_json()
        self.assertTrue(dash["success"])
        self.assertIn("stockVsDemand", dash)
        self.assertIn("reservationsByStatus", dash)
        self.assertIn("financials", dash)
        self.assertEqual(dash["reservationsByStatus"]["unpaid_reserved"], 1)
        self.assertEqual(dash["reservationsByStatus"]["paid_reserved"], 1)
        self.assertEqual(dash["financials"]["grossTurnover"], 1300.0)

        rec_res = self.client.get("/catalogue/recommendations?programme_id=1&semester=4")
        self.assertEqual(rec_res.status_code, 200)
        rec = rec_res.get_json()
        self.assertTrue(rec["success"])
        self.assertGreater(len(rec["coReserved"]), 0)
        self.assertGreater(len(rec["cohortPopular"]), 0)
        self.assertGreater(len(rec["recommendations"]), 0)

    def test_07_edge_case_validations(self):
        """checkout_pay rejects cancelled/completed (400); invalid semester -> 400; duplicate ISBN -> 409."""
        init_database()
        # 1. Invalid non-numeric semester on /api/catalogue -> 400
        bad_sem = self.client.get("/api/catalogue?semester=abc")
        self.assertEqual(bad_sem.status_code, 400)
        self.assertFalse(bad_sem.get_json()["success"])

        # 2. checkout_pay rejects cancelled and completed reservations with 400
        self.client.post("/api/auth/login", json={"login_id": "1702400001", "password": "123"})
        res_to_cancel = self.client.post("/api/book/reserve", json={"edition_id": 2, "payment_method": "cash"})
        self.assertEqual(res_to_cancel.status_code, 201)
        cancelled_id = res_to_cancel.get_json()["reservation"]["numericId"]

        cancel_res = self.client.post("/api/reservations/cancel", json={"reservation_id": cancelled_id})
        self.assertEqual(cancel_res.status_code, 200)
        pay_cancelled = self.client.post("/api/checkout/pay", json={"reservation_id": cancelled_id, "payment_method": "bkash"})
        self.assertEqual(pay_cancelled.status_code, 400)
        self.assertIn("cancelled", pay_cancelled.get_json()["error"].lower())

        # Create a new reservation, complete it via owner, then try to pay as student
        res_new = self.client.post("/api/book/reserve", json={"edition_id": 2, "payment_method": "cash"})
        self.assertEqual(res_new.status_code, 201)
        res_id = res_new.get_json()["reservation"]["numericId"]
        qr_token = res_new.get_json()["reservation"]["qrToken"]

        self.client.post("/api/auth/login", json={"login_id": "admin", "password": "admin"})
        pickup_res = self.client.post("/api/admin/pickup/complete", json={"qr_token": qr_token})
        self.assertEqual(pickup_res.status_code, 200)

        self.client.post("/api/auth/login", json={"login_id": "1702400001", "password": "123"})
        pay_completed = self.client.post("/api/checkout/pay", json={"reservation_id": res_id, "payment_method": "bkash"})
        self.assertEqual(pay_completed.status_code, 400)
        self.assertIn("completed", pay_completed.get_json()["error"].lower())

        # 3. Duplicate ISBN on /api/admin/catalog -> 409
        self.client.post("/api/auth/login", json={"login_id": "admin", "password": "admin"})
        first_res = self.client.post("/api/admin/catalog", json={
            "title": "Unique ISBN Book",
            "author": "Test Author",
            "edition_no": "1st Edition",
            "isbn": "978-9999999999",
            "new_price": 1500,
            "qty_new": 5
        })
        self.assertEqual(first_res.status_code, 201)

        dup_res = self.client.post("/api/admin/catalog", json={
            "title": "Duplicate ISBN Book",
            "author": "Test Author 2",
            "edition_no": "1st Edition",
            "isbn": "978-9999999999",
            "new_price": 1500,
            "qty_new": 5
        })
        self.assertEqual(dup_res.status_code, 409)
        self.assertFalse(dup_res.get_json()["success"])


if __name__ == "__main__":
    unittest.main()
