import sqlite3
import os

DB_FILE = os.path.join(os.path.dirname(__file__), "users.db")

conn = sqlite3.connect(DB_FILE)
c = conn.cursor()

try:
    # Add a new column for storing the last login time
    c.execute("ALTER TABLE users ADD COLUMN last_login TEXT")
    print("✅ 'last_login' column added successfully.")
except sqlite3.OperationalError as e:
    print("⚠️ Could not add column:", e)

conn.commit()
conn.close()
