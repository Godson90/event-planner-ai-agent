# Database Implementation for User Authentication and Event History

## Problem Statement

The CrewAI Event Planner currently stores user credentials in-memory (single hardcoded admin account) and event history as individual JSON files in the `event_history/` directory. This approach:

- Does not support multiple user accounts or signup functionality
- Loses all session/task data on restart (in-memory)
- Makes querying and managing event history inefficient
- Cannot scale beyond single-server deployments

## Current State

### Authentication

- Single admin user stored in memory: `USERS = {'admin': generate_password_hash(ADMIN_PASSWORD)}`
- Password hash validated using `werkzeug.security.check_password_hash`
- Session managed via Flask's cookie-based sessions
- Rate limiting stored in memory: `LOGIN_ATTEMPTS` dict
- No signup/registration endpoint exists

### Event History Storage

- Each event saved as JSON file: `event_history/{task_id}.json`
- Structure: `{task_id, event_details, result, venue_data, created_at, expires_at}`
- Auto-cleanup of files older than 30 days via `cleanup_old_history()`
- Files read/written using standard Python `json` module
- Currently ~6 event history files in directory

### Current Dependencies

- Flask, werkzeug, python-dotenv
- No SQLAlchemy or database libraries installed

## Proposed Solution

### Database Choice: SQLite (dev) + PostgreSQL-ready (production)

**Rationale:**

- SQLite for development: zero-config, file-based, perfect for local dev and testing
- Design schema to be PostgreSQL-compatible from day one
- Use Flask-SQLAlchemy ORM for database abstraction
- Simple migration path when scale demands PostgreSQL

**Why not PostgreSQL everywhere:**

- Adds setup complexity for local development
- Requires running separate database server
- SQLite sufficient for current scale (single user, <10 events)
- Can switch by changing one config line when needed

### Schema Design

#### Users Table

```
users:
  - id: Integer, primary key, autoincrement
  - username: String(80), unique, not null
  - email: String(120), unique, not null
  - password_hash: String(255), not null
  - created_at: DateTime, default=now
  - is_active: Boolean, default=True
  - last_login: DateTime, nullable
```

#### Events Table

```
events:
  - id: Integer, primary key, autoincrement
  - task_id: String(36), unique, not null (UUID)
  - user_id: Integer, foreign key -> users.id
  - event_topic: String(200), not null
  - event_description: Text
  - event_city: String(100)
  - tentative_date: Date
  - expected_participants: Integer
  - budget: Integer
  - venue_type: String(100)
  - result: Text (markdown content)
  - venue_data: Text (JSON blob)
  - created_at: DateTime, default=now
  - expires_at: DateTime (30 days from created_at)
```

**Design Notes:**

- Keep `task_id` as string UUID for backward compatibility with existing code
- Store `venue_data` as JSON text (SQLite doesn't have native JSON, but Postgres does)
- Use separate columns for event details to enable efficient querying
- `user_id` foreign key enables multi-user support and history per-user

## Implementation Steps

### 1. Add Database Dependencies

Update `requirements.txt`:

- `flask-sqlalchemy>=3.0.0`
- `flask-migrate>=4.0.0` (for schema migrations)
- `psycopg2-binary` (PostgreSQL adapter, optional)

### 2. Create Database Models

Create `models.py`:

- `User` model with `UserMixin` from flask-login for session management
- `Event` model with relationship to User
- Password hashing methods on User model
- Helper methods for common queries

### 3. Initialize Database Configuration

In `app.py`:

- Configure SQLAlchemy database URI (SQLite by default, env-configurable)
- Initialize `db` and `migrate` instances
- Create `init_db()` function to create tables

### 4. Migrate Existing JSON History

Create migration script `migrate_json_to_db.py`:

- Read all JSON files from `event_history/`
- Create default admin user if not exists
- Insert events into database, associating with admin user
- Keep original JSON files as backup (don't delete)

### 5. Update Authentication Endpoints

Modify `app.py`:

- Replace in-memory `USERS` dict with database queries
- Update `/api/login` to query User table
- Create `/api/signup` endpoint for new user registration
- Validate email format, username uniqueness
- Keep existing rate limiting logic (can move to Redis later)

### 6. Update Event History Endpoints

Modify history functions in `app.py`:

- `save_to_history()`: insert into events table instead of JSON file
- `get_history_list()`: query events table with user filter
- `get_event()`: query by task_id
- `handle_history()` DELETE: delete from database
- Remove `cleanup_old_history()` logic (can be DB trigger or cron job)

### 7. Add User Profile Endpoint (optional but recommended)

- `/api/profile` GET: return current user info
- `/api/profile` PUT: update user email/username
- `/api/change-password` POST: change password with old password verification

### 8. Testing

- Test signup flow with duplicate username/email
- Test login with new accounts
- Test event creation and retrieval per-user
- Test history isolation (users only see their events)
- Test migration script with existing JSON files

### 9. Documentation Updates

- Update `.env.example` with `DATABASE_URL` option
- Update README with database setup instructions
- Document migration path to PostgreSQL

## Security Considerations

- Continue using `werkzeug.security.generate_password_hash` with default settings (pbkdf2:sha256)
- Validate email format using regex or email-validator library
- Enforce password strength (min 8 chars, mix of upper/lower/digit)
- SQL injection: not a risk with SQLAlchemy ORM (parameterized queries)
- Rate limiting remains in-memory for now (sufficient for current scale)

## Migration to PostgreSQL (Future)

When needed:

1. Install PostgreSQL on server
2. Set `DATABASE_URL=postgresql://user:pass@host/dbname` in environment
3. Run `flask db upgrade` to create schema
4. Export SQLite data and import to PostgreSQL (use `pgloader` or custom script)
5. No code changes required (SQLAlchemy abstraction)

## Files to Create/Modify

### New Files

- `models.py`: database models
- `migrations/`: directory for Alembic migration files (auto-generated)
- `migrate_json_to_db.py`: one-time migration script

### Modified Files

- `app.py`: database init, auth and history endpoint updates
- `requirements.txt`: add database dependencies
- `.env.example`: add DATABASE_URL example
- `static/login.html`: add link to signup page (optional)
- Create `static/signup.html`: signup form (new)

## Estimated Complexity

- Simple: Uses standard Flask patterns (Flask-SQLAlchemy + Flask-Migrate)
- No over-engineering: SQLite for dev, clear PostgreSQL path
- Minimal code changes: mostly replacing dict/file operations with ORM queries
- Total implementation: ~4-6 hours for experienced Flask developer
