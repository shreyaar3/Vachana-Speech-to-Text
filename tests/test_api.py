def test_health(client):
    status, body = client.get("/api/health")
    assert status == 200 and body == {"status": "ok", "engine": "mock"}


def test_create_and_get(client):
    status, row = client.post("/api/transcriptions", {"text": "  नमस्ते, how are you?  ", "title": "Greeting"})
    assert status == 201
    assert row["text"] == "नमस्ते, how are you?"  # trimmed, Devanagari preserved
    assert row["title"] == "Greeting" and row["engine"] == "manual"

    status, fetched = client.get(f"/api/transcriptions/{row['id']}")
    assert status == 200 and fetched == row


def test_create_validation(client):
    assert client.post("/api/transcriptions", {})[0] == 400
    assert client.post("/api/transcriptions", {"text": "   "})[0] == 400
    assert client.post("/api/transcriptions", {"text": "x", "title": "t" * 201})[0] == 400
    assert client.post("/api/transcriptions", raw=b"not json")[0] == 400
    assert client.post("/api/transcriptions", raw=b"[1,2]")[0] == 400


def test_list_search_and_pagination(client):
    for i in range(5):
        client.post("/api/transcriptions", {"text": f"note number {i}", "title": f"T{i}"})
    client.post("/api/transcriptions", {"text": "something 100% different_"})

    status, page = client.get("/api/transcriptions?limit=2&offset=0")
    assert status == 200 and page["total"] == 6 and len(page["items"]) == 2
    assert page["items"][0]["text"].startswith("something")  # newest first

    _, found = client.get("/api/transcriptions?q=NUMBER")
    assert found["total"] == 5  # case-insensitive

    _, literal = client.get("/api/transcriptions?q=100%25")  # '%' must not act as a wildcard
    assert literal["total"] == 1
    _, underscore = client.get("/api/transcriptions?q=_")
    assert underscore["total"] == 1

    assert client.get("/api/transcriptions?limit=abc")[0] == 400
    _, clamped = client.get("/api/transcriptions?limit=9999")
    assert clamped["limit"] == 100


def test_update(client):
    _, row = client.post("/api/transcriptions", {"text": "old", "title": "A"})
    status, updated = client.put(f"/api/transcriptions/{row['id']}", {"text": "new text", "language": "hi"})
    assert status == 200
    assert updated["text"] == "new text" and updated["language"] == "hi" and updated["title"] == "A"
    assert client.put(f"/api/transcriptions/{row['id']}", {})[0] == 400
    assert client.put(f"/api/transcriptions/{row['id']}", {"text": ""})[0] == 400
    assert client.put("/api/transcriptions/9999", {"text": "x"})[0] == 404


def test_update_ignores_unknown_fields(client):
    _, row = client.post("/api/transcriptions", {"text": "keep"})
    status, updated = client.put(f"/api/transcriptions/{row['id']}", {"title": "ok", "id": 999, "engine": "evil"})
    assert status == 200 and updated["id"] == row["id"] and updated["engine"] == "manual"


def test_delete(client):
    _, row = client.post("/api/transcriptions", {"text": "bye"})
    assert client.delete(f"/api/transcriptions/{row['id']}") == (200, {"deleted": True})
    assert client.get(f"/api/transcriptions/{row['id']}")[0] == 404
    assert client.delete(f"/api/transcriptions/{row['id']}")[0] == 404


def test_stats(client):
    assert client.get("/api/stats") == (200, {"total": 0, "total_seconds": 0.0, "languages": {}})
    client.post("/api/transcriptions", {"text": "ನಮಸ್ಕಾರ", "language": "kn"})
    client.post("/api/transcriptions", {"text": "hello", "language": "en"})
    client.post("/api/transcriptions", {"text": "ಹೇಗಿದ್ದೀರಾ", "language": "kn"})
    _, body = client.get("/api/stats")
    assert body["total"] == 3 and body["languages"] == {"kn": 2, "en": 1}


def test_kannada_text_roundtrip_and_search(client):
    _, row = client.post("/api/transcriptions", {"text": "ನಮಸ್ಕಾರ, how are you?", "language": "kn"})
    from urllib.parse import quote

    _, found = client.get("/api/transcriptions?q=" + quote("ನಮಸ್ಕಾರ"))  # browsers percent-encode queries
    assert found["total"] == 1 and found["items"][0]["id"] == row["id"]


def test_index_served(client):
    status, body = client.get("/")
    assert status == 200 and b"Vachana" in body and b"Kannada" in body
