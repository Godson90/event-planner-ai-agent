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
from models import Event, User, db
from src.web.tenancy import ensure_default_tenant_for_user


@pytest.fixture(scope='function', autouse=True)
def app_context():
    app = app_module.app
    with app.app_context():
        db.drop_all()
        db.create_all()

        user = User(username='planv2-user', email='planv2@example.com')
        user.set_password('StrongPass123!')
        db.session.add(user)
        db.session.commit()

        tenant = ensure_default_tenant_for_user(user)

        yield {
            'app': app,
            'user_id': user.id,
            'tenant_id': tenant.id,
        }

        db.session.remove()


@pytest.fixture
def client(app_context):
    return app_context['app'].test_client()


def _as_user(client, user_id: int, tenant_id: int):
    with client.session_transaction() as sess:
        sess['logged_in'] = True
        sess['user_id'] = user_id
        sess['username'] = 'planv2-user'
        sess['tenant_id'] = tenant_id


def _csrf_headers(client):
    token_resp = client.get('/api/csrf-token', base_url='http://localhost')
    token = token_resp.get_json()['csrf_token']
    return {
        'Origin': 'http://localhost',
        'X-CSRF-Token': token,
        'Content-Type': 'application/json',
    }


def test_status_includes_stage_quality_metadata(app_context, client):
    task_id = str(uuid.uuid4())
    _as_user(client, app_context['user_id'], app_context['tenant_id'])

    app_module.task_store.create_task(
        task_id,
        {
            'status': 'running',
            'stage': 'stage_e_quality_gate',
            'message': 'Running gates',
            'quality_gates': {
                'budget_integrity': {'passed': True, 'message': 'ok'},
            },
            'quality_score': 88.5,
            'revision_count': 1,
            'user_id': app_context['user_id'],
            'tenant_id': app_context['tenant_id'],
        },
    )

    response = client.get(f'/api/status/{task_id}')
    assert response.status_code == 200
    payload = response.get_json()
    assert payload['success'] is True
    assert payload['stage'] == 'stage_e_quality_gate'
    assert payload['revision_count'] == 1
    assert payload['quality_score'] == 88.5
    assert isinstance(payload['quality_gates'], dict)


def test_event_returns_structured_plan_sections(app_context, client):
    task_id = str(uuid.uuid4())
    _as_user(client, app_context['user_id'], app_context['tenant_id'])

    event = Event(
        task_id=task_id,
        user_id=app_context['user_id'],
        tenant_id=app_context['tenant_id'],
        event_topic='Executive Summit',
        event_description='Leadership annual summit',
        event_city='Austin, TX',
        budget=50000,
        venue_type='Conference Hall',
        result='## Budget Breakdown\n- Venue: $20,000',
        plan_json={
            'recommended_plan': {'event_topic': 'Executive Summit'},
            'citations': [{'url': 'https://example.com', 'title': 'Source 1', 'retrieved_at': '2026-01-01T00:00:00Z', 'claim_refs': ['budget']}],
            'assumptions': ['Prices may vary'],
            'risk_register': [{'risk': 'Weather', 'probability': 'Low', 'impact': 'Medium', 'mitigation': 'Backup indoor space'}],
        },
        quality_gates={'budget_integrity': {'passed': True, 'message': 'ok'}},
        quality_score=90.0,
        revision_count=0,
        last_stage='stage_f_final_compose',
    )
    db.session.add(event)
    db.session.commit()

    response = client.get(f'/api/event/{task_id}')
    assert response.status_code == 200
    payload = response.get_json()
    assert payload['success'] is True
    assert isinstance(payload['plan_json'], dict)
    assert isinstance(payload['citations'], list)
    assert isinstance(payload['assumptions'], list)
    assert isinstance(payload['risk_register'], list)
    assert payload['quality_score'] == 90.0


def test_follow_up_invalid_mode_is_rejected(app_context, client):
    _as_user(client, app_context['user_id'], app_context['tenant_id'])
    headers = _csrf_headers(client)
    limit_key = f"ratelimit:follow_up:{app_context['tenant_id']}:{app_context['user_id']}"

    try:
        response = client.post(
            f"/api/follow-up/{uuid.uuid4()}",
            json={'question': 'Explain the budget', 'mode': 'invalid-mode'},
            headers=headers,
            base_url='http://localhost',
        )
    finally:
        app_module.rate_limiter.reset(limit_key)

    assert response.status_code == 400
    payload = response.get_json()
    assert payload['success'] is False
    assert payload['error'] == 'Invalid mode'


def test_follow_up_allows_needs_revision_status(app_context, client, monkeypatch):
    _as_user(client, app_context['user_id'], app_context['tenant_id'])
    headers = _csrf_headers(client)
    task_id = str(uuid.uuid4())
    limit_key = f"ratelimit:follow_up:{app_context['tenant_id']}:{app_context['user_id']}"

    app_module.task_store.create_task(
        task_id,
        {
            'status': 'needs_revision',
            'message': 'Quality gate failed',
            'result': '# Professional Event Plan\\n\\n## Budget Breakdown\\n- Venue: $20,000',
            'venue_data': {'website': 'https://example.com'},
            'event_details': {
                'event_topic': 'Leadership Offsite',
                'event_description': 'Team strategy retreat',
                'event_city': 'Austin, TX',
                'tentative_date': '2026-06-10',
                'event_date_mode': 'single',
                'event_start_date': None,
                'event_end_date': None,
                'event_date_display': '2026-06-10',
                'expected_participants': 120,
                'budget': 85000,
                'venue_type': 'Conference Hall',
            },
            'conversation': [],
            'user_id': app_context['user_id'],
            'tenant_id': app_context['tenant_id'],
            'plan_json': {
                'citations': [
                    {
                        'url': 'https://example.com',
                        'title': 'Source',
                        'retrieved_at': '2026-01-01T00:00:00Z',
                        'claim_refs': ['budget'],
                    }
                ]
            },
            'quality_gates': {'evidence_integrity': {'passed': False, 'message': 'Missing references'}},
            'quality_score': 70.0,
            'revision_count': 2,
        },
    )

    def _fake_followup(**kwargs):
        return [
            app_module.VariantAnswer(
                id='variant_1',
                label='Option 1',
                description='Simple grounded answer',
                markdown='Use lower-tier catering and keep venue fixed.',
            )
        ]

    monkeypatch.setattr(app_module, 'generate_multi_variant_follow_up_answers', _fake_followup)

    try:
        response = client.post(
            f'/api/follow-up/{task_id}',
            json={'question': 'How do we reduce cost by 10%', 'mode': 're-optimize-budget'},
            headers=headers,
            base_url='http://localhost',
        )
    finally:
        app_module.rate_limiter.reset(limit_key)

    assert response.status_code == 200
    payload = response.get_json()
    assert payload['success'] is True
    assert payload['mode'] == 're-optimize-budget'
    assert isinstance(payload.get('grounding_score'), (int, float))
