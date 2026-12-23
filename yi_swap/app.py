import os
import sqlite3
import uuid
from datetime import datetime
from flask import Flask, render_template, request, redirect, url_for, session, flash

app = Flask(__name__)
app.secret_key = 'niu_yi_swap_secret_key'
UPLOAD_FOLDER = os.path.join('static', 'uploads')
os.makedirs(UPLOAD_FOLDER, exist_ok=True)
app.config['UPLOAD_FOLDER'] = UPLOAD_FOLDER
DB_NAME = 'database.db'

def get_db():
    conn = sqlite3.connect(DB_NAME)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    with get_db() as conn:
        # 1. 會員資料表
        conn.execute('''
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                email TEXT UNIQUE NOT NULL,
                password TEXT NOT NULL,
                name TEXT NOT NULL,
                student_id TEXT NOT NULL,
                department TEXT NOT NULL
            )
        ''')
        # 2. 商品資料表
        conn.execute('''
            CREATE TABLE IF NOT EXISTS products (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                title TEXT NOT NULL,
                category TEXT NOT NULL,
                price INTEGER NOT NULL,
                condition_note TEXT NOT NULL,
                wish_item TEXT NOT NULL,
                image_path TEXT,
                status TEXT NOT NULL DEFAULT 'pending',
                review_note TEXT DEFAULT '',
                FOREIGN KEY (user_id) REFERENCES users (id)
            )
        ''')
        # 3. 商品多圖資料表（最多 10 張）
        conn.execute('''
            CREATE TABLE IF NOT EXISTS product_images (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                product_id INTEGER NOT NULL,
                image_path TEXT NOT NULL,
                FOREIGN KEY (product_id) REFERENCES products (id)
            )
        ''')
        # 4. 按讚紀錄表
        conn.execute('''
            CREATE TABLE IF NOT EXISTS likes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                product_id INTEGER NOT NULL,
                UNIQUE(user_id, product_id),
                FOREIGN KEY (user_id) REFERENCES users (id),
                FOREIGN KEY (product_id) REFERENCES products (id)
            )
        ''')
        # 5. 留言紀錄表（含 parent_id 支援回覆留言）
        conn.execute('''
            CREATE TABLE IF NOT EXISTS comments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                product_id INTEGER NOT NULL,
                parent_id INTEGER,
                content TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users (id),
                FOREIGN KEY (product_id) REFERENCES products (id),
                FOREIGN KEY (parent_id) REFERENCES comments (id)
            )
        ''')
        # 6. 瀏覽紀錄表
        conn.execute('''
            CREATE TABLE IF NOT EXISTS view_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                product_id INTEGER NOT NULL,
                viewed_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users (id),
                FOREIGN KEY (product_id) REFERENCES products (id)
            )
        ''')
        # 7. 私訊聊天紀錄表（含 is_read 追蹤未讀數量）
        conn.execute('''
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                sender_id INTEGER NOT NULL,
                receiver_id INTEGER NOT NULL,
                product_id INTEGER,
                content TEXT NOT NULL,
                created_at TEXT NOT NULL,
                is_read INTEGER NOT NULL DEFAULT 0,
                FOREIGN KEY (sender_id) REFERENCES users (id),
                FOREIGN KEY (receiver_id) REFERENCES users (id),
                FOREIGN KEY (product_id) REFERENCES products (id)
            )
        ''')
        # 8. 互動通知資料表（按讚、留言、回覆通知）
        conn.execute('''
            CREATE TABLE IF NOT EXISTS notifications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                actor_id INTEGER NOT NULL,
                product_id INTEGER NOT NULL,
                notif_type TEXT NOT NULL,
                content TEXT NOT NULL,
                created_at TEXT NOT NULL,
                is_read INTEGER NOT NULL DEFAULT 0,
                FOREIGN KEY (user_id) REFERENCES users (id),
                FOREIGN KEY (actor_id) REFERENCES users (id),
                FOREIGN KEY (product_id) REFERENCES products (id)
            )
        ''')

