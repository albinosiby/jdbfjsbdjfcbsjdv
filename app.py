from flask import Flask, render_template, request, jsonify, send_file, Response, session, redirect, url_for
import firebase_admin
from firebase_admin import credentials, firestore
from datetime import datetime
import json
import io
import pandas as pd
# PDF export removed — only Excel supported now
import os
import hashlib
import secrets

app = Flask(__name__)
# Use SECRET_KEY from environment for production (Render). Provide a default for local dev.
app.secret_key = os.environ.get('SECRET_KEY', 'your-secret-key-here')  # Change this in production

# Firebase initialization
# Support providing the entire service account JSON as an environment variable
# Render: set environment variable FIREBASE_SERVICE_JSON to the JSON string value
service_json_env = os.environ.get('FIREBASE_SERVICE_JSON') or os.environ.get('SERVICE_JSON')
if service_json_env:
    try:
        cred_dict = json.loads(service_json_env)
        cred = credentials.Certificate(cred_dict)
    except Exception:
        # Try base64-decoded JSON (if you stored it that way)
        try:
            import base64
            cred_dict = json.loads(base64.b64decode(service_json_env).decode())
            cred = credentials.Certificate(cred_dict)
        except Exception as e:
            raise RuntimeError('Invalid FIREBASE_SERVICE_JSON environment variable: %s' % str(e))
else:
    # Fallback to local file (useful for local development)
    if os.path.exists('service.json'):
        cred = credentials.Certificate('service.json')
    else:
        raise RuntimeError('No Firebase service JSON found. Set FIREBASE_SERVICE_JSON env var or provide service.json file')

firebase_admin.initialize_app(cred)
db = firestore.client()

# Authentication storage file
AUTH_FILE = 'auth_users.json'

def load_auth_users():
    """Load authentication users from JSON file"""
    try:
        with open(AUTH_FILE, 'r') as f:
            return json.load(f)
    except FileNotFoundError:
        # Create default admin user if file doesn't exist
        default_users = {
            'admin': {
                'password': hash_password('admin123'),  # Change this default password
                'role': 'admin',
                'department': None
            }
        }
        save_auth_users(default_users)
        return default_users

def save_auth_users(users):
    """Save authentication users to JSON file"""
    with open(AUTH_FILE, 'w') as f:
        json.dump(users, f, indent=4)

def hash_password(password):
    """Hash password using SHA-256"""
    # Password hashing disabled per user request — return raw password
    return password

def check_auth():
    """Check if user is authenticated"""
    return 'username' in session

def check_admin():
    """Check if user is admin"""
    return session.get('role') == 'admin'

def get_user_department():
    """Get user's department"""
    return session.get('department')


def is_department_user():
    """Return True for users who are department users: any authenticated user with a department set and not admin."""
    if not check_auth():
        return False
    role = session.get('role')
    dept = session.get('department')
    return dept is not None and role != 'admin'

def init_auth():
    """Initialize authentication system"""
    users = load_auth_users()
    return users

# Initialize authentication
auth_users = init_auth()

# Authentication routes
@app.route('/login', methods=['GET', 'POST'])
def login():
    """Login page"""
    if check_auth():
        return redirect(url_for('admin_dashboard'))
    
    if request.method == 'POST':
        username_input = request.form.get('username')
        password = request.form.get('password')

        # Allow login either by the username key or by the department id stored on the user
        user_key = None
        if username_input in auth_users:
            user_key = username_input
        else:
            # Try to find a user whose 'department' field matches the provided identifier
            for k, v in auth_users.items():
                if v.get('department') == username_input:
                    user_key = k
                    break

        if user_key and auth_users.get(user_key, {}).get('password') == hash_password(password):
            session['username'] = user_key
            session['role'] = auth_users[user_key]['role']
            session['department'] = auth_users[user_key]['department']
            return redirect(url_for('admin_dashboard'))
        else:
            return render_template('login.html', error='Invalid credentials')
    
    return render_template('login.html')

@app.route('/logout')
def logout():
    """Logout user"""
    session.clear()
    return redirect(url_for('login'))

