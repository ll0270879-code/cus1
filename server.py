from flask import Flask, request, jsonify
from flask_cors import CORS
import os
import logging
import json
import time
import yt_dlp

logging.basicConfig(level=logging.INFO)
log = logging.getLogger(__name__)

app = Flask(__name__)
CORS(app)

# PostgreSQL подключение
DATABASE_URL = os.environ.get('DATABASE_URL')

def get_db():
    import psycopg2
    conn = psycopg2.connect(DATABASE_URL)
    conn.autocommit = True
    return conn

def init_db():
    try:
        conn = get_db()
        c = conn.cursor()
        c.execute('''CREATE TABLE IF NOT EXISTS users (
            id SERIAL PRIMARY KEY, username TEXT UNIQUE NOT NULL, password TEXT NOT NULL)''')
        c.execute('''CREATE TABLE IF NOT EXISTS tracks (
            id SERIAL PRIMARY KEY, title TEXT NOT NULL, artist TEXT NOT NULL, 
            duration INTEGER, cover_url TEXT, audio_url TEXT, source TEXT)''')
        c.execute('''CREATE TABLE IF NOT EXISTS playlists (
            id SERIAL PRIMARY KEY, user_id INTEGER NOT NULL, name TEXT NOT NULL)''')
        c.execute('''CREATE TABLE IF NOT EXISTS playlist_tracks (
            id SERIAL PRIMARY KEY, playlist_id INTEGER NOT NULL, 
            track_id INTEGER NOT NULL, position INTEGER)''')
        c.execute('''CREATE TABLE IF NOT EXISTS favorites (
            id SERIAL PRIMARY KEY, user_id INTEGER NOT NULL, track_id INTEGER NOT NULL,
            UNIQUE(user_id, track_id))''')
        c.execute('''CREATE TABLE IF NOT EXISTS downloads (
            id SERIAL PRIMARY KEY, user_id INTEGER NOT NULL, track_id INTEGER NOT NULL,
            UNIQUE(user_id, track_id))''')
        c.execute('''CREATE TABLE IF NOT EXISTS subscribed_artists (
            id SERIAL PRIMARY KEY, user_id INTEGER NOT NULL, artist_id TEXT NOT NULL,
            artist_name TEXT NOT NULL, artist_image TEXT, UNIQUE(user_id, artist_id))''')
        conn.close()
        log.info("DB OK")
    except Exception as e:
        log.error(f"DB ERROR: {e}")

init_db()

# Кеш для YouTube stream URL
_stream_cache = {}
CACHE_TTL = 3600

@app.route('/')
def index():
    return jsonify({'status': 'ok', 'youtube': True})

@app.route('/auth/register', methods=['POST'])
def register():
    try:
        data = request.json
        username = data.get('username')
        password = data.get('password')
        conn = get_db()
        c = conn.cursor()
        c.execute('INSERT INTO users (username, password) VALUES (%s, %s) RETURNING id', (username, password))
        user_id = c.fetchone()[0]
        conn.close()
        return jsonify({'ok': True, 'user_id': user_id})
    except Exception as e:
        if 'duplicate' in str(e).lower():
            return jsonify({'ok': False, 'error': 'username уже занят'}), 409
        return jsonify({'ok': False, 'error': str(e)}), 500

@app.route('/auth/login', methods=['POST'])
def login():
    try:
        data = request.json
        username = data.get('username')
        password = data.get('password')
        conn = get_db()
        c = conn.cursor()
        c.execute('SELECT id FROM users WHERE username=%s AND password=%s', (username, password))
        row = c.fetchone()
        conn.close()
        if row:
            return jsonify({'ok': True, 'user_id': row[0]})
        return jsonify({'ok': False, 'error': 'неверный логин или пароль'}), 401
    except Exception as e:
        return jsonify({'ok': False, 'error': str(e)}), 500

@app.route('/youtube/search', methods=['POST'])
def youtube_search():
    try:
        data = request.json
        query = data.get('query', '')
        if not query:
            return jsonify({'ok': False, 'error': 'empty query'}), 400
        
        ydl_opts = {
            'quiet': True,
            'no_warnings': True,
            'extract_flat': True,
            'default_search': 'ytsearch20:' + query
        }
        
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            results = ydl.extract_info(f'ytsearch20:{query}', download=False)
        
        tracks = []
        for item in results.get('entries', []):
            tracks.append({
                'id': f'yt_{item["id"]}',
                'youtube_video_id': item['id'],
                'title': item.get('title', ''),
                'artist': item.get('uploader', ''),
                'duration': item.get('duration', 0),
                'cover_url': f'https://img.youtube.com/vi/{item["id"]}/maxresdefault.jpg',
                'source': 'youtube'
            })
        
        return jsonify({'ok': True, 'tracks': tracks})
    except Exception as e:
        log.error(f"YT search error: {e}")
        return jsonify({'ok': False, 'error': str(e)}), 500

@app.route('/youtube/stream', methods=['POST'])
def youtube_stream():
    try:
        data = request.json
        video_id = data.get('video_id', '')
        if not video_id:
            return jsonify({'ok': False, 'error': 'empty video_id'}), 400
        
        # Проверяем кеш
        cached = _stream_cache.get(video_id)
        if cached and cached['expires_at'] > time.time():
            return jsonify({'ok': True, 'url': cached['url']})
        
        ydl_opts = {
            'quiet': True,
            'no_warnings': True,
            'format': 'bestaudio/best',
            'extract_flat': False
        }
        
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(f'https://www.youtube.com/watch?v={video_id}', download=False)
        
        url = info.get('url')
        if not url:
            return jsonify({'ok': False, 'error': 'no stream url'}), 500
        
        _stream_cache[video_id] = {'url': url, 'expires_at': time.time() + CACHE_TTL}
        return jsonify({'ok': True, 'url': url})
    except Exception as e:
        log.error(f"YT stream error: {e}")
        return jsonify({'ok': False, 'error': str(e)}), 500

@app.route('/youtube/lyrics', methods=['POST'])
def youtube_lyrics():
    try:
        data = request.json
        title = data.get('title', '')
        artist = data.get('artist', '')
        
        # LRCLIB
        import urllib.request
        import urllib.parse
        params = urllib.parse.urlencode({'track_name': title, 'artist_name': artist})
        url = f'https://lrclib.net/api/get?{params}'
        req = urllib.request.Request(url, headers={'User-Agent': 'KusCat/1.0'})
        
        with urllib.request.urlopen(req, timeout=10) as resp:
            result = json.loads(resp.read().decode())
        
        return jsonify({
            'ok': True,
            'synced': result.get('syncedLyrics'),
            'plain': result.get('plainLyrics')
        })
    except Exception as e:
        return jsonify({'ok': False, 'error': str(e)}), 500

# Остальные эндпоинты (favorites, playlists, downloads, sync) — аналогично, но с PostgreSQL синтаксисом (%s вместо ?)

if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5000))
    app.run(host='0.0.0.0', port=port)
