import os
import sys
import uuid

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
os.environ.setdefault('OPENAI_API_KEY', 'test-key')
os.environ.setdefault('SECRET_KEY', 'test-secret')
os.environ.setdefault('DATABASE_URL', 'sqlite:///:memory:')

import pytest

import app as app_module
from models import Event, User, db
from src.web.tenancy import ensure_default_tenant_for_user


@pytest.fixture(scope='function', autouse=True)
def app_context():
    app = app_module.app
    with app.app_context():
        db.drop_all()
        db.create_all()

        user_a = User(username='alice', email='alice@example.com')
        user_a.set_password('StrongPass123!')
        user_b = User(username='bob', email='bob@example.com')
        user_b.set_password('StrongPass123!')
        db.session.add(user_a)
        db.session.add(user_b)
        db.session.commit()

        tenant_a = ensure_default_tenant_for_user(user_a)
        tenant_b = ensure_default_tenant_for_user(user_b)

        event = Event(
            task_id=str(uuid.uuid4()),
            user_id=user_a.id,
            tenant_id=tenant_a.id,
            event_topic='Private Event',
            event_description='Only Alice can access this',
            event_city='Austin',
            budget=1000,
            venue_type='Conference Hall',
            result='secret result',
        )
        db.session.add(event)
        db.session.commit()

        yield {
            'app': app,
            'user_a_id': user_a.id,
            'tenant_a_id': tenant_a.id,
            'user_b_id': user_b.id,
            'tenant_b_id': tenant_b.id,
            'task_id': event.task_id,
        }
        db.session.remove()


@pytest.fixture
def client(app_context):
    return app_context['app'].test_client()


def _as_user(client, user_id: int, username: str, tenant_id: int):
    with client.session_transaction() as sess:
        sess['logged_in'] = True
        sess['user_id'] = user_id
        sess['username'] = username
        sess['tenant_id'] = tenant_id


def test_user_cannot_fetch_other_users_event(app_context, client):
    _as_user(client, app_context['user_b_id'], 'bob', app_context['tenant_b_id'])

    response = client.get(f"/api/event/{app_context['task_id']}")
    assert response.status_code == 404


def test_user_cannot_fetch_other_users_task_status(app_context, client):
    task_id = str(uuid.uuid4())
    app_module.task_store.create_task(
        task_id,
        {
            'status': 'completed',
            'message': 'done',
            'result': 'secret',
            'user_id': app_context['user_a_id'],
            'tenant_id': app_context['tenant_a_id'],
        },
    )

    _as_user(client, app_context['user_b_id'], 'bob', app_context['tenant_b_id'])
    response = client.get(f'/api/status/{task_id}')
    assert response.status_code == 404
