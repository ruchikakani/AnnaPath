import unittest
import sqlite3
import app as my_app

class TestAnnaPathWorkflows(unittest.TestCase):
    def setUp(self):
        my_app.app.config['TESTING'] = True
        my_app.app.config['WTF_CSRF_ENABLED'] = False
        self.client = my_app.app.test_client()
        self.conn = my_app.get_db()
        
        # Clean or set up test users and data
        self.conn.execute("DELETE FROM users WHERE email IN ('test_donor@example.com', 'test_receiver@example.com', 'vol1@example.com', 'vol2@example.com')")
        self.conn.execute("DELETE FROM volunteers WHERE email IN ('vol1@example.com', 'vol2@example.com')")
        self.conn.execute("DELETE FROM food WHERE seller_name = 'Test Donor'")
        self.conn.execute("DELETE FROM requests WHERE name = 'Test Receiver'")
        self.conn.commit()
        
        # Insert test donor
        self.conn.execute("""
            INSERT INTO users (name, email, phone, password, role)
            VALUES ('Test Donor', 'test_donor@example.com', '9876543210', 'pass123', 'Donor')
        """)
        self.donor_id = self.conn.execute("SELECT last_insert_rowid()").fetchone()[0]

        # Insert test receiver
        self.conn.execute("""
            INSERT INTO users (name, email, phone, password, role)
            VALUES ('Test Receiver', 'test_receiver@example.com', '9876543211', 'pass123', 'Receiver')
        """)
        self.receiver_id = self.conn.execute("SELECT last_insert_rowid()").fetchone()[0]

        # Insert test volunteer 1
        self.conn.execute("""
            INSERT INTO users (name, email, phone, password, role)
            VALUES ('Volunteer One', 'vol1@example.com', '9876543212', 'pass123', 'Volunteer')
        """)
        self.vol1_id = self.conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        self.conn.execute("""
            INSERT INTO volunteers (name, email, phone, area, status, password)
            VALUES ('Volunteer One', 'vol1@example.com', '9876543212', 'Central', 'Approved', 'pass123')
        """)
        self.vol1_record_id = self.conn.execute("SELECT last_insert_rowid()").fetchone()[0]

        # Insert test volunteer 2
        self.conn.execute("""
            INSERT INTO users (name, email, phone, password, role)
            VALUES ('Volunteer Two', 'vol2@example.com', '9876543213', 'pass123', 'Volunteer')
        """)
        self.vol2_id = self.conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        self.conn.execute("""
            INSERT INTO volunteers (name, email, phone, area, status, password)
            VALUES ('Volunteer Two', 'vol2@example.com', '9876543213', 'North', 'Approved', 'pass123')
        """)
        self.vol2_record_id = self.conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        self.conn.commit()

    def tearDown(self):
        self.conn.close()

    def test_workflow_end_to_end(self):
        # ---------------------------------------------------------
        # Scenario 1: A donor adds food -> appears in Available Food and Receiver Portal -> Browse Food
        # ---------------------------------------------------------
        with self.client.session_transaction() as sess:
            sess['user_id'] = self.donor_id
            sess['user_name'] = 'Test Donor'
            sess['email'] = 'test_donor@example.com'
            sess['role'] = 'Donor'

        add_resp = self.client.post('/add_food', data={
            'food_name': 'Khichdi and Sabzi',
            'seller_name': 'Test Donor',
            'phone': '9876543210',
            'location': 'Ashram Road, Ahmedabad',
            'food_type': 'Donate',
            'category': 'Cooked Meals',
            'expiry_date': '2026-10-12 18:00',
            'quantity': '10',
            'unit': 'boxes',
            'price': '0',
            'latitude': '23.0225',
            'longitude': '72.5714'
        }, follow_redirects=True)
        self.assertEqual(add_resp.status_code, 200)

        # Verify in DB
        food_row = self.conn.execute("SELECT * FROM food WHERE food_name = 'Khichdi and Sabzi' ORDER BY id DESC LIMIT 1").fetchone()
        self.assertIsNotNone(food_row)
        food_id = food_row['id']
        self.assertEqual(food_row['status'], 'Available')
        self.assertEqual(food_row['category'], 'Cooked Meals')
        self.assertEqual(food_row['expiry_date'], '2026-10-12 18:00')
        self.assertEqual(food_row['available_quantity'], 10)

        # Verify in Available Food (/food_list)
        food_list_resp = self.client.get('/food_list')
        self.assertIn(b'Khichdi and Sabzi', food_list_resp.data)
        self.assertIn(b'Cooked Meals', food_list_resp.data)

        # Verify in Receiver Portal (/receiver)
        with self.client.session_transaction() as sess:
            sess['user_id'] = self.receiver_id
            sess['user_name'] = 'Test Receiver'
            sess['email'] = 'test_receiver@example.com'
            sess['role'] = 'Receiver'

        receiver_resp = self.client.get('/receiver')
        self.assertIn(b'Khichdi and Sabzi', receiver_resp.data)
        self.assertIn(b'Cooked Meals', receiver_resp.data)

        # ---------------------------------------------------------
        # Scenario 2: Receiver claims part of donation (4 boxes out of 10) -> available quantity decreases correctly
        # ---------------------------------------------------------
        req1_resp = self.client.post('/request_food', data={
            'food_id': str(food_id),
            'name': 'Test Receiver',
            'phone': '9876543211',
            'address': 'Navrangpura, Ahmedabad',
            'requested_qty': '4',
            'reason': 'Community dinner distribution',
            'latitude': '23.0350',
            'longitude': '72.5500'
        }, follow_redirects=True)
        self.assertEqual(req1_resp.status_code, 200)

        # Check DB stock updated atomically to 6
        food_after_req1 = self.conn.execute("SELECT * FROM food WHERE id = ?", (food_id,)).fetchone()
        self.assertEqual(food_after_req1['available_quantity'], 6)
        self.assertEqual(food_after_req1['claimed_quantity'], 4)
        self.assertEqual(food_after_req1['status'], 'Available')

        # Check request in DB
        req1_row = self.conn.execute("SELECT * FROM requests WHERE food_id = ? ORDER BY id DESC LIMIT 1", (food_id,)).fetchone()
        self.assertIsNotNone(req1_row)
        req1_id = req1_row['id']
        self.assertEqual(req1_row['status'], 'Pending')
        self.assertEqual(req1_row['is_deducted'], 1)

        # ---------------------------------------------------------
        # Scenario 7: Over-claiming prevention test (request 7 when only 6 available)
        # ---------------------------------------------------------
        req_over_resp = self.client.post('/request_food', data={
            'food_id': str(food_id),
            'name': 'Test Receiver',
            'phone': '9876543211',
            'address': 'Navrangpura, Ahmedabad',
            'requested_qty': '7', # Exceeds 6!
            'reason': 'Too much requested'
        }, follow_redirects=True)
        self.assertIn(b'available in live stock! Please enter a quantity up to 6', req_over_resp.data)
        # Verify stock remained 6
        food_chk = self.conn.execute("SELECT available_quantity FROM food WHERE id = ?", (food_id,)).fetchone()
        self.assertEqual(food_chk['available_quantity'], 6)

        # ---------------------------------------------------------
        # Scenario 3: Remaining quantity reaches zero -> automatically Out of Stock
        # ---------------------------------------------------------
        req2_resp = self.client.post('/request_food', data={
            'food_id': str(food_id),
            'name': 'Test Receiver',
            'phone': '9876543211',
            'address': 'Navrangpura, Ahmedabad',
            'requested_qty': '6', # Claim all remaining 6!
            'reason': 'Finish distribution'
        }, follow_redirects=True)
        self.assertEqual(req2_resp.status_code, 200)

        req2_row = self.conn.execute("SELECT * FROM requests WHERE food_id = ? ORDER BY id DESC LIMIT 1", (food_id,)).fetchone()
        req2_id = req2_row['id']

        food_after_req2 = self.conn.execute("SELECT * FROM food WHERE id = ?", (food_id,)).fetchone()
        self.assertEqual(food_after_req2['available_quantity'], 0)
        self.assertEqual(food_after_req2['claimed_quantity'], 10)
        self.assertEqual(food_after_req2['status'], 'Out of Stock')

        # Attempt to claim out of stock food should be rejected
        req_fail_resp = self.client.post('/request_food', data={
            'food_id': str(food_id),
            'name': 'Test Receiver',
            'phone': '9876543211',
            'address': 'Navrangpura, Ahmedabad',
            'requested_qty': '1',
            'reason': 'Claiming zero stock item'
        }, follow_redirects=True)
        self.assertIn(b'Out of Stock', req_fail_resp.data)

        # Verify not visible in active Available Food listing
        food_list_check = self.client.get('/food_list')
        # Out of stock item should not appear in active table
        self.assertNotIn(b'FOOD-' + str(1000 + food_id).encode(), food_list_check.data)

        # ---------------------------------------------------------
        # Scenario 4: Volunteer accepts a delivery -> appears in active delivery section
        # ---------------------------------------------------------
        with self.client.session_transaction() as sess:
            sess['user_id'] = self.vol1_id
            sess['user_name'] = 'Volunteer One'
            sess['email'] = 'vol1@example.com'
            sess['phone'] = '9876543212'
            sess['role'] = 'Volunteer'

        vol1_accept_resp = self.client.get(f'/update_request/{req1_id}/Accepted?tab=receiver', follow_redirects=True)
        self.assertEqual(vol1_accept_resp.status_code, 200)

        # Check DB
        req1_chk = self.conn.execute("SELECT * FROM requests WHERE id = ?", (req1_id,)).fetchone()
        self.assertEqual(req1_chk['status'], 'Accepted')
        self.assertEqual(req1_chk['volunteer_id'], self.vol1_id)

        # Active task helper check
        active_task = my_app.get_volunteer_active_task(self.vol1_id, 'Volunteer One')
        self.assertIsNotNone(active_task)
        self.assertEqual(active_task['id'], req1_id)
        self.assertEqual(active_task['status'], 'Accepted')

        # Check that volunteer page renders Active Delivery Hero Card
        vol_page = self.client.get('/volunteer?tab=receiver')
        self.assertIn(b'Your Active Delivery in Progress', vol_page.data)
        self.assertIn(b'1 Active Delivery Limit Enforced', vol_page.data)

        # ---------------------------------------------------------
        # Scenario 5: Volunteer attempts to accept 2nd delivery while having active delivery -> rejected
        # ---------------------------------------------------------
        vol1_accept2_resp = self.client.get(f'/update_request/{req2_id}/Accepted?tab=receiver', follow_redirects=True)
        self.assertIn(b'One Active Delivery Rule', vol1_accept2_resp.data)

        # Verify req2 is still Pending in DB
        req2_chk = self.conn.execute("SELECT * FROM requests WHERE id = ?", (req2_id,)).fetchone()
        self.assertEqual(req2_chk['status'], 'Pending')
        self.assertIsNone(req2_chk['volunteer_id'])

        # ---------------------------------------------------------
        # Scenario 8: Two volunteers attempt to accept the same task -> only 1 succeeds
        # ---------------------------------------------------------
        with self.client.session_transaction() as sess:
            sess['user_id'] = self.vol2_id
            sess['user_name'] = 'Volunteer Two'
            sess['email'] = 'vol2@example.com'
            sess['phone'] = '9876543213'
            sess['role'] = 'Volunteer'

        # Vol2 accepts req2 -> should succeed because Vol2 has no active task
        vol2_accept_resp = self.client.get(f'/update_request/{req2_id}/Accepted?tab=receiver', follow_redirects=True)
        self.assertEqual(vol2_accept_resp.status_code, 200)

        # Now simulate Vol1 (assuming Vol1 completed earlier delivery or tries to take req2)
        # Attempting to re-accept req2 by Vol1:
        with self.client.session_transaction() as sess:
            sess['user_id'] = self.vol1_id
            sess['user_name'] = 'Volunteer One'
            sess['email'] = 'vol1@example.com'
            sess['phone'] = '9876543212'
            sess['role'] = 'Volunteer'

        # Finish Vol1's delivery first
        self.client.get(f'/update_request/{req1_id}/Delivered?tab=receiver', follow_redirects=True)
        # Now Vol1 is free, but tries to accept req2 which Vol2 already took:
        vol1_take_req2 = self.client.get(f'/update_request/{req2_id}/Accepted?tab=receiver', follow_redirects=True)
        self.assertIn(b'already accepted by volunteer Volunteer Two', vol1_take_req2.data)

        # ---------------------------------------------------------
        # Scenario 6: Volunteer marks delivery as Delivered -> releases active assignment
        # ---------------------------------------------------------
        req1_delivered_chk = self.conn.execute("SELECT * FROM requests WHERE id = ?", (req1_id,)).fetchone()
        self.assertEqual(req1_delivered_chk['status'], 'Delivered')

        # Verify Vol1 has NO active task now
        vol1_active_after_deliv = my_app.get_volunteer_active_task(self.vol1_id, 'Volunteer One')
        self.assertIsNone(vol1_active_after_deliv)

        # ---------------------------------------------------------
        # Scenario 9: Persistence check after re-login / reload
        # ---------------------------------------------------------
        # Vol2 has req2 active. Check persistence:
        vol2_active = my_app.get_volunteer_active_task(self.vol2_id, 'Volunteer Two')
        self.assertIsNotNone(vol2_active)
        self.assertEqual(vol2_active['id'], req2_id)
        self.assertEqual(vol2_active['status'], 'Accepted')

        # Vol2 advances to Food Picked Up
        with self.client.session_transaction() as sess:
            sess['user_id'] = self.vol2_id
            sess['user_name'] = 'Volunteer Two'
            sess['email'] = 'vol2@example.com'
            sess['phone'] = '9876543213'
            sess['role'] = 'Volunteer'

        self.client.get(f'/update_request/{req2_id}/Food Picked Up?tab=receiver', follow_redirects=True)
        req2_transit = self.conn.execute("SELECT * FROM requests WHERE id = ?", (req2_id,)).fetchone()
        self.assertEqual(req2_transit['status'], 'Food Picked Up')

        # Vol2 delivers
        self.client.get(f'/update_request/{req2_id}/Delivered?tab=receiver', follow_redirects=True)
        req2_done = self.conn.execute("SELECT * FROM requests WHERE id = ?", (req2_id,)).fetchone()
        self.assertEqual(req2_done['status'], 'Delivered')

        # Vol2 is now free
        vol2_active_done = my_app.get_volunteer_active_task(self.vol2_id, 'Volunteer Two')
        self.assertIsNone(vol2_active_done)

        print("\nAll 10 AnnaPath workflow scenarios passed successfully!")

if __name__ == '__main__':
    unittest.main()
