"""
Flask web application for Event Planner Crew.
Provides a simple web interface to interact with the event planning AI agents.
"""
import os
import json
import uuid
import threading
from datetime import datetime, timedelta
from typing import Dict, Any, Optional, List
from functools import wraps
from flask import Flask, render_template, request, jsonify, send_from_directory, session, redirect, url_for
from werkzeug.exceptions import BadRequest
from werkzeug.security import check_password_hash, generate_password_hash
from dotenv import load_dotenv

# Load environment variables from .env file
load_dotenv()

# Verify OpenAI API key is set
if not os.getenv('OPENAI_API_KEY'):
    print("\n" + "="*60)
    print("ERROR: OPENAI_API_KEY not found!")
    print("="*60)
    print("\nPlease follow these steps:")
    print("1. Copy .env.example to .env")
    print("2. Add your OpenAI API key to the .env file")
    print("3. Restart the application")
    print("\nExample:")
    print("  OPENAI_API_KEY=sk-your-actual-key-here")
    print("\n" + "="*60 + "\n")
    raise RuntimeError("OPENAI_API_KEY environment variable is required")

# Import from existing Event_Planner_Crew module
import sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), 'ai_agents'))

from ai_agents.Event_Planner_Crew import (
    initialize_crew,
    run_event_crew,
    validate_event_details,
    save_results,
    load_venue_details
)
from ai_agents.Document_Generator import generate_documents
from ai_agents.Log import LOGGER
from src.crews.event_planner.follow_up import generate_follow_up_answer
from src.utils.markdown_to_html import markdown_to_html

# Resolve project base directory and serve static assets from the top-level
# `static/` folder so that the Playwright tests (which expect URLs like
# `/static/app.js` and `/static/style.css`) see the correct files.
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATIC_DIR = os.path.join(BASE_DIR, 'static')

app = Flask(__name__, static_folder=STATIC_DIR, static_url_path='/static')
app.secret_key = os.getenv('SECRET_KEY', 'your-secret-key-change-in-production')
logger = LOGGER

# Simple user storage (use database in production)
USERS = {
    'admin': generate_password_hash(os.getenv('ADMIN_PASSWORD', 'admin123'))
}

# In-memory storage for task status (use Redis/DB for production)
tasks: Dict[str, Dict[str, Any]] = {}

# History storage directory
HISTORY_DIR = 'event_history'
os.makedirs(HISTORY_DIR, exist_ok=True)


# Authentication decorator
def login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'logged_in' not in session:
            return jsonify({'error': 'Authentication required'}), 401
        return f(*args, **kwargs)
    return decorated_function


def save_to_history(task_id: str, event_details: Dict[str, Any], result: str, venue_data: Optional[Dict]) -> None:
    """Save event to history with 30-day retention."""
    history_file = os.path.join(HISTORY_DIR, f"{task_id}.json")
    history_data = {
        'task_id': task_id,
        'event_details': event_details,
        'result': result,
        'venue_data': venue_data,
        'created_at': datetime.now().isoformat(),
        'expires_at': (datetime.now() + timedelta(days=30)).isoformat()
    }
    with open(history_file, 'w', encoding='utf-8') as f:
        json.dump(history_data, f, indent=2)


def cleanup_old_history() -> None:
    """Remove event history older than 30 days."""
    now = datetime.now()
    for filename in os.listdir(HISTORY_DIR):
        if not filename.endswith('.json'):
            continue
        filepath = os.path.join(HISTORY_DIR, filename)
        try:
            with open(filepath, 'r', encoding='utf-8') as f:
                data = json.load(f)
            expires_at = datetime.fromisoformat(data.get('expires_at', ''))
            if now > expires_at:
                os.remove(filepath)
                logger.info(f"Removed expired history: {filename}")
        except Exception as e:
            logger.error(f"Error cleaning up {filename}: {e}")


