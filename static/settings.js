document.addEventListener('DOMContentLoaded', () => {
    const mobileMenuToggle = document.getElementById('mobile-menu-toggle');
    const sidebar = document.getElementById('sidebar');
    const logoutBtn = document.getElementById('logout-btn');

    const form = document.getElementById('sso-form');
    const saveBtn = document.getElementById('sso-save-btn');
    const resetBtn = document.getElementById('sso-reset-btn');
    const errorEl = document.getElementById('sso-error');
    const successEl = document.getElementById('sso-success');

    const ssoEnabledEl = document.getElementById('sso-enabled');
    const providerGoogleEl = document.getElementById('provider-google');
    const providerMicrosoftEl = document.getElementById('provider-microsoft');
    const allowLocalLoginEl = document.getElementById('allow-local-login');
    const allowSsoSignupEl = document.getElementById('allow-sso-signup');
    const allowedDomainsEl = document.getElementById('allowed-email-domains');

    const googleClientIdEl = document.getElementById('google-client-id');
    const googleClientSecretEl = document.getElementById('google-client-secret');
    const googleDiscoveryUrlEl = document.getElementById('google-discovery-url');
    const googleRedirectUriEl = document.getElementById('google-redirect-uri');
    const googleSecretHelpEl = document.getElementById('google-secret-help');

    const msTenantIdEl = document.getElementById('microsoft-tenant-id');
    const msClientIdEl = document.getElementById('microsoft-client-id');
    const msClientSecretEl = document.getElementById('microsoft-client-secret');
    const msDiscoveryUrlEl = document.getElementById('microsoft-discovery-url');
    const msRedirectUriEl = document.getElementById('microsoft-redirect-uri');
    const msSecretHelpEl = document.getElementById('microsoft-secret-help');

    const loginSsoCaptionEl = document.getElementById('login-sso-caption');

    let currentConfig = null;
    let csrfToken = null;

    function showError(msg) {
        if (errorEl) {
            errorEl.textContent = msg;
            errorEl.style.display = 'block';
        }
        if (successEl) {
            successEl.style.display = 'none';
        }
    }

    function showSuccess(msg) {
        if (successEl) {
            successEl.textContent = msg;
            successEl.style.display = 'block';
        }
        if (errorEl) {
            errorEl.style.display = 'none';
        }
    }

    function clearMessages() {
        if (errorEl) errorEl.style.display = 'none';
        if (successEl) successEl.style.display = 'none';
    }

    function applyConfig(config) {
        currentConfig = config;

        ssoEnabledEl.checked = !!config.sso_enabled;
        const providers = Array.isArray(config.enabled_providers) ? config.enabled_providers : [];
        providerGoogleEl.checked = providers.includes('google');
        providerMicrosoftEl.checked = providers.includes('microsoft');
        allowLocalLoginEl.checked = !!config.allow_local_login;
        allowSsoSignupEl.checked = !!config.allow_sso_signup;
        allowedDomainsEl.value = config.allowed_email_domains || '';

        googleClientIdEl.value = config.google_client_id || '';
        googleDiscoveryUrlEl.value = config.google_discovery_url || '';
        googleRedirectUriEl.textContent = (config.redirect_uris && config.redirect_uris.google) || '';
        if (config.google_client_has_secret) {
            googleSecretHelpEl.textContent = 'A client secret is already configured. Leave blank to keep it unchanged.';
        } else {
            googleSecretHelpEl.textContent = 'No client secret configured yet.';
        }
        googleClientSecretEl.value = '';

        msTenantIdEl.value = config.microsoft_tenant_id || '';
        msClientIdEl.value = config.microsoft_client_id || '';
        msDiscoveryUrlEl.value = config.microsoft_discovery_url || '';
        msRedirectUriEl.textContent = (config.redirect_uris && config.redirect_uris.microsoft) || '';
        if (config.microsoft_client_has_secret) {
            msSecretHelpEl.textContent = 'A client secret is already configured. Leave blank to keep it unchanged.';
        } else {
            msSecretHelpEl.textContent = 'No client secret configured yet.';
        }
        msClientSecretEl.value = '';

        loginSsoCaptionEl.value = config.login_sso_caption || '';
    }

    async function loadConfig() {
        clearMessages();
        try {
            const resp = await fetch('/api/admin/sso-config');
            if (!resp.ok) {
                showError('Failed to load SSO configuration.');
                return;
            }
            const data = await resp.json().catch(() => null);
            if (!data || !data.success || !data.data) {
                showError('Unexpected response loading SSO configuration.');
                return;
            }
            applyConfig(data.data);
        } catch (err) {
            console.error('Error loading SSO config:', err);
            showError('Error loading SSO configuration. Check console logs.');
        }
    }

    function buildPayload() {
        const ssoEnabled = ssoEnabledEl.checked;
        const providers = [];
        if (providerGoogleEl.checked) providers.push('google');
        if (providerMicrosoftEl.checked) providers.push('microsoft');

        const payload = {
            sso_enabled: ssoEnabled,
            enabled_providers: providers,
            allow_local_login: allowLocalLoginEl.checked,
            allow_sso_signup: allowSsoSignupEl.checked,
            allowed_email_domains: allowedDomainsEl.value.trim(),
            google_client_id: googleClientIdEl.value.trim(),
            google_discovery_url: googleDiscoveryUrlEl.value.trim(),
            microsoft_tenant_id: msTenantIdEl.value.trim(),
            microsoft_client_id: msClientIdEl.value.trim(),
            microsoft_discovery_url: msDiscoveryUrlEl.value.trim(),
            login_sso_caption: loginSsoCaptionEl.value.trim(),
        };

        const newGoogleSecret = googleClientSecretEl.value.trim();
        if (newGoogleSecret) {
            payload.google_client_secret = newGoogleSecret;
        }
        const newMsSecret = msClientSecretEl.value.trim();
        if (newMsSecret) {
            payload.microsoft_client_secret = newMsSecret;
        }

        return payload;
    }

    function clientValidate(payload) {
        if (!payload.sso_enabled) return null;

        const errors = {};
        const providers = payload.enabled_providers || [];

        if (providers.includes('google')) {
            const hasId = !!payload.google_client_id;
            const hasSecret = !!payload.google_client_secret || (currentConfig && currentConfig.google_client_has_secret);
            const hasDiscovery = !!payload.google_discovery_url;
            if (!hasId || !hasSecret || !hasDiscovery) {
                errors.google = 'Google client ID, secret, and discovery URL are required when Google SSO is enabled.';
            }
        }

        if (providers.includes('microsoft')) {
            const hasTenant = !!payload.microsoft_tenant_id || (currentConfig && currentConfig.microsoft_tenant_id);
            const hasId = !!payload.microsoft_client_id;
            const hasSecret = !!payload.microsoft_client_secret || (currentConfig && currentConfig.microsoft_client_has_secret);
            const hasDiscovery = !!payload.microsoft_discovery_url;
            if (!hasTenant || !hasId || !hasSecret || !hasDiscovery) {
                errors.microsoft = 'Microsoft tenant ID, client ID, secret, and discovery URL are required when Microsoft SSO is enabled.';
            }
        }

        if (payload.allowed_email_domains) {
            const parts = payload.allowed_email_domains.split(',').map(p => p.trim()).filter(Boolean);
            for (const d of parts) {
                if (d.includes(' ') || !d.includes('.')) {
                    errors.allowed_email_domains = 'Domains must be comma-separated hostnames (e.g. example.com, corp.example.com).';
                    break;
                }
            }
        }

        return Object.keys(errors).length ? errors : null;
    }

    async function saveConfig(event) {
        event.preventDefault();
        clearMessages();
        saveBtn.disabled = true;

        const payload = buildPayload();
        const clientErrors = clientValidate(payload);
        if (clientErrors) {
            const parts = Object.values(clientErrors);
            showError(parts.join(' '));
            saveBtn.disabled = false;
            return;
        }

        try {
            const headers = await getJsonHeaders();
            const resp = await fetch('/api/admin/sso-config', {
                method: 'PUT',
                headers,
                body: JSON.stringify(payload),
            });

            const data = await resp.json().catch(() => null);
            if (!resp.ok || !data || !data.success) {
                const msg = (data && data.error) || 'Failed to save SSO configuration.';
                showError(msg);
                saveBtn.disabled = false;
                return;
            }

            showSuccess('SSO configuration saved.');
            await loadConfig();
        } catch (err) {
            console.error('Error saving SSO config:', err);
            showError('Error saving SSO configuration. Check console logs.');
        } finally {
            saveBtn.disabled = false;
        }
    }

    function handleReset() {
        if (!currentConfig) {
            loadConfig();
        } else {
            applyConfig(currentConfig);
            clearMessages();
        }
    }

    // Basic sidebar toggle for mobile
    if (mobileMenuToggle && sidebar) {
        mobileMenuToggle.addEventListener('click', () => {
            sidebar.classList.toggle('active');
            mobileMenuToggle.classList.toggle('active');
        });
    }

    if (logoutBtn) {
        logoutBtn.addEventListener('click', async () => {
            if (!confirm('Are you sure you want to logout?')) return;
            try {
                const headers = await getJsonHeaders();
                const resp = await fetch('/api/logout', {
                    method: 'POST',
                    headers,
                });
                if (resp.ok) {
                    window.location.href = '/login';
                } else {
                    alert('Logout failed.');
                }
            } catch (err) {
                console.error('Logout error:', err);
                alert('Logout failed.');
            }
        });
    }

    if (form) {
        form.addEventListener('submit', saveConfig);
    }
    if (resetBtn) {
        resetBtn.addEventListener('click', handleReset);
    }

    loadConfig();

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
        const headers = { 'Content-Type': 'application/json' };
        const token = await getCsrfToken();
        if (token) {
            headers['X-CSRF-Token'] = token;
        }
        return headers;
    }
});
