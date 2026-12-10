# -*- coding: utf-8 -*-
"""Tests for ckanext.resourcesize.cli.

CKAN is not needed. Its model is replaced by an in-memory SQLite database with
the same table and column names, so that the query selecting the resources is
tested for real. The sizes are looked up on a local HTTP server.
"""
import sys
import threading
import types

import pytest

sa = pytest.importorskip('sqlalchemy')
pytest.importorskip('click')
from click.testing import CliRunner  # noqa: E402

from ckanext.resourcesize.tests.test_lookup import Handler, Server  # noqa: E402

try:
    from sqlalchemy.orm import declarative_base
except ImportError:  # SQLAlchemy < 1.4, as used by CKAN 2.9
    from sqlalchemy.ext.declarative import declarative_base


@pytest.fixture(scope='module')
def base():
    server = Server(('127.0.0.1', 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield 'http://127.0.0.1:%d' % server.server_address[1]
    server.shutdown()


def _forget_cli(monkeypatch):
    """Make sure that the module is imported anew, i.e., with the fake CKAN of the current test."""
    import ckanext.resourcesize
    sys.modules.pop('ckanext.resourcesize.cli', None)
    monkeypatch.delattr(ckanext.resourcesize, 'cli', raising=False)


@pytest.fixture
def env(monkeypatch, base):
    Base = declarative_base()

    class Package(Base):
        __tablename__ = 'package'
        id = sa.Column(sa.UnicodeText, primary_key=True)
        name = sa.Column(sa.UnicodeText)
        state = sa.Column(sa.UnicodeText)

    class Resource(Base):
        __tablename__ = 'resource'
        id = sa.Column(sa.UnicodeText, primary_key=True)
        package_id = sa.Column(sa.UnicodeText)
        url = sa.Column(sa.UnicodeText)
        size = sa.Column(sa.BigInteger)
        url_type = sa.Column(sa.UnicodeText)
        state = sa.Column(sa.UnicodeText)
        position = sa.Column(sa.Integer)

    engine = sa.create_engine('sqlite://')
    Base.metadata.create_all(engine)
    session = sa.orm.sessionmaker(bind=engine)()

    e = types.SimpleNamespace(Resource=Resource, session=session, updated=[], failing=set(),
                              config={'ckanext.resourcesize.allow_private_hosts': 'true'})

    def get_action(name):
        def get_site_user(context, data_dict):
            return {'name': 'site_user'}

        def package_show(context, data_dict):
            assert context['user'] == 'site_user' and context['ignore_auth']
            assert context['for_update'] and context['use_cache'] is False
            rows = session.query(Resource).filter_by(package_id=data_dict['id'], state='active') \
                .order_by(Resource.position).all()
            return {'id': data_dict['id'],
                    'resources': [{'id': r.id, 'url': r.url, 'size': r.size} for r in rows]}

        def package_update(context, pkg_dict):
            assert context['user'] == 'site_user' and context['ignore_auth']
            if pkg_dict['id'] in e.failing:
                raise RuntimeError('validation failed')
            e.updated.append(pkg_dict['id'])
            for r in pkg_dict['resources']:
                session.query(Resource).filter_by(id=r['id']).update({'size': r['size']})
            session.commit()

        return {'get_site_user': get_site_user, 'package_show': package_show,
                'package_update': package_update}[name]

    toolkit = types.SimpleNamespace(get_action=get_action,
                                    asbool=lambda v: str(v).strip().lower() in ('true', '1', 'yes'))
    ckan = types.ModuleType('ckan')
    model = types.ModuleType('ckan.model')
    model.Package, model.Resource, model.Session = Package, Resource, session
    plugins = types.ModuleType('ckan.plugins')
    plugins.toolkit = toolkit
    common = types.ModuleType('ckan.common')
    common.config = e.config
    ckan.model, ckan.plugins, ckan.common = model, plugins, common
    for name, module in (('ckan', ckan), ('ckan.model', model), ('ckan.plugins', plugins),
                         ('ckan.plugins.toolkit', toolkit), ('ckan.common', common)):
        monkeypatch.setitem(sys.modules, name, module)
    _forget_cli(monkeypatch)
    from ckanext.resourcesize import cli
    e.cli = cli

    for pid, name, state in [('p1', 'ds1', 'active'), ('p2', 'ds2', 'active'), ('p3', 'ds3', 'draft'),
                             ('p4', 'ds4', 'deleted'), ('p5', 'ds5', 'active')]:
        session.add(Package(id=pid, name=name, state=state))

    def add(id, package, url, size=None, url_type='', state='active', position=0):
        session.add(Resource(id=id, package_id=package, url=url, size=size, url_type=url_type,
                             state=state, position=position))

    add('r1', 'p1', base + '/fixed', position=0)
    add('r2', 'p1', base + '/no-length', position=1)
    add('r3', 'p1', base + '/fixed', size=500, position=2)  # already has a (wrong) size
    add('r4', 'p1', base + '/fixed', url_type='upload', position=3)  # uploaded; only url_type tells
    add('r5', 'p1', 'ftp://example.org/x', position=4)  # not http(s)
    add('r6', 'p1', base + '/fixed', state='deleted', position=5)
    add('r7', 'p1', base + '/missing', position=6)  # does not exist
    add('r8', 'p2', base + '/fixed', url_type=None)
    add('r9', 'p3', base + '/fixed')  # draft dataset
    add('r10', 'p4', base + '/fixed')  # deleted dataset
    add('r11', 'p5', base + '/fixed')
    session.commit()
    Handler.hits.clear()

    e.sizes = lambda: {r.id: r.size for r in session.query(Resource).order_by(Resource.id)}
    e.run = lambda *args: CliRunner().invoke(cli.resourcesize, ['update'] + list(args))
    e.ids = lambda rows: sorted(r.id for r in rows)
    yield e
    _forget_cli(monkeypatch)


# -- selection of the resources ------------------------------------------------

def test_only_linked_resources_without_size_of_active_datasets_are_selected(env):
    assert env.ids(env.cli._linked_resources()) == ['r1', 'r11', 'r2', 'r7', 'r8']


def test_all_linked_resources_can_be_selected(env):
    assert env.ids(env.cli._linked_resources(only_missing=False)) == ['r1', 'r11', 'r2', 'r3', 'r7', 'r8']


def test_datasets_can_be_selected_by_name_or_id(env):
    assert env.ids(env.cli._linked_resources(('ds2',))) == ['r8']
    assert env.ids(env.cli._linked_resources(('p2',))) == ['r8']
    assert env.ids(env.cli._linked_resources(('ds2', 'p5'))) == ['r11', 'r8']


# -- running the command -------------------------------------------------------

def test_dry_run_does_not_change_anything(env):
    result = env.run('--dry-run')
    assert result.exit_code == 0
    assert result.output.strip() == '5 resources checked: 3 would be updated, 0 unchanged, 2 with unknown size'
    assert env.updated == []
    assert env.sizes()['r1'] is None


def test_sizes_are_stored_per_dataset(env):
    result = env.run()
    assert result.exit_code == 0
    assert result.output.strip() == '5 resources checked: 3 updated, 0 unchanged, 2 with unknown size'
    assert sorted(env.updated) == ['p1', 'p2', 'p5']  # one update for each dataset, not for each resource
    sizes = env.sizes()
    assert (sizes['r1'], sizes['r8'], sizes['r11']) == (1234, 1234, 1234)
    assert sizes['r2'] is None  # HEAD does not report the size and the stream fallback is disabled
    assert sizes['r7'] is None  # does not exist
    assert sizes['r3'] == 500  # not checked without --all
    assert sizes['r4'] is sizes['r5'] is sizes['r6'] is sizes['r9'] is sizes['r10'] is None


def test_a_failing_dataset_does_not_stop_the_others(env):
    env.failing.add('p5')
    result = env.run()
    assert result.exit_code == 1
    assert 'Could not update the dataset p5' in result.output
    assert result.output.strip().endswith('2 with unknown size, 1 failed')
    assert env.sizes()['r1'] == 1234 and env.sizes()['r11'] is None


def test_the_next_run_only_checks_what_is_still_unknown(env):
    env.run()
    Handler.hits.clear()
    result = env.run()
    assert result.output.strip() == '2 resources checked: 0 updated, 0 unchanged, 2 with unknown size'
    assert {path for _, path in Handler.hits} == {'/no-length', '/missing'}


def test_all_refreshes_outdated_sizes_but_keeps_sizes_that_cannot_be_checked(env):
    env.session.query(env.Resource).filter_by(id='r7').update({'size': 99})
    env.session.commit()
    result = env.run('--all', '-p', 'ds1')
    assert result.exit_code == 0
    assert result.output.strip() == '4 resources checked: 2 updated, 0 unchanged, 2 with unknown size'
    sizes = env.sizes()
    assert sizes['r3'] == 1234  # was 500
    assert sizes['r7'] == 99  # the file is gone; the old size stays


# -- stream fallback -------------------------------------------------------------

def test_the_stream_fallback_is_disabled_by_default(env):
    env.run()
    assert Handler.hits and all(method == 'HEAD' for method, _ in Handler.hits)


def test_the_stream_fallback_can_be_enabled_in_the_configuration(env):
    env.config['ckanext.resourcesize.stream_fallback'] = 'true'
    result = env.run()
    assert result.output.strip() == '5 resources checked: 4 updated, 0 unchanged, 1 with unknown size'
    assert env.sizes()['r2'] == 300000
    assert ('GET', '/no-length') in Handler.hits


def test_the_stream_fallback_can_be_enabled_for_a_single_run(env):
    result = env.run('--stream-fallback')  # not enabled in the configuration
    assert result.output.strip() == '5 resources checked: 4 updated, 0 unchanged, 1 with unknown size'
    assert env.sizes()['r2'] == 300000


def test_the_stream_fallback_can_be_disabled_for_a_single_run(env):
    env.config['ckanext.resourcesize.stream_fallback'] = 'true'
    result = env.run('--no-stream-fallback')
    assert result.output.strip() == '5 resources checked: 3 updated, 0 unchanged, 2 with unknown size'
    assert env.sizes()['r2'] is None
    assert all(method == 'HEAD' for method, _ in Handler.hits)


def test_verbose_reports_every_resource(env):
    result = env.run('-v', '-p', 'ds1')
    assert 'r1: None -> 1234 bytes' in result.output
    assert 'r7: size unknown' in result.output


def test_nothing_to_do(env):
    env.run()
    result = env.run('-p', 'ds2')
    assert result.exit_code == 0 and result.output.strip() == 'No linked resources to check'


def test_the_help_shows_the_example_for_cron(env):
    output = env.run('--help').output
    assert '\n  ckan -c /etc/ckan/default/ckan.ini resourcesize update\n' in output
    assert '\x08' not in output  # click removes the marker that prevents rewrapping
