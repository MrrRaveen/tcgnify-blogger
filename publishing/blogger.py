import time
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from config import BLOG_ID, CLIENT_ID, CLIENT_SECRET, REFRESH_TOKEN

def get_service():
    creds = Credentials(
        token=None,
        refresh_token=REFRESH_TOKEN,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=CLIENT_ID,
        client_secret=CLIENT_SECRET,
        scopes=["https://www.googleapis.com/auth/blogger"],
    )
    return build("blogger", "v3", credentials=creds)

def list_recent_posts(service, max_results=20):
    resp = service.posts().list(blogId=BLOG_ID, maxResults=max_results, fetchBodies=False).execute()
    return resp.get("items", [])

def find_duplicate(service, title, labels):
    for post in list_recent_posts(service, max_results=50):
        if post.get("title", "").strip().lower() == title.strip().lower():
            return post
    return None

def publish(service, article, is_draft=False):
    duplicate = find_duplicate(service, article.title, article.labels)
    if duplicate:
        return {"status": "skipped", "reason": "duplicate_title", "existing": duplicate.get("url")}
    body = {
        "kind": "blogger#post",
        "blog": {"id": BLOG_ID},
        "title": article.title,
        "content": article.html,
        "labels": article.labels,
    }
    for attempt in range(3):
        try:
            created = service.posts().insert(blogId=BLOG_ID, body=body, isDraft=is_draft).execute()
            return {"status": "published" if not is_draft else "draft", "url": created.get("url")}
        except Exception as exc:
            if attempt == 2:
                raise
            time.sleep(2 ** attempt)
