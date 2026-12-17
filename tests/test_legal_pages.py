"""الصفحات القانونية العامة: /terms و /privacy لازم تشتغل بدون تسجيل دخول."""
import pytest


@pytest.mark.parametrize("path,title", [
    ("/terms", "الشروط والأحكام"),
    ("/privacy", "سياسة الخصوصية"),
])
def test_legal_pages_open_without_login(client, path, title):
    r = client.get(path)
    assert r.status_code == 200
    body = r.get_data(as_text=True)
    assert title in body
    # الصفحة لازم تفضل مستقلة عن ليه أوت التطبيق وتشاور على الصفحة التانية
    assert "<!doctype html>" in body.lower()


def test_legal_pages_are_linked_from_the_footer(client):
    body = client.get("/").get_data(as_text=True)
    assert 'href="/terms"' in body
    assert 'href="/privacy"' in body


def test_landing_has_social_preview_tags(client):
    body = client.get("/").get_data(as_text=True)
    for tag in ('property="og:title"', 'property="og:image"', 'name="twitter:card"',
                'rel="apple-touch-icon"', 'rel="manifest"'):
        assert tag in body