def get_history_list() -> List[Dict[str, Any]]:
    """Get list of all saved events."""
    cleanup_old_history()  # Clean up before listing
    events = []
    for filename in os.listdir(HISTORY_DIR):
        if not filename.endswith('.json'):
            continue
        filepath = os.path.join(HISTORY_DIR, filename)
        try:
            with open(filepath, 'r', encoding='utf-8') as f:
                data = json.load(f)
            events.append({
                'task_id': data['task_id'],
                'event_topic': data['event_details'].get('event_topic', 'Unknown'),
                'event_city': data['event_details'].get('event_city', 'Unknown'),
                'tentative_date': data['event_details'].get('tentative_date', 'Unknown'),
                'created_at': data['created_at']
            })
        except Exception as e:
            logger.error(f"Error reading history {filename}: {e}")

    # Sort by created_at descending
    events.sort(key=lambda x: x['created_at'], reverse=True)
    return events


def run_crew_async(task_id: str, event_details: Dict[str, Any]) -> None:
    """
    Run the event planning crew asynchronously in a background thread.

    Args:
        task_id: Unique identifier for this task
        event_details: Event information dictionary
    """
    try:
        tasks[task_id]['status'] = 'running'
        tasks[task_id]['message'] = 'Initializing AI agents...'
        logger.info(f"Task {task_id}: Starting event planning")

        # Initialize crew
        tasks[task_id]['message'] = 'AI agents initialized, planning your event...'
        crew, agents, task_manager = initialize_crew()

        # Run crew workflow - output as HTML
        tasks[task_id]['message'] = 'Generating comprehensive event plan...'
        result_str = run_event_crew(crew, event_details, output_format='html')

        # Load venue details if available
        venue_data = load_venue_details('venue_details.json')

        # Generate documents in DOCX format only
        base_filename = f"event_plan_{task_id}"
        generated_files = generate_documents(
            content=result_str,
            base_filename=base_filename,
            formats=['docx'],
            venue_data=venue_data
        )

        # Save to history
        save_to_history(task_id, event_details, result_str, venue_data)

        # Update task status
        tasks[task_id]['status'] = 'completed'
        tasks[task_id]['result'] = result_str
        tasks[task_id]['venue_data'] = venue_data
        tasks[task_id]['generated_files'] = generated_files
        tasks[task_id]['message'] = 'Event planning completed successfully!'

        logger.info(f"Task {task_id}: Completed successfully")

    except Exception as e:
        error_msg = str(e)
        tasks[task_id]['status'] = 'failed'
        tasks[task_id]['error'] = error_msg
        tasks[task_id]['message'] = f'Error: {error_msg}'
        logger.error(f"Task {task_id}: Failed - {error_msg}", exc_info=True)


@app.route('/')
def index():
    """Redirect to login if not authenticated, otherwise serve main page.

    We intentionally serve `index.html` from the top-level `static/` directory
    (configured via `app.static_folder`) so that the Playwright UI tests see the
    same frontend that is used in manual runs.
    """
    if 'logged_in' not in session:
        return redirect(url_for('login_page'))
    # Use Flask's static file helper so it respects `static_folder`.
    return app.send_static_file('index.html')


@app.route('/login')
def login_page():
    """Serve login page from the shared static directory."""
    if 'logged_in' in session:
        return redirect(url_for('index'))
    return app.send_static_file('login.html')


@app.route('/api/login', methods=['POST'])
def login():
    """Handle login."""
    data = request.get_json()
    username = data.get('username')
    password = data.get('password')

    if username in USERS and check_password_hash(USERS[username], password):
        session['logged_in'] = True
        session['username'] = username
        logger.info(f"User {username} logged in")
        return jsonify({'success': True, 'message': 'Login successful'})

    logger.warning(f"Failed login attempt for username: {username}")
    return jsonify({'success': False, 'error': 'Invalid credentials'}), 401


@app.route('/api/logout', methods=['POST'])
def logout():
    """Handle logout."""
    username = session.get('username', 'Unknown')
    session.clear()
    logger.info(f"User {username} logged out")
    return jsonify({'success': True, 'message': 'Logged out successfully'})