# 讓所有頁面自動取得「未讀通知數」與「未讀私訊數」
@app.context_processor
def inject_badges():
    unread_notif_count = 0
    unread_msg_count = 0
    if 'user_id' in session:
        uid = session['user_id']
        with get_db() as conn:
            unread_notif_count = conn.execute(
                'SELECT COUNT(*) FROM notifications WHERE user_id = ? AND is_read = 0',
                (uid,)
            ).fetchone()[0]
            unread_msg_count = conn.execute(
                'SELECT COUNT(*) FROM messages WHERE receiver_id = ? AND is_read = 0',
                (uid,)
            ).fetchone()[0]
    return dict(unread_notif_count=unread_notif_count, unread_msg_count=unread_msg_count)

# ==========================================================
# 模擬自動審查模組（免 API Key，穩定控場 Demo 用）
# ==========================================================
def auto_review_product(condition_note, uploaded_filenames):
    if not uploaded_filenames:
        return False, "審查未通過：未上傳任何商品實物照片，無法核實損壞程度。"

    if len(condition_note.strip()) < 4:
        return False, "審查未通過：新舊與損壞狀況描述過於簡短，請詳細說明。"

    damage_keywords = ['broken', 'damage', 'bad', '壞', '損', '刮', '破', '裂', '瑕疵']
    claim_perfect = ['全新', '無損', '完好', '完美', '100%新']

    filename_has_damage = any(
        any(k in fname.lower() for k in damage_keywords)
        for fname in uploaded_filenames
    )
    text_claims_perfect = any(k in condition_note for k in claim_perfect)

    if filename_has_damage and text_claims_perfect:
        return False, "審查未通過：系統偵測照片中商品有明顯損壞/瑕疵，與文字描述「全新/無損」不相符，不能公開。"

    return True, "審查通過：照片與文字描述相符，已允許公開上架。"

# 首頁：支援關鍵字搜尋 + 快速分類篩選
@app.route('/')
def index():
    if 'user_id' not in session:
        return redirect(url_for('login'))

    keyword = request.args.get('q', '').strip()
    selected_cat = request.args.get('cat', '').strip()

    with get_db() as conn:
        base_sql = '''
            SELECT p.*, u.name as owner_name,
                   (SELECT COUNT(*) FROM likes l WHERE l.product_id = p.id) as like_count,
                   (SELECT COUNT(*) FROM comments c WHERE c.product_id = p.id) as comment_count
            FROM products p
            JOIN users u ON p.user_id = u.id
            WHERE p.status = 'approved'
        '''
        params = []
        if selected_cat:
            base_sql += ' AND p.category LIKE ?'
            params.append(f'%{selected_cat}%')
        if keyword:
            base_sql += ' AND (p.title LIKE ? OR p.category LIKE ?)'
            params.extend([f'%{keyword}%', f'%{keyword}%'])

        products = conn.execute(base_sql + ' ORDER BY p.id DESC', params).fetchall()
    return render_template('index.html', products=products, keyword=keyword, selected_cat=selected_cat)

@app.route('/login', methods=['GET', 'POST'])
def login():
    if 'user_id' in session:
        return redirect(url_for('index'))

    if request.method == 'POST':
        email = request.form.get('email', '').strip()
        password = request.form.get('password', '').strip()
        if not email.endswith('@ems.niu.edu.tw'):
            flash('請使用學校 @ems.niu.edu.tw 信箱登入！')
            return redirect(url_for('login'))
        with get_db() as conn:
            user = conn.execute('SELECT * FROM users WHERE email = ? AND password = ?', (email, password)).fetchone()
            if user:
                session['user_id'] = user['id']
                session['user_name'] = user['name']
                return redirect(url_for('index'))
            else:
                flash('帳號或密碼錯誤。')
    return render_template('login.html')

