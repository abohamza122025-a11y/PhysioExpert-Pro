from io import BytesIO

from conftest import csrf_token, login


def _admin(client, make_user):
    make_user(email='admin@example.com', is_admin=True)
    login(client, email='admin@example.com')


def _png():
    from PIL import Image
    b = BytesIO(); Image.new('RGB', (64, 64), 'white').save(b, 'PNG'); return b.getvalue()


def _form(t, **kw):
    d = {'csrf_token': t, 'kind': 'electrode', 'target': 'Tennis Elbow',
         'prompt': 'Electrode placement illustration for tennis elbow, flat vector.', 'quality': 'low', 'size': '1024x1024'}
    d.update(kw); return d


def test_closed_to_non_admin(client, ctx):
    assert client.get('/admin/ai-images').status_code in (302, 401, 403)
    assert client.post('/admin/ai-images/generate', data={}).status_code in (302, 400, 401, 403)


def test_no_key_refuses(client, ctx, make_user, monkeypatch):
    monkeypatch.delenv('OPENAI_API_KEY', raising=False)
    _admin(client, make_user)
    assert b'OPENAI_API_KEY' in client.get('/admin/ai-images').data
    r = client.post('/admin/ai-images/generate', data=_form(csrf_token(client)))
    assert r.status_code == 400


def test_generate_review_approve_electrode(client, ctx, make_user, monkeypatch):
    import ai_images
    monkeypatch.setenv('OPENAI_API_KEY', 'sk-test')
    calls = []
    monkeypatch.setattr(ai_images, '_openai_call', lambda prompt, size, quality, refs: calls.append((size, quality, len(refs))) or _png())
    ctx.db.session.add(ctx.Protocol(disease_name='Tennis Elbow', category='MSK')); ctx.db.session.commit()
    _admin(client, make_user)
    t = csrf_token(client)
    r = client.post('/admin/ai-images/generate', data={**_form(t), 'refs': (BytesIO(_png()), 'ref.png')}, content_type='multipart/form-data').get_json()
    assert r['ok'] and calls == [('1024x1024', 'low', 1)]
    assert ctx.ElectrodeImage.query.count() == 0                       # مسودة بس: مش ظاهرة
    assert client.get(r['url']).status_code == 200
    a = client.post(f"/admin/ai-images/{r['id']}/approve", data={'csrf_token': t}).get_json()
    assert a['ok'] and a['label'] == 'Tennis Elbow'
    row = ctx.ElectrodeImage.query.one()
    assert row.condition_key == 'tennis elbow' and 'ذكاء' in row.caption
    assert client.post(f"/admin/ai-images/{r['id']}/approve", data={'csrf_token': t}).status_code == 400   # مرة واحدة بس


def test_reject_exercise_and_daily_limit(client, ctx, make_user, monkeypatch):
    import ai_images
    monkeypatch.setenv('OPENAI_API_KEY', 'sk-test'); monkeypatch.setenv('AI_IMAGE_DAILY_LIMIT', '1')
    monkeypatch.setattr(ai_images, '_openai_call', lambda *a: _png())
    _admin(client, make_user)
    t = csrf_token(client)
    r = client.post('/admin/ai-images/generate', data=_form(t, kind='exercise', target='Heel Slides')).get_json()
    assert r['ok']
    assert client.post('/admin/ai-images/generate', data=_form(t)).status_code == 429
    assert client.post(f"/admin/ai-images/{r['id']}/reject", data={'csrf_token': t}).get_json()['ok']
    assert ctx.ExerciseImage.query.count() == 0 and __import__('models').AIImageDraft.query.one().status == 'rejected'


def test_openai_error_is_reported(client, ctx, make_user, monkeypatch):
    import ai_images
    monkeypatch.setenv('OPENAI_API_KEY', 'sk-test')
    def boom(*a):
        raise RuntimeError('OpenAI error 401: bad key')
    monkeypatch.setattr(ai_images, '_openai_call', boom)
    _admin(client, make_user)
    r = client.post('/admin/ai-images/generate', data=_form(csrf_token(client)))
    assert r.status_code == 502 and 'bad key' in r.get_json()['error']