@app.route('/admin/users', methods=['GET', 'POST'])
def manage_users():
    """Admin user management (admin only)"""
    if not check_auth() or not check_admin():
        return redirect(url_for('login'))
    
    if request.method == 'POST':
        action = request.form.get('action')
        
        if action == 'create':
            username = request.form.get('username')
            password = request.form.get('password')
            role = request.form.get('role')
            department = request.form.get('department') if role == 'department' else None
            
            if username in auth_users:
                return jsonify({'success': False, 'error': 'User already exists'})
            
            auth_users[username] = {
                'password': hash_password(password),
                'role': role,
                'department': department
            }
            save_auth_users(auth_users)
            
        elif action == 'delete':
            username = request.form.get('username')
            if username in auth_users and username != 'admin':
                del auth_users[username]
                save_auth_users(auth_users)
        
        return redirect(url_for('manage_users'))
    
    # Get all departments for dropdown
    departments = list(db.collection('departments').stream())
    department_list = [(dept.id, dept.to_dict().get('name', '')) for dept in departments]
    
    return render_template('user_management.html', 
                         users=auth_users, 
                         departments=department_list)

# Authentication required for all admin routes
@app.before_request
def require_login():
    """Require login for all admin routes except login and static files"""
    if request.endpoint and not request.endpoint.startswith('static') and request.endpoint not in ['login', 'logout']:
        if not check_auth():
            return redirect(url_for('login'))

# Updated dashboard route with role-based data
# Add this updated dashboard route in app.py
@app.route('/')
def admin_dashboard():
    """Main admin dashboard with overview statistics"""
    try:
        user_role = session.get('role')
        user_dept = session.get('department')
        
        # Get counts for dashboard based on user role
        if user_role == 'admin':
            departments_count = len(list(db.collection('departments').stream()))
            events_count = len(list(db.collection('events').stream()))
            registrations_count = len(list(db.collection('regists').stream()))
        else:
            # Department user - only count their department's data
            departments_count = 1
            dept_doc = db.collection('departments').document(user_dept).get()
            dept_name = dept_doc.to_dict().get('name', '') if dept_doc.exists else ''
            
            events_count = len(list(db.collection('events').where('department', '==', user_dept).stream()))
            registrations_count = len(list(db.collection('regists').where('department', '==', dept_name).stream()))
        
        # Get recent registrations with role-based filtering
        if user_role == 'admin':
            recent_regs = list(db.collection('regists').order_by('registration_date', direction=firestore.Query.DESCENDING).limit(10).stream())
        else:
            dept_doc = db.collection('departments').document(user_dept).get()
            dept_name = dept_doc.to_dict().get('name', '') if dept_doc.exists else ''
            
            # Attempt the efficient indexed query first. If Firestore requires a composite index
            # (which raises an error), fall back to a safe client-side filter to avoid crashing the dashboard.
            try:
                recent_regs = list(db.collection('regists')
                                  .where('department', '==', dept_name)
                                  .order_by('registration_date', direction=firestore.Query.DESCENDING)
                                  .limit(10).stream())
            except Exception as e:
                # If the error mentions index requirements, fallback to scanning a recent window
                msg = str(e).lower()
                if 'index' in msg or 'requires an index' in msg:
                    recent_regs = []
                    # Fetch a larger window of recent registrations and filter in Python
                    try:
                        for reg in db.collection('regists').order_by('registration_date', direction=firestore.Query.DESCENDING).limit(200).stream():
                            r = reg.to_dict()
                            if r.get('department') == dept_name:
                                recent_regs.append(reg)
                                if len(recent_regs) >= 10:
                                    break
                    except Exception:
                        # As a last resort, return an empty list so the dashboard stays up
                        recent_regs = []
                else:
                    # Re-raise unexpected exceptions
                    raise
        
        recent_registrations = []
        for reg in recent_regs:
            reg_data = reg.to_dict()
            reg_data['id'] = reg.id
            
            # Format registration date
            if reg_data.get('registration_date'):
                if isinstance(reg_data['registration_date'], datetime):
                    reg_data['formatted_date'] = reg_data['registration_date'].strftime('%Y-%m-%d %H:%M')
                else:
                    reg_data['formatted_date'] = 'N/A'
            else:
                reg_data['formatted_date'] = 'N/A'
                
            recent_registrations.append(reg_data)
        
        # Get department stats with role-based filtering - FIXED REGISTRATION COUNT
        if user_role == 'admin':
            departments = list(db.collection('departments').stream())
        else:
            departments = [db.collection('departments').document(user_dept).get()]
        
        dept_stats = []
        for dept in departments:
            if dept.exists:
                dept_data = dept.to_dict()
                dept_name = dept_data.get('name', '')
                
                # Count registrations for this department - FIXED QUERY
                reg_count = len(list(db.collection('regists').where('department', '==', dept_name).stream()))
                
                dept_stats.append({
                    'id': dept.id,
                    'name': dept_name,
                    'registrations_count': reg_count,
                    'logo': dept_data.get('logo', ''),
                    'description': dept_data.get('description', '')[:50] + '...' if dept_data.get('description') and len(dept_data.get('description')) > 50 else dept_data.get('description', 'No description')
                })
        
        # Sort department stats by registration count (descending)
        dept_stats.sort(key=lambda x: x['registrations_count'], reverse=True)
        
        return render_template('admin_dashboard.html',
                             departments_count=departments_count,
                             events_count=events_count,
                             registrations_count=registrations_count,
                             recent_registrations=recent_registrations,
                             dept_stats=dept_stats,
                             user_role=user_role,
                             user_department=user_dept)
    except Exception as e:
        return f"Error loading dashboard: {str(e)}", 500
    
