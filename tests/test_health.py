def test_health_ok(client):
    r = client.get('/health')
    assert r.status_code == 200
    assert r.get_json() == {'status': 'ok', 'db': 'ok'}
    assert 'no-store' in r.headers['Cache-Control']
    assert client.head('/health').status_code == 200


def test_health_db_down(client, monkeypatch, ctx):
    def boom(*a, **k):
        raise RuntimeError('db down')
    monkeypatch.setattr(ctx.db.session, 'execute', boom)
    r = client.get('/health')
    assert r.status_code == 503
    assert r.get_json()['db'] == 'down'
