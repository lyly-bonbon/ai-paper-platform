import pytest
import json
from unittest.mock import patch, MagicMock
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from app.models import Base, Paper
from app.analysis import glm_analysis, content_analysis, keyword_suggest


@pytest.fixture()
def local_db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    session = Session()
    # Seed a paper
    paper = Paper(
        id="2501.11111",
        title="Transformer-based Vision Model",
        month=1,
        year=2025,
        img_link="http://img",
        like_num=20,
        github_num="100",
        publish_time="2025-01-15",
    )
    session.add(paper)
    session.commit()
    yield session
    session.close()


class TestGlmAnalysis:
    @patch("app.analysis.client")
    def test_glm_analysis_success(self, mock_client):
        mock_choice = MagicMock()
        mock_choice.message.content = "```python\n{'key': 'value'}\n```"
        mock_client.chat.completions.create.return_value.choices = [mock_choice]

        result = glm_analysis("test content", "test prompt")
        assert "glm_result" in result
        assert result["glm_result"] == "{'key': 'value'}"

    @patch("app.analysis.client")
    def test_glm_analysis_exception_returns_empty(self, mock_client):
        mock_client.chat.completions.create.side_effect = Exception("API error")
        result = glm_analysis("content", "prompt")
        assert result == {}


class TestContentAnalysis:
    @patch("app.analysis.glm_analysis")
    def test_content_analysis_success(self, mock_glm):
        expected = {"abstract_summary": "Great paper", "research_problem": "How to learn"}
        mock_glm.return_value = {"glm_result": json.dumps(expected)}

        result = content_analysis("some paper text")
        assert result["abstract_summary"] == "Great paper"

    @patch("app.analysis.glm_analysis")
    def test_content_analysis_retries_on_failure(self, mock_glm):
        mock_glm.return_value = {"glm_result": "not valid json {{{{"}
        result = content_analysis("some paper text")
        assert result == {}

    @patch("app.analysis.glm_analysis")
    def test_content_analysis_strips_whitespace(self, mock_glm):
        expected = {"abstract_summary": "Works"}
        mock_glm.return_value = {"glm_result": f"  {json.dumps(expected)}  "}
        result = content_analysis("text")
        assert result == expected


class TestKeywordSuggest:
    @patch("app.analysis.glm_analysis")
    def test_keyword_suggest_success(self, mock_glm, local_db):
        suggestion = [{"arxiv_id": "2501.11111", "title": "Transformer-based Vision Model", "suggest_score": 9}]
        mock_glm.return_value = {"glm_result": json.dumps(suggestion)}

        result = keyword_suggest("vision transformer", local_db)
        assert isinstance(result, list)
        assert result[0]["arxiv_id"] == "2501.11111"
        assert "title" in result[0]

    @patch("app.analysis.glm_analysis")
    def test_keyword_suggest_returns_empty_on_all_failures(self, mock_glm, local_db):
        mock_glm.return_value = {"glm_result": "bad json {{"}
        result = keyword_suggest("machine learning", local_db)
        assert result == {}

    def test_keyword_suggest_with_empty_db(self, local_db):
        # Clear all papers
        local_db.query(Paper).delete()
        local_db.commit()
        with patch("app.analysis.glm_analysis") as mock_glm:
            mock_glm.return_value = {"glm_result": "[]"}
            result = keyword_suggest("neural networks", local_db)
            # Empty list is a valid JSON parse result
            assert result == [] or result == {}
