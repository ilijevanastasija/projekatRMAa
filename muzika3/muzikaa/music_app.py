from flask import Flask, jsonify, request, send_from_directory
from flask_cors import CORS
import os
import json
import requests

app = Flask(__name__)
CORS(app)

DATA_FILE = os.path.join(os.path.dirname(__file__), 'music_data.json')

# Memorijsko stanje (opciono se čuva u fajlu za plej liste i lajkove)
state = {
    "likes": set(),              # skup trackId vrednosti koje su lajkovane
    "dislikes": set(),           # skup trackId vrednosti koje su dislajkovane
    "playlists": [               # struktura: {id, name, trackIds: []}
    ]
}


def load_state() -> None:
    if not os.path.exists(DATA_FILE):
        return
    try:
        with open(DATA_FILE, 'r', encoding='utf-8') as f:
            data = json.load(f)
            state["likes"] = set(data.get("likes", []))
            state["dislikes"] = set(data.get("dislikes", []))
            state["playlists"] = data.get("playlists", [])
    except Exception:
        # Fajl koji se ne može očitati; nastavljamo sa praznim stanjem
        pass


def save_state() -> None:
    try:
        to_save = {
            "likes": list(state["likes"]),
            "dislikes": list(state["dislikes"]),
            "playlists": state["playlists"],
        }
        with open(DATA_FILE, 'w', encoding='utf-8') as f:
            json.dump(to_save, f, ensure_ascii=False, indent=2)
    except Exception:
        # Najbolji mogući pokušaj čuvanja (ignoriši grešku)
        pass


load_state()


# -------- Pomoćne funkcije za spoljašnju pretragu (iTunes Search API, bez ključa) --------

def itunes_search(term: str, entity: str, limit: int = 25):
    params = {
        "term": term,
        "entity": entity,  # 'song' or 'album'
        "limit": max(1, min(limit, 50)),
    }
    try:
        resp = requests.get("https://itunes.apple.com/search", params=params, timeout=10)
        resp.raise_for_status()
        data = resp.json()
        return data.get("results", [])
    except Exception:
        return []


# Taking details of tracks by list of trackId values (for playlist display)
def itunes_lookup(track_ids):
    if not track_ids:
        return []
    try:
        params = {"id": ",".join(str(i) for i in track_ids)}
        resp = requests.get("https://itunes.apple.com/lookup", params=params, timeout=10)
        resp.raise_for_status()
        data = resp.json()
        results = data.get("results", [])
        normalized = [
            {
                "trackId": r.get("trackId"),
                "trackName": r.get("trackName"),
                "artistName": r.get("artistName"),
                "collectionName": r.get("collectionName"),
                "artworkUrl100": r.get("artworkUrl100"),
                "previewUrl": r.get("previewUrl"),
            }
            for r in results if r.get("wrapperType") == "track" and r.get("trackId")
        ]
        # Preserve requested order
        order = {tid: idx for idx, tid in enumerate(track_ids)}
        normalized.sort(key=lambda x: order.get(x.get("trackId"), 1e9))
        return normalized
    except Exception:
        return []


# ------------------------------- Rute (API) ---------------------------------

@app.route('/api/music/health', methods=['GET'])
def health():
    return jsonify({"status": "ok"})


@app.route('/api/music/songs', methods=['GET'])
def songs():
    query = request.args.get('q', '').strip()
    limit = int(request.args.get('limit', '20') or 20)
    if not query:
        return jsonify([])
    results = itunes_search(query, entity='song', limit=limit)
    # Normalize minimal fields used by UI
    normalized = [
        {
            "trackId": r.get("trackId"),
            "trackName": r.get("trackName"),
            "artistName": r.get("artistName"),
            "collectionName": r.get("collectionName"),
            "artworkUrl100": r.get("artworkUrl100"),
            "previewUrl": r.get("previewUrl"),
        }
        for r in results if r.get("trackId")
    ]
    return jsonify(normalized)


@app.route('/api/music/albums', methods=['GET'])
def albums():
    query = request.args.get('q', '').strip()
    limit = int(request.args.get('limit', '20') or 20)
    if not query:
        return jsonify([])
    results = itunes_search(query, entity='album', limit=limit)
    normalized = [
        {
            "collectionId": r.get("collectionId"),
            "collectionName": r.get("collectionName"),
            "artistName": r.get("artistName"),
            "artworkUrl100": r.get("artworkUrl100"),
        }
        for r in results if r.get("collectionId")
    ]
    return jsonify(normalized)


