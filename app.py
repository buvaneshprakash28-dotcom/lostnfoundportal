from flask import Flask, render_template, request, jsonify, redirect, url_for, flash, session
from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename
from datetime import datetime
import os
import uuid

app = Flask(__name__)
app.config['SECRET_KEY'] = 'your-secret-key-here'
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///lostfound.db'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
app.config['UPLOAD_FOLDER'] = 'static/uploads'
app.config['MAX_CONTENT_LENGTH'] = 16 * 1024 * 1024

# Create upload folder
os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)

db = SQLAlchemy(app)

# Models
class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    unique_code = db.Column(db.String(20), unique=True, nullable=False)
    name = db.Column(db.String(100), nullable=False)
    email = db.Column(db.String(100), unique=True, nullable=False)
    password_hash = db.Column(db.String(200), nullable=False)
    phone = db.Column(db.String(15))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    reward_points = db.Column(db.Integer, default=0)

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

class Item(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text, nullable=False)
    category = db.Column(db.String(50), nullable=False)
    location_found = db.Column(db.String(200))
    location_lost = db.Column(db.String(200))
    date_found = db.Column(db.DateTime)
    date_lost = db.Column(db.DateTime)
    image_path = db.Column(db.String(300))
    status = db.Column(db.String(20), default='pending')
    found_by = db.Column(db.Integer, db.ForeignKey('user.id'))
    lost_by = db.Column(db.Integer, db.ForeignKey('user.id'))
    claimed_by = db.Column(db.Integer, db.ForeignKey('user.id'))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    match_found = db.Column(db.Boolean, default=False)
    reward_amount = db.Column(db.Integer, default=10)

