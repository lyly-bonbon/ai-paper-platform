import pytest
from unittest.mock import patch
from app.models import Paper, History


def make_paper(db_session, paper_id="2501.00001", title="Test Paper"):
    paper = Paper(
        id=paper_id,
        title=title,
        authors="Author One|Author Two",
        abstract="This is a test abstract.",
        pdf_link="https://huggingface.co/papers/2501.00001",
        publish_time="Published 2025-01-01",
        year=2025,
        month=1,
        like_num=10,
        author_num="2",
        github_num="5",
        comment_num=3,
        img_link="https://example.com/img.png",
    )
    db_session.add(paper)
    db_session.commit()
    return paper


class TestQueryPapers:
    def test_query_requires_auth(self, client):
        resp = client.post("/api/query", json={})
        assert resp.status_code == 401

    def test_query_default_fields(self, client, auth_headers, db_session):
        make_paper(db_session, "2501.00010", "Query Test Paper")
        resp = client.post("/api/query", json={"fields": ["id", "title"], "limit": 10}, headers=auth_headers)
        assert resp.status_code == 200
        data = resp.json()
        assert isinstance(data, list)
        if data:
            assert "id" in data[0]
            assert "title" in data[0]

    def test_query_with_where_clause(self, client, auth_headers, db_session):
        make_paper(db_session, "2501.00011", "Where Clause Paper")
        resp = client.post(
            "/api/query",
            json={"fields": ["id", "title"], "where": {"id": "2501.00011"}, "limit": 5},
            headers=auth_headers,
        )
        assert resp.status_code == 200
        data = resp.json()
        assert len(data) == 1
        assert data[0]["id"] == "2501.00011"

    def test_query_limit_capped_at_100(self, client, auth_headers):
        resp = client.post("/api/query", json={"fields": ["id"], "limit": 999}, headers=auth_headers)
        assert resp.status_code == 200
        assert len(resp.json()) <= 100


class TestHistory:
    def test_history_requires_auth(self, client):
        resp = client.get("/api/history")
        assert resp.status_code == 401

    def test_history_empty_for_new_user(self, client, auth_headers):
        resp = client.get("/api/history", headers=auth_headers)
        assert resp.status_code == 200
        assert isinstance(resp.json(), list)

    def test_history_returns_entries(self, client, auth_headers, db_session, registered_user):
        from app.models import User
        user = db_session.query(User).filter(User.username == registered_user["username"]).first()
        history = History(
            user_id=user.id,
            arxiv_id="2501.99999",
            title="History Paper",
            like_num=5,
            github_num="3",
            img_link="https://example.com/img.png",
        )
        db_session.add(history)
        db_session.commit()

        resp = client.get("/api/history", headers=auth_headers)
        assert resp.status_code == 200
        data = resp.json()
        assert any(h["arxiv_id"] == "2501.99999" for h in data)


class TestCollectMonthly:
    def test_collect_monthly_requires_auth(self, client):
        resp = client.post("/api/collect/monthly", json={"year": 2025, "month": 1})
        assert resp.status_code == 401

    @patch("app.routes.monthly_spider")
    def test_collect_monthly_success(self, mock_spider, client, auth_headers):
        mock_spider.return_value = {"info": "Success", "result": []}
        resp = client.post(
            "/api/collect/monthly",
            json={"year": 2025, "month": 1},
            headers=auth_headers,
        )
        assert resp.status_code == 200
        assert resp.json()["info"] == "Success"


class TestCollectDaily:
    def test_collect_daily_requires_auth(self, client):
        resp = client.post("/api/collect/daily", json={"year": 2025, "month": 1, "day": 15})
        assert resp.status_code == 401

    @patch("app.routes.daily_spider")
    def test_collect_daily_success(self, mock_spider, client, auth_headers):
        mock_spider.return_value = {"info": "Success", "result": []}
        resp = client.post(
            "/api/collect/daily",
            json={"year": 2025, "month": 1, "day": 15},
            headers=auth_headers,
        )
        assert resp.status_code == 200
        assert resp.json()["info"] == "Success"


class TestAssistRead:
    def test_assist_read_requires_auth(self, client):
        resp = client.post("/api/assist/read", json={"arxiv_id": "2501.00001"})
        assert resp.status_code == 401

    @patch("app.routes.download_arxiv_pdf")
    def test_assist_read_download_error(self, mock_download, client, auth_headers):
        mock_download.return_value = {"error": "arXiv ID not found"}
        resp = client.post("/api/assist/read", json={"arxiv_id": "invalid-id"}, headers=auth_headers)
        assert resp.status_code == 400
        assert "error" in resp.json()
        assert "not found" in resp.json()["error"]

    @patch("app.routes.content_analysis")
    @patch("app.routes.extract_text_from_pdf")
    @patch("app.routes.download_arxiv_pdf")
    def test_assist_read_success(self, mock_download, mock_extract, mock_analysis, client, auth_headers):
        mock_download.return_value = {
            "pdf_path": "/tmp/fake.pdf",
            "pdf_url": "https://arxiv.org/pdf/2501.00001",
            "arxiv_id": "2501.00001",
            "title": "Fake Paper",
            "authors": [],
            "published": "2025-01-01",
        }
        mock_extract.return_value = "Some extracted text from the paper."
        mock_analysis.return_value = {"abstract_summary": "Summary here"}

        resp = client.post("/api/assist/read", json={"arxiv_id": "2501.00001"}, headers=auth_headers)
        assert resp.status_code == 200
        data = resp.json()
        assert "pdf_url" in data
        assert "analysis" in data
        assert data["analysis"]["abstract_summary"] == "Summary here"


class TestRecommend:
    def test_recommend_requires_auth(self, client):
        resp = client.post("/api/recommend", json={"keywords": "machine learning"})
        assert resp.status_code == 401

    @patch("app.routes.keyword_suggest")
    def test_recommend_success(self, mock_suggest, client, auth_headers):
        mock_suggest.return_value = [{"arxiv_id": "2501.00001", "title": "Test", "suggest_score": 8}]
        resp = client.post("/api/recommend", json={"keywords": "deep learning"}, headers=auth_headers)
        assert resp.status_code == 200
        data = resp.json()
        assert isinstance(data, list)
        assert data[0]["suggest_score"] == 8


class TestHealth:
    def test_health_check(self, client):
        resp = client.get("/health")
        assert resp.status_code == 200
        assert resp.json()["status"] == "ok"