# Updated departments route with role-based access
@app.route('/departments')
def view_departments():
    """View and sort all departments (admin only)"""
    if not check_admin():
        return "Access denied - Admin only", 403
    
    try:
        sort_by = request.args.get('sort', 'name')
        search = request.args.get('search', '')
        
        departments_ref = db.collection('departments')
        
        # Apply search filter if provided
        if search:
            all_depts = list(departments_ref.stream())
            departments = []
            for dept in all_depts:
                dept_data = dept.to_dict()
                if (search.lower() in dept_data.get('name', '').lower() or 
                    search.lower() in dept_data.get('description', '').lower() or
                    search.lower() in dept_data.get('id', '').lower()):
                    dept_data['id'] = dept.id
                    departments.append(dept_data)
        else:
            departments = []
            for dept in departments_ref.stream():
                dept_data = dept.to_dict()
                dept_data['id'] = dept.id
                departments.append(dept_data)
        
        # Apply sorting
        if sort_by == 'name':
            departments.sort(key=lambda x: x.get('name', '').lower())
        elif sort_by == 'id':
            departments.sort(key=lambda x: x.get('id', '').lower())
        
        return render_template('departments.html', 
                             departments=departments, 
                             current_sort=sort_by,
                             search_query=search)
    except Exception as e:
        return f"Error loading departments: {str(e)}", 500

# Updated events route with role-based filtering
@app.route('/events')
def view_events():
    """View and sort all events"""
    try:
        sort_by = request.args.get('sort', 'name')
        department_filter = request.args.get('department', '')
        search = request.args.get('search', '')
        
        user_role = session.get('role')
        user_dept = session.get('department')
        
        # Department users can only see their own events
        if is_department_user():
            events_ref = db.collection('events').where('department', '==', user_dept)
            department_filter = user_dept  # Force filter to their department
        else:
            events_ref = db.collection('events')
            # Apply department filter if provided
            if department_filter:
                events_ref = events_ref.where('department', '==', department_filter)
        
        # Prefetch departments to avoid N+1 queries
        dept_docs = list(db.collection('departments').stream())
        dept_map = {d.id: d.to_dict().get('name', 'Unknown') for d in dept_docs}

        events = []
        event_ids = []
        for event in events_ref.stream():
            event_data = event.to_dict()
            event_data['id'] = event.id

            # Resolve department name from prefetched map
            dept_id = event_data.get('department')
            if dept_id:
                event_data['department_name'] = dept_map.get(dept_id, 'Unknown')
            else:
                event_data['department_name'] = 'No Department'

            events.append(event_data)
            event_ids.append(event.id)
        
        # Apply search filter if provided
        if search:
            events = [e for e in events if (
                search.lower() in e.get('name', '').lower() or
                search.lower() in e.get('description', '').lower() or
                search.lower() in e.get('department_name', '').lower() or
                search.lower() in e.get('venue', '').lower()
            )]
        
        # Apply sorting
        if sort_by == 'name':
            events.sort(key=lambda x: x.get('name', '').lower())
        elif sort_by == 'date':
            events.sort(key=lambda x: x.get('date', ''))
        elif sort_by == 'department':
            events.sort(key=lambda x: x.get('department_name', '').lower())
        elif sort_by == 'price':
            events.sort(key=lambda x: float(x.get('price', 0)) if str(x.get('price', 0)).replace('.','').isdigit() else 0)
        
        # Compute registration counts for events on this page
        reg_counts = {}
        try:
            for reg in db.collection('regists').stream():
                reg_data = reg.to_dict()
                ev_id = reg_data.get('event_id')
                if ev_id and ev_id in event_ids:
                    reg_counts[ev_id] = reg_counts.get(ev_id, 0) + 1
        except Exception:
            reg_counts = {}

        # Get all departments for filter dropdown (admin only)
        if user_role == 'admin':
            all_departments = list(db.collection('departments').stream())
            department_list = [(dept.id, dept.to_dict().get('name', '')) for dept in all_departments]
        else:
            # Department users only see their department
            dept_doc = db.collection('departments').document(user_dept).get()
            department_list = [(user_dept, dept_doc.to_dict().get('name', ''))] if dept_doc.exists else []
        
        return render_template('events.html', 
                             events=events, 
                             current_sort=sort_by,
                             departments=department_list,
                             selected_department=department_filter,
                             search_query=search,
                             reg_counts=reg_counts,
                             user_role=user_role)
    except Exception as e:
        return f"Error loading events: {str(e)}", 500