class Match(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    found_item_id = db.Column(db.Integer, db.ForeignKey('item.id'))
    lost_item_id = db.Column(db.Integer, db.ForeignKey('item.id'))
    confidence_score = db.Column(db.Float)
    matched_at = db.Column(db.DateTime, default=datetime.utcnow)
    status = db.Column(db.String(20), default='pending')

# Helper functions
def allowed_file(filename):
    return '.' in filename and \
           filename.rsplit('.', 1)[1].lower() in {'png', 'jpg', 'jpeg', 'gif'}

def save_image(image_file):
    if image_file and allowed_file(image_file.filename):
        filename = secure_filename(image_file.filename)
        unique_filename = f"{uuid.uuid4()}_{filename}"
        filepath = os.path.join(app.config['UPLOAD_FOLDER'], unique_filename)
        image_file.save(filepath)
        return unique_filename
    return None

def get_current_user():
    if 'user_id' in session:
        return User.query.get(session['user_id'])
    return None

def login_required(f):
    from functools import wraps
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user_id' not in session:
            flash('Please log in to access this page.', 'error')
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated_function

def calculate_match_score(found_item, lost_item):
    score = 0.0
    
    # Title similarity
    if found_item.title.lower() in lost_item.title.lower() or lost_item.title.lower() in found_item.title.lower():
        score += 0.3
    
    # Description matching
    found_desc = set(found_item.description.lower().split())
    lost_desc = set(lost_item.description.lower().split())
    common_words = found_desc.intersection(lost_desc)
    if common_words:
        score += min(0.3, len(common_words) * 0.05)
    
    # Location
    if found_item.location_found and lost_item.location_lost:
        if found_item.location_found.lower() == lost_item.location_lost.lower():
            score += 0.2
    
    # Date
    if found_item.date_found and lost_item.date_lost:
        days_diff = abs((found_item.date_found - lost_item.date_lost).days)
        if days_diff <= 7:
            score += 0.2 * (1 - days_diff/7)
    
    return min(score, 1.0)

def check_matches(new_item):
    try:
        if new_item.found_by:  # Found item
            lost_items = Item.query.filter(
                Item.category == new_item.category,
                Item.status == 'pending',
                Item.lost_by.isnot(None)
            ).all()
            
            for lost_item in lost_items:
                score = calculate_match_score(new_item, lost_item)
                if score > 0.6:
                    match = Match(
                        found_item_id=new_item.id,
                        lost_item_id=lost_item.id,
                        confidence_score=score
                    )
                    db.session.add(match)
                    new_item.match_found = True
                    lost_item.match_found = True
        else:  # Lost item
            found_items = Item.query.filter(
                Item.category == new_item.category,
                Item.status == 'pending',
                Item.found_by.isnot(None)
            ).all()
            
            for found_item in found_items:
                score = calculate_match_score(found_item, new_item)
                if score > 0.6:
                    match = Match(
                        found_item_id=found_item.id,
                        lost_item_id=new_item.id,
                        confidence_score=score
                    )
                    db.session.add(match)
                    found_item.match_found = True
                    new_item.match_found = True
        
        db.session.commit()
        return True
    except Exception as e:
        print(f"Error in check_matches: {e}")
        db.session.rollback()
        return False

# Routes
@app.route('/')
def index():
    if 'user_id' in session:
        return redirect(url_for('dashboard'))
    return render_template('index.html')

@app.route('/dashboard')
@login_required
def dashboard():
    try:
        current_user = get_current_user()
        
        user_stats = {
            'items_found': Item.query.filter_by(found_by=current_user.id).count(),
            'items_lost': Item.query.filter_by(lost_by=current_user.id).count(),
            'items_returned': Item.query.filter_by(claimed_by=current_user.id, status='returned').count(),
            'reward_points': current_user.reward_points
        }
        
        recent_items = Item.query.filter(
            (Item.found_by == current_user.id) | (Item.lost_by == current_user.id)
        ).order_by(Item.created_at.desc()).limit(5).all()
        
        return render_template('dashboard.html', 
                             stats=user_stats, 
                             recent_items=recent_items,
                             current_user=current_user)
    except Exception as e:
        flash('Error loading dashboard. Please try again.', 'error')
        print(f"Dashboard error: {e}")
        return redirect(url_for('index'))

@app.route('/register', methods=['GET', 'POST'])
def register():
    if 'user_id' in session:
        return redirect(url_for('dashboard'))
    
    if request.method == 'POST':
        try:
            unique_code = request.form.get('unique_code', '').strip().upper()
            name = request.form.get('name', '').strip()
            email = request.form.get('email', '').strip().lower()
            phone = request.form.get('phone', '').strip()
            password = request.form.get('password', '')
            
            # Validation
            if not all([unique_code, name, email, password]):
                flash('Please fill all required fields', 'error')
                return render_template('register.html')
            
            if User.query.filter_by(unique_code=unique_code).first():
                flash('This unique code is already registered', 'error')
                return render_template('register.html')
            
            if User.query.filter_by(email=email).first():
                flash('This email is already registered', 'error')
                return render_template('register.html')
            
            # Create user
            user = User(
                unique_code=unique_code,
                name=name,
                email=email,
                phone=phone
            )
            user.set_password(password)
            
            db.session.add(user)
            db.session.commit()
            
            flash('Registration successful! Please login.', 'success')
            return redirect(url_for('login'))
            
        except Exception as e:
            db.session.rollback()
            flash('Error during registration. Please try again.', 'error')
            print(f"Registration error: {e}")
            return render_template('register.html')
    
    return render_template('register.html')

@app.route('/login', methods=['GET', 'POST'])
def login():
    if 'user_id' in session:
        return redirect(url_for('dashboard'))
    
    if request.method == 'POST':
        try:
            unique_code = request.form.get('unique_code', '').strip().upper()
            password = request.form.get('password', '')
            
            user = User.query.filter_by(unique_code=unique_code).first()
            
            if user and user.check_password(password):
                session['user_id'] = user.id
                session['user_name'] = user.name
                session['user_code'] = user.unique_code
                flash(f'Welcome back, {user.name}!', 'success')
                return redirect(url_for('dashboard'))
            else:
                flash('Invalid unique code or password', 'error')
                
        except Exception as e:
            flash('Error during login. Please try again.', 'error')
            print(f"Login error: {e}")
    
    return render_template('login.html')

@app.route('/logout')
def logout():
    session.clear()
    flash('You have been logged out successfully', 'info')
    return redirect(url_for('index'))

@app.route('/report_found', methods=['GET', 'POST'])
@login_required
def report_found():
    current_user = get_current_user()
    
    if request.method == 'POST':
        try:
            title = request.form.get('title', '').strip()
            description = request.form.get('description', '').strip()
            category = request.form.get('category', '')
            location_found = request.form.get('location_found', '').strip()
            date_found_str = request.form.get('date_found', '')
            
            if not all([title, description, category, location_found, date_found_str]):
                flash('Please fill all required fields', 'error')
                return render_template('report_found.html')
            
            date_found = datetime.strptime(date_found_str, '%Y-%m-%d')
            
            image_filename = None
            if 'image' in request.files:
                image_file = request.files['image']
                image_filename = save_image(image_file)
            
            item = Item(
                title=title,
                description=description,
                category=category,
                location_found=location_found,
                date_found=date_found,
                image_path=image_filename,
                found_by=current_user.id
            )
            
            db.session.add(item)
            db.session.commit()
            
            # Check for matches (non-blocking)
            check_matches(item)
            
            flash('Item reported successfully!', 'success')
            return redirect(url_for('dashboard'))
            
        except Exception as e:
            db.session.rollback()
            flash('Error reporting item. Please try again.', 'error')
            print(f"Report found error: {e}")
            return render_template('report_found.html')
    
    return render_template('report_found.html')

@app.route('/report_lost', methods=['GET', 'POST'])
@login_required
def report_lost():
    current_user = get_current_user()
    
    if request.method == 'POST':
        try:
            title = request.form.get('title', '').strip()
            description = request.form.get('description', '').strip()
            category = request.form.get('category', '')
            location_lost = request.form.get('location_lost', '').strip()
            date_lost_str = request.form.get('date_lost', '')
            
            if not all([title, description, category, location_lost, date_lost_str]):
                flash('Please fill all required fields', 'error')
                return render_template('report_lost.html')
            
            date_lost = datetime.strptime(date_lost_str, '%Y-%m-%d')
            
            item = Item(
                title=title,
                description=description,
                category=category,
                location_lost=location_lost,
                date_lost=date_lost,
                lost_by=current_user.id
            )
            
            db.session.add(item)
            db.session.commit()
            
            # Check for matches (non-blocking)
            check_matches(item)
            
            flash('Item reported successfully!', 'success')
            return redirect(url_for('dashboard'))
            
        except Exception as e:
            db.session.rollback()
            flash('Error reporting item. Please try again.', 'error')
            print(f"Report lost error: {e}")
            return render_template('report_lost.html')
    
    return render_template('report_lost.html')

@app.route('/search')
@login_required
def search():
    current_user = get_current_user()
    
    query = request.args.get('q', '')
    category = request.args.get('category', '')
    
    try:
        items = Item.query.filter(
            Item.status == 'pending'
        )
        
        # Exclude user's own items
        items = items.filter(
            (Item.found_by != current_user.id) & (Item.lost_by != current_user.id)
        )
        
        if query:
            items = items.filter(
                (Item.title.contains(query)) | 
                (Item.description.contains(query))
            )
        
        if category:
            items = items.filter(Item.category == category)
        
        items = items.order_by(Item.created_at.desc()).all()
        
        return render_template('search.html', 
                             items=items, 
                             query=query, 
                             category=category,
                             current_user=current_user)
        
    except Exception as e:
        flash('Error searching items. Please try again.', 'error')
        print(f"Search error: {e}")
        return render_template('search.html', items=[], query=query, category=category)

@app.route('/matches')
@login_required
def matches():
    current_user = get_current_user()
    
    try:
        user_matches = Match.query.filter(
            (Match.found_item_id.in_(
                db.session.query(Item.id).filter(Item.found_by == current_user.id)
            )) |
            (Match.lost_item_id.in_(
                db.session.query(Item.id).filter(Item.lost_by == current_user.id)
            ))
        ).all()
        
        return render_template('matches.html', matches=user_matches, current_user=current_user)
        
    except Exception as e:
        flash('Error loading matches. Please try again.', 'error')
        print(f"Matches error: {e}")
        return render_template('matches.html', matches=[])

# Context processor to make current_user available in all templates
@app.context_processor
def inject_user():
    return dict(current_user=get_current_user())

# Error handlers
@app.errorhandler(404)
def not_found_error(error):
    return render_template('404.html'), 404

@app.errorhandler(500)
def internal_error(error):
    db.session.rollback()
    return render_template('500.html'), 500

if __name__ == '__main__':
    with app.app_context():
        try:
            db.create_all()
            print("Database tables created successfully!")
        except Exception as e:
            print(f"Database creation error: {e}")
    
    app.run(debug=True)