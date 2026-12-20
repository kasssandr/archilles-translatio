import time

import pymupdf
import pytest
from fastapi.testclient import TestClient

WORDS = ("river harbour market senate forum aqueduct basilica library garden villa road "
         "bridge tower gate wall theatre circus bath shrine altar").split()


def paragraph(page, k):
    w = WORDS[(page * 3 + k) % len(WORDS)], WORDS[(page * 5 + k * 7 + 1) % len(WORDS)]
    if page == 0 and k == 0:
        return "The first paragraph of the article speaks of the old temple and its builders."
    return f"On page {page + 1} paragraph {k + 1} describes the {w[0]} beside the {w[1]} in some detail."


def make_pdf(path, pages=3):
    doc = pymupdf.open()
    for n in range(pages):
        page = doc.new_page(width=420, height=595)
        page.insert_text((200, 40), str(n + 11), fontsize=9)
        y = 90
        for k in range(3):
            page.insert_textbox(pymupdf.Rect(50, y, 370, y + 80), paragraph(n, k), fontsize=10)
            y += 90
    doc.save(path)
    return path


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("TRANSLATIO_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("TRANSLATIO_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.delenv("TRANSLATIO_ROOT", raising=False)
    from translatio import settings
    settings.save({"root": str(tmp_path / "projects")})
    return tmp_path


@pytest.fixture()
def client(env):
    from translatio.app import app
    c = TestClient(app, headers={"X-Translatio": "1"})
    return c


def wait(client, job_id, timeout=120):
    end = time.time() + timeout
    while time.time() < end:
        j = client.get(f"/api/jobs/{job_id}").json()
        if j["status"] != "running":
            return j
        time.sleep(0.2)
    raise TimeoutError(job_id)
