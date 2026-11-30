document.addEventListener('DOMContentLoaded', () => {
  loadProfilePage();
  wireLogoutButton();
});

let csrfToken = null;

async function loadProfilePage() {
  const usernameTitleEl = document.getElementById('profile-username');
  const emailSubtitleEl = document.getElementById('profile-email');
  const usernameValueEl = document.getElementById('profile-username-value');
  const emailValueEl = document.getElementById('profile-email-value');
  const adminPillEl = document.getElementById('profile-admin-pill');
  const tenantIdEl = document.getElementById('profile-tenant-id');
  const tenantRoleEl = document.getElementById('profile-tenant-role');
  const planNameEl = document.getElementById('profile-plan-name');
  const eventsMonthEl = document.getElementById('profile-events-month');
  const eventsTotalEl = document.getElementById('profile-events-total');

  try {
    const res = await fetch('/api/profile');
    if (!res.ok) {
      usernameTitleEl.textContent = 'Profile unavailable';
      emailSubtitleEl.textContent = '';
      return;
    }
    const data = await res.json().catch(() => null);
    if (!data || !data.success || !data.data || !data.data.user) {
      usernameTitleEl.textContent = 'Profile unavailable';
      emailSubtitleEl.textContent = '';
      return;
    }

    const user = data.data.user;
    const tenant = data.data.tenant || {};
    const usage = data.data.usage || {};

    usernameTitleEl.textContent = user.username || user.email || 'Unknown user';
    emailSubtitleEl.textContent = user.email || '';

    if (usernameValueEl) usernameValueEl.textContent = user.username || '—';
    if (emailValueEl) emailValueEl.textContent = user.email || '—';

    if (adminPillEl) {
      adminPillEl.textContent = user.is_admin ? 'Admin' : 'Standard user';
    }

    if (tenantIdEl) {
      tenantIdEl.textContent = tenant.id != null ? String(tenant.id) : '';
    }
    if (tenantRoleEl) {
      tenantRoleEl.textContent = tenant.role ? String(tenant.role) : '';
    }
    const planMeta = tenant.plan || {};
    const planLabel = planMeta.label ? String(planMeta.label) : 'Standard';
    const limit = typeof planMeta.monthly_event_limit === 'number' ? planMeta.monthly_event_limit : null;

    if (planNameEl) {
      if (limit != null) {
        planNameEl.textContent = `${planLabel} (up to ${limit} events/mo)`;
      } else {
        planNameEl.textContent = `${planLabel} (unlimited events)`;
      }
    }
    if (eventsMonthEl) {
      const monthCount = typeof usage.events_this_month === 'number' ? usage.events_this_month : 0;
      if (limit != null) {
        eventsMonthEl.textContent = `${monthCount} of ${limit}`;
      } else {
        eventsMonthEl.textContent = String(monthCount);
      }
    }
    if (eventsTotalEl) {
      const total = typeof usage.events_total === 'number' ? usage.events_total : 0;
      eventsTotalEl.textContent = String(total);
    }
  } catch (err) {
    console.error('Failed to load profile page:', err);
    if (usernameTitleEl) usernameTitleEl.textContent = 'Profile unavailable';
    if (emailSubtitleEl) emailSubtitleEl.textContent = '';
  }
}

function wireLogoutButton() {
  const logoutBtn = document.getElementById('logout-btn');
  if (!logoutBtn) return;

  logoutBtn.addEventListener('click', async () => {
    if (!confirm('Are you sure you want to logout?')) return;

    try {
      const headers = await getJsonHeaders();
      const response = await fetch('/api/logout', {
        method: 'POST',
        headers,
      });

      if (response.ok) {
        window.location.href = '/login';
      } else {
        alert('Logout failed. Please try again.');
      }
    } catch (error) {
      console.error('Logout error:', error);
      alert('Logout failed. Please try again.');
    }
  });
}

async function getCsrfToken() {
  if (csrfToken) return csrfToken;
  const response = await fetch('/api/csrf-token');
  if (!response.ok) return null;
  const headerToken = response.headers.get('X-CSRF-Token');
  const data = await response.json().catch(() => null);
  csrfToken = headerToken || (data && data.csrf_token) || null;
  return csrfToken;
}

async function getJsonHeaders() {
  const headers = {
    'Content-Type': 'application/json',
  };
  const token = await getCsrfToken();
  if (token) {
    headers['X-CSRF-Token'] = token;
  }
  return headers;
}