# Updated registrations route with role-based filtering
@app.route('/registrations')
def view_registrations():
    """View and sort all registrations"""
    try:
        sort_by = request.args.get('sort', 'registration_date')
        department_filter = request.args.get('department', '')
        event_filter = request.args.get('event', '')
        search = request.args.get('search', '')
        
        user_role = session.get('role')
        user_dept = session.get('department')
        
        # Build a robust query that supports registrations storing either 'department_id' or 'department'
        # We'll merge results from both possible fields to handle schema inconsistencies.
        def run_reg_query(dept_field=None, dept_value=None, event_value=None):
            ref = db.collection('regists')
            if dept_field and dept_value:
                ref = ref.where(dept_field, '==', dept_value)
            if event_value:
                ref = ref.where('event_id', '==', event_value)
            try:
                return list(ref.stream())
            except Exception:
                return []

        # Prefetch events to avoid N+1 queries when resolving event names for registrations
        try:
            event_docs = list(db.collection('events').stream())
            event_map = {e.id: e.to_dict().get('name', 'Unknown Event') for e in event_docs}
        except Exception:
            event_map = {}

        registrations_map = {}

        # If user is a department user, try both department_id and department name
        if is_department_user():
            dept_id = user_dept
            # Try to fetch the department display name if available
            dept_doc = db.collection('departments').document(dept_id).get()
            dept_name = dept_doc.to_dict().get('name') if dept_doc.exists else None

            # Query by department_id
            for doc in run_reg_query('department_id', dept_id, event_filter):
                registrations_map[doc.id] = doc.to_dict()

            # Query by department display name
            if dept_name:
                for doc in run_reg_query('department', dept_name, event_filter):
                    registrations_map[doc.id] = doc.to_dict()

        else:
            # Admin or other roles: if a department_filter is provided, try both fields
            if department_filter:
                # department_filter is expected to be department id from the UI
                dept_id = department_filter
                dept_doc = db.collection('departments').document(dept_id).get()
                dept_name = dept_doc.to_dict().get('name') if dept_doc.exists else None

                for doc in run_reg_query('department_id', dept_id, event_filter):
                    registrations_map[doc.id] = doc.to_dict()
                if dept_name:
                    for doc in run_reg_query('department', dept_name, event_filter):
                        registrations_map[doc.id] = doc.to_dict()
            else:
                # No department filter - get all registrations (optionally filtered by event)
                for doc in run_reg_query(None, None, event_filter):
                    registrations_map[doc.id] = doc.to_dict()

        # Convert map to list and add id field
        registrations = []
        for rid, rdata in registrations_map.items():
            rdata['id'] = rid
            # Resolve event name from prefetched map
            ev_id = rdata.get('event_id')
            if ev_id:
                rdata['event_full_name'] = event_map.get(ev_id, 'Unknown Event')
            else:
                rdata['event_full_name'] = 'No Event'
            registrations.append(rdata)
        
        # Apply search filter if provided
        if search:
            registrations = [r for r in registrations if (
                search.lower() in r.get('name', '').lower() or
                search.lower() in r.get('email', '').lower() or
                search.lower() in r.get('college', '').lower() or
                search.lower() in r.get('event_full_name', '').lower() or
                search.lower() in r.get('department', '').lower()
            )]
        
        # Apply sorting
        if sort_by == 'name':
            registrations.sort(key=lambda x: x.get('name', '').lower())
        elif sort_by == 'email':
            registrations.sort(key=lambda x: x.get('email', '').lower())
        elif sort_by == 'college':
            registrations.sort(key=lambda x: x.get('college', '').lower())
        elif sort_by == 'event':
            registrations.sort(key=lambda x: x.get('event_full_name', '').lower())
        elif sort_by == 'department':
            registrations.sort(key=lambda x: x.get('department', '').lower())
        elif sort_by == 'registration_date':
            registrations.sort(key=lambda x: x.get('registration_date', datetime.min))
        
        # Get all departments and events for filter dropdowns
        if user_role == 'admin':
            all_departments = list(db.collection('departments').stream())
            department_list = [(dept.id, dept.to_dict().get('name', '')) for dept in all_departments]
        else:
            # Department users only see their department
            dept_doc = db.collection('departments').document(user_dept).get()
            department_list = [(user_dept, dept_doc.to_dict().get('name', ''))] if dept_doc.exists else []
        
        # Get events for filter dropdown (respecting department access)
        if user_role == 'admin':
            events_ref = db.collection('events')
            if department_filter:
                events_ref = events_ref.where('department', '==', department_filter)
        else:
            events_ref = db.collection('events').where('department', '==', user_dept)
        
        all_events = list(events_ref.stream())
        event_list = [(event.id, event.to_dict().get('name', '')) for event in all_events]
        
        return render_template('registrations.html', 
                             registrations=registrations, 
                             current_sort=sort_by,
                             departments=department_list,
                             events=event_list,
                             selected_department=department_filter,
                             selected_event=event_filter,
                             search_query=search,
                             user_role=user_role)
    except Exception as e:
        return f"Error loading registrations: {str(e)}", 500

