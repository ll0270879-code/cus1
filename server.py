from flask import Flask, request, jsonify
from flask_cors import CORS
import os
import logging
import json
import time
import urllib.request
import urllib.parse

logging.basicConfig(level=logging.INFO)
log = logging.getLogger(__name__)

app = Flask(__name__)
CORS(app)

# PostgreSQL подключение
DATABASE_URL = os.environ.get('DATABASE_URL')

def get_db():
    import psycopg
    conn = psycopg.connect(DATABASE_URL)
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

# Кеш для stream URL
_stream_cache = {}
CACHE_TTL = 3600

@app.route('/')
def index():
    return jsonify({'status': 'ok', 'db': True})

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
        import yt_dlp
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
        import yt_dlp
        data = request.json
        video_id = data.get('video_id', '')
        if not video_id:
            return jsonify({'ok': False, 'error': 'empty video_id'}), 400
        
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

@app.route('/soundcloud/search', methods=['POST'])
def soundcloud_search():
    try:
        data = request.json
        query = data.get('query', '')
        if not query:
            return jsonify({'ok': False, 'error': 'empty query'}), 400
        
        # Получаем актуальный client_id
        client_id = get_sc_client_id()
        
        params = urllib.parse.urlencode({
            'q': query,
            'client_id': client_id,
            'limit': 20,
            'offset': 0
        })
        url = f'https://api-v2.soundcloud.com/search?{params}'
        
        req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
        with urllib.request.urlopen(req, timeout=10) as resp:
            results = json.loads(resp.read().decode())
        
        tracks = []
        for item in results.get('collection', []):
            if item.get('kind') != 'track':
                continue
            
            track_id = item.get('id')
            title = item.get('title', '')
            artist = item.get('user', {}).get('username', '')
            duration = item.get('duration', 0) // 1000
            artwork = item.get('artwork_url', '').replace('-large', '-t500x500')
            
            tracks.append({
                'id': f'sc_{track_id}',
                'soundcloud_track_id': track_id,
                'title': title,
                'artist': artist,
                'duration': duration,
                'cover_url': artwork,
                'source': 'soundcloud'
            })
        
        return jsonify({'ok': True, 'tracks': tracks})
    except Exception as e:
        log.error(f"SC search error: {e}")
        return jsonify({'ok': False, 'error': str(e)}), 500

@app.route('/soundcloud/stream', methods=['POST'])
def soundcloud_stream():
    try:
        data = request.json
        track_id = data.get('track_id', '')
        if not track_id:
            return jsonify({'ok': False, 'error': 'empty track_id'}), 400
        
        cached = _stream_cache.get(f'sc_{track_id}')
        if cached and cached['expires_at'] > time.time():
            return jsonify({'ok': True, 'url': cached['url']})
        
        client_id = get_sc_client_id()
        params = urllib.parse.urlencode({'client_id': client_id})
        url = f'https://api-v2.soundcloud.com/media/soundcloud:tracks:{track_id}/stream?{params}'
        
        req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
        with urllib.request.urlopen(req, timeout=10) as resp:
            result = json.loads(resp.read().decode())
        
        stream_url = result.get('url')
        if not stream_url:
            return jsonify({'ok': False, 'error': 'no stream url'}), 500
        
        _stream_cache[f'sc_{track_id}'] = {'url': stream_url, 'expires_at': time.time() + CACHE_TTL}
        return jsonify({'ok': True, 'url': stream_url})
    except Exception as e:
        log.error(f"SC stream error: {e}")
        return jsonify({'ok': False, 'error': str(e)}), 500

def get_sc_client_id():
    # Пытаемся получить актуальный client_id из веб-версии SoundCloud
    try:
        req = urllib.request.Request('https://soundcloud.com', headers={'User-Agent': 'Mozilla/5.0'})
        with urllib.request.urlopen(req, timeout=5) as resp:
            html = resp.read().decode()
            # Ищем client_id в HTML
            import re
            match = re.search(r'client_id=([a-zA-Z0-9]{32})', html)
            if match:
                return match.group(1)
    except:
        pass
    # Fallback на старый client_id
    return 'a3e059563d7fd3372b49b37f00a00bcf'

# Остальные эндпоинты (favorites, playlists, downloads, sync) — аналогично, но с PostgreSQL синтаксисом (%s вместо ?)

@app.route('/favorites/add', methods=['POST'])
def add_favorite():
    try:
        data = request.json
        conn = get_db()
        c = conn.cursor()
        c.execute('INSERT INTO favorites (user_id, track_id) VALUES (%s, %s)', (data['user_id'], data['track_id']))
        conn.close()
        return jsonify({'ok': True})
    except Exception as e:
        if 'duplicate' in str(e).lower():
            return jsonify({'ok': False, 'error': 'уже в избранном'}), 409
        return jsonify({'ok': False, 'error': str(e)}), 500

@app.route('/favorites/remove', methods=['POST'])
def remove_favorite():
    data = request.json
    conn = get_db()
    c = conn.cursor()
    c.execute('DELETE FROM favorites WHERE user_id=%s AND track_id=%s', (data['user_id'], data['track_id']))
    conn.close()
    return jsonify({'ok': True})

@app.route('/favorites/list', methods=['GET'])
def list_favorites():
    user_id = request.args.get('user_id')
    conn = get_db()
    c = conn.cursor()
    c.execute('SELECT t.* FROM tracks t JOIN favorites f ON t.id=f.track_id WHERE f.user_id=%s', (user_id,))
    tracks = [{'id': row[0], 'title': row[1], 'artist': row[2], 'duration': row[3], 'cover_url': row[4], 'audio_url': row[5], 'source': row[6]} for row in c.fetchall()]
    conn.close()
    return jsonify(tracks)