@app.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        email = request.form.get('email', '').strip()
        password = request.form.get('password', '').strip()
        name = request.form.get('name', '').strip()
        student_id = request.form.get('student_id', '').strip()
        department = request.form.get('department', '').strip()
        if not email.endswith('@ems.niu.edu.tw'):
            flash('僅限使用學校 @ems.niu.edu.tw 信箱註冊！')
            return redirect(url_for('register'))
        with get_db() as conn:
            try:
                conn.execute(
                    'INSERT INTO users (email, password, name, student_id, department) VALUES (?, ?, ?, ?, ?)',
                    (email, password, name, student_id, department)
                )
                conn.commit()
                flash('註冊成功！請使用剛剛的帳號密碼登入。')
                return redirect(url_for('login'))
            except sqlite3.IntegrityError:
                flash('此信箱已經註冊過了。')
    return render_template('register.html')

@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('login'))

@app.route('/upload', methods=['GET', 'POST'])
def upload():
    if 'user_id' not in session:
        flash('請先登入再上架商品！')
        return redirect(url_for('login'))

    if request.method == 'POST':
        title = request.form['title'].strip()
        category = request.form['category']
        price = int(request.form.get('price', 0))
        condition_note = request.form['condition_note'].strip()
        wish_item = request.form['wish_item'].strip()

        files = request.files.getlist('images')
        valid_files = [f for f in files if f and f.filename]

        if len(valid_files) > 10:
            flash('最多只能上傳 10 張照片，請重新選擇！')
            return redirect(url_for('upload'))

        original_filenames = [f.filename for f in valid_files]
        saved_paths = []

        for f in valid_files:
            ext = os.path.splitext(f.filename)[1].lower()
            unique_name = f"{uuid.uuid4().hex}{ext}"
            f.save(os.path.join(app.config['UPLOAD_FOLDER'], unique_name))
            saved_paths.append(f"uploads/{unique_name}")

        cover_image = saved_paths[0] if saved_paths else ''
        passed, review_note = auto_review_product(condition_note, original_filenames)
        status = 'approved' if passed else 'rejected'

        with get_db() as conn:
            cur = conn.execute('''
                INSERT INTO products (user_id, title, category, price, condition_note, wish_item, image_path, status, review_note)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', (session['user_id'], title, category, price, condition_note, wish_item, cover_image, status, review_note))
            product_id = cur.lastrowid

            for path in saved_paths:
                conn.execute('INSERT INTO product_images (product_id, image_path) VALUES (?, ?)', (product_id, path))
            conn.commit()

        if passed:
            flash(f'✅ {review_note}')
            return redirect(url_for('index'))
        else:
            flash(f'❌ {review_note}（此商品已暫存於個人主頁，不會公開顯示）')
            return redirect(url_for('profile'))

    return render_template('upload.html')

@app.route('/product/<int:product_id>/edit', methods=['GET', 'POST'])
def edit_product(product_id):
    if 'user_id' not in session:
        flash('請先登入！')
        return redirect(url_for('login'))

    with get_db() as conn:
        product = conn.execute('SELECT * FROM products WHERE id = ? AND user_id = ?', (product_id, session['user_id'])).fetchone()
        if not product:
            flash('找不到該商品或您無權限編輯。')
            return redirect(url_for('profile'))

        if request.method == 'POST':
            title = request.form['title'].strip()
            category = request.form['category']
            price = int(request.form.get('price', 0))
            condition_note = request.form['condition_note'].strip()
            wish_item = request.form['wish_item'].strip()

            files = request.files.getlist('images')
            valid_files = [f for f in files if f and f.filename]

            if len(valid_files) > 10:
                flash('最多只能上傳 10 張照片，請重新選擇！')
                return redirect(url_for('edit_product', product_id=product_id))

            if valid_files:
                original_filenames = [f.filename for f in valid_files]
                saved_paths = []
                for f in valid_files:
                    ext = os.path.splitext(f.filename)[1].lower()
                    unique_name = f"{uuid.uuid4().hex}{ext}"
                    f.save(os.path.join(app.config['UPLOAD_FOLDER'], unique_name))
                    saved_paths.append(f"uploads/{unique_name}")

                cover_image = saved_paths[0]
                conn.execute('DELETE FROM product_images WHERE product_id = ?', (product_id,))
                for path in saved_paths:
                    conn.execute('INSERT INTO product_images (product_id, image_path) VALUES (?, ?)', (product_id, path))
            else:
                cover_image = product['image_path']
                original_filenames = [cover_image] if cover_image else []

            passed, review_note = auto_review_product(condition_note, original_filenames)
            status = 'approved' if passed else 'rejected'

            conn.execute('''
                UPDATE products
                SET title = ?, category = ?, price = ?, condition_note = ?, wish_item = ?, image_path = ?, status = ?, review_note = ?
                WHERE id = ?
            ''', (title, category, price, condition_note, wish_item, cover_image, status, review_note, product_id))
            conn.commit()

            if passed:
                flash(f'✅ 重新審查通過！{review_note}')
                return redirect(url_for('index'))
            else:
                flash(f'❌ {review_note}')
                return redirect(url_for('edit_product', product_id=product_id))

    return render_template('edit_product.html', product=product)

@app.route('/product/<int:product_id>')
def product_detail(product_id):
    if 'user_id' not in session:
        flash('請先登入！')
        return redirect(url_for('login'))

    now = datetime.now().strftime('%Y-%m-%d %H:%M')
    with get_db() as conn:
        product = conn.execute(
            'SELECT p.*, u.name as owner_name, u.department as owner_dept FROM products p JOIN users u ON p.user_id = u.id WHERE p.id = ?',
            (product_id,)
        ).fetchone()
        if not product:
            flash('找不到該商品。')
            return redirect(url_for('index'))

        if product['status'] != 'approved' and session.get('user_id') != product['user_id']:
            flash('此商品尚未通過審查，目前無法檢視。')
            return redirect(url_for('index'))

        images = conn.execute('SELECT image_path FROM product_images WHERE product_id = ?', (product_id,)).fetchall()

        uid = session['user_id']
        conn.execute('DELETE FROM view_history WHERE user_id = ? AND product_id = ?', (uid, product_id))
        conn.execute('INSERT INTO view_history (user_id, product_id, viewed_at) VALUES (?, ?, ?)', (uid, product_id, now))
        conn.commit()
        liked = conn.execute('SELECT 1 FROM likes WHERE user_id = ? AND product_id = ?', (uid, product_id)).fetchone()
        user_liked = bool(liked)

        like_count = conn.execute('SELECT COUNT(*) FROM likes WHERE product_id = ?', (product_id,)).fetchone()[0]

        all_comments = conn.execute('''
            SELECT c.*, u.name as user_name, u.department as user_dept
            FROM comments c JOIN users u ON c.user_id = u.id
            WHERE c.product_id = ? ORDER BY c.id ASC
        ''', (product_id,)).fetchall()

        top_comments = []
        replies_map = {}
        for c in all_comments:
            if c['parent_id'] is None:
                top_comments.append(c)
            else:
                replies_map.setdefault(c['parent_id'], []).append(c)
        top_comments.reverse()

    return render_template(
        'product_detail.html',
        product=product,
        images=images,
        like_count=like_count,
        user_liked=user_liked,
        top_comments=top_comments,
        replies_map=replies_map,
        total_comments=len(all_comments)
    )

# 按讚／取消按讚（並發送通知給商品主人）
@app.route('/product/<int:product_id>/like', methods=['POST'])
def toggle_like(product_id):
    if 'user_id' not in session:
        flash('請先登入才能按讚！')
        return redirect(url_for('login'))
    uid = session['user_id']
    now = datetime.now().strftime('%Y-%m-%d %H:%M')
    with get_db() as conn:
        product = conn.execute('SELECT user_id, title FROM products WHERE id = ?', (product_id,)).fetchone()
        existing = conn.execute('SELECT id FROM likes WHERE user_id = ? AND product_id = ?', (uid, product_id)).fetchone()
        if existing:
            conn.execute('DELETE FROM likes WHERE id = ?', (existing['id'],))
        else:
            conn.execute('INSERT INTO likes (user_id, product_id) VALUES (?, ?)', (uid, product_id))
            # 如果不是自己按自己的讚，就產生一筆通知
            if product and product['user_id'] != uid:
                conn.execute(
                    'INSERT INTO notifications (user_id, actor_id, product_id, notif_type, content, created_at, is_read) VALUES (?, ?, ?, ?, ?, ?, 0)',
                    (product['user_id'], uid, product_id, 'like', f"按讚了你的商品「{product['title']}」", now)
                )
        conn.commit()
    return redirect(url_for('product_detail', product_id=product_id))

# 新增留言或回覆（並發送通知給商品主人／原留言者）
@app.route('/product/<int:product_id>/comment', methods=['POST'])
def add_comment(product_id):
    if 'user_id' not in session:
        flash('請先登入才能留言！')
        return redirect(url_for('login'))
    uid = session['user_id']
    content = request.form.get('content', '').strip()
    parent_id = request.form.get('parent_id')
    parent_id = int(parent_id) if parent_id else None
    if content:
        now = datetime.now().strftime('%Y-%m-%d %H:%M')
        with get_db() as conn:
            conn.execute(
                'INSERT INTO comments (user_id, product_id, parent_id, content, created_at) VALUES (?, ?, ?, ?, ?)',
                (uid, product_id, parent_id, content, now)
            )
            product = conn.execute('SELECT user_id, title FROM products WHERE id = ?', (product_id,)).fetchone()
            # 通知商品主人
            if product and product['user_id'] != uid:
                conn.execute(
                    'INSERT INTO notifications (user_id, actor_id, product_id, notif_type, content, created_at, is_read) VALUES (?, ?, ?, ?, ?, ?, 0)',
                    (product['user_id'], uid, product_id, 'comment', f"在「{product['title']}」留言：{content}", now)
                )
            # 如果是回覆留言，也通知被回覆的原留言者
            if parent_id:
                parent_comment = conn.execute('SELECT user_id FROM comments WHERE id = ?', (parent_id,)).fetchone()
                if parent_comment and parent_comment['user_id'] != uid and parent_comment['user_id'] != product['user_id']:
                    conn.execute(
                        'INSERT INTO notifications (user_id, actor_id, product_id, notif_type, content, created_at, is_read) VALUES (?, ?, ?, ?, ?, ?, 0)',
                        (parent_comment['user_id'], uid, product_id, 'reply', f"回覆了你在「{product['title']}」的留言：{content}", now)
                    )
            conn.commit()
    return redirect(url_for('product_detail', product_id=product_id))

# 通知中心頁面（按讚、留言、回覆通知，進入後自動標記已讀）
@app.route('/notifications')
def notifications():
    if 'user_id' not in session:
        flash('請先登入才能查看通知！')
        return redirect(url_for('login'))
    uid = session['user_id']
    with get_db() as conn:
        notifs = conn.execute('''
            SELECT n.*, u.name as actor_name, u.department as actor_dept
            FROM notifications n
            JOIN users u ON n.actor_id = u.id
            WHERE n.user_id = ?
            ORDER BY n.id DESC
        ''', (uid,)).fetchall()
        # 進入頁面後把所有未讀通知標記為已讀
        conn.execute('UPDATE notifications SET is_read = 1 WHERE user_id = ? AND is_read = 0', (uid,))
        conn.commit()
    return render_template('notifications.html', notifs=notifs)

@app.route('/messages')
def messages_list():
    if 'user_id' not in session:
        flash('請先登入才能查看私訊！')
        return redirect(url_for('login'))
    uid = session['user_id']
    with get_db() as conn:
        partners = conn.execute('''
            SELECT u.id, u.name, u.department,
                   (SELECT m2.content FROM messages m2
                    WHERE (m2.sender_id = u.id AND m2.receiver_id = ?) OR (m2.sender_id = ? AND m2.receiver_id = u.id)
                    ORDER BY m2.id DESC LIMIT 1) as last_msg,
                   (SELECT m2.created_at FROM messages m2
                    WHERE (m2.sender_id = u.id AND m2.receiver_id = ?) OR (m2.sender_id = ? AND m2.receiver_id = u.id)
                    ORDER BY m2.id DESC LIMIT 1) as last_time,
                   (SELECT COUNT(*) FROM messages m3
                    WHERE m3.sender_id = u.id AND m3.receiver_id = ? AND m3.is_read = 0) as unread_count
            FROM users u
            WHERE u.id != ? AND u.id IN (
                SELECT sender_id FROM messages WHERE receiver_id = ?
                UNION
                SELECT receiver_id FROM messages WHERE sender_id = ?
            )
            ORDER BY last_time DESC
        ''', (uid, uid, uid, uid, uid, uid, uid, uid)).fetchall()
    return render_template('messages.html', partners=partners)

@app.route('/chat/<int:other_user_id>', methods=['GET', 'POST'])
def chat(other_user_id):
    if 'user_id' not in session:
        flash('請先登入才能私訊！')
        return redirect(url_for('login'))
    uid = session['user_id']
    if uid == other_user_id:
        flash('不能私訊自己喔！')
        return redirect(url_for('messages_list'))

    with get_db() as conn:
        other_user = conn.execute('SELECT * FROM users WHERE id = ?', (other_user_id,)).fetchone()
        if not other_user:
            flash('找不到該使用者。')
            return redirect(url_for('messages_list'))

        if request.method == 'POST':
            content = request.form.get('content', '').strip()
            if content:
                now = datetime.now().strftime('%Y-%m-%d %H:%M')
                conn.execute(
                    'INSERT INTO messages (sender_id, receiver_id, content, created_at, is_read) VALUES (?, ?, ?, ?, 0)',
                    (uid, other_user_id, content, now)
                )
                conn.commit()
            return redirect(url_for('chat', other_user_id=other_user_id))

        conn.execute('UPDATE messages SET is_read = 1 WHERE sender_id = ? AND receiver_id = ? AND is_read = 0', (other_user_id, uid))
        conn.commit()

        chat_history = conn.execute('''
            SELECT m.*, u.name as sender_name
            FROM messages m
            JOIN users u ON m.sender_id = u.id
            WHERE (m.sender_id = ? AND m.receiver_id = ?)
               OR (m.sender_id = ? AND m.receiver_id = ?)
            ORDER BY m.id ASC
        ''', (uid, other_user_id, other_user_id, uid)).fetchall()

    return render_template('chat.html', other_user=other_user, chat_history=chat_history)

@app.route('/profile', methods=['GET', 'POST'])
def profile():
    if 'user_id' not in session:
        flash('請先登入！')
        return redirect(url_for('login'))
    uid = session['user_id']
    with get_db() as conn:
        if request.method == 'POST':
            name = request.form.get('name', '').strip()
            student_id = request.form.get('student_id', '').strip()
            department = request.form.get('department', '').strip()
            conn.execute('UPDATE users SET name = ?, student_id = ?, department = ? WHERE id = ?', (name, student_id, department, uid))
            conn.commit()
            session['user_name'] = name
            flash('個人資料已更新！')
            return redirect(url_for('profile'))

        user = conn.execute('SELECT * FROM users WHERE id = ?', (uid,)).fetchone()
        my_products = conn.execute('SELECT * FROM products WHERE user_id = ? ORDER BY id DESC', (uid,)).fetchall()
        liked_products = conn.execute('''
            SELECT p.* FROM products p
            JOIN likes l ON p.id = l.product_id
            WHERE l.user_id = ? ORDER BY l.id DESC
        ''', (uid,)).fetchall()
        my_comments = conn.execute('''
            SELECT c.*, p.title as product_title
            FROM comments c JOIN products p ON c.product_id = p.id
            WHERE c.user_id = ? ORDER BY c.id DESC
        ''', (uid,)).fetchall()

    return render_template('profile.html', user=user, my_products=my_products, liked_products=liked_products, my_comments=my_comments)

@app.route('/history')
def history():
    if 'user_id' not in session:
        flash('請先登入才能查看瀏覽紀錄！')
        return redirect(url_for('login'))
    with get_db() as conn:
        records = conn.execute('''
            SELECT p.*, v.viewed_at, u.name as owner_name
            FROM view_history v
            JOIN products p ON v.product_id = p.id
            JOIN users u ON p.user_id = u.id
            WHERE v.user_id = ?
            ORDER BY v.id DESC
        ''', (session['user_id'],)).fetchall()
    return render_template('history.html', records=records)

if __name__ == '__main__':
    init_db()
    app.run(debug=True)