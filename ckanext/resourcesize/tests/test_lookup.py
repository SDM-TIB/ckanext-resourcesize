# -*- coding: utf-8 -*-
"""Tests for ckanext.resourcesize.lookup.

These tests do not need CKAN; they use a small local HTTP server.
Run them with ``pytest ckanext/resourcesize/tests``.
"""
import gzip
import io
import sys
import threading
import time
import tracemalloc
import types
from http.server import BaseHTTPRequestHandler, HTTPServer
from socketserver import ThreadingMixIn

import pytest

from ckanext.resourcesize import lookup
from ckanext.resourcesize.lookup import apply_size, get_remote_size

GZIPPED = gzip.compress(b'x' * 5000)
BIG = 16 * 1024 * 1024


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    hits = []

    def log_message(self, *args):
        pass

    def _chunked(self, total, chunk=8192):
        self.send_response(200)
        self.send_header('Transfer-Encoding', 'chunked')
        self.end_headers()
        sent = 0
        try:
            while total is None or sent < total:
                size = chunk if total is None else min(chunk, total - sent)
                self.wfile.write(b'%x\r\n' % size + b'x' * size + b'\r\n')
                sent += size
            self.wfile.write(b'0\r\n\r\n')
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

    def _handle(self, method):
        Handler.hits.append((method, self.path))
        head = method == 'HEAD'
        if self.path == '/fixed':
            self.send_response(200)
            self.send_header('Content-Length', '1234')
            self.end_headers()
            if not head:
                self.wfile.write(b'x' * 1234)
        elif self.path == '/no-length':  # HEAD: no length at all; GET: chunked
            if head:
                self.send_response(200)
                self.end_headers()
            else:
                self._chunked(300000)
        elif self.path == '/head-zero':  # dynamic content: HEAD claims 0 bytes
            if head:
                self.send_response(200)
                self.send_header('Content-Length', '0')
                self.end_headers()
            else:
                self._chunked(4096)
        elif self.path == '/head-405':
            if head:
                self.send_response(405)
                self.send_header('Content-Length', '0')
                self.end_headers()
            else:
                self.send_response(200)
                self.send_header('Content-Length', '77')
                self.end_headers()
                self.wfile.write(b'x' * 77)
        elif self.path == '/gzip':  # the announced length is of the gzipped data
            self.send_response(200)
            self.send_header('Content-Encoding', 'gzip')
            self.send_header('Content-Length', str(len(GZIPPED)))
            self.end_headers()
            if not head:
                self.wfile.write(GZIPPED)
        elif self.path == '/big':
            if head:
                self.send_response(200)
                self.end_headers()
            else:
                self._chunked(BIG, chunk=65536)
        elif self.path == '/endless':
            if head:
                self.send_response(200)
                self.end_headers()
            else:
                self._chunked(None)
        elif self.path == '/redirect':
            self.send_response(302)
            self.send_header('Location', '/fixed')
            self.send_header('Content-Length', '0')
            self.end_headers()
        elif self.path == '/redirect-internal':
            self.send_response(302)
            self.send_header('Location', 'http://10.1.2.3/secret')
            self.send_header('Content-Length', '0')
            self.end_headers()
        elif self.path == '/loop':
            self.send_response(302)
            self.send_header('Location', '/loop')
            self.send_header('Content-Length', '0')
            self.end_headers()
        else:
            self.send_response(404)
            self.send_header('Content-Length', '0')
            self.end_headers()

    def do_HEAD(self):
        self._handle('HEAD')

    def do_GET(self):
        self._handle('GET')


class Server(ThreadingMixIn, HTTPServer):
    daemon_threads = True


