from flask import Flask, request, jsonify
from flask_cors import CORS
import sqlite3
import os
import logging

logging.basicConfig(level=logging.INFO)
log = logging.getLogger(__name__)

app = Flask(__name__)
CORS(app)

DB_PATH = '/tmp/dotify.db'

def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    try:
        conn = get_db()
        c = conn.cursor()
        c.execute('''CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT UNIQUE NOT NULL, password TEXT NOT NULL)''')
        c.execute('''CREATE TABLE IF NOT EXISTS tracks (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, artist TEXT NOT NULL, duration INTEGER, cover_url TEXT, audio_url TEXT, source TEXT)''')
        c.execute('''CREATE TABLE IF NOT EXISTS playlists (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, name TEXT NOT NULL, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)''')
        c.execute('''CREATE TABLE IF NOT EXISTS playlist_tracks (id INTEGER PRIMARY KEY AUTOINCREMENT, playlist_id INTEGER NOT NULL, track_id INTEGER NOT NULL, position INTEGER)''')
        c.execute('''CREATE TABLE IF NOT EXISTS favorites (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, track_id INTEGER NOT NULL, added_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, UNIQUE(user_id, track_id))''')
        c.execute('''CREATE TABLE IF NOT EXISTS downloads (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, track_id INTEGER NOT NULL, local_path TEXT, downloaded_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, UNIQUE(user_id, track_id))''')
        c.execute('''CREATE TABLE IF NOT EXISTS subscribed_artists (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, artist_id TEXT NOT NULL, artist_name TEXT NOT NULL, artist_image TEXT, subscribed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, UNIQUE(user_id, artist_id))''')
        conn.commit()
        conn.close()
        log.info("DB tables ready")
    except Exception as e:
        log.error(f"init_db error: {e}")

# Вызываем при импорте — таблицы создаются сразу
init_db()

@app.route('/')
def index():
    return jsonify({'status': 'ok', 'db': os.path.exists(DB_PATH)})

@app.route('/auth/register', methods=['POST'])
def register():
    init_db()
    try:
        data = request.json
        if not data:
            return jsonify({'ok': False, 'error': 'Пустое тело'}), 400
        username = data.get('username')
        password = data.get('password')
        if not username or not password:
            return jsonify({'ok': False, 'error': 'username и password обязательны'}), 400
        conn = get_db()
        cursor = conn.execute('INSERT INTO users (username, password) VALUES (?, ?)', (username, password))
        conn.commit()
        user_id = cursor.lastrowid
        conn.close()
        return jsonify({'ok': True, 'user_id': user_id})
    except sqlite3.IntegrityError:
        return jsonify({'ok': False, 'error': 'username уже занят'}), 409
    except Exception as e:
        log.error(f"Register error: {e}")
        return jsonify({'ok': False, 'error': str(e)}), 500

@app.route('/auth/login', methods=['POST'])
def login():
    init_db()
    try:
        data = request.json
        username = data.get('username')
        password = data.get('password')
        conn = get_db()
        user = conn.execute('SELECT id FROM users WHERE username=? AND password=?', (username, password)).fetchone()
        conn.close()
        if user:
            return jsonify({'ok': True, 'user_id': user['id']})
        return jsonify({'ok': False, 'error': 'неверный логин или пароль'}), 401
    except Exception as e:
        log.error(f"Login error: {e}")
        return jsonify({'ok': False, 'error': str(e)}), 500

@app.route('/tracks/search', methods=['GET'])
def search_tracks():
    q = request.args.get('q', '')
    conn = get_db()
    tracks = conn.execute('SELECT * FROM tracks WHERE title LIKE ? OR artist LIKE ?', (f'%{q}%', f'%{q}%')).fetchall()
    conn.close()
    return jsonify([dict(t) for t in tracks])

@app.route('/favorites/add', methods=['POST'])
def add_favorite():
    init_db()
    try:
        data = request.json
        conn = get_db()
        conn.execute('INSERT INTO favorites (user_id, track_id) VALUES (?, ?)', (data['user_id'], data['track_id']))
        conn.commit()
        conn.close()
        return jsonify({'ok': True})
    except sqlite3.IntegrityError:
        return jsonify({'ok': False, 'error': 'уже в избранном'}), 409
    except Exception as e:
        log.error(f"Add favorite error: {e}")
        return jsonify({'ok': False, 'error': str(e)}), 500

@app.route('/favorites/remove', methods=['POST'])
def remove_favorite():
    data = request.json
    conn = get_db()
    conn.execute('DELETE FROM favorites WHERE user_id=? AND track_id=?', (data['user_id'], data['track_id']))
    conn.commit()
    conn.close()
    return jsonify({'ok': True})

@app.route('/favorites/list', methods=['GET'])
def list_favorites():
    user_id = request.args.get('user_id')
    conn = get_db()
    tracks = conn.execute('SELECT t.* FROM tracks t JOIN favorites f ON t.id=f.track_id WHERE f.user_id=?', (user_id,)).fetchall()
    conn.close()
    return jsonify([dict(t) for t in tracks])

