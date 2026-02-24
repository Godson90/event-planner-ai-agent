import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
os.environ.setdefault('OPENAI_API_KEY', 'test-key')
os.environ.setdefault('SECRET_KEY', 'test-secret')
os.environ.setdefault('DATABASE_URL', 'sqlite:///:memory:')

import pytest

import app as app_module
from models import User, db


@pytest.fixture(scope='function', autouse=True)
def app_context():
    app = app_module.app
    with app.app_context():
        db.drop_all()
        db.create_all()
        yield app
        db.session.remove()


@pytest.fixture
def client(app_context):
    return app_context.test_client()


def test_login_success_with_password_hash(client):
    user = User(username='alice', email='alice@example.com')
    user.set_password('StrongPass123!')
    db.session.add(user)
    db.session.commit()

    response = client.post(
        '/api/login',
        json={'username': 'alice', 'password': 'StrongPass123!'},
        environ_overrides={'REMOTE_ADDR': '10.10.0.1'},
    )
    assert response.status_code == 200
    payload = response.get_json()
    assert payload['success'] is True


def test_login_invalid_credentials_returns_401(client):
    user = User(username='alice', email='alice@example.com')
    user.set_password('StrongPass123!')
    db.session.add(user)
    db.session.commit()

    response = client.post(
        '/api/login',
        json={'username': 'alice', 'password': 'wrong-pass'},
        environ_overrides={'REMOTE_ADDR': '10.10.0.2'},
    )
    assert response.status_code == 401
    payload = response.get_json()
    assert payload['success'] is False


def test_login_rate_limit_returns_429_with_retry_after(client):
    old_max = app_module.LOGIN_MAX_ATTEMPTS
    old_window = app_module.LOGIN_WINDOW_SECONDS
    app_module.LOGIN_MAX_ATTEMPTS = 1
    app_module.LOGIN_WINDOW_SECONDS = 60

    try:
        first = client.post(
            '/api/login',
            json={'username': 'missing', 'password': 'bad'},
            environ_overrides={'REMOTE_ADDR': '10.10.0.3'},
        )
        assert first.status_code == 401

        second = client.post(
            '/api/login',
            json={'username': 'missing', 'password': 'bad'},
            environ_overrides={'REMOTE_ADDR': '10.10.0.3'},
        )
        assert second.status_code == 429
        payload = second.get_json()
        assert payload['code'] == 'login_rate_limited'
        assert isinstance(payload.get('retry_after_seconds'), int)
        assert payload['retry_after_seconds'] >= 1
    finally:
        app_module.LOGIN_MAX_ATTEMPTS = old_max
        app_module.LOGIN_WINDOW_SECONDS = old_window