# Updated event status update with permission check
@app.route('/events/<event_id>/status', methods=['POST'])
def update_event_status(event_id):
    """Update the status field for an event document"""
    try:
        if not check_auth():
            return jsonify({'success': False, 'error': 'Not authenticated'}), 401
        
        user_role = session.get('role')
        user_dept = session.get('department')
        
        # Check if user has permission to update this event
        event_ref = db.collection('events').document(event_id)
        event_doc = event_ref.get()
        
        if not event_doc.exists:
            return jsonify({'success': False, 'error': 'Event not found'}), 404
        
        # Department users can only update their own events
        event_data = event_doc.to_dict()
        if is_department_user() and event_data.get('department') != user_dept:
            return jsonify({'success': False, 'error': 'Access denied'}), 403
        
        data = request.get_json() or {}
        status = data.get('status')
        if status not in ('open', 'close', 'spot'):
            return jsonify({'success': False, 'error': 'Invalid status'}), 400

        event_ref.update({'status': status})
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500

# Updated export route with role-based filtering
@app.route('/export/<data_type>')
def export_data(data_type):
    """Export data as CSV or Excel"""
    try:
        if not check_auth():
            return "Not authenticated", 401
        
        user_role = session.get('role')
        user_dept = session.get('department')
        format_type = request.args.get('format', 'csv')
        
        if data_type == 'departments':
            if not check_admin():
                return "Access denied - Admin only", 403
                
            data = []
            for dept in db.collection('departments').stream():
                dept_data = dept.to_dict()
                dept_data['id'] = dept.id
                data.append(dept_data)
            filename = f"departments_export_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
            headers = ['id', 'name', 'description', 'color', 'icon', 'logo', 'qr_code']
        
        elif data_type == 'events':
            # Get URL parameters
            sort_by = request.args.get('sort', 'name')
            department_filter = request.args.get('department', '')
            
            # Initialize query with role-based filtering
            if is_department_user():
                events_ref = db.collection('events').where('department', '==', user_dept)
                department_filter = user_dept
            else:
                events_ref = db.collection('events')
                # Apply department filter if provided
                if department_filter:
                    events_ref = events_ref.where('department', '==', department_filter)
            
            data = []
            for event in events_ref.stream():
                event_data = event.to_dict()
                event_data['id'] = event.id
                
                # Get department name
                if event_data.get('department'):
                    dept_doc = db.collection('departments').document(event_data['department']).get()
                    if dept_doc.exists:
                        event_data['department_name'] = dept_doc.to_dict().get('name', 'Unknown')
                    else:
                        event_data['department_name'] = 'Unknown'
                else:
                    event_data['department_name'] = 'No Department'
                
                data.append(event_data)
            
            # Apply sorting
            if sort_by == 'name':
                data.sort(key=lambda x: x.get('name', '').lower())
            elif sort_by == 'date':
                data.sort(key=lambda x: x.get('date', ''))
            elif sort_by == 'department':
                data.sort(key=lambda x: x.get('department_name', '').lower())
            elif sort_by == 'price':
                data.sort(key=lambda x: float(x.get('price', 0)) if str(x.get('price', 0)).replace('.','').isdigit() else 0)
                
            filename = f"events_export_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
            headers = ['id', 'name', 'description', 'date', 'time', 'venue', 'price', 'prize', 'status', 'department_name', 'category', 'coordinator']
        
        elif data_type == 'registrations':
            # Robust registration export: support registration docs that store either 'department_id' or 'department'
            event_filter = request.args.get('event', '')
            department_filter = request.args.get('department', '') if user_role == 'admin' else user_dept

            def run_reg_query(dept_field=None, dept_value=None, event_value=None):
                ref = db.collection('regists')
                if dept_field and dept_value:
                    ref = ref.where(dept_field, '==', dept_value)
                if event_value:
                    ref = ref.where('event_id', '==', event_value)
                try:
                    return list(ref.stream())
                except Exception:
                    return []

            # Prefetch events for name resolution
            try:
                event_docs = list(db.collection('events').stream())
                event_map = {e.id: e.to_dict().get('name', 'Unknown') for e in event_docs}
            except Exception:
                event_map = {}

            reg_map = {}

            if is_department_user():
                # user_dept is department id; also try department display name
                dept_id = user_dept
                dept_doc = db.collection('departments').document(dept_id).get()
                dept_name = dept_doc.to_dict().get('name') if dept_doc.exists else None

                for doc in run_reg_query('department_id', dept_id, event_filter):
                    reg_map[doc.id] = doc.to_dict()
                if dept_name:
                    for doc in run_reg_query('department', dept_name, event_filter):
                        reg_map[doc.id] = doc.to_dict()
            else:
                # admin: apply optional department_filter (expected to be dept id)
                if department_filter:
                    dept_id = department_filter
                    dept_doc = db.collection('departments').document(dept_id).get()
                    dept_name = dept_doc.to_dict().get('name') if dept_doc.exists else None

                    for doc in run_reg_query('department_id', dept_id, event_filter):
                        reg_map[doc.id] = doc.to_dict()
                    if dept_name:
                        for doc in run_reg_query('department', dept_name, event_filter):
                            reg_map[doc.id] = doc.to_dict()
                else:
                    # no department filter: get all (optionally filtered by event)
                    for doc in run_reg_query(None, None, event_filter):
                        reg_map[doc.id] = doc.to_dict()

            # Build data list and resolve event names
            data = []
            for rid, rdata in reg_map.items():
                rdata['id'] = rid
                ev_id = rdata.get('event_id')
                if ev_id:
                    rdata['event_name'] = event_map.get(ev_id, 'Unknown')
                else:
                    rdata['event_name'] = 'No Event'
                data.append(rdata)

            filename = f"registrations_export_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
            headers = ['id', 'name', 'email', 'phone', 'college', 'branch', 'year', 'event_name', 'department', 'transaction_id', 'registration_date', 'status']
        
        else:
            return "Invalid data type", 400
        
        # Create DataFrame and export (same as before)
        df = pd.DataFrame(data)

        # Debug: print number of rows for export (helps troubleshoot empty downloads)
        try:
            print(f"Exporting {len(df)} rows for data_type={data_type}, user={session.get('username')}")
        except Exception:
            pass

        # If no data, add a placeholder row so the exported file isn't empty
        if df.empty:
            placeholder = {h: '' for h in headers}
            placeholder[headers[0]] = 'No records found'
            df = pd.DataFrame([placeholder])
        
        # Convert timezone-aware datetime objects to timezone-naive
        for col in df.columns:
            if df[col].dtype == 'datetime64[ns, UTC]' or str(df[col].dtype).startswith('datetime64'):
                df[col] = df[col].dt.tz_localize(None)
            elif df[col].dtype == 'object':
                # Check if column contains datetime objects
                if df[col].notna().any() and isinstance(df[col].iloc[0], datetime):
                    df[col] = pd.to_datetime(df[col]).dt.tz_localize(None)
        
        # Ensure all headers exist in DataFrame
        for header in headers:
            if header not in df.columns:
                df[header] = ''
        
        if format_type != 'excel':
            return "Only Excel export is supported", 400

        output = io.BytesIO()
        df[headers].to_excel(output, index=False, engine='openpyxl')
        output.seek(0)
        return send_file(output, 
                       download_name=f"{filename}.xlsx",
                       as_attachment=True,
                       mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    
    except Exception as e:
        return f"Error exporting data: {str(e)}", 500

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5000, debug=True)