@pytest.fixture(scope='module')
def base():
    server = Server(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield 'http://127.0.0.1:%d' % server.server_address[1]
    server.shutdown()


@pytest.fixture(autouse=True)
def clear_hits():
    Handler.hits.clear()


def size(url, **kwargs):
    kwargs.setdefault('allow_private_hosts', True)  # the test server is on localhost
    kwargs.setdefault('stream_fallback', True)  # disabled by default, tested separately
    return get_remote_size(url, **kwargs)


# -- lookup ------------------------------------------------------------------

def test_content_length_from_head(base):
    assert size(base + '/fixed') == 1234
    assert Handler.hits == [('HEAD', '/fixed')]  # no body was requested


def test_streams_and_counts_if_head_has_no_length(base):
    assert size(base + '/no-length') == 300000
    assert [h[0] for h in Handler.hits] == ['HEAD', 'GET']


def test_head_reporting_zero_is_not_trusted(base):
    assert size(base + '/head-zero') == 4096


def test_falls_back_to_get_if_head_is_not_allowed(base):
    assert size(base + '/head-405') == 77
    assert [h[0] for h in Handler.hits] == ['HEAD', 'GET']


def test_length_of_encoded_response_is_not_used(base):
    # Content-Length is the gzipped size; the file itself has 5000 bytes
    assert size(base + '/gzip') == 5000


def test_follows_redirects(base):
    assert size(base + '/redirect') == 1234


def test_redirect_loop_gives_blank(base):
    assert size(base + '/loop') is None


def test_missing_file_gives_blank(base):
    assert size(base + '/missing') is None


def test_unreachable_server_gives_blank():
    assert size('http://127.0.0.1:1/x', timeout=1) is None


def test_stops_counting_after_max_bytes(base):
    assert size(base + '/endless', max_bytes=100000) is None


def test_stops_counting_when_time_budget_is_used(base):
    start = time.monotonic()
    assert size(base + '/endless', total_timeout=0.5, max_bytes=10 ** 12) is None
    assert time.monotonic() - start < 5


def test_streaming_keeps_little_in_memory(base):
    tracemalloc.start()
    try:
        assert size(base + '/big', max_bytes=10 ** 12, total_timeout=60) == BIG
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert peak < 4 * 1024 * 1024  # file has 16 MiB


# -- stream fallback (disabled by default) ------------------------------------

@pytest.mark.parametrize('path', ['/no-length', '/head-zero', '/head-405', '/gzip', '/missing', '/endless'])
def test_without_stream_fallback_a_failed_head_request_leaves_size_blank(base, path):
    # The default: no GET request at all, not even to read a Content-Length
    assert get_remote_size(base + path, allow_private_hosts=True) is None
    assert Handler.hits and all(method == 'HEAD' for method, _ in Handler.hits)


def test_without_stream_fallback_head_is_enough_if_it_reports_the_size(base):
    assert get_remote_size(base + '/fixed', allow_private_hosts=True, stream_fallback=False) == 1234
    assert get_remote_size(base + '/redirect', allow_private_hosts=True, stream_fallback=False) == 1234
    assert all(method == 'HEAD' for method, _ in Handler.hits)


def test_stream_fallback_is_disabled_by_default_in_the_signature():
    import inspect
    assert inspect.signature(get_remote_size).parameters['stream_fallback'].default is False


@pytest.fixture
def ckan_config(monkeypatch):
    """Stand-ins for the parts of CKAN used to read the configuration."""
    config = {}
    common = types.ModuleType('ckan.common')
    common.config = config
    plugins = types.ModuleType('ckan.plugins')
    plugins.toolkit = types.SimpleNamespace(asbool=lambda v: str(v).strip().lower() in ('true', 'yes', '1', 'on'))
    ckan = types.ModuleType('ckan')
    ckan.common, ckan.plugins = common, plugins
    for name, module in (('ckan', ckan), ('ckan.common', common), ('ckan.plugins', plugins)):
        monkeypatch.setitem(sys.modules, name, module)
    return config


def test_stream_fallback_option_is_disabled_by_default(ckan_config):
    assert lookup.get_options()['stream_fallback'] is False


@pytest.mark.parametrize('value,expected', [('true', True), ('True', True), ('false', False),
                                            ('', False), ('nonsense', False)])
def test_stream_fallback_option_can_be_configured(ckan_config, value, expected):
    ckan_config['ckanext.resourcesize.stream_fallback'] = value
    assert lookup.get_options()['stream_fallback'] is expected


@pytest.mark.parametrize('configured', [False, True])
def test_hook_passes_the_stream_fallback_option_on(monkeypatch, configured):
    seen = {}
    monkeypatch.setattr(lookup, 'get_options', lambda: {'stream_fallback': configured})
    monkeypatch.setattr(lookup, 'get_remote_size', lambda url, **kwargs: seen.update(kwargs) or 5)
    resource = link()
    lookup.update_size_before_save(resource)
    assert seen == {'stream_fallback': configured} and resource['size'] == 5


# -- protection against requests to internal services -------------------------

def test_private_hosts_are_not_requested_by_default(base):
    assert get_remote_size(base + '/fixed') is None
    assert Handler.hits == []


@pytest.mark.parametrize('url', ['ftp://example.org/file', 'file:///etc/passwd',
                                 'gopher://example.org/', '/relative/path', ''])
def test_only_http_urls_are_requested(url):
    assert get_remote_size(url, allow_private_hosts=True) is None


def test_redirects_to_internal_hosts_are_not_followed(base, monkeypatch):
    monkeypatch.setattr(lookup, '_host_is_public', lambda host: host == '127.0.0.1')
    assert get_remote_size(base + '/fixed') == 1234  # public (as far as the patch says)
    assert get_remote_size(base + '/redirect-internal') is None
    assert ('GET', '/secret') not in Handler.hits


@pytest.mark.parametrize('address,public', [
    ('127.0.0.1', False), ('10.0.0.1', False), ('192.168.1.1', False),
    ('169.254.169.254', False), ('100.64.0.1', False), ('::1', False),
    ('::ffff:10.0.0.1', False), ('93.184.216.34', True),
])
def test_host_is_public(address, public, monkeypatch):
    infos = [(None, None, None, None, (address, 0))]
    monkeypatch.setattr(lookup.socket, 'getaddrinfo', lambda *a, **k: infos)
    assert lookup._host_is_public('example.org') is public


# -- when the size is looked up ------------------------------------------------

class Fetch(object):
    def __init__(self, result):
        self.result, self.calls = result, []

    def __call__(self, url):
        self.calls.append(url)
        return self.result


def link(**kwargs):
    resource = {'url': 'https://example.org/data.csv', 'url_type': ''}
    resource.update(kwargs)
    return resource


def test_new_resource_gets_size():
    resource, fetch = link(), Fetch(4711)
    apply_size(resource, None, fetch)
    assert resource['size'] == 4711 and fetch.calls == ['https://example.org/data.csv']


def test_new_resource_with_unknown_size_gets_blank_size():
    resource = link()
    apply_size(resource, None, Fetch(None))
    assert resource['size'] == ''


def test_explicit_size_is_kept():
    resource, fetch = link(size=5), Fetch(4711)
    apply_size(resource, None, fetch)
    assert resource['size'] == 5 and not fetch.calls


@pytest.mark.parametrize('resource', [
    {'url': 'data.csv', 'url_type': 'upload'},
    {'url': 'data.csv', 'url_type': ''},  # file name of a file being uploaded
    {'url': 'https://example.org/x', 'url_type': 'upload'},
    {'url': 'https://example.org/x', 'url_type': 'datastore'},
    {'url': 'ftp://example.org/x', 'url_type': ''},
    {'url': '', 'url_type': ''},
    {},
])
def test_uploads_and_non_http_urls_are_left_alone(resource):
    before, fetch = dict(resource), Fetch(4711)
    apply_size(resource, None, fetch)
    # CKAN only sets the size of an upload if there is no 'size' key
    assert resource == before and not fetch.calls


def test_empty_upload_field_does_not_count_as_upload():
    resource = link(upload='')
    apply_size(resource, None, Fetch(10))
    assert resource['size'] == 10


# -- resources as they are passed to the hooks by CKAN's web interface ---------
#
# The forms submit the upload field as a FileStorage in any case: with an empty
# filename if no file was chosen. They do not submit the url_type. CKAN sets the
# url_type of new uploads only after the hooks ran. These are the shapes of
# CKAN 2.9 and 2.10 (see views/resource.py, lib/uploader.py, templates/macros).

class FakeFileStorage(object):
    """Behaves like the FileStorage of werkzeug: truthy if there is a filename."""

    def __init__(self, filename=''):
        self.filename = filename

    def __bool__(self):
        return bool(self.filename)


@pytest.fixture(params=['fake', 'werkzeug'])
def storage(request):
    if request.param == 'fake':
        return FakeFileStorage
    datastructures = pytest.importorskip('werkzeug.datastructures')
    return lambda filename='': datastructures.FileStorage(stream=io.BytesIO(b'a,b\n1,2\n'), filename=filename)


STORED_LINK = {'url': 'https://example.org/data.csv', 'url_type': '', 'size': 100}
STORED_UPLOAD = {'url': 'https://ckan.example.org/dataset/d/resource/r/download/data.csv',
                 'url_type': 'upload', 'size': 5}


def test_the_file_storage_is_truthy_like_in_ckan_only_with_a_filename(storage):
    # CKAN: bool(upload) and isinstance(upload, ALLOWED_UPLOAD_TYPES)
    assert not storage('') and storage('data.csv')


def test_new_link_from_the_form_gets_its_size(storage):
    resource = {'url': 'https://example.org/data.csv', 'name': 'Data', 'upload': storage(''), 'clear_upload': ''}
    fetch = Fetch(4711)
    apply_size(resource, None, fetch)
    assert resource['size'] == 4711 and fetch.calls == ['https://example.org/data.csv']


def test_new_upload_from_the_form_is_left_alone(storage):
    # on creation, CKAN only sets the size of an upload if there is no 'size' key
    resource = {'url': 'data.csv', 'name': 'Data', 'upload': storage('data.csv'), 'clear_upload': ''}
    fetch = Fetch(4711)
    apply_size(resource, None, fetch)
    assert 'size' not in resource and not fetch.calls


def test_new_upload_is_left_alone_even_if_the_url_looks_like_a_link(storage):
    # an API client may send a file and a URL; CKAN replaces the URL by the name of the file
    resource = {'url': 'https://example.org/ignored.csv', 'upload': storage('data.csv')}
    fetch = Fetch(4711)
    apply_size(resource, None, fetch)
    assert 'size' not in resource and not fetch.calls


def test_unchanged_link_from_the_form_keeps_its_size(storage):
    resource = {'url': STORED_LINK['url'], 'upload': storage(''), 'clear_upload': ''}
    fetch = Fetch(999)
    apply_size(resource, STORED_LINK, fetch)
    assert resource['size'] == 100 and not fetch.calls


def test_link_with_a_new_url_from_the_form_gets_its_size(storage):
    resource = {'url': 'https://example.org/other.csv', 'upload': storage(''), 'clear_upload': ''}
    fetch = Fetch(999)
    apply_size(resource, STORED_LINK, fetch)
    assert resource['size'] == 999 and fetch.calls == ['https://example.org/other.csv']


def test_unchanged_upload_from_the_form_is_left_alone(storage):
    # the form only shows and submits the name of the file
    resource = {'url': 'data.csv', 'upload': storage(''), 'clear_upload': ''}
    before, fetch = dict(resource), Fetch(999)
    apply_size(resource, STORED_UPLOAD, fetch)
    assert resource == before and not fetch.calls


def test_unchanged_upload_is_left_alone_even_if_it_has_a_http_url(storage):
    # e.g., a client sending back the URL of the file, but not the url_type
    resource = {'url': STORED_UPLOAD['url'], 'upload': storage('')}
    before, fetch = dict(resource), Fetch(999)
    apply_size(resource, STORED_UPLOAD, fetch)
    assert resource == before and not fetch.calls


def test_replaced_upload_from_the_form_is_left_alone(storage):
    # on update, CKAN overwrites the size with that of the new file
    resource = {'url': 'new.csv', 'upload': storage('new.csv'), 'clear_upload': ''}
    before, fetch = dict(resource), Fetch(999)
    apply_size(resource, STORED_UPLOAD, fetch)
    assert resource == before and not fetch.calls


def test_link_replaced_by_an_upload_from_the_form_is_left_alone(storage):
    resource = {'url': 'data.csv', 'upload': storage('data.csv'), 'clear_upload': ''}
    before, fetch = dict(resource), Fetch(999)
    apply_size(resource, STORED_LINK, fetch)
    assert resource == before and not fetch.calls


def test_upload_replaced_by_a_link_from_the_form_gets_its_size(storage):
    resource = {'url': 'https://example.org/other.csv', 'upload': storage(''), 'clear_upload': 'true'}
    fetch = Fetch(999)
    apply_size(resource, STORED_UPLOAD, fetch)
    assert resource['size'] == 999 and fetch.calls == ['https://example.org/other.csv']


def test_upload_replaced_by_a_link_with_unknown_size_loses_the_size_of_the_file(storage):
    resource = {'url': 'https://example.org/other.csv', 'upload': storage(''), 'clear_upload': 'true'}
    apply_size(resource, STORED_UPLOAD, Fetch(None))
    assert resource['size'] == ''


def test_upload_replaced_by_a_link_via_the_api_gets_its_size():
    resource = {'url': 'https://example.org/other.csv', 'url_type': ''}
    fetch = Fetch(999)
    apply_size(resource, STORED_UPLOAD, fetch)
    assert resource['size'] == 999


def test_cleared_upload_without_a_link_is_left_alone(storage):
    resource = {'url': '', 'upload': storage(''), 'clear_upload': 'true'}
    before, fetch = dict(resource), Fetch(999)
    apply_size(resource, STORED_UPLOAD, fetch)
    assert resource == before and not fetch.calls


@pytest.mark.parametrize('stored_type', ['datastore', 'upload'])
def test_resources_that_are_no_links_are_left_alone_if_the_type_is_not_submitted(stored_type, storage):
    current = dict(STORED_LINK, url_type=stored_type)
    resource = {'url': STORED_LINK['url'], 'upload': storage('')}
    before, fetch = dict(resource), Fetch(999)
    apply_size(resource, current, fetch)
    assert resource == before and not fetch.calls


def test_update_without_changes_does_not_request_again():
    current = link(size=100)
    resource, fetch = link(size=100), Fetch(999)
    apply_size(resource, current, fetch)
    assert resource['size'] == 100 and not fetch.calls


def test_update_from_form_keeps_stored_size():
    current = link(size=100)
    resource, fetch = link(), Fetch(999)  # forms do not submit the size
    apply_size(resource, current, fetch)
    assert resource['size'] == 100 and not fetch.calls


def test_update_with_new_url_looks_up_size_again():
    current = link(size=100)
    resource, fetch = link(url='https://example.org/other.csv', size=100), Fetch(999)
    apply_size(resource, current, fetch)
    assert resource['size'] == 999 and fetch.calls == ['https://example.org/other.csv']


def test_update_with_new_url_and_unknown_size_blanks_stale_size():
    current = link(size=100)
    resource = link(url='https://example.org/other.csv')
    apply_size(resource, current, Fetch(None))
    assert resource['size'] == ''


def test_manually_changed_size_is_kept_even_with_new_url():
    current = link(size=100)
    resource, fetch = link(url='https://example.org/other.csv', size=42), Fetch(999)
    apply_size(resource, current, fetch)
    assert resource['size'] == 42 and not fetch.calls


def test_update_of_resource_without_size_tries_again():
    current = link()
    resource, fetch = link(), Fetch(7)
    apply_size(resource, current, fetch)
    assert resource['size'] == 7


def test_hook_never_raises(monkeypatch):
    def fail(*args, **kwargs):
        raise RuntimeError('boom')
    monkeypatch.setattr(lookup, 'get_options', lambda: {})
    monkeypatch.setattr(lookup, 'get_remote_size', fail)
    resource = link()
    lookup.update_size_before_save(resource)  # must not raise
    monkeypatch.setattr(lookup, 'get_options', fail)
    lookup.update_size_before_save(resource)  # must not raise
    assert 'size' not in resource
