import time
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from config import SCRYFALL_HEADERS

def build_session() -> requests.Session:
    session = requests.Session()
    retries = Retry(
        total=3,
        backoff_factor=1.0,
        status_forcelist=[429, 500, 502, 503, 504],
        allowed_methods=["GET", "PUT", "POST", "DELETE"],
    )
    session.mount("https://", HTTPAdapter(max_retries=retries))
    return session

SCRYFALL_SESSION = build_session()

def scryfall_get(url, params=None, timeout=30):
    time.sleep(0.1)  # Scryfall politeness
    resp = SCRYFALL_SESSION.get(url, params=params, headers=SCRYFALL_HEADERS, timeout=timeout)
    resp.raise_for_status()
    return resp
