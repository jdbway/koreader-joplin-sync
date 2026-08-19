"""Thin wrapper over the Joplin Web Clipper / Data API (same surface headless
Joplin exposes, so this is meant to be reusable once the pipeline moves to
docker-pve3 -- only BASE_URL/token should need to change).
"""
import json
from pathlib import Path
from urllib import request, parse, error

SETTINGS_PATH = Path.home() / ".config" / "joplin-desktop" / "settings.json"
BASE_URL = "http://127.0.0.1:41184"


def _load_token():
    settings = json.loads(SETTINGS_PATH.read_text())
    return settings["api.token"]


class JoplinClient:
    def __init__(self, base_url=BASE_URL, token=None):
        self.base_url = base_url
        self.token = token or _load_token()

    def _request(self, method, path, params=None, body=None):
        query = dict(params or {})
        query["token"] = self.token
        url = f"{self.base_url}{path}?{parse.urlencode(query)}"
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = request.Request(url, data=data, method=method,
                               headers={"Content-Type": "application/json"})
        try:
            with request.urlopen(req, timeout=15) as resp:
                raw = resp.read()
                return json.loads(raw) if raw else None
        except error.HTTPError as e:
            raise RuntimeError(f"{method} {path} -> {e.code}: {e.read().decode()}") from e

    def list_folders(self):
        items, page = [], 1
        while True:
            resp = self._request("GET", "/folders", {"page": page, "limit": 100})
            items.extend(resp["items"])
            if not resp.get("has_more"):
                return items
            page += 1

    def create_folder(self, title, parent_id=""):
        return self._request("POST", "/folders", body={"title": title, "parent_id": parent_id})

    def find_folder(self, title, parent_id=""):
        for f in self.list_folders():
            if f["title"] == title and f.get("parent_id", "") == parent_id:
                return f
        return None

    def get_or_create_folder(self, title, parent_id=""):
        existing = self.find_folder(title, parent_id)
        if existing:
            return existing["id"]
        return self.create_folder(title, parent_id)["id"]

    def create_note(self, title, body, parent_id, source_url=None):
        payload = {"title": title, "body": body, "parent_id": parent_id}
        if source_url:
            payload["source_url"] = source_url
        return self._request("POST", "/notes", body=payload)["id"]

    def update_note(self, note_id, title, body):
        self._request("PUT", f"/notes/{note_id}", body={"title": title, "body": body})

    def find_note_by_source_url(self, stable_id, parent_id):
        """
        We stash our stable_id in each note's source_url field (Joplin's
        free-text provenance field, normally used for web-clipped URLs) so
        re-runs can find and update the same note instead of duplicating it
        -- this is our version of cwasync's watermark idea, just keyed off
        a note field instead of a separate state file.
        """
        page = 1
        while True:
            resp = self._request("GET", "/notes", {
                "fields": "id,title,parent_id,source_url",
                "limit": 100,
                "page": page,
            })
            for n in resp["items"]:
                if n.get("source_url") == stable_id and n["parent_id"] == parent_id:
                    return n["id"]
            if not resp.get("has_more"):
                return None
            page += 1

    def upsert_note(self, stable_id, title, body, parent_id):
        existing_id = self.find_note_by_source_url(stable_id, parent_id)
        if existing_id:
            self.update_note(existing_id, title, body)
            return existing_id, "updated"
        return self.create_note(title, body, parent_id, source_url=stable_id), "created"
