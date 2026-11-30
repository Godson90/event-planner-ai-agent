import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
os.environ.setdefault('OPENAI_API_KEY', 'test-key')
os.environ.setdefault('SECRET_KEY', 'test-secret')
os.environ.setdefault('DATABASE_URL', 'sqlite:///:memory:')
os.environ['APP_EXTERNAL_HOST'] = 'localhost'
os.environ['APP_EXTERNAL_SCHEME'] = 'http'

import pytest

import app as app_module
from models import User, db


@pytest.fixture(scope='function', autouse=True)
def app_context():
    app = app_module.app
    with app.app_context():
        db.drop_all()
        db.create_all()
        user = User(username='csrf-user', email='csrf@example.com')
        user.set_password('StrongPass123!')
        db.session.add(user)
        db.session.commit()
        yield app
        db.session.remove()


@pytest.fixture
def client(app_context):
    return app_context.test_client()


def _login_session(client):
    with client.session_transaction() as sess:
        sess['logged_in'] = True
        sess['user_id'] = 1
        sess['username'] = 'csrf-user'

def _expected_origin() -> str:
    return 'http://localhost'


def test_logout_without_csrf_token_is_blocked(client):
    _login_session(client)

    response = client.post('/api/logout', headers={'Origin': _expected_origin()}, base_url='http://localhost')
    assert response.status_code == 403
    payload = response.get_json()
    assert payload['code'] == 'csrf_invalid'


def test_logout_with_valid_csrf_token_succeeds(client):
    _login_session(client)

    token_resp = client.get('/api/csrf-token', base_url='http://localhost')
    assert token_resp.status_code == 200
    token = token_resp.get_json()['csrf_token']

    response = client.post(
        '/api/logout',
        headers={
            'Origin': _expected_origin(),
            'X-CSRF-Token': token,
        },
        base_url='http://localhost',
    )
    assert response.status_code == 200
    payload = response.get_json()
    assert payload['success'] is True
