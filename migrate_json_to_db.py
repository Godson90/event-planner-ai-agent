"""
Migration script to import existing JSON event history into the database.

This script:
1. Creates a default admin user if ADMIN_PASSWORD is set
2. Reads all JSON files from event_history/
3. Imports events into the database
4. Associates events with the admin user
5. Keeps original JSON files as backup

Usage:
    python migrate_json_to_db.py
"""
import os
import json
from datetime import datetime
from dotenv import load_dotenv

# Load environment variables
load_dotenv()

# Import Flask app and models
from app import app
from models import db, User, Event

def migrate_json_to_database():
    """Migrate existing JSON event history to database."""
    
    with app.app_context():
        print("="*60)
        print("JSON to Database Migration Script")
        print("="*60)
        
        # Create tables if they don't exist
        print("\n[1/4] Creating database tables...")
        db.create_all()
        print("✓ Database tables created")
        
        # Check/create admin user
        print("\n[2/4] Checking for admin user...")
        admin_password = os.getenv('ADMIN_PASSWORD')
        
        admin_user = User.query.filter_by(username='admin').first()
        if not admin_user:
            if not admin_password:
                print("✗ No ADMIN_PASSWORD environment variable found")
                print("  Please set ADMIN_PASSWORD to create admin user")
                return False
            
            admin_user = User(username='admin', email='admin@eventplanner.local')
            admin_user.set_password(admin_password)
            db.session.add(admin_user)
            db.session.commit()
            print(f"✓ Created admin user (ID: {admin_user.id})")
        else:
            print(f"✓ Admin user exists (ID: {admin_user.id})")
        
        # Import JSON files
        print("\n[3/4] Importing JSON event history...")
        history_dir = 'event_history'
        
        if not os.path.exists(history_dir):
            print(f"✗ Directory '{history_dir}' not found")
            return False
        
        imported_count = 0
        skipped_count = 0
        error_count = 0
        
        for filename in os.listdir(history_dir):
            if not filename.endswith('.json') or filename == 'venue_details.json':
                continue
            
            filepath = os.path.join(history_dir, filename)
            
            try:
                with open(filepath, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                
                task_id = data.get('task_id')
                if not task_id:
                    print(f"  ⚠ Skipping {filename}: no task_id")
                    skipped_count += 1
                    continue
                
                # Check if event already exists
                if Event.query.filter_by(task_id=task_id).first():
                    print(f"  ⚠ Skipping {filename}: already in database")
                    skipped_count += 1
                    continue
                
                # Extract event details
                event_details = data.get('event_details', {})
                
                # Parse tentative_date
                tentative_date = None
                if event_details.get('tentative_date'):
                    try:
                        tentative_date = datetime.strptime(
                            event_details['tentative_date'], '%Y-%m-%d'
                        ).date()
                    except ValueError:
                        pass
                
                # Create event
                event = Event(
                    task_id=task_id,
                    user_id=admin_user.id,
                    event_topic=event_details.get('event_topic', ''),
                    event_description=event_details.get('event_description'),
                    event_city=event_details.get('event_city'),
                    tentative_date=tentative_date,
                    expected_participants=event_details.get('expected_participants'),
                    budget=event_details.get('budget'),
                    venue_type=event_details.get('venue_type'),
                    result=data.get('result')
                )
                
                # Set venue data
                event.set_venue_data(data.get('venue_data'))
                
                # Set timestamps
                if data.get('created_at'):
                    try:
                        event.created_at = datetime.fromisoformat(data['created_at'])
                    except ValueError:
                        pass
                
                if data.get('expires_at'):
                    try:
                        event.expires_at = datetime.fromisoformat(data['expires_at'])
                    except ValueError:
                        pass
                
                db.session.add(event)
                db.session.commit()
                
                print(f"  ✓ Imported: {filename}")
                imported_count += 1
                
            except Exception as e:
                print(f"  ✗ Error processing {filename}: {e}")
                error_count += 1
                db.session.rollback()
        
        # Summary
        print("\n[4/4] Migration Summary:")
        print(f"  • Imported: {imported_count} events")
        print(f"  • Skipped: {skipped_count} events")
        print(f"  • Errors: {error_count} events")
        
        if imported_count > 0:
            print("\n✓ Migration completed successfully")
            print("  Original JSON files have been preserved in event_history/")
        else:
            print("\n⚠ No new events were imported")
        
        print("\n" + "="*60)
        return True


if __name__ == '__main__':
    try:
        migrate_json_to_database()
    except Exception as e:
        print(f"\n✗ Migration failed: {e}")
        import traceback
        traceback.print_exc()
