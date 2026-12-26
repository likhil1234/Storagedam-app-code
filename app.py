import base64
import hashlib
import mimetypes
import os
import re
from datetime import datetime
from urllib.parse import quote

import requests
from dotenv import load_dotenv
from flask import Flask, Response, jsonify, render_template, request
from werkzeug.utils import secure_filename

load_dotenv()

app = Flask(__name__)

GITHUB_TOKEN = os.getenv("GITHUB_TOKEN", "").strip()
GITHUB_REPO = os.getenv("GITHUB_REPO", "").strip()
GITHUB_BRANCH = os.getenv("GITHUB_BRANCH", "main").strip()
MAX_FILE_SIZE_BYTES = 25 * 1024 * 1024  # 25 MB limit
ALLOWED_EXTENSIONS = {
    "png", "jpg", "jpeg", "gif", "webp",
    "mp4", "webm", "mov",
    "txt", "md", "json", "csv",
    "pdf", "doc", "docx", "ppt", "pptx", "xls", "xlsx",
    "zip"
}

GITHUB_API_BASE = f"https://api.github.com/repos/{GITHUB_REPO}/contents"


def get_headers(raw: bool = False) -> dict:
    headers = {
        "Authorization": f"Bearer {GITHUB_TOKEN}",
        "Accept": "application/vnd.github.raw" if raw else "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    return headers


def derive_vault_id(passphrase: str) -> str:
    """One-way SHA-256 hash so raw passphrases are never stored as folder names."""
    return hashlib.sha256(passphrase.encode("utf-8")).hexdigest()


def safe_note_filename(title: str) -> str:
    title = (title or "").strip()
    if not title:
        return f"note_{datetime.now().strftime('%Y-%m-%d_%H-%M-%S')}.txt"
    clean = re.sub(r"[^a-zA-Z0-9._-]+", "_", title).strip("._")
    if not clean:
        clean = f"note_{datetime.now().strftime('%Y-%m-%d_%H-%M-%S')}"
    if not clean.lower().endswith(".txt"):
        clean += ".txt"
    return clean


def github_list_folder(folder_path: str) -> list:
    url = f"{GITHUB_API_BASE}/{quote(folder_path)}"
    resp = requests.get(url, headers=get_headers(), params={"ref": GITHUB_BRANCH}, timeout=15)
    if resp.status_code == 404:
        return []
    resp.raise_for_status()
    data = resp.json()
    return data if isinstance(data, list) else []


def github_get_raw(file_path: str):
    url = f"{GITHUB_API_BASE}/{quote(file_path)}"
    return requests.get(url, headers=get_headers(raw=True), params={"ref": GITHUB_BRANCH}, timeout=30)


def check_config():
    if not GITHUB_TOKEN or not GITHUB_REPO:
        return jsonify({"error": "Server missing GITHUB_TOKEN or GITHUB_REPO in .env"}), 500
    return None


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/list", methods=["POST"])
def list_vault():
    cfg_err = check_config()
    if cfg_err:
        return cfg_err

    body = request.get_json(silent=True) or {}
    passphrase = (body.get("passphrase") or "").strip()
    if not passphrase:
        return jsonify({"error": "Passphrase is required."}), 400

    vault_id = derive_vault_id(passphrase)
    notes_folder = f"vaults/{vault_id}/notes"
    media_folder = f"vaults/{vault_id}/media"

    try:
        raw_notes = github_list_folder(notes_folder)
        raw_media = github_list_folder(media_folder)

        notes = []
        for item in raw_notes:
            if item.get("type") != "file":
                continue
            content = ""
            raw_resp = github_get_raw(item["path"])
            if raw_resp.status_code == 200:
                content = raw_resp.text
            notes.append({
                "name": item["name"],
                "path": item["path"],
                "sha": item["sha"],
                "size": item.get("size", 0),
                "content": content,
            })

        media = []
        for item in raw_media:
            if item.get("type") != "file":
                continue
            ext = item["name"].rsplit(".", 1)[-1].lower() if "." in item["name"] else ""
            if ext in {"png", "jpg", "jpeg", "gif", "webp"}:
                file_type = "image"
            elif ext in {"mp4", "webm", "mov"}:
                file_type = "video"
            else:
                file_type = "file"
            media.append({
                "name": item["name"],
                "path": item["path"],
                "sha": item["sha"],
                "size": item.get("size", 0),
                "type": file_type,
            })

        return jsonify({"notes": notes, "media": media})
    except requests.HTTPError as e:
        return jsonify({"error": f"GitHub API error: {e.response.status_code}"}), 502
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/notes/save", methods=["POST"])
def save_note():
    cfg_err = check_config()
    if cfg_err:
        return cfg_err

    body = request.get_json(silent=True) or {}
    passphrase = (body.get("passphrase") or "").strip()
    title = body.get("title") or ""
    content = body.get("content") or ""
    sha = body.get("sha")  # Present when updating an existing note

    if not passphrase:
        return jsonify({"error": "Passphrase is required."}), 400
    if not content.strip():
        return jsonify({"error": "Note text cannot be empty."}), 400

    vault_id = derive_vault_id(passphrase)
    filename = safe_note_filename(title)
    file_path = f"vaults/{vault_id}/notes/{filename}"

    encoded = base64.b64encode(content.encode("utf-8")).decode("ascii")
    payload = {
        "message": f"{'Update' if sha else 'Add'} note {filename}",
        "content": encoded,
        "branch": GITHUB_BRANCH,
    }
    if sha:
        payload["sha"] = sha
    else:
        check_resp = requests.get(
            f"{GITHUB_API_BASE}/{quote(file_path)}",
            headers=get_headers(),
            params={"ref": GITHUB_BRANCH},
            timeout=10,
        )
        if check_resp.status_code == 200:
            payload["sha"] = check_resp.json().get("sha")

    url = f"{GITHUB_API_BASE}/{quote(file_path)}"
    resp = requests.put(url, headers=get_headers(), json=payload, timeout=20)
    if resp.status_code not in (200, 201):
        return jsonify({"error": f"Failed to save note ({resp.status_code})."}), 502

    return jsonify({"ok": True, "name": filename, "path": file_path})


@app.route("/api/upload", methods=["POST"])
def upload_file():
    cfg_err = check_config()
    if cfg_err:
        return cfg_err

    passphrase = (request.form.get("passphrase") or "").strip()
    uploaded = request.files.get("file")

    if not passphrase:
        return jsonify({"error": "Passphrase is required."}), 400
    if not uploaded or not uploaded.filename:
        return jsonify({"error": "No file selected."}), 400

    orig_name = secure_filename(uploaded.filename)
    ext = orig_name.rsplit(".", 1)[-1].lower() if "." in orig_name else ""
    if ext not in ALLOWED_EXTENSIONS:
        return jsonify({"error": f"File type .{ext} is not allowed."}), 400

    data = uploaded.read()
    if len(data) > MAX_FILE_SIZE_BYTES:
        return jsonify({"error": "File exceeds the 25 MB limit."}), 400

    vault_id = derive_vault_id(passphrase)
    file_path = f"vaults/{vault_id}/media/{orig_name}"

    check_resp = requests.get(
        f"{GITHUB_API_BASE}/{quote(file_path)}",
        headers=get_headers(),
        params={"ref": GITHUB_BRANCH},
        timeout=10,
    )
    if check_resp.status_code == 200:
        base, dot_ext = os.path.splitext(orig_name)
        orig_name = f"{base}_{datetime.now().strftime('%H%M%S')}{dot_ext}"
        file_path = f"vaults/{vault_id}/media/{orig_name}"

    encoded = base64.b64encode(data).decode("ascii")
    payload = {
        "message": f"Upload media {orig_name}",
        "content": encoded,
        "branch": GITHUB_BRANCH,
    }
    url = f"{GITHUB_API_BASE}/{quote(file_path)}"
    resp = requests.put(url, headers=get_headers(), json=payload, timeout=60)
    if resp.status_code not in (200, 201):
        return jsonify({"error": f"GitHub {resp.status_code}: {resp.text}"}), 502
    
    return jsonify({"ok": True, "name": orig_name, "path": file_path})


@app.route("/api/download", methods=["GET"])
def download_file():
    cfg_err = check_config()
    if cfg_err:
        return cfg_err

    passphrase = (request.headers.get("X-Vault-Passphrase") or request.args.get("passphrase") or "").strip()
    category = request.args.get("category", "media")
    filename = secure_filename(request.args.get("filename", ""))
    preview = request.args.get("preview", "false").lower() == "true"

    if not passphrase or not filename or category not in {"notes", "media"}:
        return jsonify({"error": "Invalid download request."}), 400

    vault_id = derive_vault_id(passphrase)
    file_path = f"vaults/{vault_id}/{category}/{filename}"

    resp = github_get_raw(file_path)
    if resp.status_code != 200:
        return jsonify({"error": "File not found."}), 404

    mime_type, _ = mimetypes.guess_type(filename)
    mime_type = mime_type or "application/octet-stream"
    disposition = "inline" if preview else "attachment"

    return Response(
        resp.content,
        mimetype=mime_type,
        headers={"Content-Disposition": f'{disposition}; filename="{filename}"'},
    )


@app.route("/api/delete", methods=["DELETE"])
def delete_file():
    cfg_err = check_config()
    if cfg_err:
        return cfg_err

    body = request.get_json(silent=True) or {}
    passphrase = (body.get("passphrase") or "").strip()
    file_path = (body.get("path") or "").strip()
    sha = (body.get("sha") or "").strip()

    if not passphrase or not file_path or not sha:
        return jsonify({"error": "Missing passphrase, path, or sha."}), 400

    vault_id = derive_vault_id(passphrase)
    if not file_path.startswith(f"vaults/{vault_id}/"):
        return jsonify({"error": "Unauthorized path."}), 403

    payload = {
        "message": f"Delete {os.path.basename(file_path)}",
        "sha": sha,
        "branch": GITHUB_BRANCH,
    }
    url = f"{GITHUB_API_BASE}/{quote(file_path)}"
    resp = requests.delete(url, headers=get_headers(), json=payload, timeout=20)
    if resp.status_code != 200:
        return jsonify({"error": f"Delete failed ({resp.status_code})."}), 502

    return jsonify({"ok": True})


if __name__ == "__main__":
    app.run(debug=True, port=5000)
