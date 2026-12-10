# -*- coding: utf-8 -*-
"""Determine the size of linked (remote) resources.

CKAN fills the ``size`` field of a resource itself when a file is uploaded.
For resources that merely *link* to a file somewhere else the field stays
empty. This module finds out the size of the remote file:

1. A ``HEAD`` request is sent and the ``Content-Length`` header is used.
2. Only if the stream fallback is enabled (it is not by default, see
   ``ckanext.resourcesize.stream_fallback``) and the server does not
   tell the size (or does not support ``HEAD``), the file is requested with
   ``GET`` and streamed. The bytes are only counted and immediately discarded:
   nothing is written to disk and at most one chunk (``CHUNK_SIZE``) is held in
   memory at any time.
3. If that is disabled or fails as well (error, time budget or ``max_bytes``
   exceeded) the size stays blank, i.e. ``None`` is returned.

The module deliberately does not import CKAN at module level, so that the
lookup logic can be used and tested on its own. The CKAN specific parts
(configuration and the hook for ``IResourceController``) are at the bottom.

Note on security: the URLs are provided by users and are requested by the
server. To not turn the CKAN server into a proxy for probing internal
services (SSRF), only ``http(s)`` URLs resolving to public IP addresses are
requested (checked for every redirect hop as well). This can be relaxed with
``ckanext.resourcesize.allow_private_hosts``. Since the name is
resolved once for the check and once for the request, this does not protect
against DNS rebinding; use network level egress rules if that is a concern.

Known limitation: while streaming, the time budget is checked between chunks.
A server that trickles data extremely slowly can therefore keep a lookup busy
longer than ``total_timeout``. This is one reason why the stream fallback is
disabled by default. If you want it, consider enabling it only for the periodic
job (``ckan resourcesize update --stream-fallback``) and not for the
lookup that happens whenever a resource is saved in the web interface.
"""
import ipaddress
import logging
import re
import socket
import time
from typing import Optional
from urllib.parse import urljoin, urlparse

import requests

log = logging.getLogger(__name__)

CHUNK_SIZE = 64 * 1024  # bytes; the most we keep in memory while streaming
MAX_REDIRECTS = 5
USER_AGENT = 'ckanext-resourcesize (resource size lookup)'

CONFIG_PREFIX = 'ckanext.resourcesize.'
DEFAULT_TIMEOUT = 5.0  # seconds per connect/read
DEFAULT_TOTAL_TIMEOUT = 15.0  # seconds for the whole lookup
DEFAULT_MAX_BYTES = 1024 ** 3  # stop streaming after 1 GiB

_DIGITS = re.compile(r'[0-9]+')
_REDIRECT_CODES = (301, 302, 303, 307, 308)


class UnsafeURL(ValueError):
    """The URL must not be requested (unsupported scheme or non-public host)."""


# ---------------------------------------------------------------------------
# Lookup of the remote size
# ---------------------------------------------------------------------------

def _host_is_public(hostname):
    try:
        infos = socket.getaddrinfo(hostname, None)
    except socket.gaierror:
        return False  # cannot be resolved, so it cannot be requested either
    for info in infos:
        address = ipaddress.ip_address(info[4][0].split('%')[0])  # drop IPv6 scope id
        if address.version == 6 and address.ipv4_mapped is not None:
            address = address.ipv4_mapped
        if not address.is_global:
            return False
    return True


def _check_url(url, allow_private_hosts):
    parts = urlparse(url)
    if parts.scheme not in ('http', 'https') or not parts.hostname:
        raise UnsafeURL('unsupported URL: %s' % url)
    if not allow_private_hosts and not _host_is_public(parts.hostname):
        raise UnsafeURL('host is not public: %s' % parts.hostname)