@app.route('/api/history', methods=['GET'])
@login_required
def get_history():
    """Get list of event history."""
    events = get_history_list()
    return jsonify({'success': True, 'events': events})


@app.route('/api/history/<task_id>', methods=['GET'])
@login_required
def get_history_detail(task_id: str):
    """Get detailed event history by task ID."""
    history_file = os.path.join(HISTORY_DIR, f"{task_id}.json")

    if not os.path.exists(history_file):
        return jsonify({'success': False, 'error': 'Event not found'}), 404

    try:
        with open(history_file, 'r', encoding='utf-8') as f:
            data = json.load(f)
        return jsonify({'success': True, 'data': data})
    except Exception as e:
        logger.error(f"Error reading history {task_id}: {e}")
        return jsonify({'success': False, 'error': 'Failed to load event'}), 500


@app.route('/api/plan-event', methods=['POST'])
@login_required
def plan_event():
    """
    API endpoint to initiate event planning.

    Request JSON:
        {
            "event_topic": str,
            "event_description": str,
            "event_city": str,
            "tentative_date": str (YYYY-MM-DD),
            "expected_participants": int,
            "budget": int,
            "venue_type": str
        }

    Returns:
        JSON with task_id for status polling
    """
    try:
        # Get event details from request
        event_details = request.get_json()

        if not event_details:
            raise BadRequest("No event details provided")

        # Validate required fields
        validate_event_details(event_details)

        # Validate date format
        try:
            datetime.strptime(event_details['tentative_date'], '%Y-%m-%d')
        except ValueError:
            raise BadRequest("Invalid date format. Use YYYY-MM-DD")

        # Generate unique task ID
        task_id = str(uuid.uuid4())

        # Initialize task status
        tasks[task_id] = {
            'status': 'pending',
            'message': 'Task queued',
            'event_details': event_details,
            'created_at': datetime.now().isoformat()
        }

        # Start background thread
        thread = threading.Thread(
            target=run_crew_async,
            args=(task_id, event_details),
            daemon=True
        )
        thread.start()

        logger.info(f"Task {task_id}: Created for event '{event_details.get('event_topic')}'")

        return jsonify({
            'success': True,
            'task_id': task_id,
            'message': 'Event planning initiated'
        }), 202

    except ValueError as e:
        logger.warning(f"Validation error: {e}")
        return jsonify({
            'success': False,
            'error': str(e)
        }), 400
    except BadRequest as e:
        logger.warning(f"Bad request: {e}")
        return jsonify({
            'success': False,
            'error': str(e.description)
        }), 400
    except Exception as e:
        logger.error(f"Unexpected error in plan_event: {e}", exc_info=True)
        return jsonify({
            'success': False,
            'error': 'An unexpected error occurred'
        }), 500


@app.route('/api/status/<task_id>', methods=['GET'])
@login_required
def get_status(task_id: str):
    """
    Get the status of an event planning task.

    Args:
        task_id: Unique task identifier

    Returns:
        JSON with task status, result (if completed), or error
    """
    if task_id not in tasks:
        return jsonify({
            'success': False,
            'error': 'Task not found'
        }), 404

    task_info = tasks[task_id]
    status = task_info['status']

    response = {
        'success': True,
        'task_id': task_id,
        'status': status,
        'message': task_info.get('message', '')
    }

    if status == 'completed':
        response['result'] = task_info.get('result', '')
        response['venue_data'] = task_info.get('venue_data')
        response['output_file'] = task_info.get('output_file')
    elif status == 'failed':
        response['error'] = task_info.get('error', 'Unknown error')

    return jsonify(response)


