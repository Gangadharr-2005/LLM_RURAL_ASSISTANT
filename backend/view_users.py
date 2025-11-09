import sqlite3
from tabulate import tabulate

conn = sqlite3.connect('users_db.db')
c = conn.cursor()
c.execute("SELECT id, name, email, last_login FROM users")
rows = c.fetchall()
conn.close()

if rows:
    print(tabulate(rows, headers=["ID", "Name", "Email", "Last Login"], tablefmt="grid"))
else:
    print("No users found.")
