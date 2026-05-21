import os
import json
from datetime import datetime
from zhipuai import ZhipuAI
from sqlalchemy.orm import Session
from sqlalchemy.exc import SQLAlchemyError
from .models import Paper

ZHIPUAI_API_KEY = os.getenv("ZHIPUAI_API_KEY", "").strip()
# No key → client stays None so AI endpoints degrade gracefully instead of crashing at import.
client = ZhipuAI(api_key=ZHIPUAI_API_KEY) if ZHIPUAI_API_KEY else None


def glm_analysis(content: str, system_prompt: str) -> dict:
    if client is None:
        return {}
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": content},
    ]
    try:
        response = client.chat.completions.create(
            model="glm-4-flash",
            messages=messages,
        )
        markdown_content = (
            response.choices[0].message.content
            .replace("```python", "")
            .replace("```", "")
            .strip()
        )
        return {"glm_result": markdown_content}
    except Exception:
        return {}


def keyword_suggest(content: str, db: Session) -> dict:
    prompt = (
        "Roleplay: You are now a professional paper recommendation expert. "
        "You can quickly provide users with suitable papers based on the keywords provided by the user.\n"
        "Task: Analyze and parse based on the keywords provided by the user, conduct a comprehensive "
        "analysis of the paper titles, and provide appropriate suggestions:\n"
        "1. From all these titles, select the 10 most suitable papers and give a suggestion score (0-10 points). "
        "The higher the score, the more suitable the recommendation; the lower the score, the less suitable.\n"
        '2. The output format is standard Python dictionary format, for example: '
        '{"arxiv_id": "2501.13106","title": "sample", "suggest_score": 8}\n'
        "3. Do not output any other useless information, only output the dictionary.\n"
        "4. If the fragment information is insufficient to fill any fields or cannot be determined, output an empty dictionary {}.\n"
        "5. Must output a valid, directly parsable Python dictionary string."
    )

    try:
        rows = (
            db.query(
                Paper.title,
                Paper.id,
                Paper.img_link,
                Paper.like_num,
                Paper.github_num,
                Paper.publish_time,
            )
            .filter(Paper.title.isnot(None), Paper.title != "")
            .order_by(Paper.month.desc(), Paper.title.asc())
            .all()
        )
        titles = []
        index_dict = {}
        for row in rows:
            titles.append(f"arxiv: {row.id}, title: {row.title}")
            index_dict[row.id] = {
                "title": row.title,
                "img_link": row.img_link,
                "like_num": row.like_num,
                "github_num": row.github_num,
                "publish_time": row.publish_time,
            }
    except SQLAlchemyError as e:
        print(f"[DEBUG] SQL query failed: {e}")
        titles = []
        index_dict = {}

    title_content = "\n".join(titles)
    full_content = f"Keywords: {content}\nPaper title list:\n{title_content}"

    for _ in range(5):
        try:
            info = glm_analysis(full_content, prompt)["glm_result"].strip()
            glm_result = json.loads(info)
            for data in glm_result:
                info = index_dict[data["arxiv_id"]]
                data.update(info)
            return glm_result
        except Exception:
            print("Failed, retrying...")
            continue
    return {}


def content_analysis(content: str) -> dict:
    prompt = (
        "Roleplay: You are now a professional paper analysis expert. "
        "You can quickly analyze based on the truncated paper information provided by the user.\n"
        "Task: Analyze and parse the paper fragment provided by the user, and provide a comprehensive "
        "structured summary of the paper:\n"
        "1. Extract the following key fields (if there is no relevant information in the fragment, "
        'leave the field as empty string ""):\n'
        "- Abstract core one-sentence summary (abstract_summary)\n"
        "- Research problem/objective (research_problem)\n"
        "- Core contributions (core_contribution, list 1-5 items)\n"
        "- Proposed method/model name (method_name)\n"
        "- Method innovation points (method_innovation, list 1-5 items)\n"
        "- Datasets (datasets, comma-separated)\n"
        "- Main experimental results (experimental_results, key metric values)\n"
        "- Ablation study conclusions (ablation_study, leave empty if none)\n"
        "- Limitations (limitations, leave empty if not mentioned)\n"
        "- Conclusion and future work (conclusion_and_future_work)\n"
        '2. The output format is standard Python dictionary format, for example:\n{"abstract_summary": "", ...}\n'
        "3. Do not output any other useless information, only output the dictionary.\n"
        "4. If the fragment information is insufficient to fill any fields or cannot be determined, output an empty dictionary {}.\n"
        "5. Must output a valid, directly parsable Python dictionary string "
        '(keys and values use double quotes, list fields represented as strings like "item1; item2").'
    )
    for _ in range(5):
        try:
            glm_result = json.loads(
                glm_analysis(content, prompt)["glm_result"].strip()
            )
            return glm_result
        except Exception:
            continue
    return {}