def _remaining(deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise requests.Timeout('time budget exhausted')
    return remaining


def _request(session, method, url, timeout, deadline, allow_private_hosts, stream=False):
    """Send a request, following redirects manually so each hop can be checked."""
    for _ in range(MAX_REDIRECTS + 1):
        _check_url(url, allow_private_hosts)
        response = session.request(method, url, stream=stream, allow_redirects=False,
                                   timeout=min(timeout, _remaining(deadline)))
        location = response.headers.get('Location')
        if response.status_code in _REDIRECT_CODES and location:
            response.close()
            url = urljoin(url, location)
            continue
        return response
    raise requests.TooManyRedirects('more than %d redirects' % MAX_REDIRECTS)


def _is_success(response):
    return 200 <= response.status_code < 300


def _announced_size(response):
    """The size announced by the server, or None if missing or untrustworthy."""
    # With a content encoding the header describes the encoded (e.g. gzipped)
    # representation, not the file itself.
    if response.headers.get('Content-Encoding', 'identity').strip().lower() not in ('', 'identity'):
        return None
    value = response.headers.get('Content-Length', '').strip()
    if not _DIGITS.fullmatch(value):
        return None
    size = int(value)
    # Many servers answer HEAD requests for dynamic content with 0
    return size if size > 0 else None


def _count_stream(response, max_bytes, deadline):
    total = 0
    for chunk in response.iter_content(chunk_size=CHUNK_SIZE):
        total += len(chunk)  # the chunk is dropped right away
        if total > max_bytes:
            log.info('Giving up on counting %s: more than %d bytes', response.url, max_bytes)
            return None
        if time.monotonic() > deadline:
            log.info('Giving up on counting %s: time budget exhausted', response.url)
            return None
    return total if total > 0 else None


def get_remote_size(url, timeout=DEFAULT_TIMEOUT, total_timeout=DEFAULT_TOTAL_TIMEOUT,
                    max_bytes=DEFAULT_MAX_BYTES, allow_private_hosts=False,
                    stream_fallback=False):
    # type: (str, float, float, int, bool, bool) -> Optional[int]
    """Return the size in bytes of the file at ``url`` or None if unknown.

    :param timeout: seconds to wait for connecting/reading (per operation)
    :param total_timeout: wall-clock budget in seconds for the whole lookup
    :param max_bytes: when counting a stream, give up after this many bytes
    :param allow_private_hosts: also request non-public addresses
    :param stream_fallback: if the ``HEAD`` request does not give the size,
        request the file with ``GET`` and count its bytes. If False, no ``GET``
        request is sent at all and the size stays unknown (None).
    """
    deadline = time.monotonic() + total_timeout
    session = requests.Session()
    # Compressed transfers would make the length differ from the file size
    session.headers.update({'User-Agent': USER_AGENT, 'Accept-Encoding': 'identity'})
    try:
        # 1. HEAD request
        try:
            response = _request(session, 'HEAD', url, timeout, deadline, allow_private_hosts)
            try:
                if _is_success(response):
                    size = _announced_size(response)
                    if size is not None:
                        return size
            finally:
                response.close()
        except UnsafeURL:
            raise
        except requests.RequestException as e:
            log.debug('HEAD request for %s failed: %s', url, e)

        if not stream_fallback:
            log.info('HEAD request for %s did not give the size; the stream fallback is disabled', url)
            return None

        # 2. GET request; use the announced size if there is one, else count bytes
        response = _request(session, 'GET', url, timeout, deadline, allow_private_hosts, stream=True)
        try:
            if not _is_success(response):
                log.info('Cannot determine size of %s: HTTP %s', url, response.status_code)
                return None
            size = _announced_size(response)
            if size is not None:
                return size
            return _count_stream(response, max_bytes, deadline)
        finally:
            response.close()  # does not download the rest of the body
    except UnsafeURL as e:
        log.info('Not requesting %s: %s', url, e)
    except requests.RequestException as e:
        log.info('Cannot determine size of %s: %s', url, e)
    except Exception:
        log.exception('Unexpected error while determining the size of %s', url)
    finally:
        session.close()
    return None


# ---------------------------------------------------------------------------
# When to look the size up
# ---------------------------------------------------------------------------

def _norm(value):
    return '' if value is None else str(value).strip()


def _has_new_upload(resource):
    """Whether a file is being uploaded together with this resource.

    Forms (and clients sending multipart requests) always submit the upload
    field. If no file has been chosen, it is a ``FileStorage`` with an empty
    filename, not a missing or empty value. CKAN regards the field as an
    upload only if it is truthy, i.e., if it has a filename.
    """
    return bool(getattr(resource.get('upload'), 'filename', None))


def _url_type(resource, current):
    """The ``url_type`` the resource will have once it has been saved.

    It is empty for a link, ``'upload'`` for an uploaded file, and something
    else for, e.g., resources of the DataStore.

    CKAN only sets ``url_type`` (and the size) of new uploads after the hooks
    ran, and the forms do not submit the type at all. So it is derived from
    what is submitted, like CKAN does, and for the rest it is the type that
    is currently stored.
    """
    if _has_new_upload(resource):
        return 'upload'
    if resource.get('clear_upload'):  # the upload is replaced by a link
        return ''
    url_type = resource.get('url_type')
    if url_type is None:
        url_type = (current or {}).get('url_type')
    return url_type or ''


def apply_size(resource, current, fetch):
    """Fill in ``resource['size']`` in place, if appropriate.

    :param resource: the resource dict about to be saved
    :param current: the resource dict as currently stored (None when creating)
    :param fetch: callable taking a URL and returning the size or None

    Only linked resources with an http(s) URL are touched. A size that was
    provided explicitly is kept. When the URL changed but the size could not
    be determined, the size is blanked since the old value is stale.
    """
    # The size of uploaded files is determined by CKAN. On creation, it only
    # does so if there is no 'size' key by then, so it must not be added.
    if _url_type(resource, current):
        return
    url = _norm(resource.get('url'))
    if not re.match(r'https?://', url, re.IGNORECASE):
        return

    current = current or {}
    url_changed = url != _norm(current.get('url'))
    new_size, old_size = _norm(resource.get('size')), _norm(current.get('size'))

    if new_size and (new_size != old_size or not url_changed):
        return  # given by the user/API, or still valid
    if old_size and not new_size and not url_changed:
        resource['size'] = current['size']  # forms do not submit the size; keep it
        return

    size = fetch(url)
    # CKAN's int_validator turns '' into NULL; None would just be dropped and
    # the stale value would stay in the database.
    resource['size'] = size if size is not None else ''


# ---------------------------------------------------------------------------
# CKAN integration
# ---------------------------------------------------------------------------

def get_options():
    """Read the configuration (ckan.ini); invalid values fall back to defaults."""
    from ckan.common import config
    from ckan.plugins import toolkit

    def number(name, default, cast):
        try:
            return cast(config.get(CONFIG_PREFIX + name, default))
        except (TypeError, ValueError):
            log.warning('Invalid value for %s%s; using %s', CONFIG_PREFIX, name, default)
            return default

    return {
        'timeout': number('timeout', DEFAULT_TIMEOUT, float),
        'total_timeout': number('total_timeout', DEFAULT_TOTAL_TIMEOUT, float),
        'max_bytes': number('max_bytes', DEFAULT_MAX_BYTES, int),
        'allow_private_hosts': toolkit.asbool(config.get(CONFIG_PREFIX + 'allow_private_hosts', False)),
        'stream_fallback': toolkit.asbool(config.get(CONFIG_PREFIX + 'stream_fallback', False)),
    }


def update_size_before_save(resource, current=None):
    """Hook for ``IResourceController.before_create``/``before_update``.

    Never raises: a failing lookup must not prevent a resource from being saved.
    """
    try:
        options = get_options()
        apply_size(resource, current, lambda url: get_remote_size(url, **options))
    except Exception:
        log.exception('Could not determine the size of resource %s', resource.get('url'))