@app.route('/playlists/list', methods=['GET'])
def list_playlists():
    user_id = request.args.get('user_id')
    conn = get_db()
    playlists = conn.execute('SELECT p.*, COUNT(pt.track_id) as track_count FROM playlists p LEFT JOIN playlist_tracks pt ON p.id=pt.playlist_id WHERE p.user_id=? GROUP BY p.id', (user_id,)).fetchall()
    conn.close()
    return jsonify([dict(p) for p in playlists])

@app.route('/playlists/create', methods=['POST'])
def create_playlist():
    init_db()
    data = request.json
    conn = get_db()
    cursor = conn.execute('INSERT INTO playlists (user_id, name) VALUES (?, ?)', (data['user_id'], data['name']))
    conn.commit()
    playlist_id = cursor.lastrowid
    conn.close()
    return jsonify({'ok': True, 'playlist_id': playlist_id})

@app.route('/playlists/add_track', methods=['POST'])
def add_track_to_playlist():
    data = request.json
    conn = get_db()
    max_pos = conn.execute('SELECT MAX(position) FROM playlist_tracks WHERE playlist_id=?', (data['playlist_id'],)).fetchone()[0] or 0
    conn.execute('INSERT INTO playlist_tracks (playlist_id, track_id, position) VALUES (?, ?, ?)', (data['playlist_id'], data['track_id'], max_pos + 1))
    conn.commit()
    conn.close()
    return jsonify({'ok': True})

@app.route('/downloads/add', methods=['POST'])
def add_download():
    init_db()
    try:
        data = request.json
        conn = get_db()
        conn.execute('INSERT INTO downloads (user_id, track_id) VALUES (?, ?)', (data['user_id'], data['track_id']))
        conn.commit()
        conn.close()
        return jsonify({'ok': True})
    except sqlite3.IntegrityError:
        return jsonify({'ok': False, 'error': 'уже скачано'}), 409
    except Exception as e:
        log.error(f"Download error: {e}")
        return jsonify({'ok': False, 'error': str(e)}), 500

@app.route('/downloads/list', methods=['GET'])
def list_downloads():
    user_id = request.args.get('user_id')
    conn = get_db()
    tracks = conn.execute('SELECT t.* FROM tracks t JOIN downloads d ON t.id=d.track_id WHERE d.user_id=?', (user_id,)).fetchall()
    conn.close()
    return jsonify([dict(t) for t in tracks])

@app.route('/artists/subscribe', methods=['POST'])
def subscribe_artist():
    init_db()
    try:
        data = request.json
        conn = get_db()
        conn.execute('INSERT INTO subscribed_artists (user_id, artist_id, artist_name, artist_image) VALUES (?, ?, ?, ?)',
                     (data['user_id'], data['artist_id'], data['artist_name'], data.get('artist_image', '')))
        conn.commit()
        conn.close()
        return jsonify({'ok': True})
    except sqlite3.IntegrityError:
        return jsonify({'ok': False, 'error': 'уже подписан'}), 409
    except Exception as e:
        log.error(f"Subscribe error: {e}")
        return jsonify({'ok': False, 'error': str(e)}), 500

@app.route('/artists/unsubscribe', methods=['POST'])
def unsubscribe_artist():
    data = request.json
    conn = get_db()
    conn.execute('DELETE FROM subscribed_artists WHERE user_id=? AND artist_id=?', (data['user_id'], data['artist_id']))
    conn.commit()
    conn.close()
    return jsonify({'ok': True})

@app.route('/artists/subscribed', methods=['GET'])
def list_subscribed_artists():
    user_id = request.args.get('user_id')
    conn = get_db()
    artists = conn.execute('SELECT * FROM subscribed_artists WHERE user_id=?', (user_id,)).fetchall()
    conn.close()
    return jsonify([dict(a) for a in artists])

@app.route('/sync', methods=['GET'])
def sync():
    init_db()
    user_id = request.args.get('user_id')
    conn = get_db()
    favorites = conn.execute('SELECT track_id FROM favorites WHERE user_id=?', (user_id,)).fetchall()
    playlists = conn.execute('SELECT p.*, COUNT(pt.track_id) as track_count FROM playlists p LEFT JOIN playlist_tracks pt ON p.id=pt.playlist_id WHERE p.user_id=? GROUP BY p.id', (user_id,)).fetchall()
    downloads = conn.execute('SELECT track_id FROM downloads WHERE user_id=?', (user_id,)).fetchall()
    artists = conn.execute('SELECT * FROM subscribed_artists WHERE user_id=?', (user_id,)).fetchall()
    conn.close()
    return jsonify({
        'favorites': [dict(f) for f in favorites],
        'playlists': [dict(p) for p in playlists],
        'downloads': [dict(d) for d in downloads],
        'artists': [dict(a) for a in artists]
    })

if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5000))
    app.run(host='0.0.0.0', port=port, debug=False)