@app.route('/api/follow-up/<task_id>', methods=['POST'])
@login_required
def follow_up(task_id: str):
    """Answer a follow-up question about an existing event plan.

    The frontend sends the user's question for a previously completed task.
    We load the stored plan and venue data from the history JSON file and use
    the lightweight follow-up helper to generate a grounded markdown answer.
    """
    payload = request.get_json(silent=True) or {}
    question = (payload.get('question') or '').strip()

    if not question:
        return jsonify({'success': False, 'error': 'Question is required'}), 400

    history_file = os.path.join(HISTORY_DIR, f"{task_id}.json")
    if not os.path.exists(history_file):
        return jsonify({'success': False, 'error': 'Event not found'}), 404

    try:
        with open(history_file, 'r', encoding='utf-8') as f:
            history_data = json.load(f)
    except Exception as e:  # noqa: BLE001
        logger.error("Failed to read history for follow-up %s: %s", task_id, e, exc_info=True)
        return jsonify({'success': False, 'error': 'Failed to load event history'}), 500

    event_plan = history_data.get('result') or ''
    venue_data = history_data.get('venue_data') or None
    event_details = history_data.get('event_details') or None

    try:
        # The stored plan may be HTML or markdown; the LLM can handle either.
        answer_markdown = generate_follow_up_answer(
            event_markdown=event_plan,
            venue_data=venue_data,
            question=question,
            history=None,
            event_details=event_details,
        )
    except ValueError as e:
        # Validation problems (missing question/plan).
        return jsonify({'success': False, 'error': str(e)}), 400
    except Exception as e:  # noqa: BLE001
        logger.error("Failed to generate follow-up answer for %s: %s", task_id, e, exc_info=True)
        return jsonify({'success': False, 'error': 'Failed to generate follow-up answer'}), 500

    try:
        answer_html = markdown_to_html(answer_markdown)
    except Exception as e:  # noqa: BLE001
        logger.error("Failed to convert follow-up markdown to HTML for %s: %s", task_id, e, exc_info=True)
        answer_html = ''

    # The UI tests expect to see the status line "Follow-up answer completed." once
    # the answer has been rendered in the browser.
    return jsonify({
        'success': True,
        'answer_markdown': answer_markdown,
        'answer_html': answer_html,
        'status': 'completed',
        'message': 'Follow-up answer completed.',
    })


@app.route('/api/download/<task_id>', methods=['GET'])
@login_required
def download_result(task_id: str):
    """
    Download the event plan in specified format (md, docx, or pdf).

    Args:
        task_id: Unique task identifier
        format: Query parameter for file format (md, docx, pdf) - defaults to 'md'

    Returns:
        File download in requested format
    """
    if task_id not in tasks:
        return jsonify({'error': 'Task not found'}), 404

    task_info = tasks[task_id]

    if task_info['status'] != 'completed':
        return jsonify({'error': 'Task not completed yet'}), 400

    # Get requested format from query parameter, default to 'docx'
    file_format = request.args.get('format', 'docx').lower()

    if file_format not in ['docx']:
        return jsonify({'error': 'Invalid format. Only docx is supported'}), 400

    # Get generated files from task info
    generated_files = task_info.get('generated_files', {})
    output_file = generated_files.get(file_format)

    if not output_file or not os.path.exists(output_file):
        return jsonify({'error': f'{file_format.upper()} file not found'}), 404

    directory = os.path.dirname(output_file)
    filename = os.path.basename(output_file)

    # Set appropriate download name and mimetype (only DOCX is exposed)
    download_names = {
        'docx': 'event_plan.docx',
    }

    mimetypes = {
        'docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    }

    return send_from_directory(
        directory,
        filename,
        as_attachment=True,
        download_name=download_names[file_format],
        mimetype=mimetypes[file_format]
    )


@app.route('/health', methods=['GET'])
def health_check():
    """Health check endpoint."""
    return jsonify({
        'status': 'healthy',
        'timestamp': datetime.now().isoformat()
    })


if __name__ == '__main__':
    # Create Result directory if it doesn't exist
    os.makedirs('Result', exist_ok=True)

    logger.info("=" * 60)
    logger.info("EVENT PLANNER WEB APPLICATION - STARTING")
    logger.info("=" * 60)

    # Run Flask app
    app.run(debug=True, host='0.0.0.0', port=5000, threaded=True)
