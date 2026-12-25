import json
from io import BytesIO


from conftest import csrf_token, login


def _login_admin(client, make_user):
    make_user(email='admin@example.com', is_admin=True)
    login(client, email='admin@example.com')


def _img(ctx, label, aliases=''):
    from PIL import Image
    from models import ExerciseImage
    b = BytesIO(); Image.new('RGB', (40, 40), 'white').save(b, 'PNG')
    row = ExerciseImage(exercise_label=label, exercise_key=ctx.ex_key(label), aliases=aliases, mime='image/png',
                        data=b.getvalue(), size_kb=1)
    ctx.db.session.add(row); ctx.db.session.commit()
    return row.id


def test_verify_page_and_check(client, ctx, make_user):
    _login_admin(client, make_user)
    a = _img(ctx, 'Hip Adduction Squeeze')
    b = _img(ctx, 'Heel Slides', aliases='Heel Slide | Supine Heel Slides')
    assert client.get('/admin/exercise-images/verify').status_code == 200
    items = [{'id': a, 'text': 'Hip Adduction Squeeze'}, {'id': b, 'text': 'Supine Heel Slides'},
             {'id': a, 'text': 'Wall Squats'}, {'id': a, 'text': 'Hip Adduction Squ'}]
    r = client.post('/admin/exercise-images/verify-check', data={'csrf_token': csrf_token(client), 'items': json.dumps(items)})
    res = r.get_json()['results']
    assert [x['status'] for x in res] == ['ok', 'ok', 'mismatch', 'ok']
    assert 'near' in res[2] and 'exact' in res[2]


def test_verify_requires_admin_and_csrf(client, ctx):
    assert client.get('/admin/exercise-images/verify').status_code in (302, 401, 403)
    assert client.post('/admin/exercise-images/verify-check', data={'items': '[]'}).status_code in (302, 400, 401, 403)


def test_relabel_and_json_delete(client, ctx, make_user):
    _login_admin(client, make_user)
    a = _img(ctx, 'Wrong Name')
    r = client.post(f'/admin/exercise-images/{a}/relabel', data={'csrf_token': csrf_token(client), 'exercise': 'Hip Adduction Squeeze'},
                    headers={'X-Requested-With': 'fetch'})
    assert r.get_json()['ok'] is True
    from models import ExerciseImage
    row = ctx.db.session.get(ExerciseImage, a)
    assert row.exercise_label == 'Hip Adduction Squeeze' and row.exercise_key == ctx.ex_key('Hip Adduction Squeeze')
    assert client.post(f'/admin/exercise-images/{a}/relabel', data={'csrf_token': csrf_token(client), 'exercise': ''}).status_code == 400
    d = client.post(f'/admin/exercise-images/{a}/delete', data={'csrf_token': csrf_token(client)}, headers={'X-Requested-With': 'fetch'})
    assert d.get_json() == {'ok': True}
    assert ctx.db.session.get(ExerciseImage, a) is None