@app.route('/api/music/search', methods=['GET'])
def search():
    query = request.args.get('q', '').strip()
    limit = int(request.args.get('limit', '12') or 12)
    if not query:
        return jsonify({"songs": [], "albums": []})
    return jsonify({
        "songs": songs().json,
        "albums": albums().json,
    })


# ------------------------------ Lajkovi -------------------------------------

@app.route('/api/music/likes', methods=['GET'])
def get_likes():
    return jsonify(sorted(list(state["likes"])))


@app.route('/api/music/like/<int:track_id>', methods=['POST'])
def like_track(track_id: int):
    state["dislikes"].discard(track_id)
    state["likes"].add(track_id)
    save_state()
    return jsonify({"liked": True, "trackId": track_id})


@app.route('/api/music/dislike/<int:track_id>', methods=['POST'])
def dislike_track(track_id: int):
    state["likes"].discard(track_id)
    state["dislikes"].add(track_id)
    save_state()
    return jsonify({"disliked": True, "trackId": track_id})


# ---------------------------- Plej liste ------------------------------------

def next_playlist_id() -> int:
    return (max((p["id"] for p in state["playlists"]), default=0) + 1)


@app.route('/api/music/playlists', methods=['GET'])
def list_playlists():
    return jsonify(state["playlists"])  # [{id, name, trackIds: []}]


@app.route('/api/music/playlists', methods=['POST'])
def create_playlist():
    data = request.get_json(force=True) or {}
    name = (data.get("name") or "New Playlist").strip()
    playlist = {"id": next_playlist_id(), "name": name, "trackIds": []}
    state["playlists"].append(playlist)
    save_state()
    return jsonify(playlist), 201


@app.route('/api/music/playlists/<int:playlist_id>', methods=['PUT'])
def rename_playlist(playlist_id: int):
    data = request.get_json(force=True) or {}
    name = (data.get("name") or "").strip()
    for p in state["playlists"]:
        if p["id"] == playlist_id:
            if name:
                p["name"] = name
                save_state()
            return jsonify(p)
    return jsonify({"error": "Playlist not found"}), 404


@app.route('/api/music/playlists/<int:playlist_id>', methods=['DELETE'])
def delete_playlist(playlist_id: int):
    before = len(state["playlists"])
    state["playlists"] = [p for p in state["playlists"] if p["id"] != playlist_id]
    if len(state["playlists"]) == before:
        return jsonify({"error": "Playlist not found"}), 404
    save_state()
    return jsonify({"deleted": True, "id": playlist_id})


@app.route('/api/music/playlists/<int:playlist_id>/add', methods=['POST'])
def playlist_add_track(playlist_id: int):
    data = request.get_json(force=True) or {}
    track_id = data.get("trackId")
    if not isinstance(track_id, int):
        return jsonify({"error": "trackId (int) required"}), 400
    for p in state["playlists"]:
        if p["id"] == playlist_id:
            if track_id not in p["trackIds"]:
                p["trackIds"].append(track_id)
                save_state()
            return jsonify(p)
    return jsonify({"error": "Playlist not found"}), 404


@app.route('/api/music/playlists/<int:playlist_id>/remove/<int:track_id>', methods=['DELETE'])
def playlist_remove_track(playlist_id: int, track_id: int):
    for p in state["playlists"]:
        if p["id"] == playlist_id:
            p["trackIds"] = [t for t in p["trackIds"] if t != track_id]
            save_state()
            return jsonify(p)
    return jsonify({"error": "Playlist not found"}), 404


# -------------------------- Pesme po ID listi --------------------------------

@app.route('/api/music/tracks', methods=['GET'])
def tracks_by_ids():
    ids_param = request.args.get('ids', '').strip()
    if not ids_param:
        return jsonify([])
    try:
        track_ids = [int(x) for x in ids_param.split(',') if x.strip().isdigit()]
    except Exception:
        track_ids = []
    results = itunes_lookup(track_ids)
    return jsonify(results)


# ---------------------------- Statički UI -----------------------------------

@app.route('/music')
def music_index():
    return send_from_directory(os.path.join(app.root_path, 'static/music'), 'index.html')


@app.route('/static/music/<path:filename>')
def music_static(filename):
    return send_from_directory(os.path.join(app.root_path, 'static/music'), filename)


if __name__ == '__main__':
    app.run(debug=True, host="0.0.0.0", port=5001)


