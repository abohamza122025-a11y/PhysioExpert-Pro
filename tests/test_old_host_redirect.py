def test_old_host_redirects_to_site_url(client, monkeypatch):
    monkeypatch.setenv('SITE_URL', 'https://physioexpertpro.com')
    r = client.get('/search?q=knee', headers={'Host': 'physioexpertpro-staging.onrender.com'})
    assert r.status_code == 301
    assert r.headers['Location'] == 'https://physioexpertpro.com/search?q=knee'


def test_no_redirect_cases(client, monkeypatch):
    h = {'Host': 'physioexpertpro-staging.onrender.com'}
    monkeypatch.setenv('SITE_URL', 'https://physioexpertpro.com')
    assert client.get('/health', headers=h).status_code == 200          # المراقبة تفضل على العنوان القديم
    assert client.get('/', headers={'Host': 'physioexpertpro.com'}).status_code != 301
    monkeypatch.setenv('SITE_URL', 'https://physioexpertpro-staging.onrender.com')   # لسه من غير دومين خاص
    assert client.get('/', headers=h).status_code != 301
    monkeypatch.delenv('SITE_URL')
    assert client.get('/', headers=h).status_code != 301