@app.route('/playlists/list', methods=['GET'])
def list_playlists():
    user_id = request.args.get('user_id')
    conn = get_db()
    c = conn.cursor()
    c.execute('SELECT p.*, COUNT(pt.track_id) as track_count FROM playlists p LEFT JOIN playlist_tracks pt ON p.id=pt.playlist_id WHERE p.user_id=%s GROUP BY p.id', (user_id,))
    playlists = [{'id': row[0], 'user_id': row[1], 'name': row[2], 'track_count': row[3]} for row in c.fetchall()]
    conn.close()
    return jsonify(playlists)

@app.route('/playlists/create', methods=['POST'])
def create_playlist():
    data = request.json
    conn = get_db()
    c = conn.cursor()
    c.execute('INSERT INTO playlists (user_id, name) VALUES (%s, %s) RETURNING id', (data['user_id'], data['name']))
    playlist_id = c.fetchone()[0]
    conn.close()
    return jsonify({'ok': True, 'playlist_id': playlist_id})

@app.route('/playlists/add_track', methods=['POST'])
def add_track_to_playlist():
    data = request.json
    conn = get_db()
    c = conn.cursor()
    c.execute('SELECT MAX(position) FROM playlist_tracks WHERE playlist_id=%s', (data['playlist_id'],))
    max_pos = c.fetchone()[0] or 0
    c.execute('INSERT INTO playlist_tracks (playlist_id, track_id, position) VALUES (%s, %s, %s)', (data['playlist_id'], data['track_id'], max_pos + 1))
    conn.close()
    return jsonify({'ok': True})

@app.route('/downloads/add', methods=['POST'])
def add_download():
    try:
        data = request.json
        conn = get_db()
        c = conn.cursor()
        c.execute('INSERT INTO downloads (user_id, track_id) VALUES (%s, %s)', (data['user_id'], data['track_id']))
        conn.close()
        return jsonify({'ok': True})
    except Exception as e:
        if 'duplicate' in str(e).lower():
            return jsonify({'ok': False, 'error': 'уже скачано'}), 409
        return jsonify({'ok': False, 'error': str(e)}), 500

@app.route('/downloads/list', methods=['GET'])
def list_downloads():
    user_id = request.args.get('user_id')
    conn = get_db()
    c = conn.cursor()
    c.execute('SELECT t.* FROM tracks t JOIN downloads d ON t.id=d.track_id WHERE d.user_id=%s', (user_id,))
    tracks = [{'id': row[0], 'title': row[1], 'artist': row[2], 'duration': row[3], 'cover_url': row[4], 'audio_url': row[5], 'source': row[6]} for row in c.fetchall()]
    conn.close()
    return jsonify(tracks)

@app.route('/artists/subscribe', methods=['POST'])
def subscribe_artist():
    try:
        data = request.json
        conn = get_db()
        c = conn.cursor()
        c.execute('INSERT INTO subscribed_artists (user_id, artist_id, artist_name, artist_image) VALUES (%s, %s, %s, %s)',
                  (data['user_id'], data['artist_id'], data['artist_name'], data.get('artist_image', '')))
        conn.close()
        return jsonify({'ok': True})
    except Exception as e:
        if 'duplicate' in str(e).lower():
            return jsonify({'ok': False, 'error': 'уже подписан'}), 409
        return jsonify({'ok': False, 'error': str(e)}), 500

@app.route('/artists/unsubscribe', methods=['POST'])
def unsubscribe_artist():
    data = request.json
    conn = get_db()
    c = conn.cursor()
    c.execute('DELETE FROM subscribed_artists WHERE user_id=%s AND artist_id=%s', (data['user_id'], data['artist_id']))
    conn.close()
    return jsonify({'ok': True})

@app.route('/artists/subscribed', methods=['GET'])
def list_subscribed_artists():
    user_id = request.args.get('user_id')
    conn = get_db()
    c = conn.cursor()
    c.execute('SELECT * FROM subscribed_artists WHERE user_id=%s', (user_id,))
    artists = [{'id': row[0], 'user_id': row[1], 'artist_id': row[2], 'artist_name': row[3], 'artist_image': row[4]} for row in c.fetchall()]
    conn.close()
    return jsonify(artists)

@app.route('/sync', methods=['GET'])
def sync():
    user_id = request.args.get('user_id')
    conn = get_db()
    c = conn.cursor()
    c.execute('SELECT track_id FROM favorites WHERE user_id=%s', (user_id,))
    favorites = [row[0] for row in c.fetchall()]
    c.execute('SELECT p.*, COUNT(pt.track_id) as track_count FROM playlists p LEFT JOIN playlist_tracks pt ON p.id=pt.playlist_id WHERE p.user_id=%s GROUP BY p.id', (user_id,))
    playlists = [{'id': row[0], 'user_id': row[1], 'name': row[2], 'track_count': row[3]} for row in c.fetchall()]
    c.execute('SELECT track_id FROM downloads WHERE user_id=%s', (user_id,))
    downloads = [row[0] for row in c.fetchall()]
    c.execute('SELECT * FROM subscribed_artists WHERE user_id=%s', (user_id,))
    artists = [{'id': row[0], 'user_id': row[1], 'artist_id': row[2], 'artist_name': row[3], 'artist_image': row[4]} for row in c.fetchall()]
    conn.close()
    return jsonify({
        'favorites': favorites,
        'playlists': playlists,
        'downloads': downloads,
        'artists': artists
    })

if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5000))
    app.run(host='0.0.0.0', port=port)
