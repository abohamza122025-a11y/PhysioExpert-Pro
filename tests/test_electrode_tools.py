import json
import zipfile
from io import BytesIO

from conftest import csrf_token, login


def _png(color, size=(120, 90), text_bits=0):
    from PIL import Image, ImageDraw
    im = Image.new('RGB', size, color)
    d = ImageDraw.Draw(im)
    for i in range(text_bits):
        d.rectangle([5 + i * 9, 10, 10 + i * 9, 70], fill=(0, 0, 0))
    b = BytesIO(); im.save(b, 'PNG'); return b.getvalue()


def _admin(client, make_user):
    make_user(email='admin@example.com', is_admin=True)
    login(client, email='admin@example.com')


def _condition(ctx, name):
    ctx.db.session.add(ctx.Protocol(disease_name=name, category='MSK'))
    ctx.db.session.commit()


def test_pages_closed_to_anonymous(client, ctx):
    for path in ('/admin/electrode-images', '/admin/electrode-images/verify', '/admin/electrode-images/download'):
        assert client.get(path).status_code in (302, 401, 403)
    for path in ('upload-multi', 'bulk', 'dedupe', 'delete-day', 'verify-check', 'relabel-group'):
        assert client.post(f'/admin/electrode-images/{path}', data={}).status_code in (302, 400, 401, 403)


def test_upload_links_to_condition_and_skips_repeat(client, ctx, make_user):
    _admin(client, make_user)
    _condition(ctx, 'Knee Osteoarthritis')
    t = csrf_token(client)
    data = {'csrf_token': t, 'labels': json.dumps(['knee osteoarthritis']), 'images': (BytesIO(_png('white')), '004 whatever.png')}
    r = client.post('/admin/electrode-images/upload-multi', data=data, content_type='multipart/form-data').get_json()
    assert r['report'][0]['status'] == 'added' and r['report'][0]['aliases'] == ['Knee Osteoarthritis']
    row = ctx.ElectrodeImage.query.one()
    assert row.condition_label == 'Knee Osteoarthritis' and row.condition_key == 'knee osteoarthritis'
    data = {'csrf_token': t, 'labels': '[]', 'images': (BytesIO(_png('white')), 'Knee Osteoarthritis.png')}
    r2 = client.post('/admin/electrode-images/upload-multi', data=data, content_type='multipart/form-data').get_json()
    assert r2['report'][0]['status'] == 'skipped'
    assert ctx.ElectrodeImage.query.count() == 1


def test_unmatched_name_kept_then_linked(client, ctx, make_user):
    _admin(client, make_user)
    _condition(ctx, 'Tennis Elbow')
    t = csrf_token(client)
    data = {'csrf_token': t, 'labels': '[]', 'images': (BytesIO(_png('red')), 'Totally Unknown Thing.png')}
    r = client.post('/admin/electrode-images/upload-multi', data=data, content_type='multipart/form-data').get_json()
    assert r['report'][0]['status'] == 'added' and 'no matching' in r['report'][0]['note']
    page = client.get('/admin/electrode-images')
    assert page.status_code == 200 and b'Totally Unknown Thing' in page.data
    j = client.post('/admin/electrode-images/relabel-group', data={'csrf_token': t, 'label': 'Totally Unknown Thing', 'condition': 'tennis elbow'}).get_json()
    assert j['ok'] and j['condition'] == 'Tennis Elbow'
    assert ctx.ElectrodeImage.query.one().condition_key == 'tennis elbow'


def test_zip_preview_and_save(client, ctx, make_user):
    _admin(client, make_user)
    _condition(ctx, 'Carpal Tunnel Syndrome')
    buf = BytesIO()
    with zipfile.ZipFile(buf, 'w') as z:
        z.writestr('Carpal Tunnel Syndrome.png', _png('blue'))
    t = csrf_token(client)
    r = client.post('/admin/electrode-images/bulk', data={'csrf_token': t, 'preview': '1', 'archive': (BytesIO(buf.getvalue()), 'a.zip')}, content_type='multipart/form-data')
    assert r.status_code == 200 and ctx.ElectrodeImage.query.count() == 0
    client.post('/admin/electrode-images/bulk', data={'csrf_token': t, 'archive': (BytesIO(buf.getvalue()), 'a.zip')}, content_type='multipart/form-data')
    assert ctx.ElectrodeImage.query.one().condition_label == 'Carpal Tunnel Syndrome'


def test_dedupe_download_verify_delete(client, ctx, make_user):
    _admin(client, make_user)
    _condition(ctx, 'Bell Palsy')
    t = csrf_token(client)
    for color, name in (((255, 255, 255), '1 Bell Palsy.png'), ((250, 250, 250), '2 Bell Palsy.png')):
        for_ = {'csrf_token': t, 'labels': '[]', 'images': (BytesIO(_png(color, text_bits=4)), name)}
        client.post('/admin/electrode-images/upload-multi', data=for_, content_type='multipart/form-data')
    assert ctx.ElectrodeImage.query.count() >= 1
    # نضيف نسخة تانية مكررة بالقوة (نفس الشكل) علشان نختبر التنظيف
    first = ctx.ElectrodeImage.query.first()
    ctx.db.session.add(ctx.ElectrodeImage(condition_key=first.condition_key, condition_label='007 Bell Palsy', mime=first.mime, data=first.data))
    ctx.db.session.commit()
    r = client.post('/admin/electrode-images/dedupe', data={'csrf_token': t, 'confirm': 'DELETE'}, follow_redirects=True)
    assert r.status_code == 200
    rows = ctx.ElectrodeImage.query.all()
    assert len(rows) == 1 and rows[0].condition_label == 'Bell Palsy'
    z = zipfile.ZipFile(BytesIO(client.get('/admin/electrode-images/download').data))
    assert 'index.csv' in z.namelist() and any(n.startswith('Bell Palsy') for n in z.namelist())
    assert client.get('/admin/electrode-images/verify').status_code == 200
    iid = rows[0].id
    res = client.post('/admin/electrode-images/verify-check', data={'csrf_token': t, 'items': json.dumps([{'id': iid, 'text': 'Bell Palsy'}, {'id': iid, 'text': 'Wrist Splint'}])}).get_json()['results']
    assert [x['status'] for x in res] == ['ok', 'mismatch']
    d = client.post(f'/admin/electrode-images/{iid}/delete', data={'csrf_token': t}, headers={'X-Requested-With': 'fetch'})
    assert d.get_json() == {'ok': True} and ctx.ElectrodeImage.query.count() == 0
    # حذف دفعة اليوم
    ctx.db.session.add(ctx.ElectrodeImage(condition_key='x', condition_label='X', mime='image/png', data=_png('white')))
    ctx.db.session.commit()
    from datetime import datetime
    day = datetime.utcnow().strftime('%Y-%m-%d')
    client.post('/admin/electrode-images/delete-day', data={'csrf_token': t, 'day': day, 'confirm': 'DELETE'})
    assert ctx.ElectrodeImage.query.count() == 0
