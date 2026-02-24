import os
import sys
import uuid

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
os.environ.setdefault('OPENAI_API_KEY', 'test-key')
os.environ.setdefault('SECRET_KEY', 'test-secret')
os.environ.setdefault('DATABASE_URL', 'sqlite:///:memory:')
os.environ['APP_EXTERNAL_HOST'] = 'localhost'
os.environ['APP_EXTERNAL_SCHEME'] = 'http'

import pytest

import app as app_module
from models import User, db
from src.web.tenancy import ensure_default_tenant_for_user


@pytest.fixture(scope='function', autouse=True)
def app_context():
    app = app_module.app
    with app.app_context():
        db.drop_all()
        db.create_all()
        user = User(username='rl-user', email='rl@example.com')
        user.set_password('StrongPass123!')
        db.session.add(user)
        db.session.commit()
        tenant = ensure_default_tenant_for_user(user)
        yield {'app': app, 'user_id': user.id, 'tenant_id': tenant.id}
        db.session.remove()


@pytest.fixture
def client(app_context):
    return app_context['app'].test_client()


def _login_session(client, user_id: int, tenant_id: int):
    with client.session_transaction() as sess:
        sess['logged_in'] = True
        sess['user_id'] = user_id
        sess['username'] = 'rl-user'
        sess['tenant_id'] = tenant_id


def _csrf_headers(client):
    token_resp = client.get('/api/csrf-token', base_url='http://localhost')
    token = token_resp.get_json()['csrf_token']
    return {
        'X-CSRF-Token': token,
        'Origin': 'http://localhost',
        'Content-Type': 'application/json',
    }


def test_follow_up_rate_limit_returns_429_with_retry_after(app_context, client):
    _login_session(client, app_context['user_id'], app_context['tenant_id'])

    old_max = app_module.FOLLOW_UP_MAX_ATTEMPTS
    old_window = app_module.FOLLOW_UP_WINDOW_SECONDS
    app_module.FOLLOW_UP_MAX_ATTEMPTS = 1
    app_module.FOLLOW_UP_WINDOW_SECONDS = 60

    task_id = str(uuid.uuid4())
    headers = _csrf_headers(client)

    try:
        first = client.post(
            f'/api/follow-up/{task_id}',
            json={'question': 'hello'},
            headers=headers,
            base_url='http://localhost',
        )
        assert first.status_code in (404, 409)

        second = client.post(
            f'/api/follow-up/{task_id}',
            json={'question': 'hello again'},
            headers=headers,
            base_url='http://localhost',
        )
        assert second.status_code == 429
        payload = second.get_json()
        assert payload['code'] == 'follow_up_rate_limited'
        assert isinstance(payload.get('retry_after_seconds'), int)
        assert payload['retry_after_seconds'] >= 1
    finally:
        app_module.FOLLOW_UP_MAX_ATTEMPTS = old_max
        app_module.FOLLOW_UP_WINDOW_SECONDS = old_window
