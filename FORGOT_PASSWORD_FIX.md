# Forgot Password Endpoint Fix

## Problem
The POST `/api/forgot-password` endpoint was hanging indefinitely, causing the frontend to wait forever without receiving a response.

## Root Causes Identified

### 1. **Blocking Email Send (Primary Issue)**
The `send_email()` function was called synchronously in the request handler, blocking the HTTP response until the email was sent. If the SMTP server was slow or unreachable, the request would hang indefinitely.

### 2. **Missing SMTP Timeouts**
The `smtplib.SMTP()` and `smtplib.SMTP_SSL()` calls had no timeout parameter, meaning they could block forever on DNS resolution, connection, or TLS handshake.

### 3. **Origin Checking in Development**
The `_is_safe_origin()` function didn't normalize localhost vs 127.0.0.1, which could cause issues with CSRF-protected endpoints during development.

## Fixes Implemented

### 1. Added SMTP Timeouts (`src/utils/email_sender.py`)
```python
# Use a 10-second timeout for SMTP connections to prevent indefinite blocking
smtp_timeout = int(os.getenv("SMTP_TIMEOUT", "10"))

if use_ssl:
    with smtplib.SMTP_SSL(smtp_host, smtp_port, timeout=smtp_timeout) as server:
        # ...
else:
    with smtplib.SMTP(smtp_host, smtp_port, timeout=smtp_timeout) as server:
        # ...
```

**Impact**: SMTP operations now timeout after 10 seconds (configurable via `SMTP_TIMEOUT` env var), preventing indefinite blocking.

### 2. Made Email Sending Non-Blocking (`app.py`)
```python
# Send email in background thread to avoid blocking the response
email_thread = threading.Thread(
    target=send_email,
    args=(user.email, subject, text_body),
    daemon=True
)
email_thread.start()
```

**Impact**: The HTTP response is returned immediately, and email sending happens in the background. Users no longer wait for email delivery.

**Applied to**:
- `/api/forgot-password` (JSON API)
- `/forgot-password` (HTML form handler)
- `/api/signup` (welcome email)

### 3. Improved Origin Checking (`app.py`)
Added normalization to treat `localhost` and `127.0.0.1` as equivalent during origin validation:

```python
def normalize_host(host: str) -> str:
    """Normalize localhost and 127.0.0.1 to a canonical form."""
    if host.startswith('localhost:') or host == 'localhost':
        return host.replace('localhost', '127.0.0.1')
    return host
```

**Impact**: CSRF protection now works consistently in development environments regardless of whether requests use localhost or 127.0.0.1.

### 4. Added Diagnostic Logging
Enhanced logging throughout the forgot-password flow to aid in debugging:
- Request received: IP address and timestamp
- Rate limit check results
- Email thread started confirmation
- Response sent confirmation

### 5. Frontend Improvements (`static/forgot_password.html`)
Added `credentials: 'same-origin'` to the fetch request to ensure cookies are sent with the request:

```javascript
const response = await fetch('/api/forgot-password', {
    method: 'POST',
    headers,
    credentials: 'same-origin',
    body: JSON.stringify({ email }),
});
```

### 6. Configuration (`env.example`)
Added `SMTP_TIMEOUT` setting to environment variable documentation:
```bash
#SMTP_TIMEOUT=10
```

## Testing

### Manual Testing Steps
1. Start the Flask server:
   ```bash
   python3 app.py
   ```

2. Navigate to `http://127.0.0.1:5000/forgot-password`

3. Enter an email address and submit the form

4. **Expected behavior**:
   - Response is returned immediately (within 1-2 seconds)
   - Success message appears: "If an account with that email exists, you will receive a password reset link shortly."
   - Email is sent in the background (check server logs)

### Log Messages to Look For
```
INFO /api/forgot-password: Request received from IP 127.0.0.1
INFO /api/forgot-password: Rate limit check passed for IP 127.0.0.1 (count: 0)
INFO /api/forgot-password: Email thread started for user@example.com
INFO /api/forgot-password: Returning success response (rate-limited: False)
INFO Email successfully sent to user@example.com with subject 'Reset your Event Planner AI password'
```

### Error Scenarios
If SMTP is misconfigured or unreachable:
- The response still returns immediately (success message)
- Email thread logs the error after timeout (10 seconds)
- User experience is not affected

## Configuration

### SMTP Settings (Optional)
If email functionality is needed, configure these environment variables:

```bash
SMTP_HOST=smtp.gmail.com
SMTP_PORT=587
SMTP_USERNAME=your-email@gmail.com
SMTP_PASSWORD=your-app-password
SMTP_USE_TLS=true
SMTP_USE_SSL=false
SMTP_TIMEOUT=10
EMAIL_FROM=no-reply@yourdomain.com
```

### Without SMTP Configuration
If `SMTP_HOST` is not set:
- The endpoint still works normally
- Email sending is skipped with a warning in logs
- Users see the same success message

## Benefits

1. **Immediate Response**: Users get instant feedback, regardless of email delivery status
2. **Fault Tolerance**: SMTP issues don't crash the endpoint or hang requests
3. **Better UX**: No more indefinite loading states
4. **Configurable**: Timeout can be adjusted via environment variable
5. **Consistent**: Same non-blocking approach applied to all email endpoints

## Files Modified

- `src/utils/email_sender.py` - Added SMTP timeouts
- `app.py` - Made email sending non-blocking, improved origin checking, added logging
- `static/forgot_password.html` - Added credentials to fetch request
- `.env.example` - Added SMTP_TIMEOUT documentation

## Backward Compatibility

All changes are backward compatible:
- Existing SMTP configurations continue to work
- Default timeout of 10 seconds is reasonable for most SMTP servers
- Email sending behavior is unchanged (still uses same SMTP settings)
- Frontend changes are non-breaking
