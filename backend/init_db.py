import sqlite3

conn = sqlite3.connect('users.db')
c = conn.cursor()

# Create users table
c.execute('''
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    email TEXT UNIQUE NOT NULL,
    password TEXT NOT NULL,
    login_count INTEGER DEFAULT 0,
    last_login TEXT
)
''')

conn.commit()
conn.close()
print("✅ users.db created successfully with all required columns.")
