import logging
import sys
from collections import Counter
from itertools import groupby

import click
from ckan import model
from ckan.model import Session
from ckan.plugins import toolkit
from sqlalchemy import or_

from ckanext.resourcesize import lookup


def get_commands():
    return [resourcesize]


@click.group('resourcesize', short_help='Determine the size of linked resources')
def resourcesize():
    pass


def _linked_resources(package_ids=(), only_missing=True):
    """Resources of active datasets linking to an http(s) URL (i.e. not uploaded)."""
    query = Session.query(model.Resource.id, model.Resource.package_id,
                          model.Resource.url, model.Resource.size) \
        .join(model.Package, model.Package.id == model.Resource.package_id) \
        .filter(model.Resource.state == 'active') \
        .filter(model.Package.state == 'active') \
        .filter(or_(model.Resource.url_type.is_(None), model.Resource.url_type == '')) \
        .filter(or_(model.Resource.url.ilike('http://%'), model.Resource.url.ilike('https://%')))
    if only_missing:
        query = query.filter(model.Resource.size.is_(None))
    if package_ids:
        query = query.filter(or_(model.Package.id.in_(package_ids), model.Package.name.in_(package_ids)))
    return query.order_by(model.Resource.package_id, model.Resource.position).all()


def _store_sizes(package_id, sizes, user):
    """Write the sizes ({resource_id: size}) to the resources of one dataset.

    This is the same show-modify-update round trip that CKAN performs when a
    resource is edited. It is done with a real user (the site user) in the
    context, as plugins may rely on one in their after_show/after_update hooks.
    """
    context = {'model': model, 'session': Session, 'user': user, 'ignore_auth': True}
    pkg_dict = toolkit.get_action('package_show')(
        dict(context, for_update=True, use_cache=False), {'id': package_id})
    for resource in pkg_dict.get('resources', []):
        if resource['id'] in sizes:
            resource['size'] = sizes[resource['id']]
    toolkit.get_action('package_update')(dict(context), pkg_dict)


@resourcesize.command(name='update')
@click.option('--all', 'update_all', is_flag=True,
              help='Check all linked resources again and update changed sizes. '
                   'By default only resources without a known size are checked.')
@click.option('-p', '--package_id', 'package_ids', multiple=True,
              help='Only check the resources of this dataset (id or name); can be given multiple times.')
@click.option('--dry-run', is_flag=True, help='Only show what would be changed.')
@click.option('--stream-fallback/--no-stream-fallback', default=None,
              help='If the HEAD request does not report the size, count the bytes of the file instead. '
                   'Default: the stream_fallback setting of ckan.ini (off unless configured).')
@click.option('--timeout', type=float, default=30, show_default=True,
              help='Seconds to wait for connecting to/reading from a server.')
@click.option('--total-timeout', type=float, default=900, show_default=True,
              help='Seconds a single resource may take, including counting the bytes of a stream.')
@click.option('--max-bytes', type=int, default=20 * 1024 ** 3, show_default=True,
              help='Give up counting the bytes of a stream after this many bytes.')
@click.option('-v', '--verbose', is_flag=True, help='Report on every resource and why a size is unknown.')
def update(update_all, package_ids, dry_run, stream_fallback, timeout, total_timeout, max_bytes, verbose):
    """
    Determine the size of linked resources.

    A HEAD request is sent for every linked (not uploaded) resource. If the
    server does not report the size and the stream fallback is enabled, the
    file is streamed and the bytes are counted (nothing is stored). If no size
    can be determined, the resource is left as it is. Suitable to be run
    regularly, e.g. by a cron job:

    \b
    ckan -c /etc/ckan/default/ckan.ini resourcesize update
    """
    if verbose:
        logging.getLogger(lookup.__name__).setLevel(logging.INFO)

    resources = _linked_resources(package_ids, only_missing=not update_all)
    if not resources:
        click.secho('No linked resources to check', fg='green')
        return

    options = lookup.get_options()
    if stream_fallback is None:
        stream_fallback = options['stream_fallback']
    counts = Counter()
    user = None

    for package_id, group in groupby(resources, key=lambda r: r.package_id):
        sizes = {}
        for resource in group:
            counts['checked'] += 1
            size = lookup.get_remote_size(resource.url, timeout=timeout,
                                          total_timeout=total_timeout, max_bytes=max_bytes,
                                          allow_private_hosts=options['allow_private_hosts'],
                                          stream_fallback=stream_fallback)
            if size is None:
                counts['unknown'] += 1
                if verbose:
                    click.secho('{}: size unknown ({})'.format(resource.id, resource.url), fg='yellow')
            elif size == resource.size:
                counts['unchanged'] += 1
            else:
                sizes[resource.id] = size
                if verbose:
                    click.echo('{}: {} -> {} bytes ({})'.format(resource.id, resource.size, size, resource.url))

        if not sizes:
            continue
        if dry_run:
            counts['updated'] += len(sizes)
            continue
        try:
            if user is None:
                user = toolkit.get_action('get_site_user')({'ignore_auth': True}, {})['name']
            _store_sizes(package_id, sizes, user)
            counts['updated'] += len(sizes)
        except Exception as e:
            Session.rollback()
            counts['failed'] += len(sizes)
            click.secho('Could not update the dataset {}: {!r}'.format(package_id, e), fg='red', err=True)

    click.secho('{} resources checked: {} {}, {} unchanged, {} with unknown size{}'.format(
        counts['checked'], counts['updated'], 'would be updated' if dry_run else 'updated',
        counts['unchanged'], counts['unknown'],
        ', {} failed'.format(counts['failed']) if counts['failed'] else ''),
        fg='red' if counts['failed'] else 'green')
    if counts['failed']:
        sys.exit(1)
