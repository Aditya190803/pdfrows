import pytest

from pdfrows.web import create_app

H = {"X-Requested-With": "pdfrows"}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("PDFROWS_HOME", str(tmp_path))
    app = create_app({"TESTING": True, "DATABASE": str(tmp_path / "t.sqlite")})
    return app.test_client()


def reg(c, name):
    return c.post("/api/register", json={"username": name, "password": "password123"}, headers=H)


def upload(c, path):
    with open(path, "rb") as f:
        return c.post("/api/extract", data={"file": (f, path.name)}, headers=H, content_type="multipart/form-data")


def test_first_user_admin_and_approval(client, tmp_path):
    assert reg(client, "alice").json["user"] == {"id": 1, "username": "alice", "is_admin": True, "status": "approved"}
    bob = create_app({"TESTING": True, "DATABASE": str(tmp_path / "t.sqlite")}).test_client()
    assert reg(bob, "bob").json["user"]["status"] == "pending"
    assert bob.get("/api/templates").status_code == 403
    assert bob.get("/api/admin/users").status_code == 403
    assert client.post("/api/admin/users/2", json={"action": "approve"}, headers=H).json == {"ok": True}
    assert bob.get("/api/templates").status_code == 200


def test_csrf_header_required(client):
    assert client.post("/api/register", json={"username": "x" * 5, "password": "password123"}).status_code == 403


def test_extract_map_save_auto_and_privacy(client, samples, tmp_path):
    reg(client, "alice")
    d = samples["dir"]
    r = upload(client, d / "bank_statement.pdf").json
    assert r["template"] is None and len(r["table"]["rows"]) == 45
    fields = ["Balance", "Date", "Description"]
    assign = ["Date", "Description", None, None, "Balance"]
    out = client.post("/api/apply", json={"fields": fields, "assign": assign, "rows": r["table"]["rows"]},
                      headers=H).json
    assert out["rows"][0] == [samples["stmt_rows"][0][4], samples["stmt_rows"][0][0], samples["stmt_rows"][0][1]]

    s = client.post("/api/templates", json={"name": "Bank", "fields": fields, "assign": assign,
                                            "signature": r["table"]["signature"]}, headers=H)
    assert s.status_code == 201

    r2 = upload(client, d / "bank_statement_2.pdf").json
    assert r2["template"]["name"] == "Bank"
    assert r2["output"]["fields"] == fields and len(r2["output"]["rows"]) == 30

    csv = client.post("/api/csv", json={**r2["output"], "filename": "x.pdf"}, headers=H)
    assert csv.mimetype == "text/csv" and csv.data.decode("utf-8-sig").startswith("Balance,Date,Description\r\n")

    # another user cannot see or use alice's template
    other = create_app({"TESTING": True, "DATABASE": str(tmp_path / "t.sqlite")}).test_client()
    reg(other, "carol")
    client.post("/api/admin/users/2", json={"action": "approve"}, headers=H)
    assert other.get("/api/templates").json["templates"] == []
    assert upload(other, d / "bank_statement_2.pdf").json["template"] is None


def test_scanned_rejected(client, samples):
    reg(client, "alice")
    r = upload(client, samples["dir"] / "scanned.pdf")
    assert r.status_code == 422 and r.json["code"] == "no_text"


def test_pdf_not_stored(client, samples, tmp_path):
    reg(client, "alice")
    upload(client, samples["dir"] / "invoice.pdf")
    assert not [p for p in tmp_path.rglob("*.pdf")]
