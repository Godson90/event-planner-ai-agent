# Planora AI - Web Interface

A production-oriented web interface for the Planora AI event planning system, powered by CrewAI and a staged, quality-gated planning pipeline.

## 🚀 Quick Start

### Prerequisites

- Python 3.8 or higher
- OpenAI API key ([Get one here](https://platform.openai.com/api-keys))

### Installation

1. **Install dependencies**
   ```bash
   pip install -r requirements.txt
   ```

2. **Set up environment variables**

   Create a `.env` file in the project root:
   ```bash
   # On Windows
   copy .env.example .env

   # On Mac/Linux
   cp .env.example .env
   ```

3. **Add your API keys**

   Open `.env` file and add your keys:
   ```
   OPENAI_API_KEY=sk-your-actual-openai-api-key-here
   SERPER_API_KEY=your-serper-api-key-here
   ```

   **Get API Keys:**
   - OpenAI: https://platform.openai.com/api-keys
   - Serper (free): https://serper.dev (for web search functionality)

4. **Run database migrations**
   ```bash
   python3 -m flask db upgrade
   ```

5. **Run the application**
   ```bash
   python app.py
   ```

6. **Open your browser**

   Navigate to: `http://localhost:5000`

7. **Create an account and login**

   - Sign up at `/signup` with a strong password.
   - For local admin access, seed an admin user in the database (no env master password bypass).

## 📋 Features

### Authentication
- **Secure Login**: Session-based authentication with CSRF protection and rate limiting
- **Session Management**: Automatic logout and session handling

### Web Interface
- **Simple Form**: Easy-to-use form with all required event details
- **Real-time Progress**: See AI agents working in real-time
- **Beautiful Results**: View formatted event plans with venue details
- **Download Plans**: Export your event plan as Markdown
- **Event History**: View all past events (saved for 30 days)
- **Real-Time Source Cross-Checks**: Confidence scoring across critical fields (price, availability, schedule)
- **Responsive Design**: Works on desktop, tablet, and mobile

### Event History
- **30-Day Retention**: All events are automatically saved for 30 days
- **Auto Cleanup**: Old events are automatically deleted after expiration
- **Easy Access**: Browse and view any past event plan
- **Full Details**: Access complete event plans including venue details

### AI Agents
The system uses three specialized AI agents:
- **Venue Coordinator**: Finds and evaluates suitable venues
- **Logistics Manager**: Plans logistics, catering, and operations
- **Marketing Communicator**: Creates marketing and communication strategies

## 🎯 Usage

### Planning a New Event

1. **Login** with your account credentials.

2. **Fill in the event details**:
   - **Event Topic**: Name of your event
   - **Event Description**: Detailed description of the event
   - **Event City**: Location (e.g., "Lewis Center OH")
   - **Tentative Date**: When you plan to hold the event
   - **Expected Participants**: Number of attendees
   - **Budget**: Total budget in USD
   - **Venue Type**: Select from predefined types or enter custom

3. **Click "Plan My Event"** button

4. **Wait** while AI agents plan your event (typically 1-3 minutes)

5. **Review** the comprehensive event plan

6. **Download** the plan as Markdown for offline use

### Viewing Event History

1. Click the **"📜 History"** button in the top navigation

2. Browse through all your past events

3. Click on any event to view its full details

4. Events are automatically saved for 30 days

### Logout

Click the **"🚪 Logout"** button in the top navigation when done

## 🛠️ Technical Details

### Architecture
- **Backend**: Flask (Python web framework)
- **Frontend**: Vanilla HTML, CSS, JavaScript (no frameworks)
- **AI Engine**: CrewAI with OpenAI models
- **Task Processing**: Redis/RQ-backed asynchronous execution with local fallback for development
- **Storage**: Database-backed event history and structured plan metadata
- **Authentication**: Session-based with password hashing

### API Endpoints
- `POST /api/login` - User authentication
- `POST /api/logout` - End user session
- `POST /api/signup` - Create a new user account
- `GET /api/csrf-token` - Retrieve session CSRF token for state-changing requests
- `POST /api/forgot-password` - Request a password reset link (no account enumeration)
- `POST /api/reset-password` - Reset password using a one-time token
- `POST /api/plan-event` - Submit event details and start planning (protected)
- `GET /api/status/<task_id>` - Check planning progress, stage, and quality-gate telemetry (protected)
- `GET /api/stream/<task_id>` - SSE stream of planning updates and terminal states (protected)
- `POST /api/follow-up/<task_id>` - Grounded follow-up answers (`explain`, `re-optimize-budget`, `risk-review`) (protected)
- `GET /api/event/<task_id>` - Get event plan output + structured plan JSON (protected)
- `GET /api/download/<task_id>` - Download event plan (protected)
- `GET /api/history` - Get list of past events (protected)
- `GET /api/history/<task_id>` - Get specific event details (protected)

### Stage-based Implementation Docs

- Stage tracker: `docs/STAGED_IMPLEMENTATION.md`
- Stage 1 API contract details: `docs/API_CONTRACT_STAGE1.md`

### Authentication API

All auth JSON endpoints use a common envelope:

- Success:
  - `{ "success": true, "message": "...", "data": { ...optional... } }`
- Error:
  - `{ "success": false, "error": "...", "field_errors": { "field": "message" } }`

Key endpoints:

- `POST /api/signup`
  - Request: `{ "username": str, "email": str, "password": str }`
  - 201 on success.
  - 400 on validation errors (e.g. invalid email, weak password) with `field_errors` for specific fields.
  - 409 when username/email already exist, with `field_errors.username` and/or `field_errors.email`.

- `POST /api/login`
  - Request: `{ "username": str, "password": str }`
  - 200 on success; sets a session cookie.
  - 400 when required fields are missing (with `field_errors`).
  - 401 on invalid credentials.
  - 429 when the per-IP rate limit is exceeded.

- `POST /api/forgot-password`
  - Request: `{ "email": str }`
  - 200 with a generic success `message` regardless of whether the email exists.
  - IP-rate-limited to mitigate abuse; details are not exposed to the client.

- `POST /api/reset-password`
  - Request: `{ "token": str, "password": str, "confirm_password": str }`
  - 200 on success, after updating the password and invalidating the token.
  - 400 on validation errors (missing fields, weak password, mismatch) or invalid/expired token.
  - 500 on unexpected server errors.

These endpoints are suitable for both the built-in web UI and future mobile clients. Mobile apps can call them directly over HTTPS, interpret the `success` flag, `message`, and `field_errors`, and rely on cookies for session management (or layer additional token-based mechanisms in future iterations).

### File Structure
```
CrewAI/
├── app.py                    # Flask backend server
├── static/
│   ├── index.html           # Main event planner page
│   ├── login.html           # Login page
│   ├── style.css            # Styling
│   └── app.js               # Frontend logic
├── ai_agents/
│   ├── Event_Planner_Crew.py # Core event planning logic
│   ├── Agents.py            # Agent definitions
│   ├── Task.py              # Task definitions
│   └── Log.py               # Logging configuration
├── event_history/           # 30-day event storage (auto-created)
├── Result/                  # Generated event plans
├── requirements.txt         # Python dependencies
├── .env                     # Environment variables (create this)
└── .env.example            # Environment template
```

## 🔧 Configuration

### Environment Variables

Edit `.env` file to customize:

```bash
# Required
OPENAI_API_KEY=sk-your-key-here
SERPER_API_KEY=your-serper-key-here

# Authentication (Required)
SECRET_KEY=your-secret-key-change-in-production
# ADMIN_PASSWORD is legacy and should not be used as an auth bypass
# ADMIN_PASSWORD=change-me

# Optional - customize AI model
OPENAI_MODEL=gpt-4o-mini
# or
OPENAI_MODEL=gpt-4

# Optional - Perplexity MCP venue search
# When enabled and properly configured, venue/logistics agents will prefer
# Perplexity MCP-based venue search tools where available.
# Valid truthy values: 1, true, yes, on (case-insensitive)
USE_PERPLEXITY_MCP=false

# Optional - Google Places venue search
# Controls whether the GooglePlacesVenueSearchTool is initialized.
# Valid truthy values: 1, true, yes, on (case-insensitive). Default: true when unset.
USE_GOOGLE_PLACES=true

# Optional - Authoritative real-time source integrations
YELP_API_KEY=your-yelp-api-key
TICKETMASTER_API_KEY=your-ticketmaster-api-key
# GOOGLE_PLACES_API_KEY is reused for Google geocoding/places calls
TRAVEL_ORIGIN_LOCATION=New York, NY

# Optional - Travel intelligence (Amadeus production endpoint recommended)
AMADEUS_CLIENT_ID=your-amadeus-client-id
AMADEUS_CLIENT_SECRET=your-amadeus-client-secret
AMADEUS_ORIGIN_IATA=JFK
AMADEUS_BASE_URL=https://api.amadeus.com

# Optional - Calendar intelligence
GOOGLE_CALENDAR_API_KEY=your-google-calendar-api-key
GOOGLE_CALENDAR_ID=your-public-calendar-id
MICROSOFT_TENANT_ID=your-microsoft-tenant-id
MICROSOFT_CLIENT_ID=your-microsoft-client-id
MICROSOFT_CLIENT_SECRET=your-microsoft-client-secret
MICROSOFT_CALENDAR_USER=calendar-user@yourcompany.com

# Optional - Stage execution controls
PLANNING_STAGE_TIMEOUT_SECONDS=300
PLANNING_MAX_REVISIONS=2
SOURCING_CACHE_TTL_SECONDS=1800
PLANNING_QUALITY_LOW_WATERMARK=75
REALTIME_SOURCE_ENFORCEMENT=true
SOURCE_FRESHNESS_ENFORCEMENT=true
REALTIME_SOURCE_FRESHNESS_SECONDS=1800
CITATION_SOURCE_ALLOWLIST_ENFORCED=true
# Optional: extend trusted citation domains
# CITATION_ALLOWLIST_DOMAINS=yourdomain.com,partnerdomain.com

# Optional - Flask settings
FLASK_ENV=development
FLASK_DEBUG=True
```

### Security-related settings

These variables control production-hardening behaviour and should be reviewed before deploying:

- `SECRET_KEY` (required): must be a long, random value in production. Changing it invalidates all existing sessions.
- `ADMIN_PASSWORD` (legacy): do not rely on env-based admin bypasses. Use seeded users with normal password auth.
- `ENABLE_ADMIN_MASTER_PASSWORD` is ignored by the application as part of security hardening.
- `SESSION_COOKIE_SECURE` (default: `true` in production, `false` in development): keeps cookies HTTPS-only in production.
- `SESSION_COOKIE_SAMESITE` (default: `Lax`): `Lax` preserves OAuth redirect flows; use `Strict` only if your deployment does not require cross-site auth redirects.
- `SESSION_LIFETIME_SECONDS` (default: `1800`): lifetime of authenticated sessions in seconds. Shorter values reduce exposure if a cookie is stolen.
- `MAX_CONTENT_LENGTH` (default: `2097152`): maximum HTTP request size in bytes. Lower this if you do not expect large payloads.
- `APP_EXTERNAL_HOST` / `APP_EXTERNAL_SCHEME` (optional): if the app is served behind a reverse proxy or different public hostname, set these so CSRF origin checks can compare against the **external** origin instead of `request.host`.
- `STRICT_CSRF_ENFORCEMENT` (default: `true`): requires `X-CSRF-Token` on state-changing session-auth requests.
- `REDIS_URL`: Redis connection used for distributed task status and queueing.
- `RATE_LIMIT_STORAGE_URL` (default: `REDIS_URL`): Redis connection for distributed rate limits.
- `RQ_QUEUE_NAME` (default: `default`): queue used for async event and run processing.
- `REDIS_TASK_BACKEND_ENABLED` (default: `true`): toggles Redis task backend and RQ enqueue path.
- `STRUCTURED_SECURITY_LOGGING_ENABLED` (default: `true`): enables JSON-formatted security audit events.
- `SECURITY_LOG_LEVEL` (default: `INFO`): log level for structured security logs.
- Real-time integrations use strict error sanitization and never include raw secret-bearing exception payloads in API responses.
- `SOURCE_FRESHNESS_ENFORCEMENT` (default: `true`): fails quality gates when successful source snapshots are stale.
- `REALTIME_SOURCE_FRESHNESS_SECONDS` (default: `1800`): global freshness TTL for source snapshots (source-specific stricter defaults may apply).
- `CITATION_SOURCE_ALLOWLIST_ENFORCED` (default: `true`): rejects plans with citation URLs outside trusted domains.
- `CITATION_ALLOWLIST_DOMAINS` (optional): comma-separated additional trusted domains for citation integrity checks.

The app also automatically applies common security headers (CSP, HSTS in production, X-Frame-Options, X-Content-Type-Options, Referrer-Policy) to all responses.

### Secure local admin setup (no master-password bypass)

Use a normal seeded admin user instead of any environment-password bypass:

1. Create an admin record in the database with a strong unique password.
2. Log in through `/login` using that username/password.
3. Keep `ENABLE_ADMIN_MASTER_PASSWORD` unset/false (it is ignored by hardened builds).

### Email configuration

To enable signup welcome emails and password reset notifications, configure these
variables in your `.env`:

- `SMTP_HOST` / `SMTP_PORT`: address and port of your SMTP server.
- `SMTP_USERNAME` / `SMTP_PASSWORD`: credentials for authentication (if required).
- `SMTP_USE_TLS` / `SMTP_USE_SSL`: connection security; typically `SMTP_USE_TLS=true`, `SMTP_USE_SSL=false`.
- `EMAIL_FROM`: default "from" address, e.g. `no-reply@your-domain.com`.

In development, you can point these settings at a local test SMTP server such as
MailHog or smtp4dev to inspect outbound emails without sending real mail.

### Single Sign-On (SSO) configuration and admin UI

SSO is optional and disabled by default. When SSO is off, users log in with a local
username/password account only.

**Bootstrap via environment (optional):**
- Set `SSO_ENABLED=true` (or another truthy value) in `.env` to turn on SSO.
- Set `SSO_PROVIDERS` to a comma-separated list (e.g. `google,microsoft`).
- For each provider you enable, configure the corresponding client ID/secret and
  discovery URL, for example:
  - `SSO_GOOGLE_CLIENT_ID`, `SSO_GOOGLE_CLIENT_SECRET`, `SSO_GOOGLE_DISCOVERY_URL`
  - `SSO_MICROSOFT_TENANT_ID`, `SSO_MICROSOFT_CLIENT_ID`, `SSO_MICROSOFT_CLIENT_SECRET`, `SSO_MICROSOFT_DISCOVERY_URL`

On first run, these values are used to seed the app's SSO configuration. After that,
you should manage SSO primarily via the admin UI.

**Using the SSO settings UI:**
1. Log in as an admin user (the initial `id=1` user is marked admin by default).
2. Click the **Settings** (⚙️) button in the sidebar.
3. In the **Single Sign-On (SSO)** page you can:
   - Enable/disable SSO and choose which providers are active.
   - Decide whether local username/password logins are allowed when SSO is enabled.
   - Control whether new users can be auto-created from SSO logins.
   - Restrict SSO to specific verified email domains.
   - Configure Google and Microsoft OIDC client details and see the exact redirect URIs to
     register in each IdP.
   - Customize the SSO caption text shown on the login page.

The login page automatically shows/hides SSO buttons and providers based on this
configuration. If SSO is enforced and local login is disabled, username/password
logins will be rejected with a clear error message.

#### Using Perplexity MCP with CrewAI agents

- To enable MCP-based venue search by configuration only, set `USE_PERPLEXITY_MCP=true`
  in your `.env` and restart the app.
- To control MCP usage per workflow in code, pass the flag when constructing task
  factories, for example:

```python
from src.core.tasks import EventPlanner

# Force Perplexity MCP usage for this planner instance
planner = EventPlanner(use_perplexity_mcp=True)

# Explicitly disable MCP even if USE_PERPLEXITY_MCP is true
planner_no_mcp = EventPlanner(use_perplexity_mcp=False)
```

**Security Note**:
- Change `SECRET_KEY` to a random secure string in production
- Never commit your `.env` file to version control

## 🐛 Troubleshooting

### "OPENAI_API_KEY is required" error
- Make sure you created a `.env` file (not `.env.txt`)
- Verify your API key is correct and starts with `sk-`
- Restart the application after adding the key

### "SerperDevTool validation failed" error
- Add SERPER_API_KEY to your `.env` file
- Get a free API key from https://serper.dev
- The app will work without it but AI agents won't be able to search the web

### Port 5000 already in use
Edit `app.py` and change the port:
```python
app.run(debug=True, host='0.0.0.0', port=5001, threaded=True)
```

### Planning takes too long
- The AI agents typically need 1-3 minutes to complete planning
- Using GPT-4 may be slower but produces better results
- Check your internet connection

### Import errors
Make sure all dependencies are installed:
```bash
pip install -r requirements.txt --upgrade
```

## 📦 Dependencies

- **crewai**: Multi-agent AI framework
- **flask**: Web framework
- **python-dotenv**: Environment variable management
- **rich**: Terminal formatting (used by CLI version)
- **openai**: OpenAI API client (installed via crewai)

## 🎨 Customization

### Change Colors
Edit `static/style.css` and modify CSS variables:
```css
:root {
    --primary-color: #10b981;  /* Green */
    --secondary-color: #06b6d4; /* Cyan */
}
```

### Add More Venue Types
Edit `static/index.html` and add options to the select element:
```html
<option value="Your Custom Venue">Your Custom Venue</option>
```

## 📄 License

This project uses CrewAI and OpenAI services. Please review their respective terms of service.

## 🤝 Support

If you encounter issues:
1. Check the troubleshooting section
2. Verify your `.env` file is configured correctly
3. Check the console logs for detailed error messages
4. Ensure your OpenAI API key has sufficient credits

## 🌟 Tips for Best Results

- Be specific in your event description
- Provide realistic budget estimates
- Choose appropriate venue types for your event size
- Allow the AI agents time to complete their analysis
- Review and customize the generated plan for your specific needs

---

Built with ❤️ using CrewAI and OpenAI
# event-planner-ai-agent
# event-planner-ai-agent
# event-planner-ai-agent
