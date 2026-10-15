# Access the database locally

This project uses SQLite by default for local development. If your `.env` or environment has a database URL or MySQL connection settings, the app uses that database instead.

## 1. Check which database the app is using

From the project folder, start the Flask shell:

```bash
./.venv/bin/flask --app app shell
```

Then run:

```python
from app import db
print("Database type:", db.engine.dialect.name)
print("Database name or file:", db.engine.url.database)
print("Database host:", db.engine.url.host or "local file")
```

These commands do not print the database password. If the type is `sqlite`, the default local file is `instance/app-dev.sqlite`. If it is `mysql` or `postgresql`, the app is connected to the database configured in your environment; check the host and name before making changes so you know whether it is local or hosted.

Exit the Flask shell with `exit()`.

## 2. Run SQL directly in the SQLite shell

If you are at the Flask Python prompt (`>>>`), leave it first:

```python
exit()
```

Back at your normal terminal prompt, if the app is using the default SQLite database and the `sqlite3` command is installed, open it with:

```bash
sqlite3 instance/app-dev.sqlite
```

You are now in the SQLite shell. Enter regular SQL statements directly. These SQLite shell commands make the results easier to read:

```text
.headers on
.mode column
```

Then run SQL queries, for example:

```sql
SELECT id, full_name, email, country_code FROM users ORDER BY id LIMIT 20;
SELECT id, user_id, amount, payment_method, status, created_at
FROM payments ORDER BY id DESC LIMIT 20;
```

Other useful SQLite shell commands are `.tables` to list tables, `.schema users` to inspect a table's structure, and `.quit` to close SQLite. These dot-prefixed commands are SQLite shell commands; the `SELECT` statements are standard SQL.

The user query deliberately leaves out password hashes and reset tokens. Avoid `SELECT * FROM users` because it includes sensitive fields. SQL statements entered here change the real local database, so use `SELECT` when you only want to inspect data. Back up the database file before making manual edits.

You can also open `instance/app-dev.sqlite` with a SQLite viewer such as DB Browser for SQLite.

## 3. Inspect records through Flask

The Flask shell works with SQLite, MySQL, and PostgreSQL. For example:

```python
from app import User, Payment
User.query.with_entities(User.id, User.full_name, User.email, User.country_code).limit(20).all()
Payment.query.with_entities(Payment.id, Payment.user_id, Payment.amount, Payment.payment_method, Payment.status).order_by(Payment.id.desc()).limit(20).all()
```

## Notes

- The default local SQLite file is created under `instance/` when the app initializes its local database.
- If `DATABASE_URL`, `SQLALCHEMY_DATABASE_URI`, `MYSQL_PUBLIC_URL`, `MYSQL_URL`, or MySQL connection variables are set, the app may use that configured database instead of the default SQLite file.
- `db-init/upgrade-country-task-targeting.sql` is a database schema upgrade script; it is not a database viewer. Do not run upgrade scripts just to inspect data.
- Do not paste database passwords or other `.env` secrets into commands, screenshots, or messages.
