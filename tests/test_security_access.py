"""كل صفحات /admin و /print و /checkout مقفولة لغير المصرّح لهم + CSP + الإيميل."""
import re

import pytest

from conftest import csrf_token, login


def _admin_rules(A):
    out = []
    for r in A.app.url_map.iter_rules():
        if r.rule.startswith('/admin') and r.endpoint != 'static':
            path = re.sub(r'<(?:int:)?\w+>', '1', r.rule)
            for m in r.methods & {'GET', 'POST'}:
                out.append((m, path))
    return sorted(set(out))


def _call(client, method, path, token):
    if method == 'GET':
        return client.get(path)
    return client.post(path, data={'csrf_token': token})


def test_admin_routes_closed_to_anonymous_and_regular_users(A, ctx, client, make_user):
    make_user(email='plain@example.com')
    rules = _admin_rules(A)
    assert len(rules) > 20
    # anonymous
    token = csrf_token(client)
    for m, p in rules:
        r = _call(client, m, p, token)
        assert r.status_code in (301, 302, 400, 401, 403, 404, 405, 413), (m, p, r.status_code)
        if r.status_code in (301, 302):
            assert 'login' in r.headers['Location'] or r.headers['Location'].endswith('/'), (m, p)
    # regular user
    login(client, 'plain@example.com')
    token = csrf_token(client)
    for m, p in rules:
        r = _call(client, m, p, token)
        assert r.status_code != 200, (m, p, 'regular user got 200')


def test_csp_uses_nonce_and_no_unsafe_inline_for_scripts(client):
    r = client.get('/')
    csp = r.headers['Content-Security-Policy']
    script = [d for d in csp.split(';') if d.strip().startswith('script-src ')][0]
    assert "'unsafe-inline'" not in script and 'nonce-' in script
    assert "script-src-attr 'none'" in csp
    nonce = re.search(r"nonce-([\w\-]+)", csp).group(1)
    body = r.get_data(as_text=True)
    for tag in re.findall(r'<script(?![^>]*\bsrc=)[^>]*>', body):
        assert f'nonce="{nonce}"' in tag, tag
    assert not re.search(r'\son(click|submit|change|error|load)\s*=', body)


def test_logged_in_pages_have_no_inline_handlers_and_nonce(A, ctx, client, make_user):
    make_user(email='o@example.com', is_admin=True)
    login(client, 'o@example.com')
    for path in ('/', '/admin', '/admin/activity', '/admin/admins', '/admin/exercise-images', '/admin/restore'):
        r = client.get(path)
        assert r.status_code == 200, path
        nonce = re.search(r"nonce-([\w\-]+)", r.headers['Content-Security-Policy']).group(1)
        body = r.get_data(as_text=True)
        assert not re.search(r'\son[a-z]+\s*=\s*"', body), path
        for tag in re.findall(r'<script(?![^>]*\bsrc=)[^>]*>', body):
            assert f'nonce="{nonce}"' in tag, (path, tag)


@pytest.mark.parametrize('bad', ["a'@x.com", 'a"b@x.com', "x');alert(1);//@a.com", 'a b@x.com', '<s>@x.com', 'a@b'])
def test_register_rejects_script_like_emails(A, ctx, client, bad):
    t = csrf_token(client)
    r = client.post('/register', data={'csrf_token': t, 'email': bad, 'password': 'a-long-password-123'})
    assert r.status_code == 400
    assert A.db.session.query(A.User).count() == 0


def test_print_and_checkout_need_login(client):
    t = csrf_token(client)
    assert client.post('/print/authorize', data={'csrf_token': t, 'title': 'x'}).status_code in (302, 401)
    assert client.post('/checkout/subscription', data={'csrf_token': t}).status_code in (302, 401)


def test_protocol_fields_with_html_are_escaped(A, ctx, client, make_user):
    evil = '<img src=x onerror=alert(1)>'
    A.db.session.add(A.Protocol(
        disease_name='Xss Test Condition', keywords='xss test condition', description=evil,
        estim_type=evil, estim_params=evil, estim_role=evil, us_type=evil, us_params=evil, us_role=evil,
        exercises_list=f'<ul><li>{evil}</li><li><script>alert(2)</script>Squat</li></ul>',
        exercises_role=evil, ex_frequency=evil, ex_intensity=evil, notes=evil))
    A.db.session.commit()
    make_user(email='sub@example.com', is_admin=True)
    login(client, 'sub@example.com')
    body = client.get('/?disease=Xss Test Condition').get_data(as_text=True)
    assert 'Xss Test Condition' in body
    assert '<img src=x onerror' not in body
    assert '<script>alert' not in body
